"""Integração pai/pipe/SQLite. Só fixtures sintéticas com a barreira offline do projeto."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
import io
import json
import os
import sqlite3
import sys
import threading
import unittest
from unittest.mock import Mock, patch

import httpx
import test_migracao_radar_v3 as migracao
import test_radar_autonomo as radar


class CicloHTTPTest(unittest.TestCase):
    def setUp(self):
        self.f = radar.RadarAutonomoTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.m = self.f.m
        self.base = self.f.dir.parent

    def preparar(self, nome="fixture", modo="DELETE"):
        self.f.dir = self.base / nome / "radar_autonomo"
        with self.f.abrir() as h:
            self.assertEqual(h._conexao.execute("PRAGMA journal_mode="+modo).fetchone()[0].upper(), modo)
        with self.m.abrir_radar(self.f.dir, migrar_v4=True):
            pass

    def abrir(self):
        return self.m.abrir_radar(self.f.dir, operar_v4=True)

    def executar(self, coletar, agora=10000, fila=None):
        with self.abrir() as h:
            return h.executar_se_devido(coletar=coletar, fila=self.f.fila if fila is None else fila,
                                        habilitado=True, agora=agora)

    def linhas(self, sql):
        with closing(sqlite3.connect(self.f.dir/"radar.sqlite3")) as con:
            return con.execute(sql).fetchall()

    def resposta(self, ciclo_id, *, status=200, classificacao="CORPO_PROCESSADO", estado="COMPLETA",
                 motivo=None, quantidade=1, ofertas=None):
        eventos = [dict(sequencia=i+1, metodo="GET", familia="consulta_produto", http_status=status,
                        resultado=classificacao, duracao_ms=3) for i in range(quantidade)]
        ofertas = [self.f.oferta] if ofertas is None else ofertas
        return dict(self.f.resultado, ofertas=ofertas, ordem_revisao=list(range(len(ofertas))),
                    sucesso=motivo is None, motivo=motivo, http_status=status, requisicoes=quantidade,
                    telemetria=dict(versao=1, ciclo_id=ciclo_id, total_tentativas=quantidade,
                                    estado=estado, eventos=eventos))

    def coleta(self, *args, ciclo_id, **kwargs):
        return self.resposta(ciclo_id)

    def test_reserva_e_tres_gets_pelo_worker_simulado(self):
        self.preparar()
        from homologar_coleta import main
        pedidos = []
        def responder(req):
            pedidos.append(req.url.path)
            dados = ({"id":"MLB8000","path_from_root":[{"id":"MLB8000"}]}, [{"keyword":"ficticio"}],
                     {"content":[]})[len(pedidos)-1]
            return httpx.Response(200, json=dados)
        transporte = httpx.MockTransport(responder)
        def provedor(**kw):
            self.assertEqual(self.linhas("SELECT ciclo_atual_id,fase FROM agenda"), [(1,"EM_COLETA")])
            self.assertEqual(self.linhas("SELECT * FROM ciclos_http"), [(1,"INDISPONIVEL",None)])
            return "token-unicamente-ficticio"
        caso = self
        class Processo:
            def __init__(self, comando, **kw):
                self.comando, self.ambiente = comando, kw["env"]
            def communicate(self, entrada, timeout):
                caso.assertEqual(timeout, 60)
                caso.assertEqual(set(json.loads(entrada)), {"token","ciclo_id","nonce"})
                with (patch.dict(os.environ, self.ambiente, clear=True), patch.object(sys,"stdin",io.StringIO(entrada)),
                      patch("httpx.HTTPTransport",return_value=transporte),
                      patch("sqlite3.connect",side_effect=AssertionError("SQLite no worker")),
                      redirect_stdout(io.StringIO()) as saida):
                    self.returncode = main(self.comando[5:])
                return saida.getvalue(), None
        with patch("subprocess.Popen", side_effect=Processo) as iniciar:
            resultado = self.executar(self.m.criar_coletor(provedor))
        self.assertEqual(resultado["estado"], "COLETADO", resultado)
        self.assertFalse(resultado["publicacao_autorizada"])
        iniciar.assert_called_once()
        self.assertEqual(len(pedidos), 3)
        self.assertEqual(self.linhas("SELECT sequencia,familia,http_status FROM eventos_http ORDER BY sequencia"),
                         [(1,"consulta_categoria",200),(2,"consulta_tendencias",200),(3,"consulta_mais_vendidos",200)])
        self.assertEqual(self.linhas("SELECT estado,total_tentativas FROM ciclos_http"), [("COMPLETA",3)])
        armazenado = repr(self.linhas("SELECT * FROM eventos_http")+self.linhas("SELECT * FROM ciclos_http"))
        for dado in ("MLB8000", "https://", "token-unicamente-ficticio", "authorization", "ficticio"):
            self.assertNotIn(dado, armazenado)

    def test_mesma_observacao_em_ciclos_distintos_sem_duplicar(self):
        self.preparar()
        for agora in (10000,10900):
            self.assertEqual(self.executar(self.coleta, agora)["estado"], "COLETADO")
        self.assertEqual(self.linhas("SELECT count(*) FROM observacoes_preco"), [(1,)])
        vinculos = self.linhas("SELECT * FROM ciclos_observacoes ORDER BY ciclo_id")
        self.assertEqual([r[0] for r in vinculos], [1,2])
        self.assertEqual(vinculos[0][1], vinculos[1][1])
        self.assertEqual(self.linhas("SELECT fase,ciclo_atual_id FROM agenda"), [("PRONTO",None)])
        self.assertEqual(len(self.f.fila.listar()), 1)
        self.assertEqual(self.executar(Mock(side_effect=AssertionError()), 10901)["estado"], "AGUARDANDO")
        self.assertEqual(self.linhas("SELECT count(*) FROM ciclos_http"), [(2,)])

    def test_bloqueios_e_adiamentos_com_status_conhecido_ou_ausente(self):
        casos = [(s,"HTTP_STATUS",f"http_{s}","BLOQUEADO") for s in (401,403,429)]
        casos += [(503,"HTTP_STATUS","http_503","ADIADO"), (200,"FALHA_LEITURA","leitura_invalida","BLOQUEADO"),
                  (None,"TIMEOUT_SEM_STATUS","timeout","BLOQUEADO"),(None,"FALHA_CONEXAO","falha_conexao","BLOQUEADO"),
                  (None,"INCONCLUSIVA","timeout","BLOQUEADO")]
        for i,(status,classe,motivo,decisao) in enumerate(casos):
            with self.subTest(status=status, classe=classe):
                self.preparar(str(i))
                estado = "PARCIAL" if classe == "INCONCLUSIVA" else "COMPLETA"
                coletor = Mock(side_effect=lambda *a,ciclo_id,**kw: self.resposta(ciclo_id,status=status,
                    classificacao=classe,estado=estado,motivo=motivo,ofertas=[]))
                r = self.executar(coletor)
                self.assertEqual(r["estado"], decisao)
                if status in (401,403,429): self.assertEqual(r["codigo"], motivo)
                self.assertEqual(self.linhas("SELECT estado,total_tentativas FROM ciclos_http"), [(estado,1)])
                self.assertEqual(self.linhas("SELECT http_status,resultado FROM eventos_http"), [(status,classe)])
                self.assertEqual(self.executar(coletor)["estado"], "AGUARDANDO" if decisao=="ADIADO" else "BLOQUEADO")
                coletor.assert_called_once()

    def test_supervisor_rejeita_ciclo_alheio_e_resumos_invalidos_sem_vazar_dados(self):
        import homologar_coleta as sup
        from types import SimpleNamespace
        for i, erro in enumerate(("outro","bool","omitido","13","duplicado","fora_de_ordem","truncado","ausente","campo_privado","worker_morto","timeout")):
            with self.subTest(erro=erro):
                self.preparar(str(i))
                negativo = erro == "campo_privado"
                resumo = self.resposta(1, status=403 if negativo else 200,
                    classificacao="HTTP_STATUS" if negativo else "CORPO_PROCESSADO", motivo="http_403" if negativo else None,
                    quantidade=13 if erro=="13" else 2)
                t = resumo["telemetria"]
                if erro=="outro": t["ciclo_id"]=2
                if erro=="bool": t["ciclo_id"]=True
                if erro=="omitido": del t["ciclo_id"]
                if erro=="duplicado": t["eventos"][1]["sequencia"]=1
                if erro=="fora_de_ordem": t["eventos"].reverse()
                if negativo: t["eventos"][0]["url"]="https://example.invalid/?token=SEGREDO_FICTICIO"
                processo = Mock(returncode=-1 if erro=="worker_morto" else 2 if negativo else 0)
                processo.communicate.return_value=({"truncado":"{","ausente":""}.get(erro,json.dumps(resumo)),None)
                if erro=="timeout":
                    import subprocess
                    processo.communicate.side_effect = [subprocess.TimeoutExpired("fixture",60), ("",None)]
                def coletar(*a,ciclo_id,**kw):
                    args = SimpleNamespace(termo="ficticio",max_produtos=3,max_ofertas=3,ciclo_id=ciclo_id)
                    return sup._supervisionar(args,"somente-ficticio",criar_processo=Mock(return_value=processo))
                r=self.executar(coletar)
                self.assertEqual(r["estado"],"BLOQUEADO")
                if negativo: self.assertEqual(r["codigo"],"http_403")
                self.assertEqual(self.linhas("SELECT estado,total_tentativas FROM ciclos_http"),[("INDISPONIVEL",None)])
                self.assertFalse(self.linhas("SELECT * FROM eventos_http"))
                self.assertFalse(self.linhas("SELECT * FROM observacoes_preco"))
                self.assertTrue(self.linhas("SELECT fase FROM agenda")==[("EM_COLETA",)])

    def test_oauth_recusado_antes_do_worker_comprova_zero(self):
        self.preparar()
        self.f.oauth.write_text("MERCADO_LIVRE_ACCESS_TOKEN=access-ficticio\n"
            "MERCADO_LIVRE_REFRESH_TOKEN=refresh-ficticio\nMERCADO_LIVRE_TOKEN_EXPIRA_EM=4102444800\n",encoding="utf-8")
        with patch("homologar_coleta._supervisionar") as worker:
            codigo, saida, _ = self.f.executar_cli()
            self.assertEqual((codigo,json.loads(saida)["codigo"]), (2,"oauth_nao_confirmado"))
            worker.assert_not_called()
        self.assertEqual(self.linhas("SELECT estado,total_tentativas FROM ciclos_http"),[("COMPLETA",0)])

    def test_pacote_confirmado_com_negativa_somente_recupera_revisao(self):
        self.preparar()
        def negar(*a,ciclo_id,**kw):
            r=self.resposta(ciclo_id,quantidade=2,motivo="http_403")
            r["http_status"]=403
            r["telemetria"]["eventos"][1].update(http_status=403,resultado="HTTP_STATUS")
            return r
        with self.assertRaisesRegex(ValueError,"fila"):
            self.executar(negar,fila=Mock(adicionar_coleta=Mock(side_effect=ValueError("fila"))))
        self.assertEqual(self.linhas("SELECT fase,bloqueio,ciclo_atual_id FROM agenda"),
                         [("PENDENTE_IMPORTACAO","http_403",1)])
        with patch("tokens_radar.ProvedorTokenRadar") as provedor:
            for _ in range(2):
                codigo,saida,_=self.f.executar_cli()
                self.assertEqual((codigo,json.loads(saida)["codigo"]),(2,"http_403"))
            provedor.assert_not_called()
        self.assertEqual(len(self.f.fila.listar()),1)
        self.assertEqual(self.linhas("SELECT count(*) FROM eventos_http"),[(2,)])
        self.assertEqual(self.linhas("SELECT fase,bloqueio,pendente,ciclo_atual_id FROM agenda"),
                         [("PRONTO","http_403",None,1)])

    def test_inconclusiva_com_oferta_previa_nao_gera_sucesso(self):
        self.preparar()
        def parcial(*a,ciclo_id,**kw):
            r=self.resposta(ciclo_id,quantidade=2,estado="PARCIAL",motivo="timeout")
            r["http_status"]=None
            r["telemetria"]["eventos"][1].update(http_status=None,resultado="INCONCLUSIVA")
            return r
        r=self.executar(parcial)
        self.assertEqual(r["estado"],"BLOQUEADO")
        self.assertFalse(r["publicacao_autorizada"])
        self.assertEqual(self.linhas("SELECT estado,total_tentativas FROM ciclos_http"),[("PARCIAL",2)])
        self.assertEqual(self.linhas("SELECT count(*) FROM ciclos_observacoes"),[(1,)])

    def test_reserva_e_resultado_falham_atomicamente_em_cada_etapa(self):
        for modo in ("DELETE","WAL"):
            for i, etapa in enumerate(("INSERT INTO ciclos_http","UPDATE agenda SET cursor","UPDATE ciclos_http",
                                       "INSERT INTO eventos_http","INSERT INTO observacoes_preco",
                                       "INSERT INTO ciclos_observacoes","UPDATE agenda SET fase='PENDENTE_IMPORTACAO'")):
                with self.subTest(modo=modo,etapa=etapa):
                    self.preparar(modo+str(i),modo)
                    conectar=sqlite3.connect
                    class Falha(sqlite3.Connection):
                        def execute(self,sql,parameters=()):
                            if sql.startswith(etapa): raise sqlite3.OperationalError("sintetica")
                            return super().execute(sql,parameters)
                    coletor=Mock(side_effect=self.coleta)
                    with patch("sqlite3.connect",side_effect=lambda *a,**kw: conectar(*a,factory=Falha,**kw)):
                        with self.assertRaises(self.m.PersistenciaCicloIncerta) as falha:
                            self.executar(coletor)
                    reservou=i>=2
                    self.assertEqual(falha.exception.estado_persistido["fase"], "EM_COLETA" if reservou else "PRONTO")
                    self.assertEqual(coletor.call_count,int(reservou))
                    self.assertEqual(self.linhas("SELECT estado,total_tentativas FROM ciclos_http"),
                                     [("INDISPONIVEL",None)] if reservou else [])
                    for tabela in ("eventos_http","observacoes_preco","ciclos_observacoes"):
                        self.assertFalse(self.linhas("SELECT 1 FROM "+tabela))
                    if reservou:
                        self.assertEqual(self.executar(coletor)["estado"],"BLOQUEADO")
                        coletor.assert_called_once()

    def test_commit_incerto_da_reserva_resultado_e_limpeza(self):
        for etapa in ("INSERT INTO ciclos_http","INSERT INTO eventos_http","UPDATE agenda SET fase='PRONTO',pendente=NULL"):
            for confirmado in (False,True):
                with self.subTest(etapa=etapa,confirmado=confirmado):
                    self.preparar(str(abs(hash((etapa,confirmado)))))
                    conectar=sqlite3.connect
                    class Falha(sqlite3.Connection):
                        alvo=False
                        def execute(self,sql,parameters=()):
                            if sql.startswith(etapa): self.alvo=True
                            return super().execute(sql,parameters)
                        def __exit__(self,tipo,valor,tb):
                            if self.alvo and tipo is None:
                                self.alvo=False
                                if confirmado: self.commit()
                                else: self.rollback()
                                raise sqlite3.OperationalError("sem confirmacao")
                            return super().__exit__(tipo,valor,tb)
                    coletor=Mock(side_effect=self.coleta)
                    with patch("sqlite3.connect",side_effect=lambda *a,**kw: conectar(*a,factory=Falha,**kw)):
                        with self.assertRaises(self.m.PersistenciaCicloIncerta) as falha:
                            self.executar(coletor)
                    s=falha.exception.estado_persistido
                    reserva=etapa.startswith("INSERT INTO ciclos_http")
                    limpeza=etapa.startswith("UPDATE agenda")
                    self.assertEqual(coletor.call_count,int(not reserva))
                    fase=("EM_COLETA" if confirmado else "PRONTO") if reserva else (
                        ("PRONTO" if confirmado else "PENDENTE_IMPORTACAO") if limpeza else
                        ("PENDENTE_IMPORTACAO" if confirmado else "EM_COLETA"))
                    self.assertEqual(s["fase"],fase)
                    self.assertEqual(s["pacote_pendente"],fase=="PENDENTE_IMPORTACAO")
                    if fase=="PENDENTE_IMPORTACAO":
                        self.assertEqual(self.executar(coletor)["estado"],"IMPORTACAO_RECUPERADA")
                        self.assertEqual(self.executar(coletor)["estado"],"AGUARDANDO")
                        self.assertEqual(self.linhas("SELECT count(*) FROM eventos_http"),[(1,)])
                        self.assertEqual(self.linhas("SELECT count(*) FROM ciclos_observacoes"),[(1,)])
                        self.assertEqual(len(self.f.fila.listar()),1)
                    elif fase=="EM_COLETA":
                        self.assertEqual(self.executar(coletor)["estado"],"BLOQUEADO")
                    self.assertEqual(coletor.call_count,int(not reserva))
                    self.assertEqual(self.linhas("PRAGMA integrity_check"),[("ok",)])
                    self.assertEqual(self.linhas("PRAGMA foreign_key_check"),[])

    def test_duas_instancias_e_recuperacao_da_fila_sem_worker(self):
        self.preparar()
        chegou, continuar = threading.Event(), threading.Event()
        def coletar(*a,ciclo_id,**kw):
            chegou.set()
            if not continuar.wait(10): raise AssertionError("timeout da fixture")
            return self.resposta(ciclo_id)
        with ThreadPoolExecutor(max_workers=1) as executor:
            primeiro=executor.submit(self.executar,coletar,10000,Mock(adicionar_coleta=Mock(side_effect=ValueError("fila"))))
            try:
                self.assertTrue(chegou.wait(10))
                with self.assertRaisesRegex(ValueError,"ja_em_execucao"):
                    self.executar(Mock(side_effect=AssertionError()))
            finally:
                continuar.set()
            with self.assertRaisesRegex(ValueError,"fila"): primeiro.result()
        nunca=Mock(side_effect=AssertionError())
        self.assertEqual(self.executar(nunca)["estado"],"IMPORTACAO_RECUPERADA")
        self.assertEqual(self.executar(nunca)["estado"],"AGUARDANDO")
        nunca.assert_not_called()
        self.assertEqual(self.linhas("SELECT count(*) FROM ciclos_http"),[(1,)])
        self.assertEqual(self.linhas("SELECT count(*) FROM eventos_http"),[(1,)])


class CLIV4Test(unittest.TestCase):
    def test_exit_codes_em_subprocessos_com_banco_sintetico(self):
        f=migracao.MigracaoRadarV3Test()
        f.setUp()
        self.addCleanup(f.doCleanups)
        raiz=f.criar(3)
        with f.m.abrir_radar(raiz,migrar_v4=True): pass
        codigo="""from radar_autonomo import main
from unittest.mock import patch
with patch('time.time',return_value=1900000000), patch('tokens_radar.ProvedorTokenRadar',side_effect=RuntimeError('ficticio')), patch('revisao_manual.FilaRevisaoPersistente'):
    sys.exit(main(['executar','--diretorio',sys.argv[1],*sys.argv[2:]]))
"""
        desabilitado=f.filho(raiz,codigo)
        self.assertEqual(desabilitado.returncode,0,desabilitado.stderr)
        args=("--habilitar-agendamento","--oauth-config",str(f.raiz/"ficticio"),
              "--autorizar-radar-sem-publicacao","--diretorio-revisao",str(f.raiz/"ficticia"))
        for _ in range(2):
            encerrado=f.filho(raiz,codigo,*args)
            self.assertEqual(encerrado.returncode,2,encerrado.stderr)
            self.assertEqual(json.loads(encerrado.stdout)["codigo"],"oauth_nao_confirmado")
        with f.m.abrir_radar(raiz) as h:
            self.assertEqual(h._conexao.execute("SELECT estado,total_tentativas FROM ciclos_http").fetchall(),[("COMPLETA",0)])

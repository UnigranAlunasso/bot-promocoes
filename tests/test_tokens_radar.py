"""OAuth/radar: só credenciais fictícias, SQLite temporário e HTTP simulado."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import httpx
import test_oauth_seguranca as oauth_fixtures
import test_radar_autonomo as radar_fixtures


def journal_confirmado_ficticio(cofre, config):
    arquivo = cofre.ArmazenamentoOAuth(config)
    with arquivo.bloquear():
        snapshot = arquivo.ler()
        estado = arquivo.ler_estado()
        estado.update(estado="concluido", refresh_atual=cofre.digest(snapshot.valores[cofre.CHAVES[1]]),
                      codigos_utilizados=[cofre.digest("codigo-anterior-ficticio")])
        arquivo.salvar_estado(estado)
    return arquivo


class TokensRadarTest(unittest.TestCase):
    def setUp(self):
        self.f = oauth_fixtures.OAuthSegurancaTest()
        self.f.setUp()  # Instala barreiras antes de importar aplicação ou ler fixtures.
        self.addCleanup(self.f.doCleanups)
        self.arquivo = journal_confirmado_ficticio(self.f.cofre, self.f.config)

    def provedor(self, **kw):
        m = importlib.import_module("tokens_radar")
        return m.ProvedorTokenRadar(self.f.config, transporte=self.f.transporte,
            agora=lambda: self.f.agora, **kw)

    def test_token_valido_sem_http_sem_ambiente_ou_saida(self):
        self.f.config.write_bytes(self.f.conteudo(expira=self.f.agora+3600))
        saida = io.StringIO()
        antes = dict(os.environ)
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            p = self.provedor()
            self.assertEqual(p(), "access-antigo-ficticio")
        self.assertEqual(antes, dict(os.environ))
        self.assertEqual(saida.getvalue(), "")
        self.assertNotIn("access-antigo", repr(p))
        self.assertFalse(self.f.chamadas)

    def test_proximo_expiracao_e_expirado_exigem_duas_autorizacoes(self):
        for validade in (self.f.agora+100, self.f.agora-1):
            self.f.config.write_bytes(self.f.conteudo(expira=validade))
            for configurado, permitido in ((False,False),(False,True),(True,False)):
                with self.subTest(validade=validade,configurado=configurado,permitido=permitido):
                    with self.assertRaisesRegex(Exception,"renovacao_radar_nao_autorizada"):
                        self.provedor(renovacao_automatica_autorizada=configurado)(permitir_renovacao=permitido)
        self.assertFalse(self.f.chamadas)

    def test_renovacao_confirmada_nao_exporta_segredos_e_reinicio_nao_repete(self):
        antes = dict(os.environ)
        p = self.provedor(renovacao_automatica_autorizada=True)
        self.assertEqual(p(permitir_renovacao=True), oauth_fixtures.ACCESS)
        self.assertEqual(self.provedor()(permitir_renovacao=False), oauth_fixtures.ACCESS)
        self.assertEqual(len(self.f.chamadas), 1)
        self.assertEqual(self.f.estado()["estado"], "concluido")
        self.assertEqual(dict(os.environ), antes)
        self.assertEqual(self.f.chamadas[0].method, "POST")
        self.assertEqual(str(self.f.chamadas[0].url), self.f.cofre.URL_TOKEN)

    def test_proximo_expiracao_renova_preventivamente(self):
        self.f.config.write_bytes(self.f.conteudo(expira=self.f.agora+100))
        self.assertEqual(self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True),oauth_fixtures.ACCESS)
        self.assertEqual(len(self.f.chamadas),1)

    def test_expiracao_desconhecida_nao_inicia_http(self):
        self.f.config.write_bytes(self.f.conteudo().replace(b"TOKEN_EXPIRA_EM=1",b"TOKEN_EXPIRA_EM=invalido"))
        with self.assertRaisesRegex(Exception,"expiracao_radar_nao_confirmada"):
            self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        self.assertFalse(self.f.chamadas)

    def test_journal_pendente_incerto_e_recuperacao_bloqueiam_token_valido(self):
        self.f.config.write_bytes(self.f.conteudo(expira=self.f.agora+3600))
        a = self.f.cofre.ArmazenamentoOAuth(self.f.config)
        for estado in ("pendente","incerto"):
            with a.bloquear():
                s = a.ler_estado(); s["estado"] = estado; a.salvar_estado(s)
            with self.assertRaisesRegex(Exception,"reconciliacao_obrigatoria"):
                self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        with a.bloquear():
            s["estado"] = "pronto"; a.salvar_estado(s)
        a.recuperacao.write_bytes(b"somente-ficticio")
        with self.assertRaisesRegex(Exception,"reconciliacao_obrigatoria"): self.provedor()()
        self.assertFalse(self.f.chamadas)

    def test_journal_ausente_bloqueia_provedor_novo_sem_recriar_estado(self):
        self.arquivo.journal.unlink()
        for segundos in (3600, 120, -1):
            config = self.f.conteudo(expira=self.f.agora + segundos)
            self.f.config.write_bytes(config)
            for reinicio in range(2):
                with self.subTest(segundos=segundos, reinicio=reinicio):
                    p = self.provedor(renovacao_automatica_autorizada=True)
                    with self.assertRaisesRegex(self.f.cofre.ErroOAuth, "^estado_oauth_radar_nao_confirmado$"):
                        p(permitir_renovacao=True)
                    self.assertFalse(self.arquivo.journal.exists())
                    self.assertFalse(self.arquivo.recuperacao.exists())
                    self.assertEqual(self.f.config.read_bytes(), config)
                    self.assertFalse(self.f.chamadas)

    def test_journal_inconsistente_bloqueia_uso_e_rotacao_sem_reparar(self):
        original = self.f.estado()
        casos = [
            (b"JSON-invalido-ficticio", "estado_local_invalido"),
            (dict(original, refresh_atual=None), "estado_local_invalido"),
            (dict(original, estado="pronto"), "estado_oauth_radar_nao_confirmado"),
            (dict(original, estado="codigo_rejeitado"), "estado_oauth_radar_nao_confirmado"),
            (dict(original, estado="pendente"), "reconciliacao_obrigatoria"),
            (dict(original, estado="incerto"), "reconciliacao_obrigatoria"),
            (dict(original, refresh_atual=self.f.cofre.digest("outro-ficticio")), "estado_local_desatualizado"),
            (dict(original, refresh_utilizados=[original["refresh_atual"]]), "estado_oauth_radar_nao_confirmado"),
        ]
        for estado, motivo in casos:
            journal = estado if isinstance(estado, bytes) else json.dumps(estado).encode()
            self.arquivo.journal.write_bytes(journal)
            for segundos in (3600, 0):
                with self.subTest(motivo=motivo, segundos=segundos):
                    config = self.f.conteudo(expira=self.f.agora + segundos)
                    self.f.config.write_bytes(config)
                    with self.assertRaisesRegex(self.f.cofre.ErroOAuth, "^" + motivo + "$"):
                        self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
                    self.assertEqual(self.arquivo.journal.read_bytes(), journal)
                    self.assertEqual(self.f.config.read_bytes(), config)
                    self.assertFalse(self.arquivo.recuperacao.exists())
                    self.assertFalse(self.f.chamadas)

    def test_candidato_com_journal_concluido_bloqueia_uso_e_renovacao(self):
        journal = self.arquivo.journal.read_bytes()
        self.arquivo.recuperacao.write_bytes(b"candidato-ficticio")
        for segundos in (3600, 0):
            with self.subTest(segundos=segundos):
                self.f.config.write_bytes(self.f.conteudo(expira=self.f.agora + segundos))
                with self.assertRaisesRegex(self.f.cofre.ErroOAuth, "^reconciliacao_obrigatoria$"):
                    self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
                self.assertEqual(self.arquivo.recuperacao.read_bytes(), b"candidato-ficticio")
                self.assertEqual(self.arquivo.journal.read_bytes(), journal)
                self.assertFalse(self.f.chamadas)

    def test_refresh_malformado_bloqueia_mesmo_com_digest_correspondente(self):
        self.f.config.write_bytes(self.f.conteudo(expira=self.f.agora + 3600, refresh="ruim"))
        journal_confirmado_ficticio(self.f.cofre, self.f.config)
        with self.assertRaisesRegex(self.f.cofre.ErroOAuth, "^estado_oauth_radar_nao_confirmado$"):
            self.provedor()()
        self.assertFalse(self.f.chamadas)

    def test_geracoes_da_primeira_autorizacao_e_da_renovacao_supervisionada(self):
        self.arquivo.journal.unlink()
        self.assertEqual(self.f.trocar.trocar_token(
            "https://mock.invalid/callback?code=codigo-ficticio&state=state-ficticio",
            "v" * 64, "state-ficticio", caminho_config=self.f.config,
            transporte=self.f.transporte, agora=lambda: self.f.agora), (True, "autorizacao_confirmada"))
        self.assertEqual(self.provedor()(), oauth_fixtures.ACCESS)
        self.f.agora += 3601
        self.f.dados.update(access_token="segundo-access-ficticio", refresh_token="segundo-refresh-ficticio")
        self.assertEqual(self.f.renovar_token(), (True, "renovacao_confirmada"))
        self.assertEqual(self.provedor()(), "segundo-access-ficticio")
        self.assertEqual([r.method for r in self.f.chamadas], ["POST", "POST"])

    def test_rele_journal_apos_rotacao_antes_de_entregar_token(self):
        modulo = importlib.import_module("tokens_radar")
        trocar = modulo.trocar_bloqueado
        def simular_perda(*args, **kwargs):
            resultado = trocar(*args, **kwargs)
            self.arquivo.journal.unlink()
            return resultado
        with patch.object(modulo, "trocar_bloqueado", side_effect=simular_perda):
            with self.assertRaisesRegex(self.f.cofre.ErroOAuth, "^estado_oauth_radar_nao_confirmado$"):
                self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        with self.assertRaisesRegex(self.f.cofre.ErroOAuth, "^estado_oauth_radar_nao_confirmado$"):
            self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        self.assertEqual([r.method for r in self.f.chamadas], ["POST"])

    def test_falha_persistencia_nao_libera_token_nem_repete_post(self):
        substituir = self.f.cofre.substituir_atomico
        def falhar(caminho,dados,**kw):
            if caminho == self.f.config: raise OSError(oauth_fixtures.ACCESS)
            return substituir(caminho,dados,**kw)
        with patch.object(self.f.cofre,"substituir_atomico",side_effect=falhar):
            with self.assertRaisesRegex(Exception,"falha_persistencia_reconciliacao_obrigatoria"):
                self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        with self.assertRaisesRegex(Exception,"reconciliacao_obrigatoria"):
            self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        self.assertEqual(len(self.f.chamadas),1)
        self.assertEqual(self.f.config.read_bytes(),self.f.anterior)

    def test_timeout_possivel_post_bloqueia_apos_reinicio_sem_retry(self):
        self.f.falha = httpx.ReadTimeout("SEGREDO_FICTICIO")
        with self.assertRaisesRegex(Exception,"resultado_incerto_reconciliacao_obrigatoria"):
            self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        self.assertEqual(self.f.estado()["estado"],"incerto")
        with self.assertRaisesRegex(Exception,"reconciliacao_obrigatoria"):
            self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        self.assertEqual(len(self.f.chamadas),1)

    def test_concorrencia_rele_geracao_confirmada_sob_mesmo_lock(self):
        iniciou = threading.Event()
        def responder(pedido):
            iniciou.set(); time.sleep(.1)
            return self.f.responder(pedido)
        self.f.transporte = httpx.MockTransport(responder)
        p, q = (self.provedor(renovacao_automatica_autorizada=True) for _ in range(2))
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(p,permitir_renovacao=True)
            self.assertTrue(iniciou.wait(3))
            b=pool.submit(q,permitir_renovacao=True)
            self.assertEqual(a.result(5),oauth_fixtures.ACCESS)
            self.assertEqual(b.result(5),oauth_fixtures.ACCESS)
        self.assertEqual(len(self.f.chamadas),1)

    def test_falha_lock_e_reserva_impedem_post(self):
        a=self.f.cofre.ArmazenamentoOAuth(self.f.config)
        with a.bloquear(),self.assertRaisesRegex(Exception,"bloqueio_timeout"):
            self.provedor(espera_bloqueio=.02,renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        with patch.object(self.f.cofre.ArmazenamentoOAuth,"salvar_estado",side_effect=OSError("FICTICIO")):
            with self.assertRaisesRegex(Exception,"falha_persistencia_antes_http"):
                self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        self.assertFalse(self.f.chamadas)

    def test_resposta_com_validade_insuficiente_bloqueia_sem_segunda_renovacao(self):
        self.f.dados["expires_in"]=60
        with self.assertRaisesRegex(Exception,"validade_token_radar_insuficiente"):
            self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
        with self.assertRaisesRegex(Exception,"renovacao_radar_nao_autorizada"):
            self.provedor()()
        self.assertEqual(len(self.f.chamadas),1)

    def test_erro_http_oauth_nao_entrega_token_e_nao_repete(self):
        for codigo in (401,403,429):
            self.f.config=self.f.raiz/f"oauth-{codigo}.fixture"
            self.f.config.write_bytes(self.f.anterior)
            journal_confirmado_ficticio(self.f.cofre, self.f.config)
            self.f.chamadas.clear()
            self.f.status=codigo
            self.f.dados={"error":"corpo-ficticio-nao-permitido"}
            with self.assertRaisesRegex(Exception,f"http_{codigo}_reconciliacao_obrigatoria"):
                self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
            with self.assertRaisesRegex(Exception,"reconciliacao_obrigatoria"):
                self.provedor(renovacao_automatica_autorizada=True)(permitir_renovacao=True)
            self.assertEqual(len(self.f.chamadas),1)

    def test_construcao_nao_le_configuracao_e_rejeita_caminho_implicito(self):
        with patch.object(self.f.cofre.ArmazenamentoOAuth,"ler",side_effect=AssertionError("NAO LER")):
            self.provedor()
        modulo=importlib.import_module("tokens_radar")
        with self.assertRaisesRegex(Exception,"caminho_configuracao_invalido"):
            modulo.ProvedorTokenRadar("relativo.fixture")
        for kw in ({"renovacao_automatica_autorizada":"sim"},{"margem_segundos":1},
                   {"limite_segundos":float("nan")},{"espera_bloqueio":float("inf")}):
            with self.assertRaisesRegex(Exception,"configuracao_provedor_radar_invalida"):
                self.provedor(**kw)

    def test_dois_processos_provedor_fazem_um_post_simulado(self):
        # O helper existente injeta barreiras de rede/arquivos também nos filhos.
        app=Path(__file__).resolve().parents[1]/"app"
        codigo=f'''
import sys,time,json
from pathlib import Path
sys.path.insert(0,{str(app)!r})
import httpx
from tokens_radar import ProvedorTokenRadar
def responder(pedido):
    with Path({str(self.f.raiz/'contagem.fixture')!r}).open('a') as a: a.write('POST\\n')
    Path({str(self.f.raiz/'inicio.fixture')!r}).write_text('iniciado')
    time.sleep(.2)
    return httpx.Response(200,json={{'access_token':{oauth_fixtures.ACCESS!r},'refresh_token':{oauth_fixtures.REFRESH!r},'expires_in':3600}})
p=ProvedorTokenRadar({str(self.f.config)!r},renovacao_automatica_autorizada=True,
    transporte=httpx.MockTransport(responder),agora=lambda:{self.f.agora})
token=p(permitir_renovacao=True)
assert token=={oauth_fixtures.ACCESS!r}
print('token_confirmado_sem_exibicao')
'''
        filhos=[]
        try:
            def filho():
                p=subprocess.Popen([sys.executable,"-B","-c",codigo],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                filhos.append(p)
                return p
            primeiro=filho()
            fim=time.monotonic()+5
            while not (self.f.raiz/'inicio.fixture').exists():
                self.assertLess(time.monotonic(),fim); time.sleep(.01)
            segundo=filho()
            for p in (primeiro,segundo):
                saida,erro=p.communicate(timeout=10)
                self.assertEqual(p.returncode,0,erro)
                self.assertEqual(saida.strip(),'token_confirmado_sem_exibicao')
                self.assertEqual(erro,'')
            self.assertEqual((self.f.raiz/'contagem.fixture').read_text().count('POST'),1)
        finally:
            for p in filhos:
                if p.poll() is None: p.kill(); p.communicate(timeout=5)


class IntegracaoTokensRadarTest(unittest.TestCase):
    def setUp(self):
        self.f=radar_fixtures.RadarAutonomoTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.m=self.f.m

    def test_negativas_persistem_codigo_exato_sem_retry_ou_provedor_apos_reinicio(self):
        for codigo in (401,403,429):
            self.f.dir=self.f.f.f.raiz/str(codigo)/"radar_autonomo"
            provedor=Mock(return_value="token-exclusivamente-ficticio")
            resultado=dict(self.f.resultado,sucesso=False,http_status=codigo,motivo=f"http_{codigo}",ofertas=[])
            modulo=importlib.import_module("homologar_coleta")
            with patch.object(modulo,"_supervisionar",return_value=resultado) as worker:
                with self.f.abrir() as h:
                    h.executar_se_devido(fila=self.f.fila,coletar=self.m.criar_coletor(provedor),habilitado=True,agora=10000)
                with self.f.abrir() as h:
                    self.assertEqual(h.status()["http_status"],codigo)
                    self.assertEqual(h.status()["bloqueio"],f"http_{codigo}")
                    self.assertEqual(h.executar_se_devido(fila=self.f.fila,coletar=self.m.criar_coletor(provedor),habilitado=True,agora=100000)["estado"],"BLOQUEADO")
                provedor.assert_called_once(); worker.assert_called_once()

    def test_bloqueio_legado_nao_inventa_status_nem_pede_token(self):
        with self.f.abrir() as h:
            with h._conexao:
                h._conexao.execute("UPDATE agenda SET fase='EM_COLETA',bloqueio='acesso_negado'")
        with self.f.abrir() as h:
            self.assertIsNone(h.status()["http_status"])
        with patch("getpass.getpass",side_effect=AssertionError("NAO PEDIR")),contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.m.main(["executar","--habilitar-agendamento","--diretorio",str(self.f.dir)]),2)
        self.assertIn("BLOQUEADO",saida.getvalue())

    def test_cli_nao_interativa_com_provedor_privado_e_opt_in(self):
        with self.f.abrir(): pass  # Inicialização explícita com categorias fictícias.
        fabrica=Mock(return_value=Mock(return_value="token-exclusivamente-ficticio"))
        modulo=importlib.import_module("tokens_radar")
        worker=importlib.import_module("homologar_coleta")
        args=["executar","--diretorio",str(self.f.dir),"--diretorio-revisao",str(self.f.f.diretorio),
            "--habilitar-agendamento","--oauth-config",str(self.f.f.f.raiz/"oauth.fixture"),
            "--autorizar-renovacao-oauth","--autorizar-radar-sem-publicacao"]
        with patch.object(modulo,"ProvedorTokenRadar",fabrica),patch.object(worker,"_supervisionar",return_value=self.f.resultado) as envio, \
                patch.object(sys.stdin,"isatty",return_value=False),patch("builtins.input",side_effect=AssertionError("NAO PEDIR")), \
                patch("getpass.getpass",side_effect=AssertionError("NAO PEDIR")),contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.main(args),0)
        fabrica.assert_called_once_with(args[7],renovacao_automatica_autorizada=True)
        fabrica.return_value.assert_called_once_with(permitir_renovacao=True)
        envio.assert_called_once()

    def test_integracao_real_dos_modulos_renova_uma_vez_e_nao_passa_segredo_no_ambiente(self):
        modulo=importlib.import_module("tokens_radar")
        cofre=importlib.import_module("credenciais_oauth")
        config=self.f.f.f.raiz/'credenciais-radar.fixture'
        config.write_text("MERCADO_LIVRE_ACCESS_TOKEN=access-antigo-ficticio\n"
            "MERCADO_LIVRE_REFRESH_TOKEN=refresh-antigo-ficticio\n"
            "MERCADO_LIVRE_CLIENT_ID=cliente-ficticio\nMERCADO_LIVRE_CLIENT_SECRET=segredo-ficticio\n"
            "MERCADO_LIVRE_TOKEN_EXPIRA_EM=1\n",encoding='utf-8')
        journal_confirmado_ficticio(cofre, config)
        chamadas=[]
        def responder(pedido):
            chamadas.append(pedido.method)
            return httpx.Response(200,json=dict(access_token='access-novo-ficticio',
                refresh_token='refresh-novo-ficticio',expires_in=3600))
        p=modulo.ProvedorTokenRadar(config,renovacao_automatica_autorizada=True,
            transporte=httpx.MockTransport(responder),agora=lambda:2000000000)
        worker=importlib.import_module("homologar_coleta")
        def responder_worker(args,token):
            self.assertEqual(token,'access-novo-ficticio')
            self.assertFalse(any(k in os.environ for k in cofre.CHAVES))
            return self.f.resultado
        with patch.object(worker,'_supervisionar',side_effect=responder_worker) as executar:
            for instante in (10000,10900):
                with self.f.abrir() as h:
                    r=h.executar_se_devido(fila=self.f.fila,coletar=self.m.criar_coletor(p,renovacao_autorizada=True),
                        habilitado=True,agora=instante)
                    self.assertEqual(r['estado'],'COLETADO')
            self.assertEqual(executar.call_count,2)
        self.assertEqual(chamadas,['POST'])

    def test_bloqueio_impede_ate_abertura_do_cofre_oauth(self):
        modulo=importlib.import_module('tokens_radar')
        cofre=importlib.import_module('credenciais_oauth')
        p=modulo.ProvedorTokenRadar(self.f.f.f.raiz/'nao-existe.fixture',renovacao_automatica_autorizada=True)
        with self.f.abrir() as h:
            with h._conexao: h._conexao.execute("UPDATE agenda SET fase='EM_COLETA',bloqueio='acesso_negado'")
        with patch.object(cofre.ArmazenamentoOAuth,'bloquear',side_effect=AssertionError('NAO ABRIR COFRE')):
            with self.f.abrir() as h:
                r=h.executar_se_devido(fila=self.f.fila,coletar=self.m.criar_coletor(p,renovacao_autorizada=True),
                    habilitado=True,agora=100000)
                self.assertEqual(r['estado'],'BLOQUEADO')

    def test_erro_provedor_preserva_intencao_e_nao_inicia_worker(self):
        provedor=Mock(side_effect=RuntimeError('SEGREDO_FICTICIO'))
        worker=importlib.import_module('homologar_coleta')
        with patch.object(worker,'_supervisionar',side_effect=AssertionError('NAO COLETAR')):
            with self.f.abrir() as h:
                r=h.executar_se_devido(fila=self.f.fila,coletar=self.m.criar_coletor(provedor,renovacao_autorizada=True),
                    habilitado=True,agora=10000)
                self.assertEqual(r['codigo'],'oauth_nao_confirmado')
                self.assertTrue(h.status()['intencao_pendente'])
            with self.f.abrir() as h:
                self.assertEqual(h.executar_se_devido(fila=self.f.fila,coletar=self.m.criar_coletor(provedor),
                    habilitado=True,agora=100000)['estado'],'BLOQUEADO')
        provedor.assert_called_once()

    def test_perda_do_journal_bloqueia_agenda_sem_post_ou_worker_apos_reinicio(self):
        modulo = importlib.import_module("tokens_radar")
        cofre = importlib.import_module("credenciais_oauth")
        supervisor = importlib.import_module("homologar_coleta")
        for validade in (3600, 120, -1):
            with self.subTest(validade=validade):
                pasta = self.f.f.f.raiz / str(validade)
                pasta.mkdir()
                self.f.dir = pasta / "radar_autonomo"
                config = pasta / "credenciais.fixture"
                config.write_text("MERCADO_LIVRE_ACCESS_TOKEN=access-ficticio\n"
                                  "MERCADO_LIVRE_REFRESH_TOKEN=refresh-ficticio\n"
                                  "MERCADO_LIVRE_CLIENT_ID=cliente-ficticio\n"
                                  "MERCADO_LIVRE_CLIENT_SECRET=segredo-ficticio\n"
                                  f"MERCADO_LIVRE_TOKEN_EXPIRA_EM={10000 + validade}\n", encoding="utf-8")
                arquivo = journal_confirmado_ficticio(cofre, config)
                arquivo.journal.unlink()
                http = Mock(side_effect=AssertionError("POST inesperado"))
                with patch.object(supervisor, "_supervisionar") as worker:
                    for instante in (10000, 20000):
                        provedor = modulo.ProvedorTokenRadar(config, renovacao_automatica_autorizada=True,
                            agora=lambda: 10000, transporte=httpx.MockTransport(http))
                        with self.f.abrir() as h:
                            r = h.executar_se_devido(fila=self.f.fila, habilitado=True, agora=instante,
                                coletar=self.m.criar_coletor(provedor, renovacao_autorizada=True))
                            self.assertEqual((r["estado"], r["codigo"]), ("BLOQUEADO", "oauth_nao_confirmado"))
                            self.assertTrue(h.status()["intencao_pendente"])
                    worker.assert_not_called()
                    http.assert_not_called()
                self.assertFalse(arquivo.journal.exists())

    def test_modo_manual_preservado_sem_importar_cofre(self):
        with self.f.abrir(): pass
        args=['executar','--habilitar-agendamento','--diretorio',str(self.f.dir),
            '--diretorio-revisao',str(self.f.f.diretorio)]
        cofre=importlib.import_module('credenciais_oauth')
        worker=importlib.import_module('homologar_coleta')
        with patch.object(sys.stdin,'isatty',return_value=True),patch('builtins.input',return_value='AUTORIZAR_RADAR_SEM_PUBLICACAO'), \
                patch('getpass.getpass',return_value='token-manual-ficticio'),patch.object(worker,'_supervisionar',return_value=self.f.resultado) as envio, \
                patch.object(cofre.ArmazenamentoOAuth,'ler',side_effect=AssertionError('NAO LER')), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.main(args),0)
        self.assertEqual(envio.call_args.args[1],'token-manual-ficticio')

    def test_cli_nao_interativa_sem_opt_in_nao_le_cofre(self):
        with self.f.abrir(): pass
        args=['executar','--habilitar-agendamento','--diretorio',str(self.f.dir),
            '--diretorio-revisao',str(self.f.f.diretorio),'--oauth-config',str(self.f.f.f.raiz/'oauth.fixture')]
        cofre=importlib.import_module('credenciais_oauth')
        with patch.object(sys.stdin,'isatty',return_value=False), \
                patch.object(cofre.ArmazenamentoOAuth,'ler',side_effect=AssertionError('NAO LER')), \
                contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.m.main(args),2)


if __name__ == "__main__": unittest.main()

"""Homologação da migração: bancos fabricados do zero, sem radar ou fila real.

Inclui regressões de pré-validação, sem corrigir ou normalizar dados existentes.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import importlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from suporte_publicacao_isolada import instalar_barreira

APP = Path(__file__).resolve().parents[1]/"app"


def proibir_revisao():
    """Barreira adicional: esta suíte não abre nem revisão sintética."""
    ativa=[True]
    def auditar(evento,args):
        if (ativa[0] and evento in {"open","sqlite3.connect","os.listdir","os.scandir"}
                and args and isinstance(args[0],(str,bytes,os.PathLike))):
            partes=Path(os.fsdecode(args[0])).parts
            if any(p.casefold()=="revisao_manual" for p in partes):
                raise AssertionError("Banco/diretório de revisão fora do escopo desta suíte")
    sys.addaudithook(auditar)
    return lambda:ativa.__setitem__(0,False)


class MigracaoRadarV3Test(unittest.TestCase):
    def setUp(self):
        pasta=tempfile.TemporaryDirectory(prefix="bot-migracao-radar-v3-")
        self.addCleanup(pasta.cleanup)
        self.raiz=Path(pasta.name)
        self.enterContext(patch.dict(os.environ,{
            "BOT_PROMOCOES_CAMINHO_BANCO":str(self.raiz/"nunca-operacional.db"),
            "PYTHON_DOTENV_DISABLED":"1",
        },clear=True))
        self.addCleanup(instalar_barreira(self.raiz,permitir_filhos=True).close)
        self.addCleanup(proibir_revisao())
        self.enterContext(patch.object(sys,"path",[str(APP),*sys.path]))
        self.enterContext(patch.dict(sys.modules))
        self.m=importlib.import_module("radar_autonomo")
        self.modelo=importlib.import_module("ofertas_catalogo")
        self.campos=importlib.import_module("persistencia_observacoes")._CAMPOS
        self.config={area:"MLB"+str(990010+i) for i,area in enumerate(self.m.AREAS)}
        self.t0=datetime(2026,10,1,12,tzinfo=timezone.utc)

    def ofertas(self):
        base=dict(nome="PRODUTO EXCLUSIVAMENTE FICTICIO",item_id="MLB990101",product_id="MLB990201",
            vendedor=991,variacao={"id":None},preco=150,moeda="BRL")
        dados=[(0,{}),(24,{"preco":130}),(30,{"preco":100}),
            (12,{"vendedor":992,"preco":125}),
            (10,{"variacao":{"id":7},"preco":115}),
            (35,{"product_id":"MLB990202","preco":90}),
            (8,{"item_id":"MLB990102","product_id":"MLB990203","vendedor":993,"preco":80})]
        return [{**base,**alteracoes,"observado_em":(self.t0+timedelta(hours=horas)).isoformat()}
            for horas,alteracoes in dados]

    def criar(self,versao=1,*,modo="DELETE",fase="PRONTO",bloqueio="",pendente=False,nome="base"):
        raiz=self.raiz/nome/"radar_autonomo"
        raiz.mkdir(parents=True)
        ofertas=self.ofertas()
        pacote=json.dumps({"ofertas":[ofertas[0]]},ensure_ascii=True) if pendente else None
        with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con:
            self.assertEqual(con.execute("PRAGMA journal_mode="+modo).fetchone()[0].upper(),modo)
            with con:
                con.execute("BEGIN IMMEDIATE")
                con.execute(self.m._HistoricoIsolado.SQL)
                con.execute(self.m._ESTADO)
                con.execute(self.m._RECENTES)
                con.execute("INSERT INTO agenda VALUES(1,?,5,1890000000.25,?,?,7,?)",
                    (json.dumps(self.config,sort_keys=True),fase,bloqueio,pacote))
                for oferta in ofertas:
                    data=datetime.fromisoformat(oferta["observado_em"])
                    r=self.modelo.criar_observacao_preco(oferta,agora=data)
                    con.execute("INSERT INTO observacoes_preco ("+", ".join(self.campos)+") VALUES ("+
                        ", ".join("?" for _ in self.campos)+")",tuple(r[k] for k in self.campos))
                con.executemany("INSERT INTO recentes VALUES(?,?)",[("MLB990201",10.25),("MLB990202",20.5)])
                if versao>=2:
                    con.execute(self.m._ACOMPANHAMENTOS)
                    # Estado anterior arbitrário válido: a migração não deve replanejá-lo.
                    o=ofertas[-1]
                    con.execute("INSERT INTO acompanhamentos VALUES(?,?,?,?,?,?,?,?,?)",
                        (self.m._chave_acompanhamento(o),o["item_id"],o["vendedor"],None,
                         o["product_id"],"games",1890000123.5,1889990000.5,o["observado_em"]))
                if versao>=3:
                    con.execute(self.m._RECONCILIACOES)
                    con.execute("INSERT INTO reconciliacoes VALUES(1,?,'EM_COLETA','interrupcao_incerta',?)",
                        (self.t0.isoformat(),"CONCLUSAO_E_PERMISSOES_CONFERIDAS"))
                con.execute(f"PRAGMA application_id={self.m._APP}")
                con.execute(f"PRAGMA user_version={versao}")
        (raiz/".radar-v1").write_bytes(self.m._MARCA)
        return raiz

    def estado(self,raiz,*,recuperar=False):
        # RW só é usado para a recuperação de hot journal de um processo de teste
        # morto; não chama código de migração nem cria banco se ele não existir.
        with closing(sqlite3.connect((raiz/"radar.sqlite3").as_uri()+
                ("?mode=rw" if recuperar else "?mode=ro"),uri=True)) as con:
            objetos=con.execute("SELECT name,type,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name").fetchall()
            tabelas={r[0] for r in objetos if r[1]=="table"}
            dados={t:con.execute("SELECT * FROM "+t+" ORDER BY 1").fetchall()
                for t in ("agenda","observacoes_preco","recentes","acompanhamentos","reconciliacoes") if t in tabelas}
            return dict(versao=con.execute("PRAGMA user_version").fetchone()[0],
                app=con.execute("PRAGMA application_id").fetchone()[0],objetos=objetos,dados=dados,
                marca=(raiz/".radar-v1").read_bytes())

    def exigir_antigos(self,antes,depois):
        for tabela,linhas in antes["dados"].items(): self.assertEqual(depois["dados"][tabela],linhas,tabela)
        self.assertEqual(depois["marca"],antes["marca"])
        self.assertEqual(depois["app"],antes["app"])

    def test_v1_v3_preserva_todos_os_estados_e_identidades_delete_wal(self):
        estados=(("PRONTO","",False),("EM_COLETA","",False),
            ("PENDENTE_IMPORTACAO","acesso_negado",True),("PRONTO","worker_inconclusivo",True))
        for modo in ("DELETE","WAL"):
            for i,(fase,bloqueio,pendente) in enumerate(estados):
                with self.subTest(modo=modo,fase=fase,bloqueio=bloqueio):
                    raiz=self.criar(1,modo=modo,fase=fase,bloqueio=bloqueio,pendente=pendente,nome=f"v1-{modo}-{i}")
                    antes=self.estado(raiz)
                    with self.m.abrir_radar(raiz,categorias=self.config) as h:
                        self.assertEqual(h.status()["fase"],fase)
                    depois=self.estado(raiz)
                    self.exigir_antigos(antes,depois)
                    self.assertEqual(depois["versao"],3)
                    self.assertEqual(depois["dados"]["reconciliacoes"],[])
                    acompanhamentos=depois["dados"]["acompanhamentos"]
                    self.assertEqual(len(acompanhamentos),4)
                    self.assertEqual({(r[1],r[2],r[3]) for r in acompanhamentos},
                        {(o["item_id"],o["vendedor"],o["variacao"]["id"]) for o in self.ofertas()})
                    for r in acompanhamentos: self.assertIsNone(r[5])  # Área legada não é inventada.
                    atual=next(r for r in acompanhamentos if r[1:4]==("MLB990101",991,None))
                    self.assertEqual(atual[4],"MLB990202")
                    self.assertEqual(atual[8],self.ofertas()[5]["observado_em"])

    def test_v2_v3_preserva_planejamento_intencao_bloqueio_e_pacote(self):
        for modo in ("DELETE","WAL"):
            with self.subTest(modo=modo):
                raiz=self.criar(2,modo=modo,fase="EM_COLETA",bloqueio="worker_nao_encerrado",pendente=True,nome=modo)
                antes=self.estado(raiz)
                with self.m.abrir_radar(raiz) as h:
                    self.assertTrue(h.status()["intencao_pendente"])
                    self.assertTrue(h.status()["requer_reconciliacao"])
                depois=self.estado(raiz)
                self.exigir_antigos(antes,depois)
                self.assertEqual(depois["versao"],3)
                self.assertEqual(depois["dados"]["reconciliacoes"],[])

    def test_v3_reabertura_nao_altera_capturas_decisoes_ou_agenda(self):
        for modo in ("DELETE","WAL"):
            with self.subTest(modo=modo):
                raiz=self.criar(3,modo=modo,fase="EM_COLETA",nome=modo)
                antes=self.estado(raiz)
                for _ in range(3):
                    with self.m.abrir_radar(raiz): pass
                    self.assertEqual(self.estado(raiz),antes)

    def test_reexecucao_apos_v1_e_v2_nao_duplica(self):
        for versao in (1,2):
            with self.subTest(versao=versao):
                raiz=self.criar(versao,nome=str(versao))
                with self.m.abrir_radar(raiz): pass
                depois=self.estado(raiz)
                for _ in range(3):
                    with self.m.abrir_radar(raiz): pass
                    self.assertEqual(self.estado(raiz),depois)

    def test_falhas_ddl_preenchimento_e_pragma_revertem_tudo(self):
        conectar=sqlite3.connect  # Preserva o conector protegido existente.
        etapas=((1,"CREATE TABLE acompanhamentos"),(1,"INSERT INTO acompanhamentos"),
            (1,"CREATE TABLE reconciliacoes"),(2,"CREATE TABLE reconciliacoes"),
            (2,"PRAGMA user_version=3"))
        for modo in ("DELETE","WAL"):
            for i,(versao,etapa) in enumerate(etapas):
                for depois in (False,True):
                    with self.subTest(modo=modo,etapa=etapa,depois=depois):
                        raiz=self.criar(versao,modo=modo,nome=f"{modo}-{i}-{depois}")
                        antes=self.estado(raiz); falhou=[]
                        class Conexao(sqlite3.Connection):
                            def execute(self,sql,parameters=()):
                                if sql.startswith(etapa) and not falhou:
                                    falhou.append(True)
                                    if depois: super().execute(sql,parameters)
                                    raise sqlite3.OperationalError("FICTICIO: ponto da migração")
                                return super().execute(sql,parameters)
                        def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
                        with patch("sqlite3.connect",side_effect=abrir),self.assertRaises(sqlite3.OperationalError):
                            with self.m.abrir_radar(raiz): pass
                        self.assertTrue(falhou)
                        self.assertEqual(self.estado(raiz),antes)
                        with self.m.abrir_radar(raiz): pass  # Recuperação sem reparo manual.
                        self.exigir_antigos(antes,self.estado(raiz))

    def test_falha_validacao_final_apos_ddl_reverte_versao_e_dados(self):
        for versao in (1,2):
            for modo in ("DELETE","WAL"):
                with self.subTest(versao=versao,modo=modo):
                    raiz=self.criar(versao,modo=modo,nome=f"{versao}-{modo}")
                    antes=self.estado(raiz)
                    original=self.m.HistoricoRadar.status
                    visto=[]
                    def falhar(h):
                        resultado=original(h)  # Primeiro comprova v3 válido e dados legíveis.
                        visto.append(h._conexao.execute("PRAGMA user_version").fetchone()[0])
                        raise ValueError("FICTICIO: validação final rejeitada")
                    with patch.object(self.m.HistoricoRadar,"status",autospec=True,side_effect=falhar),self.assertRaisesRegex(ValueError,"validação final"):
                        with self.m.abrir_radar(raiz): pass
                    self.assertEqual(visto,[3])
                    self.assertEqual(self.estado(raiz),antes)

    def test_configuracao_do_chamador_divergente_reverte_migracao(self):
        raiz=self.criar(2)
        antes=self.estado(raiz)
        divergente={**self.config,"games":"MLB999999"}
        with self.assertRaisesRegex(ValueError,"configuracao_radar_divergente"):
            with self.m.abrir_radar(raiz,categorias=divergente): pass
        self.assertEqual(self.estado(raiz),antes)

    def test_uma_transacao_e_um_commit_apos_validacao_final(self):
        conectar=sqlite3.connect
        for versao in (1,2):
            with self.subTest(versao=versao):
                raiz=self.criar(versao,nome=f"trace-{versao}")
                comandos=[]
                def abrir(*a,**kw):
                    con=conectar(*a,**kw)
                    con.set_trace_callback(comandos.append)
                    return con
                with patch("sqlite3.connect",side_effect=abrir):
                    with self.m.abrir_radar(raiz): pass
                self.assertEqual(sum(c=="BEGIN IMMEDIATE" for c in comandos),1)
                self.assertEqual(sum(c=="COMMIT" for c in comandos),1)
                indice_commit=comandos.index("COMMIT")
                indice_validacao=next(i for i,c in enumerate(comandos) if c.startswith("SELECT COALESCE(MAX(id),0)"))
                self.assertLess(indice_validacao,indice_commit)
                self.assertTrue(any(c=="PRAGMA user_version=3" for c in comandos[:indice_validacao]))

    def test_commit_incerto_deixa_somente_estado_antigo_ou_v3_completo(self):
        conectar=sqlite3.connect
        for versao in (1,2):
            for modo in ("DELETE","WAL"):
                for depois in (False,True):
                    with self.subTest(versao=versao,modo=modo,depois=depois):
                        raiz=self.criar(versao,modo=modo,nome=f"commit-{versao}-{modo}-{depois}")
                        antes=self.estado(raiz); falhou=[]
                        class Conexao(sqlite3.Connection):
                            def __exit__(self,tipo,valor,tb):
                                if tipo is None and not falhou:
                                    versao_atual=self.execute("PRAGMA user_version").fetchone()[0]
                                    if versao_atual==3:
                                        falhou.append(True)
                                        if depois: super().__exit__(tipo,valor,tb)
                                        else: self.rollback()
                                        raise sqlite3.OperationalError("FICTICIO: confirmação do commit perdida")
                                return super().__exit__(tipo,valor,tb)
                        def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
                        with patch("sqlite3.connect",side_effect=abrir),self.assertRaises(sqlite3.OperationalError):
                            with self.m.abrir_radar(raiz): pass
                        self.assertTrue(falhou)
                        atual=self.estado(raiz)
                        if depois:
                            self.assertEqual(atual["versao"],3)
                            self.exigir_antigos(antes,atual)
                        else: self.assertEqual(atual,antes)
                        with self.m.abrir_radar(raiz): pass
                        final=self.estado(raiz)
                        self.assertEqual(final["versao"],3)
                        self.exigir_antigos(antes,final)
                        if depois: self.assertEqual(final,atual)

    def test_marca_invalida_recusada_antes_de_abrir_sqlite(self):
        raiz=self.criar(1)
        (raiz/".radar-v1").write_bytes(b"X"*len(self.m._MARCA))
        with patch("sqlite3.connect",side_effect=AssertionError("não abrir SQLite")) as conectar:
            with self.assertRaisesRegex(ValueError,"armazenamento_radar_nao_reconhecido"):
                with self.m.abrir_radar(raiz): pass
        conectar.assert_not_called()

    def test_app_esquema_ou_versao_desconhecidos_nao_sao_reparados(self):
        for defeito in ("app","esquema","versao"):
            with self.subTest(defeito=defeito):
                raiz=self.criar(2,nome=defeito)
                with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con,con:
                    if defeito=="app": con.execute("PRAGMA application_id=123")
                    elif defeito=="versao": con.execute("PRAGMA user_version=99")
                    else: con.execute("CREATE TABLE desconhecida(id)")
                antes=self.estado(raiz)
                with self.assertRaisesRegex(ValueError,"esquema_radar_incompativel|banco_nao_e_historico_radar"):
                    with self.m.abrir_radar(raiz): pass
                self.assertEqual(self.estado(raiz),antes)

    def test_interrupcao_python_durante_preenchimento_reverte(self):
        raiz=self.criar(1)
        antes=self.estado(raiz)
        with patch.object(self.m.HistoricoRadar,"_acompanhar",side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
            with self.m.abrir_radar(raiz): pass
        self.assertEqual(self.estado(raiz),antes)
        with self.m.abrir_radar(raiz): pass
        self.exigir_antigos(antes,self.estado(raiz))

    def filho(self,raiz,codigo,*args):
        bootstrap=(f"import sys;sys.path.insert(0,{str(APP)!r});\n"
            "from test_migracao_radar_v3 import proibir_revisao\n"
            "_sem_revisao=proibir_revisao()\n")
        return subprocess.run([sys.executable,"-B","-c",bootstrap+codigo,str(raiz),*args],
            capture_output=True,text=True,encoding="utf-8",timeout=30,env=dict(os.environ))

    def test_queda_abrupta_antes_do_commit_e_reinicio_delete_wal(self):
        codigo="""import os,sqlite3
from radar_autonomo import abrir_radar
conectar=sqlite3.connect
etapa=sys.argv[2]
class Conexao(sqlite3.Connection):
 def execute(self,sql,parameters=()):
  r=super().execute(sql,parameters)
  if sql.startswith(etapa): os._exit(86)
  return r
sqlite3.connect=lambda *a,**kw:conectar(*a,**{**kw,'factory':Conexao})
with abrir_radar(sys.argv[1]): pass
"""
        for modo in ("DELETE","WAL"):
            for i,etapa in enumerate(("CREATE TABLE acompanhamentos","INSERT INTO acompanhamentos","PRAGMA user_version=3")):
                with self.subTest(modo=modo,etapa=etapa):
                    raiz=self.criar(1,modo=modo,nome=f"crash-{modo}-{i}")
                    antes=self.estado(raiz)
                    r=self.filho(raiz,codigo,etapa)
                    self.assertEqual(r.returncode,86,r.stderr)
                    self.assertEqual(self.estado(raiz,recuperar=True),antes)
                    with self.m.abrir_radar(raiz): pass
                    self.exigir_antigos(antes,self.estado(raiz))

    def test_queda_depois_do_commit_reabre_v3_sem_repetir(self):
        raiz=self.criar(2)
        antes=self.estado(raiz)
        codigo="""import os,sqlite3
from radar_autonomo import abrir_radar
conectar=sqlite3.connect
class Conexao(sqlite3.Connection):
 def __exit__(self,tipo,valor,tb):
  r=super().__exit__(tipo,valor,tb)
  if tipo is None: os._exit(86)
  return r
sqlite3.connect=lambda *a,**kw:conectar(*a,**{**kw,'factory':Conexao})
with abrir_radar(sys.argv[1]): pass
"""
        r=self.filho(raiz,codigo)
        self.assertEqual(r.returncode,86,r.stderr)
        depois=self.estado(raiz,recuperar=True)
        self.assertEqual(depois["versao"],3)
        self.exigir_antigos(antes,depois)
        with self.m.abrir_radar(raiz): pass
        self.assertEqual(self.estado(raiz),depois)

    def test_duas_instancias_nao_migram_simultaneamente(self):
        raiz=self.criar(1)
        antes=self.estado(raiz)
        chegou,continuar=threading.Event(),threading.Event()
        original=self.m.HistoricoRadar._acompanhar
        def pausar(h,*a,**kw):
            if not chegou.is_set():
                chegou.set()
                if not continuar.wait(10): raise AssertionError("Migração não liberada")
            return original(h,*a,**kw)
        def migrar():
            with self.m.abrir_radar(raiz): pass
        with patch.object(self.m.HistoricoRadar,"_acompanhar",autospec=True,side_effect=pausar):
            with ThreadPoolExecutor(max_workers=1) as executor:
                futuro=executor.submit(migrar)
                try:
                    self.assertTrue(chegou.wait(10))
                    with self.assertRaisesRegex(ValueError,"radar_ja_em_execucao"):
                        with self.m.abrir_radar(raiz): pass
                finally: continuar.set()
                futuro.result(timeout=10)
        self.exigir_antigos(antes,self.estado(raiz))

    def test_lock_entre_processos_impede_migracao(self):
        raiz=self.criar(2)
        antes=self.estado(raiz)
        codigo="""from radar_autonomo import abrir_radar
try:
 with abrir_radar(sys.argv[1]): pass
except ValueError as erro:
 if str(erro)!='radar_ja_em_execucao': raise
 print('LOCK_CONFIRMADO')
else: raise AssertionError('Migração ignorou o lock')
"""
        with self.m._exclusivo(raiz): r=self.filho(raiz,codigo)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(r.stdout.strip(),"LOCK_CONFIRMADO")
        self.assertEqual(self.estado(raiz),antes)

    def test_backup_sqlite_inclui_wal_e_restauracao_nao_perde_linhas(self):
        raiz=self.criar(2,modo="WAL")
        destino=self.raiz/"copia"/"radar_autonomo"
        destino.mkdir(parents=True)
        with closing(sqlite3.connect(raiz/"radar.sqlite3")) as origem:
            origem.execute("PRAGMA wal_autocheckpoint=0")
            with origem: origem.execute("UPDATE agenda SET falhas=9")
            origem.execute("BEGIN DEFERRED")
            self.assertEqual(origem.execute("SELECT falhas FROM agenda").fetchone()[0],9)
            self.assertTrue(Path(str(raiz/"radar.sqlite3")+"-wal").is_file())
            antes=self.estado(raiz)
            with closing(sqlite3.connect(destino/"radar.sqlite3")) as copia:
                origem.backup(copia)
            origem.rollback()
        (destino/".radar-v1").write_bytes((raiz/".radar-v1").read_bytes())
        self.assertEqual(self.estado(destino),antes)
        with self.m.abrir_radar(destino): pass
        self.exigir_antigos(antes,self.estado(destino))

    def test_configuracao_invalida_bloqueada_sem_parametro(self):
        raiz=self.criar(2)
        with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con,con:
            con.execute("UPDATE agenda SET configuracao=?",("JSON_PUBLICO_FICTICIO_INVALIDO",))
        antes=self.estado(raiz)
        with self.assertRaisesRegex(ValueError,"configuracao_persistida_radar_invalida"):
            with self.m.abrir_radar(raiz): pass
        self.assertEqual(self.estado(raiz),antes)

    def test_pacote_invalido_bloqueado_sem_alterar_dados(self):
        raiz=self.criar(1,fase="PENDENTE_IMPORTACAO",pendente=True)
        with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con,con:
            con.execute("UPDATE agenda SET pendente=?",("PACOTE_FICTICIO_INVALIDO",))
        antes=self.estado(raiz)
        with self.assertRaisesRegex(ValueError,"pacote_pendente_radar_invalido"):
            with self.m.abrir_radar(raiz): pass
        self.assertEqual(self.estado(raiz),antes)

    def rejeitar_antes_ddl(self,raiz,coluna,conteudo,codigo):
        with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con,con:
            con.execute("UPDATE agenda SET "+coluna+"=?",(conteudo,))
        antes=self.estado(raiz)
        conectar=sqlite3.connect
        comandos=[]
        def abrir(*a,**kw):
            con=conectar(*a,**kw)
            con.set_trace_callback(comandos.append)
            return con
        with patch("sqlite3.connect",side_effect=abrir),self.assertRaisesRegex(ValueError,codigo):
            with self.m.abrir_radar(raiz): pass
        self.assertFalse(any(c.lstrip().upper().startswith(("CREATE ","INSERT ","UPDATE ","ALTER ","DROP ")) for c in comandos))
        self.assertEqual(self.estado(raiz),antes)

    def test_configuracoes_invalidas_v1_v2_v3_delete_wal(self):
        casos=["{", "[]", '{"informatica":"MLB1","informatica":"MLB2"}',
            json.dumps({"informatica":"MLB1"}),json.dumps({**self.config,"games":"INVALIDO"}),
            json.dumps({**self.config,"games":self.config["casa"]}),
            json.dumps({**self.config,"games":True})]
        for versao in (1,2,3):
            for modo in ("DELETE","WAL"):
                for i,conteudo in enumerate(casos):
                    with self.subTest(versao=versao,modo=modo,caso=i):
                        raiz=self.criar(versao,modo=modo,nome=f"config-{versao}-{modo}-{i}")
                        self.rejeitar_antes_ddl(raiz,"configuracao",conteudo,"configuracao_persistida_radar_invalida")

    def test_pacotes_invalidos_sem_executar_importacao(self):
        oferta=self.ofertas()[0]
        casos=["{","[]",json.dumps({"ofertas":{}}),json.dumps({"ofertas":[],"aprovar":True}),
            json.dumps({"ofertas":[{**oferta,"preco":-1}]}),
            json.dumps({"ofertas":[{**oferta,"vendedor":"991"}]}),
            json.dumps({"ofertas":[{**oferta,"observado_em":"2026-10-01T12:00:00"}]}),
            json.dumps({"ofertas":[{**oferta,"variacao":{}}]}),
            json.dumps({"ofertas":[{**oferta,"publicacao_autorizada":True}]}),
            json.dumps({"ofertas":[oferta],"ordem_revisao":[True]}),
            json.dumps({"ofertas":[oferta,{**oferta,"preco":1}]}),
            json.dumps({"ofertas":[oferta]*4})]
        for versao in (1,2,3):
            for i,conteudo in enumerate(casos):
                with self.subTest(versao=versao,caso=i):
                    raiz=self.criar(versao,nome=f"pacote-{versao}-{i}",fase="PENDENTE_IMPORTACAO")
                    self.rejeitar_antes_ddl(raiz,"pendente",conteudo,"pacote_pendente_radar_invalido")

    def test_formatos_reconhecidos_aceitam_capturas_antigas_sem_regravar(self):
        for versao in (1,2,3):
            for ordem in (False,True):
                with self.subTest(versao=versao,ordem=ordem):
                    raiz=self.criar(versao,nome=f"legado-{versao}-{ordem}",fase="EM_COLETA",pendente=True)
                    pacote={"ofertas":self.ofertas()[:2]}
                    if ordem: pacote["ordem_revisao"]=[1,0]
                    with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con,con:
                        con.execute("UPDATE agenda SET pendente=?",(json.dumps(pacote),))
                    antes=self.estado(raiz)
                    with self.m.abrir_radar(raiz): pass
                    self.exigir_antigos(antes,self.estado(raiz))

    def test_revalidacao_final_reverte_mutacao_de_metadados_apos_ddl(self):
        original=self.m.HistoricoRadar.status
        for coluna,codigo in (("configuracao","configuracao_persistida_radar_invalida"),
                ("pendente","pacote_pendente_radar_invalido")):
            for modo in ("DELETE","WAL"):
                with self.subTest(coluna=coluna,modo=modo):
                    raiz=self.criar(1,modo=modo,nome=f"final-{coluna}-{modo}")
                    antes=self.estado(raiz); alterou=[]
                    def modificar(h):
                        self.assertEqual(h._conexao.execute("PRAGMA user_version").fetchone()[0],3)
                        h._conexao.execute("UPDATE agenda SET "+coluna+"=?",("FICTICIO_INVALIDO",))
                        alterou.append(True)
                        return original(h)
                    with patch.object(self.m.HistoricoRadar,"status",autospec=True,side_effect=modificar):
                        with self.assertRaisesRegex(ValueError,codigo):
                            with self.m.abrir_radar(raiz): pass
                    self.assertTrue(alterou)
                    self.assertEqual(self.estado(raiz),antes)


if __name__=="__main__": unittest.main()

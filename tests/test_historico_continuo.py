"""Histórico contínuo: somente dados fictícios e SQLite temporário protegido."""
from copy import deepcopy
import contextlib
from datetime import timedelta
import importlib
import io
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_auditoria_historico_precos as fixtures
import test_modalidades_radar as coleta_fixtures


class HistoricoContinuoTest(unittest.TestCase):
    def setUp(self):
        self.b = fixtures.AuditoriaHistoricoPrecosTest()
        self.b.setUp()
        self.addCleanup(self.b.doCleanups)
        self.f, self.m, self.fila = self.b.f, self.b.m, self.b.fila
        self.raiz = self.f.dir.parent

    def test_pacote_confirmado_nao_pode_ser_sobrescrito(self):
        with self.f.abrir() as h:
            h._salvar_pendente(self.b.pacote([self.b.oferta()]),self.b.t0.timestamp())
            antes=h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0]
            with self.assertRaisesRegex(ValueError,"pendente_nao_pode_ser_sobrescrita"):
                h._salvar_pendente(self.b.pacote([self.b.oferta(item_id="MLB999999")]),self.b.t0.timestamp())
            self.assertEqual(h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0],antes)
            self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM observacoes_preco").fetchone()[0],1)

    def test_recupera_checkpoint_antigo_com_fase_pronto_sem_coleta(self):
        with self.f.abrir() as h:
            h._salvar_pendente(self.b.pacote([self.b.oferta()]),self.b.t0.timestamp())
            with h._conexao: h._conexao.execute("UPDATE agenda SET fase='PRONTO'")
        with self.f.abrir() as h:
            r=h.executar_se_devido(fila=self.fila,coletar=lambda *a,**kw:self.fail("sem rede"),
                habilitado=True,agora=self.b.t0.timestamp())
            self.assertEqual(r["estado"],"IMPORTACAO_RECUPERADA")
            self.assertIsNone(h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0])
        self.assertEqual(len(self.fila.listar()),1)

    def test_importacao_repetida_preserva_decisao_e_captura(self):
        with self.f.abrir() as h:
            h._salvar_pendente(self.b.pacote([self.b.oferta()]),self.b.t0.timestamp())
            importar=self.fila.adicionar_coleta
            def falhar(pacote, **opcoes):
                importar(pacote, **opcoes)
                raise sqlite3.OperationalError("FICTICIO: confirmação local perdida")
            with patch.object(self.fila,"adicionar_coleta",side_effect=falhar),self.assertRaises(sqlite3.OperationalError):
                h._importar_pendente(self.fila)
        aprovada=self.f.f.aprovar(self.fila,1)
        with self.f.abrir() as h:
            h.executar_se_devido(fila=self.fila,coletar=lambda *a,**kw:self.fail("sem rede"),habilitado=True)
            self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM observacoes_preco").fetchone()[0],1)
        self.assertEqual(self.fila.ficha(1),aprovada)

    def test_falhas_sql_revertem_cada_etapa_antes_do_commit_delete_wal(self):
        conectar=sqlite3.connect  # Conector já protegido pelo fixture.
        etapas=("INSERT INTO observacoes_preco", "INSERT INTO recentes", "INSERT INTO acompanhamentos",
            "UPDATE agenda SET fase='PENDENTE_IMPORTACAO'")
        for modo in ("DELETE","WAL"):
            for indice,etapa in enumerate(etapas):
                with self.subTest(modo=modo,etapa=etapa):
                    self.f.dir=self.raiz/f"falha-{modo}-{indice}"/"radar_autonomo"
                    armado=[False]; falhou=[False]
                    class Conexao(sqlite3.Connection):
                        def execute(self,sql,parameters=()):
                            if armado[0] and not falhou[0] and sql.startswith(etapa):
                                falhou[0]=True
                                raise sqlite3.OperationalError("FICTICIO: etapa interrompida")
                            return super().execute(sql,parameters)
                    def abrir(*a,**kw):
                        return conectar(*a,**{**kw,"factory":Conexao})
                    with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
                        h._conexao.execute("PRAGMA journal_mode="+modo)
                        armado[0]=True
                        self.assertEqual(self.b.ciclo(h,0,[self.b.oferta()])["estado"],"ADIADO")
                        self.assertTrue(falhou[0])
                        for tabela in ("observacoes_preco","recentes","acompanhamentos"):
                            self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM "+tabela).fetchone()[0],0)
                        self.assertIsNone(h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0])
                    with self.f.abrir() as h: self.assertEqual(h.status()["fase"],"PRONTO")

    def test_falha_antes_ou_depois_do_commit_tem_recuperacao_conservadora(self):
        conectar=sqlite3.connect
        for modo in ("DELETE","WAL"):
            for depois in (False,True):
                with self.subTest(modo=modo,depois=depois):
                    self.f.dir=self.raiz/f"commit-{modo}-{depois}"/"radar_autonomo"
                    armado=[False]; pendente=[False]; falhou=[False]
                    class Conexao(sqlite3.Connection):
                        def execute(self,sql,parameters=()):
                            if armado[0] and sql.startswith("UPDATE agenda SET fase='PENDENTE_IMPORTACAO'"):
                                pendente[0]=True
                            return super().execute(sql,parameters)
                        def __exit__(self,tipo,valor,tb):
                            if pendente[0] and not falhou[0] and tipo is None:
                                falhou[0]=True
                                if depois: super().__exit__(tipo,valor,tb)
                                else: self.rollback()
                                raise sqlite3.OperationalError("FICTICIO: resultado do commit")
                            return super().__exit__(tipo,valor,tb)
                    def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
                    with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
                        h._conexao.execute("PRAGMA journal_mode="+modo)
                        armado[0]=True
                        self.assertEqual(self.b.ciclo(h,0,[self.b.oferta()])["estado"],"ADIADO")
                        self.assertTrue(falhou[0])
                    with self.f.abrir() as h:
                        self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM observacoes_preco").fetchone()[0],int(depois))
                        if depois:
                            self.assertEqual(h.status()["fase"],"PENDENTE_IMPORTACAO")
                            self.assertEqual(h.executar_se_devido(fila=self.fila,
                                coletar=lambda *a,**kw:self.fail("não repetir coleta"),habilitado=True)["estado"],"IMPORTACAO_RECUPERADA")

    def test_falha_ao_limpar_checkpoint_depois_da_revisao_reexecuta_so_importacao(self):
        conectar=sqlite3.connect
        falhou=[False]
        class Conexao(sqlite3.Connection):
            def execute(self,sql,parameters=()):
                if sql.startswith("UPDATE agenda SET fase='PRONTO',pendente=NULL") and not falhou[0]:
                    falhou[0]=True
                    raise sqlite3.OperationalError("FICTICIO: confirmação da importação")
                return super().execute(sql,parameters)
        def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
        with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
            with self.assertRaises(sqlite3.OperationalError): self.b.ciclo(h,0,[self.b.oferta()])
            self.assertTrue(falhou[0])
            self.assertEqual(len(self.fila.listar()),1)
            self.assertEqual(h.status()["fase"],"PENDENTE_IMPORTACAO")
        with self.f.abrir() as h:
            self.assertEqual(h.executar_se_devido(fila=self.fila,coletar=lambda *a,**kw:self.fail("sem rede"),
                habilitado=True)["estado"],"IMPORTACAO_RECUPERADA")
            self.assertEqual(len(self.fila.listar()),1)

    def test_commit_da_limpeza_incerto_nao_perde_revisao_nem_duplica_capturas(self):
        conectar=sqlite3.connect
        for modo in ("DELETE","WAL"):
            for depois in (False,True):
                with self.subTest(modo=modo,depois=depois):
                    self.f.dir=self.raiz/f"limpeza-{modo}-{depois}"/"radar_autonomo"
                    limpar=[False]; falhou=[False]
                    class Conexao(sqlite3.Connection):
                        def execute(self,sql,parameters=()):
                            if sql.startswith("UPDATE agenda SET fase='PRONTO',pendente=NULL"): limpar[0]=True
                            return super().execute(sql,parameters)
                        def __exit__(self,tipo,valor,tb):
                            if limpar[0] and not falhou[0] and tipo is None:
                                falhou[0]=True
                                if depois: super().__exit__(tipo,valor,tb)
                                else: self.rollback()
                                raise sqlite3.OperationalError("FICTICIO: commit da limpeza")
                            return super().__exit__(tipo,valor,tb)
                    def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
                    with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
                        h._conexao.execute("PRAGMA journal_mode="+modo)
                        with self.assertRaises(sqlite3.OperationalError): self.b.ciclo(h,0,[self.b.oferta()])
                        self.assertTrue(falhou[0])
                    with self.f.abrir() as h:
                        r=h.executar_se_devido(fila=self.fila,coletar=lambda *a,**kw:self.fail("sem rede"),
                            habilitado=True,agora=self.b.t0.timestamp()+1)
                        self.assertEqual(r["estado"],"AGUARDANDO" if depois else "IMPORTACAO_RECUPERADA")
                        self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM observacoes_preco").fetchone()[0],1)
                        self.assertEqual(len(self.fila.listar()),1)

    def test_diagnostico_expoe_total_e_anteriores_sem_confundir_ausencia_de_queda(self):
        self.fila.adicionar(self.b.oferta())
        with self.f.abrir() as h:
            r=h.oportunidades(self.fila)[0]
            self.assertEqual(r["motivo"],"historico_observado_insuficiente")
            self.assertEqual(r["diagnostico"]["motivo_insuficiencia"],"sem_observacoes_persistidas")
            self.assertIsNone(r["diagnostico"]["preco_atual_observado"])
            for horas,preco in ((0,150),(24,130),(30,100)): self.b.gravar(h,horas,preco)
            d=h.oportunidades(self.fila)[0]["diagnostico"]
            self.assertEqual(d["quantidade_observacoes"],3)
            self.assertEqual(d["dias_distintos"],2)
            self.assertEqual(d["quantidade_anteriores_comparaveis"],2)
            self.assertEqual(d["intervalo_observacoes_horas"],30)
            self.assertEqual(d["intervalo_anteriores_horas"],24)
            self.assertEqual(d["menor_preco_observado"],100)
            self.assertEqual(d["menor_preco_anterior"],130)
            self.assertEqual(d["preco_atual_observado"],100)
            self.assertEqual(d["primeira_observacao"],self.b.oferta()["observado_em"])
            self.assertEqual(d["ultima_observacao"],self.b.oferta(30)["observado_em"])
            self.assertIsNone(d["motivo_insuficiencia"])

    def test_motivos_insuficiencia_distinguem_contagem_dias_e_intervalo(self):
        with self.f.abrir() as h:
            self.b.gravar(h,0)
            def motivo(atual): return h.diagnosticar_observado(atual)["diagnostico"]["motivo_insuficiencia"]
            self.assertEqual(motivo(self.b.oferta(1)),"menos_de_duas_observacoes_anteriores")
            self.b.gravar(h,6)
            self.assertEqual(motivo(self.b.oferta(7)),"dias_anteriores_insuficientes")
            self.b.gravar(h,12)
            self.assertEqual(motivo(self.b.oferta(13)),"intervalo_anterior_menor_24h")

    def test_ultima_captura_nao_mistura_vendedor_variacao_ou_produto_anterior(self):
        self.fila.adicionar(self.b.oferta())
        with self.f.abrir() as h:
            self.b.gravar(h,0,150)
            self.b.gravar(h,24,140)
            self.b.gravar(h,30,100)
            self.b.gravar(h,31,10,vendedor=200)
            self.b.gravar(h,32,20,variacao=dict(id=7))
            self.assertEqual(h.oportunidades(self.fila)[0]["preco"],100)
            self.b.gravar(h,33,90,product_id="MLB777777")
            r=h.oportunidades(self.fila)[0]
            self.assertEqual(r["preco"],90)
            self.assertEqual(r["product_id"],"MLB777777")
            self.assertFalse(r["comparacao"]["historico_observado_suficiente"])

    def test_oportunidade_recente_nao_reaprova_nem_muda_snapshot_humano(self):
        self.fila.adicionar(self.b.oferta(0,150))
        aprovada=self.f.f.aprovar(self.fila,1)
        with self.f.abrir() as h:
            for horas,preco in ((0,150),(24,140),(30,100)): self.b.gravar(h,horas,preco)
            r=h.oportunidades(self.fila)[0]
            self.assertTrue(r["revisao_desatualizada"])
            self.assertEqual(r["snapshot_revisao"]["contexto"],aprovada["contexto"])
            self.assertEqual(r["snapshot_revisao"]["preco"],150)
            self.assertFalse(r["publicacao_autorizada"])
            self.assertFalse(r["comparacao"]["desconto_comercial_comprovado"])
        self.assertEqual(self.fila.ficha(1),aprovada)

    def test_revisita_sobrevive_reinicio_com_rotacao_das_oito_categorias(self):
        chamadas=[]
        def coletar(area,categoria,*,produtos_recentes,revisita=None):
            chamadas.append((area,revisita))
            return self.b.pacote([self.b.oferta(observado_em=self.b.agora.isoformat())] if len(chamadas)==1 or revisita else [])
        for i in range(25):
            self.b.agora=self.b.t0+timedelta(seconds=900*i)
            with self.f.abrir() as h:
                r=h.executar_se_devido(fila=self.fila,coletar=coletar,habilitado=True,agora=self.b.agora.timestamp())
                self.assertEqual(r["estado"],"COLETADO")
        self.assertEqual([a for a,_ in chamadas[:8]],list(self.m.AREAS))
        self.assertEqual(chamadas[-1][0],"informatica")
        self.assertEqual(chamadas[-1][1]["item_id"],self.b.oferta()["item_id"])
        self.assertEqual(sum(r is not None for _,r in chamadas),1)
        with self.f.abrir() as h:
            self.assertEqual(len(h.listar(self.b.oferta(),grau_verificacao="OBSERVADO")),2)

    def test_replay_nao_adia_revisita_e_identidades_sao_independentes(self):
        with self.f.abrir() as h:
            self.b.gravar(h,0)
            self.b.gravar(h,0,variacao=dict(id=7))
            self.b.gravar(h,0,vendedor=200)
            antes=h._conexao.execute("SELECT chave,proxima FROM acompanhamentos ORDER BY chave").fetchall()
            h._salvar_pendente(self.b.pacote([self.b.oferta()]),self.b.t0.timestamp()+900)
            self.assertEqual(h._conexao.execute("SELECT chave,proxima FROM acompanhamentos ORDER BY chave").fetchall(),antes)
            self.assertEqual(len(antes),3)

    def test_revisita_prioriza_identidade_sem_cobertura_historica(self):
        with self.f.abrir() as h:
            self.b.gravar(h,0,150)
            for horas in (0,24,30): self.b.gravar(h,horas,100,item_id="MLB777777")
            with h._conexao: h._conexao.execute("UPDATE acompanhamentos SET proxima=0")
            r=h._selecionar_revisita("informatica",(self.b.t0+timedelta(hours=40)).timestamp())
            self.assertEqual(r["item_id"],self.b.oferta()["item_id"])

    def test_revisita_403_bloqueia_sem_tentar_outro_anuncio(self):
        chamadas=[]
        with self.f.abrir() as h:
            self.b.gravar(h,0)
            def coletar(*a,**kw):
                chamadas.append(kw)
                self.assertIsNotNone(kw["revisita"])
                return dict(self.b.pacote([]),sucesso=False,http_status=403,motivo="http_403")
            t=(self.b.t0+timedelta(hours=6)).timestamp()
            self.assertEqual(h.executar_se_devido(fila=self.fila,coletar=coletar,habilitado=True,agora=t)["estado"],"BLOQUEADO")
        with self.f.abrir() as h:
            self.assertEqual(h.executar_se_devido(fila=self.fila,coletar=coletar,habilitado=True,agora=t+86400)["estado"],"BLOQUEADO")
        self.assertEqual(len(chamadas),1)

    def test_base_v1_reconhecida_atualiza_aditivamente_e_preserva_observacoes(self):
        with self.f.abrir() as h:
            self.b.gravar(h,0)
            antes=h._conexao.execute("SELECT * FROM observacoes_preco").fetchall()
            with h._conexao:
                h._conexao.execute("DROP TABLE acompanhamentos")  # Só fixture temporário legado.
                h._conexao.execute("DROP TABLE reconciliacoes")
                h._conexao.execute("PRAGMA user_version=1")
        with self.f.abrir() as h:
            self.assertEqual(h._conexao.execute("PRAGMA user_version").fetchone()[0],3)
            self.assertEqual(h._conexao.execute("SELECT * FROM observacoes_preco").fetchall(),antes)
            self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM acompanhamentos").fetchone()[0],1)

    def test_base_v1_incompativel_bloqueia_antes_de_ddl(self):
        with self.f.abrir() as h:
            with h._conexao:
                h._conexao.execute("DROP TABLE acompanhamentos")
                h._conexao.execute("DROP TABLE reconciliacoes")
                h._conexao.execute("PRAGMA user_version=1")
                h._conexao.execute("CREATE TABLE desconhecida(id)")
        with self.assertRaisesRegex(ValueError,"esquema_radar_incompativel"):
            with self.f.abrir(): pass
        with sqlite3.connect(self.f.dir/"radar.sqlite3") as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0],1)
            self.assertFalse(con.execute("SELECT name FROM sqlite_master WHERE name='acompanhamentos'").fetchall())

    def test_atualizacao_v1_falha_no_preenchimento_reverte_ddl_e_versao(self):
        with self.f.abrir() as h:
            self.b.gravar(h,0)
            antes=h._conexao.execute("SELECT * FROM observacoes_preco").fetchall()
            with h._conexao:
                h._conexao.execute("DROP TABLE acompanhamentos")
                h._conexao.execute("DROP TABLE reconciliacoes")
                h._conexao.execute("PRAGMA user_version=1")
        with patch.object(self.m.HistoricoRadar,"_acompanhar",side_effect=sqlite3.OperationalError("FICTICIO")):
            with self.assertRaises(sqlite3.OperationalError):
                with self.f.abrir(): pass
        with sqlite3.connect(self.f.dir/"radar.sqlite3") as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0],1)
            self.assertFalse(con.execute("SELECT name FROM sqlite_master WHERE name='acompanhamentos'").fetchall())
            self.assertEqual(con.execute("SELECT * FROM observacoes_preco").fetchall(),antes)

    def test_atualizacao_v1_nao_confirma_se_validacao_final_falhar(self):
        with self.f.abrir() as h:
            with h._conexao:
                h._conexao.execute("DROP TABLE acompanhamentos")
                h._conexao.execute("DROP TABLE reconciliacoes")
                h._conexao.execute("PRAGMA user_version=1")
                h._conexao.execute("UPDATE agenda SET fase='INVALIDA_FICTICIA'")
        with self.assertRaisesRegex(ValueError,"estado_radar_invalido"):
            with self.f.abrir(): pass
        with sqlite3.connect(self.f.dir/"radar.sqlite3") as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0],1)
            self.assertFalse(con.execute("SELECT name FROM sqlite_master WHERE name='acompanhamentos'").fetchall())

    def test_cli_oportunidades_exibe_diagnostico_sem_configuracao_secreta(self):
        self.fila.adicionar(self.b.oferta())
        with self.f.abrir() as h: self.b.gravar(h,0)
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.m.main(["oportunidades","--diretorio",str(self.f.dir),
                "--diretorio-revisao",str(self.fila._repositorio.raiz)]),0)
        r=json.loads(saida.getvalue())["oportunidades"][0]
        self.assertEqual(r["diagnostico"]["quantidade_observacoes"],1)
        self.assertEqual(r["diagnostico"]["motivo_insuficiencia"],"menos_de_duas_observacoes_anteriores")
        self.assertFalse(r["publicacao_autorizada"])

    def test_comparacao_bloqueia_excesso_de_capturas_com_motivo_especifico(self):
        criar=importlib.import_module("ofertas_catalogo").criar_observacao_preco
        campos=importlib.import_module("persistencia_observacoes")._CAMPOS
        with self.f.abrir() as h:
            registros=[]
            for i in range(1001):
                data=self.b.t0+timedelta(minutes=2*i)
                o=self.b.oferta(observado_em=data.isoformat())
                r=criar(o,agora=data)
                registros.append(tuple(r[k] for k in campos))
            with h._conexao:
                h._conexao.executemany("INSERT INTO observacoes_preco ("+", ".join(campos)+") VALUES ("+", ".join("?" for _ in campos)+")",registros)
            r=h.diagnosticar_observado(self.b.oferta(40))
            self.assertEqual(r["diagnostico"]["quantidade_anteriores_comparaveis"],1001)
            self.assertEqual(r["diagnostico"]["motivo_insuficiencia"],"excesso_observacoes_na_janela")
            self.assertFalse(r["comparacao"]["historico_observado_suficiente"])

    def test_callback_de_revisita_nao_pode_substituir_anuncio(self):
        with self.f.abrir() as h:
            self.b.gravar(h,0)
            self.b.agora=self.b.t0+timedelta(hours=6)
            outro=self.b.oferta(6,item_id="MLB777777")
            r=h.executar_se_devido(fila=self.fila,coletar=lambda *a,**kw:self.b.pacote([outro]),
                habilitado=True,agora=self.b.agora.timestamp())
            self.assertEqual(r["estado"],"BLOQUEADO")
            self.assertFalse(h.listar(outro,grau_verificacao="OBSERVADO"))
        self.assertFalse(self.fila.listar())


class TransporteRevisitasTest(unittest.TestCase):
    def setUp(self):
        self.f=coleta_fixtures.ModalidadesRadarTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.alvo=dict(item_id="MLB505",product_id="MLB100",vendedor=105,variacao=dict(id=None))

    def executar(self,**kw): return self.f.executar("automatico",revisita=self.alvo,**kw)

    def test_revisita_consulta_so_catalogo_e_encontra_anuncio_apos_primeiros_tres(self):
        r=self.executar(evidencias_publicas=True)
        self.assertTrue(r["sucesso"],r)
        self.assertEqual([p.url.path for p in self.f.chamadas],
            ["/products/MLB100","/products/MLB100/items","/users/105"])
        self.assertEqual([o["item_id"] for o in r["ofertas"]],["MLB505"])
        self.assertEqual(r["produtos_examinados"],1)
        self.assertEqual(r["ofertas_examinadas"],1)
        contagem = r["contagem_coleta"]["ofertas"]
        self.assertEqual((contagem["recebidos"], contagem["examinados"], contagem["selecionados"]), (6, 6, 1))
        self.assertEqual(contagem["motivos"]["identidade_divergente"], 5)
        self.assertEqual(contagem["fora_da_amostra"], 0)
        self.assertEqual(r["limites"]["requisicoes"],12)
        self.assertEqual(r["limites"]["segundos"],60)
        self.assertFalse(r["persistencia"])
        self.assertFalse(r["publicacao"])
        self.assertEqual(r["ofertas"][0]["validacao_comercial"],"NAO_VERIFICADA")

    def test_anuncio_ausente_nao_substitui_por_outro_vendedor_ou_variacao(self):
        original=deepcopy(self.alvo)
        for mudar in (dict(vendedor=999),dict(variacao=dict(id=7)),dict(item_id="MLB999")):
            with self.subTest(mudar=mudar):
                self.f.chamadas.clear()
                self.alvo={**original,**mudar}
                r=self.executar()
                self.assertFalse(r["ofertas"])
                self.assertEqual(r["busca"]["conclusao"],"anuncio_acompanhado_ausente")
                self.assertEqual(len(self.f.chamadas),2)

    def test_401_403_429_param_no_primeiro_get_sem_fallback(self):
        for codigo in (401,403,429):
            with self.subTest(codigo=codigo):
                self.f.chamadas.clear(); self.f.erro=codigo
                r=self.executar()
                self.assertEqual(r["motivo"],f"http_{codigo}")
                self.assertEqual(len(self.f.chamadas),1)
                self.assertFalse(r["ofertas"])

    def test_alvo_invalido_bloqueia_antes_de_rede(self):
        perfil=importlib.import_module("perfil_coleta")
        self.alvo["vendedor"]="105"
        with self.assertRaisesRegex(perfil.ConfiguracaoColetaInvalida,"revisita_configuracao_invalida"):
            self.executar()
        self.assertFalse(self.f.chamadas)

    def test_orcamento_12_e_prazo_60_tambem_valem_na_revisita(self):
        perfil=importlib.import_module("perfil_coleta")
        modalidades=importlib.import_module("modalidades_radar")
        for prazo in (False,True):
            with self.subTest(prazo=prazo):
                with perfil.PerfilColeta("informatica",coleta_fixtures.fixtures.TOKEN,modalidade="automatico",
                        categoria_id="MLB123",transporte=self.f.transporte,relogio=lambda:self.f.f.tempo,revisita=self.alvo) as p:
                    if prazo: self.f.f.tempo+=61
                    else: p.requisicoes=12
                    with self.assertRaisesRegex(perfil.InterromperColeta,"prazo_global_excedido" if prazo else "orcamento_http_excedido"):
                        modalidades.coletar_modalidade(p)
        self.assertFalse(self.f.chamadas)

    def test_supervisor_transporta_identidade_publica_sem_token_em_argumentos(self):
        args=SimpleNamespace(termo="informatica",max_produtos=3,max_ofertas=3,modalidade="automatico",
            categoria="MLB123",sem_tendencias=False,revisita=self.alvo)
        processo=SimpleNamespace(returncode=2,communicate=lambda *a,**kw:('{"perfil":"homologacao_coleta","sucesso":false}',None))
        with patch.object(self.f.m.subprocess,"Popen",return_value=processo) as criar:
            self.f.m._supervisionar(args,coleta_fixtures.fixtures.TOKEN)
        argv=criar.call_args.args[0]
        self.assertEqual(json.loads(argv[argv.index("--revisitar")+1]),self.alvo)
        self.assertNotIn(coleta_fixtures.fixtures.TOKEN," ".join(argv))

    def test_variacao_concreta_e_filtrada_por_igualdade_exata(self):
        self.alvo["variacao"]={"id":7}
        self.f.f.ofertas[-1]["variation_id"]=7
        self.f.f.ofertas.insert(0,{**self.f.f.ofertas[-1],"variation_id":8,"price":1})
        r=self.executar()
        self.assertEqual(len(r["ofertas"]),1)
        self.assertEqual(r["ofertas"][0]["variacao"]["id"],7)
        self.assertEqual(r["ofertas"][0]["preco"],150)

    def test_403_na_lista_de_ofertas_para_sem_consultar_vendedor(self):
        responder=self.f.responder
        def resposta(pedido):
            if pedido.url.path.endswith("/items"):
                self.f.chamadas.append(pedido)
                return coleta_fixtures.fixtures.httpx.Response(403,json={"error":"access_denied"},request=pedido)
            return responder(pedido)
        self.f.transporte=coleta_fixtures.fixtures.httpx.MockTransport(resposta)
        r=self.executar(evidencias_publicas=True)
        self.assertEqual(r["motivo"],"http_403")
        self.assertEqual([p.url.path for p in self.f.chamadas],["/products/MLB100","/products/MLB100/items"])
        self.assertFalse(r["ofertas"])


if __name__ == "__main__": unittest.main()

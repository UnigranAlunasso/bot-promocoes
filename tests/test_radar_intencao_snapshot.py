"""Intenção durável e leitura consistente: só SQLite temporário e callbacks falsos."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
import sqlite3
import threading
import unittest
from unittest.mock import Mock, patch

import test_auditoria_historico_precos as fixtures


class IntencaoDuravelRadarTest(unittest.TestCase):
    def setUp(self):
        self.b=fixtures.AuditoriaHistoricoPrecosTest()
        self.b.setUp()  # Barreiras de arquivos, rede e SQLite antes dos imports.
        self.addCleanup(self.b.doCleanups)
        self.f,self.m,self.fila=self.b.f,self.b.m,self.b.fila
        self.raiz=self.f.dir.parent

    def executar(self,h,coletar,*,agora=None):
        return h.executar_se_devido(fila=self.fila,coletar=coletar,habilitado=True,
            agora=self.b.t0.timestamp() if agora is None else agora)

    def test_403_falha_ao_gravar_bloqueio_nao_libera_nem_apos_reinicio(self):
        self._negativa_com_falha_sql(403)

    def test_401_falha_ao_gravar_bloqueio_nao_libera_nem_apos_reinicio(self):
        self._negativa_com_falha_sql(401)

    def test_429_falha_ao_gravar_bloqueio_nao_libera_nem_apos_reinicio(self):
        self._negativa_com_falha_sql(429)

    def _negativa_com_falha_sql(self,codigo):
        conectar=sqlite3.connect  # Mantém o conector da barreira existente.
        for modo in ("DELETE","WAL"):
            with self.subTest(modo=modo,codigo=codigo):
                self.f.dir=self.raiz/modo/"radar_autonomo"
                falhas=[]
                class Conexao(sqlite3.Connection):
                    def execute(self,sql,parameters=()):
                        if sql.startswith("UPDATE agenda SET bloqueio=") and not falhas:
                            falhas.append(sql)
                            raise sqlite3.OperationalError("FICTICIO: bloqueio não gravado")
                        return super().execute(sql,parameters)
                def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
                resultado=dict(self.b.pacote([]),sucesso=False,http_status=codigo,motivo=f"http_{codigo}")
                coletar=Mock(return_value=resultado)
                with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
                    h._conexao.execute("PRAGMA journal_mode="+modo)
                    self.assertEqual(self.executar(h,coletar)["estado"],"BLOQUEADO")
                    self.assertEqual(len(falhas),1)
                    self.assertEqual(h.status()["fase"],"EM_COLETA")
                    self.assertEqual(h._conexao.execute("SELECT bloqueio FROM agenda").fetchone()[0],"")
                with self.f.abrir() as h:
                    r=self.executar(h,coletar,agora=self.b.t0.timestamp()+86400)
                    self.assertEqual(r["estado"],"BLOQUEADO")
                    self.assertEqual(h.status()["fase"],"EM_COLETA")
                    self.assertFalse(r["publicacao_autorizada"])
                self.assertEqual(coletar.call_count,1)

    def test_intencao_esta_confirmada_em_outra_conexao_antes_do_coletor(self):
        with self.f.abrir() as h:
            def coletar(*a,**kw):
                self.assertFalse(h._conexao.in_transaction)
                with closing(sqlite3.connect(self.f.dir/"radar.sqlite3")) as outra:
                    self.assertEqual(outra.execute("SELECT fase FROM agenda").fetchone()[0],"EM_COLETA")
                return self.b.pacote([])
            self.assertEqual(self.executar(h,coletar)["estado"],"COLETADO")

    def test_falha_no_update_da_intencao_impede_qualquer_chamada(self):
        conectar=sqlite3.connect
        falhou=[]
        class Conexao(sqlite3.Connection):
            def execute(self,sql,parameters=()):
                if sql.startswith("UPDATE agenda SET cursor="):
                    falhou.append(True)
                    raise sqlite3.OperationalError("FICTICIO: intenção não gravada")
                return super().execute(sql,parameters)
        def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
        coletar=Mock()
        with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
            with self.assertRaises(sqlite3.OperationalError): self.executar(h,coletar)
            self.assertTrue(falhou)
            self.assertEqual(h.status()["fase"],"PRONTO")
        coletar.assert_not_called()

    def test_commit_da_intencao_falha_antes_ou_depois_zero_chamadas(self):
        conectar=sqlite3.connect
        for depois in (False,True):
            with self.subTest(depois=depois):
                self.f.dir=self.raiz/str(depois)/"radar_autonomo"
                reservar=[False]; falhou=[False]
                class Conexao(sqlite3.Connection):
                    def execute(self,sql,parameters=()):
                        if sql.startswith("UPDATE agenda SET cursor="): reservar[0]=True
                        return super().execute(sql,parameters)
                    def __exit__(self,tipo,valor,tb):
                        if reservar[0] and not falhou[0] and tipo is None:
                            falhou[0]=True
                            if depois: super().__exit__(tipo,valor,tb)
                            else: self.rollback()
                            raise sqlite3.OperationalError("FICTICIO: commit da intenção")
                        return super().__exit__(tipo,valor,tb)
                def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
                coletar=Mock(return_value=self.b.pacote([]))
                with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
                    with self.assertRaises(sqlite3.OperationalError): self.executar(h,coletar)
                    self.assertTrue(falhou[0])
                coletar.assert_not_called()
                with self.f.abrir() as h:
                    self.assertEqual(h.status()["fase"],"EM_COLETA" if depois else "PRONTO")
                    if depois: self.assertEqual(self.executar(h,coletar)["estado"],"BLOQUEADO")
                coletar.assert_not_called()

    def test_worker_nao_encerrado_e_falha_sql_preservam_intencao(self):
        conectar=sqlite3.connect
        falhou=[]
        class Conexao(sqlite3.Connection):
            def execute(self,sql,parameters=()):
                if sql.startswith("UPDATE agenda SET bloqueio="):
                    falhou.append(True)
                    raise sqlite3.OperationalError("FICTICIO: disco indisponível")
                return super().execute(sql,parameters)
        def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
        coletar=Mock(return_value=dict(self.b.pacote([]),sucesso=False,http_status=None,
            motivo="worker_encerramento_nao_confirmado"))
        with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
            self.assertEqual(self.executar(h,coletar)["estado"],"BLOQUEADO")
            self.assertTrue(falhou)
            self.assertEqual(h.status()["fase"],"EM_COLETA")
        with self.f.abrir() as h: self.assertEqual(self.executar(h,coletar)["estado"],"BLOQUEADO")
        self.assertEqual(coletar.call_count,1)

    def test_excecao_do_coletor_nao_restabelece_pronto(self):
        coletar=Mock(side_effect=RuntimeError("FICTICIO: conclusão desconhecida"))
        with self.f.abrir() as h:
            self.assertEqual(self.executar(h,coletar)["estado"],"BLOQUEADO")
            self.assertEqual(h.status()["fase"],"EM_COLETA")
        with self.f.abrir() as h: self.assertEqual(self.executar(h,coletar)["estado"],"BLOQUEADO")
        self.assertEqual(coletar.call_count,1)

    def test_falha_sql_no_tratamento_da_excecao_nao_apaga_intencao(self):
        conectar=sqlite3.connect
        chamou=[False]; falhou=[]
        class Conexao(sqlite3.Connection):
            def execute(self,sql,parameters=()):
                if chamou[0] and sql.startswith("UPDATE agenda"):
                    falhou.append(True)
                    raise sqlite3.OperationalError("FICTICIO: tratamento também falha")
                return super().execute(sql,parameters)
        def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
        def coletar(*a,**kw):
            chamou[0]=True
            raise RuntimeError("FICTICIO")
        with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
            self.assertEqual(self.executar(h,coletar)["estado"],"BLOQUEADO")
            self.assertTrue(falhou)
            self.assertEqual(h.status()["fase"],"EM_COLETA")
        with self.f.abrir() as h:
            self.assertEqual(self.executar(h,Mock(side_effect=AssertionError("sem segunda chamada")))["estado"],"BLOQUEADO")

    def test_reconciliacao_explicita_e_registrada_antes_de_liberar(self):
        with self.f.abrir() as h:
            with self.assertRaises(KeyboardInterrupt): self.executar(h,Mock(side_effect=KeyboardInterrupt))
        with self.f.abrir() as h:
            with self.assertRaises(ValueError): h.desbloquear("REVALIDAR_RADAR")
            with self.assertRaises(ValueError):
                h.desbloquear("SIM",decisao="CONCLUSAO_E_PERMISSOES_CONFERIDAS")
            self.assertEqual(h.status()["fase"],"EM_COLETA")
            h.desbloquear("REVALIDAR_RADAR",decisao="CONCLUSAO_E_PERMISSOES_CONFERIDAS",
                contexto=h.status()["contexto_reconciliacao"])
            self.assertEqual(h.status()["fase"],"PRONTO")
            registro=h._conexao.execute("SELECT decidido_em,fase_anterior,bloqueio_anterior,decisao FROM reconciliacoes").fetchone()
            self.assertTrue(registro[0].endswith("+00:00"))
            self.assertEqual(registro[1],"EM_COLETA")
            self.assertEqual(registro[3],"CONCLUSAO_E_PERMISSOES_CONFERIDAS")
        coletar=Mock(return_value=self.b.pacote([]))
        with self.f.abrir() as h:
            self.assertEqual(self.executar(h,coletar,agora=self.b.t0.timestamp()+86400)["estado"],"COLETADO")
            self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM reconciliacoes").fetchone()[0],1)
        coletar.assert_called_once()

    def test_falha_no_registro_da_reconciliacao_nao_libera_a_agenda(self):
        conectar=sqlite3.connect
        falhou=[]
        class Conexao(sqlite3.Connection):
            def execute(self,sql,parameters=()):
                if sql.startswith("INSERT INTO reconciliacoes"):
                    falhou.append(True)
                    raise sqlite3.OperationalError("FICTICIO: decisão não gravada")
                return super().execute(sql,parameters)
        def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
        with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
            with self.assertRaises(KeyboardInterrupt): self.executar(h,Mock(side_effect=KeyboardInterrupt))
            with self.assertRaises(sqlite3.OperationalError):
                h.desbloquear("REVALIDAR_RADAR",decisao="CONCLUSAO_E_PERMISSOES_CONFERIDAS",
                    contexto=h.status()["contexto_reconciliacao"])
            self.assertTrue(falhou)
            self.assertEqual(h.status()["fase"],"EM_COLETA")
            self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM reconciliacoes").fetchone()[0],0)
        with self.f.abrir() as h:
            self.assertEqual(self.executar(h,Mock(side_effect=AssertionError("sem chamada")))["estado"],"BLOQUEADO")

    def test_falha_na_liberacao_reverte_tambem_o_registro_da_decisao(self):
        conectar=sqlite3.connect
        falhou=[]
        class Conexao(sqlite3.Connection):
            def execute(self,sql,parameters=()):
                if sql.startswith("UPDATE agenda SET bloqueio='',fase="):
                    falhou.append(True)
                    raise sqlite3.OperationalError("FICTICIO: liberação não gravada")
                return super().execute(sql,parameters)
        def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
        with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
            with self.assertRaises(KeyboardInterrupt): self.executar(h,Mock(side_effect=KeyboardInterrupt))
            with self.assertRaises(sqlite3.OperationalError):
                h.desbloquear("REVALIDAR_RADAR",decisao="CONCLUSAO_E_PERMISSOES_CONFERIDAS",
                    contexto=h.status()["contexto_reconciliacao"])
            self.assertTrue(falhou)
            self.assertEqual(h.status()["fase"],"EM_COLETA")
            self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM reconciliacoes").fetchone()[0],0)

    def test_atualizacao_v2_preserva_intencao_e_observacoes(self):
        with self.f.abrir() as h:
            self.b.gravar(h,0)
            with self.assertRaises(KeyboardInterrupt): self.executar(h,Mock(side_effect=KeyboardInterrupt))
            observacoes=h._conexao.execute("SELECT * FROM observacoes_preco").fetchall()
            acompanhamentos=h._conexao.execute("SELECT * FROM acompanhamentos").fetchall()
            with h._conexao:
                h._conexao.execute("DROP TABLE reconciliacoes")  # Só fixture temporário v2.
                h._conexao.execute("PRAGMA user_version=2")
        with self.f.abrir() as h:
            self.assertEqual(h._conexao.execute("PRAGMA user_version").fetchone()[0],3)
            self.assertEqual(h._conexao.execute("SELECT * FROM observacoes_preco").fetchall(),observacoes)
            self.assertEqual(h._conexao.execute("SELECT * FROM acompanhamentos").fetchall(),acompanhamentos)
            self.assertTrue(h.status()["intencao_pendente"])
            self.assertEqual(self.executar(h,Mock(side_effect=AssertionError("sem chamada")))["estado"],"BLOQUEADO")

    def test_confirmacao_antiga_nao_libera_uma_nova_intencao(self):
        with self.f.abrir() as h:
            with self.assertRaises(KeyboardInterrupt): self.executar(h,Mock(side_effect=KeyboardInterrupt))
            contexto=h.status()["contexto_reconciliacao"]
            h.desbloquear("REVALIDAR_RADAR",decisao="CONCLUSAO_E_PERMISSOES_CONFERIDAS",contexto=contexto)
            with self.assertRaises(KeyboardInterrupt):
                self.executar(h,Mock(side_effect=KeyboardInterrupt),agora=self.b.t0.timestamp()+86400)
            with self.assertRaisesRegex(ValueError,"contexto_reconciliacao_alterado"):
                h.desbloquear("REVALIDAR_RADAR",decisao="CONCLUSAO_E_PERMISSOES_CONFERIDAS",contexto=contexto)
            self.assertEqual(h.status()["fase"],"EM_COLETA")
            self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM reconciliacoes").fetchone()[0],1)

    def test_commit_da_reconciliacao_preserva_registro_e_liberacao_juntos(self):
        conectar=sqlite3.connect
        for depois in (False,True):
            with self.subTest(depois=depois):
                self.f.dir=self.raiz/f"reconciliacao-{depois}"/"radar_autonomo"
                liberar=[False]; falhou=[False]
                class Conexao(sqlite3.Connection):
                    def execute(self,sql,parameters=()):
                        if sql.startswith("UPDATE agenda SET bloqueio='',fase="): liberar[0]=True
                        return super().execute(sql,parameters)
                    def __exit__(self,tipo,valor,tb):
                        if liberar[0] and not falhou[0] and tipo is None:
                            falhou[0]=True
                            if depois: super().__exit__(tipo,valor,tb)
                            else: self.rollback()
                            raise sqlite3.OperationalError("FICTICIO: commit da reconciliação")
                        return super().__exit__(tipo,valor,tb)
                def abrir(*a,**kw): return conectar(*a,**{**kw,"factory":Conexao})
                with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
                    with self.assertRaises(KeyboardInterrupt): self.executar(h,Mock(side_effect=KeyboardInterrupt))
                    with self.assertRaises(sqlite3.OperationalError):
                        h.desbloquear("REVALIDAR_RADAR",decisao="CONCLUSAO_E_PERMISSOES_CONFERIDAS",
                            contexto=h.status()["contexto_reconciliacao"])
                    self.assertTrue(falhou[0])
                with self.f.abrir() as h:
                    self.assertEqual(h.status()["fase"],"PRONTO" if depois else "EM_COLETA")
                    self.assertEqual(h._conexao.execute("SELECT COUNT(*) FROM reconciliacoes").fetchone()[0],int(depois))

    def test_pacote_pendente_nao_resolve_intencao_sem_reconciliacao(self):
        with self.f.abrir() as h:
            h._salvar_pendente(self.b.pacote([self.b.oferta()]),self.b.t0.timestamp())
            pacote=h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0]
            # Estado sintético conservador: há pacote e também intenção incerta.
            with h._conexao: h._conexao.execute("UPDATE agenda SET fase='EM_COLETA'")
        coletar=Mock(side_effect=AssertionError("sem chamada"))
        with self.f.abrir() as h:
            self.assertEqual(self.executar(h,coletar)["estado"],"BLOQUEADO")
            with self.assertRaisesRegex(ValueError,"intencao_nao_reconciliada"):
                h._importar_pendente(self.fila)
            self.assertEqual(h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0],pacote)
            self.assertEqual(h.status()["fase"],"EM_COLETA")
            self.assertFalse(self.fila.listar())
            h.desbloquear("REVALIDAR_RADAR",decisao="CONCLUSAO_E_PERMISSOES_CONFERIDAS",
                contexto=h.status()["contexto_reconciliacao"])
            self.assertEqual(self.executar(h,coletar)["estado"],"IMPORTACAO_RECUPERADA")
            self.assertEqual(len(self.fila.listar()),1)
            self.assertEqual(len(h.listar(self.b.oferta(),grau_verificacao="OBSERVADO")),1)
        coletar.assert_not_called()


class SnapshotHistoricoRadarTest(unittest.TestCase):
    def setUp(self):
        self.b=fixtures.AuditoriaHistoricoPrecosTest()
        self.b.setUp()
        self.addCleanup(self.b.doCleanups)
        self.f,self.m,self.fila=self.b.f,self.b.m,self.b.fila
        self.raiz=self.f.dir.parent
        self.fila.adicionar(self.b.oferta(0,150))
        self.aprovada=self.f.f.aprovar(self.fila,1)

    def test_snapshot_consistente_com_escritor_concorrente_em_delete(self): self._concorrente("DELETE")

    def test_snapshot_consistente_com_escritor_concorrente_em_wal(self): self._concorrente("WAL")

    def _concorrente(self,modo):
        self.f.dir=self.raiz/modo/"radar_autonomo"
        pronto,gravar,tentou,leitura_finalizada=[threading.Event() for _ in range(4)]
        nova=self.b.oferta(31,90)
        def escritor():
            with self.f.abrir() as h:
                h._conexao.execute("PRAGMA busy_timeout=0")
                pronto.set()
                if not gravar.wait(10): raise AssertionError("Escritor não recebeu sinal")
                try:
                    h.registrar(nova,agora=self.b.t0+timedelta(hours=31))
                    resultado="CONFIRMADO"
                except sqlite3.OperationalError as erro:
                    if "locked" not in str(erro).lower(): raise
                    if h._conexao.in_transaction: raise AssertionError("Rollback do escritor incompleto")
                    resultado="BLOQUEADO_PELA_LEITURA"
                finally: tentou.set()
                if not leitura_finalizada.wait(10): raise AssertionError("Leitor não terminou")
                if resultado != "CONFIRMADO":
                    h.registrar(nova,agora=self.b.t0+timedelta(hours=31))
                return resultado
        with self.f.abrir() as h:
            h._conexao.execute("PRAGMA journal_mode="+modo)
            for horas,preco in ((0,150),(24,130),(30,100)): self.b.gravar(h,horas,preco)
            with ThreadPoolExecutor(max_workers=1) as executor:
                futuro=executor.submit(escritor)
                try:
                    self.assertTrue(pronto.wait(10))
                    ultima=h.ultima_observacao
                    def intercalar(oferta):
                        registro=ultima(oferta)
                        gravar.set()
                        self.assertTrue(tentou.wait(10))
                        return registro
                    with patch.object(h,"ultima_observacao",side_effect=intercalar):
                        r=h.oportunidades(self.fila)[0]
                finally:
                    gravar.set(); leitura_finalizada.set()
                resultado=futuro.result(timeout=10)
            self.assertEqual(r["preco"],100)
            self.assertEqual(r["diagnostico"]["preco_atual_observado"],100)
            self.assertEqual(r["diagnostico"]["ultima_observacao"],self.b.oferta(30)["observado_em"])
            self.assertEqual(r["diagnostico"]["menor_preco_observado"],100)
            self.assertEqual(r["diagnostico"]["quantidade_observacoes"],3)
            self.assertEqual(r["comparacao"]["menor_preco_observado"],130)
            self.assertEqual(resultado,"CONFIRMADO" if modo=="WAL" else "BLOQUEADO_PELA_LEITURA")
            atual=h.oportunidades(self.fila)[0]
            self.assertEqual(atual["preco"],90)
            self.assertEqual(atual["diagnostico"]["ultima_observacao"],nova["observado_em"])
        self.assertEqual(self.fila.ficha(1),self.aprovada)

    def test_snapshot_mantem_isolamento_de_vendedor_e_variacao(self):
        with self.f.abrir() as h:
            for horas,preco in ((0,150),(24,130),(30,100)): self.b.gravar(h,horas,preco)
            self.b.gravar(h,31,10,vendedor=200)
            self.b.gravar(h,32,20,variacao={"id":7})
            r=h.oportunidades(self.fila)[0]
            self.assertEqual(r["preco"],100)
            self.assertEqual(r["diagnostico"]["quantidade_observacoes"],3)
            self.assertFalse(r["publicacao_autorizada"])
        self.assertEqual(self.fila.ficha(1),self.aprovada)

    def test_leitura_nao_confirma_nem_descarta_transacao_do_chamador(self):
        with self.f.abrir() as h:
            self.b.gravar(h,0)
            h._conexao.execute("BEGIN IMMEDIATE")
            h._conexao.execute("UPDATE agenda SET falhas=7")
            h.oportunidades(self.fila)
            self.assertTrue(h._conexao.in_transaction)
            h._conexao.rollback()
            self.assertEqual(h.status()["falhas"],0)


if __name__ == "__main__": unittest.main()

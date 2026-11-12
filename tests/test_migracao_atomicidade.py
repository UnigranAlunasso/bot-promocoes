import contextlib
import sqlite3
import unittest
from unittest.mock import patch

import test_migracao_indice_fila as fixtures


class MigracaoAtomicidadeTest(unittest.TestCase):
    def setUp(self):
        # Ativa a barreira SQLite temporária e o dotenv falso antes de importar a aplicação.
        self.f = fixtures.MigracaoIndiceFilaTest(methodName="runTest")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def criar_legado(self, modo, nome="origem"):
        caminho = self.f.criar_legado(self.f.pasta / f"{nome}-{modo}.db", historico=True)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            self.assertEqual(conexao.execute(f"PRAGMA journal_mode={modo}").fetchone()[0].upper(), modo)
        return caminho

    def estado(self, caminho):
        return self.f.esquema(caminho), self.f.registros(caminho)

    def rastrear_abertura(self, comandos):
        original = self.f.seguranca._abrir_conexao_publicacao

        def abrir(*args, **kwargs):
            conexao = original(*args, **kwargs)
            conexao.set_trace_callback(lambda sql: comandos.append(sql.strip().upper()))
            return conexao

        return patch.object(self.f.seguranca, "_abrir_conexao_publicacao", side_effect=abrir)

    def configuracoes_conexao(self):
        configuracoes = [("padrao", {}), ("isolation_none", {"isolation_level": None})]
        if hasattr(sqlite3, "LEGACY_TRANSACTION_CONTROL"):
            configuracoes.append(("autocommit_true", {"autocommit": True}))
        return configuracoes

    def test_falha_na_validacao_externa_nao_persiste_alteracoes(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes = self.estado(caminho)
                backup = self.f.pasta / f"backup-{modo}.db"
                observacoes = []

                def falhar_validacao(caminho_recebido, *, conexao):
                    self.assertEqual(caminho_recebido, caminho)
                    indice = conexao.execute("SELECT 1 FROM sqlite_master WHERE name='ux_fila_item_data'").fetchone()
                    controle = conexao.execute("SELECT fila_id,estado FROM controle_publicacao").fetchall()
                    observacoes.append((conexao.in_transaction, bool(indice), controle))
                    raise RuntimeError("Falha sintética na validação final")

                with patch.object(self.f.seguranca, "garantir_tabelas_seguranca", side_effect=falhar_validacao):
                    with self.assertRaisesRegex(RuntimeError, "Falha sintética na validação final"):
                        self.f.migrar.aplicar_migracao(caminho, backup)
                self.assertEqual(len(observacoes), 1)
                self.assertTrue(observacoes[0][1])
                self.assertEqual(observacoes[0][2], [(7, "confirmada")])
                self.assertEqual(self.estado(backup), antes)
                depois = self.estado(caminho)
                self.assertTrue(depois == antes,
                                f"Alterações persistidas após falha final: tabelas={sorted(depois[1])}; "
                                f"transação ativa durante validação={observacoes[0][0]}")
                self.assertTrue(observacoes[0][0])

    def test_diagnostico_final_reprovado_reverte_ddl_e_preenchimento_historico(self):
        original = self.f.migrar.executar_pre_verificacao
        for modo in ("DELETE", "WAL"):
            for defeito in ("erros", "indice", "caminho"):
                with self.subTest(modo=modo, defeito=defeito):
                    caminho = self.criar_legado(modo, defeito)
                    antes = self.estado(caminho)
                    chamadas, comandos = [], []

                    def reprovar_final(caminho_recebido, *, conexao):
                        diagnostico = original(caminho_recebido, conexao=conexao)
                        chamadas.append(conexao)
                        if len(chamadas) == 2:
                            self.assertTrue(conexao.in_transaction)
                            self.assertNotIn("COMMIT", comandos)
                            self.assertEqual(diagnostico["estado_indice_fila"], "valido")
                            diagnostico = dict(diagnostico)
                            if defeito == "erros":
                                diagnostico["erros"] = ["Falha sintética posterior"]
                            elif defeito == "indice":
                                diagnostico["estado_indice_fila"] = "ausente"
                            else:
                                diagnostico["caminho_banco"] = str(self.f.pasta / "outro.db")
                        return diagnostico

                    with self.rastrear_abertura(comandos), \
                         patch.object(self.f.migrar, "executar_pre_verificacao", side_effect=reprovar_final):
                        with self.assertRaisesRegex(RuntimeError, "Verificação posterior"):
                            self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}-{defeito}.db")
                    self.assertEqual(len(chamadas), 2)
                    self.assertIs(chamadas[0], chamadas[1])
                    self.assertEqual(comandos.count("COMMIT"), 0)
                    self.assertEqual(comandos.count("ROLLBACK"), 1)
                    self.assertEqual(self.estado(caminho), antes)

    def test_sucesso_valida_na_mesma_conexao_antes_de_um_unico_commit(self):
        garantir = self.f.seguranca.garantir_tabelas_seguranca
        pre = self.f.migrar.executar_pre_verificacao
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes = self.estado(caminho)
                comandos, validacoes = [], []

                def validar_estrutura(caminho_recebido, *, conexao):
                    self.assertTrue(conexao.in_transaction)
                    self.assertNotIn("COMMIT", comandos)
                    validacoes.append(("estrutura", conexao))
                    return garantir(caminho_recebido, conexao=conexao)

                def validar_diagnostico(caminho_recebido, *, conexao):
                    diagnostico = pre(caminho_recebido, conexao=conexao)
                    if diagnostico["estado_indice_fila"] == "valido":
                        self.assertTrue(conexao.in_transaction)
                        self.assertNotIn("COMMIT", comandos)
                        self.assertEqual(conexao.execute("SELECT fila_id,estado FROM controle_publicacao").fetchall(),
                                         [(7, "confirmada")])
                        # Uma conexão independente ainda enxerga a origem anterior ao DDL.
                        self.assertEqual(self.estado(caminho), antes)
                        validacoes.append(("diagnostico", conexao))
                    return diagnostico

                with self.rastrear_abertura(comandos), \
                     patch.object(self.f.seguranca, "garantir_tabelas_seguranca", side_effect=validar_estrutura), \
                     patch.object(self.f.migrar, "executar_pre_verificacao", side_effect=validar_diagnostico):
                    backup, diagnostico = self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual([nome for nome, _ in validacoes], ["estrutura", "diagnostico"])
                self.assertIs(validacoes[0][1], validacoes[1][1])
                self.assertEqual(comandos.count("BEGIN IMMEDIATE"), 1)
                self.assertEqual(comandos.count("COMMIT"), 1)
                self.assertNotIn("ROLLBACK", comandos)
                self.assertEqual(diagnostico["erros"], [])
                self.assertEqual(self.estado(backup), antes)
                self.f.exigir_preservacao(antes[1], caminho)
                self.assertEqual(self.f.registros(caminho)["controle_publicacao"][0][4], "confirmada")

    def test_api_direta_confirma_apos_validar_e_mantem_conexao_fornecida_aberta(self):
        garantir = self.f.seguranca.garantir_tabelas_seguranca
        for modo in ("DELETE", "WAL"):
            for nome, opcoes in self.configuracoes_conexao():
                with self.subTest(modo=modo, conexao=nome):
                    caminho = self.criar_legado(modo, nome)
                    antes = self.f.registros(caminho)
                    with contextlib.closing(sqlite3.connect(caminho, **opcoes)) as conexao:
                        comandos, chamadas = [], []
                        conexao.set_trace_callback(lambda sql: comandos.append(sql.strip().upper()))

                        def validar(caminho_recebido, *, conexao):
                            self.assertTrue(conexao.in_transaction)
                            self.assertNotIn("COMMIT", comandos)
                            chamadas.append(conexao)
                            return garantir(caminho_recebido, conexao=conexao)

                        with patch.object(self.f.seguranca, "garantir_tabelas_seguranca", side_effect=validar):
                            self.assertIsNone(self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=conexao))
                        self.assertEqual(chamadas, [conexao])
                        self.assertEqual(comandos.count("COMMIT"), 1)
                        self.assertFalse(conexao.in_transaction)
                        self.assertEqual(conexao.execute("SELECT 1").fetchone(), (1,))
                    self.f.exigir_preservacao(antes, caminho)

    def test_api_direta_reverte_falha_final_sem_fechar_conexao_fornecida(self):
        for modo in ("DELETE", "WAL"):
            for nome, opcoes in self.configuracoes_conexao():
                with self.subTest(modo=modo, conexao=nome):
                    caminho = self.criar_legado(modo, nome)
                    antes = self.estado(caminho)
                    with contextlib.closing(sqlite3.connect(caminho, **opcoes)) as conexao:
                        comandos = []
                        conexao.set_trace_callback(lambda sql: comandos.append(sql.strip().upper()))
                        with patch.object(self.f.seguranca, "garantir_tabelas_seguranca",
                                          side_effect=RuntimeError("Falha final direta")):
                            with self.assertRaisesRegex(RuntimeError, "Falha final direta"):
                                self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=conexao)
                        self.assertFalse(conexao.in_transaction)
                        self.assertEqual(conexao.execute("SELECT 1").fetchone(), (1,))
                        self.assertNotIn("COMMIT", comandos)
                        self.assertEqual(comandos.count("ROLLBACK"), 1)
                    self.assertEqual(self.estado(caminho), antes)

    def test_transacao_pendente_e_rejeitada_sem_confirmar_ou_descartar_trabalho(self):
        configuracoes = self.configuracoes_conexao()
        if hasattr(sqlite3, "LEGACY_TRANSACTION_CONTROL"):
            configuracoes.append(("autocommit_false", {"autocommit": False}))
        for modo in ("DELETE", "WAL"):
            for nome, opcoes in configuracoes:
                with self.subTest(modo=modo, conexao=nome):
                    caminho = self.criar_legado(modo, nome)
                    antes = self.estado(caminho)
                    with contextlib.closing(sqlite3.connect(caminho, **opcoes)) as conexao:
                        if not conexao.in_transaction:
                            conexao.execute("BEGIN")
                        conexao.execute("INSERT INTO fila_publicacao(item_id,data_operacional) VALUES('PENDENTE','2026-12-01')")
                        comandos = []
                        conexao.set_trace_callback(lambda sql: comandos.append(sql.strip().upper()))
                        with self.assertRaisesRegex(RuntimeError, "transação pendente"):
                            self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=conexao)
                        self.assertTrue(conexao.in_transaction)
                        self.assertEqual(conexao.execute("SELECT count(*) FROM fila_publicacao WHERE item_id='PENDENTE'").fetchone()[0], 1)
                        self.assertNotIn("COMMIT", comandos)
                        self.assertNotIn("ROLLBACK", comandos)
                        self.assertEqual(self.estado(caminho), antes)
                        conexao.execute("ROLLBACK")
                    self.assertEqual(self.estado(caminho), antes)

    def test_participacao_explicita_deixa_commit_e_rollback_com_o_chamador(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes = self.estado(caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("BEGIN IMMEDIATE")
                    comandos = []
                    conexao.set_trace_callback(lambda sql: comandos.append(sql.strip().upper()))
                    self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=conexao, gerenciar_transacao=False)
                    self.assertTrue(conexao.in_transaction)
                    self.assertNotIn("COMMIT", comandos)
                    self.assertNotIn("ROLLBACK", comandos)
                    self.assertEqual(conexao.execute("SELECT fila_id,estado FROM controle_publicacao").fetchall(), [(7, "confirmada")])
                    self.assertEqual(self.estado(caminho), antes)
                    conexao.execute("ROLLBACK")
                self.assertEqual(self.estado(caminho), antes)

    def test_participacao_externa_exige_conexao_com_transacao_ativa(self):
        caminho = self.criar_legado("DELETE")
        antes = self.estado(caminho)
        with self.assertRaisesRegex(ValueError, "conexão"):
            self.f.seguranca.aplicar_migracao_publicacao(caminho, gerenciar_transacao=False)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            with self.assertRaisesRegex(RuntimeError, "transação ativa"):
                self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=conexao, gerenciar_transacao=False)
            self.assertFalse(conexao.in_transaction)
            self.assertEqual(conexao.execute("SELECT 1").fetchone(), (1,))
        self.assertEqual(self.estado(caminho), antes)

    def test_falhas_apos_ddl_e_preenchimento_historico_revertem_tudo(self):
        abrir = self.f.seguranca._abrir_conexao_publicacao
        for modo in ("DELETE", "WAL"):
            for alvo in ("CREATE TRIGGER", "INSERT INTO controle_publicacao"):
                with self.subTest(modo=modo, alvo=alvo):
                    caminho = self.criar_legado(modo, alvo.split()[0])
                    antes = self.estado(caminho)
                    falhas, comandos = [], []

                    class CursorComFalha:
                        def __init__(self, cursor):
                            self.cursor = cursor

                        def execute(self, sql, *args):
                            resultado = self.cursor.execute(sql, *args)
                            if alvo in sql:
                                falhas.append(self.cursor.connection.in_transaction)
                                raise sqlite3.OperationalError("Falha sintética após executar SQL")
                            return resultado

                        def __getattr__(self, nome):
                            return getattr(self.cursor, nome)

                    class ConexaoComFalha:
                        def __init__(self, conexao):
                            self.conexao = conexao

                        def cursor(self):
                            return CursorComFalha(self.conexao.cursor())

                        def __getattr__(self, nome):
                            return getattr(self.conexao, nome)

                    def abrir_com_falha(*args, **kwargs):
                        conexao = abrir(*args, **kwargs)
                        conexao.set_trace_callback(lambda sql: comandos.append(sql.strip().upper()))
                        return ConexaoComFalha(conexao)

                    with patch.object(self.f.seguranca, "_abrir_conexao_publicacao", side_effect=abrir_com_falha):
                        with self.assertRaisesRegex(sqlite3.OperationalError, "Falha sintética após executar SQL"):
                            self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}-{alvo.split()[0]}.db")
                    self.assertEqual(falhas, [True])
                    self.assertNotIn("COMMIT", comandos)
                    self.assertEqual(comandos.count("ROLLBACK"), 1)
                    self.assertEqual(self.estado(caminho), antes)

    def test_falha_no_commit_tambem_reverte_a_transacao(self):
        abrir = self.f.seguranca._abrir_conexao_publicacao
        for modo in ("DELETE", "WAL"):
            for rota in ("wrapper", "direta"):
                with self.subTest(modo=modo, rota=rota):
                    caminho = self.criar_legado(modo, rota)
                    antes = self.estado(caminho)
                    comandos = []

                    class ConexaoComFalha:
                        def __init__(self, conexao):
                            self.conexao = conexao

                        def execute(self, sql, *args, **kwargs):
                            if sql in {"COMMIT", "ROLLBACK"}:
                                comandos.append(sql)
                            if sql == "COMMIT":
                                raise sqlite3.OperationalError("Falha sintética no COMMIT")
                            return self.conexao.execute(sql, *args, **kwargs)

                        def __getattr__(self, nome):
                            return getattr(self.conexao, nome)

                    with patch.object(self.f.seguranca, "_abrir_conexao_publicacao",
                                      side_effect=lambda *args, **kwargs: ConexaoComFalha(abrir(*args, **kwargs))):
                        with self.assertRaisesRegex(sqlite3.OperationalError, "Falha sintética no COMMIT"):
                            if rota == "wrapper":
                                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                            else:
                                self.f.seguranca.aplicar_migracao_publicacao(caminho)
                    self.assertEqual(comandos, ["COMMIT", "ROLLBACK"])
                    self.assertEqual(self.estado(caminho), antes)

    def test_divergencia_de_identidade_apos_diagnostico_final_reverte_tudo(self):
        pre = self.f.migrar.executar_pre_verificacao
        identidade = self.f.migrar._identidade_banco
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes = self.estado(caminho)
                posterior, comandos = [], []

                def verificar_dados(*args, **kwargs):
                    diagnostico = pre(*args, **kwargs)
                    if diagnostico["estado_indice_fila"] == "valido":
                        posterior.append(kwargs["conexao"].in_transaction)
                    return diagnostico

                def identidade_divergente(origem):
                    valor = identidade(origem)
                    return (valor[0], valor[1] + 1) if posterior else valor

                with self.rastrear_abertura(comandos), \
                     patch.object(self.f.migrar, "executar_pre_verificacao", side_effect=verificar_dados), \
                     patch.object(self.f.migrar, "_identidade_banco", side_effect=identidade_divergente):
                    with self.assertRaisesRegex(RuntimeError, "Identidade"):
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual(posterior, [True])
                self.assertNotIn("COMMIT", comandos)
                self.assertEqual(comandos.count("ROLLBACK"), 1)
                self.assertEqual(self.estado(caminho), antes)


if __name__ == "__main__":
    unittest.main()

import contextlib
import sqlite3
import unittest
from unittest.mock import patch

import test_migracao_indice_fila as fixtures


CONTROLE = """
CREATE TABLE controle_publicacao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fila_id INTEGER NOT NULL REFERENCES fila_publicacao(id),
    canal TEXT NOT NULL, destino TEXT NOT NULL,
    estado TEXT NOT NULL CHECK(estado IN (
        'reservada','enviando','confirmada','incerta','cancelada_sem_envio')),
    token_hash TEXT, hash_mensagem TEXT NOT NULL,
    confirmacao_hash TEXT, confirmado_humanamente_em DATETIME,
    tentativas INTEGER NOT NULL DEFAULT 1,
    reservado_em DATETIME, envio_iniciado_em DATETIME, confirmado_em DATETIME,
    atualizado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    mensagem_id TEXT, motivo_ultimo_estado TEXT,
    CHECK((estado IN ('reservada','enviando')
           AND token_hash IS NOT NULL AND confirmacao_hash IS NOT NULL)
       OR (estado IN ('confirmada','incerta','cancelada_sem_envio')
           AND token_hash IS NULL)),
    UNIQUE(fila_id,canal,destino)
)
"""


class MigracaoTriggersTest(unittest.TestCase):
    def setUp(self):
        # A barreira SQLite e o dotenv falso são ativados antes dos imports da aplicação.
        self.f = fixtures.MigracaoIndiceFilaTest(methodName="runTest")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def criar_legado(self, modo, nome="origem"):
        caminho = self.f.criar_legado(self.f.pasta / f"{nome}-{modo}.db", historico=True)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            self.assertEqual(conexao.execute(f"PRAGMA journal_mode={modo}").fetchone()[0].upper(), modo)
            conexao.execute(CONTROLE)
            conexao.commit()
        return caminho

    def estado(self, caminho):
        return self.f.esquema(caminho), self.f.registros(caminho)

    def instalar(self, caminho, sql):
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute(sql)
            conexao.commit()

    def rastrear(self, comandos):
        original = self.f.seguranca._abrir_conexao_publicacao

        def abrir(*args, **kwargs):
            conexao = original(*args, **kwargs)
            conexao.set_trace_callback(comandos.append)
            return conexao

        return patch.object(self.f.seguranca, "_abrir_conexao_publicacao", side_effect=abrir)

    def exigir_sem_escritas(self, comandos):
        self.assertFalse([sql for sql in comandos if sql.lstrip().upper().startswith(
            ("CREATE ", "ALTER ", "INSERT ", "UPDATE ", "DELETE ", "COMMIT"))])

    def exigir_bloqueio(self, caminho, nome, rota="wrapper"):
        antes = self.estado(caminho)
        comandos = []
        with self.rastrear(comandos), self.assertRaisesRegex(RuntimeError, nome):
            if rota == "wrapper":
                self.f.migrar.aplicar_migracao(caminho, caminho.with_name(f"backup-{caminho.name}"))
            else:
                self.f.seguranca.aplicar_migracao_publicacao(caminho)
        self.exigir_sem_escritas(comandos)
        self.assertEqual(self.estado(caminho), antes)

    def test_homonimo_select_1_bloqueia_antes_de_ddl(self):
        for modo in ("DELETE", "WAL"):
            for rota in ("wrapper", "direta"):
                with self.subTest(modo=modo, rota=rota):
                    caminho = self.criar_legado(modo, rota)
                    self.instalar(caminho, """
                        CREATE TRIGGER trg_controle_token_obrigatorio_insert
                        BEFORE INSERT ON controle_publicacao BEGIN SELECT 1; END
                    """)
                    self.exigir_bloqueio(caminho, "trg_controle_token_obrigatorio_insert", rota)

    def test_homonimo_na_tabela_errada_bloqueia_antes_de_ddl(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                self.instalar(caminho, """
                    CREATE TRIGGER trg_controle_token_obrigatorio_insert
                    BEFORE INSERT ON fila_publicacao BEGIN SELECT 1; END
                """)
                self.exigir_bloqueio(caminho, "trg_controle_token_obrigatorio_insert")

    def test_homonimo_destrutivo_preserva_auditoria_e_bloqueia_antes_de_ddl(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                self.instalar(caminho, """
                    CREATE TRIGGER trg_controle_token_obrigatorio_insert
                    BEFORE INSERT ON controle_publicacao
                    BEGIN DELETE FROM auditoria_publicacao; END
                """)
                antes = self.estado(caminho)
                comandos, erro = [], None
                with self.rastrear(comandos):
                    try:
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                    except RuntimeError as exc:
                        erro = exc
                depois = self.estado(caminho)
                self.assertEqual(depois[1]["auditoria_publicacao"], antes[1]["auditoria_publicacao"],
                                 "O trigger destrutivo apagou auditoria e a migração persistiu a perda.")
                self.assertIsNotNone(erro, "A migração aceitou o trigger destrutivo.")
                self.assertIn("trg_controle_token_obrigatorio_insert", str(erro))
                self.exigir_sem_escritas(comandos)
                self.assertEqual(depois, antes)

    def test_barreira_rejeita_banco_fora_do_temporario(self):
        with self.assertRaisesRegex(AssertionError, "SQLite fora do teste temporário"):
            sqlite3.connect(self.f.pasta.parent / "fora-do-teste-triggers.db")

    def test_ausencia_legitima_cria_quatro_triggers_e_preserva_legado(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes = self.f.registros(caminho)
                self.assertEqual(self.f.migrar.executar_pre_verificacao(caminho)["erros"], [])
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    nomes = conexao.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
                    self.assertEqual(len(nomes), 4)
                    self.f.seguranca.validar_triggers_publicacao(conexao.cursor(), exigir_todos=True)
                    self.assertEqual(conexao.execute("SELECT fila_id, estado FROM controle_publicacao").fetchall(),
                                     [(7, "confirmada")])
                antes.pop("controle_publicacao")  # O backfill adiciona o controle; não altera os históricos.
                self.f.exigir_preservacao(antes, caminho)

    def preparar_migrado(self, modo, nome="migrado"):
        caminho = self.criar_legado(modo, nome)
        self.f.migrar.aplicar_migracao(caminho, caminho.with_name(f"antes-{caminho.name}"))
        return caminho

    def substituir_trigger(self, caminho, nome, transformacao):
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            sql = conexao.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (nome,)).fetchone()[0]
            conexao.execute(f'DROP TRIGGER "{nome}"')
            conexao.execute(transformacao(sql))
            conexao.commit()

    def test_quatro_definicoes_equivalentes_sao_preservadas_e_funcionam(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                for grupo, tabela, condicao, mensagem, colunas in (
                    ("fila_item_data_obrigatorios", "fila_publicacao", """
                        ((TRIM("NEW"."data_operacional") == '') OR new.item_id ISNULL
                        OR '' = trim([new].[item_id]) OR (new.data_operacional) IS NULL)
                    """, "item_id e data_operacional são obrigatórios", "data_operacional, item_id"),
                    ("controle_token_obrigatorio", "controle_publicacao", """
                        (TRIM(new.confirmacao_hash) == '' OR new.confirmacao_hash ISNULL
                        OR new.token_hash ISNULL) AND new.estado IN ('enviando','reservada')
                    """, "token e confirmação são obrigatórios para reserva ativa", "confirmacao_hash, token_hash, estado"),
                ):
                    for sufixo, evento in (("insert", "insert"), ("update", f"update of {colunas}")):
                        self.instalar(caminho, f'''
                            create trigger main."TRG_{grupo.upper()}_{sufixo.upper()}"
                            /* BEFORE implícito; palavras e colunas entre aspas são equivalentes. */
                            {evento} on main."{tabela.upper()}" for each row
                            when {condicao}
                            begin select raise(abort, '{mensagem}'); end;
                        ''')
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    antes = conexao.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchall()
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertEqual(conexao.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchall(), antes)
                    for sql in (
                        "INSERT INTO fila_publicacao(item_id,data_operacional) VALUES(NULL,'2026-11-10')",
                        "UPDATE fila_publicacao SET item_id=' ' WHERE id=7",
                        "INSERT INTO controle_publicacao(fila_id,canal,destino,estado,token_hash,confirmacao_hash,hash_mensagem) VALUES(18,'telegram','teste','reservada','hash',' ','mensagem')",
                        "UPDATE controle_publicacao SET estado='reservada',token_hash='hash',confirmacao_hash=' ' WHERE fila_id=7",
                    ):
                        with self.assertRaisesRegex(sqlite3.IntegrityError, "obrigatóri"):
                            conexao.execute(sql)
                    conexao.rollback()

    def test_evento_momento_condicao_e_colunas_update_incompativeis_bloqueiam(self):
        alteracoes = (
            ("trg_fila_item_data_obrigatorios_insert", "BEFORE", "AFTER"),
            ("trg_fila_item_data_obrigatorios_insert", "BEFORE INSERT", "BEFORE UPDATE"),
            ("trg_fila_item_data_obrigatorios_insert", "OR TRIM(NEW.item_id) = ''", ""),
            ("trg_fila_item_data_obrigatorios_update", "UPDATE OF item_id, data_operacional", "UPDATE OF item_id"),
            ("trg_controle_token_obrigatorio_insert", "OR TRIM(NEW.confirmacao_hash) = ''", ""),
            ("trg_controle_token_obrigatorio_update", "UPDATE OF estado, token_hash, confirmacao_hash", "UPDATE OF estado, token_hash"),
        )
        for modo in ("DELETE", "WAL"):
            for numero, (nome, origem, destino) in enumerate(alteracoes):
                with self.subTest(modo=modo, numero=numero):
                    caminho = self.preparar_migrado(modo, f"evento-{numero}")

                    def alterar(sql):
                        self.assertIn(origem, sql)
                        return sql.replace(origem, destino)

                    self.substituir_trigger(caminho, nome, alterar)
                    diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
                    self.assertIn("Tabela, evento, condição ou ações diferem", "; ".join(diagnostico["erros"]))
                    self.exigir_bloqueio(caminho, nome)

    def test_acao_rollback_ou_acoes_extras_nao_sao_equivalentes(self):
        nome = "trg_controle_token_obrigatorio_insert"
        for modo in ("DELETE", "WAL"):
            for alvo in ("rollback", "extra"):
                with self.subTest(modo=modo, alvo=alvo):
                    caminho = self.preparar_migrado(modo, alvo)

                    def alterar(sql):
                        if alvo == "rollback":
                            return sql.replace("RAISE(ABORT", "RAISE(ROLLBACK")
                        return sql.replace("END", "SELECT RAISE(ABORT,'ação adicional'); END")

                    self.substituir_trigger(caminho, nome, alterar)
                    erros = "; ".join(self.f.migrar.executar_pre_verificacao(caminho)["erros"])
                    self.assertIn("Esperado ABORT" if alvo == "rollback" else "Esperado END", erros)
                    self.exigir_bloqueio(caminho, nome)

    def test_comentarios_nao_disfarcem_condicao_ou_acao_diferente(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                self.instalar(caminho, """
                    CREATE TRIGGER trg_controle_token_obrigatorio_insert
                    BEFORE INSERT ON controle_publicacao
                    -- WHEN NEW.estado IN ('reservada','enviando') AND NEW.token_hash IS NULL
                    BEGIN /* SELECT RAISE(ABORT,'guarda esperada'); */ SELECT 1; END
                """)
                self.exigir_bloqueio(caminho, "trg_controle_token_obrigatorio_insert")

    def test_trigger_adicional_destrutivo_no_backfill_e_bloqueado(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                self.instalar(caminho, """
                    CREATE TRIGGER limpar_auditoria AFTER INSERT ON controle_publicacao
                    BEGIN DELETE FROM auditoria_publicacao; END
                """)
                self.exigir_bloqueio(caminho, "limpar_auditoria")

    def test_guarda_adicional_comprovadamente_equivalente_e_permitida(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar_migrado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    sql = conexao.execute("SELECT sql FROM sqlite_master WHERE name='trg_controle_token_obrigatorio_insert'").fetchone()[0]
                self.instalar(caminho, sql.replace("trg_controle_token_obrigatorio_insert", "guarda_legada_equivalente"))
                antes = self.estado(caminho)
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"repeticao-{modo}.db")
                self.assertEqual(self.estado(caminho), antes)

    def test_trigger_em_tabela_nao_gravada_pela_migracao_e_preservado(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                self.instalar(caminho, """
                    CREATE TRIGGER evento_legado AFTER INSERT ON historico_adicional
                    BEGIN SELECT 1; END
                """)
                anteriores = self.f.registros(caminho)
                anteriores.pop("controle_publicacao")
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.f.exigir_preservacao(anteriores, caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertIsNotNone(conexao.execute("SELECT 1 FROM sqlite_master WHERE name='evento_legado'").fetchone())

    def test_ausencia_final_de_cada_trigger_e_rejeitada_pelo_validador(self):
        nomes = ("trg_fila_item_data_obrigatorios_insert", "trg_fila_item_data_obrigatorios_update",
                 "trg_controle_token_obrigatorio_insert", "trg_controle_token_obrigatorio_update")
        for numero, nome in enumerate(nomes):
            with self.subTest(nome=nome):
                caminho = self.preparar_migrado("DELETE", f"ausente-{numero}")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute(f'DROP TRIGGER "{nome}"')
                    conexao.commit()
                with self.assertRaisesRegex(RuntimeError, nome.upper()):
                    self.f.seguranca.garantir_tabelas_seguranca(caminho)
                # A pré-verificação permite recriação, sem executar DDL.
                antes = self.estado(caminho)
                self.assertEqual(self.f.migrar.executar_pre_verificacao(caminho)["erros"], [])
                self.assertEqual(self.estado(caminho), antes)

    def test_trigger_adicionado_apos_backup_e_rejeitado_antes_do_ddl(self):
        original = self.f.migrar.criar_backup_sqlite
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                estados, comandos = [], []

                def instalar_apos_backup(*args, **kwargs):
                    resultado = original(*args, **kwargs)
                    self.instalar(caminho, """
                        CREATE TRIGGER invasor AFTER INSERT ON controle_publicacao
                        BEGIN DELETE FROM auditoria_publicacao; END
                    """)
                    estados.append(self.estado(caminho))
                    return resultado

                with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=instalar_apos_backup), \
                     self.rastrear(comandos), self.assertRaisesRegex(RuntimeError, "invasor"):
                    self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.exigir_sem_escritas(comandos)
                self.assertEqual(self.estado(caminho), estados[0])

    def test_metadados_invalidos_ou_erro_de_consulta_bloqueiam(self):
        caminho = self.criar_legado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for defeito in ("descricao", "coluna_invalida", "linha", "consulta"):
                with self.subTest(defeito=defeito):
                    cursor = conexao.cursor()

                    class CursorInvalido:
                        description = (("desconhecido",),)

                        def execute(self, sql):
                            if defeito == "consulta":
                                raise sqlite3.OperationalError("catálogo indisponível")
                            self.description = (("desconhecido",),) if defeito == "descricao" else (("name",), ("tbl_name",), ("sql",))
                            if defeito == "coluna_invalida":
                                self.description = (None, ("tbl_name",), ("sql",))
                            return self

                        def fetchall(self):
                            return [("trigger", "controle_publicacao", None)]

                    with self.assertRaisesRegex(ValueError, "Metadados|metadados"):
                        self.f.seguranca.validar_triggers_publicacao(CursorInvalido())
                    self.assertFalse(conexao.in_transaction)
                    cursor.close()

    def interceptar_sql(self, callback):
        abrir = self.f.seguranca._abrir_conexao_publicacao

        class CursorProxy:
            def __init__(self, cursor):
                self.cursor = cursor

            def execute(self, sql, *args):
                resultado = self.cursor.execute(sql, *args)
                callback(self.cursor, sql)
                return resultado

            def __getattr__(self, nome):
                return getattr(self.cursor, nome)

        class ConexaoProxy:
            def __init__(self, conexao):
                self.conexao = conexao

            def cursor(self):
                return CursorProxy(self.conexao.cursor())

            def __getattr__(self, nome):
                return getattr(self.conexao, nome)

        return patch.object(self.f.seguranca, "_abrir_conexao_publicacao",
                            side_effect=lambda *a, **kw: ConexaoProxy(abrir(*a, **kw)))

    def test_instalacao_incompleta_reverte_ddl_sem_executar_backfill(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes, comandos, injetados = self.estado(caminho), [], []
                nome = "trg_controle_token_obrigatorio_insert"

                def trocar_apos_criacao(cursor, sql):
                    if sql.lstrip().startswith("CREATE TRIGGER") and nome in sql:
                        injetados.append(cursor.connection.in_transaction)
                        cursor.execute(f'DROP TRIGGER "{nome}"')
                        cursor.execute(f"CREATE TRIGGER {nome} BEFORE INSERT ON controle_publicacao BEGIN SELECT 1; END")

                with self.rastrear(comandos), self.interceptar_sql(trocar_apos_criacao), \
                     self.assertRaisesRegex(RuntimeError, nome):
                    self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual(injetados, [True])
                self.assertFalse([sql for sql in comandos if sql.lstrip().startswith("INSERT INTO controle_publicacao")])
                self.assertNotIn("COMMIT", comandos)
                self.assertEqual(comandos.count("ROLLBACK"), 1)
                self.assertEqual(self.estado(caminho), antes)

    def test_validacao_apos_backfill_reverte_remocao_tardia_de_trigger(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes, comandos, observacoes = self.estado(caminho), [], []
                nome = "trg_controle_token_obrigatorio_update"

                def remover_apos_backfill(cursor, sql):
                    if sql.lstrip().startswith("INSERT INTO controle_publicacao"):
                        observacoes.append((cursor.connection.in_transaction,
                                           cursor.execute("SELECT fila_id FROM controle_publicacao").fetchall()))
                        cursor.execute(f'DROP TRIGGER "{nome}"')

                with self.rastrear(comandos), self.interceptar_sql(remover_apos_backfill), \
                     self.assertRaisesRegex(RuntimeError, nome.upper()):
                    self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual(observacoes, [(True, [(7,)])])
                self.assertNotIn("COMMIT", comandos)
                self.assertEqual(comandos.count("ROLLBACK"), 1)
                self.assertEqual(self.estado(caminho), antes)

    def test_validacao_de_triggers_funciona_em_conexao_somente_leitura(self):
        caminho = self.preparar_migrado("DELETE")
        antes = self.estado(caminho)
        with contextlib.closing(sqlite3.connect(caminho.as_uri() + "?mode=ro", uri=True)) as conexao:
            self.assertEqual(self.f.seguranca.validar_triggers_publicacao(conexao.cursor(), exigir_todos=True), [])
            self.assertFalse(conexao.in_transaction)
        self.assertEqual(self.estado(caminho), antes)

    def test_espaco_unicode_em_identificador_nao_e_formatacao_equivalente(self):
        caminho = self.preparar_migrado("DELETE")
        nome = "trg_fila_item_data_obrigatorios_insert"
        # Para o SQLite, NBSP faz parte do identificador, não separa tokens.
        self.substituir_trigger(caminho, nome, lambda sql: sql.replace("NEW.item_id", "NEW.\u00a0item_id"))
        self.exigir_bloqueio(caminho, nome)

    def test_comentario_com_cr_isolado_continua_ate_lf(self):
        caminho = self.preparar_migrado("DELETE")
        nome = "trg_fila_item_data_obrigatorios_insert"
        self.substituir_trigger(caminho, nome, lambda sql: sql.replace(
            "BEFORE INSERT", "-- comentário\r isto não é SQL nem uma ação\n BEFORE INSERT"))
        antes = self.estado(caminho)
        self.assertEqual(self.f.migrar.executar_pre_verificacao(caminho)["erros"], [])
        self.f.seguranca.garantir_tabelas_seguranca(caminho)
        self.assertEqual(self.estado(caminho), antes)

    def test_bloqueio_respeita_transacao_e_trabalho_do_chamador(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                self.instalar(caminho, """
                    CREATE TRIGGER trg_controle_token_obrigatorio_insert
                    BEFORE INSERT ON controle_publicacao BEGIN SELECT 1; END
                """)
                antes = self.estado(caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("BEGIN IMMEDIATE")
                    conexao.execute("INSERT INTO fila_publicacao(item_id,data_operacional) VALUES('PENDENTE','2026-12-01')")
                    comandos = []
                    conexao.set_trace_callback(comandos.append)
                    with self.assertRaisesRegex(RuntimeError, "trg_controle_token_obrigatorio_insert"):
                        self.f.seguranca.aplicar_migracao_publicacao(
                            caminho, conexao=conexao, gerenciar_transacao=False)
                    self.assertTrue(conexao.in_transaction)
                    self.exigir_sem_escritas(comandos)
                    self.assertNotIn("ROLLBACK", comandos)
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM fila_publicacao WHERE item_id='PENDENTE'").fetchone()[0], 1)
                    conexao.execute("ROLLBACK")
                    self.assertEqual(conexao.execute("SELECT 1").fetchone(), (1,))
                self.assertEqual(self.estado(caminho), antes)

    def test_trigger_adicional_alcancado_por_cascata_fk_bloqueia_antes_de_ddl(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.f.criar_legado(self.f.pasta / f"cascata-{modo}.db", historico=True)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertEqual(conexao.execute(f"PRAGMA journal_mode={modo}").fetchone()[0].upper(), modo)
                    # REPLACE de outra constraint pode apagar um controle anterior;
                    # isso alcança a tabela filha por FK, sem trigger no controle.
                    conexao.execute(CONTROLE.replace("hash_mensagem TEXT NOT NULL",
                                                     "hash_mensagem TEXT NOT NULL UNIQUE ON CONFLICT REPLACE"))
                    conexao.execute("""
                        INSERT INTO controle_publicacao(id,fila_id,canal,destino,estado,hash_mensagem)
                        VALUES(10,18,'telegram','outro-destino','confirmada','hash-historico')
                    """)
                    conexao.execute("""
                        CREATE TABLE efeito_legado(
                            controle_id INTEGER REFERENCES controle_publicacao(id) ON DELETE CASCADE)
                    """)
                    conexao.execute("INSERT INTO efeito_legado VALUES(10)")
                    conexao.execute("""
                        CREATE TRIGGER apagar_auditoria_em_cascata AFTER DELETE ON efeito_legado
                        BEGIN DELETE FROM auditoria_publicacao; END
                    """)
                    conexao.commit()
                self.exigir_bloqueio(caminho, "apagar_auditoria_em_cascata")

    def test_falha_nos_metadados_de_cascata_nao_e_ausencia_de_dependencias(self):
        caminho = self.criar_legado("DELETE")
        self.instalar(caminho, "CREATE TRIGGER evento AFTER INSERT ON historico_adicional BEGIN SELECT 1; END")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for defeito in ("consulta", "resposta"):
                with self.subTest(defeito=defeito):
                    class CursorComFalha:
                        description = None

                        def execute(self, sql, *args):
                            if "pragma_foreign_key_list" in sql:
                                if defeito == "consulta":
                                    raise sqlite3.OperationalError("PRAGMA indisponível")
                                return self
                            return conexao.execute(sql, *args)

                        def fetchall(self):
                            return []

                    with self.assertRaisesRegex(ValueError, "Metadados|metadados"):
                        self.f.seguranca.validar_triggers_publicacao(CursorComFalha())
                    self.assertFalse(conexao.in_transaction)

    def test_validador_compartilhado_rejeita_trigger_temp_destrutivo(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar_migrado(modo)
                antes = self.estado(caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("""
                        CREATE TEMP TRIGGER apagar_auditoria_temp AFTER INSERT ON main.controle_publicacao
                        BEGIN DELETE FROM auditoria_publicacao; END
                    """)
                    comandos = []
                    conexao.set_trace_callback(comandos.append)
                    with self.assertRaisesRegex(ValueError, "TEMP.*apagar_auditoria_temp"):
                        self.f.seguranca.validar_triggers_publicacao(conexao.cursor(), exigir_todos=True)
                    self.exigir_sem_escritas(comandos)
                    self.assertFalse(conexao.in_transaction)
                self.assertEqual(self.estado(caminho), antes)

    def test_funcao_de_metadados_homonima_nao_oculta_cascata(self):
        caminho = self.criar_legado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            try:
                conexao.execute('CREATE VIRTUAL TABLE pragma_foreign_key_list USING fts5("table",on_update,on_delete)')
            except sqlite3.OperationalError as erro:
                if "no such module: fts5" in str(erro):
                    self.skipTest("SQLite sem FTS5 para reproduzir ocultação da função tabular.")
                raise
            conexao.execute("CREATE TABLE efeito_oculto(controle_id INTEGER REFERENCES controle_publicacao(id) ON DELETE CASCADE)")
            conexao.execute("""
                CREATE TRIGGER cascata_oculta AFTER DELETE ON efeito_oculto
                BEGIN DELETE FROM auditoria_publicacao; END
            """)
            conexao.commit()
            with self.assertRaisesRegex(ValueError, "cascata_oculta|metadados|Metadados") as falha:
                self.f.seguranca.validar_triggers_publicacao(conexao.cursor())
            # Aceita descoberta real da cascata ou erro explícito da consulta
            # ocultada; nenhum dos dois pode virar ausência de dependências.
            if "cascata_oculta" not in str(falha.exception):
                self.assertIsInstance(falha.exception.__cause__, sqlite3.DatabaseError)

    def test_temp_introduzido_durante_instalacao_bloqueia_antes_do_backfill(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes, comandos, injetados = self.estado(caminho), [], []

                def instalar_temp(cursor, sql):
                    if sql.lstrip().startswith("CREATE TRIGGER") and "trg_fila_item_data_obrigatorios_insert" in sql:
                        cursor.execute("""
                            CREATE TEMP TRIGGER apagar_auditoria_tardia AFTER INSERT ON main.controle_publicacao
                            BEGIN DELETE FROM auditoria_publicacao; END
                        """)
                        injetados.append(cursor.connection.in_transaction)

                erro = None
                with self.rastrear(comandos), self.interceptar_sql(instalar_temp):
                    try:
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"temp-{modo}-backup.db")
                    except RuntimeError as exc:
                        erro = exc
                self.assertEqual(injetados, [True])
                self.assertFalse([sql for sql in comandos if sql.lstrip().startswith("INSERT INTO controle_publicacao")],
                                 "O backfill executou antes do bloqueio do TEMP trigger.")
                self.assertIsNotNone(erro)
                self.assertIn("apagar_auditoria_tardia", str(erro))
                self.assertNotIn("COMMIT", comandos)
                self.assertEqual(comandos.count("ROLLBACK"), 1)
                self.assertEqual(self.estado(caminho), antes)

    def test_entrada_da_migracao_rejeita_temp_homonimo_sem_descartar_transacao_externa(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes = self.estado(caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("""
                        CREATE TEMP TRIGGER trg_controle_token_obrigatorio_insert
                        AFTER INSERT ON main.controle_publicacao BEGIN DELETE FROM auditoria_publicacao; END
                    """)
                    conexao.execute("BEGIN IMMEDIATE")
                    conexao.execute("INSERT INTO fila_publicacao(item_id,data_operacional) VALUES('PENDENTE','2026-12-01')")
                    comandos = []
                    conexao.set_trace_callback(comandos.append)
                    with self.assertRaisesRegex(RuntimeError, "TEMP"):
                        self.f.seguranca.aplicar_migracao_publicacao(
                            caminho, conexao=conexao, gerenciar_transacao=False)
                    self.exigir_sem_escritas(comandos)
                    self.assertNotIn("ROLLBACK", comandos)
                    self.assertTrue(conexao.in_transaction)
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM fila_publicacao WHERE item_id='PENDENTE'").fetchone()[0], 1)
                    conexao.execute("ROLLBACK")
                self.assertEqual(self.estado(caminho), antes)

    def test_metadados_temp_indisponiveis_ou_invalidos_falham_de_forma_segura(self):
        caminho = self.criar_legado("DELETE")
        antes = self.estado(caminho)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for defeito in ("consulta", "descricao", "linha"):
                with self.subTest(defeito=defeito):
                    class CursorTempInvalido:
                        description = None

                        def execute(self, sql, *args):
                            if "temp.sqlite_master" not in sql:
                                return conexao.execute(sql, *args)
                            if defeito == "consulta":
                                raise sqlite3.OperationalError("TEMP indisponível")
                            self.description = None if defeito == "descricao" else (("name",),)
                            return self

                        def fetchall(self):
                            return [(None,)]

                    with self.assertRaisesRegex(ValueError, "TEMP|Metadados|metadados"):
                        self.f.seguranca.validar_triggers_publicacao(CursorTempInvalido())
                    self.assertFalse(conexao.in_transaction)
        self.assertEqual(self.estado(caminho), antes)

    def test_acoes_fk_set_null_default_e_cascata_transitiva_bloqueiam_triggers(self):
        for modo in ("DELETE", "WAL"):
            for acao in ("SET NULL", "SET DEFAULT", "transitiva"):
                with self.subTest(modo=modo, acao=acao):
                    nome = acao.replace(" ", "-")
                    caminho = self.f.criar_legado(self.f.pasta / f"fk-{nome}-{modo}.db", historico=True)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        self.assertEqual(conexao.execute(f"PRAGMA journal_mode={modo}").fetchone()[0].upper(), modo)
                        conexao.execute(CONTROLE.replace("hash_mensagem TEXT NOT NULL",
                                                         "hash_mensagem TEXT NOT NULL UNIQUE ON CONFLICT REPLACE"))
                        conexao.execute("""
                            INSERT INTO controle_publicacao(id,fila_id,canal,destino,estado,hash_mensagem)
                            VALUES(10,18,'telegram','outro','confirmada','hash-historico')
                        """)
                        politica = "SET NULL" if acao == "transitiva" else acao
                        conexao.execute(f"""
                            CREATE TABLE efeito_intermediario(
                                controle_id INTEGER UNIQUE REFERENCES controle_publicacao(id) ON DELETE {politica})
                        """)
                        conexao.execute("INSERT INTO efeito_intermediario VALUES(10)")
                        tabela = "efeito_intermediario"
                        if acao == "transitiva":
                            conexao.execute("""
                                CREATE TABLE efeito_final(
                                    codigo INTEGER REFERENCES efeito_intermediario(controle_id) ON UPDATE CASCADE)
                            """)
                            conexao.execute("INSERT INTO efeito_final VALUES(10)")
                            tabela = "efeito_final"
                        conexao.execute(f"""
                            CREATE TRIGGER efeito_fk_destrutivo AFTER UPDATE ON {tabela}
                            BEGIN DELETE FROM auditoria_publicacao; END
                        """)
                        conexao.commit()
                    self.exigir_bloqueio(caminho, "efeito_fk_destrutivo")


if __name__ == "__main__":
    unittest.main()

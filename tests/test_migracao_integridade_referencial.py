import contextlib
import sqlite3
import unittest
from unittest.mock import patch

import test_migracao_indice_fila as fixtures


class MigracaoIntegridadeReferencialTest(unittest.TestCase):
    def setUp(self):
        # Reutiliza a barreira SQLite, dotenv falso e bloqueios de rede/processos.
        self.f = fixtures.MigracaoIndiceFilaTest(methodName="runTest")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def criar_controle(self, caminho, fila_id=999):
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript("""
                CREATE TABLE controle_publicacao (
                    id INTEGER PRIMARY KEY,
                    fila_id INTEGER NOT NULL, canal TEXT NOT NULL, destino TEXT NOT NULL,
                    estado TEXT NOT NULL CHECK (estado IN (
                        'reservada','enviando','confirmada','incerta','cancelada_sem_envio')),
                    token_hash TEXT, hash_mensagem TEXT NOT NULL,
                    confirmacao_hash TEXT, confirmado_humanamente_em DATETIME,
                    tentativas INTEGER NOT NULL DEFAULT 1,
                    reservado_em DATETIME, envio_iniciado_em DATETIME,
                    confirmado_em DATETIME, atualizado_em DATETIME,
                    mensagem_id TEXT, motivo_ultimo_estado TEXT,
                    CHECK ((estado IN ('reservada','enviando')
                            AND token_hash IS NOT NULL AND confirmacao_hash IS NOT NULL)
                        OR (estado IN ('confirmada','incerta','cancelada_sem_envio')
                            AND token_hash IS NULL)),
                    UNIQUE (fila_id,canal,destino)
                );
            """)
            conexao.execute("""
                INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                VALUES (?,'telegram','destino-sintetico','confirmada','hash-sintetico')
            """, (fila_id,))
            conexao.commit()

    def criar_desempenho(self, caminho, fila_id=None):
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute("""
                CREATE TABLE desempenho_publicacao (
                    id INTEGER PRIMARY KEY, fila_id INTEGER NOT NULL,
                    canal TEXT NOT NULL, categoria TEXT, produto TEXT, preco REAL,
                    opportunity_score REAL, titulo TEXT, origem_titulo TEXT,
                    mensagem_id TEXT, publicado_em DATETIME,
                    visualizacoes INTEGER DEFAULT 0, cliques INTEGER DEFAULT 0,
                    vendas INTEGER DEFAULT 0, comissao REAL DEFAULT 0,
                    atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                    quantidade_palavras INTEGER DEFAULT 0, quantidade_emojis INTEGER DEFAULT 0,
                    maiusculas INTEGER DEFAULT 0, tem_exclamacao INTEGER DEFAULT 0,
                    tem_pergunta INTEGER DEFAULT 0, relacionamento INTEGER DEFAULT 0,
                    problema_solucao INTEGER DEFAULT 0, curiosidade INTEGER DEFAULT 0,
                    UNIQUE(fila_id,canal)
                )
            """)
            if fila_id is not None:
                conexao.execute("INSERT INTO desempenho_publicacao(fila_id,canal) VALUES (?,'telegram')",
                                (fila_id,))
            conexao.commit()

    def exigir_erro_relacao(self, caminho, relacao):
        antes = caminho.read_bytes()
        diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
        self.assertIn(relacao, "; ".join(diagnostico["erros"]))
        self.assertEqual(caminho.read_bytes(), antes)
        return diagnostico

    def rastrear(self, comandos):
        original = self.f.seguranca._abrir_conexao_publicacao

        def abrir(*args, **kwargs):
            conexao = original(*args, **kwargs)
            conexao.set_trace_callback(comandos.append)
            return conexao

        return patch.object(self.f.seguranca, "_abrir_conexao_publicacao", side_effect=abrir)

    def exigir_sem_ddl(self, comandos):
        self.assertFalse([sql for sql in comandos
                          if sql.lstrip().upper().startswith(("CREATE ", "ALTER ", "DROP "))])

    def conexao_com_injecao_no_backfill(self, conexao, sql_injetado, ocorrencias):
        # Triggers desconhecidos agora são barrados antes do DDL. Mantém a
        # cobertura da verificação referencial tardia por injeção no mesmo cursor.
        class CursorProxy:
            def __init__(self, cursor):
                self.cursor = cursor

            def execute(self, sql, *args):
                resultado = self.cursor.execute(sql, *args)
                if sql.lstrip().startswith("INSERT INTO controle_publicacao"):
                    ocorrencias.append(conexao.in_transaction)
                    conexao.execute(sql_injetado)
                return resultado

            def __getattr__(self, nome):
                return getattr(self.cursor, nome)

        class ConexaoProxy:
            def cursor(self):
                return CursorProxy(conexao.cursor())

            def __getattr__(self, nome):
                return getattr(conexao, nome)

        return ConexaoProxy()

    def test_view_de_cupom_bloqueia_antes_do_ddl_e_preserva_historicos(self):
        caminho = self.f.criar_legado(historico=True)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript("""
                CREATE TABLE cupons(id INTEGER PRIMARY KEY);
                CREATE TABLE aplicabilidade_legada(cupom_id INTEGER NOT NULL);
                INSERT INTO aplicabilidade_legada VALUES(999);
                CREATE VIEW cupom_aplicabilidade AS SELECT cupom_id FROM aplicabilidade_legada;
            """)
            self.assertEqual(conexao.execute("SELECT cupom_id FROM cupom_aplicabilidade").fetchall(), [(999,)])
        antes = self.f.esquema(caminho), self.f.registros(caminho)
        diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
        self.assertIsNone(diagnostico["erro_contrato_fila"])
        erros = diagnostico["integridade_referencial"]["erros"]
        self.assertEqual(len(erros), 1)
        self.assertIn("cupom_aplicabilidade", erros[0])
        self.assertIn("view", erros[0].lower())
        self.assertIn("incompatível", erros[0])
        self.assertEqual(diagnostico["erros"], erros)
        for rota in ("wrapper", "interna"):
            with self.subTest(rota=rota):
                comandos = []
                with self.rastrear(comandos), self.assertRaisesRegex(RuntimeError, "cupom_aplicabilidade.*view"):
                    if rota == "wrapper":
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
                    else:
                        self.f.seguranca.aplicar_migracao_publicacao(caminho)
                self.exigir_sem_ddl(comandos)
                self.assertEqual((self.f.esquema(caminho), self.f.registros(caminho)), antes)
                self.assertFalse((self.f.pasta / "backup.db").exists())

    def test_auxiliares_realmente_ausentes_continuam_permitidas_no_legado(self):
        for somente_pai in (False, True):
            with self.subTest(somente_pai=somente_pai):
                caminho = self.f.criar_legado(self.f.pasta / f"legado-{somente_pai}.db")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    if somente_pai:
                        conexao.executescript(fixtures.CUPONS_VALIDOS)
                        conexao.commit()
                    self.assertIsNone(conexao.execute("""
                        SELECT type FROM main.sqlite_master WHERE name='cupom_aplicabilidade'
                    """).fetchone())
                diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
                self.assertEqual(diagnostico["erros"], [])
                self.assertEqual(diagnostico["integridade_referencial"]["orfaos_por_relacao"], {})
                antes = self.f.registros(caminho)
                backup, posterior = self.f.migrar.aplicar_migracao(
                    caminho, self.f.pasta / f"legado-backup-{somente_pai}.db")
                self.assertEqual(posterior["erros"], [])
                self.assertEqual(self.f.registros(backup), antes)
                self.f.exigir_preservacao(antes, caminho)

    def test_fk_opcional_declarada_com_sql_null_e_aceita(self):
        caminho = self.f.criar_legado(historico=True)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript("""
                CREATE TABLE pai_opcional(id INTEGER PRIMARY KEY);
                CREATE TABLE filha_opcional(id INTEGER PRIMARY KEY,pai_id INTEGER REFERENCES pai_opcional(id));
                INSERT INTO filha_opcional VALUES(1,NULL);
            """)
            self.assertEqual(conexao.execute("SELECT pai_id FROM filha_opcional").fetchall(), [(None,)])
            self.assertEqual(len(conexao.execute("PRAGMA foreign_key_list(filha_opcional)").fetchall()), 1)
        antes = self.f.registros(caminho)
        backup, diagnostico = self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
        self.assertEqual(diagnostico["erros"], [])
        self.assertEqual(diagnostico["integridade_referencial"]["violacoes_foreign_keys"], [])
        self.assertEqual(self.f.registros(backup), antes)
        self.f.exigir_preservacao(antes, caminho)

    def test_desempenho_legado_com_sql_null_e_rejeitado_pelo_vinculo_obrigatorio(self):
        caminho = self.f.criar_legado()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript("""
                CREATE TABLE desempenho_publicacao(id INTEGER PRIMARY KEY,fila_id INTEGER,canal TEXT NOT NULL);
                INSERT INTO desempenho_publicacao VALUES(1,NULL,'telegram');
            """)
            self.assertEqual(conexao.execute("SELECT fila_id FROM desempenho_publicacao").fetchall(), [(None,)])
            self.assertEqual(conexao.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        relacao = "desempenho_publicacao.fila_id -> fila_publicacao.id"
        diagnostico = self.exigir_erro_relacao(caminho, relacao)
        self.assertEqual(len(diagnostico["erros"]), 1)
        self.assertIn("referência nula", diagnostico["erros"][0])
        self.assertEqual(diagnostico["integridade_referencial"]["orfaos_por_relacao"][relacao], 1)
        self.assertEqual(diagnostico["integridade_referencial"]["violacoes_foreign_keys"], [])

    def test_fk_composta_without_rowid_e_diagnosticada_com_todas_as_colunas(self):
        caminho = self.f.criar_legado()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute("PRAGMA foreign_keys = OFF")
            conexao.executescript("""
                CREATE TABLE pai_composto(a INTEGER,b TEXT,PRIMARY KEY(a,b)) WITHOUT ROWID;
                CREATE TABLE filha_composta(
                    id INTEGER PRIMARY KEY,a INTEGER,b TEXT,
                    FOREIGN KEY(a,b) REFERENCES pai_composto(a,b)
                ) WITHOUT ROWID;
                INSERT INTO filha_composta VALUES(1,999,'orfao');
            """)
            self.assertEqual(conexao.execute("PRAGMA foreign_key_check").fetchall(),
                             [("filha_composta", None, "pai_composto", 0)])
        diagnostico = self.exigir_erro_relacao(caminho, "filha_composta.a,b -> pai_composto.a,b")
        self.assertEqual(len(diagnostico["erros"]), 1)
        self.assertEqual(diagnostico["integridade_referencial"]["violacoes_foreign_keys"], [{
            "relacao": "filha_composta.a,b -> pai_composto.a,b", "rowid": None, "fk_id": 0,
        }])

    def test_fk_com_destino_implicito_identifica_a_chave_primaria(self):
        caminho = self.f.criar_legado()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute("PRAGMA foreign_keys = OFF")
            conexao.executescript("""
                CREATE TABLE pai_implicito(codigo INTEGER PRIMARY KEY);
                CREATE TABLE filha_implicita(pai_id INTEGER REFERENCES pai_implicito);
                INSERT INTO filha_implicita VALUES(999);
            """)
            self.assertIsNone(conexao.execute("PRAGMA foreign_key_list(filha_implicita)").fetchone()[4])
        diagnostico = self.exigir_erro_relacao(caminho, "filha_implicita.pai_id -> pai_implicito.<chave primária>")
        self.assertEqual(len(diagnostico["erros"]), 1)
        self.assertIn("Foreign Key violada", diagnostico["erros"][0])
        self.assertEqual(len(diagnostico["integridade_referencial"]["violacoes_foreign_keys"]), 1)

    def test_views_sao_rejeitadas_em_todos_os_nomes_inclusive_pais_sem_filhas(self):
        nomes = ("controle_publicacao", "desempenho_publicacao", "publicacoes_enviadas",
                 "cupom_aplicabilidade", "cupons", "fila_publicacao")
        for nome in nomes:
            with self.subTest(nome=nome):
                caminho = self.f.criar_legado(self.f.pasta / f"view-{nome}.db")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    if nome == "fila_publicacao":
                        conexao.execute("ALTER TABLE fila_publicacao RENAME TO fila_legada")
                    conexao.execute(f"CREATE VIEW {nome} AS SELECT 999 AS id,999 AS fila_id,999 AS cupom_id")
                    conexao.commit()
                    # Chama diretamente para não passar por outro erro de esquema anterior.
                    diagnostico = self.f.seguranca.diagnosticar_integridade_referencial(conexao.cursor())
                erros = "; ".join(diagnostico["erros"])
                self.assertIn(nome, erros)
                self.assertIn("view", erros.lower())
                self.assertIn("incompatível", erros)

    def test_indice_ou_trigger_sozinho_nao_e_tratado_como_tabela_ausente(self):
        for tipo in ("index", "trigger"):
            with self.subTest(tipo=tipo):
                caminho = self.f.criar_legado(self.f.pasta / f"objeto-{tipo}.db")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    if tipo == "index":
                        conexao.execute("CREATE INDEX desempenho_publicacao ON fila_publicacao(produto)")
                    else:
                        conexao.execute("""
                            CREATE TRIGGER desempenho_publicacao AFTER INSERT ON fila_publicacao
                            BEGIN SELECT 1; END
                        """)
                    conexao.commit()
                diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
                self.assertEqual(len(diagnostico["erros"]), 1)
                self.assertIn("desempenho_publicacao", diagnostico["erros"][0])
                self.assertIn(tipo, diagnostico["erros"][0])
                self.assertIn("incompatível", diagnostico["erros"][0])

    def test_metadados_ausentes_desconhecidos_ou_com_erro_nao_indicam_ausencia_legitima(self):
        caminho = self.f.criar_legado()
        self.criar_desempenho(caminho, fila_id=7)
        relacao = "desempenho_publicacao.fila_id -> fila_publicacao.id"

        class ResultadoMetadados:
            def __init__(self, linhas, descricao):
                self.linhas, self.description = linhas, descricao

            def fetchall(self):
                return self.linhas

        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for modo in ("virtual", "shadow", "desconhecido", "sem_linha", "sem_descricao", "erro"):
                with self.subTest(modo=modo):
                    class CursorMetadados:
                        nome = None

                        def execute(self, sql, parametros=()):
                            if "main.sqlite_master" in sql and parametros:
                                self.nome = parametros[0]
                            resultado = conexao.execute(sql, parametros)
                            if sql == "PRAGMA main.table_list" and self.nome == "desempenho_publicacao":
                                if modo == "erro":
                                    raise sqlite3.OperationalError("falha sintética de metadados")
                                linhas = resultado.fetchall()
                                descricao = resultado.description
                                if modo == "sem_descricao":
                                    descricao = None
                                elif modo == "sem_linha":
                                    linhas = [r for r in linhas if r[1] != "desempenho_publicacao"]
                                else:
                                    linhas = [(r[0], r[1], modo, *r[3:]) if r[1] == "desempenho_publicacao"
                                              else r for r in linhas]
                                return ResultadoMetadados(linhas, descricao)
                            return resultado

                    diagnostico = self.f.seguranca.diagnosticar_integridade_referencial(CursorMetadados())
                    self.assertEqual(len(diagnostico["erros"]), 1)
                    self.assertIn(relacao, diagnostico["erros"][0])
                    esperado = ("metadados" if modo in {"sem_linha", "sem_descricao", "erro"} else modo)
                    self.assertIn(esperado, diagnostico["erros"][0].lower())
                    self.assertNotIn(relacao, diagnostico["orfaos_por_relacao"])

    def test_fk_declarada_com_orfaos_e_detectada_sem_depender_da_ativacao(self):
        caminho = self.f.criar_legado()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute("PRAGMA foreign_keys = OFF")
            conexao.executescript("""
                CREATE TABLE pai_extra(id INTEGER PRIMARY KEY);
                CREATE TABLE filha_extra(id INTEGER PRIMARY KEY, pai_id INTEGER REFERENCES pai_extra(id));
                INSERT INTO filha_extra VALUES(1,999),(2,998);
            """)
            self.assertEqual(conexao.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.exigir_erro_relacao(caminho, "filha_extra.pai_id -> pai_extra.id")

    def test_controle_sem_fk_com_fila_inexistente_e_rejeitado(self):
        caminho = self.f.criar_legado()
        self.criar_controle(caminho)
        self.exigir_erro_relacao(caminho, "controle_publicacao.fila_id -> fila_publicacao.id")

    def test_desempenho_sem_fk_com_fila_inexistente_e_rejeitado(self):
        caminho = self.f.criar_legado()
        self.criar_desempenho(caminho, fila_id=999)
        self.exigir_erro_relacao(caminho, "desempenho_publicacao.fila_id -> fila_publicacao.id")

    def test_historico_sem_fk_com_fila_inexistente_e_rejeitado(self):
        caminho = self.f.criar_legado(historico=True)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            self.assertEqual(conexao.execute("PRAGMA foreign_key_list(publicacoes_enviadas)").fetchall(), [])
            conexao.execute("UPDATE publicacoes_enviadas SET fila_id=999")
            conexao.commit()
        self.exigir_erro_relacao(caminho, "publicacoes_enviadas.fila_id -> fila_publicacao.id")

    def test_cupom_id_obrigatorio_sem_fk_tambem_e_verificado(self):
        caminho = self.f.criar_legado()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript("""
                CREATE TABLE cupons(id INTEGER PRIMARY KEY);
                CREATE TABLE cupom_aplicabilidade(id INTEGER PRIMARY KEY,cupom_id INTEGER NOT NULL);
                INSERT INTO cupom_aplicabilidade VALUES(1,999);
            """)
        self.exigir_erro_relacao(caminho, "cupom_aplicabilidade.cupom_id -> cupons.id")

    def test_fk_incompativel_bloqueia_com_diagnostico(self):
        caminho = self.f.criar_legado()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript("""
                CREATE TABLE pai_extra(id INTEGER);
                CREATE TABLE filha_extra(pai_id INTEGER REFERENCES pai_extra(id));
            """)
        diagnostico = self.exigir_erro_relacao(caminho, "filha_extra")
        self.assertIn("pai_extra", "; ".join(diagnostico["erros"]))

    def test_relacao_obrigatoria_sem_coluna_ou_sem_tabela_pai_bloqueia(self):
        for modo in ("coluna", "pai"):
            with self.subTest(modo=modo):
                caminho = self.f.criar_legado(self.f.pasta / f"ausente-{modo}.db")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    if modo == "coluna":
                        conexao.execute("CREATE TABLE desempenho_publicacao(id INTEGER PRIMARY KEY)")
                    else:
                        conexao.execute("CREATE TABLE cupom_aplicabilidade(cupom_id INTEGER NOT NULL)")
                    conexao.commit()
                relacao = ("desempenho_publicacao.fila_id -> fila_publicacao.id" if modo == "coluna"
                           else "cupom_aplicabilidade.cupom_id -> cupons.id")
                self.exigir_erro_relacao(caminho, relacao)

    def test_diagnostico_compartilhado_e_somente_leitura_em_banco_valido(self):
        caminho = self.f.criar_legado(historico=True)
        self.assertEqual(self.f.executar_cli(), 0)
        antes = caminho.read_bytes()
        with contextlib.closing(sqlite3.connect(caminho.as_uri() + "?mode=ro", uri=True)) as conexao:
            diagnostico = self.f.seguranca.diagnosticar_integridade_referencial(conexao.cursor())
            self.assertEqual(diagnostico["erros"], [])
            self.assertFalse(conexao.in_transaction)
        self.assertEqual(caminho.read_bytes(), antes)

    def test_banco_valido_preserva_historicos_e_referencias_opcionais(self):
        caminho = self.f.criar_legado(historico=True)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript("""
                UPDATE auditoria_publicacao SET fila_id=999;
                UPDATE fila_publicacao SET carryover_de_id=999 WHERE id=7;
            """)
            conexao.executescript(fixtures.CUPONS_VALIDOS + fixtures.APLICABILIDADE_VALIDA)
            conexao.execute("INSERT INTO cupons(id,codigo) VALUES(1,'SINTETICO')")
            conexao.execute("INSERT INTO cupom_aplicabilidade(cupom_id) VALUES(1)")
            conexao.commit()
        self.criar_desempenho(caminho, fila_id=7)
        antes = self.f.registros(caminho)
        backup, diagnostico = self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
        self.assertEqual(diagnostico["erros"], [])
        self.assertEqual(self.f.registros(backup), antes)
        self.f.exigir_preservacao(antes, caminho)

    def test_falha_referencial_bloqueia_wrapper_e_api_interna_antes_do_ddl(self):
        for rota in ("wrapper", "interna"):
            with self.subTest(rota=rota):
                caminho = self.f.criar_legado(self.f.pasta / f"falha-{rota}.db")
                self.criar_desempenho(caminho, fila_id=999)
                antes = caminho.read_bytes()
                comandos = []
                with self.rastrear(comandos), self.assertRaisesRegex(RuntimeError, "desempenho_publicacao"):
                    if rota == "wrapper":
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
                    else:
                        self.f.seguranca.aplicar_migracao_publicacao(caminho)
                self.exigir_sem_ddl(comandos)
                self.assertEqual(caminho.read_bytes(), antes)
                self.assertFalse((self.f.pasta / "backup.db").exists())

    def test_orfao_introduzido_apos_backup_e_rejeitado_antes_do_ddl(self):
        caminho = self.f.criar_legado()
        original = self.f.migrar.criar_backup_sqlite
        estado_injetado = []

        def backup_e_orfao(*args, **kwargs):
            resultado = original(*args, **kwargs)
            self.criar_desempenho(caminho, fila_id=999)
            estado_injetado.append(caminho.read_bytes())
            return resultado

        comandos = []
        with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=backup_e_orfao), \
             self.rastrear(comandos), self.assertRaisesRegex(RuntimeError, "desempenho_publicacao"):
            self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
        self.assertEqual(caminho.read_bytes(), estado_injetado[0])
        self.exigir_sem_ddl(comandos)

    def test_orfao_criado_no_backfill_causa_rollback_antes_do_commit(self):
        caminho = self.f.criar_legado(historico=True)
        self.criar_desempenho(caminho)
        self.criar_controle(caminho, fila_id=18)
        antes = self.f.esquema(caminho), self.f.registros(caminho)
        abrir = self.f.seguranca._abrir_conexao_publicacao
        ocorrencias = []

        def abrir_com_injecao(*args, **kwargs):
            return self.conexao_com_injecao_no_backfill(
                abrir(*args, **kwargs),
                "INSERT INTO desempenho_publicacao(fila_id,canal) VALUES(999,'sintetico')", ocorrencias)

        with patch.object(self.f.seguranca, "_abrir_conexao_publicacao", side_effect=abrir_com_injecao), \
             self.assertRaisesRegex(RuntimeError, "desempenho_publicacao"):
            self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
        self.assertEqual(ocorrencias, [True])
        self.assertEqual((self.f.esquema(caminho), self.f.registros(caminho)), antes)
        self.assertEqual(self.f.registros(self.f.pasta / "backup.db"), antes[1])

    def test_fk_criada_no_backfill_e_detectada_com_conexao_injetada(self):
        caminho = self.f.criar_legado(historico=True)
        self.criar_controle(caminho, fila_id=18)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript("""
                CREATE TABLE pai_extra(id INTEGER PRIMARY KEY);
                CREATE TABLE filha_extra(pai_id INTEGER REFERENCES pai_extra(id));
            """)
            antes = self.f.esquema(caminho), self.f.registros(caminho)
            conexao.execute("PRAGMA foreign_keys = OFF")
            ocorrencias = []
            injetada = self.conexao_com_injecao_no_backfill(
                conexao, "INSERT INTO filha_extra VALUES(999)", ocorrencias)
            with self.assertRaisesRegex(RuntimeError, "filha_extra.pai_id -> pai_extra.id"):
                self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=injetada)
            self.assertEqual(ocorrencias, [True])
            self.assertFalse(conexao.in_transaction)
        self.assertEqual((self.f.esquema(caminho), self.f.registros(caminho)), antes)


if __name__ == "__main__":
    unittest.main()

import contextlib
import importlib
import io
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit


APP = Path(__file__).resolve().parents[1] / "app"
INDICE_VALIDO = (
    "CREATE UNIQUE INDEX ux_fila_item_data "
    "ON fila_publicacao(item_id, data_operacional)"
)
CUPONS_VALIDOS = """
CREATE TABLE cupons (
    id INTEGER PRIMARY KEY, codigo TEXT NOT NULL, descricao TEXT,
    tipo_desconto TEXT, valor_desconto REAL, desconto_maximo REAL,
    valor_minimo REAL DEFAULT 0, somente_novos_usuarios INTEGER DEFAULT 0,
    inicio DATETIME, fim DATETIME, fonte TEXT, fonte_url TEXT,
    verificado_em DATETIME, ativo INTEGER DEFAULT 1, UNIQUE(codigo,fonte)
);
"""
APLICABILIDADE_VALIDA = """
CREATE TABLE cupom_aplicabilidade (
    id INTEGER PRIMARY KEY, cupom_id INTEGER NOT NULL REFERENCES cupons(id),
    product_id TEXT, item_id TEXT, categoria TEXT,
    aplicavel INTEGER NOT NULL DEFAULT 0, verificado_em DATETIME, observacao TEXT,
    UNIQUE(cupom_id,product_id,item_id)
);
"""


class MigracaoIndiceFilaTest(unittest.TestCase):
    def setUp(self):
        temporario = tempfile.TemporaryDirectory(prefix="bot-indice-fila-")
        self.addCleanup(temporario.cleanup)
        self.pasta = Path(temporario.name).resolve()
        self.banco = self.pasta / "legado.db"
        conectar_original = sqlite3.connect

        def conectar_temporario(database, *args, **kwargs):
            valor = str(database)
            if valor.startswith("file:"):
                valor = unquote(urlsplit(valor).path)
                if os.name == "nt" and valor.startswith("/"):
                    valor = valor[1:]
            caminho = Path(valor).resolve()
            if not caminho.is_relative_to(self.pasta):
                raise AssertionError(f"SQLite fora do teste temporário: {caminho}")
            return conectar_original(database, *args, **kwargs)

        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = lambda *args, **kwargs: False
        dotenv.set_key = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Gravação dotenv proibida"))
        self.enterContext(patch.dict(os.environ, {
            "BOT_PROMOCOES_CAMINHO_BANCO": str(self.banco),
            "MODO_SIMULACAO": "true",
            "PUBLICACAO_ATIVA": "false",
        }, clear=True))
        self.enterContext(patch.dict(sys.modules, {"dotenv": dotenv}))
        self.enterContext(patch.object(sys, "path", [str(APP), *sys.path]))
        self.enterContext(patch("sqlite3.connect", side_effect=conectar_temporario))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Rede proibida")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Processo externo proibido")))
        self.enterContext(patch("webbrowser.open", side_effect=AssertionError("Navegador proibido")))
        for nome in ("caminhos", "seguranca_publicacao", "migrar_publicacao", "fila_publicacao",
                     "revalidar_oferta", "renovar_token", "afiliado", "gerar_promocao", "processar_prontos"):
            sys.modules.pop(nome, None)
        self.seguranca = importlib.import_module("seguranca_publicacao")
        self.migrar = importlib.import_module("migrar_publicacao")
        self.fila = importlib.import_module("fila_publicacao")

    def criar_legado(
        self, caminho=None, indice=None, linhas=None, historico=False,
        definicao_id="INTEGER PRIMARY KEY AUTOINCREMENT",
        collation_item="BINARY", collation_data="BINARY",
        restricao_tabela="", opcoes_tabela="", encoding="UTF-8",
    ):
        caminho = caminho or self.banco
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute(f"PRAGMA encoding='{encoding}'")
            definicao = f"""
                CREATE TABLE fila_publicacao (
                    id {definicao_id},
                    item_id TEXT COLLATE {collation_item},
                    data_operacional TEXT COLLATE {collation_data},
                    produto TEXT,
                    status TEXT,
                    affiliate_url TEXT,
                    mensagem_final TEXT,
                    prova_legada BLOB,
                    fonte TEXT, categoria TEXT, termo TEXT, product_id TEXT,
                    preco REAL, trend_score REAL, deal_score REAL, confianca REAL,
                    opportunity_score REAL, criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                    origem_oportunidade TEXT, carryover_de_id INTEGER,
                    copy_gerada_em DATETIME, copy_editada_em DATETIME,
                    affiliate_url_verificada INTEGER DEFAULT 0,
                    affiliate_url_verificada_em DATETIME, affiliate_product_id TEXT,
                    affiliate_item_id TEXT, affiliate_url_destino TEXT,
                    affiliate_verificacao_modo TEXT, affiliate_social_destino TEXT,
                    oferta_valida INTEGER DEFAULT 0, oferta_revalidada_em DATETIME,
                    titulo_ia TEXT, titulo_ia_provedor TEXT, titulo_manual TEXT,
                    titulo_final TEXT, titulo_origem TEXT, titulo_gerado_em DATETIME,
                    titulo_editado_em DATETIME
                    {restricao_tabela}
                ) {opcoes_tabela}
            """
            conexao.execute(definicao.replace("DATETIME", "TEXT") if "STRICT" in opcoes_tabela else definicao)
            for fila_id, item_id, data in (linhas if linhas is not None else [
                (7, "MLB123", "2026-11-10"),
                (18, "MLB456", "2026-11-10"),
                (31, "MLB123", "2026-11-11"),
            ]):
                conexao.execute("""
                    INSERT INTO fila_publicacao(id,item_id,data_operacional,produto,status,affiliate_url,mensagem_final,prova_legada)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (fila_id, item_id, data, "Produto sintético", "mensagem_pronta",
                      "https://mock.local/afiliado", "Histórico preservado", b"\x00\xff"))
            if indice:
                conexao.execute(indice)
            if historico:
                conexao.executescript("""
                    CREATE TABLE publicacoes_enviadas (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        fila_id INTEGER NOT NULL,
                        canal TEXT NOT NULL,
                        destino TEXT NOT NULL,
                        hash_mensagem TEXT NOT NULL,
                        mensagem_id TEXT,
                        enviado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(fila_id, canal, destino)
                    );
                    INSERT INTO publicacoes_enviadas
                    VALUES (41, 7, 'telegram', 'destino-sintetico', 'hash-historico',
                            'mensagem-sintetica', '2026-11-09 12:00:00');
                    CREATE TABLE auditoria_publicacao (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        fila_id INTEGER, canal TEXT NOT NULL, destino TEXT,
                        acao TEXT NOT NULL, motivo TEXT, hash_mensagem TEXT,
                        criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
                    );
                    INSERT INTO auditoria_publicacao
                    VALUES (55, 7, 'telegram', 'destino-sintetico', 'evento-legado',
                            'Preservar', 'hash-historico', '2026-11-09 12:00:00');
                    CREATE TABLE historico_adicional (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        descricao TEXT, conteudo BLOB
                    );
                    INSERT INTO historico_adicional VALUES (97, 'Dado antigo', X'00FF');
                """)
            conexao.commit()
        return caminho

    def registros(self, caminho):
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            nomes = [x[0] for x in conexao.execute("""
                SELECT name FROM sqlite_master
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name
            """)]
            return {nome: conexao.execute(f'SELECT * FROM "{nome}" ORDER BY rowid').fetchall()
                    for nome in nomes}

    def esquema(self, caminho):
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            return conexao.execute("""
                SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name
            """).fetchall()

    def executar_cli(self, caminho=None, backup="backup.db", aplicar=True):
        argumentos = ["--banco", str(caminho or self.banco)]
        if aplicar:
            argumentos += ["--aplicar", "--backup", str(self.pasta / backup)]
        with contextlib.redirect_stdout(io.StringIO()):
            return self.migrar.main(argumentos)

    def exigir_preservacao(self, anteriores, caminho):
        atuais = self.registros(caminho)
        for nome, linhas in anteriores.items():
            self.assertEqual(atuais[nome], linhas, nome)

    def test_cli_migra_legado_sem_indice_com_backup_e_preserva_registros(self):
        self.criar_legado(historico=True)
        anteriores = self.registros(self.banco)
        esquema_anterior = self.esquema(self.banco)

        self.assertEqual(self.executar_cli(), 0)

        backup = self.pasta / "backup.db"
        self.assertTrue(backup.is_file())
        self.assertEqual(self.registros(backup), anteriores)
        self.assertEqual(self.esquema(backup), esquema_anterior)
        self.exigir_preservacao(anteriores, self.banco)
        diagnostico = self.migrar.executar_pre_verificacao(self.banco)
        self.assertEqual(diagnostico["erros"], [])
        self.assertEqual(diagnostico["estado_indice_fila"], "valido")
        with contextlib.closing(sqlite3.connect(self.banco)) as conexao:
            self.assertEqual(conexao.execute("""
                SELECT fila_id, estado, token_hash, hash_mensagem
                FROM controle_publicacao
            """).fetchall(), [(7, "confirmada", None, "hash-historico")])
            self.assertEqual(conexao.execute("PRAGMA integrity_check").fetchall(), [("ok",)])

    def test_pre_verificacao_distingue_ausencia_sem_criar_indice(self):
        self.criar_legado()
        anterior = self.banco.read_bytes()
        diagnostico = self.migrar.executar_pre_verificacao(self.banco)
        self.assertEqual(diagnostico["erros"], [])
        self.assertEqual(diagnostico["estado_indice_fila"], "ausente")
        self.assertTrue(diagnostico["indice_fila_ausente"])
        self.assertFalse(diagnostico["indice_fila_invalido"])
        self.assertEqual(self.banco.read_bytes(), anterior)
        self.assertEqual(self.executar_cli(aplicar=False), 0)
        self.assertEqual(self.banco.read_bytes(), anterior)

    def test_funcao_publica_aplica_migracao_sem_indice(self):
        self.criar_legado()
        backup, diagnostico = self.migrar.aplicar_migracao(
            self.banco, self.pasta / "backup-funcao.db")
        self.assertTrue(backup.is_file())
        self.assertEqual(diagnostico["estado_indice_fila"], "valido")
        self.assertEqual(diagnostico["erros"], [])

    def test_indice_valido_e_repeticao_preservam_dados_e_ids(self):
        self.criar_legado(indice=INDICE_VALIDO, historico=True)
        diagnostico = self.migrar.executar_pre_verificacao(self.banco)
        self.assertEqual(diagnostico["estado_indice_fila"], "valido")
        self.assertFalse(diagnostico["indice_fila_ausente"])
        self.assertEqual(self.executar_cli(backup="primeiro.db"), 0)
        anteriores = self.registros(self.banco)
        esquema_anterior = self.esquema(self.banco)
        self.assertEqual(self.executar_cli(backup="segundo.db"), 0)
        self.exigir_preservacao(anteriores, self.banco)
        self.assertEqual(self.esquema(self.banco), esquema_anterior)
        with contextlib.closing(sqlite3.connect(self.banco)) as conexao:
            self.assertEqual(conexao.execute("""
                INSERT INTO fila_publicacao(item_id, data_operacional)
                VALUES ('MLB789', '2026-11-11') RETURNING id
            """).fetchone()[0], 32)
            conexao.rollback()

    def test_indices_incompativeis_bloqueiam_sem_modificacao(self):
        indices = [
            "CREATE INDEX ux_fila_item_data ON fila_publicacao(item_id, data_operacional)",
            INDICE_VALIDO + " WHERE item_id IS NOT NULL",
            "CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao(lower(item_id), data_operacional)",
            "CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao(data_operacional, item_id)",
            "CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao(item_id, data_operacional, id)",
            "CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao(id)",
        ]
        for numero, sql in enumerate(indices):
            with self.subTest(sql=sql):
                caminho = self.criar_legado(self.pasta / f"incompativel-{numero}.db", indice=sql)
                anterior = caminho.read_bytes()
                diagnostico = self.migrar.executar_pre_verificacao(caminho)
                self.assertEqual(diagnostico["estado_indice_fila"], "incompativel")
                self.assertTrue(diagnostico["indice_fila_invalido"])
                self.assertTrue(diagnostico["erros"])
                self.assertEqual(self.executar_cli(caminho), 2)
                self.assertEqual(caminho.read_bytes(), anterior)
                self.assertFalse((self.pasta / "backup.db").exists())

    def test_conflitos_de_nome_canonico_bloqueiam_sem_remover_objetos(self):
        objetos = [
            "CREATE TABLE outra(id INTEGER); CREATE INDEX ux_fila_item_data ON outra(id)",
            "CREATE TABLE ux_fila_item_data(id INTEGER)",
            "CREATE VIEW ux_fila_item_data AS SELECT id FROM fila_publicacao",
        ]
        for numero, sql in enumerate(objetos):
            with self.subTest(sql=sql):
                caminho = self.criar_legado(self.pasta / f"nome-{numero}.db")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.executescript(sql)
                anterior = caminho.read_bytes()
                diagnostico = self.migrar.executar_pre_verificacao(caminho)
                self.assertEqual(diagnostico["estado_indice_fila"], "incompativel")
                self.assertTrue(diagnostico["erros"])
                self.assertEqual(self.executar_cli(caminho), 2)
                self.assertEqual(caminho.read_bytes(), anterior)

    def test_duplicidades_sem_indice_continuam_bloqueadas(self):
        self.criar_legado(linhas=[(7, "MLB123", "2026-11-10"), (18, "MLB123", "2026-11-10")])
        anterior = self.banco.read_bytes()
        diagnostico = self.migrar.executar_pre_verificacao(self.banco)
        self.assertEqual(diagnostico["duplicidades_fila"], 1)
        self.assertTrue(diagnostico["erros"])
        self.assertEqual(self.executar_cli(), 2)
        self.assertEqual(self.banco.read_bytes(), anterior)
        self.assertFalse((self.pasta / "backup.db").exists())

    def test_nulos_e_vazios_sem_indice_continuam_bloqueados(self):
        casos = [(None, "2026-11-10"), ("", "2026-11-10"), (" ", "2026-11-10"),
                 ("MLB123", None), ("MLB123", ""), ("MLB123", " ")]
        for numero, (item, data) in enumerate(casos):
            with self.subTest(item=item, data=data):
                caminho = self.criar_legado(self.pasta / f"nulo-{numero}.db", linhas=[(7, item, data)])
                anterior = caminho.read_bytes()
                diagnostico = self.migrar.executar_pre_verificacao(caminho)
                self.assertEqual(diagnostico["nulos_fila"], 1)
                self.assertTrue(diagnostico["erros"])
                self.assertEqual(self.executar_cli(caminho), 2)
                self.assertEqual(caminho.read_bytes(), anterior)

    def test_tabela_e_colunas_necessarias_devem_existir(self):
        definicoes = [
            "CREATE TABLE outra(id INTEGER)",
            "CREATE TABLE fila_publicacao(item_id TEXT, data_operacional TEXT)",
            "CREATE TABLE fila_publicacao(id INTEGER PRIMARY KEY, data_operacional TEXT)",
            "CREATE TABLE fila_publicacao(id INTEGER PRIMARY KEY, item_id TEXT)",
            "CREATE VIEW fila_publicacao AS SELECT 1 AS id, 'MLB123' AS item_id, '2026-11-10' AS data_operacional",
        ]
        for numero, sql in enumerate(definicoes):
            with self.subTest(sql=sql):
                caminho = self.pasta / f"esquema-{numero}.db"
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute(sql)
                anterior = caminho.read_bytes()
                diagnostico = self.migrar.executar_pre_verificacao(caminho)
                self.assertTrue(diagnostico["erros"])
                self.assertEqual(self.executar_cli(caminho), 2)
                self.assertEqual(caminho.read_bytes(), anterior)

    def test_indice_equivalente_com_outro_nome_e_preservado(self):
        self.criar_legado(indice=INDICE_VALIDO.replace("ux_fila_item_data", "indice_legado"))
        self.assertEqual(self.migrar.executar_pre_verificacao(self.banco)["estado_indice_fila"], "ausente")
        self.assertEqual(self.executar_cli(), 0)
        with contextlib.closing(sqlite3.connect(self.banco)) as conexao:
            nomes = {x[1] for x in conexao.execute("PRAGMA index_list(fila_publicacao)")}
        self.assertTrue({"ux_fila_item_data", "indice_legado"}.issubset(nomes))

    def test_consumidores_exigem_indice_antes_e_depois_da_migracao(self):
        self.criar_legado()
        with self.assertRaises(RuntimeError):
            self.fila.criar_tabela_fila()
        with self.assertRaises(RuntimeError):
            self.seguranca.garantir_tabelas_seguranca()
        self.assertEqual(self.executar_cli(), 0)
        self.fila.criar_tabela_fila()
        self.seguranca.garantir_tabelas_seguranca()
        with contextlib.closing(sqlite3.connect(self.banco)) as conexao:
            with self.assertRaises(sqlite3.IntegrityError):
                conexao.execute("""
                    INSERT INTO fila_publicacao(item_id, data_operacional)
                    VALUES ('MLB123', '2026-11-10')
                """)
            conexao.rollback()

    def test_dados_e_esquema_sao_revalidados_apos_backup(self):
        alteracoes = [
            "INSERT INTO fila_publicacao(item_id,data_operacional) VALUES ('MLB123','2026-11-10')",
            "UPDATE fila_publicacao SET item_id=NULL WHERE id=7",
            "ALTER TABLE fila_publicacao RENAME COLUMN item_id TO item_antigo",
            "CREATE INDEX ux_fila_item_data ON fila_publicacao(id)",
        ]
        backup_original = self.migrar.criar_backup_sqlite
        for numero, sql in enumerate(alteracoes):
            with self.subTest(sql=sql):
                caminho = self.criar_legado(self.pasta / f"revalidacao-{numero}.db")
                estado_apos_alteracao = []

                def backup_e_alteracao(origem, destino, **kwargs):
                    resultado = backup_original(origem, destino, **kwargs)
                    with contextlib.closing(sqlite3.connect(origem)) as conexao:
                        conexao.execute(sql)
                        conexao.commit()
                    estado_apos_alteracao.append((self.esquema(origem), self.registros(origem)))
                    return resultado

                with patch.object(self.migrar, "criar_backup_sqlite", side_effect=backup_e_alteracao):
                    self.assertEqual(self.executar_cli(caminho, backup=f"antes-{numero}.db"), 1)
                self.assertTrue(estado_apos_alteracao)
                self.assertEqual((self.esquema(caminho), self.registros(caminho)), estado_apos_alteracao[0])

    def test_validacoes_ocorrem_dentro_da_transacao_antes_do_indice(self):
        self.criar_legado()
        abrir_original = self.seguranca._abrir_conexao_publicacao
        comandos = []

        def abrir_com_rastreamento(*args, **kwargs):
            conexao = abrir_original(*args, **kwargs)
            conexao.set_trace_callback(comandos.append)
            return conexao

        with patch.object(self.seguranca, "_abrir_conexao_publicacao", side_effect=abrir_com_rastreamento):
            self.assertEqual(self.executar_cli(), 0)
        inicio = next(i for i, sql in enumerate(comandos) if sql == "BEGIN IMMEDIATE")
        esquema = next(i for i, sql in enumerate(comandos) if i > inicio and "PRAGMA table_info(fila_publicacao)" in sql)
        duplicidade = next(i for i, sql in enumerate(comandos) if i > inicio and "HAVING COUNT(*) > 1" in sql)
        criacao = next(i for i, sql in enumerate(comandos) if "CREATE UNIQUE INDEX" in sql)
        self.assertLess(inicio, esquema)
        self.assertLess(esquema, duplicidade)
        self.assertLess(duplicidade, criacao)

    def test_falhas_no_ddl_fazem_rollback_do_indice_e_das_tabelas(self):
        abrir_original = self.seguranca._abrir_conexao_publicacao
        for numero, ponto in enumerate(("CREATE UNIQUE INDEX", "CREATE TRIGGER")):
            with self.subTest(ponto=ponto):
                caminho = self.criar_legado(self.pasta / f"rollback-{numero}.db", historico=True)
                anteriores = (self.esquema(caminho), self.registros(caminho))
                falhas = []

                class CursorComFalha:
                    def __init__(self, cursor):
                        self.cursor = cursor

                    def execute(self, sql, *args):
                        if ponto in sql:
                            self_outer.assertTrue(self.cursor.connection.in_transaction)
                            if ponto == "CREATE TRIGGER":
                                self_outer.assertIsNotNone(self.cursor.connection.execute("""
                                    SELECT 1 FROM sqlite_master WHERE name='ux_fila_item_data'
                                """).fetchone())
                            falhas.append(ponto)
                            raise sqlite3.OperationalError("Falha sintética no DDL")
                        return self.cursor.execute(sql, *args)

                    def __getattr__(self, nome):
                        return getattr(self.cursor, nome)

                class ConexaoComFalha:
                    def __init__(self, conexao):
                        self.conexao = conexao

                    def cursor(self):
                        return CursorComFalha(self.conexao.cursor())

                    def __getattr__(self, nome):
                        return getattr(self.conexao, nome)

                self_outer = self
                with patch.object(self.seguranca, "_abrir_conexao_publicacao",
                                  side_effect=lambda *args, **kwargs: ConexaoComFalha(abrir_original(*args, **kwargs))):
                    self.assertEqual(self.executar_cli(caminho, backup=f"rollback-antes-{numero}.db"), 1)
                self.assertEqual(falhas, [ponto])
                self.assertEqual((self.esquema(caminho), self.registros(caminho)), anteriores)
                self.assertTrue((self.pasta / f"rollback-antes-{numero}.db").is_file())

    def test_contrato_id_rejeita_esquemas_incompativeis_antes_do_backup(self):
        casos = [
            ("INTEGER UNIQUE", "", "", [(None, "MLB123", "2026-11-10")]),
            ("INTEGER NOT NULL UNIQUE", "", "", None),
            ("INTEGER", "", "", None),
            ("INTEGER", "", "", [(7, "MLB123", "2026-11-10"), (7, "MLB456", "2026-11-10")]),
            ("INT PRIMARY KEY", "", "", None),
            ("TEXT PRIMARY KEY", "", "", None),
            ("INTEGER PRIMARY KEY DESC", "", "", [(None, "MLB123", "2026-11-10")]),
            ("INTEGER", ", PRIMARY KEY(id, item_id)", "", None),
            ("INTEGER PRIMARY KEY", "", "WITHOUT ROWID", None),
        ]
        for numero, (definicao, restricao, opcoes, linhas) in enumerate(casos):
            for existente in (False, True):
                with self.subTest(id=definicao, restricao=restricao, opcoes=opcoes, indice=existente):
                    caminho = self.criar_legado(
                        self.pasta / f"id-invalido-{numero}-{existente}.db",
                        definicao_id=definicao, restricao_tabela=restricao,
                        opcoes_tabela=opcoes, linhas=linhas,
                        indice=INDICE_VALIDO if existente else None,
                    )
                    anterior = caminho.read_bytes()
                    diagnostico = self.migrar.executar_pre_verificacao(caminho)
                    self.assertTrue(any("fila_publicacao.id" in erro for erro in diagnostico["erros"]))
                    self.assertEqual(self.executar_cli(caminho), 2)
                    self.assertFalse((self.pasta / "backup.db").exists())
                    self.seguranca.CAMINHO_BANCO = caminho
                    with self.assertRaisesRegex(RuntimeError, r"fila_publicacao\.id"):
                        self.seguranca.aplicar_migracao_publicacao()
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        self.assertFalse(self.seguranca._indice_fila_item_data_valido(conexao.cursor()))
                        self.assertFalse(self.fila._indice_fila_item_data_valido(conexao.cursor()))
                    self.assertEqual(caminho.read_bytes(), anterior)

    def test_contrato_id_aceita_alias_rowid_com_e_sem_autoincrement(self):
        casos = [
            ("INTEGER PRIMARY KEY", "", ""),
            ("INTEGER PRIMARY KEY AUTOINCREMENT", "", ""),
            ("INTEGER NOT NULL PRIMARY KEY", "", ""),
            ("INTEGER", ", PRIMARY KEY(id DESC)", ""),
            ("INTEGER PRIMARY KEY", "", "STRICT"),
        ]
        for numero, (definicao, restricao, opcoes) in enumerate(casos):
            with self.subTest(id=definicao, restricao=restricao, opcoes=opcoes):
                caminho = self.criar_legado(
                    self.pasta / f"id-valido-{numero}.db", historico=True,
                    definicao_id=definicao, restricao_tabela=restricao, opcoes_tabela=opcoes,
                )
                anteriores = self.registros(caminho)
                self.assertEqual(self.executar_cli(caminho, backup=f"id-primeiro-{numero}.db"), 0)
                self.exigir_preservacao(anteriores, caminho)
                migrados = self.registros(caminho)
                self.assertEqual(self.executar_cli(caminho, backup=f"id-segundo-{numero}.db"), 0)
                self.exigir_preservacao(migrados, caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    # notnull=0 em table_info não torna nullable um alias real de rowid.
                    fila_id = conexao.execute("""
                        INSERT INTO fila_publicacao(id, item_id, data_operacional)
                        VALUES (NULL, 'MLB789', '2026-11-11') RETURNING id
                    """).fetchone()[0]
                    self.assertEqual(fila_id, 32)
                    self.assertEqual(conexao.execute("SELECT typeof(id) FROM fila_publicacao WHERE id=?", (fila_id,)).fetchone()[0], "integer")
                    with self.assertRaises(sqlite3.IntegrityError):
                        conexao.execute("INSERT INTO fila_publicacao(id,item_id,data_operacional) VALUES (7,'MLB999','2026-11-11')")
                    conexao.rollback()

    def test_collations_compativeis_preservam_comparacao_e_historico(self):
        for numero, (item, data) in enumerate([
            ("BINARY", "BINARY"), ("NOCASE", "BINARY"),
            ("BINARY", "NOCASE"), ("NOCASE", "NOCASE"),
            ("RTRIM", "BINARY"), ("BINARY", "RTRIM"),
        ]):
            for modo in ("ausente", "implicito", "explicito"):
                with self.subTest(item=item, data=data, indice=modo):
                    indice = None if modo == "ausente" else INDICE_VALIDO
                    if modo == "explicito":
                        indice = ("CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao("
                                  f"item_id COLLATE {item.lower()} DESC, data_operacional COLLATE {data.lower()})")
                    caminho = self.criar_legado(
                        self.pasta / f"collation-ok-{numero}-{modo}.db", indice=indice,
                        historico=True, collation_item=item, collation_data=data,
                    )
                    anteriores = self.registros(caminho)
                    diagnostico = self.migrar.executar_pre_verificacao(caminho)
                    self.assertEqual(diagnostico["erros"], [])
                    self.assertEqual(self.executar_cli(caminho, backup=f"collation-antes-{numero}-{modo}.db"), 0)
                    self.exigir_preservacao(anteriores, caminho)
                    self.fila.CAMINHO_BANCO = caminho
                    self.fila.criar_tabela_fila()
                    self.seguranca.garantir_tabelas_seguranca(caminho)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        colunas = [r for r in conexao.execute("PRAGMA index_xinfo('ux_fila_item_data')") if r[5]]
                        self.assertEqual([r[4].upper() for r in colunas], [item, data])
                        compara = "mlb123" if item != "RTRIM" else "MLB123 "
                        sql = "INSERT INTO fila_publicacao(item_id,data_operacional) VALUES (?, '2026-11-10')"
                        if item == "BINARY":
                            conexao.execute(sql, (compara,))
                        else:
                            with self.assertRaises(sqlite3.IntegrityError):
                                conexao.execute(sql, (compara,))
                        conexao.rollback()

    def test_collations_incompativeis_bloqueiam_todos_os_validadores(self):
        casos = [
            ("NOCASE", "BINARY", "BINARY", "BINARY"),
            ("BINARY", "BINARY", "NOCASE", "BINARY"),
            ("BINARY", "NOCASE", "BINARY", "BINARY"),
            ("BINARY", "BINARY", "BINARY", "NOCASE"),
            ("RTRIM", "BINARY", "BINARY", "BINARY"),
            ("BINARY", "BINARY", "RTRIM", "BINARY"),
        ]
        for numero, (item, data, indice_item, indice_data) in enumerate(casos):
            with self.subTest(caso=(item, data, indice_item, indice_data)):
                indice = ("CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao("
                          f"item_id COLLATE {indice_item},data_operacional COLLATE {indice_data})")
                caminho = self.criar_legado(self.pasta / f"collation-invalida-{numero}.db", indice=indice,
                                           collation_item=item, collation_data=data)
                anterior = caminho.read_bytes()
                diagnostico = self.migrar.executar_pre_verificacao(caminho)
                self.assertEqual(diagnostico["estado_indice_fila"], "incompativel")
                self.assertTrue(diagnostico["indice_fila_invalido"])
                self.assertTrue(any("collation" in erro.lower() for erro in diagnostico["erros"]))
                self.assertEqual(self.executar_cli(caminho), 2)
                self.assertFalse((self.pasta / "backup.db").exists())
                self.seguranca.CAMINHO_BANCO = caminho
                self.fila.CAMINHO_BANCO = caminho
                with self.assertRaisesRegex(RuntimeError, "collation"):
                    self.seguranca.aplicar_migracao_publicacao()
                with self.assertRaises(RuntimeError):
                    self.fila.criar_tabela_fila()
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertFalse(self.seguranca._indice_fila_item_data_valido(conexao.cursor()))
                    self.assertFalse(self.fila._indice_fila_item_data_valido(conexao.cursor()))
                self.assertEqual(caminho.read_bytes(), anterior)

    def test_variacao_de_maiusculas_respeita_collation_da_coluna(self):
        linhas = [(7, "MLB123", "2026-11-10"), (18, "mlb123", "2026-11-10")]
        for numero, indice in enumerate((None, INDICE_VALIDO.replace("item_id,", "item_id COLLATE BINARY,"))):
            caminho = self.criar_legado(self.pasta / f"nocase-duplicado-{numero}.db",
                                       collation_item="NOCASE", linhas=linhas, indice=indice)
            anterior = caminho.read_bytes()
            diagnostico = self.migrar.executar_pre_verificacao(caminho)
            self.assertEqual(diagnostico["duplicidades_fila"], 1)
            self.assertEqual(self.executar_cli(caminho), 2)
            self.assertEqual(caminho.read_bytes(), anterior)
        caminho = self.criar_legado(self.pasta / "binary-distintos.db", linhas=linhas)
        self.assertEqual(self.migrar.executar_pre_verificacao(caminho)["erros"], [])
        self.assertEqual(self.executar_cli(caminho), 0)
        self.assertEqual([r[1] for r in self.registros(caminho)["fila_publicacao"]], ["MLB123", "mlb123"])

    def test_comparacao_de_data_tambem_respeita_collation(self):
        for numero, (collation, equivalente) in enumerate((("NOCASE", "dia-a"), ("RTRIM", "DIA-A "))):
            caminho = self.criar_legado(self.pasta / f"data-{numero}.db", collation_data=collation,
                                       linhas=[(7, "MLB123", "DIA-A")])
            self.assertEqual(self.executar_cli(caminho, backup=f"data-antes-{numero}.db"), 0)
            with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                with self.assertRaises(sqlite3.IntegrityError):
                    conexao.execute("INSERT INTO fila_publicacao(item_id,data_operacional) VALUES ('MLB123',?)", (equivalente,))
                conexao.rollback()

    def test_revalida_id_e_collation_dentro_da_transacao_sem_ddl(self):
        casos = [
            "ALTER TABLE fila_publicacao RENAME COLUMN id TO id_legado; ALTER TABLE fila_publicacao ADD COLUMN id INTEGER",
            "CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao(item_id COLLATE BINARY,data_operacional)",
        ]
        for numero, alteracao in enumerate(casos):
            caminho = self.criar_legado(self.pasta / f"contrato-alterado-{numero}.db", collation_item="NOCASE")
            comandos = []
            backup_original = self.migrar.criar_backup_sqlite
            abrir_original = self.seguranca._abrir_conexao_publicacao
            estado_alterado = []

            def backup_e_alteracao(origem, destino, **kwargs):
                resultado = backup_original(origem, destino, **kwargs)
                with contextlib.closing(sqlite3.connect(origem)) as conexao:
                    conexao.executescript(alteracao)
                estado_alterado.append((self.esquema(origem), self.registros(origem)))
                return resultado

            def abrir_com_rastreamento(*args, **kwargs):
                conexao = abrir_original(*args, **kwargs)
                conexao.set_trace_callback(comandos.append)
                return conexao

            with patch.object(self.migrar, "criar_backup_sqlite", side_effect=backup_e_alteracao), \
                 patch.object(self.seguranca, "_abrir_conexao_publicacao", side_effect=abrir_com_rastreamento):
                self.assertEqual(self.executar_cli(caminho, backup=f"contrato-antes-{numero}.db"), 1)
            self.assertIn("BEGIN IMMEDIATE", comandos)
            self.assertIn("ROLLBACK", comandos)
            self.assertFalse(any(sql.lstrip().startswith(("CREATE ", "ALTER ")) for sql in comandos))
            self.assertEqual((self.esquema(caminho), self.registros(caminho)), estado_alterado[0])

    def test_collations_em_bancos_utf16_e_sql_com_comentarios(self):
        for numero, encoding in enumerate(("UTF-16le", "UTF-16be")):
            caminho = self.criar_legado(
                self.pasta / f"encoding-{numero}.db", encoding=encoding,
                collation_item="/* COLLATE BINARY, */ 'nocase'", collation_data="RTRIM",
            )
            self.assertEqual(self.executar_cli(caminho, backup=f"encoding-antes-{numero}.db"), 0)
            self.assertEqual(self.migrar.executar_pre_verificacao(caminho)["erros"], [])

    def test_collation_personalizada_nao_disponivel_bloqueia_antes_do_backup(self):
        with contextlib.closing(sqlite3.connect(self.banco)) as conexao:
            conexao.create_collation("COMERCIAL", lambda a, b: (a > b) - (a < b))
            conexao.execute("""
                CREATE TABLE fila_publicacao (
                    id INTEGER PRIMARY KEY,
                    item_id TEXT COLLATE COMERCIAL,
                    data_operacional TEXT
                )
            """)
            conexao.execute("INSERT INTO fila_publicacao VALUES(7,'MLB123','2026-11-10')")
            conexao.commit()
        anterior = self.banco.read_bytes()
        diagnostico = self.migrar.executar_pre_verificacao(self.banco)
        self.assertTrue(any("collation" in erro.lower() for erro in diagnostico["erros"]))
        self.assertEqual(self.executar_cli(), 2)
        self.assertFalse((self.pasta / "backup.db").exists())
        self.assertEqual(self.banco.read_bytes(), anterior)

    def test_metadados_de_comparacao_desconhecidos_falham_fechados(self):
        self.criar_legado(indice=INDICE_VALIDO)
        esquema = importlib.import_module("esquema_fila")
        anterior = self.banco.read_bytes()
        with contextlib.closing(sqlite3.connect(self.banco)) as conexao:
            class CursorComPlanoDesconhecido:
                def execute(self, sql, *args):
                    if sql.startswith("EXPLAIN"):
                        return self
                    return conexao.cursor().execute(sql, *args)

                def fetchall(self):
                    return plano

            for plano in ([], [(0, "Eq", 0, 0, 0, None)], [(0, "Eq", 0, 0, 0, 123)],
                          [(0, "Eq", 0, 0, 0, "COMERCIAL-8")]):
                with self.subTest(plano=plano):
                    cursor = CursorComPlanoDesconhecido()
                    with self.assertRaisesRegex(ValueError, "Collation"):
                        esquema.validar_contrato_fila(cursor)
                    self.assertFalse(esquema.indice_fila_item_data_valido(cursor))
        self.assertEqual(self.banco.read_bytes(), anterior)


if __name__ == "__main__":
    unittest.main()

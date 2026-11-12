import contextlib
import importlib
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import test_migracao_checks as checks


class MigracaoContratosTest(unittest.TestCase):
    def setUp(self):
        # Antes de importar a aplicação: SQLite restrito à pasta temporária,
        # dotenv falso, rede/processos/navegador bloqueados.
        self.c = checks.MigracaoChecksTest(methodName="runTest")
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.f = self.c.f

    def exigir_rejeicao(self, caminho, motivo, *, estado=None):
        estado = estado or self.c.estado
        antes = estado(caminho)
        diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
        self.assertRegex('; '.join(diagnostico["erros"]), motivo)
        comandos = []
        with self.c.rastrear(comandos), self.assertRaisesRegex(RuntimeError, motivo):
            self.f.migrar.aplicar_migracao(caminho, caminho.with_name("backup-" + caminho.name))
        self.c.exigir_sem_escritas(comandos)
        self.assertEqual(estado(caminho), antes)

    def estado_sem_rowid(self, caminho):
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            nomes = [r[0] for r in conexao.execute("SELECT name FROM main.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            # Os fixtures têm id na primeira coluna; não pressupõe rowid.
            registros = {n: conexao.execute('SELECT * FROM "' + n.replace('"', '""') + '" NOT INDEXED ORDER BY 1').fetchall() for n in nomes}
        return self.f.esquema(caminho), registros

    def alterar_sql(self, conexao, tabela, transformar):
        # Apenas montagem de cenários sintéticos; não regrava registros.
        origem = next(r[2] for r in conexao.execute("PRAGMA database_list") if r[1] == "main")
        self.assertTrue(Path(origem).resolve().is_relative_to(self.f.pasta))
        sql = conexao.execute("SELECT sql FROM main.sqlite_master WHERE type='table' AND name=?", (tabela,)).fetchone()[0]
        alterado = transformar(sql)
        self.assertNotEqual(alterado, sql, "O setup não alterou a condição pretendida.")
        versao = conexao.execute("PRAGMA schema_version").fetchone()[0]
        conexao.execute("PRAGMA writable_schema=ON")
        try:
            conexao.execute("UPDATE main.sqlite_master SET sql=? WHERE type='table' AND name=?", (alterado.strip(), tabela))
            conexao.execute(f"PRAGMA schema_version={versao + 1}")
        finally:
            conexao.execute("PRAGMA writable_schema=OFF")

    def criar_migrado(self, modo, nome="origem"):
        caminho = self.c.criar_legado(modo, nome=nome)
        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"inicial-{nome}-{modo}.db")
        return caminho

    def importar_consumidor(self, nome, caminho):
        sys.modules.pop(nome, None)
        self.addCleanup(sys.modules.pop, nome, None)
        modulo = importlib.import_module(nome)
        modulo.CAMINHO_BANCO = caminho
        return modulo

    def test_referencia_text_007_encontra_pai_mas_escapa_busca_e_unicidade(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                sql = checks.definir_controle().replace("fila_id INTEGER", "fila_id TEXT")
                caminho = self.c.criar_legado(modo, sql)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("""INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                        VALUES('007','telegram','outro','confirmada','hash')""")
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM controle_publicacao c JOIN fila_publicacao f ON f.id=c.fila_id").fetchone(), (1,))
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM controle_publicacao WHERE fila_id=?", (7,)).fetchone(), (0,))
                    conexao.execute("""INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                        VALUES(7,'telegram','outro','confirmada','hash')""")
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM controle_publicacao").fetchone(), (2,))
                    conexao.commit()
                self.exigir_rejeicao(caminho, r"controle_publicacao.fila_id.*afinidade INTEGER")

    def test_controle_sem_coluna_usada_na_confirmacao_nao_pode_ser_aprovado(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                sql = checks.definir_controle().replace("confirmado_em DATETIME,", "")
                caminho = self.c.criar_legado(modo, sql)
                self.exigir_rejeicao(caminho, r"controle_publicacao.*confirmado_em.*ausente")

    def test_default_de_historico_ausente_deve_bloquear_antes_de_ddl(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    sql = conexao.execute("SELECT sql FROM sqlite_master WHERE name='publicacoes_enviadas'").fetchone()[0]
                    versao = conexao.execute("PRAGMA schema_version").fetchone()[0]
                    conexao.execute("PRAGMA writable_schema=ON")
                    try:
                        conexao.execute("UPDATE sqlite_master SET sql=? WHERE name='publicacoes_enviadas'", (sql.replace("DEFAULT CURRENT_TIMESTAMP", ""),))
                        conexao.execute(f"PRAGMA schema_version={versao + 1}")
                    finally:
                        conexao.execute("PRAGMA writable_schema=OFF")
                    conexao.commit()
                self.exigir_rejeicao(caminho, r"publicacoes_enviadas.enviado_em.*DEFAULT CURRENT_TIMESTAMP")

    def test_consumidor_de_desempenho_rejeita_chave_text_antes_de_registrar(self):
        caminho = self.criar_migrado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            self.alterar_sql(conexao, "desempenho_publicacao", lambda s: s.replace("fila_id INTEGER", "fila_id TEXT"))
            conexao.commit()
        antes = self.c.estado(caminho)
        consumidor = self.importar_consumidor("desempenho", caminho)
        ok, motivo = consumidor.registrar_publicacao(7, "telegram")
        self.assertFalse(ok)
        self.assertRegex(motivo, "desempenho_publicacao.fila_id.*afinidade INTEGER")
        self.assertEqual(self.c.estado(caminho), antes)

    def test_consumidor_de_cupons_rejeita_chave_text_antes_de_ddl(self):
        caminho = self.criar_migrado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.executescript(checks.fixtures.CUPONS_VALIDOS + checks.fixtures.APLICABILIDADE_VALIDA)
            self.alterar_sql(conexao, "cupom_aplicabilidade", lambda s: s.replace("cupom_id INTEGER", "cupom_id TEXT"))
            conexao.commit()
        antes = self.c.estado(caminho)
        consumidor = self.importar_consumidor("cupom_hunter", caminho)
        with self.assertRaisesRegex(RuntimeError, "cupom_aplicabilidade.cupom_id.*afinidade INTEGER"):
            consumidor.garantir_tabelas()
        self.assertEqual(self.c.estado(caminho), antes)

    def test_chaves_text_e_real_nas_demais_relacoes_sao_bloqueadas(self):
        for modo in ("DELETE", "WAL"):
            for tabela, coluna in (("publicacoes_enviadas", "fila_id"), ("desempenho_publicacao", "fila_id"),
                                   ("auditoria_publicacao", "fila_id"), ("fila_publicacao", "carryover_de_id"),
                                   ("cupom_aplicabilidade", "cupom_id")):
                for tipo in ("TEXT", "REAL"):
                    with self.subTest(modo=modo, tabela=tabela, tipo=tipo):
                        caminho = self.criar_migrado(modo, tabela + tipo)
                        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                            if tabela == "cupom_aplicabilidade":
                                conexao.executescript(checks.fixtures.CUPONS_VALIDOS + checks.fixtures.APLICABILIDADE_VALIDA)
                            self.alterar_sql(conexao, tabela, lambda s: s.replace(f"{coluna} INTEGER", f"{coluna} {tipo}"))
                            conexao.commit()
                        self.exigir_rejeicao(caminho, rf"{tabela}.{coluna}.*afinidade INTEGER")

    def test_afinidades_inteiras_equivalentes_unificam_7_textos_e_007(self):
        for modo in ("DELETE", "WAL"):
            for tipo in ("INTEGER", "INT", "BIGINT", "NUMERIC", "DECIMAL"):
                with self.subTest(modo=modo, tipo=tipo):
                    sql = checks.definir_controle().replace("fila_id INTEGER", f"fila_id {tipo}")
                    caminho = self.c.criar_legado(modo, sql, tipo)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        conexao.execute("""INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                            VALUES('007','telegram','outro','confirmada','hash')""")
                        self.assertEqual(conexao.execute("SELECT fila_id,typeof(fila_id) FROM controle_publicacao").fetchone(), (7, "integer"))
                        for valor in (7, '7', '007', 7.0):
                            self.assertEqual(conexao.execute("SELECT COUNT(*) FROM controle_publicacao WHERE fila_id=?", (valor,)).fetchone(), (1,))
                            with self.assertRaises(sqlite3.IntegrityError):
                                conexao.execute("""INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                                    VALUES(?,'telegram','outro','confirmada','hash')""", (valor,))
                        conexao.commit()
                    antes = self.f.registros(caminho)["controle_publicacao"]
                    self.assertEqual(self.f.migrar.executar_pre_verificacao(caminho)["erros"], [])
                    self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{tipo}-{modo}.db")
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        self.assertEqual(conexao.execute("SELECT * FROM controle_publicacao WHERE destino='outro'").fetchall(), antes)

    def test_tipos_primarios_sem_geracao_segura_sao_bloqueados(self):
        for modo in ("DELETE", "WAL"):
            for numero, chave in enumerate(("INT PRIMARY KEY", "TEXT PRIMARY KEY", "INTEGER UNIQUE", "INTEGER PRIMARY KEY DESC", "INTEGER PRIMARY KEY DEFAULT 1")):
                with self.subTest(modo=modo, chave=chave):
                    sql = checks.definir_controle().replace("id INTEGER PRIMARY KEY AUTOINCREMENT", f"id {chave}")
                    caminho = self.c.criar_legado(modo, sql, f"pk-{numero}")
                    motivo = r"controle_publicacao.id.*(INTEGER PRIMARY KEY|afinidade INTEGER)"
                    self.exigir_rejeicao(caminho, motivo)

    def test_pk_integer_legada_com_e_sem_autoincrement_e_constraint_de_tabela(self):
        for modo in ("DELETE", "WAL"):
            for numero, sql in enumerate((checks.definir_controle(), checks.definir_controle().replace(" AUTOINCREMENT", ""),
                    checks.definir_controle().replace("id INTEGER PRIMARY KEY AUTOINCREMENT", "id INTEGER").replace("UNIQUE(fila_id,canal,destino)", "PRIMARY KEY(id DESC), UNIQUE(fila_id,canal,destino)"))):
                with self.subTest(modo=modo, numero=numero):
                    caminho = self.c.criar_legado(modo, sql, f"pk-valida-{numero}")
                    self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}-{numero}.db")
                    self.f.seguranca.garantir_tabelas_seguranca(caminho)

    def test_tipo_armazenado_na_auditoria_nao_pode_ser_texto_blob_ou_real(self):
        for modo in ("DELETE", "WAL"):
            for numero, valor in enumerate((b'7', 'nao-inteiro', 7.5)):
                with self.subTest(modo=modo, valor=valor):
                    caminho = self.c.criar_legado(modo, nome=f"armazenado-{numero}")
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        conexao.execute("UPDATE auditoria_publicacao SET fila_id=?", (valor,))
                        conexao.commit()
                    self.exigir_rejeicao(caminho, r"auditoria_publicacao.fila_id.*tipo armazenado incompatível")

    def test_declaracao_inteira_nao_oculta_celula_text_007_legada(self):
        caminho = self.c.criar_legado("DELETE", checks.definir_controle().replace("fila_id INTEGER", "fila_id TEXT"))
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute("""INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                VALUES('007','telegram','outro','confirmada','hash')""")
            self.alterar_sql(conexao, "controle_publicacao", lambda s: s.replace("fila_id TEXT", "fila_id INTEGER"))
            conexao.commit()
            self.assertEqual(conexao.execute("SELECT typeof(fila_id) FROM controle_publicacao").fetchone(), ("text",))
            antes = self.c.estado(caminho)
            with self.assertRaisesRegex(ValueError, "controle_publicacao.fila_id.*tipo armazenado incompatível"):
                self.f.seguranca.validar_tabela_publicacao(conexao.cursor(), "controle_publicacao")
            self.assertEqual(self.c.estado(caminho), antes)

    def test_null_e_referencias_historicas_opcionais_sao_preservados(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("UPDATE auditoria_publicacao SET fila_id=NULL")
                    conexao.execute("UPDATE fila_publicacao SET carryover_de_id=999 WHERE id=7")
                    conexao.commit()
                antes = self.f.registros(caminho)
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                antes.pop("controle_publicacao")
                self.f.exigir_preservacao(antes, caminho)

    def test_not_null_obrigatorio_nao_pode_faltar_em_banco_vazio(self):
        for modo in ("DELETE", "WAL"):
            for tabela, coluna in (("controle_publicacao", "fila_id"), ("controle_publicacao", "tentativas"),
                                   ("publicacoes_enviadas", "destino"), ("desempenho_publicacao", "canal")):
                with self.subTest(modo=modo, tabela=tabela, coluna=coluna):
                    caminho = self.criar_migrado(modo, tabela + coluna)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        self.alterar_sql(conexao, tabela, lambda s: re.sub(rf"({coluna}\s+\w+)\s+NOT NULL", r"\1", s))
                        conexao.commit()
                    self.exigir_rejeicao(caminho, rf"{tabela}.{coluna}.*NOT NULL obrigatório")

    def test_colunas_usadas_pelos_consumidores_nao_podem_faltar(self):
        for modo in ("DELETE", "WAL"):
            for tabela, coluna in (("fila_publicacao", "affiliate_product_id"), ("controle_publicacao", "tentativas"),
                                   ("publicacoes_enviadas", "mensagem_id"), ("desempenho_publicacao", "origem_titulo"), ("auditoria_publicacao", "acao")):
                with self.subTest(modo=modo, tabela=tabela, coluna=coluna):
                    caminho = self.criar_migrado(modo, tabela + coluna)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        conexao.execute(f'ALTER TABLE "{tabela}" RENAME COLUMN "{coluna}" TO "{coluna}_legada"')
                    self.exigir_rejeicao(caminho, rf"{tabela}.{coluna}.*ausente")

    def test_defaults_que_modificam_flags_metricas_e_datas_sao_bloqueados(self):
        for modo in ("DELETE", "WAL"):
            for numero, (tabela, antigo, novo, coluna) in enumerate((
                    ("fila_publicacao", "affiliate_url_verificada INTEGER DEFAULT 0", "affiliate_url_verificada INTEGER DEFAULT 1", "affiliate_url_verificada"),
                    ("desempenho_publicacao", "visualizacoes INTEGER DEFAULT 0", "visualizacoes INTEGER DEFAULT NULL", "visualizacoes"),
                    ("auditoria_publicacao", "DEFAULT CURRENT_TIMESTAMP", "DEFAULT CURRENT_DATE", "criado_em"))):
                with self.subTest(modo=modo, tabela=tabela):
                    caminho = self.criar_migrado(modo, f"default-{numero}")
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        self.alterar_sql(conexao, tabela, lambda s: s.replace(antigo, novo))
                        conexao.commit()
                    self.exigir_rejeicao(caminho, rf"{tabela}.{coluna}.*DEFAULT")

    def test_defaults_e_tipos_booleanos_comprovadamente_equivalentes_sao_aceitos(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.alterar_sql(conexao, "fila_publicacao", lambda s: s.replace("affiliate_url_verificada INTEGER DEFAULT 0", "affiliate_url_verificada BOOLEAN DEFAULT FALSE"))
                    self.alterar_sql(conexao, "controle_publicacao", lambda s: s.replace("DEFAULT 1", "DEFAULT ((+1))"))
                    conexao.commit()
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")

    def test_metrica_legada_aditiva_continua_migrando_sem_recriar_tabela(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_migrado(modo)
                colunas = "quantidade_palavras quantidade_emojis maiusculas tem_exclamacao tem_pergunta relacionamento problema_solucao curiosidade".split()
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("INSERT INTO desempenho_publicacao(fila_id,canal,produto) VALUES(7,'telegram','Histórico')")
                    conexao.commit()
                    for nome in colunas:
                        conexao.execute(f'ALTER TABLE desempenho_publicacao DROP COLUMN "{nome}"')
                    antes = conexao.execute("SELECT id,fila_id,canal,produto,visualizacoes FROM desempenho_publicacao").fetchall()
                self.assertEqual(self.f.migrar.executar_pre_verificacao(caminho)["erros"], [])
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-legado-{modo}.db")
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertEqual(conexao.execute("SELECT id,fila_id,canal,produto,visualizacoes FROM desempenho_publicacao").fetchall(), antes)
                    self.assertEqual(conexao.execute('SELECT ' + ','.join(colunas) + ' FROM desempenho_publicacao').fetchone(), (0,) * 8)

    def test_collations_e_afinidades_de_canal_destino_nao_podem_mudar_identidade(self):
        for modo in ("DELETE", "WAL"):
            for numero, (antigo, novo, motivo) in enumerate((
                    ("canal TEXT NOT NULL", "canal TEXT COLLATE NOCASE NOT NULL", "controle_publicacao.canal.*collation incompatível"),
                    ("destino TEXT NOT NULL", "destino TEXT COLLATE RTRIM NOT NULL", "controle_publicacao.destino.*collation incompatível"),
                    ("destino TEXT NOT NULL", "destino NUMERIC NOT NULL", "controle_publicacao.destino.*afinidade TEXT"))):
                with self.subTest(modo=modo, numero=numero):
                    caminho = self.c.criar_legado(modo, checks.definir_controle().replace(antigo, novo), f"identidade-{numero}")
                    self.exigir_rejeicao(caminho, motivo)

    def test_unique_adicional_restritivo_nao_pode_passar_pelo_contrato(self):
        for modo in ("DELETE", "WAL"):
            for tabela, campos in (("auditoria_publicacao", "canal"), ("desempenho_publicacao", "canal"),
                                    ("publicacoes_enviadas", "fila_id,canal,destino COLLATE NOCASE")):
                with self.subTest(modo=modo, tabela=tabela):
                    caminho = self.criar_migrado(modo, tabela)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        conexao.execute(f'CREATE UNIQUE INDEX restritivo ON "{tabela}"({campos})')
                    self.exigir_rejeicao(caminho, rf"{tabela}.*UNIQUE adicional.*restritivo")

    def test_coluna_adicional_nn_sem_default_bloqueia_mas_default_seguro_e_permitido(self):
        for modo in ("DELETE", "WAL"):
            for numero, definicao in enumerate(("TEXT NOT NULL", "TEXT NOT NULL DEFAULT NULL", "TEXT NOT NULL DEFAULT 'compatível'")):
                with self.subTest(modo=modo, definicao=definicao):
                    caminho = self.c.criar_legado(modo, nome=f"extra-{numero}")
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        conexao.execute(f"ALTER TABLE controle_publicacao ADD COLUMN extra {definicao}")
                    if numero < 2:
                        self.exigir_rejeicao(caminho, "controle_publicacao.extra.*NOT NULL sem DEFAULT")
                    else:
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-extra-{modo}.db")

    def test_fk_declarada_para_outro_pai_nao_pode_passar_com_tabela_vazia(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                sql = checks.definir_controle().replace("REFERENCES fila_publicacao(id)", "REFERENCES outro_pai(id)")
                caminho = self.c.criar_legado(modo, sql)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("CREATE TABLE outro_pai(id INTEGER PRIMARY KEY)")
                self.exigir_rejeicao(caminho, "controle_publicacao.fila_id.*Foreign Key incompatível")

    def test_revalidacao_apos_backup_detecta_tipo_novo_antes_de_ddl(self):
        original = self.f.migrar.criar_backup_sqlite
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                observacoes, comandos = [], []

                def alterar_apos_backup(*args, **kwargs):
                    resultado = original(*args, **kwargs)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        self.alterar_sql(conexao, "controle_publicacao", lambda s: s.replace("fila_id INTEGER", "fila_id TEXT"))
                        conexao.commit()
                    observacoes.append(self.c.estado(caminho))
                    return resultado

                with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=alterar_apos_backup), self.c.rastrear(comandos):
                    with self.assertRaisesRegex(RuntimeError, "controle_publicacao.fila_id.*afinidade INTEGER"):
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.c.exigir_sem_escritas(comandos)
                self.assertEqual(self.c.estado(caminho), observacoes[0])

    def test_validacao_final_reverte_ddl_e_backfill_apos_falha_de_contrato(self):
        garantir = self.f.seguranca.garantir_tabelas_seguranca
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                antes, comandos, observacoes = self.c.estado(caminho), [], []

                def alterar_antes_de_validar(caminho_recebido, *, conexao):
                    observacoes.append((conexao.in_transaction, conexao.execute("SELECT fila_id,estado FROM controle_publicacao").fetchall()))
                    self.alterar_sql(conexao, "controle_publicacao", lambda s: s.replace("fila_id INTEGER", "fila_id TEXT"))
                    return garantir(caminho_recebido, conexao=conexao)

                with patch.object(self.f.seguranca, "garantir_tabelas_seguranca", side_effect=alterar_antes_de_validar), self.c.rastrear(comandos):
                    with self.assertRaisesRegex(RuntimeError, "controle_publicacao.fila_id.*afinidade INTEGER"):
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual(observacoes, [(True, [(7, "confirmada")])])
                self.assertNotIn("COMMIT", comandos)
                self.assertEqual(comandos.count("ROLLBACK"), 1)
                self.assertEqual(self.c.estado(caminho), antes)

    def test_falha_de_contrato_preserva_transacao_do_chamador(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo, checks.definir_controle().replace("fila_id INTEGER", "fila_id TEXT"))
                antes = self.c.estado(caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("BEGIN IMMEDIATE")
                    conexao.execute("INSERT INTO fila_publicacao(item_id,data_operacional) VALUES('PENDENTE','2026-12-01')")
                    comandos = []
                    conexao.set_trace_callback(comandos.append)
                    with self.assertRaisesRegex(RuntimeError, "controle_publicacao.fila_id.*afinidade INTEGER"):
                        self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=conexao, gerenciar_transacao=False)
                    self.assertTrue(conexao.in_transaction)
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM fila_publicacao WHERE item_id='PENDENTE'").fetchone(), (1,))
                    self.assertNotIn("COMMIT", comandos)
                    self.assertNotIn("ROLLBACK", comandos)
                    conexao.execute("ROLLBACK")
                self.assertEqual(self.c.estado(caminho), antes)

    def test_consumidor_nao_interpreta_view_opcional_como_tabela_ausente(self):
        caminho = self.criar_migrado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.create_function("sentinela", 1, lambda x: 1)
            conexao.execute("CREATE VIEW cupons AS SELECT sentinela(1) AS id")
        consumidor = self.importar_consumidor("cupom_hunter", caminho)
        antes = self.f.esquema(caminho)
        with self.assertRaisesRegex(RuntimeError, "cupons.*(view|VIEW|tabela comum)"):
            consumidor.garantir_tabelas()
        self.assertEqual(self.f.esquema(caminho), antes)

    def test_nomes_ascii_equivalentes_das_metricas_nao_provocam_ddl_duplicado(self):
        caminho = self.criar_migrado("WAL")
        colunas = "quantidade_palavras quantidade_emojis maiusculas tem_exclamacao tem_pergunta relacionamento problema_solucao curiosidade".split()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for nome in colunas:
                conexao.execute(f'ALTER TABLE desempenho_publicacao RENAME COLUMN "{nome}" TO "{nome.upper()}"')
        antes = self.c.estado(caminho)
        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup-case.db")
        consumidor = self.importar_consumidor("desempenho", caminho)
        consumidor.garantir_tabela_desempenho()
        self.assertEqual(self.c.estado(caminho), antes)

    def test_consumidor_detecta_null_mesmo_com_not_null_declarado_no_catalogo(self):
        caminho = self.criar_migrado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            self.alterar_sql(conexao, "auditoria_publicacao", lambda s: s.replace("acao TEXT NOT NULL", "acao TEXT"))
            conexao.execute("UPDATE auditoria_publicacao SET acao=NULL")
            self.alterar_sql(conexao, "auditoria_publicacao", lambda s: s.replace("acao TEXT", "acao TEXT NOT NULL"))
            conexao.commit()
        antes = self.c.estado(caminho)
        with self.assertRaisesRegex(RuntimeError, "auditoria_publicacao.acao.*tipo armazenado incompatível"):
            self.f.seguranca.garantir_tabelas_seguranca(caminho)
        self.assertEqual(self.c.estado(caminho), antes)

    def test_strict_any_nao_pode_ser_classificado_como_afinidade_numerica_classica(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                sql = checks.definir_controle().replace("DATETIME", "TEXT").replace("fila_id INTEGER", "fila_id ANY") + " STRICT"
                caminho = self.c.criar_legado(modo, sql)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("""INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                        VALUES('007','telegram','outro','confirmada','hash')""")
                    self.assertEqual(conexao.execute("SELECT typeof(fila_id) FROM controle_publicacao").fetchone(), ("text",))
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM controle_publicacao c JOIN fila_publicacao f ON f.id=c.fila_id").fetchone(), (1,))
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM controle_publicacao WHERE fila_id=?", (7,)).fetchone(), (0,))
                    conexao.rollback()  # A rejeição do esquema deve funcionar também vazio.
                self.exigir_rejeicao(caminho, "controle_publicacao.fila_id.*afinidade INTEGER")

    def test_controle_without_rowid_nao_oferece_id_gerado_compativel(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                sql = checks.definir_controle().replace(" AUTOINCREMENT", "") + " WITHOUT ROWID"
                caminho = self.c.criar_legado(modo, sql)
                self.exigir_rejeicao(caminho, "controle_publicacao.id.*INTEGER PRIMARY KEY.*alias de rowid", estado=self.estado_sem_rowid)

    def test_metadados_minimos_desconhecidos_nao_sao_interpretados_como_sucesso(self):
        caminho = self.c.criar_legado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for defeito in ("consulta", "descricao", "linha"):
                with self.subTest(defeito=defeito):
                    class CursorInvalido:
                        description = None

                        def execute(self, sql, *args):
                            if "pragma_table_xinfo" not in sql:
                                return conexao.execute(sql, *args)
                            if defeito == "consulta":
                                raise sqlite3.OperationalError("metadados indisponíveis")
                            self.description = None if defeito == "descricao" else [(x,) for x in ("cid", "name", "type", "notnull", "dflt_value", "pk", "hidden")]
                            return self

                        def fetchall(self):
                            return [(0, "id", "INTEGER", "tipo desconhecido", None, 1, 0)]

                    with self.assertRaisesRegex(ValueError, "[Mm]etadados|contrato mínimo"):
                        self.f.seguranca.validar_tabela_publicacao(CursorInvalido(), "controle_publicacao")

    def test_revalidacao_nao_reutiliza_collation_antiga_das_chaves_comerciais(self):
        original = self.f.migrar.criar_backup_sqlite
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_migrado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("DROP INDEX ux_fila_item_data")
                    conexao.execute("CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao(item_id COLLATE BINARY,data_operacional COLLATE BINARY)")
                estados, comandos = [], []

                def alterar_apos_backup(*args, **kwargs):
                    resultado = original(*args, **kwargs)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        self.alterar_sql(conexao, "fila_publicacao", lambda s: s.replace("item_id TEXT COLLATE BINARY", "item_id TEXT COLLATE NOCASE"))
                        conexao.commit()
                        self.assertFalse(self.f.seguranca._indice_fila_item_data_valido(conexao.cursor()),
                                         "A nova conexão deve comprovar a incompatibilidade real do índice.")
                    estados.append(self.c.estado(caminho))
                    return resultado

                with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=alterar_apos_backup), self.c.rastrear(comandos):
                    with self.assertRaisesRegex(RuntimeError, "collation|collations|ux_fila"):
                        self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-collation-{modo}.db")
                self.c.exigir_sem_escritas(comandos)
                self.assertEqual(self.c.estado(caminho), estados[0])

    def test_fk_legada_com_chave_pai_implicita_permanece_aceita(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                sql = checks.definir_controle().replace("REFERENCES fila_publicacao(id)", "REFERENCES fila_publicacao")
                caminho = self.c.criar_legado(modo, sql)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertIsNone(conexao.execute("PRAGMA foreign_key_list(controle_publicacao)").fetchone()[4])
                _, diagnostico = self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual(diagnostico["erros"], [])

    def test_identificadores_comerciais_textuais_nao_sao_convertidos(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("UPDATE fila_publicacao SET item_id='007',product_id='0007' WHERE id=18")
                    conexao.commit()
                antes = self.f.registros(caminho)
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                antes.pop("controle_publicacao")
                self.f.exigir_preservacao(antes, caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertEqual(conexao.execute("SELECT item_id,product_id,typeof(item_id),typeof(product_id) FROM fila_publicacao WHERE id=18").fetchone(), ("007", "0007", "text", "text"))

    def test_fk_adicional_em_id_de_auditoria_impede_operacao_legitima(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_migrado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("CREATE TABLE pai_extra(id INTEGER PRIMARY KEY)")
                    conexao.execute("INSERT INTO pai_extra VALUES(55)")
                    self.alterar_sql(conexao, "auditoria_publicacao", lambda s: s.replace(
                        "id INTEGER PRIMARY KEY AUTOINCREMENT", "id INTEGER PRIMARY KEY AUTOINCREMENT REFERENCES pai_extra(id)"))
                    conexao.commit()
                    conexao.execute("PRAGMA foreign_keys=ON")
                    self.assertEqual(conexao.execute("PRAGMA foreign_key_check").fetchall(), [])
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "FOREIGN KEY constraint failed"):
                        conexao.execute("INSERT INTO auditoria_publicacao(fila_id,canal,acao) VALUES(7,'telegram','evento-legitimo')")
                    conexao.rollback()
                self.exigir_rejeicao(caminho, "auditoria_publicacao.id.*Foreign Key adicional")

    def test_fks_opcionais_conhecidas_com_null_permanecem_compativeis(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("UPDATE auditoria_publicacao SET fila_id=NULL")
                    self.alterar_sql(conexao, "auditoria_publicacao", lambda s: s.replace("fila_id INTEGER", "fila_id INTEGER REFERENCES fila_publicacao(id)"))
                    self.alterar_sql(conexao, "fila_publicacao", lambda s: s.replace("carryover_de_id INTEGER", "carryover_de_id INTEGER REFERENCES fila_publicacao(id)"))
                    conexao.commit()
                antes = self.f.registros(caminho)
                _, diagnostico = self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual(diagnostico["erros"], [])
                antes.pop("controle_publicacao")
                self.f.exigir_preservacao(antes, caminho)


if __name__ == "__main__":
    unittest.main()

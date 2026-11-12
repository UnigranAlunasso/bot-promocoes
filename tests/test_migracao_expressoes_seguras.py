import contextlib
import sqlite3
import unittest
from unittest.mock import patch

import test_migracao_checks as checks


class MigracaoExpressoesSegurasTest(unittest.TestCase):
    def setUp(self):
        # Instala a barreira SQLite, dotenv falso e bloqueios externos antes dos imports.
        self.c = checks.MigracaoChecksTest(methodName="runTest")
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.f = self.c.f

    def exigir_collation_rejeitada(self, collation, estado):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                sql = checks.definir_controle().replace("estado TEXT NOT NULL", f"estado TEXT COLLATE {collation} NOT NULL")
                caminho = self.c.criar_legado(modo, sql)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("""
                        INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                        VALUES(18,'telegram','outro',?,'hash-valido')
                    """, (estado,))
                    conexao.commit()
                    # Demonstra o desvio SQLite/Python sem depender de outro erro.
                    self.assertEqual(conexao.execute("SELECT estado='confirmada' FROM controle_publicacao").fetchone(), (1,))
                    self.assertNotEqual(estado, "confirmada")
                self.c.exigir_bloqueio(caminho, rf"[Cc]ollation.*estado.*{collation}")

    def test_nocase_estado_nao_pode_aprovar_confirmada_em_maiusculas(self):
        self.exigir_collation_rejeitada("NOCASE", "CONFIRMADA")

    def test_rtrim_estado_nao_pode_aprovar_confirmada_com_espaco(self):
        self.exigir_collation_rejeitada("RTRIM", "confirmada ")

    def test_check_auxiliar_desconhecido_nao_executa_funcao(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                chamadas = []
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.create_function("sentinela", 1, lambda valor: chamadas.append(valor) or 1)
                    conexao.execute("CREATE TABLE auxiliar(x TEXT CHECK(sentinela(x)))")
                    conexao.execute("INSERT INTO auxiliar VALUES('prova')")
                    conexao.commit()
                    antes = self.c.estado(caminho)
                    chamadas.clear()
                    diagnostico = self.f.seguranca.pre_verificar_migracao_publicacao(caminho, conexao=conexao)
                    self.assertEqual(chamadas, [], "integrity_check executou a função desconhecida da tabela auxiliar")
                    self.assertRegex("; ".join(diagnostico["erros"]), r"auxiliar.*CHECK.*SENTINELA")
                    self.assertIsNone(diagnostico["integridade"])
                    self.assertEqual(self.c.estado(caminho), antes)

    def estado_sem_avaliar_expressoes(self, conexao):
        esquema = conexao.execute("SELECT type,name,tbl_name,sql FROM main.sqlite_master ORDER BY type,name").fetchall()
        registros = {}
        for tipo, nome, _, _ in esquema:
            if tipo != "table" or nome.startswith("sqlite_"):
                continue
            seguro = nome.replace('"', '""')
            colunas = [r[1] for r in conexao.execute(f'PRAGMA main.table_xinfo("{seguro}")') if r[6] == 0]
            campos = ','.join('"' + c.replace('"', '""') + '"' for c in colunas)
            registros[nome] = conexao.execute(f'SELECT {campos} FROM main."{seguro}" NOT INDEXED ORDER BY rowid').fetchall()
        return esquema, registros

    def exigir_objeto_desconhecido_bloqueado(self, alvo, diagnostico):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo, alvo=alvo):
                caminho = self.c.criar_legado(modo)
                chamadas = []
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.create_function("sentinela", 1, lambda x: chamadas.append(x) or 1, deterministic=True)
                    if alvo in {"VIRTUAL", "STORED"}:
                        conexao.execute(f"CREATE TABLE auxiliar(id INTEGER PRIMARY KEY,x TEXT,g INT AS(sentinela(x)) {alvo})")
                        conexao.execute("INSERT INTO auxiliar(id,x) VALUES(1,'prova')")
                    elif alvo == "DEFAULT":
                        conexao.execute("CREATE TABLE auxiliar(id INTEGER PRIMARY KEY,x TEXT,d TEXT DEFAULT(sentinela('prova')))")
                        conexao.execute("INSERT INTO auxiliar VALUES(1,'prova','original')")
                    else:
                        conexao.execute("CREATE TABLE auxiliar(id INTEGER PRIMARY KEY,x TEXT)")
                        conexao.execute("INSERT INTO auxiliar VALUES(1,'prova')")
                        if alvo == "expressao":
                            conexao.execute('CREATE INDEX indice_sentinela ON auxiliar("sentinela"(x))')
                        elif alvo == "parcial":
                            conexao.execute("CREATE INDEX indice_sentinela ON auxiliar(x) WHERE sentinela(x)")
                    conexao.commit()
                    antes = self.estado_sem_avaliar_expressoes(conexao)
                    chamadas.clear()
                    comandos = []
                    conexao.set_trace_callback(comandos.append)
                    resultado = self.f.seguranca.pre_verificar_migracao_publicacao(caminho, conexao=conexao)
                    self.assertEqual(chamadas, [])
                    self.assertRegex('; '.join(resultado["erros"]), diagnostico)
                    self.assertIsNone(resultado["integridade"])
                    self.assertFalse(any('PRAGMA MAIN.INTEGRITY_CHECK' in s.upper() for s in comandos))
                    self.c.exigir_sem_escritas(comandos)
                    conexao.execute("BEGIN IMMEDIATE")
                    with self.assertRaisesRegex(RuntimeError, diagnostico):
                        self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=conexao, gerenciar_transacao=False)
                    self.assertTrue(conexao.in_transaction)
                    self.assertEqual(chamadas, [])
                    self.assertEqual(self.estado_sem_avaliar_expressoes(conexao), antes)
                    conexao.execute("ROLLBACK")
                    self.assertEqual(self.estado_sem_avaliar_expressoes(conexao), antes)

    def test_indice_de_expressao_nao_executa_funcao(self):
        self.exigir_objeto_desconhecido_bloqueado("expressao", "indice_sentinela.*expressão não classificada")

    def test_indice_parcial_nao_executa_funcao_do_predicado(self):
        self.exigir_objeto_desconhecido_bloqueado("parcial", "indice_sentinela.*SENTINELA")

    def test_coluna_gerada_virtual_nao_executa_funcao(self):
        self.exigir_objeto_desconhecido_bloqueado("VIRTUAL", "auxiliar.*coluna gerada")

    def test_coluna_gerada_stored_e_bloqueada_antes_de_escritas(self):
        self.exigir_objeto_desconhecido_bloqueado("STORED", "auxiliar.*coluna gerada")

    def test_default_desconhecido_nao_executa_funcao(self):
        self.exigir_objeto_desconhecido_bloqueado("DEFAULT", "auxiliar.*DEFAULT.*sentinela")

    def test_binary_declarada_e_modificadores_binary_sao_preservados(self):
        for modo in ("DELETE", "WAL"):
            for numero, nome in enumerate(('BINARY', '"bInArY"', "'BiNaRy'")):
                with self.subTest(modo=modo, nome=nome):
                    sql = checks.definir_controle(
                        estados=checks.ESTADOS.replace('estado', '(estado COLLATE "BINARY")'),
                        tokens=checks.TOKENS.replace('estado', 'estado COLLATE binary'),
                    ).replace("estado TEXT NOT NULL", f"estado TEXT COLLATE /* comparação */ {nome} NOT NULL")
                    caminho = self.c.criar_legado(modo, sql, f"binary-{numero}")
                    antes = self.f.esquema(caminho)
                    backup, posterior = self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{numero}-{modo}.db")
                    self.assertEqual(posterior["erros"], [])
                    self.assertEqual(posterior["integridade"], "ok")
                    self.f.seguranca.garantir_tabelas_seguranca(caminho)
                    self.assertEqual([r for r in self.f.esquema(caminho) if r[1] == "controle_publicacao"],
                                     [r for r in antes if r[1] == "controle_publicacao"])
                    self.assertEqual(self.f.registros(backup)["auditoria_publicacao"], self.f.registros(caminho)["auditoria_publicacao"])

    def test_modificador_collate_incompativel_no_check_e_identificado(self):
        for modo in ("DELETE", "WAL"):
            for collation in ("NOCASE", "RTRIM"):
                with self.subTest(modo=modo, collation=collation):
                    sql = checks.definir_controle(estados=checks.ESTADOS.replace("estado", f"estado COLLATE {collation}"))
                    caminho = self.c.criar_legado(modo, sql, collation)
                    self.c.exigir_bloqueio(caminho, rf"CHECK.*Collation explícita.*{collation}")

    def test_legado_sem_controle_com_default_literal_e_indice_parcial_simples_continua_valido(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.f.criar_legado(self.f.pasta / f"legado-{modo}.db", historico=True)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute(f"PRAGMA journal_mode={modo}")
                    conexao.execute("CREATE TABLE auxiliar(id INTEGER PRIMARY KEY,x TEXT DEFAULT 'sentinela(CHECK COLLATE)',n INT DEFAULT(-1))")
                    conexao.execute("CREATE INDEX indice_legado ON auxiliar(x) WHERE x IS NOT NULL")
                    conexao.execute("INSERT INTO auxiliar(id) VALUES(1)")
                    conexao.commit()
                antes = self.f.registros(caminho)
                _, posterior = self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual(posterior["erros"], [])
                self.f.exigir_preservacao(antes, caminho)

    def test_consumidor_rejeita_collation_e_check_auxiliar_sem_executar(self):
        for modo in ("DELETE", "WAL"):
            for alvo in ("collation", "funcao"):
                with self.subTest(modo=modo, alvo=alvo):
                    sql = checks.definir_controle()
                    if alvo == "collation":
                        sql = sql.replace("estado TEXT NOT NULL", "estado TEXT COLLATE NOCASE NOT NULL")
                    caminho = self.c.criar_legado(modo, sql, alvo)
                    self.c.preparar_consumidor(caminho)
                    chamadas = []
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        if alvo == "funcao":
                            conexao.create_function("sentinela", 1, lambda x: chamadas.append(x) or 1)
                            conexao.execute("CREATE TABLE auxiliar(x CHECK(sentinela(x)))")
                            conexao.execute("INSERT INTO auxiliar VALUES('prova')")
                            conexao.commit()
                        antes = self.estado_sem_avaliar_expressoes(conexao)
                        chamadas.clear()
                        motivo = "[Cc]ollation.*estado.*NOCASE" if alvo == "collation" else "auxiliar.*CHECK.*SENTINELA"
                        with self.assertRaisesRegex(RuntimeError, motivo):
                            self.f.seguranca.garantir_tabelas_seguranca(caminho, conexao=conexao)
                        self.assertEqual(chamadas, [])
                        self.assertEqual(self.estado_sem_avaliar_expressoes(conexao), antes)

    def test_backup_direto_bloqueia_check_auxiliar_sem_executar(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                chamadas = []
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.create_function("sentinela", 1, lambda x: chamadas.append(x) or 1)
                    conexao.execute("CREATE TABLE auxiliar(x CHECK(sentinela(x)))")
                    conexao.execute("INSERT INTO auxiliar VALUES('prova')")
                    conexao.commit()
                    antes = self.c.estado(caminho)
                    chamadas.clear()
                    with self.assertRaisesRegex(ValueError, "auxiliar.*CHECK.*SENTINELA"):
                        self.f.migrar.criar_backup_sqlite(caminho, self.f.pasta / f"backup-{modo}.db", conexao_origem=conexao)
                    self.assertFalse((self.f.pasta / f"backup-{modo}.db").exists())
                    self.assertEqual(chamadas, [])
                    self.assertEqual(self.c.estado(caminho), antes)

    def test_snapshot_do_backup_e_classificado_antes_do_integrity_check(self):
        caminho = self.c.criar_legado("WAL")
        validar = self.f.migrar.validar_expressoes_esquema

        def alterar_apos_classificar_origem(cursor):
            validar(cursor)
            with contextlib.closing(sqlite3.connect(caminho)) as outra:
                outra.create_function("sentinela", 1, lambda x: 1)
                outra.execute("CREATE TABLE auxiliar(x CHECK(sentinela(x)))")
                outra.execute("INSERT INTO auxiliar VALUES('prova')")
                outra.commit()

        # A origem é classificada; a alteração simula a janela até o snapshot.
        with patch.object(self.f.migrar, "validar_expressoes_esquema", side_effect=alterar_apos_classificar_origem):
            with self.assertRaisesRegex(ValueError, "auxiliar.*CHECK.*SENTINELA"):
                self.f.migrar.criar_backup_sqlite(caminho, self.f.pasta / "snapshot.db")

    def test_revalidacao_apos_backup_bloqueia_collation_e_funcao_antes_de_ddl(self):
        original = self.f.migrar.criar_backup_sqlite
        for modo in ("DELETE", "WAL"):
            for alvo in ("collation", "funcao"):
                with self.subTest(modo=modo, alvo=alvo):
                    caminho = self.c.criar_legado(modo, nome=alvo)
                    estados, chamadas, comandos = [], [], []

                    def alterar_apos_backup(*args, **kwargs):
                        resultado = original(*args, **kwargs)
                        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                            if alvo == "collation":
                                self.c.alterar_sql_sintetico(conexao, checks.definir_controle().replace("estado TEXT NOT NULL", "estado TEXT COLLATE NOCASE NOT NULL"))
                            else:
                                conexao.create_function("sentinela", 1, lambda x: chamadas.append(x) or 1)
                                conexao.execute("CREATE TABLE auxiliar(x CHECK(sentinela(x)))")
                                conexao.execute("INSERT INTO auxiliar VALUES('prova')")
                            conexao.commit()
                        estados.append(self.c.estado(caminho))
                        chamadas.clear()
                        return resultado

                    motivo = "[Cc]ollation.*estado.*NOCASE" if alvo == "collation" else "auxiliar.*CHECK.*SENTINELA"
                    with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=alterar_apos_backup), self.c.rastrear(comandos):
                        with self.assertRaisesRegex(RuntimeError, motivo):
                            self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{alvo}-{modo}.db")
                    self.c.exigir_sem_escritas(comandos)
                    self.assertEqual(chamadas, [])
                    self.assertEqual(self.c.estado(caminho), estados[0])

    def test_validacao_final_reverte_ddl_e_backfill_diante_dos_dois_bloqueadores(self):
        garantir = self.f.seguranca.garantir_tabelas_seguranca
        for modo in ("DELETE", "WAL"):
            for alvo in ("collation", "funcao"):
                with self.subTest(modo=modo, alvo=alvo):
                    caminho = self.c.criar_legado(modo, nome=alvo)
                    antes, chamadas, observacoes, comandos = self.c.estado(caminho), [], [], []

                    def alterar_antes_de_validar(caminho_recebido, *, conexao):
                        observacoes.append((conexao.in_transaction, conexao.execute("SELECT fila_id,estado FROM controle_publicacao").fetchall()))
                        if alvo == "collation":
                            self.c.alterar_sql_sintetico(conexao, checks.definir_controle().replace("estado TEXT NOT NULL", "estado TEXT COLLATE RTRIM NOT NULL"))
                        else:
                            conexao.create_function("sentinela", 1, lambda x: chamadas.append(x) or 1)
                            conexao.execute("CREATE TABLE auxiliar(x CHECK(sentinela(x)))")
                        return garantir(caminho_recebido, conexao=conexao)

                    motivo = "[Cc]ollation.*estado.*RTRIM" if alvo == "collation" else "auxiliar.*CHECK.*SENTINELA"
                    with patch.object(self.f.seguranca, "garantir_tabelas_seguranca", side_effect=alterar_antes_de_validar), self.c.rastrear(comandos):
                        with self.assertRaisesRegex(RuntimeError, motivo):
                            self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{alvo}-{modo}.db")
                    self.assertEqual(observacoes, [(True, [(7, "confirmada")])])
                    self.assertNotIn("COMMIT", comandos)
                    self.assertEqual(comandos.count("ROLLBACK"), 1)
                    self.assertEqual(chamadas, [])
                    self.assertEqual(self.c.estado(caminho), antes)

    def test_erros_ou_metadados_desconhecidos_do_catalogo_falham_fechado(self):
        caminho = self.c.criar_legado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for alvo in ("consulta", "descricao", "linha"):
                with self.subTest(alvo=alvo):
                    class CursorInvalido:
                        description = None

                        def execute(self, sql, *args):
                            if "SELECT type, name, tbl_name, sql" not in sql:
                                return conexao.execute(sql, *args)
                            if alvo == "consulta":
                                raise sqlite3.OperationalError("catálogo indisponível")
                            self.description = None if alvo == "descricao" else [(x,) for x in ("type", "name", "tbl_name", "sql")]
                            return self

                        def fetchall(self):
                            return [("tipo_desconhecido", "auxiliar", "auxiliar", "SQL desconhecido")]

                    with self.assertRaisesRegex(ValueError, "Metadados|catálogo|Objetos"):
                        self.f.seguranca.validar_expressoes_esquema(CursorInvalido())

    def test_predicado_nao_disfarca_funcao_com_operador_ou_nome_de_coluna(self):
        for modo in ("DELETE", "WAL"):
            for operador, expressao in (("like", "x LIKE 'p%'"), ("->", "x -> '$.campo'")):
                with self.subTest(modo=modo, operador=operador):
                    caminho = self.c.criar_legado(modo, nome="like" if operador == "like" else "json")
                    chamadas = []
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        conexao.create_function(operador, 2, lambda a, b: chamadas.append((a, b)) or 1, deterministic=True)
                        conexao.execute('CREATE TABLE auxiliar(id INTEGER PRIMARY KEY,x TEXT,"LIKE" TEXT)')
                        conexao.execute("INSERT INTO auxiliar VALUES(1,'prova',NULL)")
                        conexao.execute(f"CREATE INDEX indice_operador ON auxiliar(x) WHERE {expressao}")
                        conexao.commit()
                        self.assertTrue(chamadas, "O setup precisa comprovar que o operador chama a função registrada.")
                        chamadas.clear()
                        antes = self.estado_sem_avaliar_expressoes(conexao)
                        diagnostico = self.f.seguranca.pre_verificar_migracao_publicacao(caminho, conexao=conexao)
                        self.assertRegex('; '.join(diagnostico["erros"]), "indice_operador.*(operador|predicado).*classific")
                        self.assertEqual(chamadas, [])
                        self.assertEqual(self.estado_sem_avaliar_expressoes(conexao), antes)

    def test_default_com_prefixo_constante_nao_oculta_funcao(self):
        caminho = self.c.criar_legado("DELETE")
        chamadas = []
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.create_function("sentinela", 1, lambda x: chamadas.append(x) or 1)
            conexao.execute("CREATE TABLE auxiliar(x TEXT DEFAULT(1 AND sentinela('prova')))")
            conexao.execute("INSERT INTO auxiliar VALUES('original')")
            conexao.commit()
            diagnostico = self.f.seguranca.pre_verificar_migracao_publicacao(caminho, conexao=conexao)
            self.assertRegex('; '.join(diagnostico["erros"]), "auxiliar.*DEFAULT.*sentinela")
            self.assertEqual(chamadas, [])

    def test_snapshot_impede_novo_esquema_entre_classificacao_e_integrity_check(self):
        validar = self.f.seguranca.validar_expressoes_esquema
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                chamadas, observacoes = [], []

                def alterar_em_outra_conexao(cursor):
                    validar(cursor)
                    with contextlib.closing(sqlite3.connect(caminho, timeout=0)) as outra:
                        outra.create_function("sentinela", 1, lambda x: chamadas.append(x) or 1)
                        try:
                            outra.execute("CREATE TABLE auxiliar(x CHECK(sentinela(x)))")
                            outra.execute("INSERT INTO auxiliar VALUES('prova')")
                            outra.commit()
                        except sqlite3.OperationalError as erro:
                            self.assertEqual(modo, "DELETE")
                            self.assertIn("locked", str(erro))
                            outra.rollback()
                            observacoes.append("bloqueado")
                        else:
                            observacoes.append("outro snapshot")
                    chamadas.clear()

                with patch.object(self.f.seguranca, "validar_expressoes_esquema", side_effect=alterar_em_outra_conexao):
                    diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
                self.assertEqual(diagnostico["erros"], [])
                self.assertEqual(diagnostico["integridade"], "ok")
                self.assertEqual(chamadas, [])
                self.assertEqual(observacoes, ["bloqueado" if modo == "DELETE" else "outro snapshot"])
                if modo == "WAL":
                    posterior = self.f.migrar.executar_pre_verificacao(caminho)
                    self.assertRegex('; '.join(posterior["erros"]), "auxiliar.*CHECK.*SENTINELA")

    def test_diagnostico_preserva_transacao_e_trabalho_do_chamador(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.c.criar_legado(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    chamadas = []
                    conexao.create_function("sentinela", 1, lambda x: chamadas.append(x) or 1)
                    conexao.execute("CREATE TABLE auxiliar(x CHECK(sentinela(x)))")
                    conexao.execute("BEGIN IMMEDIATE")
                    conexao.execute("INSERT INTO fila_publicacao(item_id,data_operacional) VALUES('PENDENTE','2026-12-01')")
                    comandos = []
                    conexao.set_trace_callback(comandos.append)
                    diagnostico = self.f.seguranca.pre_verificar_migracao_publicacao(caminho, conexao=conexao)
                    self.assertRegex('; '.join(diagnostico["erros"]), "auxiliar.*CHECK.*SENTINELA")
                    self.assertTrue(conexao.in_transaction)
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM fila_publicacao WHERE item_id='PENDENTE'").fetchone(), (1,))
                    self.assertNotIn("COMMIT", comandos)
                    self.assertNotIn("ROLLBACK", comandos)
                    self.assertEqual(chamadas, [])
                    conexao.execute("ROLLBACK")


if __name__ == "__main__":
    unittest.main()

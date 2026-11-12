import contextlib
import re
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

import test_migracao_indice_fila as fixtures


ESTADOS = "estado IN ('reservada','enviando','confirmada','incerta','cancelada_sem_envio')"
TOKENS = """((estado IN ('reservada','enviando')
             AND token_hash IS NOT NULL AND confirmacao_hash IS NOT NULL)
         OR (estado IN ('confirmada','incerta','cancelada_sem_envio') AND token_hash IS NULL))"""


def definir_controle(estados=ESTADOS, tokens=TOKENS, not_null="NOT NULL", adicional=""):
    check_estados = f"CHECK({estados})" if estados is not None else ""
    check_tokens = f"CHECK({tokens})," if tokens is not None else ""
    return f"""
        CREATE TABLE controle_publicacao (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fila_id INTEGER NOT NULL REFERENCES fila_publicacao(id),
            canal TEXT NOT NULL, destino TEXT NOT NULL,
            estado TEXT {not_null} {check_estados},
            token_hash TEXT, hash_mensagem TEXT NOT NULL,
            confirmacao_hash TEXT, confirmado_humanamente_em DATETIME,
            tentativas INTEGER NOT NULL DEFAULT 1,
            reservado_em DATETIME, envio_iniciado_em DATETIME, confirmado_em DATETIME,
            atualizado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            mensagem_id TEXT, motivo_ultimo_estado TEXT,
            {check_tokens} {adicional}
            UNIQUE(fila_id,canal,destino)
        )
    """


class MigracaoChecksTest(unittest.TestCase):
    def setUp(self):
        # Ativa a barreira SQLite, o dotenv falso e os bloqueios externos antes dos imports.
        self.f = fixtures.MigracaoIndiceFilaTest(methodName="runTest")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def criar_legado(self, modo, sql=None, nome="origem"):
        caminho = self.f.criar_legado(self.f.pasta / f"{nome}-{modo}.db", historico=True)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            self.assertEqual(conexao.execute(f"PRAGMA journal_mode={modo}").fetchone()[0].upper(), modo)
            conexao.execute(sql or definir_controle())
            conexao.commit()
        return caminho

    def estado(self, caminho):
        return self.f.esquema(caminho), self.f.registros(caminho)

    def rastrear(self, comandos):
        abrir = self.f.seguranca._abrir_conexao_publicacao

        def abrir_rastreado(*args, **kwargs):
            conexao = abrir(*args, **kwargs)
            conexao.set_trace_callback(comandos.append)
            return conexao

        return patch.object(self.f.seguranca, "_abrir_conexao_publicacao", side_effect=abrir_rastreado)

    def exigir_sem_escritas(self, comandos):
        self.assertFalse([sql for sql in comandos if sql.lstrip().upper().startswith(
            ("CREATE ", "ALTER ", "INSERT ", "UPDATE ", "DELETE ", "COMMIT"))])

    def exigir_bloqueio(self, caminho, diagnostico_esperado, rota="wrapper"):
        antes = self.estado(caminho)
        diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
        self.assertTrue(diagnostico["esquema_controle_incompativel"])
        self.assertRegex("; ".join(diagnostico["erros"]), diagnostico_esperado)
        comandos = []
        with self.rastrear(comandos), self.assertRaisesRegex(RuntimeError, diagnostico_esperado):
            if rota == "wrapper":
                self.f.migrar.aplicar_migracao(caminho, caminho.with_name(f"backup-{caminho.name}"))
            else:
                self.f.seguranca.aplicar_migracao_publicacao(caminho)
        self.exigir_sem_escritas(comandos)
        self.assertEqual(self.estado(caminho), antes)

    def test_regressao_check_enfraquecido_or_1_bloqueia_antes_de_escritas(self):
        for modo in ("DELETE", "WAL"):
            for alvo in ("estados", "tokens", "ambos"):
                with self.subTest(modo=modo, alvo=alvo):
                    sql = definir_controle(
                        estados=f"({ESTADOS}) OR 1" if alvo in {"estados", "ambos"} else ESTADOS,
                        tokens=f"({TOKENS}) OR 1" if alvo in {"tokens", "ambos"} else TOKENS)
                    caminho = self.criar_legado(modo, sql, alvo)
                    self.exigir_bloqueio(caminho, "CHECK.*tautológico")

    def test_regressao_check_adicional_proibindo_confirmada_bloqueia(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo, definir_controle(adicional="CHECK(estado <> 'confirmada'),"))
                self.exigir_bloqueio(caminho, "CHECK.*confirmada")

    def test_regressao_estado_sql_null_e_contado_e_rejeitado(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo, definir_controle(not_null=""))
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("""
                        INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                        VALUES(18,'telegram','outro',NULL,'hash-valido')
                    """)
                    conexao.commit()
                diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
                self.assertEqual(diagnostico["controles_inconsistentes"], 1,
                                 "O SQL NULL ficou fora da contagem de controles inconsistentes.")
                self.exigir_bloqueio(caminho, "estado.*NULL")

    def test_checks_canonicos_sao_aceitos_e_historicos_preservados(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes = self.f.registros(caminho)
                self.assertEqual(self.f.migrar.executar_pre_verificacao(caminho)["erros"], [])
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.f.seguranca.garantir_tabelas_seguranca(caminho)
                antes.pop("controle_publicacao")  # O backfill acrescenta o controle histórico.
                self.f.exigir_preservacao(antes, caminho)

    def test_variantes_legitimas_de_caixa_comentarios_e_aspas_sao_preservadas(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                sql = definir_controle()
                for nome in ("controle_publicacao", "estado", "token_hash", "confirmacao_hash", "fila_id", "canal", "destino"):
                    sql = re.sub(r'\b' + nome + r'\b', f'"{nome.upper()}"', sql)
                sql = sql.replace("CHECK", "cHeCk /* contrato */").replace("IS NOT NULL", "is /* obrigatório */ not null")
                caminho = self.criar_legado(modo, sql)
                antes = self.f.esquema(caminho)
                self.assertEqual(self.f.migrar.executar_pre_verificacao(caminho)["erros"], [])
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                depois = self.f.esquema(caminho)
                self.assertEqual([r for r in depois if r[1] == "CONTROLE_PUBLICACAO"],
                                 [r for r in antes if r[1] == "CONTROLE_PUBLICACAO"])

    def test_check_desconhecido_e_bloqueado_com_diagnostico(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo, definir_controle(adicional="CHECK(length(hash_mensagem) > 0),"))
                self.exigir_bloqueio(caminho, "CHECK.*(desconhecid|não reconhecid|não demonstrada)")

    def test_sql_do_check_desconhecido_nao_e_executado_pela_pre_verificacao(self):
        caminho = self.f.criar_legado(historico=True)
        chamadas = []
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.create_function("sentinela", 1, lambda valor: chamadas.append(valor) or 1)
            conexao.execute(definir_controle(adicional="CHECK(sentinela(estado)),"))
            conexao.execute("""
                INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                VALUES(18,'telegram','outro','confirmada','hash-valido')
            """)
            conexao.commit()
            chamadas.clear()
            diagnostico = self.f.seguranca.pre_verificar_migracao_publicacao(caminho, conexao=conexao)
            self.assertEqual(chamadas, [], "A pré-verificação executou SQL desconhecido do CHECK.")
            self.assertRegex("; ".join(diagnostico["erros"]), "CHECK.*SENTINELA")
            self.assertIsNone(diagnostico["integridade"])
        # A ausência da função em uma nova conexão também não pode ocultar o motivo.
        self.assertRegex("; ".join(self.f.migrar.executar_pre_verificacao(caminho)["erros"]), "CHECK.*SENTINELA")

    def preparar_consumidor(self, caminho):
        # Copia somente os outros objetos de um banco sintético canônico. O
        # controle sob teste não passa pela migração nem é reconstruído.
        base = self.f.pasta / "base-consumidor.db"
        if not base.exists():
            self.f.criar_legado(base)
            self.f.migrar.aplicar_migracao(base, self.f.pasta / "base-backup.db")
        with contextlib.closing(sqlite3.connect(base)) as conexao:
            objetos = conexao.execute("""
                SELECT type,name,sql FROM main.sqlite_master WHERE sql IS NOT NULL
                ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 ELSE 2 END
            """).fetchall()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for tipo, nome, sql in objetos:
                if not conexao.execute("SELECT 1 FROM main.sqlite_master WHERE type=? AND name=?", (tipo, nome)).fetchone():
                    conexao.execute(sql)
            conexao.commit()
            self.assertTrue(self.f.seguranca._indice_fila_item_data_valido(conexao.cursor()))
            self.f.seguranca.validar_triggers_publicacao(conexao.cursor(), exigir_todos=True)

    def test_consumidores_rejeitam_checks_incompativeis_pelo_motivo_correto(self):
        casos = (
            (definir_controle(estados=f"({ESTADOS}) OR 1"), "CHECK.*tautológico"),
            (definir_controle(adicional="CHECK(estado <> 'confirmada'),"), "CHECK.*confirmada"),
            (definir_controle(adicional="CHECK(length(hash_mensagem)>0),"), "CHECK.*LENGTH"),
            (definir_controle().replace("token_hash TEXT", "token_hash TEXT NOT NULL"), "token_hash.*SQL NULL"),
            (definir_controle().replace("confirmacao_hash TEXT", "confirmacao_hash TEXT NOT NULL"), "confirmacao_hash.*SQL NULL"),
        )
        for modo in ("DELETE", "WAL"):
            for numero, (sql, motivo) in enumerate(casos):
                with self.subTest(modo=modo, numero=numero):
                    caminho = self.criar_legado(modo, sql, f"consumidor-{numero}")
                    self.preparar_consumidor(caminho)
                    antes = self.estado(caminho)
                    with self.assertRaisesRegex(RuntimeError, motivo):
                        self.f.seguranca.garantir_tabelas_seguranca(caminho)
                    self.assertEqual(self.estado(caminho), antes)

    def test_api_interna_rejeita_sem_depender_da_pre_verificacao_externa(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo, definir_controle(tokens=f"({TOKENS}) OR 1"))
                self.exigir_bloqueio(caminho, "CHECK.*tautológico", rota="direta")

    def test_equivalencias_booleanas_e_perfis_legados_comprovados_sao_aceitos(self):
        demorgan = """(estado IN ('enviando','reservada')
            AND NOT (token_hash IS NULL OR confirmacao_hash IS NULL))
            OR (estado IN ('incerta','confirmada','cancelada_sem_envio') AND NOT(token_hash IS NOT NULL))"""
        enum_por_igualdades = " OR ".join(f"estado = '{s}'" for s in (
            "confirmada", "enviando", "reservada", "incerta", "cancelada_sem_envio"))
        casos = (
            definir_controle(estados=None),  # O vínculo canônico já restringe o enum.
            definir_controle(estados=f"({ESTADOS}) AND ({TOKENS})", tokens=None),
            definir_controle(tokens=demorgan, estados=enum_por_igualdades),
            definir_controle(not_null="", adicional="CHECK(estado IS NOT NULL),"),
            definir_controle(adicional=f"CONSTRAINT enum_redundante CHECK({ESTADOS}),"),
        )
        for modo in ("DELETE", "WAL"):
            for numero, sql in enumerate(casos):
                with self.subTest(modo=modo, numero=numero):
                    caminho = self.criar_legado(modo, sql, f"equivalente-{numero}")
                    antes = self.f.esquema(caminho)
                    self.assertEqual(self.f.migrar.executar_pre_verificacao(caminho)["erros"], [])
                    self.f.migrar.aplicar_migracao(caminho, caminho.with_name(f"backup-{caminho.name}"))
                    self.f.seguranca.garantir_tabelas_seguranca(caminho)
                    self.assertEqual([r for r in self.f.esquema(caminho) if r[1] == "controle_publicacao"],
                                     [r for r in antes if r[1] == "controle_publicacao"])

    def test_vinculo_enfraquecido_sem_tautologia_e_restricao_sempre_falsa_bloqueiam(self):
        for modo in ("DELETE", "WAL"):
            for numero, sql in enumerate((
                definir_controle(tokens=f"({TOKENS}) OR estado='reservada'"),
                definir_controle(adicional="CHECK(0),"),
            )):
                with self.subTest(modo=modo, numero=numero):
                    caminho = self.criar_legado(modo, sql, f"incompativel-{numero}")
                    self.exigir_bloqueio(caminho, "CHECK.*(incompatível|sempre falso)")

    def test_comentarios_e_defaults_nao_podem_fingir_checks_reais(self):
        sql = definir_controle(estados=None, tokens=None)
        sql = sql.replace("mensagem_id TEXT", f"mensagem_id TEXT DEFAULT 'CHECK({ESTADOS.replace(chr(39), chr(39)*2)})'")
        sql = sql.replace("UNIQUE(fila_id,canal,destino)", f"/* CHECK({TOKENS}) */ UNIQUE(fila_id,canal,destino)")
        caminho = self.criar_legado("DELETE", sql)
        self.exigir_bloqueio(caminho, "CHECK.*vínculo.*ausente")

    def test_consumidor_conta_null_mesmo_com_contrato_de_nulidade_declarado(self):
        caminho = self.criar_legado("DELETE", definir_controle(not_null="", adicional="CHECK(estado IS NOT NULL),"))
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute("PRAGMA ignore_check_constraints=ON")
            conexao.execute("""
                INSERT INTO controle_publicacao(fila_id,canal,destino,estado,hash_mensagem)
                VALUES(18,'telegram','outro',NULL,'hash-valido')
            """)
            conexao.commit()
        self.preparar_consumidor(caminho)
        antes = self.estado(caminho)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            self.assertTrue(self.f.seguranca._controle_tem_esquema_esperado(conexao.cursor()))
            self.assertEqual(self.f.seguranca._contar_controles_inconsistentes(conexao.cursor()), 1)
        with self.assertRaisesRegex(RuntimeError, "estado.*inconsistentes"):
            self.f.seguranca.garantir_tabelas_seguranca(caminho)
        self.assertEqual(self.estado(caminho), antes)

    def test_estado_nullable_vazio_nao_e_aceito_sem_protecao_equivalente(self):
        caminho = self.criar_legado("DELETE", definir_controle(not_null=""))
        self.exigir_bloqueio(caminho, "estado.*SQL NULL")

    def test_not_null_nos_hashes_opcionais_nao_pode_contradizer_o_contrato(self):
        for modo in ("DELETE", "WAL"):
            for coluna in ("token_hash", "confirmacao_hash"):
                with self.subTest(modo=modo, coluna=coluna):
                    sql = definir_controle().replace(f"{coluna} TEXT", f"{coluna} TEXT NOT NULL")
                    caminho = self.criar_legado(modo, sql, coluna)
                    self.exigir_bloqueio(caminho, f"{coluna}.*SQL NULL")

    def alterar_sql_sintetico(self, conexao, sql):
        # Injeção exclusiva de teste: muda somente o SQL do catálogo e seu cookie
        # para simular uma alteração externa, sem reconstruir tabelas ou registros.
        bancos = conexao.execute("PRAGMA database_list").fetchall()
        main = next(r[2] for r in bancos if r[1] == "main")
        self.assertTrue(Path(main).resolve().is_relative_to(self.f.pasta))
        versao = conexao.execute("PRAGMA schema_version").fetchone()[0]
        conexao.execute("PRAGMA writable_schema=ON")
        try:
            conexao.execute("UPDATE main.sqlite_master SET sql=? WHERE type='table' AND name='controle_publicacao'", (sql.strip(),))
            conexao.execute(f"PRAGMA schema_version={versao + 1}")
        finally:
            conexao.execute("PRAGMA writable_schema=OFF")

    def test_alteracao_apos_backup_e_rejeitada_pela_revalidacao_interna(self):
        original = self.f.migrar.criar_backup_sqlite
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                estados, comandos = [], []

                def backup_e_alteracao(*args, **kwargs):
                    resultado = original(*args, **kwargs)
                    with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                        self.alterar_sql_sintetico(conexao, definir_controle(adicional="CHECK(estado <> 'confirmada'),"))
                        conexao.commit()
                    estados.append(self.estado(caminho))
                    return resultado

                with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=backup_e_alteracao), \
                     self.rastrear(comandos), self.assertRaisesRegex(RuntimeError, "CHECK.*confirmada"):
                    self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.exigir_sem_escritas(comandos)
                self.assertEqual(self.estado(caminho), estados[0])

    def test_alteracao_antes_da_validacao_final_reverte_ddl_e_backfill(self):
        garantir = self.f.seguranca.garantir_tabelas_seguranca
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo)
                antes, comandos, observacoes = self.estado(caminho), [], []

                def alterar_antes_de_validar(caminho_recebido, *, conexao):
                    observacoes.append((conexao.in_transaction,
                                        conexao.execute("SELECT fila_id,estado FROM controle_publicacao").fetchall()))
                    self.alterar_sql_sintetico(conexao, definir_controle(adicional="CHECK(estado <> 'confirmada'),"))
                    return garantir(caminho_recebido, conexao=conexao)

                with patch.object(self.f.seguranca, "garantir_tabelas_seguranca", side_effect=alterar_antes_de_validar), \
                     self.rastrear(comandos), self.assertRaisesRegex(RuntimeError, "CHECK.*confirmada"):
                    self.f.migrar.aplicar_migracao(caminho, self.f.pasta / f"backup-{modo}.db")
                self.assertEqual(observacoes, [(True, [(7, "confirmada")])])
                self.assertNotIn("COMMIT", comandos)
                self.assertEqual(comandos.count("ROLLBACK"), 1)
                self.assertEqual(self.estado(caminho), antes)

    def test_estados_legitimos_e_vinculos_invalidos_no_sqlite_sintetico(self):
        caminho = self.criar_legado("DELETE")
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for estado in ("reservada", "enviando", "confirmada", "incerta", "cancelada_sem_envio"):
                ativo = estado in {"reservada", "enviando"}
                conexao.execute("""
                    INSERT INTO controle_publicacao(fila_id,canal,destino,estado,token_hash,confirmacao_hash,hash_mensagem)
                    VALUES(18,'telegram',?,?,?,?, 'hash-valido')
                """, (estado, estado, "token" if ativo else None, "confirmacao" if ativo else None))
            self.assertEqual(conexao.execute("SELECT COUNT(*) FROM controle_publicacao").fetchone()[0], 5)
            for estado, token, confirmacao in (
                ("desconhecido", None, None), (None, None, None),
                ("reservada", None, "confirmacao"), ("enviando", "token", None),
                ("confirmada", "token", None),
            ):
                with self.subTest(estado=estado, token=token), self.assertRaises(sqlite3.IntegrityError):
                    conexao.execute("""
                        INSERT INTO controle_publicacao(fila_id,canal,destino,estado,token_hash,confirmacao_hash,hash_mensagem)
                        VALUES(18,'telegram','invalido',?,?,?, 'hash-valido')
                    """, (estado, token, confirmacao))
            self.assertTrue(self.f.seguranca._controle_tem_esquema_esperado(conexao.cursor()))
            self.assertEqual(self.f.seguranca._contar_controles_inconsistentes(conexao.cursor()), 0)
            conexao.rollback()

    def test_erros_de_metadados_checks_nao_sao_interpretados_como_sucesso(self):
        caminho = self.criar_legado("DELETE")
        antes = self.estado(caminho)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for defeito in ("consulta", "descricao", "sql_nulo"):
                with self.subTest(defeito=defeito):
                    class CursorInvalido:
                        description = None

                        def execute(self, sql):
                            if "SELECT sql FROM main.sqlite_master" not in sql:
                                return conexao.execute(sql)
                            if defeito == "consulta":
                                raise sqlite3.OperationalError("catálogo indisponível")
                            self.description = None if defeito == "descricao" else (("sql",),)
                            return self

                        def fetchall(self):
                            return [(None,)]

                    with self.assertRaisesRegex(ValueError, "CHECK|CHECKs"):
                        self.f.seguranca.validar_checks_controle(CursorInvalido())
        self.assertEqual(self.estado(caminho), antes)

    def test_rejeicao_preserva_trabalho_na_transacao_do_chamador(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.criar_legado(modo, definir_controle(estados=f"({ESTADOS}) OR 1"))
                antes = self.estado(caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    conexao.execute("BEGIN IMMEDIATE")
                    conexao.execute("INSERT INTO fila_publicacao(item_id,data_operacional) VALUES('PENDENTE','2026-12-01')")
                    comandos = []
                    conexao.set_trace_callback(comandos.append)
                    with self.assertRaisesRegex(RuntimeError, "CHECK.*tautológico"):
                        self.f.seguranca.aplicar_migracao_publicacao(
                            caminho, conexao=conexao, gerenciar_transacao=False)
                    self.exigir_sem_escritas(comandos)
                    self.assertNotIn("ROLLBACK", comandos)
                    self.assertTrue(conexao.in_transaction)
                    self.assertEqual(conexao.execute("SELECT COUNT(*) FROM fila_publicacao WHERE item_id='PENDENTE'").fetchone()[0], 1)
                    conexao.execute("ROLLBACK")
                self.assertEqual(self.estado(caminho), antes)


if __name__ == "__main__":
    unittest.main()

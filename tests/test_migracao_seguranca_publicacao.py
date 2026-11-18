"""Regressões de publicação: exclusivamente SQLite sintético protegido."""
import contextlib
import importlib
import io
import os
import sqlite3
import types
import unittest
from unittest.mock import patch

import test_migracao_contratos as contratos
from suporte_publicacao_isolada import preparar_oauth_isolado


class SegurancaPublicacaoTest(unittest.TestCase):
    def setUp(self):
        self.t = contratos.MigracaoContratosTest(methodName="runTest")
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.f, self.c = self.t.f, self.t.c
        self.s = self.f.seguranca

    def preparar(self, modo):
        caminho = self.t.criar_migrado(modo)
        self.s.CAMINHO_BANCO = caminho
        return caminho

    def test_replace_em_metricas_nao_pode_apagar_historico(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                consumidor = self.t.importar_consumidor("desempenho", caminho)
                self.assertTrue(consumidor.registrar_publicacao(7, "telegram")[0])
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    con.execute("UPDATE desempenho_publicacao SET visualizacoes=999, cliques=73, vendas=5, comissao=42.5")
                    self.t.alterar_sql(con, "desempenho_publicacao", lambda sql: sql.replace(
                        "UNIQUE (fila_id, canal)", "UNIQUE (fila_id, canal) ON CONFLICT REPLACE"))
                    con.commit()
                antes = self.c.estado(caminho)
                ok, motivo = consumidor.registrar_publicacao(7, "telegram", "nova")
                # Antes da correção: retorna True e substitui ID, data e métricas.
                self.assertEqual(self.c.estado(caminho), antes, f"REPLACE eliminou métricas; resultado={ok, motivo}")
                self.assertFalse(ok)
                self.assertRegex(motivo, r"desempenho_publicacao.*ON CONFLICT REPLACE")

    def preparar_confirmacao(self, caminho):
        token, mensagem = "token-sintetico", "Mensagem sintética preservada"
        with contextlib.closing(sqlite3.connect(caminho)) as con:
            con.execute("""INSERT INTO controle_publicacao
                (fila_id,canal,destino,estado,token_hash,confirmacao_hash,hash_mensagem)
                VALUES(18,'telegram','destino-sintetico','enviando',?,'humana',?)""",
                (self.s._hash_token_reserva(token), self.s.gerar_hash_mensagem(mensagem)))
            con.commit()
        return token, mensagem

    def instalar_destrutivo(self, con):
        con.execute("""CREATE TRIGGER apaga_historico AFTER UPDATE OF status ON fila_publicacao
            WHEN NEW.status='publicado' BEGIN DELETE FROM publicacoes_enviadas; END""")

    def test_confirmacao_nao_pode_ter_sucesso_com_historicos_apagados(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                token, mensagem = self.preparar_confirmacao(caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    self.instalar_destrutivo(con)
                    con.commit()
                antes = self.c.estado(caminho)
                with self.s.adquirir_bloqueio_publicacao(18, "telegram", "destino-sintetico") as bloqueio:
                    try:
                        ok, motivo = self.s.confirmar_publicacao(18, "telegram", "destino-sintetico", token, mensagem, "nova", bloqueio)
                    except RuntimeError as erro:
                        ok, motivo = False, str(erro)
                self.assertEqual(self.c.estado(caminho), antes, f"Confirmação destrutiva retornou {ok, motivo}")
                self.assertFalse(ok)
                self.assertRegex(motivo, r"Trigger incompatível.*apaga_historico.*fila_publicacao")

    def test_politicas_incompativeis_em_chaves_e_demais_constraints(self):
        for modo in ("DELETE", "WAL"):
            for tabela in ("fila_publicacao", "controle_publicacao", "publicacoes_enviadas",
                           "auditoria_publicacao", "auditoria_teste_tecnico", "desempenho_publicacao"):
                with self.subTest(modo=modo, tabela=tabela):
                    caminho = self.t.criar_migrado(modo, tabela)
                    with contextlib.closing(sqlite3.connect(caminho)) as con:
                        self.t.alterar_sql(con, tabela, lambda s: s.replace("PRIMARY KEY", "PRIMARY KEY ON CONFLICT REPLACE"))
                        con.commit()
                    self.t.exigir_rejeicao(caminho, rf"{tabela}.*ON CONFLICT REPLACE")

    def test_ignore_fail_e_rollback_nao_sao_equivalentes_a_abort(self):
        for politica in ("IGNORE", "FAIL", "ROLLBACK"):
            with self.subTest(politica=politica):
                caminho = self.t.criar_migrado("DELETE", politica)
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    self.t.alterar_sql(con, "desempenho_publicacao", lambda s: s.replace(
                        "UNIQUE (fila_id, canal)", "UNIQUE (fila_id, canal) ON CONFLICT " + politica))
                    con.commit()
                self.t.exigir_rejeicao(caminho, "desempenho_publicacao.*ON CONFLICT " + politica)

    def test_abort_explicito_legado_com_comentarios_preserva_metricas(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    self.t.alterar_sql(con, "desempenho_publicacao", lambda s: s.replace(
                        "UNIQUE (fila_id, canal)", 'unique ("fila_id", [canal]) on /* equivalente */ conflict abort'))
                    con.execute("ALTER TABLE desempenho_publicacao ADD COLUMN nota TEXT DEFAULT 'ON CONFLICT REPLACE'")
                    con.commit()
                self.s.garantir_seguranca_operacional()
                consumidor = self.t.importar_consumidor("desempenho", caminho)
                self.assertTrue(consumidor.registrar_publicacao(7, "telegram")[0])
                antes = self.c.estado(caminho)
                ok, motivo = consumidor.registrar_publicacao(7, "telegram")
                self.assertFalse(ok)
                self.assertIn("já está registrada", motivo)
                self.assertEqual(self.c.estado(caminho), antes)

    def test_migracao_mantem_escopo_e_publicacao_rejeita_trigger_da_fila(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    self.instalar_destrutivo(con)
                    con.commit()
                antes = self.c.estado(caminho)
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / ("repetida-" + modo + ".db"))
                self.assertEqual(self.c.estado(caminho), antes)
                with self.assertRaisesRegex(RuntimeError, "Trigger incompatível.*apaga_historico"):
                    self.s.garantir_seguranca_operacional()

    def test_todos_os_destinos_de_escrita_tem_triggers_validados(self):
        from triggers_publicacao import TABELAS_ESCRITAS_PUBLICACAO
        for tabela in TABELAS_ESCRITAS_PUBLICACAO:
            with self.subTest(tabela=tabela):
                caminho = self.t.criar_migrado("DELETE", tabela)
                self.s.CAMINHO_BANCO = caminho
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    con.execute(f"CREATE TRIGGER extra AFTER INSERT ON {tabela} BEGIN SELECT 1; END")
                    con.commit()
                antes = self.c.estado(caminho)
                with self.assertRaisesRegex(RuntimeError, rf"Trigger incompatível.*extra.*{tabela}"):
                    self.s.garantir_seguranca_operacional()
                self.assertEqual(self.c.estado(caminho), antes)

    def test_triggers_indiretos_por_fk_sao_bloqueados_transitivamente(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    con.execute("CREATE TABLE filha(id INTEGER PRIMARY KEY, fila INTEGER REFERENCES fila_publicacao(id) ON UPDATE CASCADE)")
                    con.execute("CREATE TABLE neta(id INTEGER PRIMARY KEY, filha INTEGER REFERENCES filha(id) ON DELETE SET NULL)")
                    con.execute("CREATE TRIGGER indireto AFTER UPDATE ON neta BEGIN DELETE FROM publicacoes_enviadas; END")
                    con.commit()
                antes = self.c.estado(caminho)
                with self.assertRaisesRegex(RuntimeError, "Trigger incompatível.*indireto.*neta"):
                    self.s.garantir_seguranca_operacional()
                self.assertEqual(self.c.estado(caminho), antes)

    def test_temp_trigger_na_conexao_do_chamador_nao_e_ignorado(self):
        from triggers_publicacao import validar_triggers_publicacao
        caminho = self.preparar("WAL")
        with contextlib.closing(sqlite3.connect(caminho)) as con:
            con.execute("CREATE TEMP TRIGGER temporario AFTER UPDATE ON main.fila_publicacao BEGIN DELETE FROM publicacoes_enviadas; END")
            with self.assertRaisesRegex(ValueError, "Triggers TEMP.*temporario"):
                validar_triggers_publicacao(con.cursor(), tabelas_gravadas=("fila_publicacao",))

    def test_revalidacao_na_confirmacao_bloqueia_ddl_entre_conexoes(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                token, mensagem = self.preparar_confirmacao(caminho)
                abrir = self.s._abrir_conexao_publicacao
                estados, comandos = [], []
                def concorrente(*args, **kwargs):
                    with contextlib.closing(sqlite3.connect(caminho)) as con:
                        self.instalar_destrutivo(con)
                        con.commit()
                    estados.append(self.c.estado(caminho))
                    con = abrir(*args, **kwargs)
                    con.set_trace_callback(lambda sql: comandos.append(sql.strip().upper()))
                    return con
                with self.s.adquirir_bloqueio_publicacao(18, "telegram", "destino-sintetico") as bloqueio, \
                     patch.object(self.s, "_abrir_conexao_publicacao", side_effect=concorrente):
                    ok, motivo = self.s.confirmar_publicacao(18, "telegram", "destino-sintetico", token, mensagem, bloqueio=bloqueio)
                self.assertFalse(ok)
                self.assertRegex(motivo, "Trigger incompatível.*apaga_historico")
                self.assertEqual(len(estados), 1)
                self.assertEqual(self.c.estado(caminho), estados[0])
                self.assertIn("BEGIN IMMEDIATE", comandos)
                self.assertIn("ROLLBACK", comandos)
                self.assertFalse(any(s.startswith(("INSERT", "UPDATE", "DELETE", "COMMIT")) for s in comandos))

    def test_erro_de_auditoria_reverte_confirmacao_e_historicos(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                token, mensagem = self.preparar_confirmacao(caminho)
                antes, comandos = self.c.estado(caminho), []
                with self.s.adquirir_bloqueio_publicacao(18, "telegram", "destino-sintetico") as bloqueio, \
                     self.c.rastrear(comandos), patch.object(self.s, "_registrar_auditoria_cursor", side_effect=sqlite3.OperationalError("falha de auditoria sintética")) as auditar:
                    ok, motivo = self.s.confirmar_publicacao(18, "telegram", "destino-sintetico", token, mensagem, bloqueio=bloqueio)
                auditar.assert_called_once()
                self.assertFalse(ok)
                self.assertIn("persistir a confirmação", motivo)
                self.assertTrue(any("INSERT INTO publicacoes_enviadas" in s for s in comandos))
                self.assertEqual(self.c.estado(caminho), antes)

    def test_validador_nao_confirma_nem_descarta_transacao_do_chamador(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                antes = self.c.estado(caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    con.execute("BEGIN IMMEDIATE")
                    con.execute("UPDATE historico_adicional SET descricao='trabalho do chamador'")
                    self.s.garantir_seguranca_operacional(conexao=con)
                    self.instalar_destrutivo(con)
                    comandos = []
                    con.set_trace_callback(lambda sql: comandos.append(sql.strip().upper()))
                    with self.assertRaisesRegex(RuntimeError, "apaga_historico"):
                        self.s.garantir_seguranca_operacional(conexao=con)
                    self.assertTrue(con.in_transaction)
                    self.assertNotIn("COMMIT", comandos)
                    self.assertNotIn("ROLLBACK", comandos)
                    self.assertEqual(con.execute("SELECT descricao FROM historico_adicional").fetchone(), ("trabalho do chamador",))
                    con.rollback()
                self.assertEqual(self.c.estado(caminho), antes)

    def test_metricas_revalidam_contrato_apos_prechecagem(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                consumidor = self.t.importar_consumidor("desempenho", caminho)
                original = consumidor.exigir_contratos_existentes
                estados = []
                def alterar(*args, **kwargs):
                    original(*args, **kwargs)
                    with contextlib.closing(sqlite3.connect(caminho)) as con:
                        self.t.alterar_sql(con, "desempenho_publicacao", lambda s: s.replace("UNIQUE (fila_id, canal)", "UNIQUE (fila_id, canal) ON CONFLICT REPLACE"))
                        con.commit()
                    estados.append(self.c.estado(caminho))
                with patch.object(consumidor, "exigir_contratos_existentes", side_effect=alterar):
                    ok, motivo = consumidor.registrar_publicacao(7, "telegram")
                self.assertFalse(ok)
                self.assertRegex(motivo, "desempenho_publicacao.*ON CONFLICT REPLACE")
                self.assertEqual(self.c.estado(caminho), estados[0])

    def test_trigger_em_metricas_bloqueia_insert_e_update(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.preparar(modo)
                consumidor = self.t.importar_consumidor("desempenho", caminho)
                self.assertTrue(consumidor.registrar_publicacao(7, "telegram")[0])
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    con.execute("CREATE TRIGGER risco_metricas AFTER UPDATE ON desempenho_publicacao BEGIN DELETE FROM auditoria_publicacao; END")
                    con.commit()
                antes = self.c.estado(caminho)
                for acao in (lambda: consumidor.registrar_publicacao(18, "telegram"),
                             lambda: consumidor.atualizar_metricas(7, "telegram", cliques=100)):
                    ok, motivo = acao()
                    self.assertFalse(ok)
                    self.assertRegex(motivo, "Trigger incompatível.*risco_metricas")
                    self.assertEqual(self.c.estado(caminho), antes)

    @contextlib.contextmanager
    def telegram_sintetico(self, modo):
        import test_publicacao_atomica as antigas
        caminho = self.f.pasta / ("telegram-" + modo + ".db")
        antigas._criar_fila(caminho)
        with contextlib.closing(sqlite3.connect(caminho)) as con:
            self.assertEqual(con.execute("PRAGMA journal_mode=" + modo).fetchone()[0].upper(), modo)
        self.s.CAMINHO_BANCO = caminho
        self.s.aplicar_migracao_publicacao(caminho)
        with patch.dict(os.environ, {**antigas.AMBIENTE_TESTE,
                         "BOT_PROMOCOES_CAMINHO_BANCO": str(caminho),
                         "TELEGRAM_CHAT_ID_AUTORIZADO": "-1004428293625",
                         "TELEGRAM_BOT_TOKEN": "8986443550:TOKEN_EXCLUSIVAMENTE_FICTICIO"}), \
             patch.dict("sys.modules", {"httpx": antigas._httpx_falso()}), \
             patch.object(self.s, "_terminal_interativo", return_value=True), \
             patch("builtins.input", return_value="PUBLICAR"), \
             contextlib.redirect_stdout(io.StringIO()):
            with preparar_oauth_isolado(caminho.parent):
                self.t.importar_consumidor("desempenho", caminho)
                telegram = self.t.importar_consumidor("publicador_telegram", caminho)
                yield telegram, caminho, antigas.MENSAGEM

    def test_risco_conhecido_bloqueia_antes_de_qualquer_http(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo), self.telegram_sintetico(modo) as (telegram, caminho, mensagem):
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    self.instalar_destrutivo(con)
                    con.commit()
                antes = self.c.estado(caminho)
                with patch.object(telegram.httpx, "post") as post, \
                     self.assertRaisesRegex(RuntimeError, "Trigger incompatível.*apaga_historico"):
                    telegram.publicar(telegram.buscar_promocao(1))
                post.assert_not_called()
                self.assertEqual(self.c.estado(caminho), antes)

    def test_replace_conhecido_em_metricas_bloqueia_antes_do_http(self):
        with self.telegram_sintetico("DELETE") as (telegram, caminho, mensagem):
            with contextlib.closing(sqlite3.connect(caminho)) as con:
                self.t.alterar_sql(con, "desempenho_publicacao", lambda s: s.replace("UNIQUE (fila_id, canal)", "UNIQUE (fila_id, canal) ON CONFLICT REPLACE"))
                con.commit()
            antes = self.c.estado(caminho)
            with patch.object(telegram.httpx, "post") as post, \
                 self.assertRaisesRegex(RuntimeError, "desempenho_publicacao.*ON CONFLICT REPLACE"):
                telegram.publicar(telegram.buscar_promocao(1))
            post.assert_not_called()
            self.assertEqual(self.c.estado(caminho), antes)

    def test_ddl_durante_http_preserva_enviando_e_nao_reenvia(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo), self.telegram_sintetico(modo) as (telegram, caminho, mensagem):
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    con.execute("INSERT INTO publicacoes_enviadas(fila_id,canal,destino,hash_mensagem) VALUES(2,'telegram','antigo','hash-antigo')")
                    con.commit()
                    historico = con.execute("SELECT * FROM publicacoes_enviadas").fetchall()
                def aceitou(*args, **kwargs):
                    with contextlib.closing(sqlite3.connect(caminho)) as con:
                        self.instalar_destrutivo(con)
                        con.commit()
                    return types.SimpleNamespace(status_code=200, json=lambda: {"ok": True, "result": {"message_id": 42,
                        "chat": {"id": -1004428293625, "type": "channel"}, "text": mensagem}})
                with patch.object(telegram.httpx, "post", side_effect=aceitou) as post:
                    self.assertFalse(telegram.publicar(telegram.buscar_promocao(1)))
                    post.assert_called_once()
                    with contextlib.closing(sqlite3.connect(caminho)) as con:
                        self.assertEqual(con.execute("SELECT estado FROM controle_publicacao WHERE fila_id=1").fetchone(), ("enviando",))
                        self.assertEqual(con.execute("SELECT status FROM fila_publicacao WHERE id=1").fetchone(), ("mensagem_pronta",))
                        self.assertEqual(con.execute("SELECT * FROM publicacoes_enviadas").fetchall(), historico)
                        self.assertEqual(con.execute("SELECT count(*) FROM desempenho_publicacao").fetchone(), (0,))
                        # Simula revisão/remoção do objeto apenas no fixture.
                        con.execute("DROP TRIGGER apaga_historico")
                        con.commit()
                    self.assertFalse(telegram.publicar(telegram.buscar_promocao(1)))
                    post.assert_called_once()
                    self.assertEqual(self.s.estado_controle_publicacao(1, "telegram", "-1004428293625"), "enviando")

    def test_fluxo_publicador_existente_confirma_e_deduplica_com_transporte_falso(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo), self.telegram_sintetico(modo) as (telegram, caminho, mensagem):
                resposta = types.SimpleNamespace(status_code=200, json=lambda: {"ok": True, "result": {"message_id": 42,
                    "chat": {"id": -1004428293625, "type": "channel"}, "text": mensagem}})
                with patch.object(telegram.httpx, "post", return_value=resposta) as post:
                    self.assertTrue(telegram.publicar(telegram.buscar_promocao(1)))
                    self.assertFalse(telegram.publicar(telegram.buscar_promocao(1)))
                    post.assert_called_once()
                with contextlib.closing(sqlite3.connect(caminho)) as con:
                    self.assertEqual(con.execute("SELECT estado,token_hash FROM controle_publicacao WHERE fila_id=1").fetchone(), ("confirmada", None))
                    self.assertEqual(con.execute("SELECT status FROM fila_publicacao WHERE id=1").fetchone(), ("publicado",))
                    self.assertEqual(con.execute("SELECT fila_id,canal,mensagem_id FROM publicacoes_enviadas").fetchall(), [(1, "telegram", "42")])
                    self.assertEqual(con.execute("SELECT fila_id,canal FROM desempenho_publicacao").fetchall(), [(1, "telegram")])


if __name__ == "__main__":
    unittest.main()

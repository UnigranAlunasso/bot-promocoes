"""Contratos isolados: nenhum serviço, credencial ou banco real."""
import contextlib
import io
import logging
import os
from pathlib import Path
import runpy
import sqlite3
import traceback
import types
import unittest
from unittest.mock import Mock, patch

import test_ciclo_completo as ciclo
import test_migracao_indice_fila as migracao


class TransporteTelegramAuditoriaTest(unittest.TestCase):
    def setUp(self):
        self.c = ciclo.CicloCompletoTest()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.m = self.c.modulos["publicador_telegram"]

    def chamar(self, resposta=None, erro=None):
        # Testa exclusivamente o transporte posterior à autorização, não libera
        # essa autorização na aplicação nem substitui as travas nos testes de ciclo.
        post = Mock(return_value=resposta, side_effect=erro)
        with patch.object(self.m, "validar_autorizacao_envio", return_value=(True, "fixture")), \
                patch.object(self.m.httpx, "post", post):
            resultado = self.m.enviar_para_telegram("Mensagem exclusivamente fictícia")
        return resultado, post

    def resposta_ficticia(self):
        return types.SimpleNamespace(status_code=200, json=lambda: {"ok": True, "result": {"message_id": 7,
            "chat": {"id": int(ciclo.DESTINO), "type": "channel", "username": "achadinhosclubr"},
            "text": "Mensagem exclusivamente fictícia"}})

    def test_transporte_sem_proxy_ou_redirect_e_uma_tentativa(self):
        resposta = self.resposta_ficticia()
        resultado, post = self.chamar(resposta)
        self.assertEqual(resultado["message_id"], 7)
        post.assert_called_once()
        self.assertIs(post.call_args.kwargs.get("trust_env"), False)
        self.assertIs(post.call_args.kwargs.get("follow_redirects"), False)

    def test_descricao_do_provedor_nao_e_reproduzida(self):
        resposta = types.SimpleNamespace(status_code=200, json=lambda: {"ok": False, "description": "segredo-ficticio"})
        with self.assertRaises(RuntimeError) as erro: self.chamar(resposta)
        self.assertNotIn("segredo-ficticio", str(erro.exception))

    def test_http_externo_de_erro_nao_e_sucesso_mesmo_com_ok_true(self):
        resposta = types.SimpleNamespace(status_code=500, json=lambda: {"ok": True, "result": {"message_id": 7}})
        with self.assertRaisesRegex(RuntimeError, "telegram_http_500"): self.chamar(resposta)

    def test_falha_de_rede_e_json_nao_vazam_url_ou_texto_livre(self):
        for rede in (True, False):
            erro = RuntimeError("segredo-ficticio-em-url")
            resposta = types.SimpleNamespace(status_code=200, json=Mock(side_effect=erro))
            try:
                self.chamar(resposta, erro=erro if rede else None)
            except RuntimeError as recebido:
                self.assertNotIn("segredo-ficticio", ''.join(traceback.format_exception(recebido)))
            else: self.fail("Falha deveria bloquear, sem recibo")

    def test_logs_do_transporte_suprimidos_e_nivel_restaurado(self):
        saida = io.StringIO()
        handler = logging.StreamHandler(saida)
        logger = logging.getLogger("auditoria.telegram.ficticio")
        anterior = logger.level
        logger.setLevel(logging.ERROR)
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        self.addCleanup(logger.setLevel, anterior)
        nivel = logging.root.manager.disable
        def responder(*a, **kw):
            logger.error("token-exclusivamente-ficticio")
            return self.resposta_ficticia()
        self.chamar(erro=responder)
        self.assertEqual(saida.getvalue(), "")
        self.assertEqual(logging.root.manager.disable, nivel)


class BackupAuditoriaTest(unittest.TestCase):
    def setUp(self):
        self.f = migracao.MigracaoIndiceFilaTest(methodName="runTest")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_backup_rejeita_transacao_do_chamador_sem_descartar_trabalho(self):
        class Conexao(sqlite3.Connection):
            def backup(self, *a, **kw):
                raise AssertionError("backup chamado durante transação; não executar possível espera infinita")
        for modo in ("DELETE", "WAL"):
            caminho = self.f.criar_legado(self.f.pasta / f"origem-{modo}.db", historico=True)
            destino = self.f.pasta / f"snapshot-{modo}.db"
            with contextlib.closing(sqlite3.connect(caminho, factory=Conexao)) as con:
                con.execute(f"PRAGMA journal_mode={modo}")
                con.execute("BEGIN IMMEDIATE")
                con.execute("CREATE TABLE trabalho_alheio (id INTEGER)")
                with self.assertRaisesRegex(ValueError, "transação"):
                    self.f.migrar.criar_backup_sqlite(caminho, destino, conexao_origem=con)
                self.assertTrue(con.in_transaction)
                self.assertIsNotNone(con.execute("SELECT 1 FROM sqlite_master WHERE name='trabalho_alheio'").fetchone())
                self.assertFalse(destino.exists())
                con.rollback()


class ImportLegadoAuditoriaTest(unittest.TestCase):
    def test_main_nao_carrega_configuracao_ou_imprime_no_import(self):
        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = Mock(side_effect=AssertionError("Configuração proibida no import"))
        with patch.dict("sys.modules", {"dotenv": dotenv}), contextlib.redirect_stdout(io.StringIO()) as saida:
            runpy.run_path(str(Path(__file__).resolve().parents[1] / "app" / "main.py"), run_name="auditoria")
        dotenv.load_dotenv.assert_not_called()
        self.assertEqual(saida.getvalue(), "")

    def test_main_explicito_mostra_apenas_presenca_sem_redirect_completo(self):
        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = Mock(return_value=False)
        with patch.dict("sys.modules", {"dotenv": dotenv}), \
                patch.dict(os.environ, {"MERCADO_LIVRE_CLIENT_ID": "cliente-ficticio",
                    "MERCADO_LIVRE_REDIRECT_URI": "https://example.invalid/callback-ficticio"}, clear=True), \
                contextlib.redirect_stdout(io.StringIO()) as saida:
            runpy.run_path(str(Path(__file__).resolve().parents[1] / "app" / "main.py"), run_name="__main__")
        dotenv.load_dotenv.assert_called_once()
        self.assertNotIn("example.invalid", saida.getvalue())
        self.assertNotIn("cliente-ficticio", saida.getvalue())


if __name__ == "__main__":
    unittest.main()

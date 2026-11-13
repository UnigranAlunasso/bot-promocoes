"""Homologação técnica: somente SQLite temporário e HTTPX MockTransport."""
import contextlib
import importlib
import io
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import dotenv
import httpx

from suporte_publicacao_isolada import instalar_barreira


APP = Path(__file__).resolve().parents[1] / "app"
TOKEN = "987654321:TOKEN_EXCLUSIVAMENTE_FICTICIO_ABC123"
DESTINO = "-1001234567890"
PRODUCAO = "-1009876543210"
FRASE_ACHADINHOS = f"ENVIAR_TESTE ACHADINHOS CLUB {DESTINO} PRIVADO"


class TelegramTecnicoIsoladoTest(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory(prefix="bot-telegram-offline-")
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.addCleanup(instalar_barreira(self.raiz).close)
        self.enterContext(patch.dict(os.environ, {
            "TELEGRAM_TESTE_BOT_TOKEN": TOKEN,
            "TELEGRAM_TESTE_CHAT_ID_AUTORIZADO": DESTINO,
            "TELEGRAM_CHAT_ID_AUTORIZADO": PRODUCAO,
            "TELEGRAM_TESTE_ATIVO": "true",
            "MODO_SIMULACAO": "true", "PUBLICACAO_ATIVA": "false",
        }, clear=True))
        self.enterContext(patch.object(sys, "path", [str(APP), *sys.path]))
        self.enterContext(patch.dict(sys.modules, {"dotenv": dotenv, "httpx": httpx}))
        for nome in ("testar_envio_telegram", "seguranca_publicacao", "caminhos"):
            sys.modules.pop(nome, None)
        self.buscar_env = self.enterContext(patch("dotenv.main.find_dotenv",
            side_effect=AssertionError("Busca de .env proibida, inclusive antes dos imports")))

    def carregar(self):
        return importlib.import_module("testar_envio_telegram")

    def resposta(self, pedido):
        metodo = pedido.url.path.rsplit("/", 1)[-1]
        self.chamadas.append(metodo)
        self.assertEqual(pedido.method, "POST")
        self.assertEqual(pedido.url.host, "api.telegram.org")
        self.assertEqual(pedido.url.query, b"")
        if metodo == "getMe":
            resultado = {"id": 987654321, "is_bot": True}
        elif metodo == "getChat":
            resultado = {"id": int(DESTINO), "type": "channel"}
        elif metodo == "getChatAdministrators":
            resultado = [{"user": {"id": 987654321}, "status": "administrator", "can_post_messages": True}]
        else:
            self.assertEqual(metodo, "sendMessage")
            self.assertEqual(parse_qs(pedido.content.decode()),
                             {"chat_id": [DESTINO], "text": [self.modulo.MENSAGEM_TECNICA]})
            resultado = {"message_id": 123, "chat": {"id": int(DESTINO)}}
        return httpx.Response(200, json={"ok": True, "result": resultado})

    def executar(self, *, responder=None, confirmacao="ENVIAR_TESTE"):
        self.modulo = self.carregar()
        self.chamadas = []
        self.saida = io.StringIO()
        with contextlib.redirect_stdout(self.saida), contextlib.redirect_stderr(self.saida):
            ok = self.modulo.enviar_teste(confirmacao, transporte=httpx.MockTransport(responder or self.resposta),
                                         diretorio_temporario=self.raiz)
        self.assertNotIn(TOKEN, self.saida.getvalue())
        self.assertNotIn("https://api.telegram.org/bot", self.saida.getvalue())
        self.buscar_env.assert_not_called()
        return ok

    def resposta_principal(self, pedido):
        normal = self.resposta(pedido)
        if self.chamadas[-1] == "getMe":
            return httpx.Response(200, json={"ok": True, "result":
                {"id": 987654321, "is_bot": True, "username": "DrizvBot"}})
        if self.chamadas[-1] == "getChat":
            return httpx.Response(200, json={"ok": True, "result":
                {"id": int(DESTINO), "type": "channel", "title": "ACHADINHOS CLUB"}})
        return normal

    def executar_principal(self, *, responder=None, frase=FRASE_ACHADINHOS, destino=DESTINO,
                          ambiente=None, argumentos=None, interativo=True):
        self.modulo = self.carregar()
        self.chamadas, self.saida, self.entrada_principal = [], io.StringIO(), None
        original = self.modulo._executar_teste
        def executar(**kw):
            self.entrada_principal = kw
            return original(transporte=httpx.MockTransport(responder or self.resposta_principal),
                            diretorio_temporario=self.raiz, **kw)
        valores = {"TELEGRAM_TESTE_BOT_TOKEN": "", "TELEGRAM_TESTE_CHAT_ID_AUTORIZADO": "",
                   "TELEGRAM_CHAT_ID_AUTORIZADO": "", **(ambiente or {})}
        with patch.dict(os.environ, valores), patch.object(sys.stdin, "isatty", return_value=interativo), \
                patch.object(self.modulo.getpass, "getpass", return_value=TOKEN) as protegido, \
                patch("builtins.input", side_effect=[destino, frase]), \
                patch.object(self.modulo, "_executar_teste", side_effect=executar), \
                contextlib.redirect_stdout(self.saida), contextlib.redirect_stderr(self.saida):
            resultado = self.modulo.main(argumentos if argumentos is not None else
                ["--enviar-tecnico", "--autorizar-achadinhos-club"])
        self.assertNotIn(TOKEN, self.saida.getvalue())
        self.assertNotIn("https://api.telegram.org/bot", self.saida.getvalue())
        self.buscar_env.assert_not_called()
        self.protegido_chamadas = protegido.call_count
        return resultado

    def test_excecao_cli_envia_so_mensagem_fixa_com_id_e_bot_conferidos(self):
        getenv = os.getenv
        def ler(nome, *args):
            self.assertNotEqual(nome, "TELEGRAM_TESTE_BOT_TOKEN", "Exceção deve pedir token, não ler token herdado")
            return getenv(nome, *args)
        with patch.object(os, "getenv", side_effect=ler):
            self.assertEqual(self.executar_principal(ambiente={"TELEGRAM_TESTE_BOT_TOKEN": "herdado-nao-usar"}),
                             0, self.saida.getvalue())
        self.assertEqual(self.chamadas, ["getMe", "getChat", "getChatAdministrators", "sendMessage"])
        self.assertIn("canal PRINCIPAL ACHADINHOS CLUB", self.saida.getvalue())
        self.assertIn("@DrizvBot", self.saida.getvalue())
        self.assertEqual(self.protegido_chamadas, 1)
        self.assertEqual(self.modulo.MENSAGEM_TECNICA,
                         "✅ Teste técnico controlado do bot.\n\nNenhuma promoção foi publicada.")
        self.assertEqual(list(self.raiz.iterdir()), [])

    def test_excecao_nao_pode_vir_do_ambiente_ou_de_campos_livres(self):
        with patch.dict(os.environ, {"TELEGRAM_CHAT_ID_AUTORIZADO": DESTINO,
                                    "TELEGRAM_TESTE_AUTORIZAR_ACHADINHOS_CLUB": "true"}):
            self.assertFalse(self.executar(confirmacao=FRASE_ACHADINHOS))
            configuracao = self.modulo.configuracao_teste()
            configuracao.update(permitir_producao=True, autorizar_achadinhos_club=True,
                                _autorizacao_achadinhos=True)
            with contextlib.redirect_stdout(self.saida):
                self.assertFalse(self.modulo.enviar_teste(FRASE_ACHADINHOS, configuracao=configuracao,
                    transporte=httpx.MockTransport(self.resposta_principal), diretorio_temporario=self.raiz))
        self.assertEqual(self.chamadas, [])
        self.assertIn("destino de produção", self.saida.getvalue())

    def test_excecao_flag_isolada_nao_habilita_envio(self):
        self.assertEqual(self.executar_principal(argumentos=["--autorizar-achadinhos-club"]), 1)
        self.assertEqual(self.chamadas, [])
        self.assertEqual(self.protegido_chamadas, 0)
        self.assertIn("exige também --enviar-tecnico", self.saida.getvalue())

    def test_excecao_exige_frase_especifica_com_id_e_privacidade(self):
        for frase in ("ENVIAR_TESTE", f"ENVIAR_TESTE ACHADINHOS CLUB {PRODUCAO} PRIVADO",
                      f"ENVIAR_TESTE ACHADINHOS CLUB {DESTINO}", "CANCELAR"):
            with self.subTest(frase=frase):
                self.assertEqual(self.executar_principal(frase=frase), 1)
                self.assertIsNotNone(self.entrada_principal)
                self.assertIn("Teste técnico cancelado", self.saida.getvalue())
                self.assertEqual(self.chamadas, [])
        self.assertEqual(list(self.raiz.iterdir()), [])

    def test_excecao_rejeita_id_invalido_ou_divergente_antes_do_token(self):
        casos = (("@achadinhos", {}), (DESTINO, {"TELEGRAM_CHAT_ID_AUTORIZADO": PRODUCAO}),
                 (DESTINO, {"TELEGRAM_TESTE_CHAT_ID_AUTORIZADO": PRODUCAO}))
        for destino, ambiente in casos:
            with self.subTest(destino=destino, ambiente=ambiente):
                self.assertEqual(self.executar_principal(destino=destino, ambiente=ambiente), 1)
                self.assertEqual(self.chamadas, [])
                self.assertEqual(self.protegido_chamadas, 0)
                self.assertIn("ID do ACHADINHOS CLUB inválido ou divergente", self.saida.getvalue())

    def test_excecao_rejeita_outro_bot_mesmo_com_token_em_formato_valido(self):
        for bot in ({"id": 987654321, "is_bot": True, "username": "OutroBot"},
                    {"id": 987654321, "is_bot": True},
                    {"id": 123, "is_bot": True, "username": "DrizvBot"}):
            def responder(pedido):
                self.resposta_principal(pedido)
                return httpx.Response(200, json={"ok": True, "result": bot})
            with self.subTest(bot=bot):
                self.assertEqual(self.executar_principal(responder=responder), 1)
                self.assertEqual(self.chamadas, ["getMe"])
                self.assertIn("identidade_bot_nao_confirmada", self.saida.getvalue())

    def test_excecao_rejeita_canal_homonimo_e_titulo_divergente(self):
        for chat, codigo in (({"id": int(PRODUCAO), "type": "channel", "title": "ACHADINHOS CLUB"},
                              "destino_tecnico_nao_confirmado"),
                             ({"id": int(DESTINO), "type": "channel", "title": "Outro canal"},
                              "canal_principal_nao_confirmado")):
            def responder(pedido):
                normal = self.resposta_principal(pedido)
                return httpx.Response(200, json={"ok": True, "result": chat}) if self.chamadas[-1] == "getChat" else normal
            with self.subTest(chat=chat):
                self.assertEqual(self.executar_principal(responder=responder), 1)
                self.assertEqual(self.chamadas, ["getMe", "getChat"])
                self.assertIn(codigo, self.saida.getvalue())

    def test_excecao_nao_ignora_publicidade_ou_permissao(self):
        for caso in ("username", "active_usernames", "permissao"):
            def responder(pedido):
                normal = self.resposta_principal(pedido)
                if caso != "permissao" and self.chamadas[-1] == "getChat":
                    dados = normal.json()["result"]
                    dados[caso] = "publico" if caso == "username" else ["publico"]
                    return httpx.Response(200, json={"ok": True, "result": dados})
                if caso == "permissao" and self.chamadas[-1] == "getChatAdministrators":
                    return httpx.Response(200, json={"ok": True, "result": []})
                return normal
            with self.subTest(caso=caso):
                self.assertEqual(self.executar_principal(responder=responder), 1)
                self.assertNotIn("sendMessage", self.chamadas)
                self.assertIn("permissao_tecnica_nao_confirmada" if caso == "permissao" else "destino_tecnico_publico",
                              self.saida.getvalue())

    def test_excecao_nao_desliga_travas_ou_terminal_protegido(self):
        for ambiente, interativo in (({"PUBLICACAO_ATIVA": "true"}, True),
                                    ({"MODO_SIMULACAO": "false"}, True),
                                    ({"TELEGRAM_TESTE_ATIVO": "false"}, True), ({}, False)):
            with self.subTest(ambiente=ambiente, interativo=interativo):
                self.assertEqual(self.executar_principal(ambiente=ambiente, interativo=interativo), 1)
                self.assertEqual(self.chamadas, [])
                self.assertEqual(self.protegido_chamadas, 0)

    def test_excecao_timeout_nao_repete_mensagem_ou_expoe_token(self):
        def responder(pedido):
            normal = self.resposta_principal(pedido)
            if self.chamadas[-1] == "sendMessage":
                raise httpx.ReadTimeout(str(pedido.url), request=pedido)
            return normal
        self.assertEqual(self.executar_principal(responder=responder), 1)
        self.assertEqual(self.chamadas.count("sendMessage"), 1)
        self.assertEqual(len(self.chamadas), 4)
        self.assertIn("Resultado técnico incerto", self.saida.getvalue())

    def test_autorizacao_da_excecao_nao_pode_ser_reutilizada(self):
        self.assertEqual(self.executar_principal(), 0)
        with contextlib.redirect_stdout(self.saida):
            self.assertFalse(self.modulo._executar_teste(FRASE_ACHADINHOS, **self.entrada_principal,
                transporte=httpx.MockTransport(self.resposta_principal), diretorio_temporario=self.raiz))
        self.assertEqual(self.chamadas.count("sendMessage"), 1)
        self.assertIn("já utilizada", self.saida.getvalue())

    def test_excecao_ativa_nao_libera_guardas_dos_publicadores_operacionais(self):
        resultados, flags = [], []
        def responder(pedido):
            normal = self.resposta_principal(pedido)
            if self.chamadas[-1] == "sendMessage":
                seguranca = importlib.import_module("seguranca_publicacao")
                flags.append((seguranca.modo_simulacao(), seguranca.publicacao_ativa()))
                argumentos = dict(fila_id=7, status="mensagem_pronta", mensagem=self.modulo.MENSAGEM_TECNICA,
                    affiliate_url="https://meli.la/TESTE_NAO_USAR", canal="telegram", destino=DESTINO)
                resultados.append(seguranca.validar_publicacao_real(**argumentos))
                resultados.append(seguranca._validar_publicacao_para_reserva(**argumentos))
            return normal
        self.assertEqual(self.executar_principal(responder=responder), 0, self.saida.getvalue())
        self.assertEqual(flags, [(True, False)])
        self.assertEqual(len(resultados), 2)
        self.assertTrue(all(not ok and "PUBLICACAO_ATIVA" in motivo for ok, motivo in resultados))
        self.assertEqual(self.chamadas.count("sendMessage"), 1)

    def test_sucesso_simulado_quatro_chamadas_sem_producao_e_sem_artefatos(self):
        os.environ["BOT_PROMOCOES_CAMINHO_BANCO"] = str(APP.parent / "data" / "promocoes.db")
        antes = set(sys.modules)
        getenv = os.getenv
        proibidos = {"TELEGRAM_BOT_TOKEN", "MERCADO_LIVRE_ACCESS_TOKEN", "MERCADO_LIVRE_REFRESH_TOKEN",
                     "MERCADO_LIVRE_CLIENT_SECRET", "GEMINI_API_KEY", "GROQ_API_KEY"}
        def ler(nome, *args):
            self.assertNotIn(nome, proibidos)
            return getenv(nome, *args)
        original_client = httpx.Client
        with patch.object(os, "getenv", side_effect=ler), patch.object(httpx, "Client", wraps=original_client) as cliente:
            self.assertTrue(self.executar(), self.saida.getvalue())
        self.assertEqual(self.chamadas, ["getMe", "getChat", "getChatAdministrators", "sendMessage"])
        self.assertIs(cliente.call_args.kwargs["trust_env"], False)
        self.assertIs(cliente.call_args.kwargs["follow_redirects"], False)
        self.assertEqual(list(self.raiz.iterdir()), [])
        self.assertFalse((set(sys.modules) - antes) & {"afiliado", "credenciais_oauth", "renovar_token", "publicador_telegram"})
        self.assertIn("confirmado", self.saida.getvalue())

    def auditoria(self, caminho):
        os.environ["PYTHON_DOTENV_DISABLED"] = "1"
        os.environ["BOT_PROMOCOES_CAMINHO_BANCO"] = str(self.raiz / "nao_abrir.db")
        seguranca = importlib.import_module("seguranca_publicacao")
        return seguranca.abrir_auditoria_tecnica_isolada(caminho)

    def test_banco_minimo_reutiliza_auditoria_e_nao_cria_fila_ou_historico(self):
        caminho = self.raiz / "auditoria.sqlite3"
        with self.auditoria(caminho) as registrar:
            registrar(canal="telegram", destino=DESTINO, acao="teste_tecnico_preparado", mensagem="Mensagem técnica fixa")
            registrar(canal="telegram", destino=DESTINO, acao="teste_tecnico_enviado", mensagem="Mensagem técnica fixa")
        with contextlib.closing(sqlite3.connect(caminho)) as con:
            self.assertEqual(set(con.execute("SELECT name FROM sqlite_master WHERE type='table'")),
                             {("auditoria_teste_tecnico",), ("sqlite_sequence",)})
            linhas = con.execute("SELECT canal,destino,acao,hash_mensagem,criado_em FROM auditoria_teste_tecnico ORDER BY id").fetchall()
        self.assertEqual([r[2] for r in linhas], ["teste_tecnico_preparado", "teste_tecnico_enviado"])
        self.assertTrue(all(len(r[3]) == 64 and r[4] for r in linhas))
        self.assertNotIn(TOKEN.encode(), caminho.read_bytes())
        self.assertFalse((self.raiz / "nao_abrir.db").exists())

    def test_banco_existente_nao_e_reutilizado_ou_alterado(self):
        caminho = self.raiz / "existente.sqlite3"
        with contextlib.closing(sqlite3.connect(caminho)) as con:
            con.execute("CREATE TABLE preservado(id INTEGER)")
        antes = caminho.read_bytes()
        with self.assertRaisesRegex(ValueError, "banco_temporario_novo"):
            with self.auditoria(caminho):
                self.fail("Banco existente não pode ser aberto pelo teste técnico")
        self.assertEqual(antes, caminho.read_bytes())

    def test_auditoria_bloqueia_trigger_injetado_sem_apagar_registro(self):
        caminho = self.raiz / "auditoria.sqlite3"
        with self.auditoria(caminho) as registrar:
            registrar(canal="telegram", destino=DESTINO, acao="preservar", mensagem="Mensagem fixa")
            with contextlib.closing(sqlite3.connect(caminho)) as con:
                con.execute("CREATE TRIGGER risco AFTER INSERT ON auditoria_teste_tecnico BEGIN DELETE FROM auditoria_teste_tecnico; END")
                con.commit()
            with self.assertRaisesRegex(ValueError, "esquema_incompativel"):
                registrar(canal="telegram", destino=DESTINO, acao="bloquear", mensagem="Mensagem fixa")
        with contextlib.closing(sqlite3.connect(caminho)) as con:
            self.assertEqual(con.execute("SELECT acao FROM auditoria_teste_tecnico").fetchall(), [("preservar",)])

    def test_cancelamento_nao_importa_auditoria_nem_tenta_http(self):
        self.assertFalse(self.executar(confirmacao="CANCELAR"))
        self.assertEqual(self.chamadas, [])
        self.assertNotIn("seguranca_publicacao", sys.modules)
        self.assertEqual(list(self.raiz.iterdir()), [])

    def test_configuracoes_inseguras_bloqueiam_sem_http_ou_sqlite(self):
        casos = [("TELEGRAM_TESTE_BOT_TOKEN", "", "não configurado"),
                 ("TELEGRAM_TESTE_BOT_TOKEN", "token-improprio", "Formato"),
                 ("MODO_SIMULACAO", "false", "MODO_SIMULACAO"),
                 ("PUBLICACAO_ATIVA", "true", "PUBLICACAO_ATIVA"),
                 ("PUBLICACAO_ATIVA", "desconhecido", "PUBLICACAO_ATIVA"),
                 ("TELEGRAM_TESTE_ATIVO", "false", "TELEGRAM_TESTE_ATIVO"),
                 ("TELEGRAM_CHAT_ID_AUTORIZADO", "", "IDs numéricos"),
                 ("TELEGRAM_TESTE_CHAT_ID_AUTORIZADO", "@alias", "IDs numéricos"),
                 ("TELEGRAM_TESTE_CHAT_ID_AUTORIZADO", PRODUCAO, "destino de produção")]
        for chave, valor, motivo in casos:
            with self.subTest(chave=chave, caso=motivo), patch.dict(os.environ, {chave: valor}):
                self.assertFalse(self.executar())
                self.assertEqual(self.chamadas, [])
                self.assertIn(motivo, self.saida.getvalue())
        self.assertEqual(list(self.raiz.iterdir()), [])

    def test_identidade_do_bot_divergente_impede_envio(self):
        def responder(pedido):
            self.resposta(pedido)
            return httpx.Response(200, json={"ok": True, "result": {"id": 123, "is_bot": True}})
        self.assertFalse(self.executar(responder=responder))
        self.assertEqual(self.chamadas, ["getMe"])
        self.assertIn("identidade_bot_nao_confirmada", self.saida.getvalue())

    def test_id_real_do_destino_divergente_impede_envio(self):
        def responder(pedido):
            normal = self.resposta(pedido)
            return httpx.Response(200, json={"ok": True, "result": {"id": int(PRODUCAO), "type": "channel"}}) if self.chamadas[-1] == "getChat" else normal
        self.assertFalse(self.executar(responder=responder))
        self.assertEqual(self.chamadas, ["getMe", "getChat"])
        self.assertIn("destino_tecnico_nao_confirmado", self.saida.getvalue())

    def test_canal_com_indicio_publico_bloqueia_antes_de_enviar(self):
        for campos in ({"username": "canal_publico_ficticio"},
                       {"active_usernames": ["canal_publico_ficticio"]}):
            def responder(pedido):
                normal = self.resposta(pedido)
                if self.chamadas[-1] == "getChat":
                    return httpx.Response(200, json={"ok": True, "result":
                        {"id": int(DESTINO), "type": "channel", **campos}})
                return normal
            with self.subTest(campo=next(iter(campos))):
                self.assertFalse(self.executar(responder=responder))
                self.assertEqual(self.chamadas, ["getMe", "getChat"])
                self.assertIn("destino_tecnico_publico", self.saida.getvalue())

    def test_metadados_de_publicidade_invalidos_nao_sao_ausencia(self):
        casos = ({"username": None}, {"username": False}, {"username": {}},
                 {"active_usernames": None}, {"active_usernames": {}},
                 {"active_usernames": [1]}, {"active_usernames": [""]})
        for campos in casos:
            def responder(pedido):
                normal = self.resposta(pedido)
                if self.chamadas[-1] == "getChat":
                    return httpx.Response(200, json={"ok": True, "result":
                        {"id": int(DESTINO), "type": "channel", **campos}})
                return normal
            with self.subTest(campos=campos):
                self.assertFalse(self.executar(responder=responder))
                self.assertEqual(self.chamadas, ["getMe", "getChat"])
                self.assertIn("privacidade_canal_nao_confirmada", self.saida.getvalue())

    def test_dotenv_que_ignora_flag_nao_e_chamado_pela_cadeia_real(self):
        antigo = types.ModuleType("dotenv")
        chamadas = []
        sentinela = "ENV_FICTICIO_NAO_CARREGAR"
        def carregar(*args, **kwargs):
            chamadas.append(True)
            os.environ[sentinela] = "somente-em-memoria"
            return True
        antigo.load_dotenv = carregar
        # Controle positivo só em memória: esta implementação ignora a flag.
        with patch.dict(os.environ, {"PYTHON_DOTENV_DISABLED": "1"}):
            self.assertTrue(carregar())
            self.assertIn(sentinela, os.environ)
        chamadas.clear()
        with patch.dict(sys.modules, {"dotenv": antigo}):
            self.assertTrue(self.executar(), self.saida.getvalue())
        self.assertEqual(chamadas, [])
        self.assertNotIn(sentinela, os.environ)
        self.assertEqual(self.chamadas, ["getMe", "getChat", "getChatAdministrators", "sendMessage"])

    def test_import_operacional_sem_flag_mantem_carregador_existente(self):
        antigo = types.ModuleType("dotenv")
        chamadas = []
        antigo.load_dotenv = lambda *args, **kwargs: chamadas.append(True)
        os.environ["BOT_PROMOCOES_CAMINHO_BANCO"] = str(self.raiz / "nao_abrir.db")
        with patch.dict(sys.modules, {"dotenv": antigo}):
            importlib.import_module("seguranca_publicacao")
        self.assertEqual(chamadas, [True])
        self.assertFalse((self.raiz / "nao_abrir.db").exists())

    def test_permissao_ausente_impede_envio(self):
        def responder(pedido):
            normal = self.resposta(pedido)
            return httpx.Response(200, json={"ok": True, "result": []}) if self.chamadas[-1] == "getChatAdministrators" else normal
        self.assertFalse(self.executar(responder=responder))
        self.assertEqual(len(self.chamadas), 3)
        self.assertIn("permissao_tecnica_nao_confirmada", self.saida.getvalue())

    def test_erro_http_interrompe_sem_redirect_retry_ou_corpo_exposto(self):
        for status in (302, 401, 403, 429, 500):
            def responder(pedido):
                self.resposta(pedido)
                return httpx.Response(status, text=TOKEN + " corpo confidencial fictício",
                                      headers={"Location": "https://example.invalid/nao-seguir"})
            with self.subTest(status=status):
                self.assertFalse(self.executar(responder=responder))
                self.assertEqual(self.chamadas, ["getMe"])
                self.assertIn("antes do envio", self.saida.getvalue())
                self.assertNotIn("corpo confidencial", self.saida.getvalue())

    def test_falha_de_conexao_antes_do_envio_sem_expor_excecao(self):
        def responder(pedido):
            self.resposta(pedido)
            raise httpx.ConnectError(str(pedido.url) + " segredo fictício", request=pedido)
        self.assertFalse(self.executar(responder=responder))
        self.assertEqual(self.chamadas, ["getMe"])
        self.assertIn("telegram_transporte_falhou", self.saida.getvalue())
        self.assertNotIn("segredo fictício", self.saida.getvalue())

    def test_timeout_apos_possivel_envio_incerto_sem_segunda_tentativa(self):
        def responder(pedido):
            normal = self.resposta(pedido)
            if self.chamadas[-1] == "sendMessage":
                raise httpx.ReadTimeout(str(pedido.url), request=pedido)
            return normal
        self.assertFalse(self.executar(responder=responder))
        self.assertEqual(self.chamadas.count("sendMessage"), 1)
        self.assertEqual(len(self.chamadas), 4)
        self.assertIn("Resultado técnico incerto", self.saida.getvalue())
        self.assertIn("telegram_timeout", self.saida.getvalue())

    def test_respostas_de_envio_invalidas_nao_confirmam_ou_repetem(self):
        respostas = [httpx.Response(200, text="{malformado " + TOKEN),
                     httpx.Response(200, json={"ok": False, "description": TOKEN}),
                     httpx.Response(500, json={"ok": False, "description": TOKEN}),
                     httpx.Response(200, content=b"x" * 65537),
                     httpx.Response(200, text='{"ok":false,"ok":true,"result":{"message_id":1,"chat":{"id":' + DESTINO + '}}}'),
                     httpx.Response(200, text='{"ok":true,"result":{"message_id":1,"chat":{"id":' + DESTINO + '}},"extra":NaN}'),
                     httpx.Response(200, json={"ok": True, "result": {"message_id": True, "chat": {"id": int(DESTINO)}}}),
                     httpx.Response(200, json={"ok": True, "result": {"message_id": 1, "chat": {"id": int(PRODUCAO)}}})]
        for numero, resposta in enumerate(respostas):
            def responder(pedido):
                normal = self.resposta(pedido)
                return resposta if self.chamadas[-1] == "sendMessage" else normal
            with self.subTest(caso=numero):
                self.assertFalse(self.executar(responder=responder))
                self.assertEqual(self.chamadas.count("sendMessage"), 1)
                self.assertIn("Resultado técnico incerto", self.saida.getvalue())
                if resposta.status_code == 500:
                    self.assertIn("telegram_http_nao_confirmado", self.saida.getvalue())

    def test_falha_local_apos_recibo_preserva_estado_incerto_sem_retry(self):
        os.environ["PYTHON_DOTENV_DISABLED"] = "1"
        os.environ["BOT_PROMOCOES_CAMINHO_BANCO"] = str(self.raiz / "nao_abrir.db")
        seguranca = importlib.import_module("seguranca_publicacao")
        original = seguranca._inserir_auditoria_tecnica
        acoes = []
        def inserir(cursor, canal, destino, acao, mensagem):
            acoes.append(acao)
            if acao == "teste_tecnico_enviado": raise RuntimeError(TOKEN)
            return original(cursor, canal, destino, acao, mensagem)
        with patch.object(seguranca, "_inserir_auditoria_tecnica", side_effect=inserir):
            self.assertFalse(self.executar())
        self.assertEqual(self.chamadas.count("sendMessage"), 1)
        self.assertIn("teste_tecnico_incerto", acoes)
        self.assertIn("Resultado técnico incerto", self.saida.getvalue())

    def test_logs_do_transporte_nao_revelam_token_e_ambiente_e_restaurado(self):
        logs = io.StringIO()
        handler = logging.StreamHandler(logs)
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        os.environ["SSLKEYLOGFILE"] = str(self.raiz / "nao-criar.log")
        ambiente = dict(os.environ)
        nivel = logging.root.manager.disable
        def responder(pedido):
            self.assertEqual(os.environ.get("SSLKEYLOGFILE"), "")
            logging.getLogger("httpx").critical(str(pedido.url))
            logging.getLogger("httpcore.http11").critical(TOKEN)
            return self.resposta(pedido)
        self.assertTrue(self.executar(responder=responder))
        self.assertEqual(logs.getvalue(), "")
        self.assertEqual(dict(os.environ), ambiente)
        self.assertEqual(logging.root.manager.disable, nivel)
        self.assertFalse((self.raiz / "nao-criar.log").exists())

    def test_cli_token_mascarado_so_em_memoria_com_confirmacao_especifica(self):
        modulo = self.carregar()
        original = modulo.enviar_teste
        os.environ.pop("TELEGRAM_TESTE_BOT_TOKEN")
        self.modulo, self.chamadas = modulo, []
        saida = io.StringIO()
        def enviar(**kw):
            self.assertNotIn("TELEGRAM_TESTE_BOT_TOKEN", os.environ)
            return original(transporte=httpx.MockTransport(self.resposta), diretorio_temporario=self.raiz, **kw)
        with patch.object(sys.stdin, "isatty", return_value=True), patch.object(modulo.getpass, "getpass", return_value=TOKEN) as protegido, \
                patch("builtins.input", return_value="ENVIAR_TESTE"), patch.object(modulo, "enviar_teste", side_effect=enviar), \
                contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            self.assertEqual(modulo.main(["--enviar-tecnico"]), 0)
        protegido.assert_called_once()
        self.assertNotIn(TOKEN, saida.getvalue())
        self.assertNotIn("TELEGRAM_TESTE_BOT_TOKEN", os.environ)
        self.assertEqual(self.chamadas.count("sendMessage"), 1)

    def test_cli_sem_terminal_ou_getpass_protegido_nao_inicia_execucao(self):
        modulo = self.carregar()
        os.environ.pop("TELEGRAM_TESTE_BOT_TOKEN")
        for interativo, erro in ((False, None), (True, modulo.getpass.GetPassWarning("não usar eco")),
                                  (True, RuntimeError(TOKEN))):
            with self.subTest(interativo=interativo, tipo=type(erro).__name__), \
                    patch.object(sys.stdin, "isatty", return_value=interativo), \
                    patch.object(modulo.getpass, "getpass", side_effect=erro), \
                    patch.object(modulo, "enviar_teste") as enviar, contextlib.redirect_stdout(io.StringIO()) as saida:
                self.assertEqual(modulo.main(["--enviar-tecnico"]), 1)
                enviar.assert_not_called()
                self.assertNotIn(TOKEN, saida.getvalue())

    def test_cli_travas_desligadas_nao_pede_token_ou_confirmacao(self):
        modulo = self.carregar()
        os.environ.pop("TELEGRAM_TESTE_BOT_TOKEN")
        with patch.dict(os.environ, {"TELEGRAM_TESTE_ATIVO": "false"}), \
                patch.object(sys.stdin, "isatty", return_value=True), patch.object(modulo.getpass, "getpass") as protegido, \
                patch("builtins.input") as entrada, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(modulo.main(["--enviar-tecnico"]), 1)
        protegido.assert_not_called()
        entrada.assert_not_called()

    def test_import_e_modo_sem_flag_nao_leem_dotenv_ou_abrem_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite proibido no import")) as conectar:
            modulo = self.carregar()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(modulo.main([]), 0)
        conectar.assert_not_called()
        self.buscar_env.assert_not_called()


if __name__ == "__main__":
    unittest.main()

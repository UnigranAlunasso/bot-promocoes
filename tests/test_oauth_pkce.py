import base64
import contextlib
import hashlib
import io
import os
from pathlib import Path
import runpy
import sys
import types
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

VERIFIER = "verificador-pkce-sintetico"
STATE = "state-sintetico"
CODIGO = "codigo-autorizacao-sintetico"
ACCESS_TOKEN = "access-token-sintetico"
REFRESH_TOKEN = "refresh-token-sintetico"
REDIRECT_URI = "https://mock.local/callback"


def desafio_para(verifier):
    return base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("utf-8")).digest()
    ).decode("utf-8").rstrip("=")


class Resposta:
    def __init__(self, status_code=200, dados=None, json_invalido=False):
        self.status_code = status_code
        self._dados = {} if dados is None else dados
        self.json_invalido = json_invalido

    def json(self):
        if self.json_invalido:
            raise ValueError("json inválido simulado")
        return self._dados


class HttpMock(types.ModuleType):
    class TimeoutException(Exception):
        pass

    class RequestError(Exception):
        pass

    def __init__(
        self,
        dados=None,
        status_code=200,
        erro=None,
        json_invalido=False,
    ):
        super().__init__("httpx")
        self.dados = dados
        self.status_code = status_code
        self.erro = erro
        self.json_invalido = json_invalido
        self.chamadas = []

    def post(self, url, **kwargs):
        self.chamadas.append((url, kwargs))
        if self.erro:
            raise self.erro
        return Resposta(
            status_code=self.status_code,
            dados=self.dados,
            json_invalido=self.json_invalido,
        )


class DotenvMock(types.ModuleType):
    def __init__(self):
        super().__init__("dotenv")
        self.carregamentos = 0
        self.escritas = []

    def load_dotenv(self, *args, **kwargs):
        self.carregamentos += 1
        return False

    def set_key(self, *args, **kwargs):
        self.escritas.append((args, kwargs))


class NavegadorMock(types.ModuleType):
    def __init__(self):
        super().__init__("webbrowser")
        self.urls = []

    def open(self, url):
        self.urls.append(url)
        return True


class OAuthPkceTest(unittest.TestCase):
    def ambiente(self):
        return patch.dict(
            os.environ,
            {
                "MERCADO_LIVRE_CLIENT_ID": "cliente-sintetico",
                "MERCADO_LIVRE_CLIENT_SECRET": "segredo-cliente-sintetico",
                "MERCADO_LIVRE_REDIRECT_URI": REDIRECT_URI,
            },
            clear=True,
        )

    def carregar_troca(self, http, dotenv):
        with patch.dict(
            sys.modules,
            {"httpx": http, "dotenv": dotenv},
            clear=False,
        ):
            return runpy.run_path(
                str(APP / "trocar_token.py"),
                run_name="oauth_teste",
            )

    def carregar_autorizacao(self, trocar_token_fn, dotenv, navegador):
        modulo_troca = types.ModuleType("trocar_token")
        modulo_troca.trocar_token = trocar_token_fn

        with patch.dict(
            sys.modules,
            {
                "dotenv": dotenv,
                "webbrowser": navegador,
                "trocar_token": modulo_troca,
            },
            clear=False,
        ):
            return runpy.run_path(
                str(APP / "oauth_mercadolivre.py"),
                run_name="oauth_teste",
            )

    def test_gerar_pkce_cria_desafio_s256_compativel(self):
        dotenv = DotenvMock()
        navegador = NavegadorMock()
        namespace = self.carregar_autorizacao(
            lambda *args: (False, "não usar"),
            dotenv,
            navegador,
        )

        verifier, challenge = namespace["gerar_pkce"]()

        self.assertTrue(verifier)
        self.assertEqual(challenge, desafio_para(verifier))

    def test_cli_preserva_verifier_em_memoria_ate_troca(self):
        dotenv = DotenvMock()
        http = HttpMock(
            {
                "access_token": ACCESS_TOKEN,
                "refresh_token": REFRESH_TOKEN,
                "expires_in": 3600,
            }
        )
        troca = self.carregar_troca(http, dotenv)
        navegador = NavegadorMock()
        autorizacao = self.carregar_autorizacao(
            troca["trocar_token"],
            dotenv,
            navegador,
        )
        globais_oauth = autorizacao["executar"].__globals__
        challenge = desafio_para(VERIFIER)
        redirect = f"{REDIRECT_URI}?code={CODIGO}&state={STATE}"

        saida = io.StringIO()
        with (
            self.ambiente(),
            patch.dict(
                globais_oauth,
                {"gerar_pkce": lambda: (VERIFIER, challenge)},
            ),
            patch.object(
                globais_oauth["secrets"],
                "token_urlsafe",
                return_value=STATE,
            ),
            contextlib.redirect_stdout(saida),
        ):
            codigo_saida = autorizacao["executar"](
                entrada_segura=lambda _prompt: redirect,
                abrir_navegador=navegador.open,
            )

        self.assertEqual(codigo_saida, 0)
        self.assertEqual(len(navegador.urls), 1)
        self.assertEqual(len(http.chamadas), 1)
        self.assertEqual(len(dotenv.escritas), 2)
        self.assertEqual(
            [escrita[0][1] for escrita in dotenv.escritas],
            [
                "MERCADO_LIVRE_ACCESS_TOKEN",
                "MERCADO_LIVRE_REFRESH_TOKEN",
            ],
        )

        url_autorizacao = navegador.urls[0]
        parametros = parse_qs(urlparse(url_autorizacao).query)
        self.assertEqual(parametros["code_challenge"], [challenge])
        self.assertEqual(parametros["state"], [STATE])

        dados_troca = http.chamadas[0][1]["data"]
        self.assertEqual(dados_troca["code"], CODIGO)
        self.assertEqual(dados_troca["code_verifier"], VERIFIER)

        texto_saida = saida.getvalue()
        for segredo in (
            VERIFIER,
            challenge,
            STATE,
            CODIGO,
            ACCESS_TOKEN,
            REFRESH_TOKEN,
        ):
            self.assertNotIn(segredo, texto_saida)

    def test_rejeita_state_invalido_ou_codigo_ausente_sem_http(self):
        dotenv = DotenvMock()
        http = HttpMock({"access_token": ACCESS_TOKEN})
        troca = self.carregar_troca(http, dotenv)

        sucesso, codigo = troca["extrair_codigo_autorizacao"](
            f"{REDIRECT_URI}?code={CODIGO}&state={STATE}",
            STATE,
        )
        self.assertTrue(sucesso)
        self.assertEqual(codigo, CODIGO)

        with self.ambiente():
            sucesso, mensagem = troca["trocar_token"](
                f"{REDIRECT_URI}?code={CODIGO}&state=state-diferente",
                VERIFIER,
                STATE,
            )
            self.assertFalse(sucesso)
            self.assertIn("state recebido", mensagem)

            sucesso, mensagem = troca["trocar_token"](
                f"{REDIRECT_URI}?state={STATE}",
                VERIFIER,
                STATE,
            )
            self.assertFalse(sucesso)
            self.assertIn("parâmetro code", mensagem)

        self.assertEqual(http.chamadas, [])
        self.assertEqual(dotenv.escritas, [])
        self.assertEqual(dotenv.carregamentos, 0)

    def test_rejeita_codigo_invalido_retorno_da_api(self):
        dotenv = DotenvMock()
        http = HttpMock({"error": "invalid_grant"}, status_code=400)
        troca = self.carregar_troca(http, dotenv)

        with self.ambiente():
            sucesso, mensagem = troca["trocar_token"](
                f"{REDIRECT_URI}?code={CODIGO}&state={STATE}",
                VERIFIER,
                STATE,
            )

        self.assertFalse(sucesso)
        self.assertIn("invalid_grant", mensagem)
        self.assertEqual(len(http.chamadas), 1)
        self.assertEqual(dotenv.escritas, [])

    def test_trata_timeout_falha_http_e_json_invalido(self):
        cenarios = [
            (
                HttpMock(erro=HttpMock.TimeoutException("timeout")),
                "Timeout",
            ),
            (
                HttpMock(erro=HttpMock.RequestError("rede indisponível")),
                "Erro de conexão",
            ),
            (HttpMock(json_invalido=True), "JSON inválido"),
        ]

        for http, trecho in cenarios:
            with self.subTest(trecho=trecho):
                dotenv = DotenvMock()
                troca = self.carregar_troca(http, dotenv)

                with self.ambiente():
                    sucesso, mensagem = troca["trocar_token"](
                        f"{REDIRECT_URI}?code={CODIGO}&state={STATE}",
                        VERIFIER,
                        STATE,
                    )

                self.assertFalse(sucesso)
                self.assertIn(trecho, mensagem)
                self.assertEqual(dotenv.escritas, [])

    def test_importacao_nao_inicia_oauth(self):
        dotenv = DotenvMock()
        http = HttpMock()
        troca = self.carregar_troca(http, dotenv)
        navegador = NavegadorMock()
        self.carregar_autorizacao(troca["trocar_token"], dotenv, navegador)

        self.assertEqual(http.chamadas, [])
        self.assertEqual(navegador.urls, [])
        self.assertEqual(dotenv.escritas, [])
        self.assertEqual(dotenv.carregamentos, 0)


if __name__ == "__main__":
    unittest.main()

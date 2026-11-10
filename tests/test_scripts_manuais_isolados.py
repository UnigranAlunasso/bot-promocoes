import contextlib
import io
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"


class Resposta:
    def __init__(self, status_code=200, dados=None, texto="{}"):
        self.status_code = status_code
        self._dados = {} if dados is None else dados
        self.text = texto
        self.headers = {"content-type": "application/json"}
        self.url = "https://mock.local/"
        self.history = []

    def json(self):
        return self._dados


class HttpMock(types.ModuleType):
    class TimeoutException(Exception):
        pass

    class RequestError(Exception):
        pass

    def __init__(self, dados=None, erro=False):
        super().__init__("httpx")
        self.dados = {} if dados is None else dados
        self.erro = erro
        self.chamadas = []

    def _resposta(self, url, **kwargs):
        self.chamadas.append((url, kwargs))
        if self.erro:
            raise self.RequestError("falha simulada")
        return Resposta(dados=self.dados)

    def get(self, url, **kwargs):
        return self._resposta(url, **kwargs)

    def post(self, url, **kwargs):
        return self._resposta(url, **kwargs)


class DotenvMock(types.ModuleType):
    def __init__(self):
        super().__init__("dotenv")
        self.sets = []

    def load_dotenv(self, *args, **kwargs):
        return False

    def set_key(self, *args, **kwargs):
        self.sets.append((args, kwargs))


def carregar(nome, modulos=None, ambiente=None):
    modulos = modulos or {}
    ambiente_padrao = {
        "MERCADO_LIVRE_ACCESS_TOKEN": "token-sintetico",
        "MERCADO_LIVRE_CLIENT_ID": "cliente-sintetico",
        "MERCADO_LIVRE_CLIENT_SECRET": "segredo-sintetico",
        "MERCADO_LIVRE_REDIRECT_URI": "https://mock.local/callback",
        "TELEGRAM_BOT_TOKEN": "bot-sintetico",
        "TELEGRAM_CHAT_ID_AUTORIZADO": "canal-sintetico",
        "TELEGRAM_TESTE_BOT_TOKEN": "bot-teste-sintetico",
        "TELEGRAM_TESTE_CHAT_ID_AUTORIZADO": "canal-tecnico-sintetico",
        "TELEGRAM_TESTE_ATIVO": "true",
        "MODO_SIMULACAO": "true",
        "PUBLICACAO_ATIVA": "false",
    }
    ambiente_padrao.update(ambiente or {})

    with (
        patch.dict(sys.modules, modulos, clear=False),
        patch.dict(os.environ, ambiente_padrao, clear=True),
    ):
        return runpy.run_path(str(APP / nome), run_name="isolado")


class ScriptsManuaisIsoladosTest(unittest.TestCase):
    def test_importacoes_criticas_nao_tem_efeitos(self):
        dotenv = DotenvMock()
        http = HttpMock(erro=True)

        namespace = carregar(
            "trocar_token.py",
            {"dotenv": dotenv, "httpx": http},
        )

        self.assertIn("trocar_token", namespace)
        self.assertEqual(http.chamadas, [])
        self.assertEqual(dotenv.sets, [])

        chamadas = []
        llm = types.ModuleType("llm_router")
        llm.gerar_copy = lambda **kwargs: chamadas.append("gemini")
        llm.separar_copy = lambda texto: ("Título", "")
        llm.montar_prompt_copy = lambda **kwargs: "prompt"
        llm.escolher_estilo = lambda categoria: "direto"
        llm.extrair_chamada = lambda texto: "Título"
        llm.validar_chamada_contextual = lambda **kwargs: (True, "OK")
        groq = types.ModuleType("groq_adapter")
        groq.gerar_texto_groq = lambda *args, **kwargs: chamadas.append("groq") or "Título"

        namespace = carregar(
            "testar_titulos_multi_ia.py",
            {"llm_router": llm, "groq_adapter": groq},
        )

        self.assertEqual(chamadas, [])
        with contextlib.redirect_stdout(io.StringIO()):
            namespace["executar"]()
        self.assertEqual(chamadas, ["gemini", "groq"])

    def test_trocar_token_so_escreve_quando_chamado(self):
        dotenv = DotenvMock()
        http = HttpMock(
            {
                "access_token": "access-sintetico",
                "refresh_token": "refresh-sintetico",
                "expires_in": 60,
            }
        )
        namespace = carregar(
            "trocar_token.py",
            {"dotenv": dotenv, "httpx": http},
        )

        with patch.dict(
            os.environ,
            {
                "MERCADO_LIVRE_CLIENT_ID": "cliente-sintetico",
                "MERCADO_LIVRE_CLIENT_SECRET": "segredo-sintetico",
                "MERCADO_LIVRE_REDIRECT_URI": "https://mock.local/callback",
            },
            clear=True,
        ):
            sucesso, _ = namespace["trocar_token"](
                "https://mock.local/callback?code=codigo-sintetico&state=state-sintetico",
                "verificador-sintetico",
                "state-sintetico",
            )

        self.assertTrue(sucesso)
        self.assertEqual(len(http.chamadas), 1)
        self.assertEqual(len(dotenv.sets), 2)

    def test_oauth_nao_exibe_segredos_pkce(self):
        dotenv = DotenvMock()
        navegador = types.ModuleType("webbrowser")
        urls = []
        navegador.open = lambda url: urls.append(url) or True
        troca = types.ModuleType("trocar_token")
        troca.trocar_token = lambda *args, **kwargs: (False, "não usar")
        namespace = carregar(
            "oauth_mercadolivre.py",
            {
                "dotenv": dotenv,
                "webbrowser": navegador,
                "trocar_token": troca,
            },
        )

        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            dados = namespace["criar_autorizacao"](
                client_id="cliente-sintetico",
                redirect_uri="https://mock.local/callback",
            )

        self.assertEqual(len(urls), 1)
        self.assertNotIn(dados["code_verifier"], saida.getvalue())
        self.assertNotIn(dados["state"], saida.getvalue())

    def test_buscar_produtos_e_mercadolivre_corrigidos(self):
        dotenv = DotenvMock()
        http = HttpMock({"results": []})
        namespace = carregar(
            "buscar_produtos.py",
            {"dotenv": dotenv, "httpx": http},
        )

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(namespace["buscar_produtos"]("teste"))
        self.assertEqual(
            http.chamadas[0][1]["headers"]["Authorization"],
            "Bearer token-sintetico",
        )

        http = HttpMock({"id": 1, "nickname": "conta-sintetica"})
        namespace = carregar(
            "mercadolivre.py",
            {"dotenv": dotenv, "httpx": http},
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(namespace["testar_autenticacao"]())
            self.assertTrue(namespace["testar_api"]())
        self.assertTrue(any(url.endswith("/sites/MLB") for url, _ in http.chamadas))

    def test_consultas_ml_tratam_falha_de_transporte(self):
        dotenv = DotenvMock()
        scripts = [
            ("testar_categoria.py", "descobrir_categoria", ("teste",)),
            ("testar_detalhe_produto.py", "buscar_detalhe_produto", ("PROD-1",)),
            ("testar_mais_vendidos.py", "buscar_mais_vendidos", ("CAT-1",)),
            ("testar_preco_item.py", "testar_preco", ("ITEM-1",)),
            ("testar_oferta_catalogo.py", "consultar_ofertas", ("PROD-1",)),
            ("testar_permalink.py", "consultar_permalink", ("ITEM-1",)),
            ("testar_permalink_produto.py", "consultar_produto", ("PROD-1",)),
        ]

        for arquivo, funcao, argumentos in scripts:
            with self.subTest(arquivo=arquivo):
                namespace = carregar(
                    arquivo,
                    {"dotenv": dotenv, "httpx": HttpMock(erro=True)},
                )
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertFalse(namespace[funcao](*argumentos))

        banco = types.ModuleType("banco")
        banco.CAMINHO_BANCO = "nao-usar.db"
        namespace = carregar(
            "testar_ofertas.py",
            {
                "dotenv": dotenv,
                "httpx": HttpMock(erro=True),
                "banco": banco,
            },
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(
                namespace["buscar_ofertas"]("PROD-1", lambda *args: None)
            )

    def test_scripts_telegram_tratam_falha_de_transporte(self):
        dotenv = DotenvMock()
        seguranca = types.ModuleType("seguranca_publicacao")
        seguranca.modo_simulacao = lambda: True
        seguranca.publicacao_ativa = lambda: False
        seguranca.registrar_teste_tecnico = lambda *args, **kwargs: None

        namespace = carregar(
            "testar_permissoes_telegram.py",
            {"dotenv": dotenv, "httpx": HttpMock(erro=True)},
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(namespace["testar"]())

        namespace = carregar(
            "testar_envio_telegram.py",
            {
                "dotenv": dotenv,
                "httpx": HttpMock(erro=True),
                "seguranca_publicacao": seguranca,
            },
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(namespace["enviar_teste"]("ENVIAR_TESTE"))

        namespace = carregar(
            "descobrir_chat_id.py",
            {"dotenv": dotenv, "httpx": HttpMock(erro=True)},
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(namespace["verificar_token"]())

    def test_testes_de_coleta_usam_banco_temporario_por_padrao(self):
        dotenv = DotenvMock()
        caminhos = []
        banco = types.ModuleType("banco")
        banco.CAMINHO_BANCO = "banco-producao.db"
        banco.criar_tabela_ofertas = lambda: caminhos.append(banco.CAMINHO_BANCO)
        banco.salvar_oferta = lambda *args: caminhos.append(banco.CAMINHO_BANCO)

        http = HttpMock(
            {
                "results": [
                    {
                        "item_id": "ITEM-1",
                        "seller_id": 1,
                        "price": 100,
                        "original_price": 120,
                        "currency_id": "BRL",
                        "official_store_id": 1,
                        "shipping": {"free_shipping": True},
                    }
                ]
            }
        )
        namespace = carregar(
            "testar_ofertas.py",
            {"dotenv": dotenv, "httpx": http, "banco": banco},
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(namespace["executar"]("PROD-1"))
        self.assertTrue(caminhos)
        self.assertTrue(all("ml_ofertas_teste_" in caminho for caminho in caminhos))
        self.assertEqual(banco.CAMINHO_BANCO, "banco-producao.db")

        caminhos = []
        banco = types.ModuleType("banco")
        banco.CAMINHO_BANCO = "banco-producao.db"

        def salvar_tendencia(*args):
            caminhos.append(banco.CAMINHO_BANCO)
            conexao = sqlite3.connect(banco.CAMINHO_BANCO)
            try:
                conexao.execute(
                    "INSERT INTO trends (keyword, fonte) VALUES (?, ?)",
                    (args[0], args[2]),
                )
                conexao.commit()
            finally:
                conexao.close()

        banco.salvar_tendencia = salvar_tendencia
        namespace = carregar(
            "testar_tendencias.py",
            {
                "dotenv": dotenv,
                "httpx": HttpMock([{"keyword": "teste", "url": "https://mock.local"}]),
                "banco": banco,
            },
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(namespace["executar"]())
        self.assertTrue(all("ml_tendencias_teste_" in caminho for caminho in caminhos))
        self.assertEqual(banco.CAMINHO_BANCO, "banco-producao.db")

    def test_orquestrador_passa_opt_in_de_producao(self):
        renovar = types.ModuleType("renovar_token")
        renovar.garantir_token_valido = lambda: False
        namespace = carregar(
            "orquestrador.py",
            {"renovar_token": renovar, "dotenv": DotenvMock()},
        )
        chamadas = []

        class Resultado:
            returncode = 0

        with patch("subprocess.run", side_effect=lambda comando, **kwargs: chamadas.append(comando) or Resultado()), contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(
                namespace["executar_script"](
                    APP / "testar_tendencias.py",
                    "teste",
                    argumentos=("--banco-producao",),
                )
            )
        self.assertIn("--banco-producao", chamadas[0])

    def test_patches_de_fonte_exigem_opt_in(self):
        for arquivo in (
            APP / "corrigir_click_telegram.py",
            ROOT / "corrigir_click_telegram.py",
        ):
            with self.subTest(arquivo=arquivo.name):
                namespace = runpy.run_path(str(arquivo), run_name="isolado")
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(namespace["main"](), 2)


if __name__ == "__main__":
    unittest.main()

"""Regressões PKCE existentes, agora com armazenamento e transporte sintéticos."""
import base64
import contextlib
import hashlib
import importlib
import io
import json
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
import test_oauth_seguranca as fixtures


class OAuthPkceTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.OAuthSegurancaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_gerar_pkce_cria_desafio_s256_compativel(self):
        verifier, challenge = self.f.oauth.gerar_pkce()
        self.assertTrue(43 <= len(verifier) <= 128)
        self.assertEqual(challenge, base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="))

    def test_cli_preserva_verifier_em_memoria_ate_troca(self):
        urls, trocas = [], []
        verifier = "v" * 64
        def entrada(_):
            state = parse_qs(urlparse(urls[0]).query)["state"][0]
            return f"https://mock.invalid/callback?code=codigo-ficticio&state={state}"
        def trocar(*args, **kw):
            trocas.append(args)
            return self.f.trocar.trocar_token(*args, **kw, transporte=self.f.transporte, agora=lambda: self.f.agora)
        desafio = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        with patch.object(self.f.oauth, "gerar_pkce", return_value=(verifier, desafio)), \
             contextlib.redirect_stdout(io.StringIO()) as saida:
            codigo = self.f.oauth.executar(entrada_segura=entrada,
                abrir_navegador=lambda url: urls.append(url) or True, trocar_token_fn=trocar,
                caminho_config=self.f.config)
        self.assertEqual(codigo, 0, saida.getvalue())
        self.assertEqual(len(urls), 1)
        self.assertEqual(len(self.f.chamadas), 1)
        self.assertEqual(trocas[0][1], verifier)
        self.assertIn(fixtures.REFRESH.encode(), self.f.config.read_bytes())
        for segredo in (verifier, desafio, fixtures.ACCESS, fixtures.REFRESH):
            self.assertNotIn(segredo, saida.getvalue())

    def test_rejeita_state_invalido_ou_codigo_ausente_sem_http(self):
        for retorno in ("https://mock.invalid/callback?code=ficticio&state=errado",
                        "https://mock.invalid/callback?state=state-ficticio"):
            resultado = self.f.trocar.trocar_token(retorno, "v" * 64, "state-ficticio",
                caminho_config=self.f.config, transporte=self.f.transporte)
            self.assertFalse(resultado[0])
        self.assertEqual(self.f.chamadas, [])
        self.assertEqual(self.f.config.read_bytes(), self.f.anterior)

    def test_rejeita_codigo_invalido_retorno_da_api(self):
        self.f.status, self.f.dados = 400, {"error": "invalid_grant"}
        resultado = self.f.trocar.trocar_token(
            "https://mock.invalid/callback?code=ficticio&state=state-ficticio", "v" * 64,
            "state-ficticio", caminho_config=self.f.config, transporte=self.f.transporte)
        self.assertEqual(resultado, (False, "codigo_oauth_rejeitado"))
        self.assertEqual(len(self.f.chamadas), 1)
        self.assertEqual(self.f.config.read_bytes(), self.f.anterior)

    def test_trata_timeout_falha_http_e_json_invalido(self):
        for indice, falha in enumerate(("timeout", "conexao", "json")):
            caminho = self.f.raiz / f"pkce-{indice}.fixture"
            caminho.write_bytes(self.f.anterior)
            def responder(pedido):
                if falha == "timeout": raise httpx.ReadTimeout("ficticio")
                if falha == "conexao": raise httpx.ConnectError("ficticio")
                return httpx.Response(200, content=b"nao-json", request=pedido)
            resultado = self.f.trocar.trocar_token(
                "https://mock.invalid/callback?code=ficticio&state=state-ficticio", "v" * 64,
                "state-ficticio", caminho_config=caminho, transporte=httpx.MockTransport(responder))
            self.assertFalse(resultado[0])
            self.assertIn("reconciliacao_obrigatoria", resultado[1])
            self.assertEqual(caminho.read_bytes(), self.f.anterior)

    def test_importacao_nao_inicia_oauth(self):
        import dotenv
        with patch.object(dotenv, "load_dotenv", side_effect=AssertionError("Não ler .env")), \
             patch("httpx.Client", side_effect=AssertionError("Não iniciar HTTP")):
            for nome in ("renovar_token", "trocar_token", "oauth_mercadolivre"):
                importlib.reload(sys.modules[nome])
        self.assertEqual(self.f.chamadas, [])


if __name__ == "__main__":
    unittest.main()

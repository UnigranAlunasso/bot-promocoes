"""Callbacks exclusivamente fictícios; credenciais e HTTP isolados pelo fixture."""
import contextlib
import io
import json
from pathlib import Path
import unittest
from urllib.parse import parse_qs

import test_oauth_seguranca as fixtures


class OAuthRedirectTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.OAuthSegurancaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.state = "state-callback-exclusivamente-ficticio"
        self.codigo = "codigo-callback-exclusivamente-ficticio"

    def configurar(self, redirect):
        self.f.config.write_bytes(self.f.anterior.replace(
            b"https://mock.invalid/callback", redirect.encode("ascii")))
        self.antes = self.f.config.read_bytes()

    def trocar(self, retorno):
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            resultado = self.f.trocar.trocar_token(
                retorno, "v" * 64, self.state, caminho_config=self.f.config,
                transporte=self.f.transporte, agora=lambda: self.f.agora)
        for dado in (retorno, self.codigo, self.state, fixtures.ACCESS, fixtures.REFRESH):
            self.assertNotIn(dado, saida.getvalue() + repr(resultado))
        return resultado

    def retorno(self, base):
        separador = "&" if "?" in base else "?"
        return base + separador + f"code={self.codigo}&state={self.state}"

    def aceito(self, configurado, recebido):
        self.configurar(configurado)
        self.assertEqual(self.trocar(self.retorno(recebido)), (True, "autorizacao_confirmada"))
        self.assertEqual(len(self.f.chamadas), 1)
        pedido = self.f.chamadas[0]
        self.assertEqual(pedido.method, "POST")
        dados = parse_qs(pedido.content.decode())
        # A normalização da comparação não reescreve o URI enviado ao provedor.
        self.assertEqual(dados["redirect_uri"], [configurado])
        self.assertEqual(dados["code"], [self.codigo])
        self.assertEqual(dados["code_verifier"], ["v" * 64])

    def bloqueado(self, configurado, recebido, motivo="redirect_oauth_invalido"):
        self.configurar(configurado)
        self.assertEqual(self.trocar(recebido), (False, motivo))
        self.assertEqual(self.f.chamadas, [], "Rejeitar antes de qualquer POST")
        self.assertEqual(self.f.config.read_bytes(), self.antes)
        self.assertFalse(Path(str(self.f.config) + ".oauth.estado.json").exists(),
                         "Rejeição de callback não deve reservar uma tentativa")

    def test_callback_firebase_ficticio_com_code_e_state_e_aceito(self):
        self.aceito("https://bot-ficticio.web.app/oauth/callback",
                    "https://bot-ficticio.web.app/oauth/callback")

    def test_hostname_maiusculo_na_configuracao_e_equivalente(self):
        self.aceito("https://MOCK.INVALID/callback", "https://mock.invalid/callback")

    def test_hostname_maiusculo_no_retorno_e_equivalente(self):
        self.aceito("https://mock.invalid/callback", "https://MOCK.INVALID/callback")

    def test_https_porta_padrao_explicita_na_configuracao_e_equivalente(self):
        self.aceito("https://mock.invalid:443/callback", "https://mock.invalid/callback")

    def test_https_porta_padrao_explicita_no_retorno_e_equivalente(self):
        self.aceito("https://mock.invalid/callback", "https://mock.invalid:443/callback")

    def test_http_porta_padrao_e_equivalente(self):
        self.aceito("http://mock.invalid:80/callback", "http://mock.invalid/callback")

    def test_porta_nao_padrao_identica_e_aceita(self):
        self.aceito("http://mock.invalid:8765/callback", "http://mock.invalid:8765/callback")

    def test_caminho_raiz_vazio_e_barra_sao_equivalentes(self):
        self.aceito("https://mock.invalid", "https://mock.invalid/")

    def test_parametros_fixos_e_parametros_oauth_sao_aceitos(self):
        self.aceito("https://mock.invalid/callback?origem=bot&idioma=pt",
                    "https://mock.invalid/callback?origem=bot&idioma=pt")

    def test_parametro_fixo_vazio_legitimo_e_preservado(self):
        self.aceito("https://mock.invalid/callback?origem=", "https://mock.invalid/callback?origem=")

    def test_ordem_code_state_nao_altera_validade(self):
        self.configurar("https://mock.invalid/callback")
        retorno = f"https://mock.invalid/callback?state={self.state}&code={self.codigo}"
        self.assertEqual(self.trocar(retorno), (True, "autorizacao_confirmada"))
        self.assertEqual(len(self.f.chamadas), 1)

    def test_protocolo_diferente_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback", self.retorno("http://mock.invalid/callback"))

    def test_hostname_diferente_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback", self.retorno("https://outro.invalid/callback"))

    def test_porta_diferente_e_bloqueada(self):
        self.bloqueado("https://mock.invalid/callback", self.retorno("https://mock.invalid:8443/callback"))

    def test_caminho_diferente_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback", self.retorno("https://mock.invalid/outro"))

    def test_barra_final_em_caminho_nao_e_ignorada(self):
        self.bloqueado("https://mock.invalid/callback", self.retorno("https://mock.invalid/callback/"))

    def test_segmento_com_ponto_e_virgula_nao_e_ignorado(self):
        self.bloqueado("https://mock.invalid/callback", self.retorno("https://mock.invalid/callback;outro"))

    def test_parametro_fixo_alterado_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback?origem=bot",
                       self.retorno("https://mock.invalid/callback?origem=outro"))

    def test_parametro_fixo_ausente_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback?origem=bot",
                       self.retorno("https://mock.invalid/callback"))

    def test_state_divergente_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback",
                       f"https://mock.invalid/callback?code={self.codigo}&state=outro-ficticio",
                       "state_oauth_invalido")

    def test_code_duplicado_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback",
                       self.retorno("https://mock.invalid/callback") + "&code=outro-ficticio",
                       "codigo_oauth_ausente")

    def test_code_duplicado_vazio_nao_desaparece_no_parser(self):
        self.bloqueado("https://mock.invalid/callback",
                       self.retorno("https://mock.invalid/callback") + "&code=",
                       "codigo_oauth_ausente")

    def test_state_duplicado_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback",
                       self.retorno("https://mock.invalid/callback") + "&state=outro-ficticio",
                       "state_oauth_invalido")

    def test_state_duplicado_vazio_nao_desaparece_no_parser(self):
        self.bloqueado("https://mock.invalid/callback",
                       self.retorno("https://mock.invalid/callback") + "&state=",
                       "state_oauth_invalido")

    def test_parametro_oauth_duplicado_com_nome_codificado_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback",
                       self.retorno("https://mock.invalid/callback") + "&%63ode=",
                       "codigo_oauth_ausente")

    def test_userinfo_na_configuracao_nao_torna_callback_valido(self):
        base = "https://usuario@mock.invalid/callback"
        self.bloqueado(base, self.retorno(base))

    def test_userinfo_no_retorno_nao_e_ignorado_ao_comparar_hostname(self):
        self.bloqueado("https://mock.invalid/callback", self.retorno("https://usuario@mock.invalid/callback"))

    def test_fragmento_na_configuracao_e_bloqueado(self):
        self.bloqueado("https://mock.invalid/callback#fragmento-ficticio",
                       self.retorno("https://mock.invalid/callback"))

    def test_porta_invalida_e_bloqueada_com_diagnostico_especifico(self):
        base = "https://mock.invalid:invalida/callback"
        self.bloqueado(base, self.retorno(base))

    def test_redirect_invalido_preserva_journal_incerto_sintetico(self):
        self.configurar("https://mock.invalid/callback")
        journal = Path(str(self.f.config) + ".oauth.estado.json")
        journal.write_text(json.dumps(dict(versao=1, estado="incerto",
            refresh_utilizados=[self.f.cofre.digest("refresh-antigo-ficticio")],
            codigos_utilizados=[], refresh_atual=None)), encoding="utf-8")
        antes = journal.read_bytes()
        self.assertEqual(self.trocar(self.retorno("https://outro.invalid/callback")),
                         (False, "redirect_oauth_invalido"))
        self.assertEqual(journal.read_bytes(), antes)
        self.assertEqual(self.f.config.read_bytes(), self.antes)
        self.assertEqual(self.f.chamadas, [])


if __name__ == "__main__":
    unittest.main()

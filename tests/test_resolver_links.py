"""Nenhum teste consulta DNS, abre sockets reais ou entrega ofertas à fila."""

import importlib
import ipaddress
from pathlib import Path
import ssl
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

from suporte_publicacao_isolada import instalar_barreira


CURTO = "https://meli.la/Exemplo"
SITE = "https://www.mercadolivre.com.br"
CATALOGO = SITE + "/p/MLB100?wid=MLB200"
IP = "93.184.216.34"


def redirect(url):
    return b"HTTP/1.1 302 Found\r\nLocation: " + url.encode("ascii") + b"\r\n\r\n"


class ResolverLinksTest(unittest.TestCase):
    def setUp(self):
        pasta = self.enterContext(tempfile.TemporaryDirectory())
        self.addCleanup(instalar_barreira(Path(pasta)).close)
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "app"), *sys.path]))
        self.m = importlib.import_module("resolver_links")
        self.dns = Mock(return_value=[IP])
        self.http = Mock()
        self.agora = 0

    def resolver(self, *respostas, url=CURTO, transporte=None):
        self.http.side_effect = respostas
        return self.m.resolver_link(url, dns=self.dns, transporte=transporte or self.http,
                                    relogio=lambda: self.agora)

    def test_destino_sem_tracking_compativel_com_adaptador(self):
        r = self.resolver(redirect(CATALOGO + "&utm_source=ficticio"))
        self.assertEqual((r["estado"], r["url_para_adaptador"]), ("DESTINO_IDENTIFICADO", CATALOGO))
        self.assertEqual((r["requisicoes_tentadas"], r["redirecionamentos"]), (1, 1))
        self.assertEqual(r["identidades_url"], {"product_id": "MLB100", "item_id": "MLB200"})
        adaptar = importlib.import_module("entrada_ofertas").adaptar_oferta_externa
        oferta = adaptar(dict(nome="Monitor fictício", preco=99, moeda="BRL", url=r["url_para_adaptador"],
                              origem="manual", observado_em="2026-01-01T01:00:00Z"))
        self.assertEqual(oferta["codigo"], "apta_para_revisao")
        for chave in ("comercial_verificado", "comissao_comprovada", "publicacao_autorizada"):
            self.assertIs(r[chave], False)
            self.assertIs(oferta[chave], False)
        self.assertNotIn("ficticio", repr(r))
        self.assertNotIn(CURTO, repr(r))

    def test_sem_dependencias_nao_consulta_e_receptor_continua_pendente(self):
        self.assertEqual(self.m.resolver_link(CURTO)["codigo"], "transporte_desabilitado")
        interpretar = importlib.import_module("interpretar_ofertas").interpretar_oferta
        r = interpretar("Monitor fictício\nR$ 99\n" + CURTO)
        self.assertEqual(r["estado"], "PENDENTE")
        self.assertIsNone(r.get("oferta"))

    def test_identidades_incompletas_e_social(self):
        casos = (
            ("/p/MLB123#wid=MLB345", "destino_incompleto", {"product_id": "MLB123"}),
            ("/up/MLBU555?item_id=MLB222", "user_product_declarado",
             {"user_product_id": "MLBU555", "item_id": "MLB222"}),
            ("/MLB-222-fone", "destino_incompleto", {"item_id": "MLB222"}),
            ("/social/perfil?utm_campaign=privado", "pagina_social_nao_exclusiva", {}),
            ("/p/MLB123?wid=MLB222&pdp_filters=seller_id:123", "seletor_vendedor_requer_conferencia",
             {"product_id": "MLB123", "item_id": "MLB222"}),
        )
        for caminho, codigo, ids in casos:
            with self.subTest(caminho=caminho):
                r = self.resolver(redirect(SITE + caminho))
                self.assertEqual((r["estado"], r["codigo"], r["identidades_url"]), ("PENDENTE", codigo, ids))
                self.assertIsNone(r["url_para_adaptador"])
                self.assertNotIn("privado", repr(r))
                self.assertEqual(r["requisicoes_tentadas"], 1)

    def test_conflitos_avaliados_antes_da_sanitizacao(self):
        for caminho in ("/p/MLB123?wid=MLB111#wid=MLB222", "/MLB-222-fone?item_id=MLB223",
                        "/p/MLB123?product_id=MLB345", "/social/perfil?seller_id=4#seller_id=5"):
            with self.subTest(caminho=caminho):
                r = self.resolver(redirect(SITE + caminho))
                self.assertEqual(r["codigo"], "identificadores_contraditorios")
                self.assertIsNone(r["url_para_adaptador"])

    def test_redirect_relativo_absoluto_e_limite_inclusivo(self):
        r = self.resolver(redirect("/B"), redirect("C"), redirect("https://meli.la/D"), redirect(CATALOGO))
        self.assertEqual((r["estado"], r["redirecionamentos"]), ("DESTINO_IDENTIFICADO", 4))
        self.assertEqual([args.args[:2] for args in self.http.call_args_list],
                         [("meli.la", p) for p in ("/Exemplo", "/B", "/C", "/D")])

    def test_loops_e_limite(self):
        r = self.resolver(redirect("/B"), redirect(CURTO))
        self.assertEqual((r["codigo"], r["requisicoes_tentadas"]), ("ciclo_de_redirecionamento", 2))
        r = self.resolver(*(redirect("/" + p) for p in "BCDEF"))
        self.assertEqual((r["codigo"], r["redirecionamentos"], r["requisicoes_tentadas"]),
                         ("limite_de_redirecionamentos", 4, 5))

    def test_origens_e_locations_proibidos(self):
        for url in ("http://meli.la/A", SITE + "/p/MLB12", "https://meli.la.evil.invalid/A",
                    "https://u:p@meli.la/A", CURTO + "?access_token=ficticio", CURTO + "?",
                    "https://meli.la:444/A", "https://meli.la/A%0d%0A", "https://meli.la/" + "a"*4100):
            with self.subTest(url=url):
                self.assertEqual(self.resolver(url=url)["requisicoes_tentadas"], 0)
        self.dns.assert_not_called()
        for url in ("https://localhost/x", "https://10.0.0.1/x", "https://169.254.169.254/metadata",
                    "https://[::1]/x", "https://meli.la.fake.invalid/x", "https://api.mercadolibre.com/items",
                    "https://senha@meli.la/x", "//evil.invalid/x", "/../x", "https:///B",
                    SITE + "/arquivo.zip", SITE + "/p/MLB123?wid=MLB222&wid=",
                    SITE + "/p/MLB123?client_secret=ficticio", CURTO + "#wid=MLB222"):
            with self.subTest(url=url):
                r = self.resolver(redirect(url))
                self.assertEqual((r["estado"], r["requisicoes_tentadas"]), ("PENDENTE", 1))
                self.assertIsNone(r["url_para_adaptador"])
                self.assertNotIn("ficticio", repr(r))

    def test_todas_respostas_dns_devem_ser_publicas(self):
        for inseguro in ("127.0.0.1", "10.1.2.3", "169.254.169.254", "0.0.0.0", "224.0.0.1",
                         "100.64.0.1", "192.0.2.1", "::1", "fe80::1%3", "fd00::1", "ff0e::1",
                         "::ffff:127.0.0.1", "2002:7f00:1::", "64:ff9b::7f00:1", "inválido"):
            with self.subTest(ip=inseguro):
                self.dns.return_value = [IP, inseguro]
                r = self.resolver()
                self.assertEqual((r["codigo"], r["requisicoes_tentadas"]), ("dns_inseguro", 0))
        for valores in ([], [IP]*17):
            self.dns.return_value = valores
            self.assertEqual(self.resolver()["codigo"], "dns_indisponivel")
        self.http.assert_not_called()

    def test_rebinding_entre_saltos_nao_atinge_segundo_ip(self):
        self.dns.side_effect = [[IP], ["127.0.0.1"]]
        r = self.resolver(redirect("/B"))
        self.assertEqual((r["codigo"], r["requisicoes_tentadas"]), ("dns_inseguro", 1))
        self.http.assert_called_once()
        self.assertEqual(self.http.call_args.args[2], ipaddress.ip_address(IP))

    def test_status_sem_retry_fallback_ou_exposicao(self):
        for status, codigo in ((403, "acesso_negado"), (429, "limite_de_requisicoes"),
                              (405, "metodo_nao_permitido"), (200, "destino_incompleto")):
            r = self.resolver(f"HTTP/1.1 {status} Texto\r\nSet-Cookie: ficticio\r\n\r\n".encode())
            self.assertEqual((r["http"], r["codigo"], r["requisicoes_tentadas"]), (status, codigo, 1))
            self.assertNotIn("ficticio", repr(r))

    def test_allow_sanitizado_sem_usar_location_ou_mudar_de_metodo(self):
        resposta = (b"HTTP/1.1 405 Nao permitido\r\nAllow: GET, GET, ficticio\r\n"
                    b"aLLoW: OPTIONS,\tHEAD, get\r\nLocation: /Outro\r\n\r\n")
        r = self.resolver(resposta)
        self.assertEqual(r["codigo"], "metodo_nao_permitido")
        self.assertEqual(r["metodos_permitidos"], ["GET", "HEAD", "OPTIONS"])
        self.assertEqual(r["redirecionamentos"], 0)
        self.http.assert_called_once()
        self.dns.assert_called_once()
        self.assertNotIn("ficticio", repr(r))
        self.assertNotIn("Outro", repr(r))
        self.assertEqual(self.resolver(b"HTTP/1.1 405\r\n\r\n")["metodos_permitidos"], [])

    def test_allow_reflete_somente_a_resposta_atual(self):
        r = self.resolver(b"HTTP/1.1 302\r\nAllow: GET\r\nLocation: /B\r\n\r\n",
                          b"HTTP/1.1 403\r\n\r\n")
        self.assertEqual(r["metodos_permitidos"], [])
        self.assertEqual(r["http"], 403)

    def test_headers_e_respostas_invalidas(self):
        for bloco in (b"", b"HTTP/2 302\r\n\r\n", b"HTTP/1.1 302\r\n Inv: x\r\n\r\n",
                      b"HTTP/1.1 302\r\nLocation: /A\r\nLOCATION: /B\r\n\r\n",
                      b"HTTP/1.1 302\r\nX: abc\x00\r\n\r\n", b"HTTP/1.1 302\r\n\r\n",
                      b"HTTP/1.1 302\r\nX: " + b"a"*17000 + b"\r\n\r\n",
                      b"HTTP/1.1 302\r\n" + b"X: 1\r\n"*33 + b"\r\n",
                      redirect("/" + "a"*4096)):
            r = self.resolver(bloco)
            self.assertEqual((r["estado"], r["requisicoes_tentadas"]), ("PENDENTE", 1))

    def test_prazo_global_inclui_dns_e_hops(self):
        def dns(host, restante):
            self.agora += 6
            return [IP]
        self.dns.side_effect = dns
        r = self.resolver(redirect("/B"))
        self.assertEqual((r["codigo"], r["requisicoes_tentadas"]), ("prazo_esgotado", 1))
        self.dns.side_effect = TimeoutError("privado")
        self.assertEqual(self.resolver()["requisicoes_tentadas"], 0)
        self.dns.side_effect = None
        for erro, codigo in ((TimeoutError("privado"), "prazo_esgotado"),
                             (ssl.SSLError("privado"), "tls_nao_confirmado"),
                             (OSError("privado"), "falha_de_transporte")):
            r = self.resolver(erro)
            self.assertEqual(r["codigo"], codigo)
            self.assertNotIn("privado", repr(r))

    def test_dns_do_sistema_simulado_expira_sem_abrir_conexao(self):
        liberar = threading.Event()
        finalizou = threading.Event()

        def lento(*args, **kwargs):
            liberar.wait(2)
            finalizou.set()
            return []

        with patch.object(self.m.socket, "getaddrinfo", side_effect=lento) as consulta:
            try:
                with self.assertRaises(TimeoutError):
                    self.m.dns_sistema("meli.la", lambda: 0.01)
                with self.assertRaisesRegex(self.m._Falha, "dns_ocupado"):
                    self.m.dns_sistema("meli.la", lambda: 1)
            finally:
                liberar.set()
                self.assertTrue(finalizou.wait(2))
        self.assertEqual(consulta.call_args.args, ("meli.la.", 443))
        self.http.assert_not_called()

    def _simular_tls(self, recebido):
        tcp, tls = MagicMock(), MagicMock()
        for canal in (tcp, tls):
            canal.__enter__.return_value = canal
            canal.getpeername.return_value = (IP, 443)
        tls.recv.side_effect = recebido
        self.enterContext(patch.object(self.m.socket, "socket", return_value=tcp))
        self.enterContext(patch.object(self.m.ssl.SSLContext, "load_default_certs", autospec=True))
        handshake = self.enterContext(patch.object(self.m.ssl.SSLContext, "wrap_socket",
                                                   autospec=True, return_value=tls))
        return tcp, tls, handshake

    def test_conexao_fixa_tls_host_e_head_sem_credenciais(self):
        tcp, tls, handshake = self._simular_tls([redirect(CATALOGO)])
        with patch.object(self.m.socket, "getaddrinfo", side_effect=AssertionError) as nova_busca:
            r = self.resolver(transporte=self.m.head_ip_fixo)
        self.assertEqual(r["estado"], "DESTINO_IDENTIFICADO")
        tcp.connect.assert_called_once_with((IP, 443))
        nova_busca.assert_not_called()
        contexto, _ = handshake.call_args.args
        self.assertTrue(contexto.check_hostname)
        self.assertEqual(contexto.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(handshake.call_args.kwargs, {"server_hostname": "meli.la"})
        tls.sendall.assert_called_once_with(b"HEAD /Exemplo HTTP/1.1\r\nHost: meli.la\r\nConnection: close\r\n\r\n")
        tls.__exit__.assert_called_once()
        tcp.__exit__.assert_called_once()

    def test_par_incorreto_antes_e_depois_de_tls(self):
        tcp, tls, _ = self._simular_tls([])
        for canal in (tcp, tls):
            tcp.reset_mock()
            tcp.getpeername.return_value = (IP, 443)
            canal.getpeername.return_value = ("127.0.0.1", 443)
            r = self.resolver(transporte=self.m.head_ip_fixo)
            self.assertEqual(r["codigo"], "ip_do_par_divergente")
            tls.sendall.assert_not_called()
            tcp.__exit__.assert_called_once()

    def test_limite_na_leitura_e_fechamento_em_resposta_incompleta(self):
        tcp, tls, _ = self._simular_tls([])
        for recebido, codigo in (([b"x"*1024]*16, "headers_excessivos"), ([b""], "resposta_invalida"),
                                 ([redirect(CATALOGO) + b"imagem"], "corpo_inesperado")):
            tcp.reset_mock()
            tls.reset_mock()
            tls.recv.side_effect = recebido
            r = self.resolver(transporte=self.m.head_ip_fixo)
            self.assertEqual(r["codigo"], codigo)
            tls.__exit__.assert_called_once()
            tcp.__exit__.assert_called_once()

    def test_certificado_recusado_bloqueia_envio_do_head(self):
        tcp, tls, handshake = self._simular_tls([])
        handshake.side_effect = ssl.SSLCertVerificationError("ficticio")
        r = self.resolver(transporte=self.m.head_ip_fixo)
        self.assertEqual(r["codigo"], "tls_nao_confirmado")
        self.assertNotIn("ficticio", repr(r))
        tls.sendall.assert_not_called()
        tcp.__exit__.assert_called_once()

    def test_get_explicito_fecha_no_header_e_descarta_corpo_do_mesmo_bloco(self):
        headers = redirect(CATALOGO)
        corpo = b"<html>ficticio</html>\r\n\r\nLocation: /Falso\r\n"
        tcp, tls, handshake = self._simular_tls([headers[:-1], headers[-1:] + corpo])
        with patch.object(self.m.socket, "getaddrinfo", side_effect=AssertionError) as nova_busca:
            r = self.resolver(transporte=self.m.get_ip_fixo)
        self.assertEqual((r["estado"], r["url_para_adaptador"]), ("DESTINO_IDENTIFICADO", CATALOGO))
        self.assertEqual(r["requisicoes_tentadas"], 1)
        self.assertEqual(tls.recv.call_count, 2)
        tls.recv.assert_called_with(1024)
        tls.sendall.assert_called_once_with(b"GET /Exemplo HTTP/1.1\r\nHost: meli.la\r\nConnection: close\r\n\r\n")
        tcp.connect.assert_called_once_with((IP, 443))
        nova_busca.assert_not_called()
        contexto, _ = handshake.call_args.args
        self.assertTrue(contexto.check_hostname)
        self.assertEqual(contexto.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(handshake.call_args.kwargs, {"server_hostname": "meli.la"})
        tls.__exit__.assert_called_once()
        self.assertNotIn("ficticio", repr(r))
        for campo in ("comercial_verificado", "comissao_comprovada", "publicacao_autorizada"):
            self.assertIs(r[campo], False)

    def test_get_interrompe_erros_http_com_corpo_sem_outro_salto(self):
        tcp, tls, _ = self._simular_tls([])
        for status, codigo in ((403, "acesso_negado"), (405, "metodo_nao_permitido"),
                              (429, "limite_de_requisicoes"), (500, "http_inesperado")):
            self.dns.reset_mock()
            tcp.reset_mock()
            tls.reset_mock()
            tls.recv.side_effect = [f"HTTP/1.1 {status}\r\nLocation: /Outro\r\n\r\nficticio".encode()]
            r = self.resolver(transporte=self.m.get_ip_fixo)
            self.assertEqual((r["http"], r["codigo"], r["redirecionamentos"]), (status, codigo, 0))
            self.dns.assert_called_once()
            tcp.connect.assert_called_once()
            tls.recv.assert_called_once()
            tls.__exit__.assert_called_once()

    def test_get_preserva_limite_de_headers(self):
        _, tls, _ = self._simular_tls([b"x" * 1024] * 16)
        r = self.resolver(transporte=self.m.get_ip_fixo)
        self.assertEqual(r["codigo"], "headers_excessivos")
        self.assertEqual(tls.recv.call_count, 16)
        tls.__exit__.assert_called_once()

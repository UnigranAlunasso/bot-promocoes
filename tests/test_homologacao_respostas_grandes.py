"""Corpos fictícios em streaming; nenhuma credencial, rede ou persistência real."""
import gzip
import importlib
import json
import unittest
from unittest.mock import patch
import zlib

import httpx
import test_homologacao_coleta as fixtures


class HomologacaoRespostasGrandesTest(unittest.TestCase):
    TETO_OFERTAS = 256 * 1024

    def setUp(self):
        self.f = fixtures.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.perfil = importlib.import_module("perfil_coleta")
        self.fechado = False
        self.entregues = 0
        self.ao_ler = None
        self.falha = None
        self.ofertas = [dict(self.f.ofertas[i % 6], item_id=f"MLB{1000+i}",
                             detalhe_fixture="x" * 500) for i in range(120)]
        self.dados = {"results": self.ofertas}

    def preparar(self, *, dados=None, bruto=None, gzip_=False, codificacao=None,
                 headers=None, caminho="/products/MLB100/items", tamanho_trecho=4096):
        if bruto is None:
            bruto = json.dumps(self.dados if dados is None else dados).encode()
        self.descompactado = bruto
        if gzip_:
            bruto = gzip.compress(bruto)
            codificacao = "gzip"
        self.bruto = bruto
        teste = self

        class Corpo(httpx.SyncByteStream):
            def __iter__(self):
                for i in range(0, len(bruto), tamanho_trecho):
                    if teste.ao_ler:
                        teste.ao_ler()
                    if teste.falha:
                        raise teste.falha
                    trecho = bruto[i:i+tamanho_trecho]
                    teste.entregues += len(trecho)
                    yield trecho

            def close(self):
                teste.fechado = True

        original = self.f.responder
        def responder(pedido):
            if pedido.url.path != caminho:
                return original(pedido)
            self.f.chamadas.append(pedido)
            self.assertEqual(pedido.method, "GET")
            self.assertEqual(pedido.url.host, "api.mercadolibre.com")
            self.assertEqual(pedido.url.query, b"")
            cabecalhos = {"Content-Type": "application/json", **(headers or {})}
            if codificacao:
                cabecalhos["Content-Encoding"] = codificacao
            return httpx.Response(200, headers=cabecalhos, stream=Corpo(), request=pedido)
        self.f.transporte = httpx.MockTransport(responder)

    def executar(self):
        resultado = self.f.executar()
        self.assertFalse(resultado["persistencia"])
        self.assertFalse(resultado["publicacao"])
        self.assertFalse(resultado["ia"])
        self.assertEqual(resultado["limites"]["requisicoes"], 12)
        self.assertEqual(resultado["limites"]["segundos"], 60)
        self.assertEqual(resultado["limites"]["ofertas"], 3)
        self.assertTrue(self.fechado, "Fechar stream também nas falhas")
        self.assertNotIn(fixtures.TOKEN, json.dumps(resultado))
        return resultado

    def interrompido(self, motivo, *, etapa="consulta_ofertas", requisicoes=5):
        resultado = self.executar()
        self.assertFalse(resultado["sucesso"])
        self.assertEqual(resultado["motivo"], motivo)
        self.assertEqual(resultado["etapa"], etapa)
        self.assertEqual(resultado["http_status"], 200)
        self.assertEqual(resultado["requisicoes"], requisicoes)
        self.assertEqual(len(self.f.chamadas), requisicoes)
        self.assertEqual(resultado["ofertas"], [])
        self.assertEqual(resultado["ofertas_examinadas"], 0)
        return resultado

    def test_catalogo_legitimo_acima_de_64_kib_processa_so_tres_ofertas(self):
        self.preparar()
        self.assertGreater(len(self.bruto), 65536)
        self.assertLess(len(self.bruto), self.TETO_OFERTAS)
        catalogo = importlib.import_module("ofertas_catalogo")
        with patch.object(catalogo, "filtrar_ofertas_catalogo", wraps=catalogo.filtrar_ofertas_catalogo) as filtrar:
            resultado = self.executar()
        self.assertEqual(filtrar.call_count, 1)
        self.assertEqual(len(filtrar.call_args.args[0]), 3)
        self.assertTrue(resultado["sucesso"], resultado)
        self.assertEqual(resultado["ofertas_examinadas"], 3)
        self.assertEqual(len(resultado["ofertas"]), 3)
        self.assertEqual([o["item_id"] for o in resultado["ofertas"]], ["MLB1000", "MLB1001", "MLB1002"])
        self.assertEqual(resultado["requisicoes"], 5)

    def test_catalogo_gzip_legitimo_maior_que_64_kib_e_aceito(self):
        self.preparar(gzip_=True)
        self.assertGreater(len(self.descompactado), 65536)
        resultado = self.executar()
        self.assertTrue(resultado["sucesso"], resultado)
        self.assertEqual(resultado["ofertas_examinadas"], 3)
        self.assertEqual(resultado["requisicoes"], 5)

    def test_teto_exato_de_256_kib_e_aceito(self):
        base = {"results": self.ofertas[:3], "extra": ""}
        base["extra"] = "x" * (self.TETO_OFERTAS - len(json.dumps(base).encode()))
        self.preparar(dados=base)
        self.assertEqual(len(self.bruto), self.TETO_OFERTAS)
        self.assertTrue(self.executar()["sucesso"])

    def test_um_byte_acima_do_teto_e_rejeitado(self):
        base = {"results": self.ofertas[:3], "extra": ""}
        base["extra"] = "x" * (self.TETO_OFERTAS + 1 - len(json.dumps(base).encode()))
        self.preparar(dados=base)
        self.interrompido("resposta_muito_grande")

    def test_outros_endpoints_continuam_limitados_a_64_kib(self):
        self.preparar(dados={"id": "MLB100", "name": "Fone ficticio", "extra": "x" * 70000},
                      caminho="/products/MLB100")
        self.interrompido("resposta_muito_grande", etapa="consulta_produto", requisicoes=4)

    def test_resposta_enorme_interrompe_sem_consumir_stream_inteiro(self):
        self.preparar(dados={"results": self.ofertas[:3], "extra": "x" * 2_000_000})
        self.interrompido("resposta_muito_grande")
        self.assertLessEqual(self.entregues, self.TETO_OFERTAS + 4096)
        self.assertLess(self.entregues, len(self.bruto))

    def test_gzip_expansivo_limita_alocacao_do_decoder(self):
        self.preparar(dados={"results": self.ofertas[:3], "extra": "x" * 4_000_000}, gzip_=True)
        criar = zlib.decompressobj
        limites = []
        teste = self
        class Decoder:
            def __init__(self, *args):
                self.original = criar(*args)
            def decompress(self, dados, max_length=0):
                limites.append(max_length)
                teste.assertGreater(max_length, 0)
                teste.assertLessEqual(max_length, teste.TETO_OFERTAS + 1)
                return self.original.decompress(dados, max_length)
            def __getattr__(self, nome):
                return getattr(self.original, nome)
        with patch.object(zlib, "decompressobj", side_effect=Decoder):
            self.interrompido("resposta_muito_grande")
        self.assertTrue(limites, "Exercitar o decoder, sem rejeição por outro motivo")

    def test_gzip_truncado_nao_aceita_prefixo_json_valido(self):
        self.preparar(bruto=gzip.compress(json.dumps(self.dados).encode())[:-8], codificacao="gzip")
        self.interrompido("resposta_comprimida_invalida")

    def test_gzip_crc_corrompido_e_rejeitado(self):
        dados = bytearray(gzip.compress(json.dumps(self.dados).encode()))
        dados[-8] ^= 1
        self.preparar(bruto=bytes(dados), codificacao="gzip")
        self.interrompido("resposta_comprimida_invalida")

    def test_gzip_com_dados_adicionais_e_rejeitado(self):
        self.preparar(bruto=gzip.compress(json.dumps(self.dados).encode()) + b"extra", codificacao="gzip")
        self.interrompido("resposta_comprimida_invalida")

    def test_gzip_com_metadados_excessivos_limita_bytes_recebidos(self):
        dados = bytearray(gzip.compress(json.dumps(self.dados).encode()))
        dados[3] |= 8
        dados[10:10] = b"f" * (self.TETO_OFERTAS + 8192) + b"\x00"
        self.preparar(bruto=bytes(dados), codificacao="gzip")
        self.interrompido("resposta_muito_grande")
        self.assertLess(self.entregues, len(self.bruto))

    def test_codificacao_desconhecida_e_bloqueada(self):
        self.preparar(codificacao="desconhecida")
        self.interrompido("codificacao_resposta_nao_suportada")

    def test_json_malformado_grande_e_rejeitado_pelo_parser(self):
        self.preparar(bruto=json.dumps(self.dados).encode()[:-1])
        self.interrompido("json_invalido")

    def test_content_length_maior_que_corpo_detecta_truncamento(self):
        bruto = json.dumps(self.dados).encode()
        self.preparar(bruto=bruto, headers={"Content-Length": str(len(bruto) + 17)})
        self.interrompido("resposta_truncada")

    def test_content_length_gzip_compara_tamanho_recebido(self):
        bruto = gzip.compress(json.dumps(self.dados).encode())
        self.preparar(bruto=bruto, codificacao="gzip", headers={"Content-Length": str(len(bruto))})
        self.assertTrue(self.executar()["sucesso"])

    def test_content_length_exagerado_interrompe_antes_de_ler_corpo(self):
        self.preparar(headers={"Content-Length": str(self.TETO_OFERTAS * 10)})
        self.interrompido("resposta_muito_grande")
        self.assertEqual(self.entregues, 0)

    def test_paging_nao_provoca_paginacao_ou_gets_adicionais(self):
        self.preparar(dados=dict(self.dados, paging={"total": 1000, "offset": 0, "limit": 120}))
        resultado = self.executar()
        self.assertTrue(resultado["sucesso"], resultado)
        self.assertEqual(resultado["requisicoes"], 5)
        self.assertEqual(resultado["ofertas_examinadas"], 3)
        self.assertTrue(all(not p.url.query for p in self.f.chamadas if p.url.path.endswith("/items")))

    def test_timeout_de_leitura_interrompe_sem_retry(self):
        self.preparar()
        self.falha = httpx.ReadTimeout("texto ficticio " + fixtures.TOKEN)
        self.interrompido("timeout")

    def test_prazo_global_inclui_stream_de_ofertas(self):
        self.preparar()
        self.ao_ler = lambda: setattr(self.f, "tempo", self.f.tempo + 61)
        self.interrompido("prazo_global_excedido")


if __name__ == "__main__":
    unittest.main()

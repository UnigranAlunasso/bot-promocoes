"""Restrições de terceiros: somente HTTP simulado e barreira operacional ativa."""
import copy
import importlib
import json
import unittest
from unittest.mock import patch

import httpx
import test_evidencias_coleta as fixtures


class AcessoAnunciosTest(unittest.TestCase):
    def setUp(self):
        # Instala a barreira externa antes de importar qualquer módulo do bot.
        self.e = fixtures.EvidenciasColetaTest()
        self.e.setUp()
        self.addCleanup(self.e.doCleanups)
        self.f = self.e.f
        self.caminho_negado = "/items/MLB500"
        self.corpo_erro = {"status": 403, "error": "access_denied"}

        def negar(pedido):
            if pedido.url.path == self.caminho_negado:
                return httpx.Response(403, json=self.corpo_erro, request=pedido)
        self.e.alterar_http = negar

    def motivos(self, oferta):
        return {m["codigo"] for m in oferta["triagem_comercial"]["motivos"]}

    def conferir_pendencia(self, oferta):
        t = oferta["triagem_comercial"]
        self.assertEqual(t["estado"], "PENDENTE_VERIFICACAO", t)
        self.assertFalse(t["pode_solicitar_aprovacao"])
        self.assertFalse(t["aprovacao_humana"])
        self.assertFalse(t["publicacao_autorizada"])
        self.assertIsNone(t["desconto_historico_percentual"])

    def test_403_anuncio_preserva_ofertas_e_diagnostico_sem_verificar(self):
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite proibido")) as conectar:
            r = self.e.executar()
        conectar.assert_not_called()
        self.assertEqual((r["motivo"], r["http_status"], r["erro_provedor"]),
                         ("http_403", 403, "access_denied"))
        self.assertEqual((r["etapa"], r["endpoint"]), ("consulta_anuncio", "/items/MLB500"))
        self.assertEqual(r["requisicoes"], 6)
        self.assertEqual(len(self.f.chamadas), 6)
        self.assertEqual(len(r["ofertas"]), 3)
        for o in r["ofertas"]:
            self.conferir_pendencia(o)
            self.assertEqual(o["validacao_comercial"], "NAO_VERIFICADA")
        prova = r["ofertas"][0]["evidencias_comerciais"]["item"]
        self.assertIs(prova["verificado"], False)
        self.assertEqual(prova["dados"], {})
        self.assertEqual(prova["fonte"], "items")
        self.assertEqual(prova["diagnostico"], {"motivo": "http_403", "http_status": 403,
            "etapa": "consulta_anuncio", "endpoint": "/items/MLB500", "erro_provedor": "access_denied"})

    def test_403_nao_consulta_vendedor_outros_itens_ou_bulk(self):
        self.e.executar()
        self.assertEqual([p.url.path for p in self.f.chamadas[5:]], ["/items/MLB500"])
        self.assertTrue(all(p.method == "GET" for p in self.f.chamadas))

    def test_erro_capturado_nao_permite_nova_requisicao_no_mesmo_perfil(self):
        perfil = importlib.import_module("perfil_coleta")
        original = perfil.PerfilColeta.coletar_evidencias
        observado = {}
        def capturar(p):
            try:
                original(p)
            except perfil.InterromperColeta:
                observado["antes"] = (p.requisicoes, p.etapa, p.endpoint, p.http_status, p.erro_provedor)
                try:
                    p.request("GET", "https://api.mercadolibre.com/products/MLB100")
                except perfil.InterromperColeta as exc:
                    observado["motivo"] = str(exc)
                observado["depois"] = (p.requisicoes, p.etapa, p.endpoint, p.http_status, p.erro_provedor)
                raise
        with patch.object(perfil.PerfilColeta, "coletar_evidencias", capturar):
            r = self.e.executar()
        self.assertEqual(observado.get("motivo"), "http_403")
        self.assertEqual(observado["antes"], observado["depois"])
        self.assertEqual((r["requisicoes"], len(self.f.chamadas)), (6, 6))

    def test_segunda_chamada_do_adaptador_nao_repete_403_nem_apaga_dados(self):
        perfil = importlib.import_module("perfil_coleta")
        original = perfil.PerfilColeta.coletar_evidencias
        observado = {}
        def capturar(p):
            try:
                original(p)
            except perfil.InterromperColeta:
                observado["antes"] = copy.deepcopy(p.ofertas)
                try:
                    original(p)
                except perfil.InterromperColeta as exc:
                    observado["motivo"] = str(exc)
                observado["depois"] = copy.deepcopy(p.ofertas)
                raise
        with patch.object(perfil.PerfilColeta, "coletar_evidencias", capturar):
            r = self.e.executar()
        self.assertEqual(observado.get("motivo"), "http_403")
        self.assertEqual(observado["antes"], observado["depois"])
        self.assertEqual((r["requisicoes"], len(self.f.chamadas)), (6, 6))

    def test_403_vendedor_preserva_item_recebido_sem_verificar_vendedor(self):
        self.caminho_negado = "/users/100"
        r = self.e.executar()
        self.assertEqual((r["etapa"], r["requisicoes"]), ("consulta_vendedor", 7))
        o = r["ofertas"][0]
        self.conferir_pendencia(o)
        self.assertIn("vendedor_nao_verificado", self.motivos(o))
        self.assertTrue(o["evidencias_comerciais"]["item"]["verificado"])
        self.assertEqual(o["evidencias_comerciais"]["item"]["dados"]["id"], "MLB500")
        prova = o["evidencias_comerciais"]["vendedor"]
        self.assertIs(prova["verificado"], False)
        self.assertEqual((prova["fonte"], prova["dados"]), ("users", {}))
        self.assertEqual(prova["diagnostico"]["endpoint"], "/users/100")
        self.assertEqual(len(self.f.chamadas), 7)

    def test_403_posterior_preserva_evidencias_anteriores_sem_novas_consultas(self):
        self.caminho_negado = "/items/MLB501"
        r = self.e.executar()
        self.assertEqual((r["motivo"], r["requisicoes"], len(self.f.chamadas)), ("http_403", 8, 8))
        anterior = r["ofertas"][0]
        self.assertTrue(anterior["evidencias_comerciais"]["item"]["verificado"])
        self.assertTrue(anterior["evidencias_comerciais"]["vendedor"]["verificado"])
        self.assertEqual(anterior["preco"], 100.0)
        for o in r["ofertas"]:
            self.conferir_pendencia(o)
        self.assertNotIn("evidencias_comerciais", r["ofertas"][2])

    def test_corpo_sensivel_do_403_nao_e_copiado_para_evidencias(self):
        segredo = "dado-totalmente-ficticio-nao-exibir"
        self.corpo_erro = {"status": 403, "error": "access_denied", "message": segredo,
                           "url": "https://exemplo.invalid/?credencial=" + segredo,
                           "access_token": segredo}
        r = self.e.executar()
        self.assertNotIn(segredo, json.dumps(r))
        self.assertEqual(r["erro_provedor"], "access_denied")
        self.assertEqual(set(r["ofertas"][0]["evidencias_comerciais"]["item"]["diagnostico"]),
                         {"motivo", "http_status", "etapa", "endpoint", "erro_provedor"})

    def test_corpo_403_desconhecido_permanece_generico_e_pendente(self):
        self.e.alterar_http = lambda p: httpx.Response(403, content=b"erro-privado-ficticio", request=p)
        r = self.e.executar()
        self.assertEqual((r["motivo"], r["erro_provedor"]), ("http_403", "nao_classificado"))
        prova = r["ofertas"][0]["evidencias_comerciais"]["item"]
        self.assertEqual(prova["diagnostico"]["erro_provedor"], "nao_classificado")
        self.assertNotIn("erro-privado-ficticio", json.dumps(r))
        self.conferir_pendencia(r["ofertas"][0])

    def test_indicios_catalogo_nao_substituem_detalhes_negados(self):
        self.f.ofertas[0].update(status="active", available_quantity=100, original_price=200.0,
                                 official_store_id=1, aprovacao_humana=True, publicacao_autorizada=True)
        r = self.e.executar()
        o = r["ofertas"][0]
        self.assertEqual(o["disponibilidade"]["quantidade_informada"], 100)
        self.assertEqual(o["disponibilidade"]["verificacao"], "NAO_VERIFICADA")
        self.assertEqual(o["variacao"]["verificacao"], "NAO_VERIFICADA")
        self.conferir_pendencia(o)
        self.assertTrue({"item_nao_verificado", "estoque_nao_verificado", "vendedor_nao_verificado",
                         "variacao_nao_verificada", "historico_insuficiente"}.issubset(self.motivos(o)))

    def test_estoque_privado_ausente_em_200_nao_e_zero_nem_herdado_do_catalogo(self):
        self.caminho_negado = None
        self.f.ofertas[0].update(status="active", available_quantity=100)
        del self.e.itens["MLB500"]["available_quantity"]
        r = self.e.executar()
        self.assertTrue(r["sucesso"], r)
        o = r["ofertas"][0]
        self.assertNotIn("available_quantity", o["evidencias_comerciais"]["item"]["dados"])
        self.conferir_pendencia(o)
        self.assertIn("estoque_nao_verificado", self.motivos(o))
        self.assertNotIn("detalhes_incompativeis", self.motivos(o))

    def test_bulk_permanece_bloqueado_sem_ser_alternativa_automatica(self):
        perfil = importlib.import_module("perfil_coleta")
        with perfil.PerfilColeta("fone de ouvido", "token-exclusivamente-ficticio",
                                 transporte=self.f.transporte, verificar_evidencias=True) as p:
            with self.assertRaises(perfil.ViolacaoColeta):
                p.request("GET", "https://api.mercadolibre.com/items/bulk?ids=MLB500")
        self.assertEqual(self.f.chamadas, [])

    def test_limites_originais_preservados_apos_403(self):
        r = self.e.executar()
        self.assertEqual(r["limites"], {"requisicoes": 12, "segundos": 60,
            "categorias": 1, "produtos": 1, "ofertas": 3})
        self.assertLessEqual(r["duracao_segundos"], 60)
        self.assertFalse(r["persistencia"])
        self.assertFalse(r["publicacao"])
        self.assertFalse(r["ia"])


if __name__ == "__main__":
    unittest.main()

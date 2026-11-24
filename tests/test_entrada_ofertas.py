"""Contratos do adaptador e da fila em memória com entradas exclusivamente fictícias."""

import importlib
from pathlib import Path
import sys
import tempfile
import unittest

from suporte_publicacao_isolada import instalar_barreira


class EntradaOfertasTest(unittest.TestCase):
    def setUp(self):
        pasta = self.enterContext(tempfile.TemporaryDirectory())
        self.addCleanup(instalar_barreira(Path(pasta)).close)
        app = str(Path(__file__).resolve().parent.parent / "app")
        sys.path.insert(0, app)
        self.addCleanup(sys.path.remove, app)
        self.adaptar = importlib.import_module("entrada_ofertas").adaptar_oferta_externa
        self.revisao = importlib.import_module("revisao_manual")
        self.catalogo = "https://www.mercadolivre.com.br/p/MLB100"
        self.exemplo = dict(nome="Fone fictício", preco=120.5, moeda="BRL",
                            url=self.catalogo + "?wid=MLB200", origem="manual",
                            observado_em="2026-11-18T10:00:00-04:00")

    def adaptar_url(self, url, **extras):
        return self.adaptar(dict(self.exemplo, url=url, **extras))

    def test_catalogo_com_tracking_e_filtros_codificados(self):
        resultado = self.adaptar_url(self.catalogo + "?wid=MLB-200"
            "&pdp_filters=item_id%253AMLB200%257Cseller_id%253A300"
            "&utm_source=REMOVER#item_id=MLB200&tracking_id=REMOVER")
        self.assertEqual(resultado["codigo"], "apta_para_revisao")
        seletores = resultado["seletores_url"]
        self.assertEqual(seletores["caminho"], {"product_id": "MLB100"})
        self.assertEqual(seletores["query"], {"item_id": "MLB200", "seller_id": 300})
        self.assertEqual(seletores["fragmento"], {"item_id": "MLB200"})
        self.assertEqual(seletores["filtros_query"], seletores["query"])
        self.assertNotIn("REMOVER", repr(resultado))
        self.assertEqual(resultado["origem"], {"tipo": "DECLARACAO_EXTERNA", "fonte": "manual"})
        oferta, = resultado["lote_revisao"]["ofertas"]
        self.assertIsNone(oferta["vendedor"])
        self.assertEqual(oferta["variacao"], {"id": None})
        self.assertEqual(oferta["observado_em"], "2026-11-18T14:00:00+00:00")
        self.assertEqual(oferta["url"], self.catalogo + "?wid=MLB200&pdp_filters=item_id%3AMLB200")
        self.assertNotIn("origem", oferta)

    def test_user_product_pendente_com_identidades_distintas(self):
        resultado = self.adaptar_url("https://www.mercadolivre.com.br/up/MLBU100?wid=MLB200",
                                     product_id="MLB300")
        self.assertEqual(resultado["codigo"], "user_product_nao_representavel")
        self.assertEqual(resultado["estado"], self.revisao.PENDENTE)
        self.assertEqual(resultado["identidades"], dict(user_product_id="MLBU100", item_id="MLB200",
                                                        product_id="MLB300"))
        self.assertIsNone(resultado["lote_revisao"])

    def test_fragmento_isolado_preserva_declaracao_sem_gerar_query(self):
        resultado = self.adaptar_url(self.catalogo + "#pdp_filters=item_id%3AMLB200%7Cseller_id%3A300")
        self.assertEqual(resultado["identidades"], dict(product_id="MLB100", item_id="MLB200", seller_id=300))
        self.assertEqual(resultado["seletores_url"]["query"], {})
        self.assertEqual(resultado["seletores_url"]["filtros_fragmento"], dict(item_id="MLB200", seller_id=300))
        self.assertEqual(resultado["codigo"], "identidade_nao_representavel_na_fila")
        self.assertIsNone(resultado["lote_revisao"])

    def test_identidades_contraditorias_impedem_projecao(self):
        for sufixo, extras in (
            ("?wid=MLB200#item_id=MLB201", {}),
            ("?wid=MLB200&pdp_filters=item_id:MLB201", {}),
            ("?wid=MLB200&pdp_filters=seller_id:300", {"seller_id": 301}),
            ("?wid=MLB200", {"product_id": "MLB999"}),
        ):
            with self.subTest(sufixo=sufixo, extras=extras):
                resultado = self.adaptar_url(self.catalogo + sufixo, **extras)
                self.assertEqual(resultado["codigo"], "identificadores_contraditorios")
                self.assertIsNone(resultado["lote_revisao"])

    def test_urls_inseguras_malformadas_ou_com_duplicatas(self):
        for url in (
            self.catalogo.replace("https:", "http:"),
            self.catalogo.replace(".com.br", ".com.br.example.com"),
            self.catalogo.replace("www.", "www.mercadolivre.com.br@"),
            self.catalogo.replace("www.", "login."),
            self.catalogo.replace("/p/", "/%2f/p/"),
            self.catalogo.replace("/p/", "/../p/"),
            self.catalogo + "?wid=MLB200&%77ID=MLB200",
            self.catalogo + "?pdp_filters=item_id:MLB200%7Citem_id:MLB200",
            self.catalogo + "?wid=%ZZ",
            self.catalogo + "?wid=%E0",
            self.catalogo + "?wid=MLB200#code=SEGREDO_FICTICIO&state=FICTICIO",
            self.catalogo + "?access_token=SEGREDO_FICTICIO",
            self.catalogo + "?wid=MLB200#refresh%5Ftoken=SEGREDO_FICTICIO",
            self.catalogo + "?wid=MLB200&client_secret=SEGREDO_FICTICIO",
            self.catalogo + "?wid=MLB200#" + "x" * 4096,
        ):
            with self.subTest(url=url[:120]):
                resultado = self.adaptar_url(url)
                self.assertEqual(resultado["estado"], "REJEITADA")
                self.assertIsNone(resultado["lote_revisao"])
                self.assertNotIn("SEGREDO_FICTICIO", repr(resultado))

    def test_parametros_desconhecidos_e_anuncio_direto_permanecem_pendentes(self):
        r = self.adaptar_url(self.catalogo + "?wid=MLB200&product_trigger_id=MLB300")
        self.assertEqual(r["codigo"], "parametro_url_nao_suportado")
        self.assertIsNone(r["lote_revisao"])
        r = self.adaptar_url("https://produto.mercadolivre.com.br/MLB-200-fone", product_id="MLB100")
        self.assertEqual(r["identidades"], dict(product_id="MLB100", item_id="MLB200"))
        self.assertIsNone(r["lote_revisao"])

    def test_rejeita_campos_invalidos_ou_ausentes(self):
        for extras in (dict(preco=False), dict(preco=float("inf")), dict(preco=-1), dict(preco="100"),
                       dict(moeda="USD"), dict(observado_em="2026-11-18T10:00:00"),
                       dict(variation_id=True), dict(product_id="MLBU100"), dict(cookie="FICTICIO"),
                       dict(origem=""), dict(nome=""), dict(nome="Bearer SEGREDO_FICTICIO")):
            with self.subTest(extras=extras):
                self.assertEqual(self.adaptar(dict(self.exemplo, **extras))["estado"], "REJEITADA")
        for campo in self.exemplo:
            entrada = {k: v for k, v in self.exemplo.items() if k != campo}
            self.assertEqual(self.adaptar(entrada)["codigo"], "dados_obrigatorios_ausentes")

    def test_fila_reutiliza_deduplicacao_sem_promover_a_oferta(self):
        resultado = self.adaptar(dict(self.exemplo, seller_id=300, variation_id=400))
        fila = self.revisao.FilaRevisao()
        ids = fila.adicionar_coleta(resultado["lote_revisao"])
        replay = fila.adicionar_coleta(resultado["lote_revisao"], com_contagem=True)
        self.assertEqual(replay["ids"], ids)
        self.assertEqual(replay["fichas"]["deduplicadas"], 1)
        ficha = fila.ficha(ids[0])
        self.assertEqual(ficha["estado"], self.revisao.PENDENTE)
        self.assertEqual(ficha["grau_verificacao"], "OBSERVADO")
        self.assertEqual(ficha["oferta"]["vendedor"], 300)
        self.assertEqual(ficha["oferta"]["variation_id"], 400)
        self.assertNotIn("origem", ficha["oferta"])
        for campo in ("comercial_verificado", "publicacao_autorizada"):
            self.assertIs(resultado[campo], False)
            self.assertIs(ficha[campo], False)
        self.assertIs(resultado["comissao_comprovada"], False)

"""Busca somente com respostas sintéticas, barreiras antes dos imports."""
import importlib
import unittest
import test_homologacao_coleta as fixtures


class BuscaProdutosTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.nomes = {"MLB100": "Mouse sem fio genérico", "MLB101": "Mouse Logitech G305",
            "MLB102": "Mouse gamer genérico", "MLB103": "Mouse Logitech G203 Lightsync"}
        self.lista = [dict(id=k, type="PRODUCT") for k in self.nomes]
        self.f.transporte = fixtures.httpx.MockTransport(self.responder)

    def responder(self, pedido):
        caminho = pedido.url.path
        if caminho.endswith("/category/MLB123"):
            self.f.chamadas.append(pedido)
            return fixtures.httpx.Response(200, json={"content": self.lista}, request=pedido)
        if caminho.startswith("/products/") and not caminho.endswith("/items"):
            self.f.chamadas.append(pedido)
            id = caminho.rsplit("/", 1)[1]
            return fixtures.httpx.Response(200, json=dict(id=id, name=self.nomes[id]), request=pedido)
        if caminho.endswith("/items"):
            self.f.chamadas.append(pedido)
            return fixtures.httpx.Response(200, json=dict(results=self.f.ofertas), request=pedido)
        return self.f.responder(pedido)

    def executar(self, termo="mouse Logitech G203", **kwargs):
        m = importlib.import_module("homologar_coleta")
        return m.executar_homologacao(termo, fixtures.TOKEN, max_produtos=3,
            transporte=self.f.transporte, relogio=lambda: self.f.tempo, **kwargs)

    def test_reproduz_ranking_sem_titulos_esgota_tres_detalhes_sem_ofertas(self):
        r = self.executar()
        self.assertEqual(r["motivo"], "limite_produtos_atingido")
        self.assertEqual(r["produtos_examinados"], 3)
        self.assertEqual(r["requisicoes"], 6)
        self.assertEqual(r["ofertas_examinadas"], 0)
        self.assertEqual(r["busca"]["detalhes_incompativeis"], 3)
        self.assertEqual(r["busca"]["conclusao"], "orcamento_esgotado")

    def test_metadados_irrelevantes_nao_gastam_get_e_exato_chega_as_ofertas(self):
        for linha in self.lista: linha["name"] = self.nomes[linha["id"]]
        r = self.executar()
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["produtos_examinados"], 1)
        self.assertEqual(r["requisicoes"], 5)
        self.assertEqual(len(r["ofertas"]), 3)
        self.assertEqual(r["busca"]["descartados_metadados"], 3)
        self.assertEqual(r["busca"]["conclusao"], "produto_compativel")

    def test_dedup_ids_nao_gasta_orcamento_duas_vezes(self):
        self.lista = [self.lista[0]] * 4 + [self.lista[3]]
        r = self.executar("Logitech G203")
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["produtos_examinados"], 2)
        self.assertEqual(r["busca"]["duplicados"], 3)

    def test_amostra_esgotada_nao_significa_limite(self):
        self.lista = self.lista[:2]
        r = self.executar()
        self.assertIsNone(r["motivo"])
        self.assertEqual(r["estado"], "vazia")
        self.assertEqual(r["busca"]["conclusao"], "sem_correspondencia_na_amostra")

    def test_exatamente_tres_sem_candidatos_restantes_nao_e_esgotamento(self):
        self.lista = self.lista[:3]
        r = self.executar()
        self.assertIsNone(r["motivo"])
        self.assertEqual(r["produtos_examinados"], 3)
        self.assertEqual(r["busca"]["conclusao"], "sem_correspondencia_na_amostra")

    def test_modelo_e_marca_exatos_consultam_ofertas_nos_dois_termos(self):
        self.lista = [dict(id="MLB103", type="PRODUCT", name=self.nomes["MLB103"])]
        for termo in ("mouse Logitech G203", "Logitech G203"):
            with self.subTest(termo=termo):
                self.f.chamadas.clear()
                r = self.executar(termo)
                self.assertEqual(r["produtos_examinados"], 1)
                self.assertEqual(r["requisicoes"], 5)
                self.assertEqual(r["ofertas_examinadas"], 3)
                self.assertFalse(r["publicacao"])

    def test_todos_metadados_incompativeis_nao_consulta_detalhes(self):
        self.lista = [dict(type="PRODUCT", id="MLB100", name="Mouse Logitech G305")]
        r = self.executar()
        self.assertEqual(r["produtos_examinados"], 0)
        self.assertEqual(r["busca"]["conclusao"], "sem_correspondencia_na_listagem")

    def test_listagem_vazia_tem_diagnostico_sem_consumir_detalhes(self):
        self.lista = []
        r = self.executar()
        self.assertEqual(r["estado"], "vazia")
        self.assertEqual(r["busca"]["conclusao"], "sem_correspondencia_na_listagem")
        self.assertEqual(r["produtos_examinados"], 0)

    def test_marca_e_modelo_nao_sao_substrings(self):
        with self.f.perfil():
            radar = importlib.import_module("radar_mercadolivrre")
            for nome in ("Mouse OutraMarca G203", "Mouse Logitech G2030", "Mouse Logitech G203X"):
                with self.subTest(nome=nome):
                    self.assertFalse(radar.produto_combina_com_termo("mouse Logitech G203", nome))
            self.assertTrue(radar.produto_combina_com_termo("Logitech G203", "Mouse LOGITECH G203-Lightsync"))

    def test_nome_da_listagem_nao_substitui_validacao_dos_detalhes(self):
        self.lista = [dict(type="PRODUCT", id="MLB100", name="Mouse Logitech G203")]
        r = self.executar()
        self.assertEqual(r["ofertas_examinadas"], 0)
        self.assertEqual(r["busca"]["detalhes_incompativeis"], 1)

    def test_candidato_com_nome_conhecido_precede_ids_sem_metadados(self):
        self.lista[-1]["name"] = self.nomes["MLB103"]
        r = self.executar()
        self.assertEqual(r["produtos_examinados"], 1)
        self.assertIn("/products/MLB103/items", [p.url.path for p in self.f.chamadas])

    def test_resultados_validos_sao_preservados_apos_interrupcao_sem_aprovacao(self):
        self.lista = [self.lista[0]]
        self.nomes["MLB100"] = "Fone de ouvido sintético"
        with self.f.perfil() as perfil:
            radar = importlib.import_module("radar_mercadolivrre")
            r = radar.executar_radar(homologacao=perfil)
            interromper = importlib.import_module("perfil_coleta").InterromperColeta
            with self.assertRaisesRegex(interromper, "limite_requisicoes_atingido"):
                perfil.falhar("limite_requisicoes_atingido")
            parcial = perfil.resumo()
            self.assertEqual(parcial["ofertas"], r["ofertas"])
            self.assertFalse(parcial["publicacao"])
            self.assertTrue(all(o["validacao_comercial"] == "NAO_VERIFICADA" for o in parcial["ofertas"]))


if __name__ == "__main__": unittest.main()

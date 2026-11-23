"""Modalidades e ciclos: somente fixtures, rede falsa e SQLite temporário."""
from copy import deepcopy
import importlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import test_homologacao_coleta as fixtures


class ModalidadesRadarTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.chamadas = []
        self.erro = None
        self.resultados = [dict(id="MLB101", name="Mouse Logitech G305", status="active"),
            dict(id="MLB100", name="Mouse Logitech G203", status="active")]
        self.transporte = fixtures.httpx.MockTransport(self.responder)
        self.m = importlib.import_module("homologar_coleta")

    def responder(self, pedido):
        self.chamadas.append(pedido)
        p = pedido.url.path
        if self.erro is not None:
            return fixtures.httpx.Response(self.erro, json={"error": "access_denied"}, request=pedido)
        if p == "/products/search": d = dict(results=self.resultados, paging=dict(total=len(self.resultados)))
        elif p == "/categories/MLB123": d = dict(id="MLB123", path_from_root=[dict(id="MLB123")])
        elif p == "/trends/MLB/MLB123": d = [dict(keyword="Mouse Logitech G203", url="https://evil.invalid/NAO_VISITAR")]
        elif p == "/highlights/MLB/category/MLB123": d = dict(content=[dict(type="PRODUCT", id="MLB100")])
        elif p == "/products/MLB100": d = dict(id="MLB100", name="Mouse Logitech G203")
        elif p == "/products/MLB100/items": d = dict(results=self.f.ofertas)
        elif p.startswith("/users/"):
            id = int(p.rsplit("/", 1)[1])
            d = dict(id=id, status=dict(site_status="active"),
                seller_reputation=dict(level_id="5_green" if id == 101 else "4_light_green"))
        else: raise AssertionError("Endpoint fora do fixture")
        return fixtures.httpx.Response(200, json=d, request=pedido)

    def executar(self, modalidade="especifica", **kw):
        return self.m.executar_homologacao("Mouse Logitech G203", fixtures.TOKEN, modalidade=modalidade,
            categoria_id="MLB123" if modalidade == "automatico" else None, transporte=self.transporte,
            relogio=lambda: self.f.tempo, **kw)

    def test_especifica_tres_get_sem_ranking_com_modelo_exato(self):
        r = self.executar()
        self.assertTrue(r["sucesso"], r)
        self.assertEqual([p.url.path for p in self.chamadas], ["/products/search", "/products/MLB100", "/products/MLB100/items"])
        self.assertEqual(dict(self.chamadas[0].url.params), dict(site_id="MLB", status="active", q="Mouse Logitech G203", limit="10"))
        self.assertEqual(r["produtos_examinados"], 1)
        self.assertEqual(len(r["ofertas"]), 3)
        self.assertFalse(r["publicacao"])

    def test_contagem_separa_descarte_e_quarta_oferta_fora_da_amostra(self):
        self.resultados += [dict(id="MLB102", name="Mouse Logitech G203 preto", status="active")]
        self.f.ofertas = self.f.ofertas[:4]
        self.f.ofertas[0]["currency_id"] = "USD"
        self.f.ofertas[1]["price"] = -1
        self.f.ofertas[3]["seller_id"] = 0
        r = self.executar()
        produtos, ofertas = (r["contagem_coleta"][k] for k in ("produtos", "ofertas"))
        campos = ("recebidos", "examinados", "selecionados", "descartados", "fora_da_amostra", "sem_decisao")
        self.assertEqual([produtos[k] for k in campos], [3, 2, 1, 1, 1, 0])
        self.assertEqual(produtos["motivos"]["termo_incompativel"], 1)
        self.assertEqual([ofertas[k] for k in campos], [4, 3, 1, 2, 1, 0])
        self.assertEqual(ofertas["motivos"]["moeda_incompativel"], 1)
        self.assertEqual(ofertas["motivos"]["preco_invalido"], 1)
        self.assertEqual(ofertas["motivos"]["identidade_invalida"], 0)
        self.assertEqual([o["item_id"] for o in r["ofertas"]], ["MLB502"])
        self.assertNotIn("MLB", repr(r["contagem_coleta"]))
        self.assertFalse(r["publicacao"])

    def test_contagem_apos_identidade_divergente_em_detalhes(self):
        def responder(pedido):
            if pedido.url.path == "/products/MLB100":
                return fixtures.httpx.Response(200, json=dict(id="MLB999", name="Mouse Logitech G203"))
            return self.responder(pedido)
        self.transporte = fixtures.httpx.MockTransport(responder)
        r = self.executar()
        self.assertEqual(r["motivo"], "resposta_incompativel")
        contagem = r["contagem_coleta"]["produtos"]
        self.assertEqual(contagem["motivos"]["identidade_divergente"], 1)
        self.assertEqual(contagem["selecionados"], 0)
        self.assertEqual(contagem["fora_da_amostra"], 0)

    def test_automatico_tendencias_ranking_sem_visitar_urls_de_trends(self):
        r = self.executar("automatico", evidencias_publicas=False)
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["requisicoes"], 5)
        self.assertEqual(r["categorias_examinadas"], 1)
        self.assertTrue(all(p.url.host == "api.mercadolibre.com" for p in self.chamadas))
        self.assertTrue(all(o["validacao_comercial"] == "NAO_VERIFICADA" for o in r["ofertas"]))

    def test_categoria_ampla_nao_e_filtro_textual_de_modelo(self):
        r = self.m.executar_homologacao("informatica", fixtures.TOKEN, modalidade="automatico", categoria_id="MLB123",
            usar_tendencias=False, transporte=self.transporte)
        self.assertTrue(r["ofertas"], r)
        self.assertEqual(r["requisicoes"], 4)

    def test_automatico_prioriza_reputacao_recebida_sem_comprovar_promocao(self):
        r = self.executar("automatico", evidencias_publicas=True)
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["ordem_revisao"][0], 1)
        self.assertEqual(r["requisicoes"], 8)
        self.assertFalse(r["publicacao"])
        self.assertTrue(all(o["validacao_comercial"] == "NAO_VERIFICADA" for o in r["ofertas"]))

    def test_http_erro_encerra_sem_fallback(self):
        for modalidade in ("especifica", "automatico"):
            for status in (401, 403, 429, 500):
                self.chamadas.clear()
                self.erro = status
                r = self.executar(modalidade)
                self.assertEqual(r["motivo"], f"http_{status}")
                self.assertEqual(len(self.chamadas), 1)

    def test_vazio_e_invalido_sao_distintos(self):
        self.resultados = []
        r = self.executar()
        self.assertTrue(r["sucesso"])
        self.assertEqual(r["estado"], "vazia")
        self.resultados = [dict(id="MLB100", name="Mouse", status="inactive")]
        self.assertEqual(self.executar()["motivo"], "resposta_incompativel")

    def test_busca_sem_correspondencia_nao_consulta_detalhes(self):
        self.resultados = [dict(id="MLB100", name="Mouse Logitech G2030", status="active")]
        r = self.executar()
        self.assertEqual(r["produtos_examinados"], 0)
        self.assertEqual(len(self.chamadas), 1)

    def test_routes_novas_nao_liberam_metodos_ou_parametros_arbitrarios(self):
        perfil_m = importlib.import_module("perfil_coleta")
        with perfil_m.PerfilColeta("Mouse Logitech G203", fixtures.TOKEN, modalidade="especifica", transporte=self.transporte) as p:
            with self.assertRaises(perfil_m.ViolacaoColeta):
                p._validar_url("GET", "https://api.mercadolibre.com/products/search?q=outro")
            with self.assertRaises(perfil_m.ViolacaoColeta):
                p._validar_url("POST", "https://api.mercadolibre.com/products/search")

    def test_prazo_e_orcamento_permanecem_globais(self):
        perfil_m = importlib.import_module("perfil_coleta")
        with perfil_m.PerfilColeta("Mouse Logitech G203", fixtures.TOKEN, modalidade="especifica", transporte=self.transporte,
                relogio=lambda: self.f.tempo) as p:
            p.requisicoes = 12
            with self.assertRaisesRegex(perfil_m.InterromperColeta, "orcamento_http_excedido"):
                p.request("GET", "https://api.mercadolibre.com/products/search", params=dict(site_id="MLB",status="active",q=p.termo,limit="10"))
        self.assertEqual(self.chamadas, [])

    def test_prazo_expirado_impede_primeiro_get(self):
        perfil_m = importlib.import_module("perfil_coleta")
        with perfil_m.PerfilColeta("Mouse Logitech G203", fixtures.TOKEN, modalidade="especifica", transporte=self.transporte,
                relogio=lambda: self.f.tempo) as p:
            self.f.tempo += 61
            with self.assertRaisesRegex(perfil_m.InterromperColeta, "prazo_global_excedido"):
                importlib.import_module("modalidades_radar").coletar_modalidade(p)
        self.assertEqual(self.chamadas, [])

    def test_categoria_nao_configurada_e_metodo_ranking_nao_liberam_busca_nova(self):
        perfil_m = importlib.import_module("perfil_coleta")
        with self.f.perfil() as p:
            with self.assertRaises(perfil_m.ViolacaoColeta):
                p._validar_url("GET", "https://api.mercadolibre.com/products/search?site_id=MLB&status=active&q=x&limit=10")
        with self.assertRaises(perfil_m.ConfiguracaoColetaInvalida):
            perfil_m.PerfilColeta("games", fixtures.TOKEN, modalidade="automatico")

    def test_produto_recente_nao_consume_detalhes_novamente(self):
        r=self.executar("automatico",produtos_recentes=("MLB100",))
        self.assertEqual(r["produtos_examinados"],0)
        self.assertEqual(r["ofertas_examinadas"],0)
        self.assertEqual(r["requisicoes"],3)
        self.assertNotIn("/products/MLB100",[p.url.path for p in self.chamadas])

    def test_supervisor_transporta_so_os_ids_publicos_recentes(self):
        args=SimpleNamespace(termo="informatica",max_produtos=3,max_ofertas=3,modalidade="automatico",
            categoria="MLB123",sem_tendencias=False,ignorar_produto=("MLB100",))
        processo=SimpleNamespace(returncode=2,communicate=lambda *a,**k: ('{"perfil":"homologacao_coleta","sucesso":false}',None))
        with patch.object(self.m.subprocess,"Popen",return_value=processo) as criar:
            self.m._supervisionar(args,fixtures.TOKEN)
        argv=criar.call_args.args[0]
        self.assertEqual(argv[argv.index("--ignorar-produto")+1],"MLB100")
        self.assertNotIn(fixtures.TOKEN,argv)

    def test_supervisor_propaga_modalidade_sem_token_em_argv(self):
        args = SimpleNamespace(termo="Mouse Logitech G203", max_produtos=1, max_ofertas=3,
            modalidade="automatico", categoria="MLB123", sem_tendencias=True)
        processo = SimpleNamespace(returncode=2, communicate=lambda *a, **k: ('{"perfil":"homologacao_coleta","sucesso":false}', None))
        with patch.object(self.m.subprocess, "Popen", return_value=processo) as criar:
            self.m._supervisionar(args, fixtures.TOKEN)
        argv = criar.call_args.args[0]
        self.assertIn("--modalidade", argv)
        self.assertIn("automatico", argv)
        self.assertIn("--sem-tendencias", argv)
        self.assertNotIn(fixtures.TOKEN, argv)

    def test_ciclos_reabrem_rotacao_e_historico_observado_sem_duplicar(self):
        resultado = self.executar("automatico")
        modulo = importlib.import_module("modalidades_radar")
        historicos = importlib.import_module("persistencia_observacoes")
        revisao = importlib.import_module("revisao_manual")
        pasta = self.f.raiz / "historico"
        pasta.mkdir()
        categorias = {area: "MLB" + str(1000+i) for i, area in enumerate(modulo.AREAS)}
        fila = revisao.FilaRevisaoPersistente(self.f.raiz / "revisao_manual")
        areas = []
        def coletar(area, id):
            areas.append(area)
            return deepcopy(resultado)
        for _ in range(9):
            with historicos.abrir_historico_isolado(pasta) as h:
                r = modulo.executar_ciclo(categorias, fila=fila, historico=h, coletar=coletar)
                self.assertFalse(r["publicacao_autorizada"])
                self.assertEqual(len(h.listar(resultado["ofertas"][0], grau_verificacao="OBSERVADO")), 1)
                self.assertFalse(h.listar(resultado["ofertas"][0], grau_verificacao="COMERCIAL_VERIFICADO"))
        self.assertEqual(areas, [*modulo.AREAS, modulo.AREAS[0]])
        self.assertEqual(len(fila.listar()), 3)

    def test_ciclo_sem_retry_ou_geracao_afiliado(self):
        modulo = importlib.import_module("modalidades_radar")
        class H:
            def reservar_categoria(self, nomes): return nomes[0]
        chamadas = []
        def falha(*a):
            chamadas.append(a)
            raise RuntimeError("falha fictícia")
        with self.assertRaises(RuntimeError):
            modulo.executar_ciclo({"games": "MLB123"}, fila=None, historico=H(), coletar=falha)
        self.assertEqual(len(chamadas), 1)


if __name__ == "__main__": unittest.main()

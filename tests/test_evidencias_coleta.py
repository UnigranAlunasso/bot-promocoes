"""Adaptador de evidências: HTTP simulado, barreira operacional e dados fictícios."""
import copy
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
import types
import unittest
from unittest.mock import patch

import httpx
import test_homologacao_coleta as fixtures


class EvidenciasColetaTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.itens = {o["item_id"]: dict(id=o["item_id"], catalog_product_id="MLB100",
            seller_id=o["seller_id"], price=o["price"], currency_id="BRL", status="active",
            available_quantity=5, variations=[]) for o in self.f.ofertas}
        self.vendedores = {o["seller_id"]: dict(id=o["seller_id"], status={"site_status": "active"},
            seller_reputation={"level_id": "5_green"}) for o in self.f.ofertas}
        self.erro_path = None
        self.erro_status = 403
        self.alterar_http = None
        original = self.f.responder
        def responder(pedido):
            caminho = pedido.url.path
            if not caminho.startswith(("/items/", "/users/")):
                return original(pedido)
            self.f.chamadas.append(pedido)
            self.assertEqual(pedido.method, "GET")
            self.assertEqual(pedido.url.host, "api.mercadolibre.com")
            self.assertEqual(pedido.url.query, b"")
            self.assertEqual(pedido.headers["Authorization"], "Bearer " + fixtures.TOKEN)
            if self.alterar_http:
                resposta = self.alterar_http(pedido)
                if resposta is not None:
                    return resposta
            if caminho == self.erro_path:
                return httpx.Response(self.erro_status, json={"error": "forbidden"}, request=pedido)
            if caminho.startswith("/items/"):
                dados = self.itens[caminho.rsplit("/", 1)[1]]
            else:
                dados = self.vendedores[int(caminho.rsplit("/", 1)[1])]
            return httpx.Response(200, json=copy.deepcopy(dados), request=pedido)
        self.f.transporte = httpx.MockTransport(responder)

    def executar(self, **opcoes):
        r = self.f.executar(verificar_evidencias=True, **opcoes)
        self.assertFalse(r["persistencia"])
        self.assertFalse(r["publicacao"])
        self.assertFalse(r["ia"])
        self.assertLessEqual(r["requisicoes"], 12)
        self.assertLessEqual(len(r["ofertas"]), 3)
        self.assertNotIn(fixtures.TOKEN, json.dumps(r))
        for oferta in r["ofertas"]:
            self.assertFalse(oferta["triagem_comercial"]["aprovacao_humana"])
            self.assertFalse(oferta["triagem_comercial"]["publicacao_autorizada"])
        return r

    def primeira(self):
        r = self.executar()
        self.assertTrue(r["sucesso"], r)
        return r["ofertas"][0]

    def decisao(self, estado, codigo):
        oferta = self.primeira()
        triagem = oferta["triagem_comercial"]
        self.assertEqual(triagem["estado"], estado, triagem)
        self.assertIn(codigo, [m["codigo"] for m in triagem["motivos"]])
        return oferta

    def test_ativo_disponivel_e_vendedor_verificado_continuam_sem_historico(self):
        r = self.executar()
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["requisicoes"], 11)
        for oferta in r["ofertas"]:
            evidencias = oferta["evidencias_comerciais"]
            self.assertEqual(evidencias["item"]["dados"]["status"], "active")
            self.assertEqual(evidencias["item"]["dados"]["available_quantity"], 5)
            self.assertEqual(evidencias["vendedor"]["dados"]["seller_reputation"]["level_id"], "5_green")
            t = oferta["triagem_comercial"]
            self.assertEqual(t["estado"], "PENDENTE_VERIFICACAO")
            self.assertEqual({m["codigo"] for m in t["motivos"]},
                             {"estoque_nao_verificado", "historico_insuficiente", "deduplicacao_nao_verificada"})
            self.assertIsNone(t["desconto_historico_percentual"])

    def test_quantidade_em_http_200_sem_prova_de_escopo_nao_cria_snapshot_verificado(self):
        self.itens["MLB500"]["estoque_verificado"] = True  # Dado remoto não atesta seu próprio escopo.
        o = self.primeira()
        comercial = importlib.import_module("ofertas_catalogo")
        self.assertEqual(o["evidencias_comerciais"]["item"]["dados"]["available_quantity"], 5)
        self.assertIs(o["evidencias_comerciais"]["item"]["estoque_verificado"], False)
        snapshot = comercial.criar_observacao_preco(o, evidencias=o["evidencias_comerciais"])
        self.assertEqual(snapshot["grau_verificacao"], "OBSERVADO")
        self.assertFalse(snapshot["verificado"])
        self.assertIn("estoque_nao_verificado", [m["codigo"] for m in o["triagem_comercial"]["motivos"]])

    def test_coleta_simulada_alimenta_historico_reaberto_sem_promover_estoque_publico(self):
        perfil = importlib.import_module("perfil_coleta")
        armazenamento = importlib.import_module("persistencia_observacoes")
        comercial = importlib.import_module("ofertas_catalogo")
        self.f.ofertas = self.f.ofertas[:1]
        primeiro = datetime(2026, 11, 10, 17, tzinfo=timezone.utc)
        instantes = (primeiro, primeiro + timedelta(days=1), primeiro + timedelta(days=2))
        pacotes = []
        for instante, preco in zip(instantes, (149.9, 149.9, 119.9), strict=True):
            class RelogioAPI(datetime):
                @classmethod
                def now(cls, tz=None):
                    return instante.astimezone(tz) if tz is not None else instante.replace(tzinfo=None)
            self.f.ofertas[0]["price"] = self.itens["MLB500"]["price"] = preco
            self.f.chamadas.clear()
            with patch.object(perfil, "datetime", RelogioAPI):
                r = self.executar(max_ofertas=1)
            self.assertTrue(r["sucesso"], r)
            self.assertEqual(r["requisicoes"], 7)
            self.assertIsNone(perfil.obter_perfil())
            o = r["ofertas"][0]
            with armazenamento.abrir_historico_isolado(self.f.raiz) as repo:
                pacote = repo.preparar_pacote_comercial(o, evidencias=o["evidencias_comerciais"], agora=instante)
                self.assertEqual(len(repo.listar(o, grau_verificacao="OBSERVADO")), len(pacotes) + 1)
                self.assertEqual(repo.listar(o, grau_verificacao="COMERCIAL_VERIFICADO"), [])
            pacotes.append(pacote)
        ultimo = pacotes[-1]
        t = comercial.avaliar_oferta_coletada(ultimo["oferta"], evidencias=ultimo["evidencias"], agora=instantes[-1])
        self.assertEqual(t["estado"], "PENDENTE_VERIFICACAO")
        self.assertTrue({"estoque_nao_verificado", "historico_insuficiente"}.issubset({m["codigo"] for m in t["motivos"]}))
        self.assertFalse(t["publicacao_autorizada"])
        self.assertFalse(t["aprovacao_humana"])
        fonte = importlib.import_module("validacao_comercial")
        self.assertIsNone(fonte.obter_evidencias_confiaveis("MLB100", "MLB500"))
        self.assertFalse((self.f.raiz / "nunca-criar.db").exists())

    def test_anuncio_pausado_e_rejeitado_sem_consulta_desnecessaria_do_vendedor(self):
        self.itens["MLB500"]["status"] = "paused"
        self.decisao("REJEITADA", "detalhes_incompativeis")
        self.assertFalse(any(p.url.path == "/users/100" for p in self.f.chamadas))

    def test_anuncio_encerrado_e_rejeitado(self):
        self.itens["MLB500"]["status"] = "closed"
        self.decisao("REJEITADA", "detalhes_incompativeis")

    def test_preco_alterado_nao_sobrescreve_preco_observado(self):
        self.itens["MLB500"]["price"] = 130.0
        o = self.decisao("REJEITADA", "detalhes_incompativeis")
        self.assertEqual(o["preco"], 100.0)
        self.assertEqual(o["evidencias_comerciais"]["item"]["dados"]["price"], 130.0)

    def test_reputacao_ausente_nao_e_confiavel(self):
        del self.vendedores[100]["seller_reputation"]
        self.decisao("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")

    def test_reputacao_protegida_nao_oculta_nivel_real_de_risco(self):
        self.vendedores[100]["seller_reputation"]["real_level"] = "red"
        self.decisao("REJEITADA", "vendedor_risco")

    def test_reputacao_desconhecida_e_sanitizada_sem_aprovar(self):
        self.vendedores[100]["seller_reputation"]["level_id"] = "texto-privado-totalmente-ficticio"
        o = self.decisao("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")
        self.assertNotIn("texto-privado-totalmente-ficticio", json.dumps(o))

    def test_vendedor_inativo_e_rejeitado(self):
        self.vendedores[100]["status"]["site_status"] = "inactive"
        self.decisao("REJEITADA", "vendedor_risco")

    def test_estoque_zero_e_rejeitado(self):
        self.itens["MLB500"]["available_quantity"] = 0
        self.decisao("REJEITADA", "detalhes_incompativeis")

    def test_variacao_incompativel_e_rejeitada(self):
        self.f.ofertas[0]["variation_id"] = 77
        self.itens["MLB500"]["variations"] = [{"id": 88, "price": 100.0, "available_quantity": 5}]
        self.decisao("REJEITADA", "variacao_incompativel")

    def test_variacao_selecionada_ainda_exige_perfil_completo(self):
        self.f.ofertas[0]["variation_id"] = 77
        self.itens["MLB500"]["variations"] = [{"id": 77, "price": 100.0, "available_quantity": 5}]
        o = self.decisao("PENDENTE_VERIFICACAO", "variacao_nao_verificada")
        self.assertEqual(o["evidencias_comerciais"]["item"]["dados"]["variations"][0]["id"], 77)

    def test_anuncio_pausado_com_variacoes_nao_esconde_indisponibilidade(self):
        self.itens["MLB500"].update(status="paused", variations=[{"id": 77}])
        self.decisao("REJEITADA", "detalhes_incompativeis")

    def test_dados_incompletos_ficam_pendentes(self):
        del self.itens["MLB500"]["available_quantity"]
        self.decisao("PENDENTE_VERIFICACAO", "estoque_nao_verificado")

    def test_variacoes_excessivas_nao_sao_truncadas_para_fingir_ausencia(self):
        self.itens["MLB500"]["variations"] = [{"id": i + 1} for i in range(101)]
        o = self.decisao("PENDENTE_VERIFICACAO", "variacao_nao_verificada")
        self.assertNotIn("variations", o["evidencias_comerciais"]["item"]["dados"])

    def test_campos_privados_de_item_e_vendedor_nao_entram_no_resultado(self):
        self.itens["MLB500"]["access_token"] = "segredo-item-totalmente-ficticio"
        self.vendedores[100].update(email="privado-ficticio@example.invalid", phone="telefone-privado-ficticio",
                                    address={"city": "cidade-privada-ficticia"})
        o = self.primeira()
        for texto in ("segredo-item-totalmente-ficticio", "privado-ficticio@example.invalid",
                      "telefone-privado-ficticio", "cidade-privada-ficticia"):
            self.assertNotIn(texto, json.dumps(o))

    def test_vendedor_compartilhado_e_consultado_uma_vez(self):
        for o in self.f.ofertas:
            o["seller_id"] = 100
            self.itens[o["item_id"]]["seller_id"] = 100
        r = self.executar()
        self.assertEqual(r["requisicoes"], 9)
        self.assertEqual(sum(p.url.path == "/users/100" for p in self.f.chamadas), 1)

    def test_anuncio_duplicado_nao_dispara_get_duplicado(self):
        self.f.ofertas[1] = copy.deepcopy(self.f.ofertas[0])
        r = self.executar()
        self.assertEqual(r["requisicoes"], 9)
        self.assertEqual(sum(p.url.path == "/items/MLB500" for p in self.f.chamadas), 1)
        self.assertEqual(r["ofertas"][1]["triagem_comercial"]["estado"], "REJEITADA")

    def test_http_403_interrompe_uma_vez_sem_renovar(self):
        self.erro_path = "/users/100"
        r = self.executar()
        self.assertEqual(r["motivo"], "http_403")
        self.assertEqual(r["etapa"], "consulta_vendedor")
        self.assertEqual(r["requisicoes"], 7)
        self.assertEqual(len(self.f.chamadas), 7)
        self.assertEqual(r["ofertas"][0]["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")

    def test_http_401_429_e_500_nao_renovam_nem_repetem(self):
        self.erro_path = "/items/MLB500"
        for status in (401, 429, 500):
            with self.subTest(status=status):
                self.f.chamadas.clear()
                self.erro_status = status
                r = self.executar()
                self.assertEqual(r["motivo"], f"http_{status}")
                self.assertEqual(r["etapa"], "consulta_anuncio")
                self.assertEqual(r["requisicoes"], 6)
                self.assertEqual(len(self.f.chamadas), 6)

    def test_segunda_avaliacao_do_mesmo_lote_reutiliza_cache_sem_novos_gets(self):
        perfil = importlib.import_module("perfil_coleta")
        original = perfil.PerfilColeta.coletar_evidencias
        teste = self
        def duas_vezes(p):
            original(p)
            antes = p.requisicoes
            horario = p.ofertas[0]["evidencias_comerciais"]["item"]["consultado_em"]
            original(p)
            teste.assertEqual(p.requisicoes, antes)
            teste.assertEqual(p.ofertas[0]["evidencias_comerciais"]["item"]["consultado_em"], horario)
        with patch.object(perfil.PerfilColeta, "coletar_evidencias", duas_vezes):
            r = self.executar()
        self.assertEqual(r["requisicoes"], 11)

    def test_json_malformado_interrompe_sem_repetir(self):
        self.alterar_http = lambda p: httpx.Response(200, content=b'{"id":', request=p)
        r = self.executar()
        self.assertEqual(r["motivo"], "json_invalido")
        self.assertEqual(r["requisicoes"], 6)

    def test_corpo_de_evidencia_continua_limitado_a_64_kib(self):
        self.alterar_http = lambda p: httpx.Response(200, content=b"x" * 65537, request=p)
        r = self.executar()
        self.assertEqual(r["motivo"], "resposta_muito_grande")
        self.assertEqual(r["requisicoes"], 6)

    def test_orcamento_e_compartilhado_com_a_coleta(self):
        def consumir(pedido):
            if pedido.url.path == "/items/MLB500":
                importlib.import_module("perfil_coleta").obter_perfil().requisicoes = 12
        self.alterar_http = consumir
        r = self.executar()
        self.assertEqual(r["motivo"], "orcamento_http_excedido")
        self.assertEqual(r["requisicoes"], 12)
        self.assertEqual(len(self.f.chamadas), 6)

    def test_prazo_global_e_compartilhado_com_as_evidencias(self):
        def vencer(pedido):
            self.f.tempo += 61
        self.alterar_http = vencer
        r = self.executar()
        self.assertEqual(r["motivo"], "prazo_global_excedido")
        self.assertEqual(r["requisicoes"], 6)

    def test_rotas_nao_capturadas_e_users_me_continuam_bloqueadas(self):
        perfil = importlib.import_module("perfil_coleta")
        with perfil.PerfilColeta("fone de ouvido", fixtures.TOKEN, transporte=self.f.transporte,
                                 verificar_evidencias=True) as p:
            for caminho in ("/users/999", "/users/me", "/items/MLB999"):
                with self.subTest(caminho=caminho), self.assertRaises(perfil.ViolacaoColeta):
                    p.request("GET", "https://api.mercadolibre.com" + caminho)
        self.assertEqual(self.f.chamadas, [])

    def test_modo_original_nao_adquire_evidencias_implicitamente(self):
        r = self.f.executar()
        self.assertEqual(r["requisicoes"], 5)
        self.assertNotIn("evidencias_comerciais", r["ofertas"][0])

    def test_supervisor_propagada_opcao_sem_token_em_argumentos_ou_ambiente(self):
        entrada = importlib.import_module("homologar_coleta")
        saida = json.dumps(self.f.executar(verificar_evidencias=True))
        comandos = []
        class Processo:
            returncode = 0
            def communicate(self, pacote=None, timeout=None):
                return saida, ""
        def iniciar(comando, **kw):
            comandos.append(comando)
            self.assertNotIn(fixtures.TOKEN, repr(comando) + repr(kw["env"]))
            return Processo()
        args = types.SimpleNamespace(termo="fone de ouvido", max_produtos=1, max_ofertas=3,
                                     verificar_evidencias=True)
        r = entrada._supervisionar(args, fixtures.TOKEN, criar_processo=iniciar)
        self.assertTrue(r["sucesso"])
        self.assertIn("--verificar-evidencias", comandos[0])


if __name__ == "__main__":
    unittest.main()

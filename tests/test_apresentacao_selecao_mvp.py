"""Apresentação e seleção: somente fixtures temporárias, sem serviços reais."""
import contextlib
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib
import io
import sqlite3
import sys
import unittest
from unittest.mock import patch

import test_homologacao_coleta as coleta


class ApresentacaoSelecaoTest(unittest.TestCase):
    def setUp(self):
        self.f = coleta.HomologacaoColetaTest()
        self.f.setUp()  # Barreira antes de importar aplicação, bancos ou HTTP.
        self.addCleanup(self.f.doCleanups)
        self.msg = importlib.import_module("mensagens_publicacao")
        self.c = importlib.import_module("ofertas_catalogo")
        self.revisao = importlib.import_module("revisao_manual")
        self.agora = datetime.now(timezone.utc)
        self.oferta = dict(nome="Fone Bluetooth 5.3 Sintético Preto 128 GB", preco=100., moeda="BRL",
            product_id="MLB900001", item_id="MLB900002", vendedor=100, variacao={"id": None},
            observado_em=self.agora.isoformat(), url="https://www.mercadolivre.com.br/p/MLB900001?wid=MLB900002")

    def prova(self, fonte, dados):
        return dict(fonte=fonte, verificado=True, consultado_em=self.agora.isoformat(), dados=dados)

    def vendedor(self, nivel="5_green", status="active", id=100):
        return self.prova("users", dict(id=id, status={"site_status": status}, seller_reputation={"level_id": nivel}))

    def historico(self, *, verificado=True):
        o = self.oferta
        registros = [dict(item_id=o["item_id"], product_id=o["product_id"], seller_id=o["vendedor"],
            variation_id=None, price=p, currency_id="BRL", observado_em=(self.agora-timedelta(days=d)).isoformat())
            for d, p in ((7, 150.), (2, 140.))]
        if not verificado:
            for r in registros:
                r.update(fonte="products/items", grau_verificacao="OBSERVADO", verificado=False,
                         variacao_verificada=False, observacao_id="ficticio")
        return self.prova("offers", {"observacoes": registros})

    def ordenar(self, ofertas, provas=None, lojas=None, termo="fone Bluetooth"):
        return self.c.priorizar_candidatos(termo, ofertas, evidencias_por_item=provas,
            lojas_oficiais_por_item=lojas, agora=self.agora)

    def fluxo(self):
        fila = self.revisao.FilaRevisaoPersistente(self.f.raiz / "revisao_manual")
        id = fila.adicionar(self.oferta)
        fila.anexar_link_declarado(id, "https://meli.la/FICTICIO", contexto=fila.ficha(id)["contexto"])
        return fila, id, importlib.import_module("fluxo_semiautomatico").FluxoSemiautomatico(fila)

    def test_mensagem_consumidor_sem_ids_datas_ou_promessas(self):
        fila, id, fluxo = self.fluxo()
        p = fluxo.preparar(id, "destino-ficticio")
        texto = p["mensagem"]
        for esperado in ("Preço observado: R$ 100,00", "Publicidade", "Link de afiliado", "Bluetooth 5.3", "128 GB", "Preto", "podem mudar"):
            self.assertIn(esperado, texto)
        for proibido in (self.oferta["item_id"], self.oferta["product_id"], "UTC", "Vendedor: 100", "%", "frete grátis", "menor preço"):
            self.assertNotIn(proibido, texto)
        self.assertFalse(p["publicacao_autorizada"])
        self.assertEqual(fluxo.exportar_manual(id)["mensagem"], texto)
        self.assertFalse(fila.ficha(id)["comercial_verificado"])

    def test_titulo_curto_preserva_nome_completo_e_modelo(self):
        nome = "Fone Sintético " + "Bluetooth profissional " * 6 + "Modelo X9"
        t = self.msg.montar_mensagem_observada(nome, 119.9, "https://meli.la/FICTICIO")
        self.assertLessEqual(len(t.splitlines()[0]), 76)
        self.assertIn(nome, t)
        self.assertIn("Modelo X9", t)

    def test_nao_inventa_caracteristicas_ausentes(self):
        t = self.msg.montar_mensagem_observada("Produto Sintético", 100, "https://meli.la/FICTICIO")
        self.assertNotIn("Características:", t)
        for indevido in ("Bluetooth", "garantia", "bateria", "comissão garantida"):
            self.assertNotIn(indevido, t)

    def test_nome_com_url_ou_alegacao_promocional_nao_vira_texto(self):
        for nome in ("Fone https://site-invalido.example", "Fone 50% OFF", "Fone menor preço", "Fone frete grátis"):
            with self.subTest(nome=nome), self.assertRaises(ValueError):
                self.msg.montar_mensagem_observada(nome, 100, "https://meli.la/FICTICIO")

    def test_texto_antigo_nao_e_reaprovado_silenciosamente(self):
        fila, id, fluxo = self.fluxo()
        p = fluxo.preparar(id, "destino-ficticio")
        p["mensagem"] = "Formato antigo com horário UTC"
        m = importlib.import_module("fluxo_semiautomatico")
        p["hash_previa"] = m._hash(p)
        with fluxo.repo.transacao(escrever=True) as con:
            fluxo.repo.salvar_preparacao(con, p)
        with self.assertRaises(ValueError): fluxo.aprovar_e_enviar(id, "destino-ficticio", p["hash_previa"])

    def test_relevancia_precede_preco_baixo_nao_comparavel(self):
        outro = {**self.oferta, "item_id": "MLB900003", "nome": "Capa para celular", "preco": 1}
        self.assertEqual(self.ordenar([outro, self.oferta])[0]["item_id"], self.oferta["item_id"])

    def test_modelo_parcial_nao_equivale_ao_modelo_completo(self):
        for nome in ("Placa RTX 5060 Ti", "Placa RTX 5060Ti", "Placa RTX 50600"):
            a = {**self.oferta, "nome": nome, "item_id": "MLB900003"}
            b = {**self.oferta, "nome": "Placa RTX 5060"}
            self.assertEqual(self.ordenar([a, b], termo="RTX 5060")[0]["item_id"], b["item_id"])

    def test_reputacao_fresca_com_identidade_exata_prioriza(self):
        outro = {**self.oferta, "item_id": "MLB900003", "vendedor": 101}
        provas = {self.oferta["item_id"]: {"vendedor": self.vendedor()}}
        r = self.ordenar([outro, self.oferta], provas)
        self.assertEqual(r[0]["item_id"], self.oferta["item_id"])
        self.assertTrue(r[0]["priorizacao"]["vendedor_atende_politica"])
        self.assertIsNone(r[1]["priorizacao"]["vendedor_atende_politica"])

    def test_reputacao_desconhecida_falsa_vencida_ou_divergente_nao_e_confiavel(self):
        for prova in (self.vendedor(id=999), {**self.vendedor(), "verificado": False},
                      self.vendedor(nivel=[]),
                      {**self.vendedor(), "consultado_em": (self.agora-timedelta(minutes=16)).isoformat()}):
            r = self.ordenar([self.oferta], {self.oferta["item_id"]: {"vendedor": prova}})[0]
            self.assertIsNone(r["priorizacao"]["vendedor_atende_politica"])

    def test_nivel_conhecido_insuficiente_nao_relaxa_5_green(self):
        r = self.ordenar([self.oferta], {self.oferta["item_id"]: {"vendedor": self.vendedor("4_light_green")}})[0]
        self.assertFalse(r["priorizacao"]["vendedor_atende_politica"])
        self.assertEqual(r["priorizacao"]["reputacao_informada"], "4_light_green")

    def test_loja_oficial_informada_nao_comprova_seguranca_comercial(self):
        outro = {**self.oferta, "item_id": "MLB900003"}
        r = self.ordenar([outro, self.oferta], lojas={self.oferta["item_id"]: 123})
        self.assertEqual(r[0]["item_id"], self.oferta["item_id"])
        self.assertTrue(r[0]["priorizacao"]["loja_oficial_informada"])
        self.assertFalse(r[0]["priorizacao"]["publicacao_autorizada"])

    def test_historico_confiavel_usa_menor_referencia(self):
        r = self.ordenar([self.oferta], {self.oferta["item_id"]: {"historico": self.historico()}})[0]
        self.assertEqual(r["priorizacao"]["referencia_historica"], 140.)
        self.assertTrue(r["priorizacao"]["preco_competitivo"])

    def test_preco_de_outro_vendedor_ou_observado_nao_comprova_competitividade(self):
        for h in (self.historico(verificado=False), self.historico()):
            if h["dados"]["observacoes"][0].get("verificado") is None:
                for o in h["dados"]["observacoes"]: o["seller_id"] = 999
            r = self.ordenar([self.oferta], {self.oferta["item_id"]: {"historico": h}})[0]
            self.assertIsNone(r["priorizacao"]["preco_competitivo"])

    def test_flags_embutidas_na_oferta_nao_sao_prova(self):
        adulterada = {**self.oferta, "evidencias_comerciais": {"vendedor": self.vendedor()},
                      "official_store_id": 123, "priorizacao": {"preco_competitivo": True}}
        r = self.ordenar([adulterada])[0]["priorizacao"]
        self.assertIsNone(r["loja_oficial_informada"])
        self.assertIsNone(r["preco_competitivo"])
        self.assertIsNone(r["vendedor_atende_politica"])

    def test_ordenacao_nao_modifica_ofertas_nem_estado_comercial(self):
        antes = deepcopy(self.oferta)
        self.ordenar([self.oferta], {self.oferta["item_id"]: {"vendedor": self.vendedor()}})
        self.assertEqual(self.oferta, antes)

    def test_buscar_na_fila_persistente_nao_muda_decisoes(self):
        fila, id, fluxo = self.fluxo()
        outro = fila.adicionar({**self.oferta, "nome": "Capa para celular", "item_id": "MLB900003"})
        antes = fila.listar()
        self.assertEqual(fila.buscar("capa celular")[0]["id"], outro)
        self.assertEqual(fila.buscar("fone Bluetooth")[0]["id"], id)
        self.assertEqual(fila.listar(), antes)

    def test_prontidao_sem_fonte_nao_importa_publicador_ou_abre_banco_operacional(self):
        fila, id, fluxo = self.fluxo()
        conectar = sqlite3.connect  # Já protegido pela barreira da fixture.
        with patch("sqlite3.connect", wraps=conectar) as conexoes:
            r = fluxo.bloqueios(id)
        self.assertTrue(conexoes.called)
        self.assertTrue(all("revisao_manual.sqlite3" in str(c.args[0]) for c in conexoes.call_args_list))
        self.assertNotIn("publicador_telegram", sys.modules)
        self.assertEqual(r["fonte_operacional"], "AUSENTE")
        self.assertIn("evidencias_comerciais_ausentes", r["bloqueios"])
        self.assertIn("historico_insuficiente", r["bloqueios"])
        self.assertFalse(r["publicacao_autorizada"])

    def test_cli_busca_e_bloqueios_sem_operacao(self):
        self.fluxo()
        with patch("builtins.input", side_effect=["buscar fone Bluetooth", "bloqueios 1", "sair"]), contextlib.redirect_stdout(io.StringIO()) as s:
            self.assertEqual(self.revisao.main(["--diretorio-revisao", str(self.f.raiz / "revisao_manual")]), 0)
        self.assertIn("evidencias_comerciais_ausentes", s.getvalue())
        self.assertIn("relevancia", s.getvalue())
        with patch("builtins.input", side_effect=["previa 1 destino-ficticio", "exportar 1", "sair"]), contextlib.redirect_stdout(io.StringIO()) as s:
            self.assertEqual(self.revisao.main(["--diretorio-revisao", str(self.f.raiz / "revisao_manual")]), 0)
        self.assertIn("💰 Preço observado: R$ 100,00\n\nCaracterísticas:", s.getvalue())
        self.assertNotIn(r"\n\nCaracterísticas:", s.getvalue())

    def test_coleta_prioriza_loja_informada_sem_novos_gets_e_importa_na_ordem(self):
        self.f.ofertas[2]["official_store_id"] = 123
        r = self.f.executar()
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["requisicoes"], 5)
        priorizada = r["ofertas"][r["ordem_revisao"][0]]
        self.assertEqual(priorizada["item_id"], "MLB502")
        fila = self.revisao.FilaRevisaoPersistente(self.f.raiz / "revisao_manual")
        ids = fila.adicionar_coleta(r)
        self.assertEqual(fila.ficha(ids[0])["oferta"]["item_id"], "MLB502")
        self.assertFalse(fila.ficha(ids[0])["comercial_verificado"])
        self.assertEqual(priorizada["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")

    def test_reputacao_vem_da_consulta_publica_ja_autorizada_sem_mais_gets(self):
        def responder(pedido):
            if pedido.url.path.startswith("/users/"):
                self.f.chamadas.append(pedido)
                self.assertEqual(pedido.method, "GET")
                self.assertEqual(pedido.url.host, "api.mercadolibre.com")
                id = int(pedido.url.path.rsplit("/", 1)[1])
                nivel = "5_green" if id == 101 else "4_light_green"
                return coleta.httpx.Response(200, json=dict(id=id, status={"site_status": "active"},
                    seller_reputation={"level_id": nivel}), request=pedido)
            return self.f.responder(pedido)
        self.f.transporte = coleta.httpx.MockTransport(responder)
        r = self.f.executar(evidencias_publicas=True)
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["requisicoes"], 8)
        priorizada = r["ofertas"][r["ordem_revisao"][0]]
        self.assertEqual(priorizada["item_id"], "MLB501")
        self.assertEqual(priorizada["priorizacao"]["reputacao_informada"], "5_green")
        self.assertEqual(priorizada["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")
        self.assertFalse(r["publicacao"])

    def test_link_inseguro_ou_com_tracking_nao_e_reproduzido(self):
        for link in ("http://meli.la/FICTICIO", "https://origem-invalida.example/FICTICIO",
                     "https://meli.la/FICTICIO?tracking=declarado", "https://meli.la/FICTICIO#fragmento"):
            with self.subTest(link=link), self.assertRaises(ValueError):
                self.msg.montar_mensagem_observada("Fone Sintético", 100, link)

    def test_erro_do_fornecedor_e_sanitizado_sem_liberar_producao(self):
        fila, id, fluxo = self.fluxo()
        comercial = importlib.import_module("validacao_comercial")
        with patch.object(comercial, "obter_evidencias_confiaveis", side_effect=RuntimeError("dados-ficticios-nao-exibir")):
            r = fluxo.bloqueios(id)
        self.assertEqual(r["fonte_operacional"], "INCONCLUSIVA")
        self.assertNotIn("dados-ficticios-nao-exibir", str(r))
        self.assertFalse(r["publicacao_autorizada"])

    def test_lista_original_preserva_identidade_dos_consumidores_existentes(self):
        self.f.ofertas[2]["official_store_id"] = 123
        r = self.f.executar()
        self.assertEqual([o["item_id"] for o in r["ofertas"]], ["MLB500", "MLB501", "MLB502"])
        self.assertEqual(r["ordem_revisao"], [2, 0, 1])

    def test_ordem_de_revisao_invalida_nao_importa_lote_parcial(self):
        fila = self.revisao.FilaRevisaoPersistente(self.f.raiz / "revisao_manual")
        ofertas = [self.oferta, {**self.oferta, "item_id": "MLB900003"}]
        for ordem in ([0, 0], [0], [True, 0], [0, 2], "1,0"):
            with self.subTest(ordem=ordem), self.assertRaisesRegex(ValueError, "ordem_revisao_invalida"):
                fila.adicionar_coleta(dict(ofertas=ofertas, ordem_revisao=ordem))
            self.assertEqual(fila.listar(), [])


if __name__ == "__main__":
    unittest.main()

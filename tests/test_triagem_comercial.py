"""Triagem em memória: somente anúncios, evidências e serviços fictícios."""
import copy
from datetime import datetime, timedelta, timezone
import importlib
import os
import unittest
from unittest.mock import patch

import test_homologacao_coleta as homologacao
import test_migracao_indice_fila as migracao
from suporte_publicacao_isolada import instalar_barreira


class TriagemComercialTest(unittest.TestCase):
    def setUp(self):
        self.f = homologacao.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c = importlib.import_module("ofertas_catalogo")
        self.agora = datetime(2026, 11, 12, 17, tzinfo=timezone.utc)
        self.dia = "2026-11-12"
        self.oferta = dict(product_id="MLB900010001", item_id="MLB900010002", nome="Fone sintético preto",
            vendedor=123456, preco=64.90, moeda="BRL", observado_em=self.agora.isoformat(),
            url="https://www.mercadolivre.com.br/p/MLB900010001?wid=MLB900010002",
            validacao_comercial="NAO_VERIFICADA", disponibilidade={"verificacao": "NAO_VERIFICADA"},
            variacao={"id": None, "verificacao": "NAO_VERIFICADA"})
        def prova(fonte, dados):
            return dict(verificado=True, fonte=fonte, consultado_em=self.agora.isoformat(), dados=dados)
        observacoes = [dict(item_id=self.oferta["item_id"], product_id=self.oferta["product_id"],
            seller_id=self.oferta["vendedor"], variation_id=None, currency_id="BRL", price=preco,
            observado_em=(self.agora - timedelta(days=dias)).isoformat()) for dias, preco in ((7, 99.9), (2, 89.9))]
        self.evidencias = dict(
            item=prova("items", dict(id=self.oferta["item_id"], catalog_product_id=self.oferta["product_id"],
                seller_id=123456, price=64.9, currency_id="BRL", status="active", available_quantity=3, variations=[])),
            vendedor=prova("users", dict(id=123456, status={"site_status": "active"},
                seller_reputation={"level_id": "5_green"})),
            historico=prova("offers", {"observacoes": observacoes}),
            deduplicacao=prova("fila_publicacao", dict(item_id=self.oferta["item_id"], data_operacional=self.dia, ja_existe=False)))

    def avaliar(self, **kwargs):
        return self.c.avaliar_oferta_coletada(self.oferta, evidencias=self.evidencias,
            agora=self.agora, data_operacional=self.dia, **kwargs)

    def conferir(self, estado, codigo):
        resultado = self.avaliar()
        self.assertEqual(resultado["estado"], estado, resultado)
        self.assertIn(codigo, [m["codigo"] for m in resultado["motivos"]])
        self.assertFalse(resultado["aprovacao_humana"])
        self.assertFalse(resultado["publicacao_autorizada"])
        return resultado

    def test_preco_valido_sem_reputacao_nao_e_elegivel(self):
        del self.evidencias["vendedor"]
        self.conferir("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")

    def test_estoque_nao_comprovado_permanece_pendente(self):
        del self.evidencias["item"]["dados"]["available_quantity"]
        self.conferir("PENDENTE_VERIFICACAO", "estoque_nao_verificado")

    def test_escopo_de_estoque_desconhecido_nao_e_confirmado_por_quantidade_positiva(self):
        self.oferta["estoque_verificado"] = True  # Flag da oferta não sobrepõe a prova.
        for escopo in (False, None, "true", 1):
            with self.subTest(tipo=type(escopo).__name__):
                self.evidencias["item"]["estoque_verificado"] = escopo
                self.conferir("PENDENTE_VERIFICACAO", "estoque_nao_verificado")
                s = self.c.criar_observacao_preco(self.oferta, evidencias=self.evidencias, agora=self.agora)
                self.assertEqual(s["grau_verificacao"], "OBSERVADO")

    def test_sem_historico_nao_afirma_desconto(self):
        del self.evidencias["historico"]
        r = self.conferir("PENDENTE_VERIFICACAO", "historico_insuficiente")
        self.assertIsNone(r["desconto_historico_percentual"])

    def test_preco_invalido_negativo_e_nao_finito_e_rejeitado(self):
        for valor in (-1, 0, True, "64.90", None, float("inf"), float("nan"), 10**400):
            with self.subTest(tipo=type(valor).__name__):
                self.oferta["preco"] = valor
                self.conferir("REJEITADA", "preco_invalido")

    def test_moeda_diferente_de_brl_e_rejeitada(self):
        self.oferta["moeda"] = "USD"
        self.conferir("REJEITADA", "moeda_incompativel")

    def test_variacao_incompativel_e_rejeitada(self):
        self.oferta["variacao"]["id"] = 101
        self.evidencias["item"]["dados"]["variations"] = [{"id": 202}]
        for obs in self.evidencias["historico"]["dados"]["observacoes"]:
            obs["variation_id"] = 101
        self.conferir("REJEITADA", "variacao_incompativel")

    def test_variacao_compativel_mas_ambigua_exige_revisao(self):
        self.oferta["variacao"]["id"] = 101
        self.evidencias["item"]["dados"]["variations"] = [{"id": 101}]
        for obs in self.evidencias["historico"]["dados"]["observacoes"]:
            obs["variation_id"] = 101
        self.conferir("PENDENTE_VERIFICACAO", "variacao_nao_verificada")

    def test_vendedor_com_reputacao_de_risco_e_rejeitado(self):
        self.evidencias["vendedor"]["dados"]["seller_reputation"]["level_id"] = "1_red"
        self.conferir("REJEITADA", "vendedor_risco")

    def test_id_de_vendedor_divergente_e_rejeitado(self):
        self.evidencias["vendedor"]["dados"]["id"] = 999999
        self.conferir("REJEITADA", "vendedor_divergente")

    def test_id_de_vendedor_ausente_ou_nao_verificavel_e_pendencia(self):
        for valor in (None, "123456", True, {}):
            with self.subTest(tipo=type(valor).__name__):
                self.evidencias["vendedor"]["dados"]["id"] = valor
                self.conferir("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")

    def test_reputacao_desconhecida_nao_e_aprovacao(self):
        self.evidencias["vendedor"]["dados"]["seller_reputation"]["level_id"] = "desconhecida"
        self.conferir("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")

    def test_reputacao_conhecida_fora_da_politica_nao_e_dado_ausente(self):
        for nivel in ("3_yellow", "4_light_green"):
            self.evidencias["vendedor"]["dados"]["seller_reputation"]["level_id"] = nivel
            with self.subTest(nivel=nivel):
                r = self.conferir("PENDENTE_VERIFICACAO", "reputacao_fora_da_politica")
                self.assertNotIn("vendedor_nao_verificado", [m["codigo"] for m in r["motivos"]])
                self.assertFalse(r["pode_solicitar_aprovacao"])
                s = self.c.criar_observacao_preco(self.oferta, evidencias=self.evidencias, agora=self.agora)
                self.assertEqual(s["grau_verificacao"], "OBSERVADO")
                self.assertFalse(s["verificado"])

    def test_reputacao_fora_da_politica_coexiste_com_dados_ausentes(self):
        original = copy.deepcopy(self.evidencias["vendedor"]["dados"])
        for campo in ("id", "status"):
            dados = copy.deepcopy(original)
            dados["seller_reputation"]["level_id"] = "4_light_green"
            del dados[campo]
            self.evidencias["vendedor"]["dados"] = dados
            with self.subTest(campo=campo):
                r = self.conferir("PENDENTE_VERIFICACAO", "reputacao_fora_da_politica")
                self.assertIn("vendedor_nao_verificado", [m["codigo"] for m in r["motivos"]])

    def test_reputacao_ausente_ou_desconhecida_nao_vira_fora_da_politica(self):
        for nivel in (None, "desconhecida"):
            self.evidencias["vendedor"]["dados"]["seller_reputation"] = {"level_id": nivel}
            with self.subTest(nivel=nivel):
                r = self.conferir("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")
                self.assertNotIn("reputacao_fora_da_politica", [m["codigo"] for m in r["motivos"]])

    def test_nivel_real_conhecido_insuficiente_tem_motivo_de_politica(self):
        self.evidencias["vendedor"]["dados"]["seller_reputation"]["real_level"] = "yellow"
        r = self.conferir("PENDENTE_VERIFICACAO", "reputacao_fora_da_politica")
        self.assertNotIn("vendedor_nao_verificado", [m["codigo"] for m in r["motivos"]])

    def test_risco_ou_inatividade_preservam_rejeicao_com_reputacao_conhecida(self):
        dados = self.evidencias["vendedor"]["dados"]
        dados["seller_reputation"]["level_id"] = "4_light_green"
        for status, real in (("active", "red"), ("inactive", "green")):
            dados["status"]["site_status"] = status
            dados["seller_reputation"]["real_level"] = real
            with self.subTest(status=status, real=real):
                self.conferir("REJEITADA", "vendedor_risco")

    def test_reputacao_atestada_desatualizada_continua_nao_verificada(self):
        self.evidencias["vendedor"]["dados"]["seller_reputation"]["level_id"] = "4_light_green"
        self.evidencias["vendedor"]["consultado_em"] = (self.agora - timedelta(hours=1)).isoformat()
        r = self.conferir("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")
        self.assertNotIn("reputacao_fora_da_politica", [m["codigo"] for m in r["motivos"]])

    def test_estoque_zero_e_rejeitado(self):
        self.evidencias["item"]["dados"]["available_quantity"] = 0
        r = self.conferir("REJEITADA", "detalhes_incompativeis")
        self.assertIn("não está comprovadamente disponível", repr(r["motivos"]))

    def test_anuncio_de_outro_produto_e_rejeitado(self):
        self.evidencias["item"]["dados"]["catalog_product_id"] = "MLB900099999"
        self.conferir("REJEITADA", "detalhes_incompativeis")

    def test_preco_dos_detalhes_divergente_e_rejeitado(self):
        self.evidencias["item"]["dados"]["price"] = 100.0
        self.conferir("REJEITADA", "detalhes_incompativeis")

    def test_duplicada_no_dia_e_rejeitada(self):
        self.evidencias["deduplicacao"]["dados"]["ja_existe"] = True
        self.conferir("REJEITADA", "oferta_duplicada")

    def test_duplicada_no_lote_e_rejeitada_sem_consultar_banco(self):
        r = self.avaliar(duplicada_no_lote=True)
        self.assertEqual(r["estado"], "REJEITADA")
        self.assertIn("oferta_duplicada", [m["codigo"] for m in r["motivos"]])

    def test_deduplicacao_nao_consultada_permanece_pendente(self):
        del self.evidencias["deduplicacao"]
        self.conferir("PENDENTE_VERIFICACAO", "deduplicacao_nao_verificada")

    def test_deduplicacao_de_outro_dia_nao_comprova_ausencia(self):
        self.evidencias["deduplicacao"]["dados"]["data_operacional"] = "2026-11-11"
        self.conferir("PENDENTE_VERIFICACAO", "deduplicacao_nao_verificada")

    def test_todas_evidencias_validas_exigem_aprovacao_humana(self):
        with patch.object(self.c, "filtrar_ofertas_catalogo", wraps=self.c.filtrar_ofertas_catalogo) as filtro, \
             patch.object(self.c, "validar_detalhes_item_catalogo", wraps=self.c.validar_detalhes_item_catalogo) as validar:
            r = self.avaliar()
        self.assertEqual(r["estado"], "ELEGIVEL_PARA_APROVACAO", r)
        self.assertTrue(r["pode_solicitar_aprovacao"])
        self.assertFalse(r["aprovacao_humana"])
        self.assertFalse(r["publicacao_autorizada"])
        self.assertTrue(filtro.called)
        self.assertTrue(validar.called)
        self.assertAlmostEqual(r["desconto_historico_percentual"], (89.9 - 64.9) / 89.9 * 100, places=2)

    def test_flags_recebidas_nao_simulam_aprovacao_humana(self):
        self.oferta.update(aprovacao_humana=True, publicacao_autorizada=True, validacao_comercial="APROVADA")
        self.evidencias["aprovacao_humana"] = True
        r = self.avaliar()
        self.assertFalse(r["aprovacao_humana"])
        self.assertFalse(r["publicacao_autorizada"])

    def test_evidencia_antiga_ou_futura_nao_gera_elegibilidade(self):
        for delta in (timedelta(hours=-1), timedelta(minutes=1)):
            self.evidencias["vendedor"]["consultado_em"] = (self.agora + delta).isoformat()
            self.conferir("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")

    def test_preco_original_informado_nao_substitui_historico(self):
        self.oferta["original_price"] = 500
        self.oferta["desconto_percentual"] = 90
        del self.evidencias["historico"]
        self.conferir("PENDENTE_VERIFICACAO", "historico_insuficiente")

    def test_precos_de_outros_anuncios_nao_comprovam_desconto(self):
        for obs in self.evidencias["historico"]["dados"]["observacoes"]:
            obs["item_id"] = "MLB900010003"
        self.conferir("PENDENTE_VERIFICACAO", "historico_insuficiente")

    def test_um_unico_dia_de_historico_nao_e_suficiente(self):
        observacoes = self.evidencias["historico"]["dados"]["observacoes"]
        observacoes[1]["observado_em"] = observacoes[0]["observado_em"]
        self.conferir("PENDENTE_VERIFICACAO", "historico_insuficiente")

    def test_duas_datas_separadas_por_minutos_nao_simulam_dois_dias_de_historico(self):
        observacoes = self.evidencias["historico"]["dados"]["observacoes"]
        observacoes[0]["observado_em"] = "2026-11-10T23:59:00+00:00"
        observacoes[1]["observado_em"] = "2026-11-11T00:01:00+00:00"
        self.conferir("PENDENTE_VERIFICACAO", "historico_insuficiente")

    def test_historico_sem_fuso_horario_nao_e_inferido(self):
        self.evidencias["historico"]["dados"]["observacoes"][0]["observado_em"] = "2026-11-05T17:00:00"
        self.conferir("PENDENTE_VERIFICACAO", "historico_insuficiente")

    def test_flag_inteira_nao_e_evidencia_verificada(self):
        self.evidencias["vendedor"]["verificado"] = 1
        self.conferir("PENDENTE_VERIFICACAO", "vendedor_nao_verificado")

    def test_preco_sem_queda_historica_nao_e_promocao(self):
        for obs in self.evidencias["historico"]["dados"]["observacoes"]:
            obs["price"] = 64.9
        self.conferir("REJEITADA", "desconto_nao_comprovado")

    def test_contexto_humano_incompleto_permanece_pendente(self):
        del self.oferta["nome"]
        self.conferir("PENDENTE_VERIFICACAO", "contexto_humano_incompleto")

    def test_avaliacao_nao_modifica_entradas_nem_expoe_campos_livres(self):
        self.evidencias["vendedor"]["dados"]["mensagem"] = "segredo-totalmente-ficticio"
        antes = copy.deepcopy((self.oferta, self.evidencias))
        r = self.avaliar()
        self.assertEqual((self.oferta, self.evidencias), antes)
        self.assertNotIn("segredo-totalmente-ficticio", repr(r))

    def test_tres_precos_observados_sem_evidencias_continuam_pendentes(self):
        for i, preco in enumerate((64.9, 69.9, 70.0)):
            oferta = dict(self.oferta, item_id=f"MLB90001000{2+i}", preco=preco)
            oferta["url"] = f"https://www.mercadolivre.com.br/p/{oferta['product_id']}?wid={oferta['item_id']}"
            r = self.c.avaliar_oferta_coletada(oferta, agora=self.agora)
            self.assertEqual(r["estado"], "PENDENTE_VERIFICACAO", r)
            self.assertFalse(r["pode_solicitar_aprovacao"])
            self.assertIsNone(r["desconto_historico_percentual"])

    def test_coleta_anexa_triagem_sem_importar_servicos_operacionais(self):
        resultado = self.f.executar()
        self.assertTrue(resultado["sucesso"])
        for oferta in resultado["ofertas"]:
            self.assertEqual(oferta["validacao_comercial"], "NAO_VERIFICADA")
            self.assertEqual(oferta["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")
            self.assertFalse(oferta["triagem_comercial"]["publicacao_autorizada"])
        self.assertFalse(resultado["persistencia"])
        self.assertFalse(resultado["publicacao"])

    def test_coleta_identifica_duplicata_no_lote_sem_banco(self):
        self.f.ofertas[1] = copy.deepcopy(self.f.ofertas[0])
        resultado = self.f.executar()
        r = resultado["ofertas"][1]["triagem_comercial"]
        self.assertEqual(r["estado"], "REJEITADA")
        self.assertIn("oferta_duplicada", [m["codigo"] for m in r["motivos"]])
        self.assertFalse(r["publicacao_autorizada"])
        self.assertEqual(resultado["ofertas_examinadas"], 3)


class TriagemBloqueioPublicacaoTest(unittest.TestCase):
    def setUp(self):
        self.f = migracao.MigracaoIndiceFilaTest(methodName="runTest")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(instalar_barreira(self.f.pasta).close)

    def test_estados_da_triagem_nao_sao_status_publicaveis(self):
        with patch.dict(os.environ, {"PUBLICACAO_ATIVA": "true", "MODO_SIMULACAO": "false"}):
            for estado in ("REJEITADA", "PENDENTE_VERIFICACAO", "ELEGIVEL_PARA_APROVACAO"):
                with self.subTest(estado=estado), patch("sqlite3.connect", side_effect=AssertionError("Não consultar banco")):
                    ok, motivo = self.f.seguranca.validar_publicacao_real(
                        1, estado, "Mensagem sintética", "https://meli.la/TESTE_NAO_USAR", "telegram", "chat-sintetico")
                    self.assertFalse(ok)
                    self.assertIn("status", motivo.lower())


if __name__ == "__main__":
    unittest.main()

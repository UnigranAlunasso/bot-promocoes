"""Snapshots e quedas em memória; barreira externa e evidências fictícias."""
import copy
from datetime import timedelta, timezone
import json
import unittest
from unittest.mock import patch

import test_triagem_comercial as fixtures


class HistoricoOfertasTest(unittest.TestCase):
    def setUp(self):
        self.t = fixtures.TriagemComercialTest()
        self.t.setUp()  # Instala a barreira antes de importar a aplicação.
        self.addCleanup(self.t.doCleanups)
        self.c, self.agora = self.t.c, self.t.agora
        self.oferta, self.evidencias = self.t.oferta, self.t.evidencias
        self.preco_atual(119.9)

    def preco_atual(self, preco):
        self.oferta["preco"] = preco
        self.evidencias["item"]["dados"]["price"] = preco

    def snapshot(self, dias, preco, *, verificado=True, instante=None):
        quando = instante or self.agora - timedelta(days=dias)
        oferta, provas = copy.deepcopy((self.oferta, self.evidencias))
        oferta.update(preco=preco, observado_em=quando.isoformat())
        provas["item"]["dados"]["price"] = preco
        for p in provas.values():
            p["consultado_em"] = quando.isoformat()
        return self.c.criar_observacao_preco(oferta, evidencias=provas if verificado else {}, agora=quando)

    def historico(self):
        return [self.snapshot(7, 149.9), self.snapshot(2, 159.9)]

    def avaliar(self, observacoes):
        provas = copy.deepcopy(self.evidencias)
        provas["historico"] = self.c.construir_evidencia_historica(self.oferta, observacoes, agora=self.agora)
        return self.c.avaliar_oferta_coletada(self.oferta, evidencias=provas,
            agora=self.agora, data_operacional=self.t.dia), provas["historico"]

    def pendente(self, observacoes, codigo):
        resultado, prova = self.avaliar(observacoes)
        self.assertEqual(resultado["estado"], "PENDENTE_VERIFICACAO", resultado)
        self.assertIn("historico_insuficiente", [m["codigo"] for m in resultado["motivos"]])
        self.assertFalse(prova["verificado"])
        self.assertEqual(prova["diagnostico"]["codigo"], codigo)
        self.assertFalse(resultado["publicacao_autorizada"])
        return resultado

    def queda(self, observacoes=None, **alteracoes):
        observacoes = self.historico() if observacoes is None else observacoes
        anterior = dict(confirmada=True, observado=observacoes[0],
                        enviado_em=(self.agora - timedelta(days=6)).isoformat())
        anterior.update(alteracoes)
        return self.c.avaliar_queda_preco_publicado(self.oferta, anterior, observacoes,
            evidencias=self.evidencias, agora=self.agora, data_operacional=self.t.dia)

    def test_regressao_registro_explicitamente_nao_verificado_nao_comprova_historico(self):
        self.preco_atual(64.9)
        self.t.evidencias["historico"]["dados"]["observacoes"][0]["verificado"] = False
        r = self.t.avaliar()
        self.assertEqual(r["estado"], "PENDENTE_VERIFICACAO", r)
        self.assertIn("historico_insuficiente", [m["codigo"] for m in r["motivos"]])

    def test_regressao_duplicata_nao_e_aceita_em_historico_de_dois_dias(self):
        registros = self.t.evidencias["historico"]["dados"]["observacoes"]
        registros.append(copy.deepcopy(registros[0]))
        self.preco_atual(64.9)
        r = self.t.avaliar()
        self.assertEqual(r["estado"], "PENDENTE_VERIFICACAO", r)
        self.assertIn("historico_insuficiente", [m["codigo"] for m in r["motivos"]])

    def test_snapshot_observado_nao_e_comercialmente_verificado(self):
        s = self.snapshot(0, 119.9, verificado=False)
        self.assertEqual((s["grau_verificacao"], s["fonte"]), ("OBSERVADO", "products/items"))
        self.assertFalse(s["verificado"])
        self.assertFalse(s["variacao_verificada"])
        self.assertIsNone(s["variation_id"])

    def test_snapshot_verificado_reutiliza_detalhes_e_reputacao(self):
        s = self.snapshot(0, 119.9)
        self.assertTrue(s["verificado"])
        self.assertTrue(s["variacao_verificada"])
        self.assertEqual((s["grau_verificacao"], s["fonte"]), ("COMERCIAL_VERIFICADO", "items"))
        self.assertEqual((s["price"], s["currency_id"], s["seller_id"]), (119.9, "BRL", 123456))
        self.assertEqual(s["observado_em"], self.agora.isoformat())
        self.assertRegex(s["observacao_id"], r"^[0-9a-f]{64}$")

    def test_flags_da_oferta_nao_criam_verificacao(self):
        self.oferta.update(verificado=True, validacao_comercial="APROVADA", aprovacao_humana=True)
        s = self.c.criar_observacao_preco(self.oferta, agora=self.agora)
        self.assertFalse(s["verificado"])

    def test_estoque_ou_reputacao_ausentes_nao_criam_snapshot_verificado(self):
        for nome, campo in (("item", "available_quantity"), ("vendedor", "seller_reputation")):
            provas = copy.deepcopy(self.evidencias)
            del provas[nome]["dados"][campo]
            with self.subTest(campo=campo):
                s = self.c.criar_observacao_preco(self.oferta, evidencias=provas, agora=self.agora)
                self.assertFalse(s["verificado"])

    def test_variacao_ambigua_continua_apenas_observada(self):
        self.oferta["variacao"]["id"] = 77
        self.evidencias["item"]["dados"]["variations"] = [{"id": 77}]
        s = self.c.criar_observacao_preco(self.oferta, evidencias=self.evidencias, agora=self.agora)
        self.assertEqual(s["variation_id"], 77)
        self.assertFalse(s["variacao_verificada"])
        self.assertFalse(s["verificado"])

    def test_historico_valido_reutiliza_triagem_sem_aprovar(self):
        r, prova = self.avaliar(self.historico())
        self.assertTrue(prova["verificado"])
        self.assertEqual(r["estado"], "ELEGIVEL_PARA_APROVACAO", r)
        self.assertAlmostEqual(r["desconto_historico_percentual"], 20.01)
        self.assertFalse(r["aprovacao_humana"])
        self.assertFalse(r["publicacao_autorizada"])

    def test_historico_insuficiente(self):
        for registros in ([], [self.snapshot(7, 149.9)]):
            with self.subTest(quantidade=len(registros)):
                self.pendente(registros, "historico_insuficiente")

    def test_vendedor_diferente_nao_e_comparavel(self):
        registros = self.historico()
        registros[0]["seller_id"] = 999999
        self.pendente(registros, "observacao_incompativel")

    def test_variacao_diferente_nao_e_comparavel(self):
        registros = self.historico()
        registros[0]["variation_id"] = 77
        self.pendente(registros, "observacao_incompativel")

    def test_produto_ou_anuncio_diferentes_nao_sao_comparaveis(self):
        for campo in ("product_id", "item_id"):
            registros = self.historico()
            registros[0][campo] = "MLB999999999"
            with self.subTest(campo=campo):
                self.pendente(registros, "observacao_incompativel")

    def test_observacoes_duplicadas_sao_rejeitadas(self):
        registros = self.historico()
        registros.append(copy.deepcopy(registros[0]))
        self.pendente(registros, "observacao_duplicada")

    def test_identidade_da_observacao_independe_de_preco_e_offset_utc(self):
        a = self.snapshot(7, 149.9)
        b = self.snapshot(7, 140, instante=(self.agora - timedelta(days=7)).astimezone(timezone(timedelta(hours=-4))))
        self.assertEqual(a["observacao_id"], b["observacao_id"])
        self.pendente([a, b, self.snapshot(2, 159.9)], "observacao_duplicada")

    def test_preco_antigo_fora_de_trinta_dias(self):
        self.pendente([self.snapshot(31, 149.9), self.snapshot(2, 159.9)], "observacao_fora_da_janela")

    def test_preco_futuro_ou_simultaneo_nao_e_historico(self):
        for dias in (-1, 0):
            with self.subTest(dias=dias):
                self.pendente([self.snapshot(7, 149.9), self.snapshot(dias, 159.9)], "observacao_fora_da_janela")

    def test_dois_dias_sem_intervalo_de_vinte_quatro_horas_nao_bastam(self):
        base = self.agora.replace(day=10, hour=23, minute=59)
        self.pendente([self.snapshot(0, 149.9, instante=base),
                       self.snapshot(0, 159.9, instante=base + timedelta(minutes=2))], "historico_insuficiente")

    def test_precos_iguais_ou_maiores_nao_sao_desconto(self):
        for preco in (149.9, 169.9):
            self.preco_atual(preco)
            r, prova = self.avaliar(self.historico())
            with self.subTest(preco=preco):
                self.assertTrue(prova["verificado"])
                self.assertEqual(r["estado"], "REJEITADA", r)
                self.assertIn("desconto_nao_comprovado", [m["codigo"] for m in r["motivos"]])
                self.assertIsNone(r["desconto_historico_percentual"])

    def test_moeda_alterada_nao_e_comparavel(self):
        registros = self.historico()
        registros[0]["currency_id"] = "USD"
        self.pendente(registros, "observacao_incompativel")

    def test_preco_apenas_observado_nao_vira_historico_confiavel(self):
        self.pendente([self.snapshot(7, 149.9, verificado=False), self.snapshot(2, 159.9)], "observacao_nao_verificada")

    def test_adapter_nao_promove_linhas_legadas_sem_proveniencia(self):
        registros = copy.deepcopy(self.evidencias["historico"]["dados"]["observacoes"])
        self.pendente(registros, "observacao_nao_verificada")

    def test_id_adulterado_ou_flag_inteira_nao_e_aceito(self):
        for campo, valor, codigo in (("observacao_id", "0" * 64, "observacao_id_invalido"),
                                     ("verificado", 1, "observacao_nao_verificada")):
            registros = self.historico()
            registros[0][campo] = valor
            with self.subTest(campo=campo):
                self.pendente(registros, codigo)

    def test_queda_14990_para_11990_e_identificada_sem_republicar(self):
        r = self.queda()
        self.assertTrue(r["queda_preco_identificada"], r)
        self.assertEqual((r["queda_reais"], r["queda_percentual"]), (30.0, 20.01))
        self.assertTrue(r["historico_confiavel"])
        self.assertFalse(r["republicacao_autorizada"])
        self.assertFalse(r["aprovacao_humana"])
        self.assertFalse(r["publicacao_autorizada"])
        self.assertIn("nova_aprovacao_preco_mensagem_destino", r["requisitos_republicacao"])
        self.assertIn("deduplicacao_e_intervalo", r["requisitos_republicacao"])
        self.assertIn("link_afiliado_validado", r["requisitos_republicacao"])

    def test_oferta_ja_publicada_nao_contorna_deduplicacao(self):
        self.evidencias["deduplicacao"]["dados"]["ja_existe"] = True
        r = self.queda()
        self.assertTrue(r["queda_preco_identificada"])
        self.assertEqual(r["triagem_comercial"]["estado"], "REJEITADA")
        self.assertIn("oferta_duplicada", [m["codigo"] for m in r["triagem_comercial"]["motivos"]])
        self.assertFalse(r["republicacao_autorizada"])

    def test_publicacao_anterior_nao_confirmada_nao_comprova_queda_publicada(self):
        r = self.queda(confirmada=False)
        self.assertFalse(r["queda_preco_identificada"])
        self.assertEqual(r["motivo"], "publicacao_anterior_nao_confirmada")

    def test_preco_atual_sem_evidencias_nao_comprova_queda(self):
        registros = self.historico()
        del self.evidencias["vendedor"]
        r = self.queda(registros)
        self.assertFalse(r["queda_preco_identificada"])
        self.assertEqual(r["motivo"], "preco_atual_nao_verificado")
        self.assertEqual(r["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")

    def test_publicacao_com_preco_igual_ou_menor_nao_indica_queda(self):
        for preco in (149.9, 169.9):
            self.preco_atual(preco)
            with self.subTest(preco=preco):
                r = self.queda()
                self.assertFalse(r["queda_preco_identificada"])
                self.assertEqual(r["motivo"], "preco_sem_queda")
                self.assertFalse(r["republicacao_autorizada"])

    def test_queda_frente_publicacao_nao_ignora_menor_preco_historico(self):
        r = self.queda([self.snapshot(7, 149.9), self.snapshot(2, 109.9)])
        self.assertTrue(r["queda_preco_identificada"])
        self.assertEqual(r["triagem_comercial"]["estado"], "REJEITADA")
        self.assertIn("desconto_nao_comprovado", [m["codigo"] for m in r["triagem_comercial"]["motivos"]])
        self.assertFalse(r["republicacao_autorizada"])

    def test_fonte_ou_grau_desconhecidos_nao_comprovam_historico(self):
        for campo, valor in (("fonte", "origem-desconhecida"), ("grau_verificacao", "desconhecido")):
            registros = self.historico()
            registros[0][campo] = valor
            with self.subTest(campo=campo):
                self.pendente(registros, "observacao_nao_verificada")

    def test_snapshot_utiliza_instante_dos_detalhes_sem_arredondar_preco(self):
        self.evidencias["item"]["consultado_em"] = (self.agora - timedelta(minutes=1)).isoformat()
        s = self.c.criar_observacao_preco(self.oferta, evidencias=self.evidencias, agora=self.agora)
        self.assertTrue(s["verificado"])
        self.assertEqual(s["observado_em"], self.evidencias["item"]["consultado_em"])
        self.evidencias["item"]["dados"]["price"] = 119.905
        s = self.c.criar_observacao_preco(self.oferta, evidencias=self.evidencias, agora=self.agora)
        self.assertFalse(s["verificado"])

    def test_conjunto_excessivo_ou_timestamp_sem_fuso_e_bloqueado(self):
        self.pendente(self.historico() * 501, "historico_insuficiente")
        registros = self.historico()
        registros[0]["observado_em"] = "2026-11-05T17:00:00"
        self.pendente(registros, "observacao_fora_da_janela")

    def test_uma_publicacao_anterior_nao_substitui_dois_dias_de_historico(self):
        r = self.queda([self.snapshot(7, 149.9)])
        self.assertTrue(r["queda_preco_identificada"])
        self.assertFalse(r["historico_confiavel"])
        self.assertEqual(r["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")
        self.assertFalse(r["republicacao_autorizada"])

    def test_publicacao_futura_ou_antes_da_observacao_e_invalida(self):
        for dias in (-1, 8):
            with self.subTest(dias=dias):
                r = self.queda(enviado_em=(self.agora - timedelta(days=dias)).isoformat())
                self.assertFalse(r["queda_preco_identificada"])
                self.assertEqual(r["motivo"], "publicacao_anterior_nao_confirmada")

    def test_snapshot_invalido_falha_com_codigo_fechado(self):
        for campo, valor in (("preco", -1), ("moeda", "USD"), ("vendedor", "123456"),
                              ("observado_em", "texto-privado-ficticio")):
            oferta = dict(self.oferta, **{campo: valor})
            with self.subTest(campo=campo), self.assertRaisesRegex(ValueError, "^observacao_preco_invalida$"):
                self.c.criar_observacao_preco(oferta, agora=self.agora)

    def test_somente_memoria_sem_modificar_entradas_ou_copiar_campos_livres(self):
        registros = self.historico()
        registros[0]["campo_privado"] = "segredo-totalmente-ficticio"
        self.oferta.update(aprovacao_humana=True, publicacao_autorizada=True)
        self.evidencias["aprovacao_humana"] = True
        antes = copy.deepcopy((self.oferta, self.evidencias, registros))
        arquivos = set(self.t.f.raiz.rglob("*"))
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite proibido")) as conectar, \
             patch("httpx.Client.send", side_effect=AssertionError("HTTP proibido")) as enviar:
            r = self.queda(registros)
        conectar.assert_not_called()
        enviar.assert_not_called()
        self.assertEqual((self.oferta, self.evidencias, registros), antes)
        self.assertEqual(set(self.t.f.raiz.rglob("*")), arquivos)
        self.assertNotIn("segredo-totalmente-ficticio", json.dumps(r))
        self.assertFalse(r["publicacao_autorizada"])
        self.assertFalse(r["triagem_comercial"]["aprovacao_humana"])


if __name__ == "__main__":
    unittest.main()

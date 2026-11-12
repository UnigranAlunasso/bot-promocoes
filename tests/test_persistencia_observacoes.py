"""Persistência somente em SQLite temporário, com a barreira offline existente."""
import copy
from datetime import timedelta, timezone
import importlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_historico_ofertas as fixtures


class PersistenciaObservacoesTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HistoricoOfertasTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.raiz = self.f.t.f.raiz
        self.c, self.agora = self.f.c, self.f.agora
        self.oferta, self.evidencias = self.f.oferta, self.f.evidencias
        self.p = importlib.import_module("persistencia_observacoes")

    def capturar(self, repo, dias, preco, *, verificado=True, alteracoes=None, instante=None):
        instante = instante or self.agora - timedelta(days=dias)
        oferta, provas = copy.deepcopy((self.oferta, self.evidencias))
        oferta.update(preco=preco, observado_em=instante.isoformat(), **(alteracoes or {}))
        provas["item"]["dados"].update(id=oferta["item_id"], catalog_product_id=oferta["product_id"],
            seller_id=oferta["vendedor"], price=preco)
        provas["vendedor"]["dados"]["id"] = oferta["vendedor"]
        for prova in provas.values():
            prova["consultado_em"] = instante.isoformat()
        return repo.registrar(oferta, evidencias=provas if verificado else {}, agora=instante)

    def triagem(self, repo):
        provas = dict(self.evidencias)
        provas["historico"] = repo.construir_evidencia(self.oferta, agora=self.agora)
        return self.c.avaliar_oferta_coletada(self.oferta, evidencias=provas,
            agora=self.agora, data_operacional=self.f.t.dia)

    def test_grava_e_reabre_snapshots_sem_perder_campos_ou_booleanos(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.assertTrue(self.capturar(repo, 7, 149.9))
            self.assertTrue(self.capturar(repo, 2, 159.9))
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            registros = repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")
            self.assertEqual(registros, self.f.historico())
            self.assertIs(registros[0]["verificado"], True)
            self.assertIs(registros[0]["variacao_verificada"], True)

    def test_repetir_a_mesma_captura_nao_duplica(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.assertTrue(self.capturar(repo, 7, 149.9))
            self.assertFalse(self.capturar(repo, 7, 149.9))
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.assertFalse(self.capturar(repo, 7, 149.9))
            self.assertEqual(len(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")), 1)

    def test_offset_utc_equivalente_nao_cria_duplicata(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9)
            instante = (self.agora - timedelta(days=7)).astimezone(timezone(timedelta(hours=-4)))
            self.assertFalse(self.capturar(repo, 7, 149.9, instante=instante))

    def test_nova_observacao_real_em_outro_dia_preserva_preco_igual(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.assertTrue(self.capturar(repo, 7, 149.9))
            self.assertTrue(self.capturar(repo, 2, 149.9))
            registros = repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")
            self.assertEqual(len(registros), 2)
            self.assertNotEqual(registros[0]["observacao_id"], registros[1]["observacao_id"])

    def test_mesma_captura_com_preco_diferente_falha_sem_sobrescrever(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9)
            with self.assertRaisesRegex(ValueError, "^observacao_conflitante$"):
                self.capturar(repo, 7, 199.9)
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            registros = repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")
            self.assertEqual(len(registros), 1)
            self.assertEqual(registros[0]["price"], 149.9)

    def test_observado_nao_e_promovido_por_upsert(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9, verificado=False)
            with self.assertRaisesRegex(ValueError, "^observacao_conflitante$"):
                self.capturar(repo, 7, 149.9, verificado=True)
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.assertEqual(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO"), [])
            observado = repo.listar(self.oferta, grau_verificacao="OBSERVADO")
            self.assertEqual(len(observado), 1)
            self.assertIs(observado[0]["verificado"], False)

    def test_evidencia_posterior_cria_nova_captura_sem_alterar_observado(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9, verificado=False)
            self.capturar(repo, 2, 149.9, verificado=True)
            self.assertEqual(len(repo.listar(self.oferta, grau_verificacao="OBSERVADO")), 1)
            self.assertEqual(len(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")), 1)

    def test_historico_apenas_observado_permanece_pendente(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9, verificado=False)
            self.capturar(repo, 2, 159.9, verificado=False)
            self.assertFalse(repo.construir_evidencia(self.oferta, agora=self.agora)["verificado"])
            r = self.triagem(repo)
        self.assertEqual(r["estado"], "PENDENTE_VERIFICACAO")
        self.assertIn("historico_insuficiente", [m["codigo"] for m in r["motivos"]])
        self.assertFalse(r["publicacao_autorizada"])

    def test_historico_verificado_reutiliza_triagem_e_nao_autoriza_envio(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9)
            self.capturar(repo, 2, 159.9)
            self.capturar(repo, 1, 109.9, verificado=False)
            prova = repo.construir_evidencia(self.oferta, agora=self.agora)
            self.assertEqual(len(prova["dados"]["observacoes"]), 2)
            r = self.triagem(repo)
            anterior = dict(confirmada=True, observado=prova["dados"]["observacoes"][0],
                enviado_em=(self.agora - timedelta(days=6)).isoformat())
            queda = self.c.avaliar_queda_preco_publicado(self.oferta, anterior, prova["dados"]["observacoes"],
                evidencias=self.evidencias, agora=self.agora, data_operacional=self.f.t.dia)
        self.assertEqual(r["estado"], "ELEGIVEL_PARA_APROVACAO", r)
        self.assertEqual(r["desconto_historico_percentual"], 20.01)
        self.assertFalse(r["aprovacao_humana"])
        self.assertFalse(r["publicacao_autorizada"])
        self.assertFalse(queda["republicacao_autorizada"])

    def test_identidades_e_variacoes_diferentes_nao_se_misturam(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9, verificado=False)
            for alteracao in ({"item_id": "MLB9991"}, {"product_id": "MLB9992"},
                              {"vendedor": 9993}, {"variacao": {"id": 9994}}):
                self.capturar(repo, 2, 159.9, verificado=False, alteracoes=alteracao)
            registros = repo.listar(self.oferta, grau_verificacao="OBSERVADO")
            self.assertEqual(len(registros), 1)
            self.assertEqual(registros[0]["item_id"], self.oferta["item_id"])
            self.assertFalse(repo.construir_evidencia(self.oferta, agora=self.agora)["verificado"])

    def test_consulta_historica_limita_janela_e_exclui_presente_e_futuro(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            for dias, preco in ((31, 90), (7, 149.9), (2, 159.9), (0, 119.9), (-1, 80)):
                self.capturar(repo, dias, preco)
            prova = repo.construir_evidencia(self.oferta, agora=self.agora)
            self.assertTrue(prova["verificado"])
            self.assertEqual([r["price"] for r in prova["dados"]["observacoes"]], [149.9, 159.9])

    def test_uma_verificada_e_varias_observadas_nao_bastam(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9)
            self.capturar(repo, 2, 159.9, verificado=False)
            self.assertEqual(self.triagem(repo)["estado"], "PENDENTE_VERIFICACAO")

    def test_diretorio_do_projeto_e_recusado_antes_de_conectar(self):
        with patch("sqlite3.connect", side_effect=AssertionError("Não conectar")) as conectar:
            with self.assertRaisesRegex(ValueError, "^diretorio_teste_invalido$"):
                with self.p.abrir_historico_isolado(Path(__file__).resolve().parent.parent):
                    self.fail("Destino operacional não pode abrir")
        conectar.assert_not_called()

    def test_grau_desconhecido_nao_vira_consulta_de_todos_os_registros(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9, verificado=False)
            with self.assertRaisesRegex(ValueError, "^grau_verificacao_invalido$"):
                repo.listar(self.oferta, grau_verificacao="TODOS")

    def test_flags_livres_e_campos_privados_nao_sao_persistidos(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9, verificado=False, alteracoes={"verificado": True,
                "grau_verificacao": "COMERCIAL_VERIFICADO", "aprovacao_humana": True,
                "publicacao_autorizada": True, "campo_privado": "segredo-inteiramente-ficticio"})
            self.assertEqual(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO"), [])
            registro = repo.listar(self.oferta, grau_verificacao="OBSERVADO")[0]
            self.assertEqual(registro["grau_verificacao"], "OBSERVADO")
            self.assertNotIn("campo_privado", registro)
            self.assertNotIn("aprovacao_humana", registro)
            self.assertNotIn("publicacao_autorizada", registro)

    def test_import_e_operacoes_nao_usam_rede_ou_modulos_operacionais(self):
        proibidos = {"banco", "historico_preco", "fila_publicacao", "renovar_token",
                     "publicador_telegram", "enviar_wpp", "orquestrador"}
        antes = proibidos.intersection(sys.modules)
        with patch("sqlite3.connect", side_effect=AssertionError("Import sem banco")):
            importlib.reload(self.p)
        with patch("httpx.Client.send", side_effect=AssertionError("Sem rede")) as enviar:
            with self.p.abrir_historico_isolado(self.raiz) as repo:
                self.capturar(repo, 7, 149.9)
                self.assertEqual(self.triagem(repo)["estado"], "PENDENTE_VERIFICACAO")
        enviar.assert_not_called()
        self.assertEqual(proibidos.intersection(sys.modules), antes)
        self.assertEqual({p.name for p in self.raiz.iterdir()}, {"observacoes_precos.sqlite3"})


if __name__ == "__main__":
    unittest.main()

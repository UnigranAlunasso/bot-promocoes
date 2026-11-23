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

    def test_pacote_comercial_junta_provas_e_historico_sem_flags_ou_provas_externas(self):
        oferta, provas = copy.deepcopy((self.oferta, self.evidencias))
        oferta.update(aprovacao_humana=True, publicacao_autorizada=True, campo_privado="nao-copiar-ficticio")
        antes = copy.deepcopy((oferta, provas))
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9)
            self.capturar(repo, 2, 159.9)
            pacote = repo.preparar_pacote_comercial(oferta, evidencias=provas, agora=self.agora)
            self.assertEqual(set(pacote), {"oferta", "evidencias"})
            self.assertEqual(set(pacote["evidencias"]), {"item", "vendedor", "historico"})
            self.assertEqual(len(pacote["evidencias"]["historico"]["dados"]["observacoes"]), 2)
            self.assertEqual(len(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")), 3)
            self.assertNotIn("aprovacao_humana", pacote["oferta"])
            self.assertNotIn("publicacao_autorizada", pacote["oferta"])
            self.assertNotIn("campo_privado", pacote["oferta"])
            dedup = copy.deepcopy(self.evidencias["deduplicacao"])
            t = self.c.avaliar_oferta_coletada(pacote["oferta"],
                evidencias={**pacote["evidencias"], "deduplicacao": dedup}, agora=self.agora, data_operacional=self.f.t.dia)
            self.assertEqual(t["estado"], "ELEGIVEL_PARA_APROVACAO", t)
            self.assertFalse(t["aprovacao_humana"])
            self.assertFalse(t["publicacao_autorizada"])
        self.assertEqual((oferta, provas), antes)

    def test_pacote_replay_nao_conta_a_captura_atual_como_preco_historico(self):
        provas = copy.deepcopy(self.evidencias)
        provas["item"]["consultado_em"] = (self.agora - timedelta(minutes=1)).isoformat()
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9)
            self.capturar(repo, 2, 159.9)
            a = repo.preparar_pacote_comercial(self.oferta, evidencias=provas, agora=self.agora)
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            b = repo.preparar_pacote_comercial(self.oferta, evidencias=provas, agora=self.agora)
            self.assertEqual(a, b)
            self.assertEqual(b["oferta"]["observado_em"], provas["item"]["consultado_em"])
            self.assertEqual(len(b["evidencias"]["historico"]["dados"]["observacoes"]), 2)
            self.assertEqual(len(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")), 3)

    def test_pacote_incompleto_guarda_so_observado_sem_aceitar_historico_fornecido(self):
        provas = copy.deepcopy(self.evidencias)
        del provas["item"]["dados"]["available_quantity"]
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            pacote = repo.preparar_pacote_comercial(self.oferta, evidencias=provas, agora=self.agora)
            self.assertFalse(pacote["evidencias"]["historico"]["verificado"])
            self.assertEqual(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO"), [])
            self.assertEqual(len(repo.listar(self.oferta, grau_verificacao="OBSERVADO")), 1)
            t = self.c.avaliar_oferta_coletada(pacote["oferta"], evidencias=pacote["evidencias"], agora=self.agora)
            self.assertEqual(t["estado"], "PENDENTE_VERIFICACAO")
            self.assertFalse(t["publicacao_autorizada"])

    def test_pacote_conflitante_faz_rollback_sem_sobrescrever_capturas(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.capturar(repo, 7, 149.9)
            self.capturar(repo, 2, 159.9)
            self.capturar(repo, 0, 199.9)
            antes = repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")
            with self.assertRaisesRegex(ValueError, "^observacao_conflitante$"):
                repo.preparar_pacote_comercial(self.oferta, evidencias=self.evidencias, agora=self.agora)
            self.assertFalse(repo._conexao.in_transaction)
            self.assertEqual(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO"), antes)

    def test_pacote_nao_usa_conexao_pre_aberta_durante_perfil_ativo(self):
        perfil = importlib.import_module("perfil_coleta")
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            sql = []
            repo._conexao.set_trace_callback(sql.append)
            with patch.object(perfil, "obter_perfil", return_value=object()):
                with self.assertRaisesRegex(ValueError, "^persistencia_durante_coleta_bloqueada$"):
                    repo.preparar_pacote_comercial(self.oferta, evidencias=self.evidencias, agora=self.agora)
            self.assertEqual(sql, [])

    def test_pacote_invalido_falha_antes_de_iniciar_transacao(self):
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            sql = []
            repo._conexao.set_trace_callback(sql.append)
            with self.assertRaisesRegex(ValueError, "^observacao_preco_invalida$"):
                repo.preparar_pacote_comercial(dict(self.oferta, preco=-1), evidencias=self.evidencias, agora=self.agora)
            self.assertEqual(sql, [])

    def test_formacao_do_historico_independe_da_fila_e_respeita_vinte_quatro_horas(self):
        primeiro = self.agora - timedelta(days=2)
        # Cada captura usa provas fictícias vigentes naquele instante. Faltar
        # histórico não impede guardá-la; não se reutilizam provas vencidas.
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.assertTrue(self.capturar(repo, 2, 149.9, instante=primeiro))
            registros = repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")
            self.assertEqual(len(registros), 1)
            self.assertIs(registros[0]["verificado"], True)
            self.assertEqual(self.triagem(repo)["estado"], "PENDENTE_VERIFICACAO")

        # Outra execução, outro dia e o mesmo preço. Um vendedor diferente,
        # mesmo com provas completas e preço menor, não completa este histórico.
        with self.p.abrir_historico_isolado(self.raiz) as repo:
            self.assertTrue(self.capturar(repo, 1, 79.9, alteracoes={"vendedor": 654321}))
            outro_vendedor = repo.listar(dict(self.oferta, vendedor=654321), grau_verificacao="COMERCIAL_VERIFICADO")
            self.assertEqual(len(outro_vendedor), 1)  # Exclusão por identidade, não por falta de verificação.
            self.assertEqual(len(repo.listar(self.oferta, grau_verificacao="COMERCIAL_VERIFICADO")), 1)
            self.assertTrue(self.capturar(repo, 1, 149.9,
                instante=primeiro + timedelta(hours=24) - timedelta(seconds=1)))
            self.assertFalse(repo.construir_evidencia(self.oferta, agora=self.agora)["verificado"])
            self.assertEqual(self.triagem(repo)["estado"], "PENDENTE_VERIFICACAO")
            self.assertTrue(self.capturar(repo, 1, 149.9, instante=primeiro + timedelta(hours=24)))
            self.assertFalse(self.capturar(repo, 1, 149.9, instante=primeiro + timedelta(hours=24)))
            prova = repo.construir_evidencia(self.oferta, agora=self.agora)
            self.assertTrue(prova["verificado"])
            self.assertEqual(len(prova["dados"]["observacoes"]), 3)
            self.assertEqual({r["seller_id"] for r in prova["dados"]["observacoes"]}, {self.oferta["vendedor"]})
            self.assertEqual({r["price"] for r in prova["dados"]["observacoes"]}, {149.9})
            r = self.triagem(repo)
            self.assertEqual(r["estado"], "ELEGIVEL_PARA_APROVACAO", r)
            self.assertEqual(r["desconto_historico_percentual"], 20.01)
            self.assertFalse(r["aprovacao_humana"])
            self.assertFalse(r["publicacao_autorizada"])

            # O histórico pronto não substitui as provas atuais do anúncio.
            for nome, campo, motivo in (("item", "available_quantity", "estoque_nao_verificado"),
                    ("vendedor", "seller_reputation", "vendedor_nao_verificado"),
                    ("item", "id", "item_nao_verificado")):
                with self.subTest(campo=campo):
                    provas = copy.deepcopy(self.evidencias)
                    provas["historico"] = prova
                    del provas[nome]["dados"][campo]
                    bloqueada = self.c.avaliar_oferta_coletada(self.oferta, evidencias=provas,
                        agora=self.agora, data_operacional=self.f.t.dia)
                    self.assertEqual(bloqueada["estado"], "PENDENTE_VERIFICACAO", bloqueada)
                    self.assertIn(motivo, [m["codigo"] for m in bloqueada["motivos"]])
                    self.assertFalse(bloqueada["publicacao_autorizada"])

        self.assertEqual({p.name for p in self.raiz.iterdir()}, {"observacoes_precos.sqlite3"})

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

    def test_projeto_dentro_de_temporarios_tambem_e_recusado(self):
        projeto = Path(__file__).resolve().parent.parent
        with patch.object(self.p.tempfile, "gettempdir", return_value=str(projeto.parent.parent)):
            with patch("sqlite3.connect", side_effect=AssertionError("Nao conectar")) as conectar:
                for destino in (projeto, projeto / "app", projeto.parent):
                    with self.subTest(destino=destino):
                        with self.assertRaisesRegex(ValueError, "^diretorio_teste_invalido$"):
                            with self.p.abrir_historico_isolado(destino):
                                self.fail("Destino do projeto nao pode abrir")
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

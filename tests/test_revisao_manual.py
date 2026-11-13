"""Revisão de candidatos fictícios, com barreiras anteriores aos imports."""
import copy
import contextlib
import importlib
import io
import sqlite3
import unittest
from unittest.mock import patch

import test_homologacao_coleta as fixtures


class RevisaoManualTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.m = importlib.import_module("revisao_manual")
        self.fila = self.m.FilaRevisao()
        self.oferta = dict(nome="Fone fictício", preco=100.0, moeda="BRL", product_id="MLB100",
            item_id="MLB500", vendedor=100, observado_em="2026-11-13T12:00:00+00:00")
        self.id = self.fila.adicionar(self.oferta)

    def decidir(self, acao="APROVAR MANUALMENTE", **kw):
        ficha = self.fila.ficha(self.id)
        return self.fila.decidir(self.id, acao, contexto=ficha["contexto"],
            confirmacao=f"{acao} {self.id}", conferencias={k: True for k in self.m.CONFERENCIAS}, **kw)

    def test_sem_historico_ou_vendedor_verificado_permanece_candidato(self):
        ficha = self.fila.ficha(self.id)
        self.assertEqual(ficha["estado"], "CANDIDATO_PENDENTE_REVISAO")
        self.assertIn("historico", ficha["nao_verificado"])
        self.assertIn("reputacao", ficha["nao_verificado"])
        self.assertFalse(ficha["publicacao_autorizada"])

    def test_aprovacao_individual_e_declaracao_sem_promocao_comercial(self):
        ficha = self.decidir(observacoes="Conferência fictícia")
        self.assertEqual(ficha["estado"], "APROVADO_MANUALMENTE")
        self.assertEqual(ficha["decisoes"][0]["origem"], "DECLARACAO_HUMANA")
        self.assertEqual(ficha["grau_verificacao"], "OBSERVADO")
        self.assertFalse(ficha["publicacao_autorizada"])
        self.assertFalse(ficha["comercial_verificado"])
        self.assertNotIn("desconto_percentual", ficha)

    def test_rejeitar_e_aguardar_registram_decisoes(self):
        for acao, estado in (("REJEITAR", "REJEITADO_MANUALMENTE"),
                             ("AGUARDAR", "CANDIDATO_PENDENTE_REVISAO")):
            self.assertEqual(self.decidir(acao)["estado"], estado)
        self.assertEqual(len(self.fila.ficha(self.id)["decisoes"]), 2)

    def test_sem_confirmacao_ou_confirmacao_coletiva_nao_aprova(self):
        for confirmacao in ("", "SIM", "APROVAR TODOS", "APROVAR MANUALMENTE 2"):
            with self.assertRaises(ValueError):
                self.fila.decidir(self.id, "APROVAR MANUALMENTE", contexto=self.fila.ficha(self.id)["contexto"],
                    confirmacao=confirmacao, conferencias={k: True for k in self.m.CONFERENCIAS})
        self.assertEqual(self.fila.ficha(self.id)["decisoes"], [])

    def test_aprovacao_exige_todas_conferencias_individuais(self):
        with self.assertRaises(ValueError):
            self.fila.decidir(self.id, "APROVAR MANUALMENTE", contexto=self.fila.ficha(self.id)["contexto"],
                confirmacao="APROVAR MANUALMENTE 1", conferencias={"preco": True})

    def test_alteracao_de_contexto_invalida_aprovacao_e_decisao_antiga(self):
        for campo, valor in (("preco", 90), ("item_id", "MLB501"), ("vendedor", 101)):
            self.decidir()
            antiga = self.fila.ficha(self.id)
            atual = self.fila.atualizar(self.id, {**self.oferta, campo: valor})
            self.assertEqual(atual["estado"], "CANDIDATO_PENDENTE_REVISAO")
            with self.assertRaises(ValueError):
                self.fila.decidir(self.id, "APROVAR MANUALMENTE", contexto=antiga["contexto"],
                    confirmacao="APROVAR MANUALMENTE 1", conferencias={k: True for k in self.m.CONFERENCIAS})
            self.fila.atualizar(self.id, self.oferta)

    def test_flags_da_oferta_e_mutacao_da_ficha_nao_viram_evidencia(self):
        self.fila.atualizar(self.id, {**self.oferta, "verificado": True, "grau_verificacao": "COMERCIAL_VERIFICADO",
            "publicacao_autorizada": True, "historico": {"verificado": True}, "url": "https://example.invalid/?token=falso"})
        ficha = self.decidir()
        ficha["publicacao_autorizada"] = True
        ficha["decisoes"].clear()
        atual = self.fila.ficha(self.id)
        self.assertFalse(atual["publicacao_autorizada"])
        self.assertEqual(len(atual["decisoes"]), 1)
        self.assertNotIn("token=", str(atual))

    def test_resultado_do_coletor_reutilizado_sem_fila_operacional(self):
        resultado = self.f.executar()
        ids = self.fila.adicionar_coleta(resultado)
        self.assertEqual(len(ids), 3)
        for id in ids:
            self.assertEqual(self.fila.ficha(id)["estado"], "CANDIDATO_PENDENTE_REVISAO")
        self.assertEqual(list(self.f.raiz.iterdir()), [])

    def test_valor_invalido_nao_e_candidato_e_identidade_ausente_fica_explicita(self):
        for preco in (-1, float("nan"), True):
            with self.assertRaises(ValueError): self.fila.adicionar({**self.oferta, "preco": preco})
        id = self.fila.adicionar(dict(nome="Sem identidade fictício", preco=10, moeda="BRL"))
        self.assertIsNone(self.fila.ficha(id)["oferta"]["url"])

    def test_declaracao_manual_nao_satisfaz_triagem_existente(self):
        oferta = copy.deepcopy(self.oferta)
        oferta.update(self.decidir())
        from ofertas_catalogo import avaliar_oferta_coletada
        triagem = avaliar_oferta_coletada(oferta)
        self.assertNotEqual(triagem["estado"], "ELEGIVEL_PARA_APROVACAO")

    def test_sem_aprovacao_e_com_aprovacao_manual_trava_operacional_continua_bloqueada(self):
        from validacao_comercial import avaliar_contexto
        with contextlib.closing(sqlite3.connect(self.f.raiz / "sintetico.sqlite3")) as con:
            for aprovado in (False, True):
                if aprovado: self.decidir()
                ok, motivo, contexto = avaliar_contexto(con, product_id="MLB100", item_id="MLB500",
                    produto="Fone fictício", preco=100, data_operacional="2026-11-13")
                self.assertFalse(ok)
                self.assertIn("evidencias_comerciais_ausentes", motivo)
                self.assertIsNone(contexto)

    def test_ensaio_cli_visivel_sem_rede_ou_persistencia(self):
        for acao in ("APROVAR MANUALMENTE", "REJEITAR", "AGUARDAR"):
            entradas = [acao] + (["SIM"] * len(self.m.CONFERENCIAS) if acao == "APROVAR MANUALMENTE" else [])
            entradas += ["Observação fictícia não ecoada", f"{acao} 1"]
            with patch("builtins.input", side_effect=entradas), contextlib.redirect_stdout(io.StringIO()) as saida:
                self.assertEqual(self.m.main(["--ensaio"]), 0)
            self.assertNotIn("Observação fictícia não ecoada", saida.getvalue())
            self.assertIn('"publicacao_autorizada": false', saida.getvalue())
        self.assertEqual(list(self.f.raiz.iterdir()), [])

    def test_link_declarado_anexado_continua_pendente_sem_comissao(self):
        self.fila.atualizar(self.id, {**self.oferta, "product_id": "MLB900001", "item_id": "MLB900002"})
        ficha = self.fila.ficha(self.id)
        r = self.fila.anexar_link_declarado(self.id, ' "https://meli.la/FICTICIO" ', contexto=ficha["contexto"],
            geracao_oficial_declarada=True)
        self.assertEqual(r["afiliado"]["link_curto"], "https://meli.la/FICTICIO")
        self.assertEqual(r["afiliado"]["estado"], "PENDENTE_VERIFICACAO")
        self.assertEqual(r["afiliado"]["origem"], "DECLARACAO_HUMANA")
        self.assertFalse(r["afiliado"]["comissao_comprovada"])
        self.assertFalse(r["publicacao_autorizada"])
        self.assertEqual(list(self.f.raiz.iterdir()), [])

    def test_link_de_anuncio_divergente_nao_substitui_link_da_ficha(self):
        self.fila.atualizar(self.id, {**self.oferta, "product_id": "MLB900001", "item_id": "MLB900002"})
        with self.assertRaises(ValueError):
            self.fila.anexar_link_declarado(self.id, "https://meli.la/FICTICIO",
                contexto=self.fila.ficha(self.id)["contexto"],
                destino_observado="https://www.mercadolivre.com.br/p/MLB900001?wid=MLB900003")
        self.assertIsNone(self.fila.ficha(self.id)["afiliado"])

    def test_link_novo_exige_nova_revisao_e_mudanca_de_preco_descarta_vinculo(self):
        oferta = {**self.oferta, "product_id": "MLB900001", "item_id": "MLB900002"}
        self.fila.atualizar(self.id, oferta)
        aprovada = self.decidir()
        ficha = self.fila.anexar_link_declarado(self.id, "https://meli.la/FICTICIO", contexto=aprovada["contexto"])
        self.assertEqual(ficha["estado"], "CANDIDATO_PENDENTE_REVISAO")
        self.assertNotEqual(ficha["contexto"], aprovada["contexto"])
        with self.assertRaises(ValueError):
            self.fila.anexar_link_declarado(self.id, "https://meli.la/OUTRO", contexto=aprovada["contexto"])
        self.assertIsNone(self.fila.atualizar(self.id, {**oferta, "preco": 90})["afiliado"])


if __name__ == "__main__":
    unittest.main()

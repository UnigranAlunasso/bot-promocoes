"""Somente links fictícios, rede bloqueada e SQLite temporário."""
from copy import deepcopy
import contextlib
import importlib
import io
import json
import sqlite3
import sys
import unittest
from unittest.mock import patch
import test_revisao_persistente as fixtures


class AfiliadosLoteTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.RevisaoPersistenteTest()
        self.f.setUp()  # Barreira de segredos, rede, subprocessos e SQLite antes dos imports.
        self.addCleanup(self.f.doCleanups)
        self.fila = self.f.abrir()
        self.m = importlib.import_module("afiliados_lote")
        self.ids = [self.fila.adicionar({**self.f.oferta, "item_id": f"MLB90000{n}"}) for n in (2, 3)]

    def lote(self):
        lote = self.m.preparar_lote(self.fila)
        for linha in lote["links"]:
            linha.update(link_curto="https://meli.la/FICTICIO" + str(linha["id"]),
                destino_observado=linha["oferta"]["url"], geracao_oficial_declarada=True)
        return lote

    def test_fluxo_coletor_lote_importacao_reinicio_sem_aprovacao(self):
        lote = self.lote()
        self.assertEqual(self.fila.importar_links_lote(lote)["importados"], 2)
        fichas = self.f.abrir().listar()
        self.assertEqual(len(fichas), 2)
        self.assertTrue(all(f["afiliado"]["origem"] == "DECLARACAO_HUMANA" for f in fichas))
        self.assertTrue(all(not f["afiliado"]["comissao_comprovada"] and not f["publicacao_autorizada"] for f in fichas))
        self.assertEqual(self.m.preparar_lote(self.f.abrir())["links"], [])

    def test_anuncio_diferente_impede_lote_inteiro(self):
        lote = self.lote()
        lote["links"][1]["destino_observado"] = "https://www.mercadolivre.com.br/p/MLB900001?wid=MLB999999"
        antes = self.fila.listar()
        with self.assertRaisesRegex(ValueError, "destino_afiliado_incompativel"):
            self.fila.importar_links_lote(lote)
        self.assertEqual(self.f.abrir().listar(), antes)

    def test_mesmo_link_para_anuncios_diferentes_bloqueia(self):
        lote = self.lote()
        lote["links"][1]["link_curto"] = lote["links"][0]["link_curto"]
        with self.assertRaisesRegex(ValueError, "reutilizado"):
            self.fila.importar_links_lote(lote)
        self.assertTrue(all(f["afiliado"] is None for f in self.fila.listar()))

    def test_mudanca_de_preco_vendedor_variacao_ou_link_invalida_contexto(self):
        for campo, valor in (("preco", 99), ("vendedor", 200), ("variacao", {"id": 55})):
            with self.subTest(campo=campo):
                lote = self.lote()
                original = deepcopy(self.f.oferta)
                self.fila.atualizar(self.ids[0], {**original, campo: valor})
                with self.assertRaisesRegex(ValueError, "desatualizado"):
                    self.fila.importar_links_lote(lote)
                self.fila.atualizar(self.ids[0], original)

    def test_importar_link_remove_aprovacao_mas_nao_apaga_decisao(self):
        self.f.aprovar(self.fila, self.ids[0])
        self.fila.importar_links_lote(self.lote())
        f = self.fila.ficha(self.ids[0])
        self.assertEqual(f["estado"], self.f.m.PENDENTE)
        self.assertEqual(len(f["decisoes"]), 1)

    def test_replay_nao_duplica_e_exige_contexto_atual(self):
        lote = self.lote()
        self.fila.importar_links_lote(lote)
        antes = self.fila.listar()
        with self.assertRaisesRegex(ValueError, "desatualizado"):
            self.fila.importar_links_lote(lote)
        self.assertEqual(self.fila.listar(), antes)

    def test_sem_declaracao_oficial_nao_importa(self):
        lote = self.lote()
        lote["links"][0]["geracao_oficial_declarada"] = False
        with self.assertRaisesRegex(ValueError, "linha_afiliado"):
            self.fila.importar_links_lote(lote)

    def test_produto_sem_item_no_destino_continua_pendente_e_nao_prova_identidade(self):
        lote = self.lote()
        lote["links"][0]["destino_observado"] = "https://www.mercadolivre.com.br/p/MLB900001"
        self.fila.importar_links_lote(lote)
        a = self.fila.ficha(self.ids[0])["afiliado"]
        self.assertEqual(a["estado"], "PENDENTE_VERIFICACAO")
        self.assertFalse(a["anuncio_especifico_comprovado"])

    def test_invalidos_duplicados_e_campos_desconhecidos_nao_alteram_fila(self):
        antes = self.fila.listar()
        for alterar in (lambda l: l["links"].append(deepcopy(l["links"][0])),
                lambda l: l["links"][0].update(token="FICTICIO_PROIBIDO"),
                lambda l: l["links"][0].update(link_curto="https://evil.invalid/FICTICIO"),
                lambda l: l["links"][0].update(destino_observado="https://mercadolivre.com.br/social/ficticio")):
            lote = self.lote()
            alterar(lote)
            with self.assertRaises(ValueError): self.fila.importar_links_lote(lote)
            self.assertEqual(self.fila.listar(), antes)

    def test_rollback_delete_wal(self):
        for modo in ("DELETE", "WAL"):
            with contextlib.closing(sqlite3.connect(self.fila._repositorio.banco)) as con:
                con.execute("PRAGMA journal_mode=" + modo)
            lote = self.lote()
            lote["links"][1]["link_curto"] = "invalido"
            antes = self.fila.listar()
            with self.assertRaises(ValueError): self.fila.importar_links_lote(lote)
            self.assertEqual(self.f.abrir().listar(), antes)

    def test_cli_json_publico_sem_importar_gerador_operacional(self):
        entrada = io.TextIOWrapper(io.BytesIO(json.dumps(self.lote()).encode()), encoding="utf-8")
        with patch.object(sys, "stdin", entrada), contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.m.main(["importar", "--diretorio-revisao", str(self.f.diretorio)]), 0)
        self.assertFalse(json.loads(saida.getvalue())["publicacao_autorizada"])
        self.assertNotIn("afiliado", sys.modules)


if __name__ == "__main__": unittest.main()

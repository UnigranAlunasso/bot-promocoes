"""Conferência de afiliados sem gerar links, rede ou dados operacionais."""
import copy
import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock
from unittest.mock import patch

import test_ciclo_completo as fixtures
from suporte_publicacao_isolada import instalar_barreira

APP = Path(__file__).resolve().parents[1] / "app"
LINK = "https://meli.la/TESTE_NAO_USAR"
TAG = "etiqueta-exclusivamente-sintetica"


class ProvaAfiliadoLegadaTest(unittest.TestCase):
    """Prova persistida real sobre SQLite temporário, sem gerador ou rede reais."""
    def setUp(self):
        self.c = fixtures.CicloCompletoTest()
        self.c.setUp()  # Instala barreiras antes dos imports operacionais.
        self.addCleanup(self.c.doCleanups)
        self.c.coletar()
        self.assertTrue(self.c.modulos["afiliado"].salvar_link_afiliado(self.c.fila_id))
        self.origem = self.c.modulos["afiliado"].montar_pagina_produto(fixtures.PRODUCT_ID, fixtures.ITEM_ID)
        self.processar = self.c.modulos["processar_prontos"]
        self.assertTrue(self.validar()[0])
        self.assertTrue(self.processar.validar_afiliado(self.c.fila_id)[0])

    def alterar(self, **campos):
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            con.execute("UPDATE fila_publicacao SET " + ", ".join(f"{c}=?" for c in campos) + " WHERE id=?",
                        (*campos.values(), self.c.fila_id))
            con.commit()

    def validar(self, mensagem=None):
        return self.c.s.validar_prova_afiliado_fila(self.c.fila_id, LINK, mensagem)

    def exigir_origem_rejeitada(self, origem):
        self.alterar(affiliate_url_destino=origem)
        for validar in (self.validar, lambda: self.processar.validar_afiliado(self.c.fila_id)):
            ok, motivo = validar()
            self.assertFalse(ok)
            self.assertIn("Origin URL da prova incompatível", motivo)
        self.assertEqual(self.c.tentativas, [])
        self.assertEqual(self.c.historicos(), self.c.anteriores)

    def test_item_prefixo_de_outro_nao_confirma_identidade(self):
        self.exigir_origem_rejeitada(self.origem.replace("item_id%3A" + fixtures.ITEM_ID,
                                                          "item_id%3A" + fixtures.ITEM_ID + "9"))

    def test_produto_com_sufixo_nao_confirma_identidade(self):
        self.exigir_origem_rejeitada(self.origem.replace("/p/" + fixtures.PRODUCT_ID,
                                                          "/p/" + fixtures.PRODUCT_ID + "ABC"))

    def test_product_correto_item_divergente(self):
        self.exigir_origem_rejeitada(self.origem.replace(fixtures.ITEM_ID, "MLB900000099"))

    def test_id_em_texto_arbitrario_nao_e_seletor(self):
        self.exigir_origem_rejeitada(self.origem.replace("item_id%3A", "texto_nao_confiavel_item_id%3A"))

    def test_seletores_contraditorios_ou_duplicados(self):
        for extra in ("&wid=MLB900000099", "&pdp_filters=item_id%3AMLB900000099",
                      "&offer_type=BEST_PRICE", "&item_id=MLB900000099"):
            with self.subTest(extra=extra):
                self.exigir_origem_rejeitada(self.origem + extra)

    def test_origem_externa_credenciais_e_porta_incompativel(self):
        for origem in (self.origem.replace("www.mercadolivre.com.br", "example.invalid"),
                       self.origem.replace("https://", "https://usuario:ficticio@"),
                       self.origem.replace(".com.br/", ".com.br:444/")):
            with self.subTest(origem=origem):
                self.exigir_origem_rejeitada(origem)

    def test_curto_social_e_produto_sem_anuncio_nao_sao_prova(self):
        for origem in (LINK, "https://www.mercadolivre.com.br/social/perfil-ficticio",
                       f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}"):
            with self.subTest(origem=origem):
                self.exigir_origem_rejeitada(origem)

    def test_mensagem_com_url_maior_nao_contem_link_exato(self):
        for sufixo in ("OUTRO", "/outro", "?destino=outro", "#outro"):
            with self.subTest(sufixo=sufixo):
                ok, motivo = self.validar("Mensagem sintética. " + LINK + sufixo)
                self.assertFalse(ok)
                self.assertIn("link afiliado validado", motivo)
        self.assertTrue(self.validar("Mensagem sintética.\n" + LINK)[0])

    def test_consultas_sqlite_fecham_mesmo_com_falha_e_nao_expoem_excecao(self):
        for fase in ("cursor", "execute", "fetchone"):
            for modulo, validar in ((self.c.s, self.validar),
                                    (self.processar, lambda: self.processar.validar_afiliado(self.c.fila_id))):
                with self.subTest(fase=fase, modulo=modulo.__name__):
                    con, cursor = Mock(), Mock()
                    con.cursor.return_value = cursor
                    alvo = con.cursor if fase == "cursor" else getattr(cursor, fase)
                    alvo.side_effect = sqlite3.OperationalError("dado-confidencial-ficticio")
                    with patch.object(modulo.sqlite3, "connect", return_value=con):
                        ok, motivo = validar()
                    self.assertFalse(ok)
                    self.assertNotIn("dado-confidencial-ficticio", motivo)
                    con.close.assert_called_once()

    def test_excecao_inesperada_tambem_fecha_conexao(self):
        con = Mock()
        con.cursor.side_effect = RuntimeError("falha sintética")
        with patch.object(self.c.s.sqlite3, "connect", return_value=con):
            with self.assertRaises(RuntimeError):
                self.validar()
        con.close.assert_called_once()

    def test_prova_legada_compativel_e_consulta_sem_gravacoes(self):
        conectar = sqlite3.connect
        with patch.object(self.c.s.sqlite3, "connect", wraps=conectar) as abrir:
            for _ in range(2):
                self.assertTrue(self.validar("Mensagem sintética. " + LINK)[0])
            self.assertTrue(all("mode=ro" in str(c.args[0]) and c.kwargs.get("uri") for c in abrir.call_args_list))
        self.assertEqual(self.c.aprovacoes, [])
        self.assertEqual(self.c.tentativas, [])
        self.assertIsNone(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.c.fila_id,)))

    def test_declaracao_manual_nao_substitui_prova_do_gerador(self):
        self.alterar(affiliate_verificacao_modo="APROVADO_MANUALMENTE")
        ok, motivo = self.validar()
        self.assertFalse(ok)
        self.assertIn("Modo de verificação", motivo)
        self.assertFalse(self.processar.processar_item(self.c.fila_id)[0])
        self.assertEqual((self.c.tentativas, self.c.aprovacoes), ([], []))

    def test_ids_em_parametros_arbitrarios_ou_fragmento_nao_sao_prova(self):
        for origem in (f"https://www.mercadolivre.com.br/?texto=/p/{fixtures.PRODUCT_ID}"
                       f"&anuncio={fixtures.ITEM_ID}",
                       f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}#wid={fixtures.ITEM_ID}"):
            with self.subTest(origem=origem):
                self.exigir_origem_rejeitada(origem)

    def test_caminho_com_dois_produtos_nao_e_inequivoco(self):
        self.exigir_origem_rejeitada(self.origem.replace("?", "/p/MLB900000099?"))

    def test_ids_legados_canonicos_e_slug_de_produto_continuam_aceitos(self):
        origem = "https://www.mercadolivre.com.br/produto-sintetico/p/MLB123?wid=MLB456&pdp_filters=item_id%3AMLB456&offer_type=BEST_PRICE"
        self.alterar(product_id="MLB123", item_id="MLB456", affiliate_product_id="MLB123",
                     affiliate_item_id="MLB456", affiliate_url_destino=origem)
        self.assertTrue(self.validar()[0])
        self.assertTrue(self.processar.validar_afiliado(self.c.fila_id)[0])

    def test_conexao_fornecida_preserva_transacao_em_delete_e_wal(self):
        origem_salva = self.c.linha("SELECT affiliate_url_destino FROM fila_publicacao WHERE id=?",
                                   (self.c.fila_id,))[0]
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo), contextlib.closing(sqlite3.connect(self.c.banco)) as con:
                self.assertEqual(con.execute("PRAGMA journal_mode=" + modo).fetchone()[0].upper(), modo)
                con.execute("BEGIN IMMEDIATE")
                con.execute("UPDATE fila_publicacao SET affiliate_url_destino=? WHERE id=?", (LINK, self.c.fila_id))
                ok, motivo = self.c.s.validar_prova_afiliado_fila(self.c.fila_id, LINK, conexao=con)
                self.assertFalse(ok)
                self.assertIn("Origin URL da prova incompatível", motivo)
                self.assertTrue(con.in_transaction)
                self.assertEqual(con.execute("SELECT affiliate_url_destino FROM fila_publicacao WHERE id=?",
                                             (self.c.fila_id,)).fetchone()[0], LINK)
                con.rollback()
                self.assertTrue(self.c.s.validar_prova_afiliado_fila(self.c.fila_id, LINK, conexao=con)[0])
                self.assertFalse(con.in_transaction)
                self.assertEqual(con.execute("SELECT affiliate_url_destino FROM fila_publicacao WHERE id=?",
                                             (self.c.fila_id,)).fetchone()[0], origem_salva)

    def reservar(self):
        ok, resultado = self.processar.processar_item(self.c.fila_id)
        self.assertTrue(ok, resultado)
        self.c.mensagem_aprovada = resultado["texto"]
        ok, motivo, token = self.c.s.reservar_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                                                       self.c.mensagem_aprovada)
        self.assertTrue(ok, motivo)
        return token

    def test_prova_alterada_apos_reserva_bloqueia_inicio(self):
        token = self.reservar()
        self.alterar(affiliate_url_destino=self.origem.replace(fixtures.ITEM_ID, "MLB900000099"))
        with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
            ok, motivo = self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO, token,
                                                         mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)
        self.assertFalse(ok)
        self.assertIn("Origin URL da prova incompatível", motivo)
        self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?",
                                     (self.c.fila_id,)), ("reservada",))
        self.assertEqual(self.c.tentativas, [])

    def test_prova_alterada_apos_inicio_bloqueia_helper_de_transporte(self):
        token = self.reservar()
        with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
            self.assertTrue(self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO, token,
                             mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)[0])
            self.alterar(affiliate_verificacao_modo="APROVADO_MANUALMENTE")
            with self.assertRaisesRegex(RuntimeError, "Modo de verificação"):
                self.c.modulos["publicador_telegram"].enviar_para_telegram(self.c.mensagem_aprovada,
                    fila_id=self.c.fila_id, token_reserva=token, bloqueio=bloqueio)
        self.assertEqual(self.c.tentativas, [])
        self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?",
                                     (self.c.fila_id,)), ("enviando",))


class ValidacaoAfiliadoOperacionalTest(unittest.TestCase):
    def setUp(self):
        self.c = fixtures.CicloCompletoTest()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.afiliado = self.c.modulos["afiliado"]
        self.dados = dict(short_url="https://meli.la/TESTE_NAO_USAR", id="TESTE_NAO_USAR",
            origin_url=self.afiliado.montar_pagina_produto(fixtures.PRODUCT_ID, fixtures.ITEM_ID),
            tag="etiqueta-exclusivamente-sintetica")

    def validar(self, dados):
        return self.afiliado.validar_resposta_gerador_afiliado(dados, fixtures.PRODUCT_ID, fixtures.ITEM_ID)

    def test_falha_da_automacao_nao_expoe_excecao_livre(self):
        spec = importlib.util.spec_from_file_location("afiliado_auditoria", self.afiliado.__file__)
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)  # Import real sob as barreiras e configuração fictícia do fixture.
        segredo = "credencial-ficticia-em-url-ou-excecao"
        processo = Mock()
        with patch.object(modulo, "localizar_navegador", return_value="browser-ficticio"), \
                patch.object(modulo, "EDGE_AFILIADO_PROFILE", Path(self.c.f.pasta)), \
                patch.object(modulo, "porta_local_livre", return_value=12345), \
                patch.object(modulo.subprocess, "Popen", return_value=processo), \
                patch.object(modulo, "listar_alvos_devtools", side_effect=RuntimeError(segredo)):
            resultado = modulo.requisitar_link_afiliado_no_edge(self.dados["origin_url"])
        self.assertFalse(resultado["sucesso"])
        self.assertNotIn(segredo, str(resultado))
        self.assertEqual(resultado["motivo"], "automacao_afiliado_falhou")
        processo.terminate.assert_called_once()

    def test_destino_longo_contraditorio_ou_externo_nao_e_ignorado(self):
        self.assertTrue(self.validar(self.dados)["valido"])
        for destino in (self.afiliado.montar_pagina_produto(fixtures.PRODUCT_ID, "MLB900000099"),
                        "https://example.invalid/anuncio"):
            with self.subTest(destino=destino):
                dados = {**self.dados, "long_url": destino}
                resultado = self.validar(dados)
                self.assertFalse(resultado["valido"])
                self.assertEqual(resultado["codigo"], "redirecionamento_incompativel")

    def test_url_com_credenciais_ou_origem_http_nao_e_aceita(self):
        for campo, valor in (("short_url", "https://usuario:segredo-ficticio@meli.la/TESTE_NAO_USAR"),
                             ("origin_url", self.dados["origin_url"].replace("https:", "http:"))):
            with self.subTest(campo=campo):
                resultado = self.validar({**self.dados, campo: valor})
                self.assertFalse(resultado["valido"])

    def test_resposta_valida_e_social_legitimo_preservam_api_operacional(self):
        dados = {**self.dados, "long_url": "https://www.mercadolivre.com.br/social/usuario-ficticio"}
        resultado = self.validar(dados)
        self.assertTrue(resultado["valido"])
        self.assertEqual(resultado["modo"], "gerador_edge+origin_item_exato+best_price")
        self.assertEqual(resultado["affiliate_url"], LINK)

    def test_origem_operacional_continua_exigindo_wid_e_best_price(self):
        origem = (f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}"
                  f"?pdp_filters=item_id%3A{fixtures.ITEM_ID}")
        r = self.validar({**self.dados, "origin_url": origem})
        self.assertFalse(r["valido"])
        self.assertEqual(r["codigo"], "origem_incompativel")
        self.assertTrue(self.validar(self.dados)["valido"])

    def test_conferencia_manual_nao_substitui_triagem_ou_aprovacao(self):
        manual = importlib.import_module("homologar_afiliado")
        resultado = manual.avaliar_link_manual(fixtures.PRODUCT_ID, fixtures.ITEM_ID, LINK,
            resultado_geracao={"sucesso": True, "dados": self.dados}, tag_esperada=TAG,
            destino_observado=self.dados["origin_url"])
        self.assertEqual(resultado["estado"], "COMPATIVEL_NA_CONFERENCIA_MANUAL")
        self.assertFalse(resultado["publicacao_autorizada"])
        self.c.preparar()
        comercial = importlib.import_module("validacao_comercial")
        with patch.object(comercial, "obter_evidencias_confiaveis", return_value=None):
            self.assertFalse(self.c.publicar())
        self.assertEqual(self.c.aprovacoes, [])
        self.c.aprovar = False
        self.assertFalse(self.c.publicar())
        self.assertEqual(len(self.c.aprovacoes), 1)
        self.assertEqual(self.c.tentativas, [])
        self.assertEqual(self.c.historicos(), self.c.anteriores)

    def test_percurso_pendente_nao_pode_ser_promovido_a_publicacao(self):
        manual = importlib.import_module("homologar_afiliado")
        r = manual.avaliar_link_manual(fixtures.PRODUCT_ID, fixtures.ITEM_ID, LINK,
            pagina_social_observada="https://www.mercadolivre.com.br/social/perfil-ficticio",
            destino_observado=f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}",
            tag_esperada=TAG, geracao_oficial_declarada=True)
        self.assertEqual(r["estado"], "PENDENTE_VERIFICACAO")
        self.assertTrue(r["produto_declarado_compativel"])
        self.assertFalse(r["anuncio_especifico_comprovado"])
        self.assertFalse(r["publicacao_autorizada"])
        self.assertNotIn("modo", r)
        self.assertNotIn("valido", r)
        # Uma flag manipulada no relatório não é consumida como autorização.
        r["publicacao_autorizada"] = True
        autorizado, motivo = self.c.s.validar_publicacao_real(1, r["estado"],
            "Mensagem exclusivamente sintética. " + LINK, LINK, "telegram", fixtures.DESTINO)
        self.assertFalse(autorizado)
        self.assertIn("status", motivo.lower())
        self.c.edge.assert_not_called()
        self.assertEqual((self.c.aprovacoes, self.c.tentativas), ([], []))
        self.assertEqual(self.c.historicos(), self.c.anteriores)


class ProcessamentoAfiliadoAuditoriaTest(unittest.TestCase):
    def setUp(self):
        self.c = fixtures.CicloCompletoTest()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.c.coletar()
        self.assertTrue(self.c.modulos["afiliado"].salvar_link_afiliado(self.c.fila_id))
        self.p = self.c.modulos["processar_prontos"]

    def test_helper_legado_de_link_curto_reutiliza_barreira_segura(self):
        self.assertTrue(self.p.validar_link_curto(LINK))
        for url in ("https://usuario:ficticio@meli.la/TESTE", "https://meli.la:444/TESTE", "https://meli.la/TESTE?token=ficticio"):
            self.assertFalse(self.p.validar_link_curto(url))

    def test_metadados_fecham_conexao_em_falhas_de_cursor_execute_fetch(self):
        for fase in ("cursor", "execute", "fetchone"):
            con, cursor = Mock(), Mock()
            con.cursor.return_value = cursor
            alvo = con.cursor if fase == "cursor" else getattr(cursor, fase)
            alvo.side_effect = sqlite3.OperationalError("falha-ficticia")
            with self.subTest(fase=fase), patch.object(self.p.sqlite3, "connect", return_value=con):
                with self.assertRaises(sqlite3.Error):
                    self.p.buscar_metadados_titulo(self.c.fila_id)
                con.close.assert_called_once()

    def test_metadados_nao_criam_banco_ausente(self):
        caminho = Path(self.c.f.pasta) / "ausente-sintetico.db"
        with patch.object(self.p, "DB_PATH", caminho), self.assertRaises(FileNotFoundError):
            self.p.buscar_metadados_titulo(self.c.fila_id)
        self.assertFalse(caminho.exists())

    def test_lote_nao_registra_excecao_livre(self):
        saida = io.StringIO()
        with patch.object(self.p, "listar_prontos", return_value=[(self.c.fila_id,)]), \
                patch.object(self.p, "processar_item", side_effect=RuntimeError("segredo-ficticio-em-url")), \
                contextlib.redirect_stdout(saida):
            resultados = self.p.processar_todos()
        self.assertFalse(resultados[0][1])
        self.assertNotIn("segredo-ficticio", str(resultados) + saida.getvalue())

    def test_lote_nao_adiciona_colunas_antes_de_validar_esquema(self):
        caminho = Path(self.c.f.pasta) / "esquema-incompleto-sintetico.db"
        with contextlib.closing(sqlite3.connect(caminho)) as con:
            con.execute("CREATE TABLE fila_publicacao(id INTEGER PRIMARY KEY)")
            antes = con.execute("SELECT sql FROM sqlite_master").fetchall()
        gerar = importlib.import_module("gerar_promocao")
        with patch.object(self.p, "DB_PATH", caminho), patch.object(gerar, "CAMINHO_BANCO", caminho), \
                patch.object(self.c.s, "CAMINHO_BANCO", caminho), patch.object(self.p, "listar_prontos", return_value=[]):
            with self.assertRaises(RuntimeError):
                self.p.processar_todos()
        with contextlib.closing(sqlite3.connect(caminho)) as con:
            self.assertEqual(con.execute("SELECT sql FROM sqlite_master").fetchall(), antes)

    def test_link_trocado_entre_prova_e_busca_nao_chega_a_ia(self):
        buscar = self.p.buscar_promocao
        def trocar(id):
            with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
                con.execute("UPDATE fila_publicacao SET affiliate_url='https://meli.la/OUTRO_SINTETICO' WHERE id=?", (id,))
                con.commit()
            return buscar(id)
        with patch.object(self.p, "buscar_promocao", side_effect=trocar), \
                patch.object(self.p, "gerar_texto", wraps=self.p.gerar_texto) as gerar:
            ok, motivo = self.p.processar_item(self.c.fila_id)
        self.assertFalse(ok)
        gerar.assert_not_called()
        self.assertIn("Contexto do afiliado mudou", motivo)

    def _exigir_bloqueio_apos_geracao(self, mudar):
        gerar = self.p.gerar_texto
        def gerar_e_mudar(promocao):
            resultado = gerar(promocao)
            mudar()
            self.assertTrue(importlib.import_module("validacao_comercial").validar_fila(self.c.banco, self.c.fila_id)[0])
            return resultado
        with patch.object(self.p, "gerar_texto", side_effect=gerar_e_mudar):
            ok, motivo = self.p.processar_item(self.c.fila_id)
        self.assertFalse(ok, motivo)
        self.assertEqual(self.c.linha("SELECT status,mensagem_final FROM fila_publicacao WHERE id=?", (self.c.fila_id,)),
                         ("pronto_publicar", None))
        self.assertEqual(self.c.tentativas, [])
        self.assertEqual(self.c.historicos(), self.c.anteriores)

    def test_preco_muda_apos_ia_nao_persiste_mensagem_antiga(self):
        def mudar():
            pacote = self.c.comercial.registros[(fixtures.PRODUCT_ID, fixtures.ITEM_ID)]
            pacote["oferta"]["preco"] = 110.0
            pacote["evidencias"]["item"]["dados"]["price"] = 110.0
            with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
                con.execute("UPDATE fila_publicacao SET preco=110 WHERE id=?", (self.c.fila_id,))
                con.commit()
        self._exigir_bloqueio_apos_geracao(mudar)

    def test_snapshot_transitorio_de_preco_nao_persiste_texto_incompativel(self):
        buscar = self.p.buscar_promocao
        def preco_transitorio(id):
            with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
                con.execute("UPDATE fila_publicacao SET preco=110 WHERE id=?", (id,))
                con.commit()
                promocao = buscar(id)
                con.execute("UPDATE fila_publicacao SET preco=100 WHERE id=?", (id,))
                con.commit()
            return promocao
        with patch.object(self.p, "buscar_promocao", side_effect=preco_transitorio):
            ok, motivo = self.p.processar_item(self.c.fila_id)
        self.assertFalse(ok, motivo)
        self.assertEqual(self.c.linha("SELECT status,mensagem_final FROM fila_publicacao WHERE id=?", (self.c.fila_id,)),
                         ("pronto_publicar", None))

    def test_prova_muda_apos_ia_nao_persiste_mensagem(self):
        def mudar():
            with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
                con.execute("UPDATE fila_publicacao SET affiliate_verificacao_modo='APROVADO_MANUALMENTE' WHERE id=?", (self.c.fila_id,))
                con.commit()
        self._exigir_bloqueio_apos_geracao(mudar)

    def test_vendedor_muda_apos_ia_nao_persiste_mensagem(self):
        def mudar():
            pacote = self.c.comercial.registros[(fixtures.PRODUCT_ID, fixtures.ITEM_ID)]
            pacote["oferta"]["vendedor"] = 999
            pacote["evidencias"]["item"]["dados"]["seller_id"] = 999
            pacote["evidencias"]["vendedor"]["dados"]["id"] = 999
            for r in pacote["evidencias"]["historico"]["dados"]["observacoes"]:
                r["seller_id"] = 999
        self._exigir_bloqueio_apos_geracao(mudar)

    def test_fallback_da_ia_nao_expoe_excecao_do_provedor(self):
        gerar = importlib.import_module("gerar_promocao")
        self.c.saida.seek(0)
        self.c.saida.truncate(0)
        with patch.object(gerar, "gerar_copy", side_effect=RuntimeError("segredo-ficticio-no-provedor")):
            ok, resultado = self.p.processar_item(self.c.fila_id)
        self.assertTrue(ok, resultado)
        self.assertFalse(resultado["llm"])
        self.assertNotIn("segredo-ficticio", self.c.saida.getvalue() + str(resultado))


class HomologacaoAfiliadoManualTest(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory(prefix="bot-afiliado-manual-")
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.addCleanup(instalar_barreira(self.raiz).close)
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch.object(sys, "path", [str(APP), *sys.path]))
        self.enterContext(patch.dict(sys.modules))
        for nome in ("homologar_afiliado", "links_afiliado"):
            sys.modules.pop(nome, None)
        self.antes = set(sys.modules)
        self.modulo = importlib.import_module("homologar_afiliado")
        self.links = importlib.import_module("links_afiliado")
        self.origem = self.links.montar_pagina_produto(fixtures.PRODUCT_ID, fixtures.ITEM_ID)
        self.geracao = dict(sucesso=True, dados=dict(short_url=LINK, origin_url=self.origem,
                                                   tag=TAG, id="TESTE_NAO_USAR"))

    def avaliar(self, **alteracoes):
        parametros = dict(resultado_geracao=copy.deepcopy(self.geracao), tag_esperada=TAG,
                          destino_observado=self.origem)
        parametros.update(alteracoes)
        return self.modulo.avaliar_link_manual(fixtures.PRODUCT_ID, fixtures.ITEM_ID, LINK, **parametros)

    def exigir_codigo(self, r, estado, codigo):
        self.assertEqual(r["estado"], estado, r)
        self.assertIn(codigo, [m["codigo"] for m in r["motivos"]])
        for campo in ("publicacao_autorizada", "comissao_comprovada", "persistencia", "geracao_automatica"):
            self.assertIs(r[campo], False)
        self.assertEqual(r["consultas_http"], 0)

    def test_dados_ficticios_compativeis_nao_garantem_comissao_ou_publicacao(self):
        r = self.avaliar()
        self.exigir_codigo(r, "COMPATIVEL_NA_CONFERENCIA_MANUAL", "dados_declarados_compativeis")
        self.assertTrue(r["identidade_declarada_compativel"])
        self.assertTrue(r["atribuicao_declarada_compativel"])
        self.assertNotIn("valido", r)
        self.assertNotIn("modo", r)

    def test_caminhos_com_identidades_ambiguas_nao_sao_compativeis(self):
        for caminho in (f"/p/{fixtures.PRODUCT_ID}/p/MLB900000088",
                        f"/qualquer/rota/p/{fixtures.PRODUCT_ID}",
                        f"/{fixtures.ITEM_ID}_999"):
            with self.subTest(caminho=caminho):
                destino = f"https://www.mercadolivre.com.br{caminho}?wid={fixtures.ITEM_ID}"
                self.exigir_codigo(self.avaliar(destino_observado=destino), "REJEITADA", "redirecionamento_incompativel")

    def test_seletor_malformado_ou_repetido_nao_e_ignorado(self):
        for extra in ("&wid=INVALIDO", f"&wid={fixtures.ITEM_ID}",
                      "&pdp_filters=item_id%3AINVALIDO", "&item_id=INVALIDO"):
            with self.subTest(extra=extra):
                self.exigir_codigo(self.avaliar(destino_observado=self.origem + extra),
                                   "REJEITADA", "redirecionamento_incompativel")

    def test_contradicoes_nos_metadados_parciais_nao_viram_mera_pendencia(self):
        for dados, codigo in ((dict(short_url=LINK, id="OUTRO"), "id_short_divergente"),
                              (dict(short_url=LINK, tag="outra-etiqueta"), "etiqueta_divergente")):
            with self.subTest(codigo=codigo):
                self.exigir_codigo(self.avaliar(resultado_geracao=dict(sucesso=True, dados=dados)), "REJEITADA", codigo)

    def test_urls_com_autenticacao_ou_controles_codificados_sao_rejeitadas_sem_eco(self):
        for extra in ("&access_token=segredo-ficticio", "&%63ode=segredo-ficticio", "&x=%0Asegredo-ficticio"):
            with self.subTest(extra=extra):
                r = self.avaliar(destino_observado=self.origem + extra)
                self.exigir_codigo(r, "REJEITADA", "redirecionamento_incompativel")
                self.assertNotIn("segredo-ficticio", json.dumps(r))

    def test_sanitizador_nunca_devolve_entrada_insegura_ou_filtros_livres(self):
        for url in ("https://[segredo-ficticio", "https://usuario:segredo-ficticio@www.mercadolivre.com.br/p/MLB900000001",
                    "https://example.invalid/segredo-ficticio"):
            with self.subTest(url=url):
                self.assertIsNone(self.links.sanitizar_url(url))
        url = self.origem.replace("&wid=", "%7Cnota%3Asegredo-ficticio&wid=") + "&tracking=dado-pessoal-ficticio"
        resumo = self.links.sanitizar_url(url)
        self.assertNotIn("segredo-ficticio", resumo)
        self.assertNotIn("dado-pessoal-ficticio", resumo)
        self.assertTrue(self.links.validar_origin_url_afiliado(resumo, fixtures.PRODUCT_ID, fixtures.ITEM_ID)[0])

    def test_classificador_nao_atribui_ids_a_url_com_credenciais(self):
        url = self.origem.replace("https://", "https://usuario:segredo-ficticio@")
        cls = self.links.classificar_url_ml(url)
        self.assertEqual((cls["item_ids"], cls["product_ids"]), (set(), set()))
        self.assertNotIn("segredo-ficticio", str(cls))

    def test_dados_do_gerador_nao_devolvem_tracking_social(self):
        dados = {**self.geracao["dados"], "long_url": "https://www.mercadolivre.com.br/social/perfil-ficticio?tracking=dado-pessoal-ficticio"}
        r = self.links.validar_resposta_gerador_afiliado(dados, fixtures.PRODUCT_ID, fixtures.ITEM_ID, tag_esperada=TAG)
        self.assertTrue(r["valido"])
        self.assertNotIn("dado-pessoal-ficticio", str(r))
        self.assertEqual(r["social_destino"], "https://www.mercadolivre.com.br/social/perfil-ficticio")

    def test_cli_argumentos_desconhecidos_nao_reimprime_material_sensivel(self):
        saida = io.StringIO()
        with contextlib.redirect_stderr(saida), contextlib.redirect_stdout(saida):
            with self.assertRaises(SystemExit) as erro:
                self.modulo.main(["--token", "segredo-ficticio"])
        self.assertEqual(erro.exception.code, 2)
        self.assertNotIn("segredo-ficticio", saida.getvalue())

    def test_dominio_valido_sozinho_permanece_pendente(self):
        r = self.avaliar(resultado_geracao=None, tag_esperada=None, destino_observado=None)
        self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "atribuicao_ausente")
        self.assertFalse(r["atribuicao_declarada_compativel"])

    def test_anuncio_ou_produto_divergente_no_destino_e_rejeitado(self):
        for produto, item in ((fixtures.PRODUCT_ID, "MLB900000099"), ("MLB900000088", fixtures.ITEM_ID)):
            with self.subTest(produto=produto, item=item):
                self.exigir_codigo(self.avaliar(destino_observado=self.links.montar_pagina_produto(produto, item)),
                                   "REJEITADA", "redirecionamento_incompativel")

    def test_link_curto_substituido_e_rejeitado(self):
        self.geracao["dados"]["short_url"] = "https://meli.la/OUTRO_LINK_FICTICIO"
        self.exigir_codigo(self.avaliar(), "REJEITADA", "link_substituido")

    def test_origem_de_outro_anuncio_e_rejeitada(self):
        self.geracao["dados"]["origin_url"] = self.links.montar_pagina_produto(fixtures.PRODUCT_ID, "MLB900000099")
        self.exigir_codigo(self.avaliar(), "REJEITADA", "origem_incompativel")

    def test_atribuicao_ausente_nao_e_inventada(self):
        self.exigir_codigo(self.avaliar(tag_esperada=None), "PENDENTE_VERIFICACAO", "atribuicao_ausente")
        del self.geracao["dados"]["tag"]
        self.exigir_codigo(self.avaliar(), "PENDENTE_VERIFICACAO", "atribuicao_ausente")

    def test_etiqueta_diferente_e_rejeitada(self):
        self.geracao["dados"]["tag"] = "outra-etiqueta-ficticia"
        self.exigir_codigo(self.avaliar(), "REJEITADA", "etiqueta_divergente")

    def test_id_do_link_divergente_e_rejeitado(self):
        self.geracao["dados"]["id"] = "OUTRO_IDENTIFICADOR"
        self.exigir_codigo(self.avaliar(), "REJEITADA", "id_short_divergente")

    def test_redirecionamento_externo_e_rejeitado_sem_visitar(self):
        self.exigir_codigo(self.avaliar(destino_observado="https://example.invalid/anuncio"),
                           "REJEITADA", "redirecionamento_incompativel")
        self.geracao["dados"]["long_url"] = "https://example.invalid/anuncio"
        self.exigir_codigo(self.avaliar(), "REJEITADA", "redirecionamento_incompativel")

    def test_social_ou_destino_ausente_nao_comprovam_identidade(self):
        self.exigir_codigo(self.avaliar(destino_observado="https://www.mercadolivre.com.br/social/ficticio"),
                           "PENDENTE_VERIFICACAO", "identidade_incompleta")
        self.exigir_codigo(self.avaliar(destino_observado=None), "PENDENTE_VERIFICACAO", "destino_nao_observado")

    def test_id_em_fragmento_ou_parametro_alheio_nao_identifica_anuncio(self):
        for cauda in (f"#wid={fixtures.ITEM_ID}", f"?nota=item_id:{fixtures.ITEM_ID}"):
            with self.subTest(cauda=cauda):
                r = self.avaliar(destino_observado=f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}" + cauda)
                self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "identidade_incompleta")

    def test_produto_compativel_sem_anuncio_tem_diagnostico_especifico(self):
        r = self.avaliar(resultado_geracao=None,
            destino_observado=f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}")
        self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "anuncio_nao_comprovado")
        self.assertTrue(r["produto_declarado_compativel"])
        self.assertFalse(r["anuncio_declarado_compativel"])
        self.assertFalse(r["anuncio_especifico_comprovado"])
        self.assertEqual(r["atribuicao"], "DESCONHECIDA")

    def test_link_curto_social_nao_identifica_produto_ou_anuncio(self):
        social = "https://www.mercadolivre.com.br/social/perfil-ficticio"
        r = self.avaliar(resultado_geracao=None, destino_observado=social)
        self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "pagina_social_nao_exclusiva")
        self.assertEqual(r["percurso_declarado"], ["LINK_CURTO", "PERFIL_SOCIAL"])
        self.assertFalse(r["produto_declarado_compativel"])
        self.assertFalse(r["anuncio_declarado_compativel"])

    def test_percurso_social_produto_e_declarado_sem_urls_ou_tracking_no_relatorio(self):
        social = "https://www.mercadolivre.com.br/social/perfil-ficticio?tracking=marcador-social-ficticio"
        destino = f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}?tracking=marcador-produto-ficticio"
        r = self.avaliar(resultado_geracao=None, pagina_social_observada=social,
            destino_observado=destino, geracao_oficial_declarada=True)
        self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "anuncio_nao_comprovado")
        self.assertEqual(r["percurso_declarado"], ["LINK_CURTO", "PERFIL_SOCIAL", "PAGINA_PRODUTO"])
        self.assertTrue(r["geracao_oficial_declarada"])
        self.assertTrue(r["produto_declarado_compativel"])
        self.assertFalse(r["anuncio_declarado_compativel"])
        self.assertFalse(r["identidade_declarada_compativel"])
        self.assertEqual(r["atribuicao"], "DESCONHECIDA")
        for valor in (social, destino, LINK, TAG, "perfil-ficticio", "marcador-social-ficticio", "marcador-produto-ficticio"):
            self.assertNotIn(valor, json.dumps(r))
        self.assertEqual(list(self.raiz.iterdir()), [])

    def test_social_nao_vincula_exclusivamente_recomendacoes_a_um_produto(self):
        social = ("https://www.mercadolivre.com.br/social/perfil-ficticio"
                  f"?recomendacoes={fixtures.PRODUCT_ID},MLB900000088&wid={fixtures.ITEM_ID}")
        somente_social = self.avaliar(resultado_geracao=None, destino_observado=social)
        self.assertFalse(somente_social["produto_declarado_compativel"])
        self.assertFalse(somente_social["anuncio_declarado_compativel"])
        for produto, estado in ((fixtures.PRODUCT_ID, "PENDENTE_VERIFICACAO"), ("MLB900000088", "REJEITADA")):
            with self.subTest(produto=produto):
                r = self.avaliar(resultado_geracao=None, pagina_social_observada=social,
                    destino_observado=f"https://www.mercadolivre.com.br/p/{produto}")
                self.assertEqual(r["estado"], estado)
                self.assertFalse(r["anuncio_especifico_comprovado"])
                self.assertFalse(r["publicacao_autorizada"])

    def test_percurso_rejeita_outro_anuncio_ou_produto(self):
        for produto, item in ((fixtures.PRODUCT_ID, "MLB900000099"), ("MLB900000088", fixtures.ITEM_ID)):
            with self.subTest(produto=produto, item=item):
                r = self.avaliar(pagina_social_observada="https://www.mercadolivre.com.br/social/ficticio",
                    destino_observado=self.links.montar_pagina_produto(produto, item))
                self.exigir_codigo(r, "REJEITADA", "redirecionamento_incompativel")

    def test_etapa_social_exige_dominio_https_e_caminho_social(self):
        for social in ("https://example.invalid/social/ficticio", self.origem, "http://www.mercadolivre.com.br/social/ficticio",
                       "https://usuario:segredo-ficticio@www.mercadolivre.com.br/social/ficticio", "https://["):
            with self.subTest(social=social):
                r = self.avaliar(pagina_social_observada=social)
                self.exigir_codigo(r, "REJEITADA", "pagina_social_incompativel")
                self.assertNotIn("segredo-ficticio", json.dumps(r))

    def test_percurso_nao_aceita_ids_inseridos_em_tracking_ou_fragmentos(self):
        for cauda in (f"#wid={fixtures.ITEM_ID}", f"?tracking_id={fixtures.ITEM_ID}", f"?nota=item_id:{fixtures.ITEM_ID}"):
            with self.subTest(cauda=cauda):
                r = self.avaliar(pagina_social_observada="https://www.mercadolivre.com.br/social/ficticio",
                    destino_observado=f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}" + cauda)
                self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "anuncio_nao_comprovado")
                self.assertTrue(r["produto_declarado_compativel"])
                self.assertFalse(r["anuncio_declarado_compativel"])

    def test_etiqueta_informada_nao_comprova_atribuicao_nem_comissao(self):
        for geracao, tag in ((None, TAG), (None, None), (self.geracao, TAG)):
            with self.subTest(geracao_disponivel=geracao is not None, etiqueta_disponivel=tag is not None):
                r = self.avaliar(resultado_geracao=geracao, tag_esperada=tag)
                self.assertEqual(r["etiqueta_informada"], tag is not None)
                self.assertEqual(r["atribuicao"], "DESCONHECIDA")
                self.assertFalse(r["comissao_comprovada"])
                self.assertFalse(r["anuncio_especifico_comprovado"])
                self.assertFalse(r["publicacao_autorizada"])

    def test_url_rtx_5060_com_pdp_filters_identifica_ids_declarados(self):
        # IDs públicos relatados; nenhum link real é resolvido ou gerado.
        destino = "https://www.mercadolivre.com.br/p/MLB65407224?pdp_filters=item_id%3AMLB7951115802"
        r = self.modulo.avaliar_link_manual("MLB65407224", "MLB7951115802", LINK,
            pagina_social_observada="https://www.mercadolivre.com.br/social/perfil-ficticio",
            destino_observado=destino, geracao_oficial_declarada=True)
        self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "atribuicao_ausente")
        self.assertTrue(r["produto_declarado_compativel"])
        self.assertTrue(r["anuncio_declarado_compativel"])
        self.assertTrue(r["identidade_declarada_compativel"])
        self.assertFalse(r["anuncio_especifico_comprovado"])
        self.assertEqual(r["atribuicao"], "DESCONHECIDA")
        self.assertEqual(r["percurso_declarado"], ["LINK_CURTO", "PERFIL_SOCIAL", "PAGINA_PRODUTO"])
        self.assertNotIn(destino, json.dumps(r))

    def test_espacos_externos_de_colagem_nao_rejeitam_url_publica_compativel(self):
        destino = "https://www.mercadolivre.com.br/p/MLB65407224?pdp_filters=item_id%3AMLB7951115802"
        for borda in (" ", "\t", "\r\n"):
            with self.subTest(borda=repr(borda)):
                r = self.modulo.avaliar_link_manual("MLB65407224", "MLB7951115802", LINK,
                    pagina_social_observada="https://www.mercadolivre.com.br/social/ficticio",
                    destino_observado=borda + destino + borda)
                self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "atribuicao_ausente")
                self.assertTrue(r["identidade_declarada_compativel"])
                self.assertEqual(r["percurso_declarado"], ["LINK_CURTO", "PERFIL_SOCIAL", "PAGINA_PRODUTO"])

    def test_rejeicao_antes_dos_ids_informa_causa_estrutural_sem_expor_url(self):
        base = f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}?pdp_filters=item_id%3A{fixtures.ITEM_ID}"
        casos = (
            (base.removeprefix("https://www.mercadolivre.com.br"), "destino_url_exige_https"),
            ('"' + base + '"', "destino_url_exige_https"),
            (base.replace("https://", "http://"), "destino_url_exige_https"),
            (base.replace("www.mercadolivre.com.br", "example.invalid"), "destino_url_dominio_incompativel"),
            (base.replace("https://", "https://usuario:segredo-ficticio@"), "destino_url_com_credenciais"),
            (base.replace(".com.br/", ".com.br:444/"), "destino_url_porta_incompativel"),
            ("https://[", "destino_url_formato_invalido"),
            (base + "&tracking=espaco interno", "destino_url_caracteres_invalidos"),
            (base.replace("/p/", "/p/\n"), "destino_url_caracteres_invalidos"),
        )
        for url, codigo in casos:
            with self.subTest(codigo=codigo):
                r = self.avaliar(resultado_geracao=None,
                    pagina_social_observada="https://www.mercadolivre.com.br/social/ficticio", destino_observado=url)
                self.exigir_codigo(r, "REJEITADA", "redirecionamento_incompativel")
                self.exigir_codigo(r, "REJEITADA", codigo)
                self.assertEqual(r["percurso_declarado"], ["LINK_CURTO", "PERFIL_SOCIAL"])
                self.assertNotIn(url, json.dumps(r))
                self.assertNotIn("segredo-ficticio", json.dumps(r))

    def test_url_excessiva_continua_bloqueada_inclusive_com_espacos_externos(self):
        for url in (self.origem + "&tracking=" + "x" * 4096, " " * 4096 + self.origem):
            with self.subTest(tamanho=len(url)):
                r = self.avaliar(destino_observado=url)
                self.exigir_codigo(r, "REJEITADA", "destino_url_excede_limite")
                self.assertEqual(r["percurso_declarado"], ["LINK_CURTO"])

    def test_identidade_divergente_e_diagnosticada_apos_classificar_pagina(self):
        for query in ("item_id%3AMLB900000099", f"item_id%3A{fixtures.ITEM_ID}&pdp_filters=item_id%3AMLB900000099"):
            with self.subTest(query=query):
                r = self.avaliar(destino_observado=f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}?pdp_filters={query}")
                self.exigir_codigo(r, "REJEITADA", "destino_identidade_divergente")
                self.assertTrue(r["produto_declarado_compativel"])
                self.assertFalse(r["anuncio_declarado_compativel"])
                self.assertEqual(r["percurso_declarado"], ["LINK_CURTO", "PAGINA_PRODUTO"])

    def test_links_invalidos_sao_rejeitados(self):
        for link in ("", "http://meli.la/TESTE", "https://meli.la/", "https://meli.la.evil.invalid/TESTE",
                     "https://usuario:segredo-ficticio@meli.la/TESTE", "https://meli.la:444/TESTE",
                     "https://meli.la/TESTE?redirect=outro", "https://meli.la/TESTE#oculto"):
            with self.subTest(link=link):
                r = self.modulo.avaliar_link_manual(fixtures.PRODUCT_ID, fixtures.ITEM_ID, link)
                self.exigir_codigo(r, "REJEITADA", "link_invalido")

    def test_falha_de_geracao_tem_diagnostico_proprio_sem_tentar_gerar(self):
        r = self.modulo.avaliar_link_manual(fixtures.PRODUCT_ID, fixtures.ITEM_ID, "",
            resultado_geracao={"sucesso": False, "motivo": "segredo-ficticio-nao-exibir"})
        self.exigir_codigo(r, "REJEITADA", "falha_geracao")
        self.assertNotIn("segredo-ficticio", json.dumps(r))

    def test_json_com_credenciais_ou_flags_nao_vira_prova(self):
        for campo in ("Authorization", "cookies", "access_token", "publicacao_autorizada"):
            with self.subTest(campo=campo):
                dados = {**self.geracao["dados"], campo: "segredo-ficticio"}
                r = self.avaliar(resultado_geracao={"sucesso": True, "dados": dados})
                self.exigir_codigo(r, "REJEITADA", "campos_nao_permitidos")
                self.assertNotIn("segredo-ficticio", json.dumps(r))

    def test_import_e_cli_padrao_nao_acessam_servicos_configuracao_ou_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite proibido")) as banco, \
                patch.object(os, "getenv", side_effect=AssertionError("Ambiente proibido")) as ambiente, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.modulo.main([]), 0)
            self.assertEqual(self.avaliar()["estado"], "COMPATIVEL_NA_CONFERENCIA_MANUAL")
        banco.assert_not_called()
        ambiente.assert_not_called()
        self.assertFalse((set(sys.modules) - self.antes) &
                         {"afiliado", "revalidar_oferta", "credenciais_oauth", "seguranca_publicacao", "publicador_telegram"})
        self.assertEqual(list(self.raiz.iterdir()), [])

    def cli(self, *, declaracao="GERADO_NA_FERRAMENTA_OFICIAL", dados=None, interativo=True, erro=None,
            pagina_social="", destino=None):
        saida = io.StringIO()
        entradas = iter([fixtures.PRODUCT_ID, fixtures.ITEM_ID, declaracao,
                         LINK, pagina_social, self.origem if destino is None else destino,
                         TAG, json.dumps(self.geracao["dados"]) if dados is None else dados])
        self.prompts = []
        self.orientacao_antes_do_link = ""
        def entrada_visivel(prompt):
            self.prompts.append(prompt)
            if prompt.startswith("Link meli.la"):
                self.orientacao_antes_do_link = saida.getvalue()
                if erro is not None: raise erro
            return next(entradas)
        with patch.object(sys.stdin, "isatty", return_value=interativo), \
                patch("builtins.input", side_effect=entrada_visivel) as visivel, \
                patch("getpass.getpass", side_effect=AssertionError("Campos públicos não devem usar getpass")) as oculto, \
                contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            retorno = self.modulo.main(["--homologacao-manual"])
        oculto.assert_not_called()
        self.assertNotIn(LINK, saida.getvalue())
        self.assertNotIn(TAG, saida.getvalue())
        if pagina_social: self.assertNotIn(pagina_social, saida.getvalue())
        if destino: self.assertNotIn(destino, saida.getvalue())
        self.assertEqual(list(self.raiz.iterdir()), [])
        return retorno, saida.getvalue(), visivel.call_count

    def test_cli_conferencia_compativel_so_com_dados_ficticios(self):
        retorno, texto, chamadas = self.cli()
        self.assertEqual(retorno, 0, texto)
        self.assertEqual(chamadas, 8)
        r = json.loads(texto.splitlines()[-1])
        self.exigir_codigo(r, "COMPATIVEL_NA_CONFERENCIA_MANUAL", "dados_declarados_compativeis")

    def test_cli_percurso_social_produto_fica_pendente_e_nao_exibe_urls_observadas(self):
        retorno, texto, chamadas = self.cli(dados="", pagina_social="https://www.mercadolivre.com.br/social/ficticio",
            destino=f"https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}?tracking=ficticio-nao-exibir")
        self.assertEqual(retorno, 0)
        self.assertEqual(chamadas, 8)
        r = json.loads(texto.splitlines()[-1])
        self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "anuncio_nao_comprovado")
        self.assertTrue(r["geracao_oficial_declarada"])
        self.assertTrue(r["produto_declarado_compativel"])
        self.assertEqual(r["percurso_declarado"], ["LINK_CURTO", "PERFIL_SOCIAL", "PAGINA_PRODUTO"])
        self.assertEqual(r["atribuicao"], "DESCONHECIDA")
        self.assertNotIn("ficticio-nao-exibir", texto)

    def test_cli_preserva_campos_visiveis_e_trata_espacos_externos_da_url(self):
        destino = (f" https://www.mercadolivre.com.br/p/{fixtures.PRODUCT_ID}"
                   f"?pdp_filters=item_id%3A{fixtures.ITEM_ID} ")
        retorno, texto, chamadas = self.cli(dados="", destino=destino,
            pagina_social=" https://www.mercadolivre.com.br/social/ficticio ")
        self.assertEqual(retorno, 0, texto)
        self.assertEqual(chamadas, 8)
        r = json.loads(texto.splitlines()[-1])
        self.exigir_codigo(r, "PENDENTE_VERIFICACAO", "atribuicao_ausente")
        self.assertTrue(r["identidade_declarada_compativel"])
        self.assertEqual(r["percurso_declarado"], ["LINK_CURTO", "PERFIL_SOCIAL", "PAGINA_PRODUTO"])

    def test_cli_falha_ou_cancelamento_nao_pede_link(self):
        retorno, texto, chamadas = self.cli(declaracao="FALHOU")
        self.assertEqual(retorno, 2)
        self.assertEqual(chamadas, 3)
        self.assertIn("falha_geracao", texto)
        retorno, texto, chamadas = self.cli(declaracao="CANCELAR")
        self.assertEqual(retorno, 2)
        self.assertEqual(chamadas, 3)
        self.assertIn("cancelada", texto)

    def test_cli_dados_ausentes_mantem_atribuicao_pendente(self):
        retorno, texto, _ = self.cli(dados="")
        self.assertEqual(retorno, 0)
        self.exigir_codigo(json.loads(texto.splitlines()[-1]), "PENDENTE_VERIFICACAO", "atribuicao_ausente")

    def test_cli_nao_revela_excecoes_e_exige_terminal_interativo(self):
        for interativo, erro in ((False, None), (True, RuntimeError("segredo-ficticio")),
                                 (True, EOFError("segredo-ficticio")), (True, KeyboardInterrupt())):
            with self.subTest(interativo=interativo, tipo=type(erro).__name__):
                retorno, texto, _ = self.cli(interativo=interativo, erro=erro)
                self.assertEqual(retorno, 2)
                self.assertNotIn("segredo-ficticio", texto)

    def test_cli_todos_os_campos_publicos_usam_entrada_visivel(self):
        retorno, texto, chamadas = self.cli()
        self.assertEqual(retorno, 0, texto)
        self.assertEqual(chamadas, 8)
        for prompt, inicio in zip(self.prompts, ("Product ID", "Item ID", "Digite GERADO",
                "Link meli.la gerado manualmente:", "URL social", "URL da página posterior",
                "Etiqueta pública", "JSON público reduzido"), strict=True):
            self.assertTrue(prompt.startswith(inicio), prompt)
            self.assertNotIn("oculta", prompt)

    def test_cli_orienta_sobre_segredos_antes_de_pedir_link_visivel(self):
        self.cli()
        self.assertIn("entrada visível", self.orientacao_antes_do_link)
        self.assertIn("Não cole", self.orientacao_antes_do_link)
        for segredo in ("senhas", "tokens", "cookies", "OAuth", "chaves API"):
            self.assertIn(segredo, self.orientacao_antes_do_link)
        for permitido in ("short_url", "origin_url", "long_url", "id", "tag"):
            self.assertIn(permitido, self.orientacao_antes_do_link)

    def test_cli_json_com_campo_de_credencial_e_rejeitado_sem_reimprimir(self):
        dados = {**self.geracao["dados"], "access_token": "segredo-ficticio-nao-reimprimir"}
        retorno, texto, _ = self.cli(dados=json.dumps(dados))
        self.assertEqual(retorno, 2)
        self.exigir_codigo(json.loads(texto.splitlines()[-1]), "REJEITADA", "campos_nao_permitidos")
        self.assertNotIn("segredo-ficticio-nao-reimprimir", texto)

    def test_cli_json_restrito_sem_conteudo_bruto_em_erros(self):
        for dados in ('{"tag":"a","tag":"b"}', '{"tag":NaN}', "x" * 8193, "{segredo-ficticio"):
            with self.subTest(tamanho=len(dados)):
                retorno, texto, _ = self.cli(dados=dados)
                self.assertEqual(retorno, 2)
                self.assertIn("conferencia_local_inconclusiva", texto)
                self.assertNotIn("segredo-ficticio", texto)


if __name__ == "__main__":
    unittest.main()

"""Triagem obrigatória nos caminhos existentes; só fornecedores e dados falsos."""
import contextlib
import copy
from datetime import datetime, timedelta, timezone
import importlib
from pathlib import Path
import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import test_ciclo_completo as fixtures


class ConsumoUnicoPublicacaoTest(unittest.TestCase):
    """Consumo do transporte real sobre fixtures exclusivamente sintéticos."""
    def setUp(self):
        self.c = fixtures.CicloCompletoTest()
        self.c.setUp()  # Barreiras de SQLite/rede/segredos antes dos imports.
        self.addCleanup(self.c.doCleanups)
        self.c.preparar()
        self.s = self.c.s
        self.telegram = self.c.modulos["publicador_telegram"]

    def reservar(self):
        ok, motivo, token = self.s.reservar_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                                                      self.c.mensagem_aprovada)
        self.assertTrue(ok, motivo)
        self.token = token
        self.bloqueio = self.enterContext(self.s.adquirir_bloqueio_publicacao(
            self.c.fila_id, "telegram", fixtures.DESTINO))

    def iniciar(self):
        self.reservar()
        ok, motivo = self.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
            self.token, mensagem=self.c.mensagem_aprovada, bloqueio=self.bloqueio)
        self.assertTrue(ok, motivo)

    def enviar(self):
        return self.telegram.enviar_para_telegram(self.c.mensagem_aprovada, fila_id=self.c.fila_id,
                                                   token_reserva=self.token, bloqueio=self.bloqueio)

    def estado(self):
        return self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.c.fila_id,))[0]

    def test_segunda_chamada_direta_nao_reutiliza_autorizacao(self):
        self.iniciar()
        self.assertEqual(self.enviar()["message_id"], 4242)
        with self.assertRaises(RuntimeError):
            self.enviar()
        self.assertEqual(len(self.c.tentativas), 1)
        self.assertEqual(self.estado(), "enviando")  # Helper não confirma recibo localmente.
        self.assertEqual(self.c.historicos(), self.c.anteriores)

    def test_concorrencia_com_mesmo_token_e_lock_tem_um_consumidor(self):
        self.iniciar()
        original = self.s._validar_contexto_comercial_reservado
        encontro = threading.Barrier(2)
        def validar(*args, **kwargs):
            resultado = original(*args, **kwargs)
            self.assertTrue(resultado[0], resultado[1])
            encontro.wait(timeout=10)
            return resultado
        def enviar():
            try:
                self.enviar()
                return True
            except RuntimeError:
                return False
        with patch.object(self.s, "_validar_contexto_comercial_reservado", side_effect=validar), \
                ThreadPoolExecutor(max_workers=2) as pool:
            tarefas = [pool.submit(enviar) for _ in range(2)]
            resultados = [t.result(timeout=20) for t in tarefas]
        self.assertEqual(sorted(resultados), [False, True])
        self.assertEqual(len(self.c.tentativas), 1)

    def test_reentrada_durante_transporte_nao_reutiliza_token(self):
        self.iniciar()
        original = self.c.post
        entrou = []
        reentrada_bloqueada = []
        def post(*args, **kwargs):
            if not entrou:
                entrou.append(True)
                try:
                    self.enviar()
                    reentrada_bloqueada.append(False)
                except RuntimeError:
                    reentrada_bloqueada.append(True)
            return original(*args, **kwargs)
        with patch.object(self.c.http, "post", side_effect=post):
            self.assertEqual(self.enviar()["message_id"], 4242)
        self.assertEqual(reentrada_bloqueada, [True])
        self.assertEqual(len(self.c.tentativas), 1)

    def test_resposta_perdida_em_helper_avulso_bloqueia_segunda_tentativa(self):
        self.iniciar()
        self.c.modo_transporte = "timeout"
        with self.assertRaisesRegex(RuntimeError, "telegram_transporte_inconclusivo"):
            self.enviar()
        with self.assertRaises(RuntimeError):
            self.enviar()
        self.assertEqual((len(self.c.tentativas), len(self.c.aceitas)), (1, 1))
        self.assertEqual(self.estado(), "enviando")

    def test_falha_local_antes_do_http_nao_recupera_consumo(self):
        self.iniciar()
        with patch.object(self.telegram, "TELEGRAM_BOT_TOKEN", ""):
            with self.assertRaisesRegex(RuntimeError, "não configurado"):
                self.enviar()
        with self.assertRaises(RuntimeError):
            self.enviar()
        self.assertEqual(self.c.tentativas, [])
        self.assertEqual(self.estado(), "enviando")

    def test_helper_sem_inicio_nao_envia_e_inicio_so_ocorre_uma_vez(self):
        self.reservar()
        with self.assertRaises(RuntimeError):
            self.enviar()
        self.assertEqual(self.c.tentativas, [])
        args = (self.c.fila_id, "telegram", fixtures.DESTINO, self.token)
        self.assertTrue(self.s.iniciar_envio_publicacao(*args, mensagem=self.c.mensagem_aprovada,
                                                      bloqueio=self.bloqueio)[0])
        self.assertFalse(self.s.iniciar_envio_publicacao(*args, mensagem=self.c.mensagem_aprovada,
                                                       bloqueio=self.bloqueio)[0])

    def test_estado_incerto_bloqueia_token_antigo_e_nova_reserva(self):
        self.iniciar()
        self.c.modo_transporte = "timeout"
        with self.assertRaises(RuntimeError):
            self.enviar()
        self.assertTrue(self.s.marcar_publicacao_incerta(self.c.fila_id, "telegram", fixtures.DESTINO,
            self.token, "Resultado simulado incerto.", bloqueio=self.bloqueio)[0])
        with self.assertRaises(RuntimeError):
            self.enviar()
        self.assertFalse(self.s.reservar_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                                                  self.c.mensagem_aprovada)[0])
        self.assertEqual(len(self.c.tentativas), 1)
        self.assertEqual(self.estado(), "incerta")

    def preparar_mensagem_com_dois_links(self):
        self.outro_link = "https://meli.la/OUTRO_LINK_SINTETICO"
        self.c.mensagem_aprovada += "\n" + self.outro_link
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            con.execute("UPDATE fila_publicacao SET mensagem_final=? WHERE id=?",
                        (self.c.mensagem_aprovada, self.c.fila_id))
            con.commit()

    def trocar_link(self):
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            con.execute("UPDATE fila_publicacao SET affiliate_url=? WHERE id=?", (self.outro_link, self.c.fila_id))
            con.commit()

    def test_troca_de_link_contido_na_mensagem_invalida_aprovacao(self):
        self.preparar_mensagem_com_dois_links()
        self.reservar()
        self.trocar_link()
        ok, motivo = self.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
            self.token, mensagem=self.c.mensagem_aprovada, bloqueio=self.bloqueio)
        self.assertFalse(ok)
        self.assertIn("Link afiliado mudou", motivo)
        self.assertEqual(self.c.tentativas, [])

    def test_troca_de_link_apos_inicio_bloqueia_helper(self):
        self.preparar_mensagem_com_dois_links()
        self.iniciar()
        self.trocar_link()
        with self.assertRaisesRegex(RuntimeError, "Link afiliado mudou"):
            self.enviar()
        self.assertEqual(self.c.tentativas, [])

    def test_troca_de_link_durante_confirmacao_nao_vira_nova_aprovacao(self):
        self.preparar_mensagem_com_dois_links()
        self.c.mudar_apos_aprovar = self.trocar_link
        ok, motivo, token = self.s.reservar_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                                                     self.c.mensagem_aprovada)
        self.assertFalse(ok)
        self.assertIn("Link afiliado mudou", motivo)
        self.assertIsNone(token)
        self.assertIsNone(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.c.fila_id,)))
        self.assertEqual(self.c.tentativas, [])

    def test_lock_de_outro_banco_nao_autoriza_inicio(self):
        self.reservar()
        outro_banco = Path(self.c.banco).with_name("outro-banco-sintetico.db")
        with self.s.BloqueioPublicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                                      caminho_banco=outro_banco) as outro_lock:
            ok, motivo = self.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                self.token, mensagem=self.c.mensagem_aprovada, bloqueio=outro_lock)
        self.assertFalse(ok)
        self.assertIn("Bloqueio exclusivo", motivo)
        self.assertEqual(self.estado(), "reservada")
        self.assertEqual(self.c.tentativas, [])

    def test_vendedor_com_fatos_coerentes_mas_diferentes_exige_nova_aprovacao(self):
        self.iniciar()
        pacote = self.c.comercial.registros[(fixtures.PRODUCT_ID, fixtures.ITEM_ID)]
        pacote["oferta"]["vendedor"] = 999
        pacote["evidencias"]["item"]["dados"]["seller_id"] = 999
        pacote["evidencias"]["vendedor"]["dados"]["id"] = 999
        for r in pacote["evidencias"]["historico"]["dados"]["observacoes"]:
            r["seller_id"] = 999
        comercial = importlib.import_module("validacao_comercial")
        self.assertTrue(comercial.validar_fila(self.c.banco, self.c.fila_id)[0])
        with self.assertRaisesRegex(RuntimeError, "Contexto comercial aprovado"):
            self.enviar()
        self.assertEqual(self.c.tentativas, [])

    def test_consulta_repetida_nao_e_consumo_nem_envio(self):
        self.iniciar()
        for _ in range(2):
            self.assertTrue(self.s.validar_autorizacao_envio(self.c.fila_id, "telegram", fixtures.DESTINO,
                self.token, self.bloqueio, mensagem=self.c.mensagem_aprovada)[0])
        self.assertEqual(self.c.tentativas, [])
        self.enviar()
        self.assertFalse(self.s.validar_autorizacao_envio(self.c.fila_id, "telegram", fixtures.DESTINO,
            self.token, self.bloqueio, mensagem=self.c.mensagem_aprovada)[0])
        self.assertEqual(len(self.c.tentativas), 1)

    def test_consumo_em_wal_preserva_confirmacao_mas_nao_rearma_token(self):
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            self.assertEqual(con.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        self.iniciar()
        self.enviar()
        self.assertTrue(self.s.confirmar_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
            self.token, self.c.mensagem_aprovada, mensagem_id=4242, bloqueio=self.bloqueio)[0])
        with self.assertRaises(RuntimeError):
            self.enviar()
        self.assertEqual(len(self.c.tentativas), 1)
        self.assertEqual(self.estado(), "confirmada")
        self.assertEqual(self.c.linha("SELECT COUNT(*) FROM publicacoes_enviadas WHERE fila_id=?",
                                     (self.c.fila_id,)), (1,))

    def test_helper_whatsapp_simulado_tambem_consume_antes_do_enter(self):
        # Mesmo contrato de segurança, sem browser, socket ou sessão reais.
        self.enterContext(patch.dict("os.environ", {"WHATSAPP_PUBLICACAO_ATIVA": "true",
            "WHATSAPP_MODO_SIMULACAO": "false", "WHATSAPP_GRUPO_AUTORIZADO": "grupo-sintetico",
            "ML_WHATSAPP_AUTORIZADO": "true"}))
        whatsapp = importlib.import_module("enviar_wpp")
        self.enterContext(patch.object(whatsapp, "GRUPO_AUTORIZADO", "grupo-sintetico"))
        with patch("builtins.input", return_value="PUBLICAR"):
            ok, motivo, token = self.s.reservar_publicacao(self.c.fila_id, "whatsapp", "grupo-sintetico",
                                                         self.c.mensagem_aprovada)
        self.assertTrue(ok, motivo)
        with self.s.adquirir_bloqueio_publicacao(self.c.fila_id, "whatsapp", "grupo-sintetico") as bloqueio:
            self.assertTrue(self.s.iniciar_envio_publicacao(self.c.fila_id, "whatsapp", "grupo-sintetico",
                token, mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)[0])
            with patch.object(whatsapp, "cdp") as cdp, \
                    patch.object(whatsapp, "_avaliar_compositor", return_value={"vazio": True}), \
                    patch.object(whatsapp.time, "sleep"):
                for esperado in (True, False):
                    ok, motivo = whatsapp.enviar_mensagem_preparada(object(), self.c.mensagem_aprovada,
                        fila_id=self.c.fila_id, token_reserva=token, bloqueio=bloqueio, validar_antes=False)
                    self.assertIs(ok, esperado, motivo)
            self.assertEqual(cdp.call_count, 2)  # Um keyDown e um keyUp; sem segundo Enter.

    def test_vinculo_copiado_para_outro_processo_nao_pode_ser_consumido(self):
        self.iniciar()
        pid = self.s.os.getpid()
        # Modela somente o vínculo herdado/copiado, sem iniciar processos reais.
        with patch.object(self.s.os, "getpid", return_value=pid + 100000):
            with self.assertRaises(RuntimeError):
                self.enviar()
        self.assertEqual(self.c.tentativas, [])
        self.assertEqual(self.estado(), "enviando")


class TriagemOperacionalTest(unittest.TestCase):
    def setUp(self):
        self.c = fixtures.CicloCompletoTest()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.gate = importlib.import_module("validacao_comercial")
        self.prova = self.c.comercial.registros[(fixtures.PRODUCT_ID, fixtures.ITEM_ID)]

    def expirar(self):
        antigo = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        self.prova["oferta"]["observado_em"] = antigo
        for evidencia in self.prova["evidencias"].values():
            evidencia["consultado_em"] = antigo

    def mudar_preco(self):
        self.prova["oferta"]["preco"] = 110.0
        self.prova["evidencias"]["item"]["dados"]["price"] = 110.0
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            con.execute("UPDATE fila_publicacao SET preco=110 WHERE id=?", (self.c.fila_id,))
            con.commit()

    def sem_envio(self):
        self.assertEqual(self.c.tentativas, [])
        self.assertEqual(self.c.historicos(), self.c.anteriores)

    def test_fonte_ausente_bloqueia_admissao_mesmo_com_scores_legados_aprovados(self):
        with patch.object(self.gate, "obter_evidencias_confiaveis", return_value=None):
            self.c.modulos["radar_mercadolivrre"].executar_radar()
        self.assertIsNone(self.c.linha("SELECT id FROM fila_publicacao WHERE item_id=?", (fixtures.ITEM_ID,)))
        self.c.edge.assert_not_called()
        self.sem_envio()

    def test_pendente_e_rejeitada_nao_entram_na_fila(self):
        original = copy.deepcopy(self.prova)
        for caso in ("historico", "estoque", "reputacao"):
            self.prova.clear()
            self.prova.update(copy.deepcopy(original))
            if caso == "historico": del self.prova["evidencias"]["historico"]
            elif caso == "estoque": self.prova["evidencias"]["item"]["dados"]["available_quantity"] = 0
            else: self.prova["evidencias"]["vendedor"]["dados"]["seller_reputation"]["level_id"] = "4_light_green"
            with self.subTest(caso=caso):
                self.c.modulos["radar_mercadolivrre"].executar_radar()
                self.assertIsNone(self.c.linha("SELECT id FROM fila_publicacao WHERE item_id=?", (fixtures.ITEM_ID,)))
        self.sem_envio()

    def test_oferta_elegivel_reutiliza_ciclo_e_aprovacao_especifica(self):
        self.c.exigir_ciclo_completo()

    def test_status_legado_mensagem_pronta_nao_libera_pendente_ou_rejeitada(self):
        self.c.preparar()
        original = copy.deepcopy(self.prova)
        for caso, codigo in (("historico", "historico_insuficiente"), ("estoque", "detalhes_incompativeis")):
            self.prova.clear()
            self.prova.update(copy.deepcopy(original))
            if caso == "historico":
                del self.prova["evidencias"]["historico"]
            else:
                self.prova["evidencias"]["item"]["dados"]["available_quantity"] = 0
            with self.subTest(caso=caso):
                ok, motivo, _ = self.gate.validar_fila(self.c.banco, self.c.fila_id)
                self.assertFalse(ok)
                self.assertIn(codigo, motivo)
                self.assertFalse(self.c.publicar())
                self.assertIn(codigo, self.c.saida.getvalue())
                self.assertEqual(self.c.linha("SELECT status FROM fila_publicacao WHERE id=?",
                                             (self.c.fila_id,)), ("mensagem_pronta",))
        self.assertEqual(self.c.aprovacoes, [])
        self.sem_envio()

    def test_fonte_ausente_bloqueia_revalidacao_afiliado_copy_e_publicador(self):
        self.c.preparar()
        original = self.c.modulos["revalidar_oferta"].revalidar_fila(self.c.fila_id)
        chamadas = self.c.http.get.call_count
        geracoes = self.c.edge.call_count
        with patch.object(self.gate, "obter_evidencias_confiaveis", return_value=None):
            r = self.c.modulos["revalidar_oferta"].revalidar_fila(self.c.fila_id)
            self.assertFalse(r["sucesso"])
            self.assertIn("Triagem comercial", r["motivo"])
            ok, motivo = self.c.modulos["processar_prontos"].processar_item(self.c.fila_id)
            self.assertFalse(ok)
            self.assertIn("Triagem comercial", str(motivo))
            afiliado = self.c.modulos["afiliado"]
            self.assertFalse(afiliado.gerar_link_afiliado_automatico(original)["valido"])
            self.assertFalse(afiliado.registrar_verificacao_link(self.c.fila_id,
                "https://meli.la/TESTE_NAO_USAR", {}, False))
            self.assertFalse(importlib.import_module("gerar_promocao").salvar_mensagem_final(self.c.fila_id,
                self.c.mensagem_aprovada))
            self.assertFalse(self.c.publicar())
        self.assertEqual(self.c.http.get.call_count, chamadas)
        self.assertEqual(self.c.edge.call_count, geracoes)
        self.assertEqual(self.c.aprovacoes, [])
        self.sem_envio()

    def test_flags_da_oferta_e_erro_do_fornecedor_nao_sao_evidencias(self):
        self.c.ofertas[0].update(aprovada=True, oferta_valida=True, publicacao_autorizada=True,
                                 triagem_comercial={"estado": "ELEGIVEL_PARA_APROVACAO"})
        with patch.object(self.gate, "obter_evidencias_confiaveis", side_effect=RuntimeError("segredo-ficticio")):
            self.c.modulos["radar_mercadolivrre"].executar_radar()
        self.assertIsNone(self.c.linha("SELECT id FROM fila_publicacao WHERE item_id=?", (fixtures.ITEM_ID,)))
        self.assertNotIn("segredo-ficticio", self.c.saida.getvalue())
        self.sem_envio()

    def test_evidencias_vencidas_durante_confirmacao_bloqueiam_reserva(self):
        self.c.preparar()
        self.c.mudar_apos_aprovar = self.expirar
        self.assertFalse(self.c.publicar())
        self.assertEqual(len(self.c.aprovacoes), 1)
        self.assertIn("nao_verificado", self.c.saida.getvalue())
        self.sem_envio()

    def test_evidencias_vencidas_bloqueiam_admissao(self):
        self.expirar()
        self.c.modulos["radar_mercadolivrre"].executar_radar()
        self.assertIsNone(self.c.linha("SELECT id FROM fila_publicacao WHERE item_id=?", (fixtures.ITEM_ID,)))
        self.assertIn("nao_verificado", self.c.saida.getvalue())
        self.sem_envio()

    def test_contexto_atualmente_elegivel_mas_preco_alterado_exige_nova_aprovacao(self):
        self.c.preparar()
        self.c.mudar_apos_aprovar = self.mudar_preco
        self.assertFalse(self.c.publicar())
        self.assertEqual(len(self.c.aprovacoes), 1)
        self.assertIn("Contexto comercial mudou", self.c.saida.getvalue())
        self.sem_envio()

    def test_estoque_ainda_valido_mas_alterado_exige_nova_aprovacao(self):
        self.c.preparar()
        self.c.mudar_apos_aprovar = lambda: self.prova["evidencias"]["item"]["dados"].update(available_quantity=4)
        self.assertFalse(self.c.publicar())
        self.assertIn("Contexto comercial mudou", self.c.saida.getvalue())
        self.assertEqual(len(self.c.aprovacoes), 1)
        self.sem_envio()

    def test_reconsulta_dos_mesmos_fatos_preserva_aprovacao(self):
        self.c.preparar()
        def reconsultar():
            agora = datetime.now(timezone.utc).isoformat()
            self.prova["oferta"]["observado_em"] = agora
            for evidencia in self.prova["evidencias"].values():
                evidencia["consultado_em"] = agora
        self.c.mudar_apos_aprovar = reconsultar
        self.assertTrue(self.c.publicar(), self.c.saida.getvalue())
        self.assertEqual(len(self.c.aprovacoes), 1)
        self.assertEqual(len(self.c.tentativas), 1)
        self.assertEqual(self.c.historicos(), self.c.anteriores)

    def test_expiracao_apos_envio_nao_impede_registro_do_recibo(self):
        self.c.preparar()
        def transportar(*args, **kw):
            resposta = self.c.post(*args, **kw)
            self.expirar()
            return resposta
        with patch.object(self.c.http, "post", side_effect=transportar):
            self.assertTrue(self.c.publicar(), self.c.saida.getvalue())
        self.assertEqual(len(self.c.aceitas), 1)
        self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?",
                                     (self.c.fila_id,)), ("confirmada",))
        self.assertEqual(self.c.historicos(), self.c.anteriores)

    def test_validador_le_transacao_do_chamador_sem_confirmar_ou_descartar(self):
        self.c.preparar()
        self.assertTrue(self.gate.validar_fila(self.c.banco, self.c.fila_id)[0])
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("UPDATE fila_publicacao SET preco=101 WHERE id=?", (self.c.fila_id,))
            ok, motivo, _ = self.gate.validar_fila(self.c.banco, self.c.fila_id, conexao=con)
            self.assertFalse(ok)
            self.assertIn("contexto_comercial_divergente", motivo)
            self.assertTrue(con.in_transaction)
            self.assertEqual(con.execute("SELECT preco FROM fila_publicacao WHERE id=?",
                                         (self.c.fila_id,)).fetchone(), (101.0,))
            con.rollback()
        self.assertEqual(self.c.linha("SELECT preco FROM fila_publicacao WHERE id=?",
                                     (self.c.fila_id,)), (100.0,))
        self.sem_envio()

    def reservar(self):
        self.c.preparar()
        ok, motivo, token = self.c.s.reservar_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                                                       self.c.mensagem_aprovada)
        self.assertTrue(ok, motivo)
        return token

    def test_preco_alterado_depois_da_reserva_bloqueia_inicio(self):
        token = self.reservar()
        self.mudar_preco()
        with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
            ok, motivo = self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO, token,
                                                          mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)
        self.assertFalse(ok, motivo)
        self.sem_envio()

    def test_reserva_sem_vinculo_comercial_apos_reinicio_nao_pode_enviar(self):
        token = self.reservar()
        with patch.dict(self.c.s._CONTEXTOS_COMERCIAIS_APROVADOS, {}, clear=True):
            with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
                ok, motivo = self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                    token, mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)
        self.assertFalse(ok)
        self.assertIn("Contexto comercial aprovado ausente", motivo)
        self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?",
                                     (self.c.fila_id,)), ("reservada",))
        self.sem_envio()

    def test_adaptador_direto_nao_envia_mensagem_diferente_da_aprovada(self):
        token = self.reservar()
        with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
            self.assertTrue(self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                token, mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)[0])
            with self.assertRaises(RuntimeError):
                self.c.modulos["publicador_telegram"].enviar_para_telegram(self.c.mensagem_aprovada + " alterada",
                    fila_id=self.c.fila_id, token_reserva=token, bloqueio=bloqueio)
        self.sem_envio()

    def test_vencimento_entre_inicio_e_transporte_bloqueia_sem_post(self):
        token = self.reservar()
        with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
            self.assertTrue(self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                token, mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)[0])
            self.expirar()
            with self.assertRaises(RuntimeError):
                self.c.modulos["publicador_telegram"].enviar_para_telegram(self.c.mensagem_aprovada,
                    fila_id=self.c.fila_id, token_reserva=token, bloqueio=bloqueio)
        self.sem_envio()

    def test_destino_diferente_nao_reutiliza_reserva(self):
        token = self.reservar()
        with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", "outro-destino-sintetico") as bloqueio:
            ok, _ = self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", "outro-destino-sintetico", token,
                mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)
        self.assertFalse(ok)
        self.sem_envio()

    def test_desativacao_apos_reserva_bloqueia_inicio_sem_alterar_estado(self):
        token = self.reservar()
        with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
            for alteracao in ({"PUBLICACAO_ATIVA": "false"}, {"MODO_SIMULACAO": "true"},
                    {"ML_TELEGRAM_AUTORIZADO": "false"}, {"TELEGRAM_CHAT_ID_AUTORIZADO": "outro"}):
                with self.subTest(alteracao=alteracao), patch.dict("os.environ", alteracao):
                    ok, motivo = self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                        token, mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)
                    self.assertFalse(ok, motivo)
                    self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?",
                        (self.c.fila_id,)), ("reservada",))
        self.sem_envio()

    def test_desativacao_apos_inicio_bloqueia_transporte_e_preserva_incerteza(self):
        token = self.reservar()
        with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
            self.assertTrue(self.c.s.iniciar_envio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
                token, mensagem=self.c.mensagem_aprovada, bloqueio=bloqueio)[0])
            for alteracao in ({"PUBLICACAO_ATIVA": "false"}, {"MODO_SIMULACAO": "true"},
                    {"ML_TELEGRAM_AUTORIZADO": "false"}, {"TELEGRAM_CHAT_ID_AUTORIZADO": "outro"}):
                with self.subTest(alteracao=alteracao), patch.dict("os.environ", alteracao):
                    with self.assertRaises(RuntimeError):
                        self.c.modulos["publicador_telegram"].enviar_para_telegram(self.c.mensagem_aprovada,
                            fila_id=self.c.fila_id, token_reserva=token, bloqueio=bloqueio)
                    self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?",
                        (self.c.fila_id,)), ("enviando",))
        self.sem_envio()

    def test_link_operacional_rejeita_credenciais_porta_e_caracteres_inseguros(self):
        for url in ("https://usuario:segredo-ficticio@meli.la/FICTICIO", "https://meli.la:444/FICTICIO",
                    "https://meli.la/FICTICIO\n", "https://meli.la/"):
            with self.subTest(url=url):
                self.assertFalse(self.c.s.validar_link_afiliado(url)[0])

    def test_alias_de_canal_nao_cria_segunda_reserva_para_mesmo_destino(self):
        self.reservar()
        for canal, destino in (("Telegram", fixtures.DESTINO), (" telegram", fixtures.DESTINO),
                ("telegram ", fixtures.DESTINO), ("telegram", fixtures.DESTINO + " "),
                ("telegram", " " + fixtures.DESTINO)):
            with self.subTest(canal=canal, destino=destino):
                ok, motivo, token = self.c.s.reservar_publicacao(self.c.fila_id, canal, destino,
                    self.c.mensagem_aprovada)
                self.assertFalse(ok, motivo)
                self.assertIsNone(token)
        self.assertEqual(self.c.linha("SELECT COUNT(*) FROM controle_publicacao WHERE fila_id=?",
            (self.c.fila_id,)), (1,))
        self.sem_envio()

    def test_reserva_canonica_nao_ignora_controle_legado_com_alias(self):
        self.reservar()
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            con.execute("UPDATE controle_publicacao SET canal=' Telegram ', destino=destino || char(9) WHERE fila_id=?",
                (self.c.fila_id,))
            con.commit()
        ok, motivo, token = self.c.s.reservar_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO,
            self.c.mensagem_aprovada)
        self.assertFalse(ok, motivo)
        self.assertIsNone(token)
        self.assertEqual(self.c.linha("SELECT COUNT(*) FROM controle_publicacao WHERE fila_id=?",
            (self.c.fila_id,)), (1,))
        self.assertEqual(self.c.linha("SELECT canal,destino FROM controle_publicacao WHERE fila_id=?",
            (self.c.fila_id,)), (" Telegram ", fixtures.DESTINO + "\t"))
        self.sem_envio()

    def test_sql_direto_e_estado_manual_nao_substituem_autorizacao_comercial(self):
        self.c.preparar()
        mensagem = self.c.mensagem_aprovada
        token = "reserva-exclusivamente-ficticia"
        hash_mensagem = self.c.s.gerar_hash_mensagem(mensagem)
        hash_token = self.c.s._hash_token_reserva(token)
        hash_confirmacao = self.c.s._hash_confirmacao_humana(self.c.fila_id, "telegram", fixtures.DESTINO, hash_mensagem)
        sql = """INSERT INTO controle_publicacao
            (fila_id,canal,destino,estado,token_hash,hash_mensagem,confirmacao_hash)
            VALUES(?,'telegram',?,?,?,?,?)"""
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "CHECK"):
                con.execute(sql, (self.c.fila_id, fixtures.DESTINO, "APROVADO_MANUALMENTE",
                    hash_token, hash_mensagem, hash_confirmacao))
            # Um registro estruturalmente válido pode ser escrito por quem já
            # possui acesso SQL. Ele não é prova de confirmação humana efetiva.
            con.execute(sql, (self.c.fila_id, fixtures.DESTINO, "enviando",
                hash_token, hash_mensagem, hash_confirmacao))
            con.commit()
        self.assertTrue(self.gate.validar_fila(self.c.banco, self.c.fila_id)[0])
        with patch.dict(self.c.s._CONTEXTOS_COMERCIAIS_APROVADOS, {}, clear=True):
            with self.c.s.adquirir_bloqueio_publicacao(self.c.fila_id, "telegram", fixtures.DESTINO) as bloqueio:
                ok, motivo = self.c.s.validar_autorizacao_envio(self.c.fila_id, "telegram", fixtures.DESTINO,
                    token, bloqueio, mensagem=mensagem)
                self.assertFalse(ok)
                self.assertIn("Contexto comercial aprovado ausente", motivo)
                with self.assertRaisesRegex(RuntimeError, "Contexto comercial aprovado ausente"):
                    self.c.modulos["publicador_telegram"].enviar_para_telegram(mensagem,
                        fila_id=self.c.fila_id, token_reserva=token, bloqueio=bloqueio)
        self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?",
            (self.c.fila_id,)), ("enviando",))
        self.sem_envio()


if __name__ == "__main__":
    unittest.main()

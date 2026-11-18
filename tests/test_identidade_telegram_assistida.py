"""Identidades públicas oficiais, somente SQLite temporário e HTTP simulado."""
import contextlib
import importlib
import io
import json
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import test_publicacao_assistida as fixtures


class IdentidadeTelegramTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.PublicacaoAssistidaTest()
        self.f.setUp()  # Instala barreiras de rede/segredos/SQLite ANTES dos imports.
        self.addCleanup(self.f.doCleanups)
        self.m, self.s = self.f.m, self.f.servico
        self.config = dict(destino=fixtures.DESTINO, bot_id=8986443550,
            bot_username="DrizvBot", canal_username="achadinhosclubr")

    def alterar_recibo(self, alterar):
        def resposta(metodo, r):
            if metodo == "sendMessage": alterar(r)
        self.f.modificar_resposta = resposta

    def test_outro_canal_com_nome_visual_igual_nao_pode_ser_configurado(self):
        for campo, valor in (("destino", "-1001234567890"), ("canal_username", "outro_canal"),
                             ("bot_id", 123456), ("bot_username", "OutroBot")):
            with self.subTest(campo=campo), self.assertRaisesRegex(ValueError, "identidade_oficial_telegram_divergente"):
                self.s.salvar_configuracao_publica({**self.config, campo: valor})
        self.assertIsNone(self.s.configuracao_publica())
        self.assertEqual(self.f.chamadas, [])

    def test_recibo_sender_chat_diferente_nao_confirma_apos_post(self):
        self.alterar_recibo(lambda r: r.update(sender_chat=dict(id=-1001111111111, type="channel")))
        resultado = self.f.enviar()
        self.assertEqual(resultado["estado"], "INCERTA")
        self.assertEqual(resultado["codigo"], "recibo_telegram_sender_chat_divergente")
        p = self.s.consultar(self.f.id)
        self.assertEqual(p["recibo"]["message_id"], 42)
        self.assertEqual(self.f.chamadas.count("sendMessage"), 1)
        with self.assertRaises(ValueError): self.f.enviar(p)
        self.assertEqual(self.f.chamadas.count("sendMessage"), 1)

    def test_chat_tipo_incorreto_bloqueia_mesmo_com_id_igual(self):
        self.alterar_recibo(lambda r: r["chat"].update(type="supergroup"))
        r = self.f.enviar()
        self.assertEqual(r["estado"], "INCERTA")
        self.assertEqual(r["codigo"], "recibo_telegram_chat_divergente")

    def test_username_retornado_divergente_nao_confirma(self):
        self.alterar_recibo(lambda r: r["chat"].update(username="outro_canal"))
        r = self.f.enviar()
        self.assertEqual(r["estado"], "INCERTA")
        self.assertEqual(r["codigo"], "recibo_telegram_chat_divergente")

    def test_signature_invalida_nao_confirma_nem_vaza_valor(self):
        self.alterar_recibo(lambda r: r.update(author_signature={"segredo_ficticio": "NAO_REPRODUZIR"}))
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            r = self.f.enviar()
        self.assertEqual(r["estado"], "INCERTA")
        self.assertEqual(r["codigo"], "recibo_telegram_author_signature_invalida")
        self.assertNotIn("NAO_REPRODUZIR", saida.getvalue() + json.dumps(self.s.consultar(self.f.id)))

    def test_signature_valida_e_metadado_nao_nome_ou_avatar_do_canal(self):
        self.alterar_recibo(lambda r: r.update(author_signature="Assinatura pública fictícia"))
        self.assertEqual(self.f.enviar()["estado"], "CONFIRMADA")
        p = self.s.consultar(self.f.id)
        self.assertTrue(p["recibo"]["author_signature_presente"])
        self.assertNotIn("Assinatura pública fictícia", json.dumps(p))

    def test_sender_chat_ausente_e_permitido_pela_bot_api_sem_inventar_remetente(self):
        self.alterar_recibo(lambda r: r.pop("sender_chat"))
        self.assertEqual(self.f.enviar()["estado"], "CONFIRMADA")
        self.assertIsNone(self.s.consultar(self.f.id)["recibo"]["sender_chat_id"])

    def test_campos_opcionais_presentes_com_null_nao_sao_ausencia(self):
        self.alterar_recibo(lambda r: r.update(sender_chat=None))
        self.assertEqual(self.f.enviar()["codigo"], "recibo_telegram_sender_chat_divergente")

    def test_from_de_outro_bot_nao_confirma(self):
        self.alterar_recibo(lambda r: r.update(**{"from": {"id": 123456, "is_bot": True}}))
        self.assertEqual(self.f.enviar()["codigo"], "recibo_telegram_from_divergente")

    def test_recibo_oficial_nao_depende_de_maiusculas_no_titulo(self):
        self.alterar_recibo(lambda r: r["chat"].update(title="Achadinhos Club"))
        self.assertEqual(self.f.enviar()["estado"], "CONFIRMADA")
        r = self.s.consultar(self.f.id)["recibo"]
        self.assertEqual(r["chat_id"], -1004428293625)
        self.assertEqual(r["sender_chat_id"], -1004428293625)
        self.assertFalse(r["author_signature_presente"])

    def test_message_id_booleano_nao_e_recibo(self):
        self.alterar_recibo(lambda r: r.update(message_id=True))
        self.assertEqual(self.f.enviar()["codigo"], "recibo_telegram_message_id_invalido")

    def test_username_opcional_ausente_na_mensagem_nao_invalida_id_oficial(self):
        def alterar(r):
            r["chat"].pop("username")
            r["sender_chat"].pop("username")
        self.alterar_recibo(alterar)
        self.assertEqual(self.f.enviar()["estado"], "CONFIRMADA")
        self.assertIsNone(self.s.consultar(self.f.id)["recibo"]["chat_username"])

    def test_bot_oficial_e_assinatura_sao_distintos_do_sender_chat(self):
        self.alterar_recibo(lambda r: r.update(**{"from": dict(id=8986443550, is_bot=True,
            username="DRIZVBOT", first_name="Achadinhos Club"), "author_signature": "Achadinhos Club"}))
        self.assertEqual(self.f.enviar()["estado"], "CONFIRMADA")
        r = self.s.consultar(self.f.id)["recibo"]
        self.assertEqual(r["from_bot_id"], 8986443550)
        self.assertEqual(r["sender_chat_id"], -1004428293625)
        self.assertTrue(r["author_signature_presente"])

    def test_previa_mostra_apenas_referencia_sanitizada_sem_pedir_credencial(self):
        self.alterar_recibo(lambda r: r.update(author_signature="NOME_FICTICIO_NAO_REGISTRAR"))
        self.assertEqual(self.f.enviar()["estado"], "CONFIRMADA")
        cli = importlib.import_module("publicar_assistido")
        with patch("builtins.input", side_effect=[f"previa {self.f.id}", "sair"]), \
                patch("getpass.getpass", side_effect=AssertionError("Nenhum token")), \
                contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(cli.main(["--diretorio-revisao", str(self.s.repo.raiz)]), 0)
        self.assertIn('"chat_id": -1004428293625', saida.getvalue())
        self.assertIn('"sender_chat_id": -1004428293625', saida.getvalue())
        self.assertIn('"author_signature_presente": true', saida.getvalue())
        self.assertNotIn("NOME_FICTICIO_NAO_REGISTRAR", saida.getvalue())
        self.assertEqual(self.f.chamadas.count("sendMessage"), 1)

    def test_config_antiga_exige_edicao_explicita_sem_perder_formulario(self):
        antigo = {**self.config, "canal_username": "outro_canal"}
        with self.s.repo.transacao(escrever=True) as con:
            con.execute("INSERT INTO configuracao_assistida(id,registro) VALUES(1,?)", (json.dumps(antigo),))
        cli = importlib.import_module("publicar_assistido")
        respostas = ["SIM", "EDITAR", "canal_username", "achadinhosclubr", "PRONTO", "SIM", self.f.url,
            "1", self.f.oferta["item_id"], "100", "100,00", "5_green", *(["SIM"] * len(self.m.DECLARACOES))]
        with patch("builtins.input", side_effect=respostas), contextlib.redirect_stdout(io.StringIO()) as saida:
            p = cli.formulario_conferencia(self.f.fila.ficha(self.f.id), self.s, self.f.agora)
        self.assertIn("Identidade oficial divergente", saida.getvalue())
        self.assertEqual(p["canal_username"], "achadinhosclubr")
        self.assertEqual(self.f.chamadas, [])

    def test_send_message_tem_so_chat_id_numerico_e_texto_sem_send_as_inventado(self):
        pedidos = []
        def responder(pedido):
            pedidos.append(pedido)
            return self.f.responder(pedido)
        self.f.transporte = fixtures.coleta.httpx.MockTransport(responder)
        p = self.f.preparar()
        self.assertEqual(self.f.enviar(p)["estado"], "CONFIRMADA")
        post = [r for r in pedidos if r.url.path.endswith("/sendMessage")]
        self.assertEqual(len(post), 1)
        self.assertEqual(parse_qs(post[0].content.decode()), {"chat_id": [fixtures.DESTINO], "text": [p["mensagem"]]})

    def test_conferencia_antiga_com_outro_canal_e_bloqueada_antes_da_rede(self):
        p = self.f.preparar()
        p.update(destino="-1001234567890", canal_username="outro_canal")
        p["hash"] = self.m._hash(p)
        with self.s.repo.transacao(escrever=True) as con:
            self.s._salvar(con, p)  # Simula snapshot legítimo produzido pela versão antiga.
        with self.assertRaisesRegex(ValueError, "identidade_oficial_telegram_divergente"):
            self.f.enviar(p)
        self.assertEqual(self.f.chamadas, [])

    def test_config_antiga_pode_ser_lida_para_correcao_mas_nao_reaprovada(self):
        antigo = {**self.config, "destino": "-1001234567890", "canal_username": "outro_canal"}
        with self.s.repo.transacao(escrever=True) as con:
            con.execute("INSERT INTO configuracao_assistida(id,registro) VALUES(1,?)", (json.dumps(antigo),))
        self.assertEqual(self.s.configuracao_publica(), antigo)
        with self.assertRaisesRegex(ValueError, "identidade_oficial_telegram_divergente"):
            self.s.salvar_configuracao_publica(antigo)
        self.s.salvar_configuracao_publica(self.config)
        self.assertEqual(self.s.configuracao_publica(), self.config)

    def test_confirmacao_antiga_em_outro_canal_preserva_bloqueio_e_historico(self):
        p = self.f.preparar()
        p.update(destino="-1001234567890", canal_username="outro_canal", estado="CONFIRMADA",
            recibo=dict(message_id=99, chat_id=-1001234567890))
        p["hash"] = self.m._hash(p)
        with self.s.repo.transacao(escrever=True) as con: self.s._salvar(con, p)
        self.s.salvar_configuracao_publica(self.config)
        self.assertEqual(self.s.consultar(self.f.id), p)
        with self.assertRaisesRegex(ValueError, "ja_consumido_ou_incerto"): self.f.preparar()
        with self.assertRaises(ValueError): self.f.enviar(p)
        self.assertEqual(self.f.chamadas, [])

    def test_sender_divergente_preserva_bloqueio_delete_wal_apos_reinicio(self):
        revisao = importlib.import_module("revisao_manual")
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                fila = revisao.FilaRevisaoPersistente(self.f.f.raiz / modo / "revisao_manual")
                id = fila.adicionar(self.f.oferta)
                fila.anexar_link_declarado(id, "https://meli.la/FICTICIO", contexto=fila.ficha(id)["contexto"])
                s = self.m.PublicacaoAssistida(fila, relogio=lambda: self.f.agora)
                with contextlib.closing(sqlite3.connect(s.repo.banco)) as con:
                    self.assertEqual(con.execute("PRAGMA journal_mode=" + modo).fetchone()[0].upper(), modo)
                p = s.conferir(id, **self.config, conferencia=self.f.conferencia, destino_observado=self.f.url)
                self.alterar_recibo(lambda r: r["sender_chat"].update(id=-1001111111111))
                with self.m.TelegramAssistido(fixtures.TOKEN, transporte=self.f.transporte) as api:
                    self.assertEqual(s.enviar(id, p["hash"], self.m.frase_confirmacao(p), api=api, autorizado=True)["estado"], "INCERTA")
                reaberta = self.m.PublicacaoAssistida(revisao.FilaRevisaoPersistente(fila._repositorio.raiz))
                self.assertEqual(reaberta.consultar(id)["recibo"]["message_id"], 42)
                with self.assertRaises(ValueError):
                    reaberta.enviar(id, p["hash"], self.m.frase_confirmacao(p), api=None, autorizado=True)
        self.assertEqual(self.f.chamadas.count("sendMessage"), 2)


class IdentidadeTelegramLegadoTest(unittest.TestCase):
    def setUp(self):
        import test_ciclo_completo as ciclo
        self.c = ciclo.CicloCompletoTest()
        self.c.setUp()  # Transporte falso e barreiras anteriores a imports operacionais.
        self.addCleanup(self.c.doCleanups)
        self.c.preparar()
        self.m = self.c.modulos["publicador_telegram"]

    def test_transporte_legado_nao_pode_enviar_a_outro_destino(self):
        with patch.object(self.m, "TELEGRAM_CHAT_ID", "-1001234567890"), \
                patch.object(self.m, "validar_autorizacao_envio", return_value=(True, "fixture")), \
                patch.object(self.m.httpx, "post") as post:
            with self.assertRaisesRegex(RuntimeError, "identidade_oficial_telegram_divergente"):
                self.m.enviar_para_telegram(self.c.mensagem_aprovada)
            post.assert_not_called()

    def test_transporte_legado_recusa_token_de_outro_bot_antes_do_http(self):
        with patch.object(self.m, "TELEGRAM_BOT_TOKEN", "123456:TOKEN_FICTICIO_DE_OUTRO_BOT"), \
                patch.object(self.m, "validar_autorizacao_envio", return_value=(True, "fixture")), \
                patch.object(self.m.httpx, "post") as post:
            with self.assertRaisesRegex(RuntimeError, "identidade_bot_oficial_divergente"):
                self.m.enviar_para_telegram(self.c.mensagem_aprovada)
            post.assert_not_called()

    def test_legado_sender_divergente_apos_aceitacao_fica_incerto_sem_reenvio(self):
        def responder(*a, **kw):
            resposta = self.c.post(*a, **kw)
            resposta.dados["result"]["sender_chat"]["id"] = -1001111111111
            return resposta
        with patch.object(self.m.httpx, "post", side_effect=responder):
            self.assertFalse(self.c.publicar())
            self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.c.fila_id,)), ("incerta",))
            self.assertFalse(self.c.publicar())
        self.assertEqual(len(self.c.aceitas), 1)
        self.assertEqual(len(self.c.tentativas), 1)


if __name__ == "__main__": unittest.main()

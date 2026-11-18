"""Modo assistido: SQLite temporário e Telegram exclusivamente simulado."""
import contextlib
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
import sqlite3
import threading
import unittest
import os
import gzip
from unittest.mock import patch, Mock

import test_homologacao_coleta as coleta

DESTINO = "-1004428293625"  # ID público; transporte permanece exclusivamente simulado.
TOKEN = "123456:token_ficticio_apenas_para_teste_12345"


class PublicacaoAssistidaTest(unittest.TestCase):
    def setUp(self):
        self.f = coleta.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.m = importlib.import_module("publicacao_assistida")
        revisao = importlib.import_module("revisao_manual")
        self.fila = revisao.FilaRevisaoPersistente(self.f.raiz / "revisao_manual")
        self.agora = datetime.now(timezone.utc)
        self.servico = self.m.PublicacaoAssistida(self.fila, relogio=lambda: self.agora)
        self.oferta = dict(nome="Fone Bluetooth 5.3 EXCLUSIVAMENTE FICTÍCIO Preto", preco=100,
            moeda="BRL", item_id="MLB900002", product_id="MLB900001", vendedor=100,
            variacao={"id": None}, observado_em=self.agora.isoformat())
        self.id = self.fila.adicionar(self.oferta)
        self.fila.anexar_link_declarado(self.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.id)["contexto"])
        self.conferencia = {k: True for k in self.m.DECLARACOES}
        self.conferencia.update(item_id="MLB900002", seller_id=100, preco=100, variation_id=None, reputacao="5_green")
        self.url = "https://www.mercadolivre.com.br/p/MLB900001?wid=MLB900002"
        self.chamadas = []
        self.falha = None
        self.alterar = None
        self.modificar_resposta = None
        self.transporte = coleta.httpx.MockTransport(self.responder)

    def preparar(self):
        return self.servico.conferir(self.id, destino=DESTINO, bot_id=8986443550, bot_username="DrizvBot",
            canal_username="achadinhosclubr", conferencia=self.conferencia, destino_observado=self.url)

    def responder(self, pedido):
        from urllib.parse import parse_qs
        self.chamadas.append(pedido.url.path.rsplit("/", 1)[1])
        self.assertEqual(pedido.method, "POST")
        self.assertEqual(pedido.url.host, "api.telegram.org")
        metodo = self.chamadas[-1]
        if self.alterar: self.alterar(metodo)
        if metodo == "getMe": resultado = dict(id=8986443550, is_bot=True, username="DrizvBot")
        elif metodo == "getChat": resultado = dict(id=int(DESTINO), type="channel", username="achadinhosclubr")
        elif metodo == "getChatMember": resultado = dict(status="administrator", can_post_messages=True,
            user=dict(id=8986443550, is_bot=True))
        elif metodo == "sendMessage":
            if self.falha == "timeout": raise coleta.httpx.ReadTimeout("não imprimir " + TOKEN)
            if self.falha == "http": return coleta.httpx.Response(403, text=TOKEN, request=pedido)
            if self.falha == "malformada": return coleta.httpx.Response(200, content=b"{nao_json", request=pedido)
            if self.falha == "excessiva": return coleta.httpx.Response(200, stream=coleta.httpx.ByteStream(b"x"*65537), request=pedido)
            if self.falha == "gzip": return coleta.httpx.Response(200, headers={"content-encoding": "gzip"},
                stream=coleta.httpx.ByteStream(gzip.compress(b"x"*100000)), request=pedido)
            if self.falha == "redirect": return coleta.httpx.Response(302, headers={"Location": "https://origem-proibida.invalid"}, request=pedido)
            texto = parse_qs(pedido.content.decode())["text"][0]
            resultado = dict(message_id=42, chat=dict(id=int(DESTINO), type="channel", username="achadinhosclubr"),
                sender_chat=dict(id=int(DESTINO), type="channel", username="achadinhosclubr"), text=texto)
            if self.falha == "recibo": resultado["chat"]["id"] = -100999
        else: raise AssertionError("Método não permitido")
        if self.falha == metodo:
            resultado = dict(id=-1, type="group", username="Outro", is_bot=False)
        if self.modificar_resposta: self.modificar_resposta(metodo, resultado)
        return coleta.httpx.Response(200, json=dict(ok=True, result=resultado), request=pedido)

    def enviar(self, p=None, *, autorizado=True, confirmacao=None):
        p = p or self.preparar()
        with self.m.TelegramAssistido(TOKEN, transporte=self.transporte) as api:
            return self.servico.enviar(self.id, p["hash"], confirmacao or self.m.frase_confirmacao(p),
                api=api, autorizado=autorizado)

    def test_desabilitado_por_padrao_nao_faz_chamadas(self):
        p = self.preparar()
        api = Mock(side_effect=AssertionError("Nenhuma rede"))
        r = self.servico.enviar(self.id, p["hash"], self.m.frase_confirmacao(p), api=api)
        self.assertEqual(r["codigo"], "modo_assistido_desabilitado")
        self.assertEqual(self.chamadas, [])

    def test_envia_uma_vez_apos_confirmacao_exata_sem_provas_comerciais_inventadas(self):
        p = self.preparar()
        r = self.enviar(p)
        self.assertEqual(r["estado"], "CONFIRMADA", r)
        self.assertEqual(self.chamadas, ["getMe", "getChat", "getChatMember", "sendMessage"])
        self.assertFalse(self.fila.ficha(self.id)["comercial_verificado"])
        self.assertFalse(p["comercial_verificado"])
        self.assertFalse(p["comissao_comprovada"])
        with self.assertRaises(ValueError): self.preparar()
        self.assertEqual(self.chamadas.count("sendMessage"), 1)

    def test_conferencia_incompleta_nao_prepara(self):
        for campo in self.m.DECLARACOES:
            original = self.conferencia[campo]
            self.conferencia[campo] = False
            with self.subTest(campo=campo), self.assertRaises(ValueError): self.preparar()
            self.conferencia[campo] = original

    def test_preco_vendedor_item_variacao_ou_reputacao_divergentes_bloqueiam(self):
        for campo, valor in (("preco", 99), ("seller_id", 999), ("item_id", "MLB900003"),
                             ("variation_id", 1), ("reputacao", "4_light_green")):
            anterior = self.conferencia[campo]
            self.conferencia[campo] = valor
            with self.subTest(campo=campo), self.assertRaises(ValueError): self.preparar()
            self.conferencia[campo] = anterior

    def test_destino_afiliado_de_outro_anuncio_e_rejeitado(self):
        self.url = "https://www.mercadolivre.com.br/p/MLB900001?wid=MLB999999"
        with self.assertRaises(ValueError): self.preparar()

    def test_produto_sem_item_na_url_exige_declaracao_exata_humana_sem_promover_prova(self):
        self.url = "https://www.mercadolivre.com.br/p/MLB900001"
        p = self.preparar()
        self.assertEqual(p["origem"], "DECLARACAO_HUMANA")
        self.assertFalse(p["comissao_comprovada"])

    def test_confirmacao_errada_hash_ou_canal_errados_nao_fazem_chamadas(self):
        p = self.preparar()
        with self.assertRaises(ValueError): self.enviar(p, confirmacao="PUBLICAR")
        with self.assertRaises(ValueError): self.enviar({**p, "hash": "0" * 64})
        with self.assertRaises(ValueError): self.enviar(p, confirmacao=self.m.frase_confirmacao(p).replace(DESTINO, "-100888"))
        self.assertEqual(self.chamadas, [])

    def test_conferencia_expirada_bloqueia_antes_de_rede(self):
        p = self.preparar()
        self.agora += timedelta(minutes=16)
        with self.assertRaises(ValueError): self.enviar(p)
        self.assertEqual(self.chamadas, [])

    def test_mudanca_na_oferta_link_ou_decisao_invalida(self):
        p = self.preparar()
        self.fila.decidir(self.id, "AGUARDAR", contexto=self.fila.ficha(self.id)["contexto"], confirmacao=f"AGUARDAR {self.id}")
        with self.assertRaises(ValueError): self.enviar(p)
        self.assertEqual(self.chamadas, [])

    def test_mudanca_durante_preverificacao_impede_send(self):
        p = self.preparar()
        def alterar(metodo):
            if metodo == "getChatMember":
                self.fila.atualizar(self.id, {**self.oferta, "preco": 101})
        self.alterar = alterar
        with self.assertRaises(ValueError): self.enviar(p)
        self.assertNotIn("sendMessage", self.chamadas)

    def test_timeout_fica_incerto_apos_reabrir_sem_reenvio(self):
        p = self.preparar()
        self.falha = "timeout"
        self.assertEqual(self.enviar(p)["estado"], "INCERTA")
        outro = self.m.PublicacaoAssistida(self.fila)
        self.assertEqual(outro.consultar(self.id)["estado"], "INCERTA")
        with self.assertRaises(ValueError): self.enviar(p)
        with self.assertRaises(ValueError): self.preparar()
        self.assertEqual(self.chamadas.count("sendMessage"), 1)

    def test_http_de_erro_ou_recibo_divergente_nunca_confirmam(self):
        self.falha = "http"
        self.assertEqual(self.enviar()["estado"], "INCERTA")
        self.assertNotIn(TOKEN, str(self.servico.consultar(self.id)))

    def test_bot_canal_publico_e_permissao_verificados_antes_do_envio(self):
        p = self.preparar()
        for metodo in ("getMe", "getChat", "getChatMember"):
            self.falha = metodo
            r = self.enviar(p)
            self.assertEqual(r["estado"], "BLOQUEADA")
            self.assertNotIn("sendMessage", self.chamadas)

    def test_concorrencia_so_um_send(self):
        p = self.preparar()
        entrou, liberar = threading.Event(), threading.Event()
        resultados = []
        def alterar(metodo):
            if metodo == "sendMessage":
                entrou.set()
                if not liberar.wait(10): raise AssertionError("Sincronização falhou")
        self.alterar = alterar
        t = threading.Thread(target=lambda: resultados.append(self.enviar(p)))
        t.start()
        try:
            self.assertTrue(entrou.wait(10))
            with self.assertRaises(ValueError): self.enviar(p)
        finally:
            liberar.set()
            t.join(10)
        self.assertEqual(resultados[0]["estado"], "CONFIRMADA")
        self.assertEqual(self.chamadas.count("sendMessage"), 1)

    def test_falha_de_gravacao_depois_do_recibo_preserva_bloqueio(self):
        p = self.preparar()
        gravar = self.servico._salvar
        def falhar(con, registro):
            if registro["estado"] == "CONFIRMADA": raise sqlite3.OperationalError("falha fictícia")
            return gravar(con, registro)
        with patch.object(self.servico, "_salvar", side_effect=falhar):
            r = self.enviar(p)
        self.assertEqual(r["estado"], "INCERTA")
        self.assertEqual(self.servico.consultar(self.id)["estado"], "ENVIANDO")
        with self.assertRaises(ValueError): self.preparar()

    def test_mensagem_sem_historico_nao_promete_desconto_ou_repete_titulo(self):
        o = {**self.oferta, "nome": "Fone Bluetooth Sintético " + "Modelo de demonstração " * 5}
        self.fila.atualizar(self.id, o)
        self.fila.anexar_link_declarado(self.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.id)["contexto"])
        p = self.preparar()
        self.assertIn("Publicidade", p["mensagem"])
        self.assertEqual(p["mensagem"].count(p["mensagem"].splitlines()[0][3:].rstrip("…")), 1)
        self.assertNotIn("%", p["mensagem"])
        self.assertNotIn("menor preço", p["mensagem"])
        for nome in ("Fone Economize R$ 50", "Fone 30%", "Fone com desconto", "Fone cupom"):
            self.fila.atualizar(self.id, {**self.oferta, "nome": nome})
            self.fila.anexar_link_declarado(self.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.id)["contexto"])
            with self.subTest(nome=nome), self.assertRaisesRegex(ValueError, "alegacao"):
                self.preparar()

    def test_fluxo_automatizado_nao_recebe_autorizacao_do_assistido(self):
        self.enviar()
        automatizado = importlib.import_module("fluxo_semiautomatico").FluxoSemiautomatico(self.fila)
        with self.assertRaises(ValueError): automatizado.preparar(self.id, DESTINO)
        self.assertIsNone(importlib.import_module("validacao_comercial").obter_evidencias_confiaveis("MLB900001", "MLB900002"))

    def test_sem_autorizacao_cli_nao_pede_token_nem_envia(self):
        cli = importlib.import_module("publicar_assistido")
        with patch("builtins.input", side_effect=["publicar 1", "sair"]), patch("getpass.getpass", side_effect=AssertionError("Token proibido")), contextlib.redirect_stdout(io.StringIO()) as s:
            self.assertEqual(cli.main(["--diretorio-revisao", str(self.f.raiz / "revisao_manual")]), 0)
        self.assertIn("modo_assistido_desabilitado", s.getvalue())
        self.assertEqual(self.chamadas, [])

    def test_helper_de_transporte_direto_sem_permissao_nao_envia(self):
        p = self.preparar()
        with self.m.TelegramAssistido(TOKEN, transporte=self.transporte) as api:
            with self.assertRaises(self.m.FalhaTelegramAssistido): api.enviar(p)
            with self.assertRaises(self.m.FalhaTelegramAssistido):
                api._chamar("sendMessage", {"chat_id": DESTINO, "text": p["mensagem"]})
        self.assertEqual(self.chamadas, [])

    def test_canal_privado_ou_bot_sem_permissao_nao_publica(self):
        p = self.preparar()
        for falha in ("privado", "sem_permissao"):
            def modificar(metodo, r):
                if metodo == "getChat" and falha == "privado": r.pop("username", None)
                if metodo == "getChatMember" and falha == "sem_permissao": r["can_post_messages"] = False
            self.modificar_resposta = modificar
            self.assertEqual(self.enviar(p)["estado"], "BLOQUEADA")
            self.assertNotIn("sendMessage", self.chamadas)

    def test_recibo_de_outro_chat_e_incerto(self):
        self.falha = "recibo"
        self.assertEqual(self.enviar()["estado"], "INCERTA")
        self.assertEqual(self.chamadas.count("sendMessage"), 1)

    def test_reinicio_em_delete_e_wal_preserva_sucesso_e_incerteza(self):
        revisao = importlib.import_module("revisao_manual")
        for modo in ("DELETE", "WAL"):
            for resultado in ("ok", "timeout"):
                diretorio = self.f.raiz / (modo+resultado) / "revisao_manual"
                self.fila = revisao.FilaRevisaoPersistente(diretorio)
                self.servico = self.m.PublicacaoAssistida(self.fila, relogio=lambda: self.agora)
                self.id = self.fila.adicionar(self.oferta)
                self.fila.anexar_link_declarado(self.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.id)["contexto"])
                with contextlib.closing(sqlite3.connect(self.fila._repositorio.banco)) as con:
                    con.execute("PRAGMA journal_mode="+modo)
                self.falha = resultado
                with self.subTest(modo=modo, resultado=resultado):
                    self.assertEqual(self.enviar()["estado"], "CONFIRMADA" if resultado == "ok" else "INCERTA")
                    fila_reaberta = revisao.FilaRevisaoPersistente(diretorio)
                    outro = self.m.PublicacaoAssistida(fila_reaberta)
                    self.assertIn(outro.consultar(self.id)["estado"], {"CONFIRMADA", "INCERTA"})
                    with self.assertRaises(ValueError): self.preparar()

    def test_link_modificado_invalida_conferencia(self):
        p = self.preparar()
        self.fila.anexar_link_declarado(self.id, "https://meli.la/OUTRO", contexto=self.fila.ficha(self.id)["contexto"])
        with self.assertRaises(ValueError): self.enviar(p)
        self.assertEqual(self.chamadas, [])

    def test_envio_automatico_preexistente_bloqueia_assistido(self):
        m = importlib.import_module("fluxo_semiautomatico")
        fluxo = m.FluxoSemiautomatico(self.fila)
        p = fluxo.preparar(self.id, DESTINO)
        with fluxo.repo.transacao(escrever=True) as con:
            p.update(estado="SOLICITADA")
            fluxo.repo.salvar_preparacao(con, p)
        with self.assertRaises(ValueError): self.preparar()
        self.assertEqual(self.chamadas, [])

    def test_conferencia_demorada_nao_reinicia_validade_ao_terminar(self):
        inicio = self.agora-timedelta(minutes=16)
        with self.assertRaisesRegex(ValueError, "expirada"):
            self.servico.conferir(self.id, destino=DESTINO, bot_id=8986443550, bot_username="DrizvBot",
                canal_username="achadinhosclubr", conferencia=self.conferencia, destino_observado=self.url,
                inicio_conferencia=inicio)

    def test_coleta_no_terminal_reutiliza_supervisor_e_importacao_existentes(self):
        cli = importlib.import_module("publicar_assistido")
        entrada = importlib.import_module("homologar_coleta")
        with patch.object(entrada, "main", return_value=0) as coletar, \
                patch("builtins.input", side_effect=["coletar fone", "COLETAR_MERCADOLIVRE", "sair"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--diretorio-revisao", str(self.f.raiz / "revisao_manual")]), 0)
        self.assertIn("--evidencias-publicas", coletar.call_args.args[0])
        self.assertIn("--diretorio-revisao", coletar.call_args.args[0])
        self.assertEqual(self.chamadas, [])

    def test_uma_permissao_de_transporte_nao_pode_ser_reutilizada(self):
        p = self.preparar()
        emitir = self.m._emitir
        permissoes = []
        def capturar(*args):
            permissao = emitir(*args)
            permissoes.append(permissao)
            return permissao
        with self.m.TelegramAssistido(TOKEN, transporte=self.transporte) as api:
            with patch.object(self.m, "_emitir", side_effect=capturar):
                r = self.servico.enviar(self.id, p["hash"], self.m.frase_confirmacao(p), api=api, autorizado=True)
            self.assertEqual(r["estado"], "CONFIRMADA")
            with self.assertRaises(self.m.FalhaTelegramAssistido): api.enviar(p, autorizacao=permissoes[0])
        self.assertEqual(self.chamadas.count("sendMessage"), 1)

    def test_falha_ao_reservar_impede_post_e_preserva_conferencia(self):
        p = self.preparar()
        gravar = self.servico._salvar
        def falhar(con, r):
            if r["estado"] == "ENVIANDO": raise sqlite3.OperationalError("falha sintética antes do commit")
            return gravar(con, r)
        with patch.object(self.servico, "_salvar", side_effect=falhar), self.assertRaises(sqlite3.Error): self.enviar(p)
        self.assertNotIn("sendMessage", self.chamadas)
        self.assertEqual(self.servico.consultar(self.id)["estado"], "CONFERIDA")

    def test_respostas_malformadas_excessivas_compactadas_ou_redirect_ficam_incertas(self):
        revisao = importlib.import_module("revisao_manual")
        for falha in ("malformada", "excessiva", "gzip", "redirect"):
            self.fila = revisao.FilaRevisaoPersistente(self.f.raiz / falha / "revisao_manual")
            self.servico = self.m.PublicacaoAssistida(self.fila, relogio=lambda: self.agora)
            self.id = self.fila.adicionar(self.oferta)
            self.fila.anexar_link_declarado(self.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.id)["contexto"])
            self.chamadas.clear()
            self.falha = falha
            with self.subTest(falha=falha):
                self.assertEqual(self.enviar()["estado"], "INCERTA")
                self.assertEqual(self.chamadas, ["getMe", "getChat", "getChatMember", "sendMessage"])
                self.assertNotIn(TOKEN, str(self.servico.consultar(self.id)))

    def test_flag_automatica_herdada_bloqueia_habilitacao_assistida(self):
        cli = importlib.import_module("publicar_assistido")
        with patch.dict(os.environ, {"PUBLICACAO_ATIVA": "true"}), contextlib.redirect_stdout(io.StringIO()) as s:
            self.assertEqual(cli.main(["--diretorio-revisao", str(self.f.raiz / "revisao_manual"),
                                      "--autorizar-envio-assistido"]), 2)
        self.assertIn("automatizado_deve_permanecer_desabilitado", s.getvalue())
        self.assertEqual(self.chamadas, [])

    def test_conferencia_de_canal_diferente_e_rejeitada_sem_alterar_a_anterior(self):
        anterior = self.preparar()
        with self.assertRaisesRegex(ValueError, "identidade_oficial_telegram_divergente"):
            self.servico.conferir(self.id, destino="-1002222222", bot_id=8986443550, bot_username="DrizvBot",
                canal_username="OutroCanal", conferencia=self.conferencia, destino_observado=self.url)
        self.assertEqual(self.servico.consultar(self.id), anterior)
        self.assertEqual(self.chamadas, [])

    def test_logs_e_erros_nao_contem_token_ou_url_autenticada(self):
        self.falha = "timeout"
        with contextlib.redirect_stdout(io.StringIO()) as s, contextlib.redirect_stderr(io.StringIO()) as e:
            self.assertEqual(self.enviar()["estado"], "INCERTA")
        for texto in (s.getvalue(), e.getvalue(), json.dumps(self.servico.consultar(self.id))):
            self.assertNotIn(TOKEN, texto)
            self.assertNotIn("api.telegram.org/bot", texto)

    def test_trigger_sqliteX_nao_pode_ficar_oculto_na_validacao_do_journal(self):
        with contextlib.closing(sqlite3.connect(self.fila._repositorio.banco)) as con:
            con.execute("""CREATE TRIGGER sqliteXapagar AFTER UPDATE ON envios_assistidos
                BEGIN DELETE FROM envios_assistidos; END""")
            con.commit()
        with self.assertRaisesRegex(ValueError, "esquema_da_revisao_incompativel"):
            self.preparar()
        self.assertEqual(self.chamadas, [])


if __name__ == "__main__": unittest.main()

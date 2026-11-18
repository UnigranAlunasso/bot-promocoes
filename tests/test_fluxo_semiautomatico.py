"""Fluxo de revisão/publicação: SQLite temporário e serviços exclusivamente falsos."""
import contextlib
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
from pathlib import Path
import sqlite3
import threading
import unittest
from unittest.mock import patch, Mock

import test_ciclo_completo as ciclo
import test_homologacao_coleta as coleta


class FluxoLocalTest(unittest.TestCase):
    def setUp(self):
        self.f = coleta.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.m = importlib.import_module("fluxo_semiautomatico")
        self.revisao = importlib.import_module("revisao_manual")
        self.fila = self.revisao.FilaRevisaoPersistente(self.f.raiz / "revisao_manual")
        self.oferta = dict(nome="Fone FICTÍCIO", preco=100, moeda="BRL", product_id="MLB900001",
            item_id="MLB900002", vendedor=100, observado_em=datetime.now(timezone.utc).isoformat())
        self.id = self.fila.adicionar(self.oferta)
        self.fila.anexar_link_declarado(self.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.id)["contexto"])
        self.fluxo = self.m.FluxoSemiautomatico(self.fila)

    def aprovar_candidato(self):
        self.fila.decidir(self.id, "APROVAR MANUALMENTE", contexto=self.fila.ficha(self.id)["contexto"],
            confirmacao=f"APROVAR MANUALMENTE {self.id}", conferencias={k: True for k in self.revisao.CONFERENCIAS})

    def test_previa_observada_nao_inventa_desconto_beneficio_ou_comissao(self):
        p = self.fluxo.preparar(self.id, "destino-sintetico")
        self.assertIn("R$ 100,00", p["mensagem"])
        self.assertIn("Preço observado", p["mensagem"])
        for proibido in ("%", "menor preço", "frete grátis", "estoque garantido", "cupom"):
            self.assertNotIn(proibido, p["mensagem"].lower())
        self.assertFalse(p["publicacao_autorizada"])

    def test_previa_e_hash_sobrevivem_reabertura(self):
        p = self.fluxo.preparar(self.id, "destino-sintetico")
        outra = self.m.FluxoSemiautomatico(self.revisao.FilaRevisaoPersistente(self.f.raiz / "revisao_manual"))
        self.assertEqual(outra.previa(self.id, "destino-sintetico"), p)

    def test_sem_fonte_independente_nao_importa_publicador_nem_abre_banco_operacional(self):
        self.aprovar_candidato()
        p = self.fluxo.preparar(self.id, "destino-sintetico")
        fabrica = Mock(side_effect=AssertionError("Não inicializar publicador/credenciais"))
        fluxo = self.m.FluxoSemiautomatico(self.fila, criar_gateway=fabrica)
        r = fluxo.aprovar_e_enviar(self.id, "destino-sintetico", p["hash_previa"])
        self.assertEqual(r["codigo"], "evidencias_comerciais_ausentes")
        self.assertFalse(r["publicacao_autorizada"])
        fabrica.assert_not_called()

    def test_exportacao_manual_nao_aprova_candidato_nem_bot(self):
        antes = self.fila.ficha(self.id)
        r = self.fluxo.exportar_manual(self.id)
        self.assertIn("https://meli.la/FICTICIO", r["mensagem"])
        self.assertEqual(r["codigo"], "EXPORTACAO_MANUAL_NAO_AUTORIZA_BOT")
        self.assertFalse(r["publicacao_autorizada"])
        self.assertEqual(self.fila.ficha(self.id), antes)

    def test_mudanca_de_preco_ou_link_invalida_previa(self):
        p = self.fluxo.preparar(self.id, "destino-sintetico")
        self.fila.anexar_link_declarado(self.id, "https://meli.la/OUTRO", contexto=self.fila.ficha(self.id)["contexto"])
        with self.assertRaises(ValueError):
            self.fluxo.aprovar_e_enviar(self.id, "destino-sintetico", p["hash_previa"])

    def test_destino_diferente_nao_reutiliza_previa(self):
        p = self.fluxo.preparar(self.id, "destino-sintetico")
        with self.assertRaises(ValueError):
            self.fluxo.aprovar_e_enviar(self.id, "outro-destino", p["hash_previa"])

    def test_importacao_direta_apos_supervisor_dispensa_arquivo(self):
        entrada = importlib.import_module("homologar_coleta")
        resultado = self.f.executar()
        with patch.object(entrada, "_supervisionar", return_value=resultado) as supervisor, \
                patch("getpass.getpass", return_value=coleta.TOKEN), patch.object(entrada.sys.stdin, "isatty", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()) as saida:
            codigo = entrada.main(["--homologacao", "--termo", "fone fictício", "--diretorio-revisao", str(self.f.raiz / "revisao_manual")])
        self.assertEqual(codigo, 0, saida.getvalue())
        supervisor.assert_called_once()
        r = json.loads(saida.getvalue().splitlines()[-1])
        self.assertTrue(r["persistencia_revisao"])
        self.assertFalse(r["persistencia"])
        self.assertFalse(r["publicacao"])
        self.assertNotIn(coleta.TOKEN, str(self.fila.listar()))
        self.assertEqual(len(self.fila.listar()), 4)

    def test_cli_previa_exportacao_e_bloqueio_de_envio(self):
        entradas = ["previa 1 destino-sintetico", "exportar 1", "publicar 1 destino-sintetico", "sair"]
        with patch("builtins.input", side_effect=entradas), contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.revisao.main(["--diretorio-revisao", str(self.f.raiz / "revisao_manual")]), 0)
        self.assertIn("EXPORTACAO_MANUAL_NAO_AUTORIZA_BOT", saida.getvalue())
        self.assertIn("mensagem", saida.getvalue())
        self.assertFalse(self.fila.ficha(self.id)["publicacao_autorizada"])

    def test_pendente_e_rejeitada_nao_chegam_ao_gateway(self):
        fabrica = Mock(side_effect=AssertionError("Envio proibido"))
        fluxo = self.m.FluxoSemiautomatico(self.fila, criar_gateway=fabrica)
        for acao in (None, "REJEITAR"):
            if acao:
                self.fila.decidir(self.id, acao, contexto=self.fila.ficha(self.id)["contexto"], confirmacao=f"{acao} {self.id}")
            p = fluxo.preparar(self.id, "destino-sintetico")
            with self.assertRaisesRegex(ValueError, "sem_revisao"):
                fluxo.aprovar_e_enviar(self.id, "destino-sintetico", p["hash_previa"])
        fabrica.assert_not_called()

    def test_mudanca_de_preco_invalida_mensagem_aprovada(self):
        self.aprovar_candidato()
        p = self.fluxo.preparar(self.id, "destino-sintetico")
        self.fila.atualizar(self.id, {**self.oferta, "preco": 101})
        with self.assertRaises(ValueError):
            self.fluxo.aprovar_e_enviar(self.id, "destino-sintetico", p["hash_previa"])
        self.assertIsNone(self.fila.ficha(self.id)["afiliado"])

    def test_hash_de_outra_mensagem_nao_e_consumido(self):
        self.aprovar_candidato()
        self.fluxo.preparar(self.id, "destino-sintetico")
        with self.assertRaisesRegex(ValueError, "diferente"):
            self.fluxo.aprovar_e_enviar(self.id, "destino-sintetico", "0" * 64)
        self.assertEqual(self.fluxo.previa(self.id, "destino-sintetico")["estado"], "PREVIA")

    def test_previa_vencida_exige_nova_conferencia(self):
        self.aprovar_candidato()
        p = self.fluxo.preparar(self.id, "destino-sintetico")
        p["criada_em"] = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        p["hash_previa"] = self.m._hash(p)
        with self.fluxo.repo.transacao(escrever=True) as con:
            self.fluxo.repo.salvar_preparacao(con, p)
        with self.assertRaisesRegex(ValueError, "vencida"):
            self.fluxo.aprovar_e_enviar(self.id, "destino-sintetico", p["hash_previa"])

    def test_duas_execucoes_nao_consumem_previas_do_mesmo_candidato(self):
        self.aprovar_candidato()
        a = self.fluxo.preparar(self.id, "destino-a")
        b = self.fluxo.preparar(self.id, "destino-b")
        entrou, liberar = threading.Event(), threading.Event()
        resultados = []
        def enviar(*args, **kwargs):
            entrou.set()
            if not liberar.wait(10): raise AssertionError("Sincronização do teste falhou")
            return dict(estado="INCERTA", codigo="timeout_sintetico")
        gateway = Mock()
        gateway.enviar.side_effect = enviar
        fluxo = self.m.FluxoSemiautomatico(self.fila, criar_gateway=lambda: gateway)
        with patch.object(self.m, "_fonte_corresponde", return_value=(True, "fixture")):
            t = threading.Thread(target=lambda: resultados.append(fluxo.aprovar_e_enviar(self.id, "destino-a", a["hash_previa"])))
            t.start()
            try:
                self.assertTrue(entrou.wait(10))
                with self.assertRaisesRegex(ValueError, "ja_solicitada"):
                    fluxo.aprovar_e_enviar(self.id, "destino-b", b["hash_previa"])
            finally:
                liberar.set()
                t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(resultados[0]["estado"], "INCERTA")
        gateway.enviar.assert_called_once()

    def test_interrupcao_do_gateway_nao_oferece_retry_apos_reabrir(self):
        self.aprovar_candidato()
        p = self.fluxo.preparar(self.id, "destino-sintetico")
        gateway = Mock()
        gateway.enviar.side_effect = SystemExit("interrupção fictícia")
        fluxo = self.m.FluxoSemiautomatico(self.fila, criar_gateway=lambda: gateway)
        with patch.object(self.m, "_fonte_corresponde", return_value=(True, "fixture")):
            self.assertEqual(fluxo.aprovar_e_enviar(self.id, "destino-sintetico", p["hash_previa"])["estado"], "INCERTA")
        outra = self.m.FluxoSemiautomatico(self.fila)
        with self.assertRaises(ValueError): outra.preparar(self.id, "destino-sintetico")

    def test_worker_nao_recebe_permissao_para_persistir_revisao(self):
        entrada = importlib.import_module("homologar_coleta")
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            codigo = entrada.main(["--homologacao", "--worker-isolado", "--termo", "ficticio",
                                   "--diretorio-revisao", str(self.f.raiz / "outra" / "revisao_manual")])
        self.assertEqual(codigo, 2)
        self.assertIn("worker_persistencia_bloqueada", saida.getvalue())
        self.assertFalse((self.f.raiz / "outra").exists())


class FluxoTelegramIntegradoTest(unittest.TestCase):
    def setUp(self):
        self.c = ciclo.CicloCompletoTest()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.c.preparar()  # Provas independentes e afiliado exclusivamente fictícios.
        self.m = importlib.import_module("fluxo_semiautomatico")
        revisao = importlib.import_module("revisao_manual")
        self.fila = revisao.FilaRevisaoPersistente(Path(self.c.f.pasta) / "revisao_manual")
        self.id = self.fila.adicionar(dict(nome=ciclo.PRODUTO, preco=100, moeda="BRL", product_id=ciclo.PRODUCT_ID,
            item_id=ciclo.ITEM_ID, vendedor=100, observado_em=datetime.now(timezone.utc).isoformat()))
        self.fila.anexar_link_declarado(self.id, "https://meli.la/TESTE_NAO_USAR", contexto=self.fila.ficha(self.id)["contexto"])
        self.fila.decidir(self.id, "APROVAR MANUALMENTE", contexto=self.fila.ficha(self.id)["contexto"],
            confirmacao=f"APROVAR MANUALMENTE {self.id}", conferencias={k: True for k in revisao.CONFERENCIAS})
        self.gateway = self.m.TelegramExistente(self.c.modulos["publicador_telegram"],
            self.c.s, importlib.import_module("fila_publicacao"))
        self.fluxo = self.m.FluxoSemiautomatico(self.fila, criar_gateway=lambda: self.gateway)
        self.p = self.fluxo.preparar(self.id, ciclo.DESTINO)
        self.c.mensagem_aprovada = self.p["mensagem"]

    def enviar(self):
        return self.fluxo.aprovar_e_enviar(self.id, ciclo.DESTINO, self.p["hash_previa"])

    def test_fluxo_completo_delega_publicador_e_consumo_existentes(self):
        r = self.enviar()
        self.assertEqual(r["estado"], "CONFIRMADA", r)
        self.assertEqual(len(self.c.tentativas), 1)
        self.assertEqual(self.c.tentativas[0]["text"], self.p["mensagem"])
        self.assertEqual(len(self.c.aprovacoes), 1)
        self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.c.fila_id,)), ("confirmada",))
        with self.assertRaises(ValueError):
            self.enviar()
        self.assertEqual(len(self.c.tentativas), 1)

    def test_aprovacao_manual_nao_supre_provas_comerciais(self):
        comercial = importlib.import_module("validacao_comercial")
        with patch.object(comercial, "obter_evidencias_confiaveis", return_value=None):
            self.assertEqual(self.enviar()["codigo"], "evidencias_comerciais_ausentes")
        self.assertEqual(self.c.tentativas, [])
        self.assertEqual(self.c.aprovacoes, [])

    def test_link_declarado_nao_fabrica_prova_operacional(self):
        with contextlib.closing(sqlite3.connect(self.c.banco)) as con:
            con.execute("UPDATE fila_publicacao SET affiliate_url_verificada=0 WHERE id=?", (self.c.fila_id,))
            con.commit()
        self.assertEqual(self.enviar()["codigo"], "prova_operacional_afiliado_ausente")
        self.assertEqual(self.c.tentativas, [])

    def test_timeout_preserva_incerteza_e_bloqueia_nova_previa(self):
        self.c.modo_transporte = "timeout"
        self.assertEqual(self.enviar()["estado"], "INCERTA")
        with self.assertRaises(ValueError):
            self.fluxo.preparar(self.id, ciclo.DESTINO)
        self.assertEqual((len(self.c.tentativas), len(self.c.aceitas)), (1, 1))
        self.assertEqual(self.c.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.c.fila_id,)), ("incerta",))

    def test_mudanca_da_revisao_durante_confirmacao_bloqueia_transporte(self):
        def mudar():
            self.fila.decidir(self.id, "AGUARDAR", contexto=self.fila.ficha(self.id)["contexto"], confirmacao=f"AGUARDAR {self.id}")
        self.c.mudar_apos_aprovar = mudar
        self.assertEqual(self.enviar()["estado"], "BLOQUEADA")
        self.assertEqual(self.c.tentativas, [])

    def test_negacao_da_confirmacao_final_nao_publica(self):
        self.c.aprovar = False
        self.assertEqual(self.enviar()["estado"], "BLOQUEADA")
        self.assertEqual(self.c.tentativas, [])

    def test_evidencia_vencida_nao_envia(self):
        antigo = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        pacote = self.c.comercial.registros[(ciclo.PRODUCT_ID, ciclo.ITEM_ID)]
        for prova in pacote["evidencias"].values(): prova["consultado_em"] = antigo
        r = self.enviar()
        self.assertEqual(r["estado"], "BLOQUEADA")
        self.assertEqual(self.c.tentativas, [])

    def test_historico_operacional_preexistente_impede_reenvio(self):
        self.assertEqual(self.enviar()["estado"], "CONFIRMADA")
        outra = self.m.FluxoSemiautomatico(self.fila, criar_gateway=lambda: self.gateway)
        with self.assertRaises(ValueError):
            outra.preparar(self.id, ciclo.DESTINO)
        self.assertEqual(len(self.c.tentativas), 1)

    def test_vendedor_divergente_na_fonte_bloqueia_antes_da_aprovacao(self):
        self.c.comercial.registros[(ciclo.PRODUCT_ID, ciclo.ITEM_ID)]["oferta"]["vendedor"] = 999
        self.assertEqual(self.enviar()["codigo"], "contexto_comercial_divergente")
        self.assertEqual(self.c.aprovacoes, [])
        self.assertEqual(self.c.tentativas, [])

    def test_publicacao_confirmada_impede_reescrita_por_gerador_existente(self):
        self.assertEqual(self.enviar()["estado"], "CONFIRMADA")
        gerar = importlib.import_module("gerar_promocao")
        antes = self.c.linha("SELECT mensagem_final,status FROM fila_publicacao WHERE id=?", (self.c.fila_id,))
        self.assertFalse(gerar.salvar_mensagem_final(self.c.fila_id, self.p["mensagem"] + "\nAlterada"))
        self.assertEqual(self.c.linha("SELECT mensagem_final,status FROM fila_publicacao WHERE id=?", (self.c.fila_id,)), antes)


if __name__ == "__main__":
    unittest.main()

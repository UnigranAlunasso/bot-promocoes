"""Modo público opcional: HTTP simulado, mesmas barreiras e nenhuma publicação."""
import importlib
import io
import json
import os
import types
import unittest
from unittest.mock import patch

import httpx
import test_evidencias_coleta as fixtures


class EvidenciasPublicasTest(unittest.TestCase):
    def setUp(self):
        self.e = fixtures.EvidenciasColetaTest()
        self.e.setUp()
        self.addCleanup(self.e.doCleanups)
        self.f = self.e.f

    def executar(self):
        r = self.f.executar(evidencias_publicas=True)
        self.assertFalse(r["persistencia"])
        self.assertFalse(r["publicacao"])
        self.assertFalse(r["ia"])
        self.assertLessEqual(r["requisicoes"], 12)
        self.assertLessEqual(len(r["ofertas"]), 3)
        self.assertFalse(any(p.url.path.startswith("/items/") for p in self.f.chamadas))
        self.assertFalse(any(p.url.path == "/sites/MLB/search" for p in self.f.chamadas))
        for o in r["ofertas"]:
            self.assertFalse(o["triagem_comercial"]["aprovacao_humana"])
            self.assertFalse(o["triagem_comercial"]["publicacao_autorizada"])
        return r

    def motivos(self, oferta):
        return {m["codigo"] for m in oferta["triagem_comercial"]["motivos"]}

    def test_publico_consulta_vendedores_sem_depender_de_items(self):
        r = self.executar()
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["requisicoes"], 8)
        self.assertEqual([p.url.path for p in self.f.chamadas[5:]], ["/users/100", "/users/101", "/users/102"])
        self.assertTrue(all(p.method == "GET" for p in self.f.chamadas))

    def test_vendedor_ativo_reconhecido_nao_comprova_oferta_inteira(self):
        r = self.executar()
        for o in r["ofertas"]:
            self.assertEqual(o["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")
            self.assertTrue(o["evidencias_comerciais"]["vendedor"]["verificado"])
            self.assertNotIn("item", o["evidencias_comerciais"])
            self.assertNotIn("vendedor_nao_verificado", self.motivos(o))
            self.assertTrue({"item_nao_verificado", "estoque_nao_verificado", "variacao_nao_verificada",
                             "historico_insuficiente", "deduplicacao_nao_verificada"}.issubset(self.motivos(o)))

    def test_reputacao_ausente_nao_e_positiva(self):
        self.e.vendedores[100]["seller_reputation"] = {"level_id": None}
        o = self.executar()["ofertas"][0]
        self.assertIn("vendedor_nao_verificado", self.motivos(o))
        self.assertEqual(o["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")

    def test_tres_vendedores_conhecidos_distinguem_politica_de_dados_ausentes(self):
        for vendedor in (101, 102):
            self.e.vendedores[vendedor]["seller_reputation"]["level_id"] = "4_light_green"
        r = self.executar()
        self.assertTrue(r["sucesso"])
        self.assertEqual(r["requisicoes"], 8)
        for indice, o in enumerate(r["ofertas"]):
            motivos = self.motivos(o)
            self.assertEqual(o["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")
            self.assertNotIn("vendedor_nao_verificado", motivos)
            self.assertEqual("reputacao_fora_da_politica" in motivos, indice > 0)
            self.assertTrue({"estoque_nao_verificado", "variacao_nao_verificada", "historico_insuficiente"}.issubset(motivos))

    def test_vendedor_inativo_e_rejeitado(self):
        self.e.vendedores[100]["status"]["site_status"] = "inactive"
        o = self.executar()["ofertas"][0]
        self.assertEqual(o["triagem_comercial"]["estado"], "REJEITADA")
        self.assertIn("vendedor_risco", self.motivos(o))

    def test_dados_publicos_incompletos_permanecem_pendentes(self):
        self.e.vendedores[100] = {}
        o = self.executar()["ofertas"][0]
        self.assertEqual(o["evidencias_comerciais"]["vendedor"]["dados"], {})
        self.assertIn("vendedor_nao_verificado", self.motivos(o))
        self.assertEqual(o["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")

    def test_quantidade_referencial_e_variacao_de_catalogo_nao_sao_provas(self):
        self.f.ofertas[0].update(status="active", available_quantity=50, variation_id=77,
                                 aprovacao_humana=True, publicacao_autorizada=True)
        o = self.executar()["ofertas"][0]
        self.assertEqual(o["disponibilidade"], {"verificacao": "NAO_VERIFICADA", "status_informado": "active",
                                               "quantidade_informada": 50})
        self.assertEqual(o["variacao"], {"id": 77, "verificacao": "NAO_VERIFICADA"})
        self.assertTrue({"estoque_nao_verificado", "variacao_nao_verificada"}.issubset(self.motivos(o)))
        self.assertEqual(o["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")

    def test_vendedor_compartilhado_reutiliza_consulta_existente(self):
        for o in self.f.ofertas:
            o["seller_id"] = 100
        r = self.executar()
        self.assertEqual(r["requisicoes"], 6)
        self.assertEqual([p.url.path for p in self.f.chamadas[5:]], ["/users/100"])

    def test_403_publico_interrompe_sem_consultar_alternativas(self):
        self.e.erro_path = "/users/100"
        r = self.executar()
        self.assertEqual((r["motivo"], r["http_status"], r["etapa"], r["endpoint"], r["requisicoes"]),
                         ("http_403", 403, "consulta_vendedor", "/users/100", 6))
        self.assertEqual(len(self.f.chamadas), 6)
        o = r["ofertas"][0]
        self.assertIs(o["evidencias_comerciais"]["vendedor"]["verificado"], False)
        self.assertEqual(o["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")

    def test_403_posterior_preserva_dados_sem_consultar_proximo_vendedor(self):
        self.e.erro_path = "/users/101"
        r = self.executar()
        self.assertEqual((r["motivo"], r["requisicoes"], len(self.f.chamadas)), ("http_403", 7, 7))
        self.assertTrue(r["ofertas"][0]["evidencias_comerciais"]["vendedor"]["verificado"])
        self.assertNotIn("evidencias_comerciais", r["ofertas"][2])

    def test_excecao_403_capturada_nao_reabre_a_rede(self):
        perfil = importlib.import_module("perfil_coleta")
        original = perfil.PerfilColeta.coletar_evidencias
        observado = []
        self.e.erro_path = "/users/100"
        def capturar(p):
            try:
                original(p)
            except perfil.InterromperColeta:
                try:
                    p.request("GET", "https://api.mercadolibre.com/products/MLB100")
                except perfil.InterromperColeta as exc:
                    observado.append(str(exc))
                raise
        with patch.object(perfil.PerfilColeta, "coletar_evidencias", capturar):
            r = self.executar()
        self.assertEqual(observado, ["http_403"])
        self.assertEqual((r["requisicoes"], len(self.f.chamadas)), (6, 6))

    def test_orcamento_global_nao_e_reiniciado_no_modo_publico(self):
        def consumir(pedido):
            # Simula orçamento anterior já consumido, antes da próxima consulta.
            importlib.import_module("perfil_coleta").obter_perfil().requisicoes = 12
        self.e.alterar_http = consumir
        r = self.executar()
        self.assertEqual((r["motivo"], r["requisicoes"], len(self.f.chamadas)), ("orcamento_http_excedido", 12, 6))

    def test_prazo_global_nao_e_reiniciado_no_modo_publico(self):
        def vencer(pedido):
            self.f.tempo += 61
        self.e.alterar_http = vencer
        r = self.executar()
        self.assertEqual((r["motivo"], r["requisicoes"], len(self.f.chamadas)), ("prazo_global_excedido", 6, 6))

    def test_resposta_publica_continua_limitada_a_64_kib(self):
        self.e.alterar_http = lambda p: httpx.Response(200, content=b"x" * 65537, request=p)
        r = self.executar()
        self.assertEqual((r["motivo"], r["requisicoes"]), ("resposta_muito_grande", 6))

    def test_modo_publico_desativado_por_padrao(self):
        r = self.f.executar()
        self.assertEqual(r["requisicoes"], 5)
        self.assertNotIn("evidencias_comerciais", r["ofertas"][0])

    def test_modos_nao_podem_ser_combinados_ou_virar_fallback(self):
        perfil = importlib.import_module("perfil_coleta")
        with self.assertRaisesRegex(perfil.ConfiguracaoColetaInvalida, "perfil_configuracao_invalida"):
            perfil.PerfilColeta("fone de ouvido", fixtures.fixtures.TOKEN,
                verificar_evidencias=True, evidencias_publicas=True)
        self.assertEqual(self.f.chamadas, [])

    def test_supervisor_encaminha_flag_publica_sem_token_em_argv_ou_ambiente(self):
        entrada = importlib.import_module("homologar_coleta")
        comandos = []
        class Processo:
            returncode = 0
            def communicate(self, pacote=None, timeout=None):
                return json.dumps(dict(perfil="homologacao_coleta", sucesso=True)), ""
        def iniciar(comando, **kw):
            comandos.append(comando)
            self.assertNotIn(fixtures.fixtures.TOKEN, repr(comando) + repr(kw["env"]))
            return Processo()
        args = types.SimpleNamespace(termo="fone de ouvido", max_produtos=1, max_ofertas=3,
            verificar_evidencias=False, evidencias_publicas=True)
        r = entrada._supervisionar(args, fixtures.fixtures.TOKEN, criar_processo=iniciar)
        self.assertTrue(r["sucesso"])
        self.assertIn("--evidencias-publicas", comandos[0])
        self.assertNotIn("--verificar-evidencias", comandos[0])

    def test_cli_recusa_combinacao_antes_do_prompt_de_token(self):
        entrada = importlib.import_module("homologar_coleta")
        with patch.object(entrada.sys, "stderr", io.StringIO()), patch.object(entrada.getpass, "getpass") as pedir:
            with self.assertRaises(SystemExit) as erro:
                entrada.main(["--homologacao", "--termo", "fone de ouvido", "--verificar-evidencias", "--evidencias-publicas"])
        self.assertEqual(erro.exception.code, 2)
        pedir.assert_not_called()

    def test_worker_encaminha_flag_publica_para_a_api_isolada(self):
        entrada = importlib.import_module("homologar_coleta")
        nonce = "b" * 64
        pacote = json.dumps({"nonce": nonce, "token": fixtures.fixtures.TOKEN})
        with patch.dict(os.environ, {"BOT_HOMOLOG_NONCE": nonce}), \
             patch.object(entrada.sys, "stdin", io.StringIO(pacote)), \
             patch.object(entrada.sys, "stdout", io.StringIO()) as saida, \
             patch.object(entrada, "executar_homologacao", return_value={"sucesso": True}) as executar:
            codigo = entrada.main(["--homologacao", "--termo", "fone de ouvido", "--evidencias-publicas", "--worker-isolado"])
        self.assertEqual(codigo, 0)
        self.assertIs(executar.call_args.kwargs["evidencias_publicas"], True)
        self.assertIs(executar.call_args.kwargs["verificar_evidencias"], False)
        self.assertNotIn(fixtures.fixtures.TOKEN, saida.getvalue())

    def test_dados_publicos_nao_promovem_snapshot_nem_autorizam_republicacao(self):
        o = self.executar()["ofertas"][0]
        c = importlib.import_module("ofertas_catalogo")
        snapshot = c.criar_observacao_preco(o, evidencias=o["evidencias_comerciais"])
        self.assertEqual(snapshot["grau_verificacao"], "OBSERVADO")
        self.assertFalse(snapshot["verificado"])
        r = c.avaliar_queda_preco_publicado(o, {}, [], evidencias=o["evidencias_comerciais"])
        self.assertEqual(r["triagem_comercial"]["estado"], "PENDENTE_VERIFICACAO")
        self.assertFalse(r["republicacao_autorizada"])
        self.assertFalse(r["publicacao_autorizada"])


if __name__ == "__main__":
    unittest.main()

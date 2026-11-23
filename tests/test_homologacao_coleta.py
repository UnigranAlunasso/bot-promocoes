"""Somente rede sintética: prova do perfil de homologação antes de uso real."""
import contextlib
import copy
import importlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import traceback
import types
import unittest
from unittest.mock import Mock, patch

import httpx
from suporte_publicacao_isolada import instalar_barreira

APP = Path(__file__).resolve().parent.parent / "app"
TOKEN = "token-exclusivamente-ficticio"


class HomologacaoColetaTest(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory(prefix="bot-homologacao-offline-")
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.enterContext(patch.dict(os.environ, {
            "BOT_PROMOCOES_CAMINHO_BANCO": str(self.raiz / "nunca-criar.db"),
        }, clear=True))
        # Inclui driver SQLite direto/ATTACH, sockets, browser, arquivos sensíveis
        # e processos filhos. Nenhuma requisição de teste chega à rede real.
        self.addCleanup(instalar_barreira(self.raiz).close)
        self.enterContext(patch.object(sys, "path", [str(APP), *sys.path]))
        self.enterContext(patch.dict(sys.modules))
        for nome in ("radar_mercadolivrre", "llm_router", "gemini_produto_adapter", "groq_adapter",
                     "grok_adapter", "afiliado", "orquestrador", "publicador_telegram", "enviar_wpp",
                     "revalidar_oferta", "renovar_token", "banco", "fila_publicacao", "caminhos"):
            sys.modules.pop(nome, None)
        self.chamadas = []
        self.falha = None
        self.alterar = None
        self.tempo = 100.0
        self.ofertas = [dict(item_id=f"MLB{500+n}", seller_id=100+n, price=100.0+10*n,
                            currency_id="BRL", original_price=200.0, shipping={"free_shipping": True})
                        for n in range(6)]
        self.transporte = httpx.MockTransport(self.responder)

    def responder(self, pedido):
        self.chamadas.append(pedido)
        self.assertEqual(pedido.method, "GET")
        self.assertEqual(pedido.url.host, "api.mercadolibre.com")
        self.assertEqual(pedido.headers["authorization"], "Bearer " + TOKEN)
        if self.alterar:
            self.alterar(pedido)
        if self.falha:
            if isinstance(self.falha, Exception): raise self.falha
            if self.falha == "json": return httpx.Response(200, content=b"nao-json", request=pedido)
            if self.falha == "tipo": return httpx.Response(200, json=42, request=pedido)
            return httpx.Response(self.falha, headers={"Location": "https://telegram.org/roubo"}, request=pedido)
        caminho = pedido.url.path
        if caminho.endswith("domain_discovery/search"):
            dados = [{"category_id": "MLB123", "category_name": "Fones"}, {"category_id": "MLB456"}]
        elif caminho == "/categories/MLB123":
            dados = {"path_from_root": [{"id": "MLB999"}, {"id": "MLB123"}]}
        elif caminho.endswith("/category/MLB123"):
            dados = {"content": [{"id": "MLB100", "type": "PRODUCT"}]}
        elif caminho == "/products/MLB100":
            dados = {"id": "MLB100", "name": "Fone de ouvido Bluetooth sintético"}
        elif caminho == "/products/MLB100/items":
            dados = {"results": copy.deepcopy(self.ofertas)}
        else:
            raise AssertionError("Endpoint não previsto no fixture")
        return httpx.Response(200, json=dados, request=pedido)

    def executar(self, **opcoes):
        entrada = importlib.import_module("homologar_coleta")
        return entrada.executar_homologacao("fone de ouvido", TOKEN, transporte=self.transporte,
                                           relogio=lambda: self.tempo, **opcoes)

    def test_fluxo_real_do_radar_com_tres_ofertas_sem_sqlite_ou_ia(self):
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite proibido")) as conectar:
            resultado = self.executar()
        self.assertTrue(resultado["sucesso"], resultado)
        self.assertEqual(resultado["estado"], "concluida")
        self.assertEqual(len(resultado["ofertas"]), 3)
        self.assertEqual(resultado["requisicoes"], 5)
        self.assertEqual(len(self.chamadas), 5)
        self.assertEqual(resultado["categorias_examinadas"], 1)
        self.assertEqual(resultado["produtos_examinados"], 1)
        self.assertEqual(resultado["ofertas_examinadas"], 3)
        conectar.assert_not_called()
        self.assertEqual(list(self.raiz.glob("*.db*")), [])
        for oferta in resultado["ofertas"]:
            self.assertEqual(oferta["validacao_comercial"], "NAO_VERIFICADA")
            self.assertEqual(oferta["disponibilidade"]["verificacao"], "NAO_VERIFICADA")
            self.assertEqual(oferta["variacao"]["verificacao"], "NAO_VERIFICADA")
            self.assertEqual(oferta["product_id"], "MLB100")
            self.assertEqual(oferta["fonte"], "Mercado Livre")
            self.assertTrue(oferta["observado_em"])
        for nome in ("llm_router", "afiliado", "revalidar_oferta", "renovar_token", "orquestrador", "publicador_telegram", "enviar_wpp"):
            self.assertNotIn(nome, sys.modules)

    def test_erros_http_nao_continuam_nem_repetem(self):
        for falha, motivo in ((401,"http_401"),(403,"http_403"),(429,"http_429"),(500,"http_500"),
                              (503,"http_503"),(302,"redirecionamento_bloqueado"),
                              ("json","json_invalido"),("tipo","resposta_incompativel"),
                              (httpx.ReadTimeout("segredo " + TOKEN),"timeout"),
                              (httpx.ConnectError("segredo " + TOKEN),"falha_conexao")):
            with self.subTest(falha=type(falha).__name__):
                self.falha = falha
                self.chamadas.clear()
                resultado = self.executar()
                self.assertFalse(resultado["sucesso"], resultado)
                self.assertEqual(resultado["motivo"], motivo)
                self.assertEqual(len(self.chamadas), 1)
                self.assertNotIn(TOKEN, json.dumps(resultado))

    def test_dados_comerciais_incompletos_nao_sao_aprovados(self):
        self.ofertas = [{"item_id": "MLB500", "seller_id": 100},
                        {"item_id": "MLB501", "price": 10.0},
                        {"seller_id": 100, "price": 10.0}]
        resultado = self.executar()
        self.assertTrue(resultado["sucesso"], resultado)
        self.assertEqual(resultado["estado"], "vazia")
        self.assertEqual(resultado["ofertas"], [])
        self.assertEqual(resultado["ofertas_rejeitadas"], 3)

    def test_import_da_entrada_nao_executa_operacao(self):
        with patch("sqlite3.connect", side_effect=AssertionError("SQLite")), \
             patch("httpx.get", side_effect=AssertionError("Rede")), \
             patch("subprocess.Popen", side_effect=AssertionError("Processo")):
            sys.modules.pop("homologar_coleta", None)
            importlib.import_module("homologar_coleta")
        self.assertNotIn("radar_mercadolivrre", sys.modules)

    def test_cli_exige_perfil_explicito_sem_pedir_token(self):
        entrada = importlib.import_module("homologar_coleta")
        with patch("getpass.getpass", side_effect=AssertionError("Não pedir segredo")), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            entrada.main(["--termo", "fone de ouvido"])

    @contextlib.contextmanager
    def perfil(self, **kw):
        from perfil_coleta import PerfilColeta
        with PerfilColeta("fone de ouvido", TOKEN, transporte=self.transporte,
                          relogio=lambda: self.tempo, **kw) as perfil:
            yield perfil

    def test_funcoes_de_producao_sao_reutilizadas_e_persistencia_nao_e_chamada(self):
        with self.perfil() as perfil:
            radar = importlib.import_module("radar_mercadolivrre")
            with contextlib.ExitStack() as pilha:
                consultas = {n: pilha.enter_context(patch.object(radar, n, wraps=getattr(radar, n)))
                    for n in ("descobrir_categorias_ml", "encontrar_produto_por_categorias", "buscar_ofertas", "calcular_deal_score")}
                bloqueadas = {n: pilha.enter_context(patch.object(radar, n, side_effect=AssertionError(n)))
                    for n in ("buscar_top_termos", "salvar_ofertas_no_banco", "salvar_candidato_fila", "revalidar_campeao_ontem", "analisar_produto_novo_fila")}
                with contextlib.redirect_stdout(io.StringIO()):
                    resultado = radar.executar_radar(homologacao=perfil)
                self.assertTrue(resultado["sucesso"])
                for consulta in consultas.values(): consulta.assert_called_once()
                for operacao in bloqueadas.values(): operacao.assert_not_called()

    def test_sem_parametro_explicito_nao_cai_no_fluxo_operacional(self):
        from perfil_coleta import ViolacaoColeta
        with self.perfil():
            radar = importlib.import_module("radar_mercadolivrre")
            with self.assertRaisesRegex((ValueError, ViolacaoColeta), "perfil|Homologação"):
                radar.executar_radar()
        self.assertEqual(self.chamadas, [])

    def test_perfil_fora_das_barreiras_nao_e_aceito(self):
        from perfil_coleta import PerfilColeta
        perfil = PerfilColeta("fone de ouvido", TOKEN, transporte=self.transporte)
        # Import do radar somente sob as barreiras; depois tenta reutilizá-lo.
        with self.perfil(): radar = importlib.import_module("radar_mercadolivrre")
        with self.assertRaisesRegex(ValueError, "perfil ativo"):
            radar.executar_radar(homologacao=perfil)
        self.assertEqual(self.chamadas, [])

    def test_orcamento_conta_http_de_auxiliares_e_clientes(self):
        from perfil_coleta import InterromperColeta
        with self.perfil() as perfil:
            radar = importlib.import_module("radar_mercadolivrre")
            with httpx.Client(trust_env=False) as cliente:
                for numero in range(12):
                    if numero % 2: cliente.get("https://api.mercadolibre.com/products/MLB100")
                    else: radar.get_ml("https://api.mercadolibre.com/products/MLB100", {"Authorization": "Bearer " + TOKEN})
                with self.assertRaisesRegex(InterromperColeta, "orcamento_http_excedido"):
                    httpx.get("https://api.mercadolibre.com/products/MLB100")
            self.assertEqual(perfil.requisicoes, 12)
            resumo = perfil.resumo()
            self.assertFalse(resumo["sucesso"])
            self.assertEqual(resumo["telemetria"]["total_tentativas"], 12)
            self.assertEqual([e["sequencia"] for e in resumo["telemetria"]["eventos"]], list(range(1, 13)))
        self.assertEqual(len(self.chamadas), 12)

    def test_telemetria_tres_gets_ordenados_com_duracao_monotonica(self):
        self.alterar = lambda pedido: setattr(self, "tempo", self.tempo + 0.125)
        with self.perfil() as perfil:
            for rota in ("/categories/MLB123", "/products/MLB100", "/products/MLB100/items"):
                perfil.request("GET", "https://api.mercadolibre.com" + rota)
            telemetria = perfil.resumo()["telemetria"]
        self.assertEqual(telemetria, dict(versao=1, ciclo_id=None, estado="COMPLETA",
            total_tentativas=3, eventos=[
                dict(sequencia=i, familia=familia, metodo="GET", http_status=200,
                     duracao_ms=125, resultado="CORPO_PROCESSADO")
                for i, familia in enumerate(("consulta_categoria", "consulta_produto", "consulta_ofertas"), 1)
            ]))
        self.assertEqual(len(self.chamadas), 3)

    def test_telemetria_sem_evento_quando_prazo_expira_antes_do_despacho(self):
        from perfil_coleta import InterromperColeta

        with self.perfil() as perfil:
            prazo = perfil.restante

            with patch.object(perfil, "restante") as tempo:
                def limite():
                    if tempo.call_count == 2:
                        self.tempo = 160.0
                    return prazo()
                tempo.side_effect = limite
                with self.assertRaisesRegex(InterromperColeta, "prazo_global_excedido"):
                    perfil.request("GET", "https://api.mercadolibre.com/products/MLB100")
            resumo = perfil.resumo()
        self.assertEqual(resumo["motivo"], "prazo_global_excedido")
        self.assertEqual(resumo["requisicoes"], 0)
        self.assertEqual(resumo["telemetria"]["eventos"], [])
        self.assertFalse(self.chamadas)

    def test_telemetria_http_200_com_falha_de_leitura(self):
        class Corpo(httpx.SyncByteStream):
            def __iter__(self):
                yield b"{}"
                raise httpx.ReadError("CORPO_PRIVADO " + TOKEN)

        transporte = httpx.MockTransport(lambda pedido: httpx.Response(
            200, stream=Corpo(), request=pedido))
        entrada = importlib.import_module("homologar_coleta")
        resumo = entrada.executar_homologacao("fone", TOKEN, transporte=transporte)
        evento, = resumo["telemetria"]["eventos"]
        self.assertEqual(resumo["motivo"], "falha_conexao")
        self.assertEqual(evento["http_status"], 200)
        self.assertEqual(evento["resultado"], "FALHA_LEITURA")
        self.assertNotIn("CORPO_PRIVADO", repr(resumo))
        self.assertNotIn(TOKEN, json.dumps(resumo))

    def test_telemetria_preserva_status_e_parada_em_erros_http(self):
        for status in (401, 403, 429, 500, 503):
            with self.subTest(status=status):
                self.chamadas.clear()
                self.falha = status
                resumo = self.executar()
                evento, = resumo["telemetria"]["eventos"]
                self.assertEqual(evento["http_status"], status)
                self.assertEqual(evento["resultado"], "HTTP_STATUS")
                self.assertEqual(resumo["motivo"], f"http_{status}")
                self.assertEqual(len(self.chamadas), 1)
                self.assertNotIn("telegram.org", repr(resumo["telemetria"]))

    def test_telemetria_timeout_e_falhas_sem_status(self):
        for excecao, classe, estado in (
                (httpx.ReadTimeout, "TIMEOUT_SEM_STATUS", "COMPLETA"),
                (httpx.ConnectError, "FALHA_CONEXAO", "COMPLETA"),
                (httpx.ReadError, "FALHA_APOS_ENVIO", "COMPLETA"),
                (httpx.WriteError, "INCONCLUSIVA", "PARCIAL"),
                (RuntimeError, "INCONCLUSIVA", "PARCIAL")):
            with self.subTest(excecao=excecao.__name__):
                self.chamadas.clear()
                self.falha = excecao("TEXTO_PRIVADO " + TOKEN)
                resumo = self.executar()
                evento, = resumo["telemetria"]["eventos"]
                self.assertIsNone(evento["http_status"])
                self.assertEqual(evento["resultado"], classe)
                self.assertEqual(resumo["telemetria"]["estado"], estado)
                self.assertEqual(len(self.chamadas), 1)
                self.assertNotIn("TEXTO_PRIVADO", repr(resumo))
                self.assertNotIn(TOKEN, json.dumps(resumo))

    def test_telemetria_erro_de_transporte_tem_traceback_sanitizado(self):
        from perfil_coleta import InterromperColeta

        self.falha = httpx.ConnectError("DETALHE_PRIVADO " + TOKEN)
        with self.perfil() as perfil:
            try:
                perfil.request("GET", "https://api.mercadolibre.com/products/MLB100")
            except InterromperColeta as erro:
                diagnostico = "".join(traceback.format_exception(erro))
            else:
                self.fail("A falha de transporte precisa interromper a coleta")
        self.assertIn("falha_conexao", diagnostico)
        self.assertNotIn("DETALHE_PRIVADO", diagnostico)
        self.assertNotIn(TOKEN, diagnostico)

    def test_prazo_global_impede_consulta_auxiliar_apos_60_segundos(self):
        from perfil_coleta import InterromperColeta
        with self.perfil() as perfil:
            radar = importlib.import_module("radar_mercadolivrre")
            self.tempo = 160.0
            with self.assertRaisesRegex(InterromperColeta, "prazo_global_excedido"):
                radar.buscar_detalhes_produto("MLB100", {"Authorization": "Bearer " + TOKEN})
            self.assertEqual(perfil.requisicoes, 0)
        self.assertEqual(self.chamadas, [])

    def test_timeout_individual_recebe_apenas_tempo_restante(self):
        with self.perfil() as perfil:
            self.tempo = 159.5
            perfil.request("GET", "https://api.mercadolibre.com/products/MLB100")
        self.assertTrue(all(t <= 0.5 for t in self.chamadas[0].extensions["timeout"].values()))

    def test_resposta_que_chega_apos_prazo_nao_e_sucesso(self):
        self.alterar = lambda pedido: setattr(self, "tempo", 160.0)
        resultado = self.executar()
        self.assertFalse(resultado["sucesso"])
        self.assertEqual(resultado["motivo"], "prazo_global_excedido")
        self.assertEqual(len(self.chamadas), 1)

    def test_hosts_metodos_endpoints_e_query_fora_da_lista_sao_bloqueados(self):
        from perfil_coleta import ViolacaoColeta
        casos = [("POST", "https://api.mercadolibre.com/products/MLB100"),
                 ("GET", "https://api.telegram.org/"), ("GET", "http://api.mercadolibre.com/products/MLB100"),
                 ("GET", "https://api.mercadolibre.com/oauth/token"),
                 ("GET", "https://api.mercadolibre.com/users/me"),
                 ("GET", "https://api.mercadolibre.com.evil.invalid/products/MLB100"),
                 ("GET", "https://api.mercadolibre.com/products/MLB100?access_token=teste"),
                 ("GET", "https://api.mercadolibre.com/products/MLB100/../../oauth/token"),
                 ("GET", "https://api.mercadolibre.com/sites/MLB/domain_discovery/search?q=outro&q=fone+de+ouvido&limit=1")]
        for metodo, url in casos:
            with self.subTest(metodo=metodo, url=url), self.perfil() as perfil:
                with self.assertRaises(ViolacaoColeta):
                    perfil.request(metodo, url)
                self.assertFalse(perfil.resumo()["sucesso"])
                self.assertEqual(perfil.requisicoes, 0)
                self.assertEqual(perfil.resumo()["telemetria"]["eventos"], [])
        self.assertEqual(self.chamadas, [])

    def test_request_preparada_e_http_post_direto_nao_contornam_barreira(self):
        from perfil_coleta import ViolacaoColeta
        with self.perfil() as perfil:
            with httpx.Client(trust_env=False) as cliente:
                for operacao in (lambda: cliente.send(httpx.Request("POST", "https://api.mercadolibre.com/products/MLB100")),
                                 lambda: httpx.post("https://api.mercadolibre.com/products/MLB100"),
                                 lambda: httpx.get("https://api.mercadolibre.com/products/MLB100", follow_redirects=True)):
                    with self.assertRaises(ViolacaoColeta): operacao()
            self.assertEqual(perfil.requisicoes, 0)

    def test_credenciais_publicacao_sao_removidas_e_dotenv_desativado_antes_import(self):
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "credencial-ficticia", "GEMINI_API_KEY": "ficticia"}):
            with self.perfil():
                self.assertEqual(os.environ["PYTHON_DOTENV_DISABLED"], "1")
                self.assertNotIn("TELEGRAM_BOT_TOKEN", os.environ)
                self.assertNotIn("GEMINI_API_KEY", os.environ)
                importlib.import_module("radar_mercadolivrre")
            self.assertEqual(os.environ["TELEGRAM_BOT_TOKEN"], "credencial-ficticia")

    def test_imports_dos_servicos_sqlite_navegador_e_processos_sao_bloqueados(self):
        from perfil_coleta import ViolacaoColeta
        import webbrowser
        # Os caminhos são inexistentes e sintéticos; a abertura é barrada antes
        # do sistema de arquivos, sem tentar o .env ou banco operacionais.
        with self.perfil() as perfil:
            acoes = (lambda: __import__("llm_router"), lambda: __import__("afiliado"),
                     lambda: importlib.import_module("afiliado"),
                     lambda: __import__("publicador_telegram"), lambda: __import__("enviar_wpp"),
                     lambda: sqlite3.connect(self.raiz / "qualquer.db"),
                     lambda: webbrowser.open("https://example.invalid"),
                     lambda: subprocess.Popen([sys.executable, "-c", "pass"]),
                     lambda: open(self.raiz / "arquivo.txt", "w"))
            for acao in acoes:
                with self.assertRaises((ViolacaoColeta, AssertionError)): acao()
            self.assertFalse(perfil.resumo()["sucesso"])

    def test_biblioteca_dotenv_real_nao_le_arquivo(self):
        with self.perfil():
            import dotenv
            with patch("dotenv.main.find_dotenv", side_effect=AssertionError("Não procurar .env")):
                self.assertFalse(dotenv.load_dotenv())

    def test_modulo_operacional_precarregado_bloqueia_sem_consultar(self):
        with patch.dict(sys.modules, {"publicador_telegram": types.ModuleType("publicador_telegram")}):
            resultado = self.executar()
        self.assertFalse(resultado["sucesso"])
        self.assertEqual(len(self.chamadas), 0)

    def test_falha_ao_instalar_auditoria_restaura_ambiente(self):
        from perfil_coleta import PerfilColeta, obter_perfil
        ambiente = dict(os.environ)
        with patch("sys.addaudithook", side_effect=RuntimeError("indisponível")):
            with self.assertRaises(RuntimeError):
                with self.perfil(): pass
        self.assertEqual(dict(os.environ), ambiente)
        self.assertIsNone(obter_perfil())
        self.assertTrue(self.executar()["sucesso"])

    def test_auditoria_silenciosamente_nao_instalada_bloqueia_antes_do_radar(self):
        ambiente = dict(os.environ)
        with patch("sys.addaudithook", return_value=None):
            resultado = self.executar()
        self.assertFalse(resultado["sucesso"], resultado)
        self.assertEqual(resultado["motivo"], "auditoria_indisponivel")
        self.assertEqual(self.chamadas, [])
        self.assertNotIn("radar_mercadolivrre", sys.modules)
        self.assertEqual(dict(os.environ), ambiente)

    def test_argumentos_invalidos_nao_acionam_rede(self):
        for opcoes in ({"max_produtos": 0}, {"max_produtos": 4}, {"max_ofertas": 4}, {"max_ofertas": True}):
            with self.subTest(opcoes=opcoes), self.assertRaises(ValueError):
                self.executar(**opcoes)
        self.assertEqual(self.chamadas, [])

    def test_limite_de_produtos_e_categoria_nao_cresce_por_fallback(self):
        original = self.responder
        def sem_correspondencia(pedido):
            resposta = original(pedido)
            if pedido.url.path.endswith("/category/MLB123"):
                return httpx.Response(200, json={"content": [{"type":"PRODUCT", "id":f"MLB{100+n}"} for n in range(20)]}, request=pedido)
            if pedido.url.path.startswith("/products/") and not pedido.url.path.endswith("/items"):
                return httpx.Response(200, json={"id": pedido.url.path.split('/')[-1], "name":"Produto sem correspondência"}, request=pedido)
            return resposta
        self.transporte = httpx.MockTransport(sem_correspondencia)
        # O fixture responde detalhes de qualquer um dos três IDs previstos.
        self.responder_original = self.responder
        def listar(pedido):
            if pedido.url.path in ("/products/MLB101", "/products/MLB102"):
                self.chamadas.append(pedido)
                return httpx.Response(200,json={"id":pedido.url.path.split('/')[-1],"name":"Produto diferente"},request=pedido)
            return sem_correspondencia(pedido)
        self.transporte = httpx.MockTransport(listar)
        resultado = self.executar(max_produtos=3)
        self.assertFalse(resultado["sucesso"])
        self.assertEqual(resultado["motivo"], "limite_produtos_atingido")
        self.assertEqual(resultado["produtos_examinados"], 3)
        self.assertEqual(resultado["categorias_examinadas"], 1)
        self.assertEqual(len(self.chamadas), 6)

    def test_resultado_vazio_e_declarado_sem_aprovar_oferta(self):
        self.ofertas = []
        resultado = self.executar()
        self.assertTrue(resultado["sucesso"])
        self.assertEqual(resultado["estado"], "vazia")
        self.assertEqual(resultado["ofertas"], [])

    def test_formato_incompativel_em_cada_endpoint_interrompe_no_ponto_correto(self):
        original = self.responder
        caminhos = [("/categories/MLB123",2),("/highlights/MLB/category/MLB123",3),
                    ("/products/MLB100",4),("/products/MLB100/items",5)]
        for caminho, esperado in caminhos:
            with self.subTest(caminho=caminho):
                self.chamadas.clear()
                def handler(pedido):
                    resposta = original(pedido)
                    return httpx.Response(200, json=[],request=pedido) if pedido.url.path==caminho else resposta
                self.transporte = httpx.MockTransport(handler)
                resultado = self.executar()
                self.assertFalse(resultado["sucesso"])
                self.assertEqual(resultado["motivo"], "resposta_incompativel")
                self.assertEqual(len(self.chamadas), esperado)

    def test_limite_de_bytes_da_resposta(self):
        self.transporte = httpx.MockTransport(lambda pedido: httpx.Response(200, content=b" "*65537, request=pedido))
        resultado = self.executar()
        self.assertFalse(resultado["sucesso"])
        self.assertEqual(resultado["motivo"], "resposta_muito_grande")

    def test_segredo_em_resposta_nao_e_impresso_ou_retornado(self):
        original = self.responder
        def handler(pedido):
            resposta = original(pedido)
            if pedido.url.path == "/products/MLB100":
                return httpx.Response(200,json={"id":"MLB100","name":"Fone de ouvido " + TOKEN},request=pedido)
            return resposta
        self.transporte = httpx.MockTransport(handler)
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida): resultado = self.executar()
        self.assertTrue(resultado["sucesso"])
        self.assertNotIn(TOKEN, saida.getvalue())
        self.assertNotIn(TOKEN, json.dumps(resultado))

    def test_supervisor_encaminha_token_somente_no_pipe_e_limita_60s(self):
        entrada = importlib.import_module("homologar_coleta")
        processo = Mock(returncode=0)
        processo.communicate.return_value = (json.dumps(self.executar()), None)
        criar = Mock(return_value=processo)
        args = types.SimpleNamespace(termo="fone de ouvido",max_produtos=1,max_ofertas=3)
        resultado = entrada._supervisionar(args,TOKEN,criar_processo=criar)
        self.assertTrue(resultado["sucesso"])
        comando = criar.call_args.args[0]
        self.assertIn("--worker-isolado", comando)
        self.assertNotIn(TOKEN, ' '.join(comando))
        self.assertNotIn(TOKEN, json.dumps(criar.call_args.kwargs["env"]))
        self.assertIn(TOKEN, processo.communicate.call_args.args[0])
        self.assertEqual(processo.communicate.call_args.kwargs["timeout"], 60)
        processo.kill.assert_not_called()

    def supervisionar_saida(self, saida, codigo):
        entrada = importlib.import_module("homologar_coleta")
        processo = Mock(returncode=codigo)
        processo.communicate.return_value = (saida, None)
        args = types.SimpleNamespace(termo="fone de ouvido", max_produtos=1, max_ofertas=3)
        return entrada._supervisionar(args, TOKEN, criar_processo=Mock(return_value=processo))

    def assert_telemetria_indisponivel(self, resultado):
        self.assertFalse(resultado["sucesso"])
        self.assertIsNone(resultado["requisicoes"])
        self.assertEqual(resultado["telemetria"], dict(versao=1, ciclo_id=None, estado="INDISPONIVEL",
            total_tentativas=None, eventos=[]))

    def test_supervisor_rejeita_telemetria_com_formatos_incoerentes(self):
        resumo = self.executar()
        casos = (
            ("envelope", "versao", True),
            ("envelope", "versao", 2),
            ("envelope", "ciclo_id", 1),
            ("envelope", "estado", "PARCIAL"),
            ("envelope", "total_tentativas", 13),
            ("envelope", "total_tentativas", None),
            ("envelope", "url", TOKEN),
            ("evento", "sequencia", 2),
            ("evento", "sequencia", False),
            ("evento", "http_status", 999),
            ("evento", "http_status", None),
            ("evento", "resultado", "FALHA_CONEXAO"),
            ("evento", "duracao_ms", -1),
            ("evento", "duracao_ms", 1.5),
            ("evento", "duracao_ms", True),
            ("evento", "familia", "/users/987654321"),
            ("evento", "metodo", "POST"),
            ("evento", "authorization", TOKEN),
        )
        for alvo, chave, valor in casos:
            with self.subTest(alvo=alvo, campo=chave):
                alterado = copy.deepcopy(resumo)
                envelope = alterado["telemetria"]
                (envelope if alvo == "envelope" else envelope["eventos"][0])[chave] = valor
                resultado = self.supervisionar_saida(json.dumps(alterado), 0)
                self.assert_telemetria_indisponivel(resultado)
                self.assertEqual(resultado["motivo"], "worker_nao_confirmou_resultado")
                self.assertNotIn(TOKEN, repr(resultado))
        for requisicoes in (True, 0, None):
            with self.subTest(requisicoes=requisicoes):
                alterado = dict(resumo, requisicoes=requisicoes)
                self.assert_telemetria_indisponivel(self.supervisionar_saida(json.dumps(alterado), 0))
        for status in (None, True, 403):
            with self.subTest(status=status):
                alterado = dict(resumo, http_status=status)
                self.assert_telemetria_indisponivel(self.supervisionar_saida(json.dumps(alterado), 0))

    def test_supervisor_rejeita_json_truncado_ou_com_chave_duplicada(self):
        resumo = json.dumps(self.executar())
        duplicado = resumo.replace('"sequencia": 1', '"sequencia": 1, "sequencia": 1')
        for saida in (resumo[:-1], duplicado, ""):
            with self.subTest(comprimento=len(saida)):
                resultado = self.supervisionar_saida(saida, 0)
                self.assert_telemetria_indisponivel(resultado)
                self.assertEqual(resultado["motivo"], "worker_nao_confirmou_resultado")
        self.assert_telemetria_indisponivel(self.supervisionar_saida(resumo, -1))

    def test_supervisor_preserva_negativa_com_telemetria_invalida(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                self.falha = status
                resumo = self.executar()
                resumo["telemetria"]["eventos"][0]["detalhe"] = TOKEN
                resultado = self.supervisionar_saida(json.dumps(resumo), 2)
                self.assert_telemetria_indisponivel(resultado)
                self.assertEqual(resultado["http_status"], status)
                self.assertEqual(resultado["motivo"], f"http_{status}")
                self.assertNotIn(TOKEN, repr(resultado))

    def test_supervisor_aceita_parcial_so_quando_resultado_e_inconclusivo(self):
        self.falha = httpx.WriteError("FALHA_PRIVADA " + TOKEN)
        resumo = self.executar()
        self.assertEqual(resumo["telemetria"]["estado"], "PARCIAL")
        recebido = self.supervisionar_saida(json.dumps(resumo), 2)
        self.assertEqual(recebido["telemetria"], resumo["telemetria"])
        resumo["sucesso"] = True
        self.assert_telemetria_indisponivel(self.supervisionar_saida(json.dumps(resumo), 0))

    def test_supervisor_rejeita_sucesso_se_evento_indica_erro_http(self):
        self.falha = 403
        resumo = self.executar()
        resumo["sucesso"] = True
        resultado = self.supervisionar_saida(json.dumps(resumo), 0)
        self.assert_telemetria_indisponivel(resultado)
        self.assertEqual(resultado["motivo"], "worker_nao_confirmou_resultado")

    def test_supervisor_preserva_envelope_integro_e_conta_bytes_utf8(self):
        resumo = self.executar()
        saida = json.dumps(resumo, ensure_ascii=False)
        limite = 65536
        fronteira = saida + " " * (limite - len(saida.encode("utf-8")))
        self.assertEqual(self.supervisionar_saida(fronteira, 0)["telemetria"], resumo["telemetria"])
        # Mesmo número de caracteres, mas aumento de bytes UTF-8 no JSON.
        excesso = fronteira.replace("sintético", "sintéticé", 1)
        self.assertEqual(len(excesso), len(fronteira))
        self.assertGreater(len(excesso.encode("utf-8")), limite)
        self.assert_telemetria_indisponivel(self.supervisionar_saida(excesso, 0))

    def test_supervisor_remove_contagem_fora_do_contrato_sem_perder_telemetria(self):
        resumo = self.executar()
        resumo["contagem_coleta"]["ofertas"]["motivos"]["https://example.invalid/privado"] = 1
        validado = self.supervisionar_saida(json.dumps(resumo), 0)
        self.assertTrue(validado["sucesso"])
        self.assertNotIn("contagem_coleta", validado)
        self.assertEqual(validado["telemetria"], resumo["telemetria"])

    def test_supervisor_mata_worker_travado_sem_declarar_sucesso(self):
        entrada = importlib.import_module("homologar_coleta")
        processo=Mock(returncode=-1)
        processo.communicate.side_effect=[subprocess.TimeoutExpired("worker",60),("",None)]
        criar=Mock(return_value=processo)
        args=types.SimpleNamespace(termo="fone de ouvido",max_produtos=1,max_ofertas=3)
        resultado=entrada._supervisionar(args,TOKEN,criar_processo=criar)
        processo.kill.assert_called_once()
        self.assertFalse(resultado["sucesso"])
        self.assertEqual(resultado["motivo"],"prazo_global_excedido")
        self.assertIsNone(resultado["requisicoes"])
        self.assertEqual(resultado["telemetria"], dict(versao=1, ciclo_id=None,
            estado="INDISPONIVEL", total_tentativas=None, eventos=[]))

    def test_worker_nao_pode_ser_iniciado_sem_supervisor(self):
        entrada=importlib.import_module("homologar_coleta")
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            codigo=entrada.main(["--homologacao","--worker-isolado","--termo","fone de ouvido"])
        self.assertEqual(codigo,2)
        self.assertEqual(json.loads(saida.getvalue())["motivo"],"worker_sem_supervisor")
        self.assertEqual(self.chamadas,[])

    def test_cli_supervisionada_com_worker_real_e_fronteiras_simuladas(self):
        entrada = importlib.import_module("homologar_coleta")
        caso = self
        class ProcessoFalso:
            returncode = None
            def __init__(self, comando, **kw):
                self.comando, self.kw = comando, kw
                caso.assertNotIn(TOKEN, ' '.join(comando))
                caso.assertEqual(kw["env"]["PYTHON_DOTENV_DISABLED"], "1")
            def communicate(self, pacote, timeout):
                caso.assertEqual(timeout, 60)
                saida = io.StringIO()
                with patch.dict(os.environ, self.kw["env"], clear=True), \
                     patch.object(sys,"stdin",io.StringIO(pacote)), \
                     patch("httpx.HTTPTransport",return_value=caso.transporte), \
                     contextlib.redirect_stdout(saida):
                    self.returncode = entrada.main(self.comando[5:])
                return saida.getvalue(), None
        saida = io.StringIO()
        with patch.object(sys.stdin,"isatty",return_value=True), \
             patch("getpass.getpass",return_value=TOKEN), \
             patch.object(entrada.subprocess,"Popen",side_effect=ProcessoFalso) as criar, \
             contextlib.redirect_stdout(saida):
            codigo=entrada.main(["--homologacao","--termo","fone de ouvido"])
        self.assertEqual(codigo,0,saida.getvalue())
        self.assertTrue(json.loads(saida.getvalue())["sucesso"])
        self.assertNotIn(TOKEN,saida.getvalue())
        self.assertEqual(len(self.chamadas),5)
        criar.assert_called_once()

    def test_cli_sem_terminal_nao_le_token_nem_cria_processo(self):
        entrada = importlib.import_module("homologar_coleta")
        with patch.object(sys,"stdin",io.StringIO()), \
             patch("getpass.getpass",side_effect=AssertionError("Não ler token")), \
             patch.object(entrada.subprocess,"Popen",side_effect=AssertionError("Não criar processo")), \
             contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(entrada.main(["--homologacao","--termo","fone de ouvido"]),2)
        self.assertEqual(json.loads(saida.getvalue())["motivo"],"token_exige_terminal_protegido")

    def test_leitura_de_arquivo_fora_do_perfil_e_bloqueada(self):
        from perfil_coleta import ViolacaoColeta
        arquivo = self.raiz / "credencial-ficticia.txt"
        arquivo.write_text("valor exclusivamente fictício",encoding="utf-8")
        with self.perfil():
            with self.assertRaisesRegex(ViolacaoColeta,"arquivo_fora_do_perfil"):
                arquivo.read_text(encoding="utf-8")

    def test_ausencia_de_categoria_nao_tenta_variacoes_ou_carryover(self):
        self.transporte = httpx.MockTransport(lambda pedido: (self.chamadas.append(pedido) or httpx.Response(200,json=[],request=pedido)))
        resultado=self.executar()
        self.assertTrue(resultado["sucesso"])
        self.assertEqual(resultado["estado"],"vazia")
        self.assertEqual(len(self.chamadas),1)

    def test_evidencias_parciais_nao_viram_validacao_comercial(self):
        self.ofertas[0].update(variation_id=123, status="active", available_quantity=10)
        resultado=self.executar()
        oferta=resultado["ofertas"][0]
        self.assertEqual(oferta["variacao"]["id"],123)
        self.assertEqual(oferta["disponibilidade"]["quantidade_informada"],10)
        self.assertEqual(oferta["validacao_comercial"],"NAO_VERIFICADA")

    def test_cabecalho_host_preservado_sem_cookie_ou_outros_segredos(self):
        resultado=self.executar()
        self.assertTrue(resultado["sucesso"],resultado)
        for pedido in self.chamadas:
            self.assertEqual(pedido.headers["host"],"api.mercadolibre.com")
            self.assertEqual(pedido.headers["accept-encoding"],"identity")
            self.assertNotIn("cookie",pedido.headers)

    def test_bloqueio_de_alteracoes_e_remocoes_de_arquivos(self):
        from perfil_coleta import ViolacaoColeta
        arquivo = self.raiz / "preservar.txt"
        arquivo.write_text("sintético",encoding="utf-8")
        with self.perfil():
            for acao in (lambda: arquivo.unlink(), lambda: arquivo.rename(self.raiz / "movido.txt"),
                         lambda: (self.raiz / "diretorio").mkdir()):
                with self.assertRaises(ViolacaoColeta): acao()
        self.assertEqual(arquivo.read_text(encoding="utf-8"),"sintético")

    def test_supervisor_indisponivel_nao_declara_coleta(self):
        entrada=importlib.import_module("homologar_coleta")
        args=types.SimpleNamespace(termo="fone de ouvido",max_produtos=1,max_ofertas=3)
        resultado=entrada._supervisionar(args,TOKEN,criar_processo=Mock(side_effect=OSError("indisponível")))
        self.assertFalse(resultado["sucesso"])
        self.assertEqual(resultado["motivo"],"supervisor_indisponivel")

    def erro_http(self, status=403, **opcoes):
        def responder(pedido):
            self.chamadas.append(pedido)
            return httpx.Response(status, request=pedido, **opcoes)
        self.transporte = httpx.MockTransport(responder)

    def cli_diagnostico(self, token=TOKEN, *, erro_prompt=None, termo="fone de ouvido"):
        entrada = importlib.import_module("homologar_coleta")
        saida, erros = io.StringIO(), io.StringIO()
        with patch.object(sys.stdin, "isatty", return_value=True), \
             patch("getpass.getpass", return_value=token, side_effect=erro_prompt), \
             patch.object(entrada, "_supervisionar", side_effect=AssertionError("Não iniciar worker")) as supervisor, \
             contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erros):
            codigo = entrada.main(["--homologacao", "--termo", termo])
        self.assertEqual(codigo, 2)
        supervisor.assert_not_called()
        self.assertEqual(erros.getvalue(), "")
        return json.loads(saida.getvalue())

    def worker_diagnostico(self, pacote, *, executar=None):
        entrada = importlib.import_module("homologar_coleta")
        saida = io.StringIO()
        with patch.dict(os.environ, {"BOT_HOMOLOG_NONCE": "a" * 64}), \
             patch.object(sys, "stdin", io.StringIO(pacote)), \
             patch.object(entrada, "executar_homologacao", side_effect=executar or AssertionError("Não executar radar")), \
             contextlib.redirect_stdout(saida):
            codigo = entrada.main(["--homologacao", "--worker-isolado", "--termo", "fone de ouvido"])
        self.assertEqual(codigo, 2)
        self.assertNotIn(TOKEN, saida.getvalue())
        return json.loads(saida.getvalue())

    def test_diagnostico_403_conhecido_sem_corpo_headers_query_ou_segredos(self):
        self.erro_http(json={"error": "forbidden", "status": 403,
                            "message": "Bearer " + TOKEN, "cause": ["dado privado"]},
                       headers={"X-Privado": "dado privado"})
        resultado = self.executar()
        self.assertEqual(resultado["motivo"], "http_403")
        self.assertEqual(resultado["http_status"], 403)
        self.assertEqual(resultado["etapa"], "descoberta_categoria")
        self.assertEqual(resultado["endpoint"], "/sites/MLB/domain_discovery/search")
        self.assertEqual(resultado["erro_provedor"], "forbidden")
        self.assertEqual(resultado["requisicoes"], 1)
        self.assertIsInstance(resultado["duracao_segundos"], (int, float))
        self.assertFalse(resultado["sucesso"])
        self.assertFalse(resultado["persistencia"])
        self.assertFalse(resultado["publicacao"])
        self.assertEqual(len(self.chamadas), 1)
        for proibido in (TOKEN, "dado privado", "Bearer ", "X-Privado", "?q=", "cause", "message"):
            self.assertNotIn(proibido, json.dumps(resultado))

    def test_diagnostico_demais_status_http_sem_retry(self):
        for status in (204, 400, 401, 403, 404, 429, 500, 503):
            with self.subTest(status=status):
                self.chamadas.clear()
                self.erro_http(status, json={"error": "codigo_desconhecido"})
                resultado = self.executar()
                self.assertEqual(resultado["motivo"], f"http_{status}")
                self.assertEqual(resultado["http_status"], status)
                self.assertEqual(resultado["erro_provedor"], "nao_classificado")
                self.assertEqual(resultado["requisicoes"], 1)
                self.assertEqual(len(self.chamadas), 1)

    def test_diagnostico_corpos_desconhecidos_malformados_e_sensiveis(self):
        corpos = [b"nao-json", b"[]", b"null", b'{"error":42}', b'{"error":{"code":"forbidden"}}',
                  json.dumps({"error": TOKEN, "message": "senha ficticia"}).encode(),
                  b'{"error":"forbidden","error":"unauthorized"}',
                  b'{"error":"forbidden","extra":NaN}',
                  b'{"error":"forbidden","extra":' + b"[" * 20 + b"0" + b"]" * 20 + b"}"]
        for corpo in corpos:
            with self.subTest(corpo=len(corpo)):
                self.chamadas.clear()
                self.erro_http(content=corpo, headers={"Content-Type": "application/json"})
                resultado = self.executar()
                self.assertEqual(resultado["motivo"], "http_403")
                self.assertEqual(resultado["erro_provedor"], "nao_classificado")
                self.assertEqual(len(self.chamadas), 1)
                self.assertNotIn(TOKEN, json.dumps(resultado))
                self.assertNotIn("senha ficticia", json.dumps(resultado))

    def test_diagnostico_codigo_exige_formato_e_lista_fechada(self):
        for valor in ("forbidden\n", "Forbidden", "forbidden?token=privado", "codigo_novo", ["forbidden"], None):
            with self.subTest(tipo=type(valor).__name__):
                self.erro_http(json={"error": valor})
                resultado = self.executar()
                self.assertEqual(resultado["erro_provedor"], "nao_classificado")
        self.erro_http(json={"code": "access_denied"})
        self.assertEqual(self.executar()["erro_provedor"], "access_denied")
        self.erro_http(json={"error": "forbidden", "status": 200})
        self.assertEqual(self.executar()["erro_provedor"], "nao_classificado")

    def test_diagnostico_corpo_grande_nao_e_parseado(self):
        corpo = json.dumps({"error": "forbidden", "message": "x" * 5000}).encode()
        self.erro_http(content=corpo, headers={"Content-Type": "application/json"})
        with patch("perfil_coleta.carregar_objeto_restrito", side_effect=AssertionError("Não parsear excesso")) as parser:
            resultado = self.executar()
        parser.assert_not_called()
        self.assertEqual(resultado["motivo"], "http_403")
        self.assertEqual(resultado["erro_provedor"], "nao_classificado")
        self.assertEqual(len(self.chamadas), 1)

    def test_diagnostico_stream_de_erro_limitado_e_fechado(self):
        leituras = []
        class Corpo(httpx.SyncByteStream):
            fechado = False
            def __iter__(corpo):
                for _ in range(20):
                    leituras.append(1)
                    yield b"x" * 1024
            def close(corpo): corpo.fechado = True
        corpo = Corpo()
        self.erro_http(stream=corpo, headers={"Content-Type": "application/json"})
        resultado = self.executar()
        self.assertEqual(resultado["motivo"], "http_403")
        self.assertEqual(resultado["erro_provedor"], "nao_classificado")
        self.assertLessEqual(len(leituras), 5)
        self.assertTrue(corpo.fechado)

    def test_diagnostico_nao_descomprime_corpo_de_erro(self):
        class Corpo(httpx.SyncByteStream):
            def __iter__(corpo): raise AssertionError("Não ler conteúdo comprimido")
        self.erro_http(stream=Corpo(), headers={"Content-Type": "application/json", "Content-Encoding": "gzip"})
        resultado = self.executar()
        self.assertEqual(resultado["motivo"], "http_403")
        self.assertEqual(resultado["erro_provedor"], "nao_classificado")

    def test_diagnostico_leitura_do_erro_respeita_prazo_global(self):
        caso = self
        class Corpo(httpx.SyncByteStream):
            def __iter__(corpo):
                caso.tempo = 160.0
                yield b'{"error":"forbidden"}'
        self.erro_http(stream=Corpo(), headers={"Content-Type": "application/json"})
        resultado = self.executar()
        self.assertEqual(resultado["motivo"], "prazo_global_excedido")
        self.assertEqual(resultado["http_status"], 403)
        self.assertEqual(resultado["erro_provedor"], "nao_classificado")
        self.assertEqual(resultado["requisicoes"], 1)

    def test_diagnostico_falha_de_leitura_nao_oculta_http_403(self):
        class Corpo(httpx.SyncByteStream):
            def __iter__(corpo): raise httpx.ReadTimeout("Bearer " + TOKEN)
        self.erro_http(stream=Corpo(), headers={"Content-Type": "application/json"})
        resultado = self.executar()
        self.assertEqual(resultado["motivo"], "http_403")
        self.assertEqual(resultado["http_status"], 403)
        self.assertEqual(resultado["erro_provedor"], "nao_classificado")
        self.assertNotIn(TOKEN, json.dumps(resultado))

    def test_diagnostico_identifica_etapa_em_cada_endpoint(self):
        original = self.responder
        casos = [("/categories/MLB123", "consulta_categoria", 2),
                 ("/highlights/MLB/category/MLB123", "consulta_mais_vendidos", 3),
                 ("/products/MLB100", "consulta_produto", 4),
                 ("/products/MLB100/items", "consulta_ofertas", 5)]
        for caminho, etapa, chamadas in casos:
            with self.subTest(etapa=etapa):
                self.chamadas.clear()
                def responder(pedido):
                    if pedido.url.path == caminho:
                        self.chamadas.append(pedido)
                        return httpx.Response(403, json={"error": "forbidden"}, request=pedido)
                    return original(pedido)
                self.transporte = httpx.MockTransport(responder)
                resultado = self.executar()
                self.assertEqual(resultado["etapa"], etapa)
                self.assertEqual(resultado["endpoint"], caminho)
                self.assertEqual(resultado["http_status"], 403)
                self.assertEqual(len(self.chamadas), chamadas)

    def test_diagnostico_token_vazio_e_formato_rejeitado_antes_worker(self):
        for valor, motivo in (("", "token_vazio"), ("Bearer " + TOKEN, "token_formato_rejeitado"),
                              (" " + TOKEN, "token_formato_rejeitado"), ("curto", "token_formato_rejeitado")):
            with self.subTest(motivo=motivo):
                resultado = self.cli_diagnostico(valor)
                self.assertEqual(resultado["motivo"], motivo)
                self.assertIsNone(resultado["requisicoes"])
                self.assertIsNone(resultado["http_status"])
                self.assertEqual(resultado["etapa"], "entrada_token")
                self.assertNotIn(TOKEN, json.dumps(resultado))
        self.assertEqual(self.chamadas, [])

    def test_diagnostico_formato_token_preserva_restricoes_e_limites(self):
        from perfil_coleta import PerfilColeta
        for valor in ("APP_USR-ficticio-123456789", "ficticio.exemplo.12345678", "a" * 8, "a" * 8192):
            self.assertEqual(PerfilColeta("fone de ouvido", valor)._token, valor)
        # O envelope local é mais restrito que a sintaxe geral de Bearer.
        # Não inferir que o Mercado Livre emita esses formatos, nem liberá-los.
        for valor in ("ficticio~123", "ficticio+123", "ficticio/123", "ficticio123=", "a" * 8193):
            with self.subTest(tamanho=len(valor)), self.assertRaises(ValueError) as erro:
                PerfilColeta("fone de ouvido", valor)
            self.assertEqual(erro.exception.codigo, "token_formato_rejeitado")
            self.assertNotIn(valor, str(erro.exception))

    def test_diagnostico_getpass_distingue_falha_e_fim_da_entrada(self):
        import getpass
        for erro, motivo in ((getpass.GetPassWarning(TOKEN), "terminal_protegido_falhou"),
                             (OSError(TOKEN), "terminal_protegido_falhou"),
                             (ValueError(TOKEN), "terminal_protegido_falhou"),
                             (EOFError(TOKEN), "terminal_entrada_encerrada")):
            with self.subTest(tipo=type(erro).__name__):
                resultado = self.cli_diagnostico(erro_prompt=erro)
                self.assertEqual(resultado["motivo"], motivo)
                self.assertIsNone(resultado["requisicoes"])
                self.assertNotIn(TOKEN, json.dumps(resultado))

    def test_diagnostico_configuracao_do_perfil_nao_e_erro_do_token(self):
        resultado = self.cli_diagnostico(termo="x")
        self.assertEqual(resultado["motivo"], "perfil_configuracao_invalida")
        self.assertEqual(resultado["etapa"], "configuracao_perfil")
        self.assertIsNone(resultado["requisicoes"])

    def test_diagnostico_worker_pacote_invalido(self):
        for pacote in ("nao-json", "[]", "{}", '{"nonce":"a","nonce":"b","token":"ficticio"}',
                       "x" * 16385):
            with self.subTest(tamanho=len(pacote)):
                resultado = self.worker_diagnostico(pacote)
                self.assertEqual(resultado["motivo"], "worker_pacote_invalido")
                self.assertIsNone(resultado["requisicoes"])

    def test_diagnostico_worker_nonce_invalido(self):
        for nonce in ("b" * 64, "x", None, ["a" * 64], "á" * 64):
            with self.subTest(tipo=type(nonce).__name__):
                resultado = self.worker_diagnostico(json.dumps({"nonce": nonce, "token": TOKEN}))
                self.assertEqual(resultado["motivo"], "worker_nonce_invalido")
                self.assertIsNone(resultado["requisicoes"])

    def test_diagnostico_worker_token_vazio_e_falha_interna(self):
        pacote = json.dumps({"nonce": "a" * 64, "token": ""})
        # Usa o núcleo para comprovar a validação anterior ao radar.
        entrada = importlib.import_module("homologar_coleta")
        resultado = self.worker_diagnostico(pacote, executar=entrada.executar_homologacao)
        self.assertEqual(resultado["motivo"], "token_vazio")
        pacote = json.dumps({"nonce": "a" * 64, "token": TOKEN})
        resultado = self.worker_diagnostico(pacote, executar=RuntimeError(TOKEN))
        self.assertEqual(resultado["motivo"], "worker_execucao_falhou")
        self.assertIsNone(resultado["requisicoes"])

    def test_diagnostico_comunicacao_worker_falha_e_encerra_processo(self):
        entrada = importlib.import_module("homologar_coleta")
        processo = Mock(returncode=-1)
        processo.communicate.side_effect = [OSError("segredo " + TOKEN), ("", None)]
        args = types.SimpleNamespace(termo="fone de ouvido", max_produtos=1, max_ofertas=3)
        resultado = entrada._supervisionar(args, TOKEN, criar_processo=Mock(return_value=processo))
        self.assertEqual(resultado["motivo"], "worker_comunicacao_falhou")
        self.assertEqual(resultado["etapa"], "comunicacao_worker")
        self.assertIsNone(resultado["requisicoes"])
        self.assertIsInstance(resultado["duracao_segundos"], (int, float))
        processo.kill.assert_called_once()
        self.assertNotIn(TOKEN, json.dumps(resultado))

    def test_diagnostico_resposta_worker_invalida_nao_e_configuracao(self):
        entrada = importlib.import_module("homologar_coleta")
        args = types.SimpleNamespace(termo="fone de ouvido", max_produtos=1, max_ofertas=3)
        for saida in (None, "nao-json", json.dumps({"perfil": "outro", "mensagem": TOKEN})):
            with self.subTest(tipo=type(saida).__name__):
                processo = Mock(returncode=2)
                processo.communicate.return_value = (saida, None)
                resultado = entrada._supervisionar(args, TOKEN, criar_processo=Mock(return_value=processo))
                self.assertEqual(resultado["motivo"], "worker_nao_confirmou_resultado")
                self.assertIsNone(resultado["requisicoes"])
                self.assertNotIn(TOKEN, json.dumps(resultado))

    def test_diagnostico_codigo_conhecido_igual_ao_token_nao_e_exposto(self):
        entrada = importlib.import_module("homologar_coleta")
        transporte = httpx.MockTransport(lambda pedido: httpx.Response(403, json={"error": "forbidden"}, request=pedido))
        resultado = entrada.executar_homologacao("fone de ouvido", "forbidden", transporte=transporte)
        self.assertEqual(resultado["motivo"], "http_403")
        self.assertEqual(resultado["erro_provedor"], "nao_classificado")
        self.assertNotIn("forbidden", json.dumps(resultado))

    def test_diagnostico_barreira_na_leitura_nao_e_silenciada(self):
        arquivo = self.raiz / "nao-gravar.txt"
        class Corpo(httpx.SyncByteStream):
            def __iter__(corpo):
                arquivo.write_text("proibido", encoding="utf-8")
                yield b'{"error":"forbidden"}'
        self.erro_http(stream=Corpo(), headers={"Content-Type": "application/json"})
        resultado = self.executar()
        self.assertEqual(resultado["motivo"], "gravacao_bloqueada")
        self.assertEqual(resultado["http_status"], 403)
        self.assertFalse(arquivo.exists())
        self.assertEqual(len(self.chamadas), 1)

    def test_diagnostico_falha_no_pipe_de_entrada_do_worker(self):
        entrada = importlib.import_module("homologar_coleta")
        fluxo = Mock()
        fluxo.isatty.return_value = False
        fluxo.read.side_effect = OSError(TOKEN)
        saida = io.StringIO()
        with patch.dict(os.environ, {"BOT_HOMOLOG_NONCE": "a" * 64}), \
             patch.object(sys, "stdin", fluxo), contextlib.redirect_stdout(saida):
            codigo = entrada.main(["--homologacao", "--worker-isolado", "--termo", "fone de ouvido"])
        self.assertEqual(codigo, 2)
        resultado = json.loads(saida.getvalue())
        self.assertEqual(resultado["motivo"], "worker_comunicacao_falhou")
        self.assertEqual(resultado["etapa"], "recepcao_worker")
        self.assertIsNone(resultado["requisicoes"])
        self.assertNotIn(TOKEN, saida.getvalue())

    def test_diagnostico_encerramento_nao_confirmado_e_explicito(self):
        entrada = importlib.import_module("homologar_coleta")
        processo = Mock(returncode=None)
        processo.communicate.side_effect = [OSError(TOKEN), subprocess.TimeoutExpired("worker", 5)]
        processo.kill.side_effect = OSError(TOKEN)
        args = types.SimpleNamespace(termo="fone de ouvido", max_produtos=1, max_ofertas=3)
        resultado = entrada._supervisionar(args, TOKEN, criar_processo=Mock(return_value=processo))
        self.assertEqual(resultado["motivo"], "worker_encerramento_nao_confirmado")
        self.assertIsNone(resultado["requisicoes"])
        self.assertFalse(resultado["sucesso"])
        self.assertNotIn(TOKEN, json.dumps(resultado))


if __name__ == "__main__":
    unittest.main()

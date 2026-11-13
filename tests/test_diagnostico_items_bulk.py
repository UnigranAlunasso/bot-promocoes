"""Uma consulta bulk fictícia, com as barreiras existentes antes dos imports."""
import contextlib
import copy
import gzip
import importlib
import io
import json
import logging
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import httpx
import test_homologacao_coleta as fixtures


ITEM = "MLB6439262018"
PRODUTO = "MLB900010001"
TOKEN = "token-bulk-exclusivamente-ficticio"
URL = "https://api.mercadolibre.com/items/bulk?ids=MLB6439262018&attributes=body.id,body.catalog_product_id,body.seller_id"


class DiagnosticoItemsBulkTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HomologacaoColetaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        sys.modules.pop("diagnosticar_items_bulk", None)
        self.m = importlib.import_module("diagnosticar_items_bulk")
        self.status = 200
        self.dados = [dict(id=ITEM, status_code=200,
            body=dict(id=ITEM, catalog_product_id=PRODUTO, seller_id=100))]
        self.conteudo = self.erro = self.stream = None
        self.headers = {}
        self.chamadas = []
        self.tempo = 100.0

    def responder(self, pedido):
        self.chamadas.append(pedido)
        self.assertEqual((pedido.method, str(pedido.url)), ("GET", URL))
        self.assertEqual(pedido.headers["Authorization"], "Bearer " + TOKEN)
        self.assertNotIn("cookie", pedido.headers)
        self.assertEqual(pedido.content, b"")
        if self.erro: raise self.erro
        kw = {"stream": self.stream} if self.stream is not None else (
            {"content": self.conteudo} if self.conteudo is not None else {"json": copy.deepcopy(self.dados)})
        return httpx.Response(self.status, headers=self.headers, request=pedido, **kw)

    def executar(self, **kw):
        r = self.m.executar_diagnostico(TOKEN, transporte=httpx.MockTransport(self.responder),
            relogio=lambda: self.tempo, **kw)
        self.assertLessEqual(len(self.chamadas), 1)
        self.assertNotIn(TOKEN, json.dumps(r))
        for campo in ("persistencia_operacional", "publicacao_autorizada", "comissao_comprovada", "verificacao_comercial"):
            self.assertIs(r[campo], False)
        self.assertEqual(list(self.f.raiz.iterdir()), [])
        return r

    def test_http_200_e_item_200_retornam_so_ids_sem_aprovacao(self):
        r = self.executar()
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["motivo"], "bulk_identificadores_recebidos")
        self.assertEqual((r["http_status"], r["status_code_item"], r["requisicoes"]), (200, 200, 1))
        self.assertEqual((r["item_id_externo"], r["item_id_body"], r["catalog_product_id"], r["seller_id"]),
                         (ITEM, ITEM, PRODUTO, 100))
        self.assertEqual(len(self.chamadas), 1)

    def test_estrutura_do_bulk_canonico_e_classificada_sem_valores(self):
        r = self.executar()
        estrutura = r["estrutura_resposta"]
        self.assertEqual(estrutura["raiz_tipo"], "lista")
        self.assertEqual(estrutura["quantidade_elementos"], 1)
        self.assertEqual(estrutura["elemento_campos"],
            {"id": "texto", "status_code": "inteiro", "body": "objeto"})
        self.assertEqual(estrutura["body_campos"],
            {"id": "texto", "catalog_product_id": "texto", "seller_id": "inteiro"})
        for valor in (ITEM, PRODUTO, "100"):
            self.assertNotIn(valor, json.dumps(estrutura))

    def test_objeto_vazio_recebido_nao_e_resultado_de_projecao_local(self):
        for dados, campos, outros, body in (([{}], {}, False, "ausente"),
                ([{"campo_nao_permitido": TOKEN}], {}, True, "ausente"),
                ([{"body": {}}], {"body": "objeto"}, False, "objeto")):
            with self.subTest(campos=campos, outros=outros, body=body):
                self.chamadas.clear()
                bruto = json.dumps(dados).encode()
                self.conteudo = bruto
                decodificado = self.m.carregar_objeto_restrito(b'{"bulk":' + bruto + b'}', 65545)
                self.assertEqual(decodificado["bulk"], dados)
                self.m._classificar_estrutura(decodificado["bulk"])
                self.assertEqual(decodificado["bulk"], dados)
                r = self.executar()
                self.assertEqual(r["motivo"], "bulk_formato_invalido")
                self.assertEqual(r["requisicoes"], 1)
                self.assertIsNone(r["status_code_item"])
                estrutura = r["estrutura_resposta"]
                self.assertEqual((estrutura["raiz_tipo"], estrutura["quantidade_elementos"],
                                  estrutura["elemento_tipo"]), ("lista", 1, "objeto"))
                self.assertEqual(estrutura["elemento_campos"], campos)
                self.assertIs(estrutura["elemento_outros_campos"], outros)
                self.assertEqual(estrutura["body_tipo"], body)

    def test_selecao_so_body_sem_metadados_nao_inventa_status_individual(self):
        self.dados = [dict(body=self.dados[0]["body"])]
        r = self.executar()
        self.assertEqual(r["motivo"], "bulk_formato_invalido")
        self.assertIsNone(r["status_code_item"])
        self.assertEqual(r["estrutura_resposta"]["elemento_campos"], {"body": "objeto"})
        self.assertEqual(r["estrutura_resposta"]["body_campos"]["id"], "texto")

    def test_campos_aplainados_ou_envelope_legado_nao_sao_aceitos_como_bulk(self):
        body = copy.deepcopy(self.dados[0]["body"])
        for elemento, campos in ((body, {"id": "texto", "catalog_product_id": "texto", "seller_id": "inteiro"}),
                (dict(code=200, body=body), {"code": "inteiro", "body": "objeto"})):
            with self.subTest(campos=sorted(campos)):
                self.chamadas.clear()
                self.dados = [elemento]
                r = self.executar()
                self.assertEqual(r["motivo"], "bulk_formato_invalido")
                self.assertIsNone(r["status_code_item"])
                self.assertEqual(r["estrutura_resposta"]["elemento_campos"], campos)

    def test_raiz_inesperada_e_cardinalidade_sao_classificadas_sem_inferir_sucesso(self):
        elemento = copy.deepcopy(self.dados[0])
        for dados, tipo, quantidade in (({"results": [elemento]}, "objeto", None),
                ([], "lista", 0), ([elemento, elemento], "lista", 2),
                (None, "nulo", None), ("segredo-ficticio", "texto", None)):
            with self.subTest(tipo=tipo, quantidade=quantidade):
                self.chamadas.clear()
                self.dados = dados
                self.conteudo = json.dumps(dados).encode()
                r = self.executar()
                self.assertEqual(r["motivo"], "bulk_formato_invalido")
                self.assertEqual(r["estrutura_resposta"]["raiz_tipo"], tipo)
                self.assertEqual(r["estrutura_resposta"]["quantidade_elementos"], quantidade)
                self.assertNotIn("segredo-ficticio", json.dumps(r))

    def test_nomes_desconhecidos_e_valores_sensiveis_nao_entram_na_estrutura(self):
        segredo = "https://example.invalid/?access_token=" + TOKEN
        for nivel in ("raiz", "elemento", "body"):
            with self.subTest(nivel=nivel):
                self.chamadas.clear()
                elemento = dict(id=ITEM, status_code=200, body=dict(id=ITEM, catalog_product_id=PRODUTO, seller_id=100))
                self.dados = {segredo: TOKEN, "error": TOKEN} if nivel == "raiz" else [elemento]
                if nivel == "elemento": elemento[segredo] = TOKEN
                if nivel == "body": elemento["body"][segredo] = TOKEN
                r = self.executar()
                self.assertFalse(r["sucesso"])
                self.assertIs(r["estrutura_resposta"][nivel + "_outros_campos"], True)
                for proibido in (segredo, TOKEN, "access_token=", "example.invalid"):
                    self.assertNotIn(proibido, json.dumps(r))

    def test_estrutura_de_erro_individual_nao_expoe_mensagem_ou_interpreta_erro_como_id(self):
        self.dados[0].update(status_code=403, body=dict(error=TOKEN, message=TOKEN, cause=[TOKEN]))
        r = self.executar()
        self.assertEqual(r["motivo"], "bulk_item_http_403")
        self.assertEqual(r["estrutura_resposta"]["body_campos"],
            {"error": "texto", "message": "texto", "cause": "lista"})

    def test_envelope_incompativel_preserva_status_explicito_sem_aprovar(self):
        for status in (200, 403, 404):
            with self.subTest(status=status):
                self.chamadas.clear()
                self.dados[0].update(status_code=status, metadado_desconhecido=TOKEN)
                r = self.executar()
                self.assertEqual(r["motivo"], "bulk_formato_invalido")
                self.assertEqual(r["status_code_item"], status)
                self.assertIs(r["estrutura_resposta"]["elemento_outros_campos"], True)
                self.assertFalse(r["sucesso"])

    def test_json_invalido_nao_produz_classificacao_parcial(self):
        for conteudo in (b"{", b'[{"id":"a","id":"b"}]', b'[{"body":{"price":1.5}}]'):
            with self.subTest(conteudo=conteudo):
                self.chamadas.clear()
                self.conteudo = conteudo
                r = self.executar()
                self.assertEqual(r["motivo"], "bulk_json_invalido")
                self.assertIsNone(r["estrutura_resposta"])

    def test_worker_rejeita_nomes_ou_tipos_livres_na_classificacao(self):
        correto = self.executar()
        for estrutura in ({"campo_livre": TOKEN},
                {**correto["estrutura_resposta"], "raiz_tipo": TOKEN},
                {**correto["estrutura_resposta"], "body_campos": {TOKEN: "texto"}},
                {**correto["estrutura_resposta"], "body_campos": {"id": TOKEN}},
                {**correto["estrutura_resposta"], "quantidade_elementos": True}):
            with self.subTest(estrutura=estrutura):
                processo = Mock(returncode=0, communicate=Mock(return_value=(json.dumps(
                    {**correto, "estrutura_resposta": estrutura}), "")))
                with patch.object(self.m.subprocess, "Popen", return_value=processo):
                    r = self.m._supervisionar_bulk(TOKEN)
                self.assertEqual(r["motivo"], "worker_resultado_invalido")
                self.assertNotIn(TOKEN, json.dumps(r))

    def test_http_200_nao_oculta_item_403_ou_404(self):
        for status in (401, 403, 404, 429, 500):
            with self.subTest(status=status):
                self.chamadas.clear()
                self.dados = [dict(id=ITEM, status_code=status, body={"error": TOKEN, "message": "segredo-ficticio"})]
                r = self.executar()
                self.assertFalse(r["sucesso"])
                self.assertEqual(r["motivo"], f"bulk_item_http_{status}")
                self.assertEqual((r["http_status"], r["status_code_item"]), (200, status))
                self.assertIsNone(r["catalog_product_id"])
                self.assertNotIn("segredo-ficticio", json.dumps(r))

    def test_http_externo_de_erro_nao_e_sucesso_nem_tenta_ler_bulk(self):
        for status in (401, 403, 404, 429, 500, 503):
            with self.subTest(status=status):
                self.chamadas.clear()
                self.status, self.conteudo = status, ("segredo-ficticio " + TOKEN).encode()
                r = self.executar()
                self.assertEqual(r["motivo"], f"http_{status}")
                self.assertEqual(r["http_status"], status)
                self.assertIsNone(r["status_code_item"])
                self.assertFalse(r["sucesso"])

    def test_redirect_externo_nao_e_seguido(self):
        self.status = 302
        self.headers["Location"] = "https://example.invalid/" + TOKEN
        r = self.executar()
        self.assertEqual(r["motivo"], "redirecionamento_bloqueado")
        self.assertEqual(len(self.chamadas), 1)

    def test_redirect_individual_nao_e_seguido(self):
        self.dados[0]["status_code"] = 302
        self.dados[0]["body"] = {"location": "https://example.invalid/" + TOKEN}
        r = self.executar()
        self.assertEqual(r["motivo"], "bulk_item_http_302")
        self.assertFalse(r["sucesso"])

    def test_ids_externo_e_body_divergentes_sao_rejeitados(self):
        for campo, codigo in (("id", "bulk_id_externo_divergente"), ("body", "bulk_id_body_divergente")):
            with self.subTest(campo=campo):
                self.chamadas.clear()
                self.dados = [dict(id=ITEM, status_code=200, body=dict(id=ITEM, catalog_product_id=PRODUTO, seller_id=100))]
                if campo == "id": self.dados[0]["id"] = "MLB900010099"
                else: self.dados[0]["body"]["id"] = "MLB900010099"
                r = self.executar()
                self.assertEqual(r["motivo"], codigo)
                self.assertFalse(r["sucesso"])

    def test_formato_bulk_invalido_ou_multiplos_itens_sao_rejeitados(self):
        correto = copy.deepcopy(self.dados[0])
        for dados in ({"results": [correto]}, [], [correto, correto], [None], [dict(id=ITEM, body={})],
                      [dict(correto, status_code="200")], [dict(correto, status_code=True)],
                      [dict(correto, status_code=999)], [dict(correto, id=TOKEN)]):
            with self.subTest(tipo=type(dados).__name__):
                self.chamadas.clear()
                self.dados = dados
                r = self.executar()
                self.assertFalse(r["sucesso"])
                self.assertIn(r["motivo"], {"bulk_formato_invalido", "bulk_identificador_invalido"})

    def test_campos_ausentes_nulos_ou_invalidos_nao_sao_inventados(self):
        for campo, valor in (("id", None), ("catalog_product_id", None), ("catalog_product_id", TOKEN),
                             ("seller_id", None), ("seller_id", True), ("seller_id", "100"), ("seller_id", -1)):
            with self.subTest(campo=campo, tipo=type(valor).__name__):
                self.chamadas.clear()
                self.dados[0]["body"] = dict(id=ITEM, catalog_product_id=PRODUTO, seller_id=100)
                self.dados[0]["body"][campo] = valor
                r = self.executar()
                self.assertFalse(r["sucesso"])
                self.assertIn(r["motivo"], {"bulk_campos_incompletos", "bulk_campos_invalidos"})

    def test_campos_extras_nao_sao_exibidos_ou_aceitos_como_prova(self):
        self.dados[0]["body"]["access_token"] = TOKEN
        r = self.executar()
        self.assertFalse(r["sucesso"])
        self.assertEqual(r["motivo"], "bulk_campos_invalidos")

    def test_json_malformado_duplicado_ou_excessivamente_aninhado(self):
        for conteudo in (b"{", b"\xff", b'[{"id":"a","id":"b"}]', b'[NaN]',
                         ("[" * 30 + "0" + "]" * 30).encode()):
            with self.subTest(tamanho=len(conteudo)):
                self.chamadas.clear()
                self.conteudo = conteudo
                r = self.executar()
                self.assertEqual(r["motivo"], "bulk_json_invalido")

    def test_falhas_de_rede_nao_repetem_nem_expoem_excecao(self):
        for erro, codigo in ((httpx.ReadTimeout(TOKEN), "timeout"), (httpx.ConnectError(TOKEN), "falha_conexao")):
            with self.subTest(codigo=codigo):
                self.chamadas.clear()
                self.erro = erro
                r = self.executar()
                self.assertEqual(r["motivo"], codigo)
                self.assertEqual(r["requisicoes"], 1)

    def test_corpo_excessivo_e_bloqueado_por_streaming(self):
        caso = self
        class Corpo(httpx.SyncByteStream):
            fechou = False
            def __iter__(self):
                yield b"x" * (65536 + 4096)
                caso.fail("Não consumir o restante do corpo excessivo")
            def close(self): self.fechou = True
        self.stream = Corpo()
        r = self.executar()
        self.assertEqual(r["motivo"], "resposta_muito_grande")
        self.assertTrue(self.stream.fechou)

    def test_logs_http_nao_expoem_token_e_nivel_global_e_restaurado(self):
        saida = io.StringIO()
        logger = logging.getLogger("httpcore.bulk.fixture")
        handler = logging.StreamHandler(saida)
        anterior, propagar = logger.level, logger.propagate
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        logger.addHandler(handler)
        self.addCleanup(lambda: logger.setLevel(anterior))
        self.addCleanup(lambda: setattr(logger, "propagate", propagar))
        self.addCleanup(lambda: logger.removeHandler(handler))
        nivel = logging.root.manager.disable
        def responder(pedido):
            logger.error("Credencial fictícia %s", TOKEN)
            return self.responder(pedido)
        r = self.m.executar_diagnostico(TOKEN, transporte=httpx.MockTransport(responder))
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(saida.getvalue(), "")
        self.assertEqual(logging.root.manager.disable, nivel)

    def test_gzip_limitado_preserva_diagnostico_e_rejeita_bomba_ou_truncamento(self):
        for bruto, esperado in ((json.dumps(self.dados).encode(), "bulk_identificadores_recebidos"),
                                (b"x" * 65537, "resposta_muito_grande")):
            with self.subTest(esperado=esperado):
                self.chamadas.clear()
                comprimido = gzip.compress(bruto)
                class Corpo(httpx.SyncByteStream):
                    def __iter__(self): yield comprimido
                self.stream = Corpo()
                self.headers = {"Content-Encoding": "gzip", "Content-Length": str(len(comprimido))}
                r = self.executar()
                self.assertEqual(r["motivo"], esperado)
        self.chamadas.clear()
        comprimido = gzip.compress(b"[]")[:-2]
        self.stream = Corpo()
        self.headers = {"Content-Encoding": "gzip"}
        self.assertEqual(self.executar()["motivo"], "resposta_comprimida_invalida")

    def test_prazo_expirado_interrompe_antes_da_requisicao(self):
        perfil = self.m._PerfilBulk(TOKEN, transporte=httpx.MockTransport(self.responder), relogio=lambda: self.tempo)
        with perfil:
            self.tempo += 61
            with self.assertRaises(self.m.InterromperColeta): perfil.request("GET", URL)
        self.assertEqual(self.chamadas, [])

    def test_so_a_url_fixa_e_get_sao_permitidos(self):
        for method, url in (("POST", URL), ("GET", URL.replace(ITEM, "MLB900010099")),
                            ("GET", URL + "&outro=1"), ("GET", "https://api.mercadolibre.com/users/me")):
            with self.subTest(method=method):
                with self.m._PerfilBulk(TOKEN, transporte=httpx.MockTransport(self.responder)) as perfil:
                    with self.assertRaises(self.m.ViolacaoColeta): perfil.request(method, url)
        self.assertEqual(self.chamadas, [])

    def test_segunda_requisicao_e_bloqueada_pelo_orcamento(self):
        with self.m._PerfilBulk(TOKEN, transporte=httpx.MockTransport(self.responder)) as perfil:
            perfil.request("GET", URL)
            with self.assertRaises(self.m.InterromperColeta): perfil.request("GET", URL)
        self.assertEqual(len(self.chamadas), 1)

    def test_import_e_modo_sem_flag_nao_leem_env_ou_abrem_servicos(self):
        proibidos = {"dotenv", "banco", "credenciais_oauth", "renovar_token", "radar_mercadolivrre", "publicador_telegram"}
        antes = proibidos.intersection(sys.modules)
        with patch("sqlite3.connect", side_effect=AssertionError("Banco proibido")), \
                patch("getpass.getpass", side_effect=AssertionError("Não pedir token")), \
                patch.object(self.m.subprocess, "Popen", side_effect=AssertionError("Não criar worker")), \
                contextlib.redirect_stdout(io.StringIO()):
            importlib.reload(self.m)
            self.assertEqual(self.m.main([]), 0)
        self.assertEqual(proibidos.intersection(sys.modules), antes)
        self.assertEqual(self.chamadas, [])

    def test_barreiras_permanecem_ativas_com_variaveis_herdadas(self):
        ambiente = dict(os.environ)
        with patch.dict(os.environ, {"HTTP_PROXY": "http://example.invalid", "TELEGRAM_BOT_TOKEN": "segredo-ficticio",
                                   "MODO_SIMULACAO": "false", "PUBLICACAO_ATIVA": "true"}):
            with self.m._PerfilBulk(TOKEN, transporte=httpx.MockTransport(self.responder)) as perfil:
                self.assertNotIn("TELEGRAM_BOT_TOKEN", os.environ)
                self.assertNotIn("HTTP_PROXY", os.environ)
                self.assertEqual(os.environ["PUBLICACAO_ATIVA"], "false")
                with self.assertRaises(self.m.ViolacaoColeta):
                    __import__("sqlite3").connect(self.f.raiz / "proibido.sqlite3")
        self.assertEqual(dict(os.environ), ambiente)

    def cli(self, *, token=TOKEN, interativo=True, erro=None, processo=None, argumentos=None):
        saida = io.StringIO()
        criar = Mock(return_value=processo or Mock(returncode=-1, communicate=Mock(return_value=("", ""))))
        with patch.object(sys.stdin, "isatty", return_value=interativo), \
                patch("getpass.getpass", side_effect=erro, return_value=token) as entrada, \
                patch.object(self.m.subprocess, "Popen", criar), \
                contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = self.m.main(argumentos if argumentos is not None else ["--diagnostico-bulk"])
        self.assertNotIn(TOKEN, saida.getvalue())
        return codigo, json.loads(saida.getvalue().splitlines()[-1]), entrada, criar

    def test_token_vazio_invalido_ou_terminal_sem_protecao_nao_criam_worker(self):
        for token, interativo, erro, esperado in (("", True, None, "token_vazio"),
                ("Bearer " + TOKEN, True, None, "token_formato_rejeitado"),
                (TOKEN, False, None, "token_exige_terminal_protegido"),
                (TOKEN, True, RuntimeError(TOKEN), "terminal_protegido_falhou"),
                (TOKEN, True, self.m.getpass.GetPassWarning(TOKEN), "terminal_protegido_falhou")):
            with self.subTest(esperado=esperado):
                codigo, r, entrada, criar = self.cli(token=token, interativo=interativo, erro=erro)
                self.assertEqual(codigo, 2)
                self.assertEqual(r["motivo"], esperado)
                criar.assert_not_called()
                if not interativo: entrada.assert_not_called()

    def test_argumentos_com_segredos_sao_rejeitados_sem_exibir_valores(self):
        codigo, r, entrada, criar = self.cli(argumentos=["--diagnostico-bulk", "--token", TOKEN])
        self.assertEqual(codigo, 2)
        self.assertEqual(r["motivo"], "argumentos_invalidos")
        entrada.assert_not_called()
        criar.assert_not_called()

    def test_supervisor_e_worker_com_http_simulado_e_pipe_anonimo(self):
        caso = self
        class Processo:
            returncode = None
            def __init__(self, comando, **kw):
                caso.assertNotIn(TOKEN, repr(comando) + repr(kw["env"]))
                caso.assertEqual(kw["env"]["PYTHON_DOTENV_DISABLED"], "1")
                caso.assertEqual(kw["stderr"], subprocess.DEVNULL)
                caso.assertFalse(kw["shell"])
                self.comando, self.kw = comando, kw
            def communicate(self, pacote=None, timeout=None):
                caso.assertLessEqual(timeout, 60)
                saida = io.StringIO()
                with patch.dict(os.environ, self.kw["env"], clear=True), \
                        patch.object(sys, "stdin", io.StringIO(pacote)), \
                        patch("httpx.HTTPTransport", return_value=httpx.MockTransport(caso.responder)), \
                        contextlib.redirect_stdout(saida):
                    self.returncode = caso.m.main(self.comando[5:])
                return saida.getvalue(), ""
        with patch.object(self.m.subprocess, "Popen", side_effect=Processo) as criar:
            r = self.m._supervisionar_bulk(TOKEN)
        self.assertTrue(r["sucesso"], r)
        self.assertEqual(r["requisicoes"], 1)
        self.assertEqual(len(self.chamadas), 1)
        criar.assert_called_once()

    def test_timeout_do_worker_nao_reinicia_e_nao_inventa_contagem_zero(self):
        processo = Mock(returncode=-1)
        processo.communicate.side_effect = [subprocess.TimeoutExpired("worker", 60), ("", "")]
        with patch.object(self.m.subprocess, "Popen", return_value=processo) as criar:
            r = self.m._supervisionar_bulk(TOKEN)
        self.assertEqual(r["motivo"], "prazo_global_excedido")
        self.assertIsNone(r["requisicoes"])
        processo.kill.assert_called_once()
        criar.assert_called_once()

    def test_worker_direto_pacote_ou_nonce_invalidos_nao_fazem_http(self):
        for nonce, pacote, esperado in (("", "{}", "worker_sem_supervisor"),
                ("a" * 64, "{}", "worker_pacote_invalido"),
                ("a" * 64, json.dumps(dict(nonce="b" * 64, token=TOKEN)), "worker_nonce_invalido")):
            with self.subTest(esperado=esperado), patch.dict(os.environ, {"BOT_BULK_NONCE": nonce}), \
                    patch.object(sys, "stdin", io.StringIO(pacote)), contextlib.redirect_stdout(io.StringIO()) as saida:
                self.assertEqual(self.m.main(["--diagnostico-bulk", "--worker-isolado"]), 2)
                self.assertEqual(json.loads(saida.getvalue())["motivo"], esperado)
                self.assertNotIn(TOKEN, saida.getvalue())
        self.assertEqual(self.chamadas, [])

    def test_worker_com_dados_extras_ou_status_inconsistente_nao_e_confirmado(self):
        correto = self.executar()
        for alteracoes in ({"Authorization": TOKEN}, {"requisicoes": 2}, {"publicacao_autorizada": True},
                           {"status_code_item": 403}, {"item_id_body": "MLB900010099"}):
            with self.subTest(campos=list(alteracoes)):
                processo = Mock(returncode=0, communicate=Mock(return_value=(json.dumps({**correto, **alteracoes}), "")))
                with patch.object(self.m.subprocess, "Popen", return_value=processo):
                    r = self.m._supervisionar_bulk(TOKEN)
                self.assertEqual(r["motivo"], "worker_resultado_invalido")
                self.assertIsNone(r["requisicoes"])
                self.assertNotIn(TOKEN, json.dumps(r))


if __name__ == "__main__":
    unittest.main()

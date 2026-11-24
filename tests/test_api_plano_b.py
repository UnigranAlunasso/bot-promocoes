"""Contratos locais e testes ASGI em memória com banco temporário."""

import asyncio
import importlib
import importlib.util
import json
from pathlib import Path
import selectors
import sqlite3
import sys
import tempfile
from time import sleep
import unittest
from unittest.mock import patch

import httpx

from suporte_publicacao_isolada import instalar_barreira


CREDENCIAL = "credencial_ficticia_destinada_a_testes_offline"
IDENTIDADE = dict(plataforma="telegram", fonte_id=-10001, mensagem_id=1)
CONTEXTO = dict(IDENTIDADE, instante="2026-11-18T10:00:00-04:00")
OFERTA = dict(nome="Fone fictício", preco=100, moeda="BRL",
              url="https://www.mercadolivre.com.br/p/MLB100?wid=MLB200")
TEXTO = "Fone fictício\nR$ 100\nhttps://meli.la/Ficticio"
_ASGI = all(importlib.util.find_spec(nome) is not None for nome in ("fastapi", "starlette"))


class _SeletorSemRede(selectors.SelectSelector):
    def select(self, timeout=None):
        if self.get_map():
            raise AssertionError("O teste ASGI não deve usar sockets")
        # Sem socket de despertar, aguarda brevemente por callbacks dos workers.
        sleep(0.01 if timeout is None else min(timeout, 0.01))
        return []


class _LoopSemRede(asyncio.SelectorEventLoop):
    def __init__(self):
        super().__init__(_SeletorSemRede())

    def _make_self_pipe(self):
        pass

    def _close_self_pipe(self):
        pass

    def _write_to_self(self):
        pass


class ContratoLocalTest(unittest.IsolatedAsyncioTestCase):
    loop_factory = _LoopSemRede

    def setUp(self):
        pasta = self.enterContext(tempfile.TemporaryDirectory())
        self.addCleanup(instalar_barreira(Path(pasta)).close)
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "app"), *sys.path]))
        self.api = importlib.import_module("api_plano_b")
        self.diretorio = Path(pasta) / "plano_b_eventos"

    def test_padrao_desabilitado_e_credencial_obrigatoria(self):
        for opcoes, codigo in ((dict(credencial=CREDENCIAL), "api_plano_b_desabilitada"),
                               (dict(credencial="", habilitado=True), "credencial_interna_invalida")):
            with self.assertRaisesRegex(ValueError, codigo):
                self.api.criar_api(diretorio=self.diretorio, fontes_permitidas=[], **opcoes)
        self.assertFalse(self.diretorio.exists())

    def test_comparacao_de_autorizacao(self):
        bearer = "Bearer " + CREDENCIAL
        self.assertTrue(self.api._autorizado([bearer], CREDENCIAL))
        for headers in ([], ["Bearer incorreta"], [bearer, bearer], ["Bearer ç"], ["Basic " + CREDENCIAL]):
            self.assertFalse(self.api._autorizado(headers, CREDENCIAL))

    async def test_leitura_limitada_e_rejeicao_de_json_ambiguo(self):
        class Cabecalhos(httpx.Headers):
            def getlist(self, chave):
                return self.get_list(chave)

        class Pedido:
            def __init__(self, blocos, **headers):
                self.headers = Cabecalhos({"content-type": "application/json", **headers})
                self.blocos = blocos
                self.lidos = 0

            async def stream(self):
                for bloco in self.blocos:
                    self.lidos += 1
                    yield bloco

        self.assertEqual(await self.api._ler_json(Pedido([b'{"a":', b'1}']), {"a"}), {"a": 1})
        codificada = (b'{"a":"\\u0063' + CREDENCIAL[1:].encode() + b'"}')
        with self.assertRaises(self.api._ErroApi) as erro:
            await self.api._ler_json(Pedido([codificada]), {"a"}, credencial=CREDENCIAL)
        self.assertEqual(erro.exception.codigo, "dados_sensiveis_detectados")
        for pedido, status, lidos in (
            (Pedido([b'{"a":1,"a":2}']), 400, 1),
            (Pedido([b'{"a":{"x":1,"x":2}}']), 400, 1),
            (Pedido([b'{"a":NaN}']), 400, 1),
            (Pedido([b'{"a":1,"banco":"ficticio"}']), 422, 1),
            (Pedido([b"x"], **{"content-length": str(self.api.MAX_CORPO + 1)}), 413, 0),
            (Pedido([b"x" * self.api.MAX_CORPO, b"x", b"nunca lido"]), 413, 2),
            (Pedido([b'{"a":1}'], **{"content-length": "1"}), 400, 1),
            (Pedido([b"x"], **{"content-encoding": "gzip"}), 415, 0),
        ):
            with self.assertRaises(self.api._ErroApi) as erro:
                await self.api._ler_json(pedido, {"a"})
            self.assertEqual((erro.exception.status, pedido.lidos), (status, lidos))

    def test_paginacao_valida_e_sem_parametros_ambiguos(self):
        self.assertEqual(self.api._pagina([]), (0, 5))
        self.assertEqual(self.api._pagina([("offset", "1"), ("limite", "10")]), (1, 10))
        for parametros in ([("offset", "1001")], [("limite", "11")], [("limite", "0")],
                           [("offset", "1"), ("offset", "2")], [("banco", "x")]):
            with self.assertRaises(self.api._ErroApi):
                self.api._pagina(parametros)

    def test_classificacao_real_e_pagina_filtrada_no_repositorio(self):
        classe = self.api.ReceptorOfertasPersistente
        receptor = classe(self.diretorio, [("telegram", -10001), ("telegram", -10002)], limite_eventos=3)
        evento = dict(CONTEXTO, oferta=OFERTA)
        casos = ((evento, 201, "CONFIRMADA"), (evento, 200, "DUPLICATA"),
                 (dict(evento, oferta=dict(OFERTA, preco=101)), 409, "NAO_GRAVADA"),
                 (dict(evento, fonte_id=-10002), 201, "CONFIRMADA"),
                 (dict(evento, mensagem_id=2), 201, "CONFIRMADA"),
                 (dict(evento, mensagem_id=3), 507, "NAO_GRAVADA"),
                 (dict(evento, fonte_id=-10003), 403, "NAO_GRAVADA"))
        for entrada, status, persistencia in casos:
            recebido, dados = self.api._recebimento(receptor.receber(entrada))
            self.assertEqual((recebido, dados["persistencia"]), (status, persistencia))
        filtrado = classe(self.diretorio, [("telegram", -10001)])
        self.assertEqual([r["mensagem_id"] for r in filtrado.pendencias(offset=1, limite=1)], [2])
        self.assertEqual(receptor.fichas(), [])

    async def test_loop_sem_rede_recebe_resultado_de_worker(self):
        self.assertEqual(await asyncio.to_thread(lambda: "concluido"), "concluido")


@unittest.skipUnless(_ASGI, "FastAPI e Starlette indisponíveis no ambiente offline")
class IntegracaoAsgiTest(unittest.IsolatedAsyncioTestCase):
    loop_factory = _LoopSemRede

    def setUp(self):
        self.raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(instalar_barreira(self.raiz).close)
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "app"), *sys.path]))
        self.api = importlib.import_module("api_plano_b")

    def cliente(self, *, limite=1000, autenticado=True):
        app = self.api.criar_api(diretorio=self.raiz / "plano_b_eventos", fontes_permitidas=[("telegram", -10001)],
                                 credencial=CREDENCIAL, habilitado=True, limite_eventos=limite)
        headers = {"Authorization": "Bearer " + CREDENCIAL} if autenticado else {}
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://teste.invalid",
                                 headers=headers, trust_env=False)

    async def test_autenticacao_health_e_documentacao(self):
        async with self.cliente(autenticado=False) as cliente:
            self.assertEqual((await cliente.get("/health")).json(), {"estado": "disponivel"})
            for rota in ("/docs", "/openapi.json", "/redoc"):
                self.assertEqual((await cliente.get(rota)).status_code, 404)
            for metodo, rota in (("GET", "/v1/pendencias"), ("POST", "/v1/eventos/texto"),
                                 ("POST", "/v1/eventos/oferta"), ("POST", "/v1/eventos/consultar")):
                self.assertEqual((await cliente.request(metodo, rota)).status_code, 401)
            r = await cliente.get("/v1/pendencias", headers={"Authorization": "Bearer TESTE_INVALIDO"})
            self.assertEqual(r.status_code, 401)
            self.assertNotIn("TESTE_INVALIDO", r.text)
            r = await cliente.get("/v1/pendencias", headers={"Authorization": "Bearer " + CREDENCIAL})
            self.assertEqual(r.status_code, 200)

    async def test_texto_oferta_consulta_e_fonte_restrita(self):
        async with self.cliente() as cliente:
            r = await cliente.post("/v1/eventos/texto", json=dict(CONTEXTO, texto=TEXTO))
            self.assertEqual((r.status_code, r.json()["codigo"]), (201, "link_curto_nao_resolvido"))
            r = await cliente.post("/v1/eventos/oferta", json=dict(CONTEXTO, mensagem_id=2, oferta=OFERTA))
            self.assertEqual((r.status_code, r.json()["codigo"]), (201, "importacao_persistente_pendente"))
            for flag in ("identidade_autenticada", "comercial_verificado", "comissao_comprovada", "publicacao_autorizada"):
                self.assertIs(r.json()[flag], False)
            r = await cliente.post("/v1/eventos/consultar", json=IDENTIDADE)
            self.assertEqual(r.json()["persistencia"], "CONFIRMADA")
            r = await cliente.post("/v1/eventos/texto", json=dict(CONTEXTO, fonte_id=-2, texto=TEXTO))
            self.assertEqual(r.status_code, 403)
            r = await cliente.post("/v1/eventos/consultar", json=dict(IDENTIDADE, fonte_id=-2))
            self.assertEqual(r.status_code, 404)

    async def test_concorrencia_reinicio_conflito_e_limite(self):
        evento = dict(CONTEXTO, texto=TEXTO)
        async with self.cliente(limite=1) as cliente:
            respostas = await asyncio.gather(*(cliente.post("/v1/eventos/texto", json=evento) for _ in range(5)))
            self.assertEqual(sorted(r.status_code for r in respostas), [200, 200, 200, 200, 201])
        async with self.cliente(limite=1) as cliente:
            r = await cliente.post("/v1/eventos/texto", json=evento)
            self.assertEqual(r.json()["persistencia"], "DUPLICATA")
            r = await cliente.post("/v1/eventos/texto", json=dict(evento, texto=TEXTO + "\nEditada"))
            self.assertEqual(r.status_code, 409)
            r = await cliente.post("/v1/eventos/texto", json=dict(evento, mensagem_id=2))
            self.assertEqual(r.status_code, 507)
            self.assertEqual(len((await cliente.get("/v1/pendencias")).json()["pendencias"]), 1)

    async def test_json_campos_tamanho_paginacao_e_isolamento(self):
        async with self.cliente() as cliente:
            url = "/v1/eventos/oferta"
            for corpo in (b"{", b'{"oferta":1,"oferta":2}', b"[]"):
                r = await cliente.post(url, content=corpo, headers={"Content-Type": "application/json"})
                self.assertEqual(r.status_code, 400)
            for evento in (dict(CONTEXTO, oferta=OFERTA, banco="data/promocoes.db"),
                           dict(CONTEXTO, oferta=dict(OFERTA, access_token="TESTE_PRIVADO"))):
                r = await cliente.post(url, json=evento)
                self.assertEqual(r.status_code, 422)
                self.assertNotIn("TESTE_PRIVADO", r.text)
            r = await cliente.post(url, content=b"x" * (self.api.MAX_CORPO + 1),
                                   headers={"Content-Type": "application/json"})
            self.assertEqual(r.status_code, 413)
            for i in (1, 2):
                await cliente.post(url, json=dict(CONTEXTO, mensagem_id=i, oferta=OFERTA))
            r = await cliente.get("/v1/pendencias?limite=1")
            self.assertEqual(r.json()["proximo_offset"], 1)
            r = await cliente.get("/v1/pendencias?limite=1&offset=1")
            self.assertIsNone(r.json()["proximo_offset"])
            self.assertEqual((await cliente.get("/v1/pendencias?limite=100")).status_code, 422)
        self.assertEqual([p.name for p in self.raiz.glob("**/*.sqlite3")], ["eventos.sqlite3"])

    async def test_falha_persistencia_e_consulta_sanitizadas(self):
        async with self.cliente() as cliente:
            classe = self.api.ReceptorOfertasPersistente
            with patch.object(classe, "_transacao", side_effect=sqlite3.OperationalError("TESTE_PRIVADO")):
                r = await cliente.post("/v1/eventos/texto", json=dict(CONTEXTO, texto=TEXTO))
                self.assertEqual((r.status_code, r.json()["persistencia"]), (503, "NAO_CONFIRMADA"))
                self.assertNotIn("TESTE_PRIVADO", r.text)
                r = await cliente.post("/v1/eventos/consultar", json=IDENTIDADE)
                self.assertEqual(r.status_code, 503)
                self.assertNotIn(CREDENCIAL, r.text)

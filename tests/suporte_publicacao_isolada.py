"""Barreira reutilizável dos testes de publicação e de seus processos filhos.

Não importa a aplicação nem cria banco. Deve ser instalada antes de qualquer
import operacional. Nenhuma credencial ou perfil de navegador é necessário.
"""
import contextlib
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import types
import importlib
import copy
from datetime import datetime, timedelta, timezone
import re
import tempfile
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

import httpx as httpx_instalado
from dotenv import parser as parser_dotenv_instalado

_SYSTEMROOT = os.environ.get("SystemRoot")


def preparar_comercial_isolado(caminho, ofertas=None):
    """Fornecedor falso de fatos completos; o validador de produção continua real.

    Somente testes em temporários podem instalá-lo. Nunca é importado pelo bot.
    Os fatos são congelados no fixture, independentes de alterações posteriores
    na fila; não há aprovação sintética configurável na aplicação.
    """
    caminho = Path(caminho).resolve()
    if not caminho.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise AssertionError("Fornecedor sintético exige caminho temporário")
    pilha = contextlib.ExitStack()
    with patch.object(sys, "path", [str(Path(__file__).resolve().parent.parent / "app"), *sys.path]):
        comercial = importlib.import_module("validacao_comercial")
    if ofertas is None:
        ofertas = []
        if caminho.is_file():
            try:
                with contextlib.closing(sqlite3.connect(caminho.as_uri() + "?mode=ro", uri=True)) as con:
                    ofertas = [dict(product_id=r[0], item_id=r[1], produto=r[2], preco=r[3]) for r in
                        con.execute("SELECT product_id,item_id,produto,preco FROM fila_publicacao")]
            except sqlite3.Error:
                pass  # Não cria/migra banco para completar um fixture incompleto.
    agora = datetime.now(timezone.utc)
    registros = {}
    for entrada in ofertas:
        product_id, item_id, preco = entrada.get("product_id"), entrada.get("item_id"), entrada.get("preco")
        if (not all(isinstance(v, str) and re.fullmatch(r"MLB[0-9]+", v) for v in (product_id, item_id))
                or type(preco) not in (int, float) or preco <= 0):
            continue
        vendedor = entrada.get("vendedor", 100)
        oferta = dict(product_id=product_id, item_id=item_id, vendedor=vendedor, preco=preco, moeda="BRL",
            nome=entrada.get("produto") or "Produto exclusivamente sintético", observado_em=agora.isoformat(),
            variacao={"id": None}, url=f"https://www.mercadolivre.com.br/p/{product_id}?wid={item_id}")
        def prova(fonte, dados):
            return dict(verificado=True, fonte=fonte, consultado_em=agora.isoformat(), dados=dados)
        provas = dict(
            item=prova("items", dict(id=item_id, catalog_product_id=product_id, seller_id=vendedor,
                price=preco, currency_id="BRL", status="active", available_quantity=5, variations=[])),
            vendedor=prova("users", dict(id=vendedor, status={"site_status": "active"},
                seller_reputation={"level_id": "5_green"})),
            historico=prova("offers", dict(observacoes=[dict(item_id=item_id, product_id=product_id,
                seller_id=vendedor, variation_id=None, currency_id="BRL", price=preco * fator,
                observado_em=(agora - timedelta(days=dias)).isoformat()) for dias, fator in ((7, 2.2), (2, 2))])))
        registros[(product_id, item_id)] = dict(oferta=oferta, evidencias=provas)
    pilha.registros = registros
    pilha.enter_context(patch.object(comercial, "obter_evidencias_confiaveis",
        side_effect=lambda product_id, item_id: copy.deepcopy(registros.get((product_id, item_id)))))
    return pilha


def preparar_oauth_isolado(pasta):
    """Adapta os fixtures de publicação ao armazenamento OAuth explícito.

    Mantém a consulta /users/me no transporte falso já definido pelo teste.
    Não simula sucesso do validador e não permite POST de renovação.
    """
    token = os.environ.get("MERCADO_LIVRE_ACCESS_TOKEN")
    if token not in {"token-ml-unitario", "token-ml-sintetico"}:
        raise AssertionError("Somente credencial fixa do fixture é permitida")
    raiz = Path(pasta).resolve()
    caminho = raiz / "oauth-publicacao.fixture"
    caminho.write_text("MERCADO_LIVRE_ACCESS_TOKEN=" + token + "\n"
        "MERCADO_LIVRE_REFRESH_TOKEN=refresh-publicacao-ficticio\n"
        "MERCADO_LIVRE_CLIENT_ID=cliente-publicacao-ficticio\n"
        "MERCADO_LIVRE_CLIENT_SECRET=segredo-publicacao-ficticio\n"
        "MERCADO_LIVRE_TOKEN_EXPIRA_EM=4102444800\n", encoding="utf-8")
    consultar = sys.modules["httpx"].get
    def responder(pedido):
        if pedido.method != "GET" or str(pedido.url) != "https://api.mercadolibre.com/users/me":
            raise AssertionError("OAuth fora da verificação sintética esperada")
        resposta = consultar(str(pedido.url), headers={"Authorization": pedido.headers["Authorization"]})
        return httpx_instalado.Response(resposta.status_code, json=resposta.json(), request=pedido)
    renovar = importlib.import_module("renovar_token")
    cofre = importlib.import_module("credenciais_oauth")
    requisitar = cofre.requisicao
    def requisicao_isolada(method, url, *, transporte=None, **kw):
        return requisitar(method, url, transporte=httpx_instalado.MockTransport(responder), **kw)
    pilha = contextlib.ExitStack()
    pilha.enter_context(patch.dict(sys.modules, {"dotenv.parser": parser_dotenv_instalado}))
    pilha.enter_context(patch.object(renovar, "ENV_PATH", caminho))
    pilha.enter_context(patch.object(cofre, "httpx", httpx_instalado))
    pilha.enter_context(patch.object(cofre, "requisicao", requisicao_isolada))
    pilha.callback(preparar_comercial_isolado(os.environ["BOT_PROMOCOES_CAMINHO_BANCO"]).close)
    return pilha


def resposta_ml_publicacao_legada(url, **kwargs):
    """Fronteira HTTP das suítes unitárias antigas; nenhum dado de produção."""
    partes = urlsplit(url)
    if (partes.hostname != "api.mercadolibre.com"
            or kwargs.get("headers", {}).get("Authorization") != "Bearer token-ml-unitario"):
        raise AssertionError("HTTP inesperado fora do fixture Mercado Livre")
    caminho = partes.path
    if caminho == "/users/me":
        dados = {"id": 100, "nickname": "conta-unitaria"}
    elif caminho == "/products/MLB123/items":
        dados = {"results": [dict(item_id=f"MLB{456+n}", seller_id=100+n,
            price=100.0+20*n, original_price=200.0, currency_id="BRL",
            official_store_id=1, shipping={"free_shipping": True}) for n in range(6)]}
    elif caminho.startswith("/items/MLB"):
        numero = int(caminho.removeprefix("/items/MLB")) - 456
        if numero not in range(6):
            raise AssertionError("Item fora do fixture unitário")
        dados = dict(id=f"MLB{456+numero}", catalog_product_id="MLB123", seller_id=100+numero,
                     price=100.0+20*numero, currency_id="BRL", status="active",
                     available_quantity=5, variations=[])
    else:
        raise AssertionError("Endpoint fora do fixture unitário")
    return types.SimpleNamespace(status_code=200, json=lambda: dados)


def instalar_barreira(pasta, *, permitir_filhos=False):
    raiz = Path(pasta).resolve()
    pilha = contextlib.ExitStack()
    ativa = [True]
    controlado = [False]
    conectar = sqlite3.connect
    criar_processo = subprocess.Popen

    def exigir_temporario(valor):
        valor = os.fsdecode(valor)
        if valor.startswith("file:"):
            valor = unquote(urlsplit(valor).path)
            if os.name == "nt" and valor.startswith("/"):
                valor = valor[1:]
        caminho = Path(valor).resolve()
        if not caminho.is_relative_to(raiz):
            raise AssertionError(f"SQLite fora do teste temporário: {caminho}")
        return caminho

    def negar(*args, **kwargs):
        raise AssertionError("Integração externa proibida no teste isolado")

    def autorizar(acao, arg1, arg2, banco, origem):
        if acao == sqlite3.SQLITE_ATTACH:
            exigir_temporario(arg1)
        return sqlite3.SQLITE_OK

    def conectar_isolado(database, *args, **kwargs):
        exigir_temporario(database)
        con = conectar(database, *args, **kwargs)
        con.set_authorizer(autorizar)
        return con

    def auditar(evento, args):
        if not ativa[0]:
            return
        if evento == "sqlite3.connect":
            exigir_temporario(args[0])
        if evento in {"open", "os.listdir", "os.scandir"} and isinstance(args[0], (str, bytes, os.PathLike)):
            caminho = Path(os.fsdecode(args[0]))
            texto = caminho.as_posix().lower()
            if (evento == "open" and (".oauth." in caminho.name.lower()
                    or caminho.name.startswith(".tmp_oauth_"))
                    and not caminho.resolve().is_relative_to(raiz)):
                raise AssertionError("Artefato OAuth fora do diretório temporário proibido")
            if (caminho.name.lower() == ".env"
                    or texto.endswith("/data/promocoes.db")
                    or "/data/edge_afiliado" in texto
                    or "/data/edge_whatsapp" in texto
                    or "microsoft/edge/user data" in texto
                    or "google/chrome/user data" in texto):
                raise AssertionError("Arquivo operacional ou sessão real proibidos no teste")
        if evento in {"socket.connect", "socket.getaddrinfo", "os.system", "os.exec", "os.spawn"}:
            negar()
        if evento == "subprocess.Popen" and not controlado[0]:
            negar()

    def processo_isolado(args, *pos, **kw):
        if (not permitir_filhos or not isinstance(args, (tuple, list))
                or len(args) < 4 or Path(args[0]).resolve() != Path(sys.executable).resolve()
                or list(args[1:3]) != ["-B", "-c"] or kw.get("shell")):
            negar()
        ambiente = dict(kw.get("env", os.environ))
        exigir_temporario(ambiente.get("BOT_PROMOCOES_CAMINHO_BANCO", ""))
        # Winsock/asyncio no Windows precisam desta variável de sistema; não
        # herdar credenciais, PATH, tokens ou o restante do ambiente real.
        if _SYSTEMROOT:
            ambiente.setdefault("SystemRoot", _SYSTEMROOT)
        ambiente.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", TEMP=str(raiz), TMP=str(raiz))
        kw["env"] = ambiente
        kw.setdefault("cwd", str(raiz))
        testes = str(Path(__file__).resolve().parent)
        bootstrap = (f"import sys; sys.path.insert(0, {testes!r}); "
                     "from suporte_publicacao_isolada import instalar_barreira, preparar_comercial_isolado; "
                     f"_barreira = instalar_barreira({str(raiz)!r}); "
                     f"_comercial = preparar_comercial_isolado({ambiente['BOT_PROMOCOES_CAMINHO_BANCO']!r})\n")
        comando = [*args[:3], bootstrap + args[3], *args[4:]]
        controlado[0] = True
        try:
            return criar_processo(comando, *pos, **kw)
        finally:
            controlado[0] = False

    sys.addaudithook(auditar)
    pilha.callback(lambda: ativa.__setitem__(0, False))
    pilha.enter_context(patch.dict(os.environ, {
        "MERCADO_LIVRE_EDGE_AFILIADO_PROFILE": str(raiz / "perfil-afiliado-falso"),
        "WHATSAPP_EDGE_PROFILE": str(raiz / "perfil-whatsapp-falso"),
    }))
    pilha.enter_context(patch("sqlite3.connect", side_effect=conectar_isolado))
    pilha.enter_context(patch("socket.create_connection", side_effect=negar))
    pilha.enter_context(patch.object(socket.socket, "connect", negar))
    pilha.enter_context(patch.object(socket.socket, "connect_ex", negar))
    pilha.enter_context(patch("webbrowser.open", side_effect=negar))
    pilha.enter_context(patch("subprocess.Popen", side_effect=processo_isolado))
    return pilha

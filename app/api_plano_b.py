"""API interna experimental, criada somente por configuração explícita."""

from hmac import compare_digest
import json
import re
import sqlite3

from persistencia_eventos import ReceptorOfertasPersistente
from persistencia_revisao import carregar_json_publico
from receptor_ofertas import MAX_EVENTOS, _CONTEXTO_EVENTO, _PLATAFORMAS, _id_externo, _resultado


MAX_CORPO = 32 * 1024
MAX_RESPOSTA = 192 * 1024
MAX_PAGINA = 10
_IDENTIDADE = ("plataforma", "fonte_id", "mensagem_id")


class _ErroApi(Exception):
    def __init__(self, status, codigo):
        self.status = status
        self.codigo = codigo


def _autorizado(cabecalhos, credencial):
    if len(cabecalhos) != 1 or len(cabecalhos[0]) > 135:
        return False
    esquema, _, valor = cabecalhos[0].partition(" ")
    return esquema.lower() == "bearer" and valor.isascii() and compare_digest(valor, credencial)


async def _ler_json(pedido, campos, *, credencial=None):
    tipo = pedido.headers.getlist("content-type")
    codificacao = pedido.headers.getlist("content-encoding")
    if (len(tipo) != 1 or not re.fullmatch(r"application/json(?: *; *charset=utf-8)?", tipo[0], re.I)
            or codificacao not in ([], ["identity"])):
        raise _ErroApi(415, "formato_corpo_nao_suportado")
    tamanhos = pedido.headers.getlist("content-length")
    tamanho = None
    if tamanhos:
        if len(tamanhos) != 1 or not re.fullmatch(r"[0-9]+", tamanhos[0]):
            raise _ErroApi(400, "tamanho_corpo_invalido")
        digitos = tamanhos[0].lstrip("0") or "0"
        if len(digitos) > len(str(MAX_CORPO)) or int(digitos) > MAX_CORPO:
            raise _ErroApi(413, "corpo_muito_grande")
        tamanho = int(digitos)
    corpo = bytearray()
    async for bloco in pedido.stream():
        if len(corpo) + len(bloco) > MAX_CORPO:
            raise _ErroApi(413, "corpo_muito_grande")
        corpo.extend(bloco)
    if tamanho is not None and tamanho != len(corpo):
        raise _ErroApi(400, "tamanho_corpo_invalido")
    try:
        dados = carregar_json_publico(bytes(corpo))
    except ValueError:
        raise _ErroApi(400, "json_invalido") from None
    if dados.keys() != campos:
        raise _ErroApi(422, "campos_evento_invalidos")
    if credencial and credencial in json.dumps(dados, ensure_ascii=False):
        raise _ErroApi(422, "dados_sensiveis_detectados")
    return dados


def _pagina(parametros):
    valores = {"offset": 0, "limite": 5}
    vistos = set()
    for chave, valor in parametros:
        if chave not in valores or chave in vistos or not re.fullmatch(r"[0-9]{1,4}", valor):
            raise _ErroApi(422, "paginacao_invalida")
        valores[chave] = int(valor)
        vistos.add(chave)
    if valores["offset"] > MAX_EVENTOS or not 1 <= valores["limite"] <= MAX_PAGINA:
        raise _ErroApi(422, "paginacao_invalida")
    return valores["offset"], valores["limite"]


def _recebimento(resultado):
    codigo = resultado["codigo"]
    if codigo == "persistencia_nao_confirmada":
        return 503, dict(resultado, persistencia="NAO_CONFIRMADA")
    if resultado.get("repetida"):
        return 200, dict(resultado, persistencia="DUPLICATA")
    if "instante" in resultado:
        return 201, dict(resultado, persistencia="CONFIRMADA")
    status = {"fonte_nao_permitida": 403, "mensagem_conflitante": 409, "limite_eventos_atingido": 507}
    return status.get(codigo, 422), dict(resultado, persistencia="NAO_GRAVADA")


def criar_api(*, diretorio, fontes_permitidas, credencial, habilitado=False, limite_eventos=MAX_EVENTOS):
    """Cria uma aplicação ASGI local a partir da configuração privada do serviço."""
    if habilitado is not True:
        raise ValueError("api_plano_b_desabilitada")
    if type(credencial) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", credencial):
        raise ValueError("credencial_interna_invalida")

    from fastapi import APIRouter, Depends, FastAPI, Request, Response
    from fastapi.concurrency import run_in_threadpool
    from starlette.requests import ClientDisconnect

    try:
        receptor = ReceptorOfertasPersistente(diretorio, fontes_permitidas, limite_eventos=limite_eventos)
    except (ValueError, OSError, sqlite3.Error):
        raise ValueError("configuracao_ou_armazenamento_invalido") from None

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    segredo = credencial.encode("ascii")

    def responder(status, dados, *, desafio=False):
        corpo = json.dumps(dados, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if segredo in corpo:
            status = 503
            corpo = b'{"codigo":"dados_sensiveis_detectados"}'
        elif len(corpo) > MAX_RESPOSTA:
            status = 503
            corpo = b'{"codigo":"limite_resposta_excedido"}'
        headers = {"Cache-Control": "no-store"}
        if desafio:
            headers["WWW-Authenticate"] = "Bearer"
        return Response(corpo, status_code=status, media_type="application/json", headers=headers)

    async def autenticar(pedido: Request):
        if not _autorizado(pedido.headers.getlist("authorization"), credencial):
            raise _ErroApi(401, "autenticacao_interna_necessaria")

    @app.exception_handler(_ErroApi)
    async def erro_api(_, erro):
        return responder(erro.status, {"codigo": erro.codigo}, desafio=erro.status == 401)

    dados = APIRouter(dependencies=[Depends(autenticar)])

    @app.get("/health")
    async def health():
        return responder(200, {"estado": "disponivel"})

    async def ler_evento(pedido, campos):
        if pedido.scope["query_string"]:
            raise _ErroApi(422, "parametros_inesperados")
        try:
            return await _ler_json(pedido, campos, credencial=credencial)
        except ClientDisconnect:
            raise _ErroApi(400, "corpo_interrompido") from None

    async def receber(pedido, campo, operacao):
        evento = await ler_evento(pedido, _CONTEXTO_EVENTO | {campo})
        try:
            resultado = await run_in_threadpool(operacao, evento)
            return responder(*_recebimento(resultado))
        except Exception:
            return responder(503, dict(_resultado("FALHA", "persistencia_nao_confirmada"),
                                       persistencia="NAO_CONFIRMADA"))

    @dados.post("/v1/eventos/texto")
    async def receber_texto(pedido: Request):
        return await receber(pedido, "texto", receptor.receber_texto)

    @dados.post("/v1/eventos/oferta")
    async def receber_oferta(pedido: Request):
        return await receber(pedido, "oferta", receptor.receber)

    @dados.post("/v1/eventos/consultar")
    async def consultar(pedido: Request):
        evento = await ler_evento(pedido, set(_IDENTIDADE))
        plataforma, fonte, mensagem = (evento[k] for k in _IDENTIDADE)
        if (type(plataforma) is not str or plataforma not in _PLATAFORMAS
                or not _id_externo(plataforma, fonte) or not _id_externo(plataforma, mensagem, mensagem=True)):
            raise _ErroApi(422, "identidade_evento_invalida")
        try:
            registro = await run_in_threadpool(receptor.consultar, plataforma, fonte, mensagem)
            if registro is not None:
                return responder(200, dict(registro, persistencia="CONFIRMADA"))
        except Exception:
            raise _ErroApi(503, "consulta_indisponivel") from None
        raise _ErroApi(404, "evento_nao_encontrado")

    @dados.get("/v1/pendencias")
    async def pendencias(pedido: Request):
        offset, limite = _pagina(pedido.query_params.multi_items())
        try:
            pagina = await run_in_threadpool(receptor.pendencias, offset=offset, limite=limite + 1)
            proximo = offset + limite if len(pagina) > limite else None
            return responder(200, {"pendencias": pagina[:limite], "proximo_offset": proximo})
        except Exception:
            raise _ErroApi(503, "consulta_indisponivel") from None

    app.include_router(dados)
    return app

"""Diagnóstico supervisionado de uma única URL bulk fixa; não coleta nem publica."""
import argparse
import getpass
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import warnings
from urllib.parse import parse_qsl, urlsplit

from perfil_coleta import (ConfiguracaoColetaInvalida, InterromperColeta, PerfilColeta,
                          ViolacaoColeta, carregar_objeto_restrito)


ITEM = "MLB6439262018"
ATRIBUTOS = "body.id,body.catalog_product_id,body.seller_id"
URL = f"https://api.mercadolibre.com/items/bulk?ids={ITEM}&attributes={ATRIBUTOS}"
PERFIL = "diagnostico_items_bulk"
_CAMPOS_ESTRUTURA = frozenset({"id", "status_code", "code", "body", "catalog_product_id",
    "seller_id", "results", "items", "data", "error", "message", "cause"})
_TIPOS_ESTRUTURA = frozenset({"objeto", "lista", "texto", "inteiro", "booleano", "nulo"})
_AUSENTE = object()
_CODIGOS = frozenset({
    "nenhuma_consulta_solicitada", "argumentos_invalidos", "token_vazio", "token_formato_rejeitado",
    "token_exige_terminal_protegido", "terminal_protegido_falhou", "interrompida_pelo_operador",
    "worker_sem_supervisor", "worker_pacote_invalido", "worker_nonce_invalido", "worker_resultado_invalido",
    "supervisor_indisponivel", "worker_comunicacao_falhou", "worker_encerramento_nao_confirmado",
    "prazo_global_excedido", "timeout", "falha_conexao", "redirecionamento_bloqueado",
    "resposta_muito_grande", "resposta_truncada", "resposta_incompativel",
    "resposta_comprimida_invalida", "codificacao_resposta_nao_suportada", "orcamento_http_excedido",
    "barreira_bulk_acionada", "bulk_falha_interna", "bulk_json_invalido", "bulk_formato_invalido",
    "bulk_identificador_invalido", "bulk_id_externo_divergente", "bulk_id_body_divergente",
    "bulk_campos_incompletos", "bulk_campos_invalidos", "bulk_identificadores_recebidos",
})


def _codigo_valido(codigo):
    return isinstance(codigo, str) and (codigo in _CODIGOS or
        re.fullmatch(r"(?:http_|bulk_item_http_)[1-5][0-9]{2}", codigo) is not None)


def _id_publico(valor):
    return isinstance(valor, str) and re.fullmatch(r"MLB[0-9]{1,29}", valor) is not None


def _resultado(motivo, *, requisicoes=0, http_status=None, status_code_item=None,
               item_id_externo=None, item_id_body=None, catalog_product_id=None, seller_id=None,
               estrutura_resposta=None):
    return dict(perfil=PERFIL, motivo=motivo, sucesso=motivo == "bulk_identificadores_recebidos",
        http_status=http_status, status_code_item=status_code_item, item_id_solicitado=ITEM,
        item_id_externo=item_id_externo, item_id_body=item_id_body, catalog_product_id=catalog_product_id,
        seller_id=seller_id, requisicoes=requisicoes, persistencia_operacional=False,
        publicacao_autorizada=False, comissao_comprovada=False, verificacao_comercial=False,
        estrutura_resposta=estrutura_resposta)


def _tipo_estrutura(valor):
    return {dict: "objeto", list: "lista", str: "texto", int: "inteiro", bool: "booleano",
            type(None): "nulo"}.get(type(valor), "ausente")


def _classificar_estrutura(raiz):
    """Somente nomes fixos e tipos; nunca valores ou nomes desconhecidos da API."""
    elemento = raiz[0] if isinstance(raiz, list) and len(raiz) == 1 else _AUSENTE
    body = elemento.get("body", _AUSENTE) if isinstance(elemento, dict) else _AUSENTE
    resumo = dict(quantidade_elementos=len(raiz) if isinstance(raiz, list) else None)
    for nivel, valor in (("raiz", raiz), ("elemento", elemento), ("body", body)):
        campos = valor if isinstance(valor, dict) else {}
        resumo[nivel + "_tipo"] = _tipo_estrutura(valor)
        resumo[nivel + "_campos"] = {k: _tipo_estrutura(campos[k]) for k in sorted(campos)
                                    if k in _CAMPOS_ESTRUTURA}
        resumo[nivel + "_outros_campos"] = bool(set(campos) - _CAMPOS_ESTRUTURA)
    return resumo


def _validar_estrutura(estrutura):
    if estrutura is None: return True  # Sem corpo JSON reconhecido, nenhuma inferência.
    if not isinstance(estrutura, dict) or set(estrutura) != set(_classificar_estrutura(None)):
        return False
    quantidade = estrutura["quantidade_elementos"]
    if quantidade is not None and (type(quantidade) is not int or not 0 <= quantidade <= 128):
        return False
    for nivel in ("raiz", "elemento", "body"):
        tipo, campos = estrutura[nivel + "_tipo"], estrutura[nivel + "_campos"]
        if not isinstance(tipo, str) or tipo not in _TIPOS_ESTRUTURA | {"ausente"}: return False
        if type(estrutura[nivel + "_outros_campos"]) is not bool or not isinstance(campos, dict): return False
        if any(k not in _CAMPOS_ESTRUTURA or not isinstance(v, str) or v not in _TIPOS_ESTRUTURA
               for k, v in campos.items()): return False
    return True


def _sem_token(valor, token):
    if isinstance(valor, str) and isinstance(token, str) and token:
        return valor.replace(token, "[REMOVIDO]")
    if isinstance(valor, dict): return {k: _sem_token(v, token) for k, v in valor.items()}
    return valor


class _PerfilBulk(PerfilColeta):
    """Barreiras herdadas, orçamento menor e nenhuma mudança no coletor."""
    MAX_REQUISICOES = 1

    def __init__(self, token, **kw):
        super().__init__("diagnostico bulk", token, **kw)

    def _validar_url(self, method, url):
        if method != "GET": self.vetar("metodo_http_bloqueado")
        p = urlsplit(str(url))
        if (p.scheme != "https" or p.netloc != "api.mercadolibre.com" or p.path != "/items/bulk"
                or p.fragment or parse_qsl(p.query, keep_blank_values=True) != [("ids", ITEM), ("attributes", ATRIBUTOS)]):
            self.vetar("endpoint_http_bloqueado")


def _interpretar_bulk(conteudo):
    # Reutiliza limites de árvore, duplicatas e UTF-8 do parser existente.
    # O invólucro local permite validar uma lista sem afrouxar aquele parser.
    objeto = carregar_objeto_restrito(b'{"bulk":' + conteudo + b'}', 65536 + 9)
    if objeto is None: return _resultado("bulk_json_invalido", requisicoes=1, http_status=200)
    lista = objeto["bulk"]
    estrutura = _classificar_estrutura(lista)
    def responder(motivo, **kw):
        return _resultado(motivo, requisicoes=1, http_status=200, estrutura_resposta=estrutura, **kw)
    if not isinstance(lista, list) or len(lista) != 1 or not isinstance(lista[0], dict):
        return responder("bulk_formato_invalido")
    elemento = lista[0]
    # Preserva um código individual explicitamente recebido, mesmo que o
    # envelope seja rejeitado. Não o confunde com autorização do anúncio.
    status = elemento.get("status_code")
    status_conhecido = status if type(status) is int and 100 <= status <= 599 else None
    if set(elemento) != {"id", "status_code", "body"}:
        return responder("bulk_formato_invalido", status_code_item=status_conhecido)
    status, identificador = elemento["status_code"], elemento["id"]
    if type(status) is not int or not 100 <= status <= 599:
        return responder("bulk_formato_invalido")
    if not _id_publico(identificador): return responder("bulk_identificador_invalido", status_code_item=status)
    campos = dict(status_code_item=status, item_id_externo=identificador)
    if identificador != ITEM: return responder("bulk_id_externo_divergente", **campos)
    if status != 200: return responder(f"bulk_item_http_{status}", **campos)
    body = elemento["body"]
    if not isinstance(body, dict): return responder("bulk_formato_invalido", **campos)
    esperados = {"id", "catalog_product_id", "seller_id"}
    if set(body) - esperados: return responder("bulk_campos_invalidos", **campos)
    if not esperados.issubset(body) or any(body[k] is None for k in esperados):
        return responder("bulk_campos_incompletos", **campos)
    if (not _id_publico(body["id"]) or not _id_publico(body["catalog_product_id"])
            or type(body["seller_id"]) is not int or not 0 < body["seller_id"] < 2**63):
        return responder("bulk_campos_invalidos", **campos)
    campos["item_id_body"] = body["id"]
    if body["id"] != ITEM: return responder("bulk_id_body_divergente", **campos)
    return responder("bulk_identificadores_recebidos", **campos,
        catalog_product_id=body["catalog_product_id"], seller_id=body["seller_id"])


def executar_diagnostico(token, *, transporte=None, relogio=time.monotonic):
    """Injeção de transporte só para testes. Rede real deve usar a CLI supervisionada."""
    perfil = None
    nivel_logging = logging.root.manager.disable
    logging.disable(max(nivel_logging, logging.CRITICAL))
    try:
        perfil = _PerfilBulk(token, transporte=transporte, relogio=relogio)
        with perfil:
            resposta = perfil.request("GET", URL)
            resultado = _interpretar_bulk(resposta.content)
            perfil.restante()
    except ConfiguracaoColetaInvalida as erro:
        resultado = _resultado(erro.codigo)
    except (InterromperColeta, ViolacaoColeta) as erro:
        motivo = perfil.motivo if perfil is not None else "barreira_bulk_acionada"
        if isinstance(erro, ViolacaoColeta) or not _codigo_valido(motivo): motivo = "barreira_bulk_acionada"
        resultado = _resultado(motivo, requisicoes=perfil.requisicoes if perfil is not None else 0,
                              http_status=perfil.http_status if perfil is not None else None)
    except KeyboardInterrupt:
        resultado = _resultado("interrompida_pelo_operador", requisicoes=perfil.requisicoes if perfil else 0)
    except Exception:
        resultado = _resultado("bulk_falha_interna", requisicoes=perfil.requisicoes if perfil else 0,
                              http_status=perfil.http_status if perfil else None)
    finally:
        logging.disable(nivel_logging)
    return _sem_token(resultado, token)


def _validar_resultado(resultado):
    if not isinstance(resultado, dict) or set(resultado) != set(_resultado("bulk_falha_interna")):
        return False
    if (resultado["perfil"] != PERFIL or not _codigo_valido(resultado["motivo"])
            or type(resultado["sucesso"]) is not bool or resultado["item_id_solicitado"] != ITEM
            or type(resultado["requisicoes"]) is not int or resultado["requisicoes"] not in (0, 1)):
        return False
    if not _validar_estrutura(resultado["estrutura_resposta"]): return False
    for campo in ("persistencia_operacional", "publicacao_autorizada", "comissao_comprovada", "verificacao_comercial"):
        if resultado[campo] is not False: return False
    for campo in ("http_status", "status_code_item"):
        v = resultado[campo]
        if v is not None and (type(v) is not int or not 100 <= v <= 599): return False
    for campo in ("item_id_externo", "item_id_body", "catalog_product_id"):
        if resultado[campo] is not None and not _id_publico(resultado[campo]): return False
    vendedor = resultado["seller_id"]
    if vendedor is not None and (type(vendedor) is not int or not 0 < vendedor < 2**63): return False
    if resultado["http_status"] is not None and resultado["requisicoes"] != 1: return False
    if resultado["sucesso"] != (resultado["motivo"] == "bulk_identificadores_recebidos"): return False
    return not resultado["sucesso"] or (resultado["http_status"] == resultado["status_code_item"] == 200
        and resultado["requisicoes"] == 1 and resultado["item_id_externo"] == resultado["item_id_body"] == ITEM
        and _id_publico(resultado["catalog_product_id"]) and vendedor is not None)


def _supervisionar_bulk(token, *, criar_processo=None):
    # Um único worker, token somente no pipe anônimo, sem retries ou coleta.
    fim = time.monotonic() + 60
    try:
        nonce = secrets.token_hex(32)
        ambiente = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
        ambiente.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHON_DOTENV_DISABLED="1", BOT_BULK_NONCE=nonce)
        comando = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()), "--diagnostico-bulk", "--worker-isolado"]
        opcoes = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                      text=True, encoding="utf-8", env=ambiente, shell=False)
        if os.name == "nt": opcoes["creationflags"] = subprocess.CREATE_NO_WINDOW
        processo = (criar_processo or subprocess.Popen)(comando, **opcoes)
    except KeyboardInterrupt:
        return _resultado("interrompida_pelo_operador", requisicoes=None)
    except Exception:
        return _resultado("supervisor_indisponivel", requisicoes=None)
    try:
        saida, _ = processo.communicate(json.dumps(dict(nonce=nonce, token=token)), timeout=max(0.001, fim - time.monotonic()))
    except (Exception, KeyboardInterrupt) as erro:
        from homologar_coleta import _encerrar_worker
        encerrado = _encerrar_worker(processo)
        motivo = ("prazo_global_excedido" if isinstance(erro, subprocess.TimeoutExpired) else
                  "interrompida_pelo_operador" if isinstance(erro, KeyboardInterrupt) else "worker_comunicacao_falhou")
        return _resultado(motivo if encerrado else "worker_encerramento_nao_confirmado", requisicoes=None)
    objeto = carregar_objeto_restrito(saida, 16384)
    if (processo.returncode not in (0, 2) or not _validar_resultado(objeto)
            or objeto["sucesso"] != (processo.returncode == 0) or token in json.dumps(objeto)):
        return _resultado("worker_resultado_invalido", requisicoes=None)
    return objeto


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("argumentos_invalidos")  # Não ecoar argv com possíveis segredos.


def main(argv=None):
    token = None
    parser = _Parser(prog="diagnosticar_items_bulk", description=__doc__, allow_abbrev=False)
    parser.add_argument("--diagnostico-bulk", action="store_true")
    parser.add_argument("--worker-isolado", action="store_true", help=argparse.SUPPRESS)
    try:
        args = parser.parse_args(argv)
    except ValueError:
        print(json.dumps(_resultado("argumentos_invalidos")))
        return 2
    if not args.diagnostico_bulk:
        print(json.dumps(_resultado("nenhuma_consulta_solicitada")))
        return 0
    if args.worker_isolado:
        nonce = os.environ.pop("BOT_BULK_NONCE", "")
        if not nonce or sys.stdin.isatty():
            resultado = _resultado("worker_sem_supervisor")
        elif not re.fullmatch(r"[0-9a-f]{64}", nonce):
            resultado = _resultado("worker_nonce_invalido")
        else:
            try:
                pacote = carregar_objeto_restrito(sys.stdin.read(16385), 16384)
                if pacote is None or set(pacote) != {"nonce", "token"}:
                    resultado = _resultado("worker_pacote_invalido")
                elif not isinstance(pacote["nonce"], str) or not pacote["nonce"].isascii() or not hmac.compare_digest(pacote["nonce"], nonce):
                    resultado = _resultado("worker_nonce_invalido")
                else:
                    token = pacote["token"]
                    resultado = executar_diagnostico(token)
            except Exception:
                resultado = _resultado("worker_pacote_invalido")
    elif not sys.stdin.isatty():
        resultado = _resultado("token_exige_terminal_protegido")
    else:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass("Access Token temporário do Mercado Livre (entrada oculta; não será salvo): ")
            _PerfilBulk(token)  # Validação antes de criar o único worker.
        except ConfiguracaoColetaInvalida as erro:
            resultado = _resultado(erro.codigo)
        except KeyboardInterrupt:
            resultado = _resultado("interrompida_pelo_operador")
        except Exception:
            resultado = _resultado("terminal_protegido_falhou")
        else:
            resultado = _supervisionar_bulk(token)
    print(json.dumps(_sem_token(resultado, token), ensure_ascii=True, allow_nan=False))
    return 0 if resultado["sucesso"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

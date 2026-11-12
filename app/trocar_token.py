"""Troca PKCE existente, com a mesma persistência e lock usados na renovação."""
import re
import secrets
import time
from urllib.parse import parse_qs, parse_qsl, urlsplit

from credenciais_oauth import (ENV_PATH, PREFIXO, ArmazenamentoOAuth, ErroOAuth,
    conferir_estado, digest, trocar_bloqueado, validar_cliente)


def extrair_codigo_autorizacao(redirect_recebido, state_esperado):
    try:
        if not isinstance(redirect_recebido, str) or len(redirect_recebido) > 16384:
            return False, "retorno_oauth_invalido"
        retorno = urlsplit(redirect_recebido)
        # Preservar vazios para não ocultar code/state duplicados.
        params = parse_qs(retorno.query, keep_blank_values=True, max_num_fields=128)
        if retorno.fragment or len(params.get("code", [])) != 1: return False, "codigo_oauth_ausente"
        if not isinstance(state_esperado, str) or not state_esperado or not state_esperado.isascii():
            return False, "state_oauth_invalido"
        if len(params.get("state", [])) != 1: return False, "state_oauth_invalido"
        recebido = params["state"][0]
        if not recebido.isascii() or not secrets.compare_digest(recebido, state_esperado):
            return False, "state_oauth_invalido"
        codigo = params["code"][0]
        if not re.fullmatch(r"[A-Za-z0-9._~-]{1,8192}", codigo): return False, "codigo_oauth_invalido"
        return True, codigo
    except Exception:
        return False, "retorno_oauth_invalido"


def _componentes_redirect(valor):
    if (not isinstance(valor, str) or len(valor) > 16384
            or any(ord(c) <= 32 or ord(c) == 127 for c in valor)
            or "\\" in valor or "#" in valor):
        raise ValueError()
    uri = urlsplit(valor)
    if (uri.scheme not in {"https", "http"} or not uri.hostname
            or uri.username is not None or uri.password is not None or uri.netloc.endswith(":")):
        raise ValueError()
    porta = uri.port  # Também rejeita portas inválidas ou fora do intervalo.
    origem = (uri.scheme, uri.hostname, porta if porta is not None else {"https": 443, "http": 80}[uri.scheme])
    return uri, origem


def _redirect_compativel(recebido, configurado):
    try:
        retorno, origem = _componentes_redirect(recebido)
        esperado, origem_esperada = _componentes_redirect(configurado)
        fixos = parse_qsl(esperado.query, keep_blank_values=True, errors="strict", max_num_fields=128)
        if any(chave in {"code", "state"} for chave, _ in fixos):
            return False
        parametros = parse_qsl(retorno.query, keep_blank_values=True, errors="strict", max_num_fields=128)
        fixos_recebidos = [(chave, valor) for chave, valor in parametros if chave not in {"code", "state"}]
        # Raiz vazia equivale a '/'; outros caminhos, barras finais e percent-
        # encoding permanecem exatos. urlsplit não descarta segmentos ';...'.
        return (origem == origem_esperada and (retorno.path or "/") == (esperado.path or "/")
                and fixos_recebidos == fixos)
    except (TypeError, ValueError):
        return False


def trocar_token(redirect_recebido, code_verifier, state_esperado=None, *, caminho_config=None,
                 transporte=None, agora=time.time, espera_bloqueio=5, limite_segundos=30,
                 configuracao_esperada=None):
    sucesso, codigo = extrair_codigo_autorizacao(redirect_recebido, state_esperado)
    if not sucesso: return False, codigo
    if not isinstance(code_verifier, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", code_verifier):
        return False, "pkce_verifier_invalido"
    try:
        arquivo = ArmazenamentoOAuth(ENV_PATH if caminho_config is None else caminho_config)
        fim = time.monotonic() + limite_segundos
        with arquivo.bloquear(espera_bloqueio):
            snapshot, estado = arquivo.ler(), arquivo.ler_estado()
            if configuracao_esperada and digest(snapshot.bruto) != configuracao_esperada:
                raise ErroOAuth("estado_local_desatualizado")
            conferir_estado(arquivo, snapshot, estado, autorizacao=True)
            validar_cliente(snapshot)
            redirect = snapshot.valores.get(PREFIXO + "REDIRECT_URI")
            if not _redirect_compativel(redirect_recebido, redirect):
                return False, "redirect_oauth_invalido"
            dados = dict(grant_type="authorization_code", client_id=snapshot.valores[PREFIXO + "CLIENT_ID"],
                client_secret=snapshot.valores[PREFIXO + "CLIENT_SECRET"], code=codigo,
                redirect_uri=redirect, code_verifier=code_verifier)
            return trocar_bloqueado(arquivo, snapshot, estado, dados, tipo="autorizacao",
                transporte=transporte, agora=agora, fim=fim)
    except ErroOAuth as erro: return False, erro.codigo
    except Exception: return False, "falha_interna_oauth"


def executar():
    from oauth_mercadolivre import executar as executar_oauth
    return executar_oauth()


if __name__ == "__main__":
    raise SystemExit(executar())

import os
import secrets
from urllib.parse import parse_qs, urlparse

import httpx
from dotenv import load_dotenv, set_key


URL_TOKEN = "https://api.mercadolibre.com/oauth/token"


def extrair_codigo_autorizacao(redirect_recebido, state_esperado):
    """Extrai o código e confirma que o retorno pertence à autorização iniciada."""
    params = parse_qs(urlparse(redirect_recebido or "").query)
    code = params.get("code", [None])[0]
    state_recebido = params.get("state", [None])[0]

    if not code:
        return False, "Não encontrei o parâmetro code na URL de retorno."

    if not state_esperado:
        return False, "State esperado não foi informado para validar o retorno OAuth."

    if not state_recebido:
        return False, "Não encontrei o parâmetro state na URL de retorno."

    if not secrets.compare_digest(
        str(state_recebido),
        str(state_esperado),
    ):
        return False, "O state recebido não corresponde à autorização iniciada."

    return True, code


def trocar_token(redirect_recebido, code_verifier, state_esperado=None):
    """Troca o código OAuth por tokens após validar state e PKCE em memória."""
    sucesso, codigo_ou_mensagem = extrair_codigo_autorizacao(
        redirect_recebido,
        state_esperado,
    )

    if not sucesso:
        return False, codigo_ou_mensagem

    if not str(code_verifier or "").strip():
        return False, "Code verifier não informado."

    load_dotenv()

    client_id = os.getenv("MERCADO_LIVRE_CLIENT_ID")
    client_secret = os.getenv("MERCADO_LIVRE_CLIENT_SECRET")
    redirect_uri = os.getenv("MERCADO_LIVRE_REDIRECT_URI")

    if not client_id or not client_secret or not redirect_uri:
        return False, "Configuração OAuth do Mercado Livre incompleta."

    dados = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "client_secret": client_secret,
        "code": codigo_ou_mensagem,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }

    try:
        resposta = httpx.post(URL_TOKEN, data=dados, timeout=20)
    except httpx.TimeoutException:
        return False, "Timeout ao trocar o código OAuth."
    except httpx.RequestError as erro:
        return False, f"Erro de conexão ao trocar o código OAuth: {erro}"

    try:
        tokens = resposta.json()
    except ValueError:
        return False, "A API retornou JSON inválido ao trocar o código OAuth."

    if not isinstance(tokens, dict):
        return False, "A API retornou JSON inválido ao trocar o código OAuth."

    if resposta.status_code != 200:
        motivo = (
            tokens.get("error_description")
            or tokens.get("error")
            or f"HTTP {resposta.status_code}"
        )
        return False, f"Falha ao trocar o código OAuth: {motivo}"

    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    expires_in = tokens.get("expires_in")

    if not access_token:
        return False, "A API não retornou Access Token."

    set_key(".env", "MERCADO_LIVRE_ACCESS_TOKEN", access_token)

    if refresh_token:
        set_key(".env", "MERCADO_LIVRE_REFRESH_TOKEN", refresh_token)

    return (
        True,
        "Autenticação concluída. "
        f"Validade informada: {expires_in} segundos.",
    )


def executar():
    """Mantém a entrada legada no fluxo OAuth seguro de processo único."""
    from oauth_mercadolivre import executar as executar_oauth

    return executar_oauth()


if __name__ == "__main__":
    raise SystemExit(executar())

import base64
import getpass
import hashlib
import os
import secrets
import webbrowser
from urllib.parse import urlencode

from dotenv import load_dotenv

from trocar_token import trocar_token


def gerar_pkce():
    code_verifier = secrets.token_urlsafe(64)

    hash_verifier = hashlib.sha256(
        code_verifier.encode("utf-8")
    ).digest()

    code_challenge = (
        base64.urlsafe_b64encode(hash_verifier)
        .decode("utf-8")
        .rstrip("=")
    )

    return code_verifier, code_challenge


def criar_autorizacao(
    client_id=None,
    redirect_uri=None,
    abrir_navegador=None,
):
    """Inicia OAuth e mantém os dados PKCE apenas no retorno em memória."""
    load_dotenv()

    client_id = client_id or os.getenv("MERCADO_LIVRE_CLIENT_ID")
    redirect_uri = redirect_uri or os.getenv("MERCADO_LIVRE_REDIRECT_URI")

    if not client_id or not redirect_uri:
        print("ERRO: Client ID ou Redirect URI não encontrados no .env")
        return None

    code_verifier, code_challenge = gerar_pkce()
    state = secrets.token_urlsafe(24)

    parametros = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    url = (
        "https://auth.mercadolivre.com.br/authorization?"
        + urlencode(parametros)
    )

    print("\n================================")
    print("MERCADO LIVRE - AUTORIZAÇÃO")
    print("================================")
    print("\nDados PKCE foram gerados e permanecerão somente em memória.")
    print("Abrindo Mercado Livre no navegador...\n")

    abrir_navegador = abrir_navegador or webbrowser.open

    try:
        resultado = abrir_navegador(url)
    except Exception:
        print("ERRO: Não foi possível abrir o navegador para a autorização.")
        return None

    if resultado is False:
        print("ERRO: O navegador não aceitou a autorização OAuth.")
        return None

    return {
        "code_verifier": code_verifier,
        "code_challenge": code_challenge,
        "state": state,
        "authorization_url": url,
    }


def executar(
    entrada_segura=None,
    abrir_navegador=None,
    trocar_token_fn=trocar_token,
):
    """Conclui OAuth no mesmo processo que criou o verifier PKCE."""
    autorizacao = criar_autorizacao(abrir_navegador=abrir_navegador)

    if not autorizacao:
        return 1

    entrada_segura = entrada_segura or getpass.getpass
    redirect_recebido = entrada_segura(
        "Cole a URL completa de retorno OAuth (entrada oculta): "
    ).strip()

    sucesso, mensagem = trocar_token_fn(
        redirect_recebido,
        autorizacao["code_verifier"],
        autorizacao["state"],
    )

    print(mensagem)
    return 0 if sucesso else 1


if __name__ == "__main__":
    raise SystemExit(executar())

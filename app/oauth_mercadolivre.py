import os 
import secrets
import hashlib
import base64
import webbrowser
from urllib.parse import urlencode

from dotenv import load_dotenv 

load_dotenv()

CLIENT_ID = os.getenv("MERCADO_LIVRE_CLIENT_ID")
REDIRECT_URI = os.getenv("MERCADO_LIVRE_REDIRECT_URI")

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

def criar_autorizacao():
    if not CLIENT_ID or not REDIRECT_URI:
        print("ERRO: Client ID ou Redirect URI não encontrados no .env")
        return

    code_verifier, code_challenge = gerar_pkce()
    state = secrets.token_urlsafe(24)

    parametros = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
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

    print("\n CODE_VERIFIER:")
    print(code_verifier)

    print("\nSTATE:")
    print(state)

    print("\nNão feche este terminal.")
    print("Abrindo Mercado Livre no navegador...\n")

    webbrowser.open(url)

if __name__ == "__main__":
    criar_autorizacao()
    
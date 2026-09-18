import os 
import httpx 
from urllib.parse import urlparse, parse_qs
from dotenv import load_dotenv, set_key 

load_dotenv()

CLIENT_ID = os.getenv("MERCADO_LIVRE_CLIENT_ID")
CLIENT_SECRET = os.getenv("MERCADO_LIVRE_CLIENT_SECRET")
REDIRECT_URI = os.getenv("MERCADO_LIVRE_REDIRECT_URI")

print("\n=== TROCA DO CÓDIGO PELO TOKEN ===\n")

redirect_recebido = input (
    "cole aqui a url completa que apareceu no firebase: "
).strip()

code_verifier = input(
    "cole aqui o code_verifier que apareceu no terminal da ultima execução: "
).strip()

# extrai o code e o state da url
params = parse_qs(urlparse(redirect_recebido).query)

code = params.get("code", [None])[0]
state = params.get ("state", [None])[0]

if not code: 
    print("\nERRO: Não encontrei 'code' na URL.")
    raise SystemExit

print("Code encontrado: SIM")
print("State encontrado:", bool(state))

dados = {
    "grant_type": "authorization_code",
    "client_id": CLIENT_ID,
    "client_secret": CLIENT_SECRET,
    "code": code,
    "redirect_uri": REDIRECT_URI,
    "code_verifier": code_verifier,
}

resposta = httpx.post(
    "https://api.mercadolibre.com/oauth/token",
    data=dados,
    timeout=20
)

print("\nStatus:", resposta.status_code)

if resposta.status_code != 200:
    print("Erro ao gerir token:")
    print(resposta.text)
    raise SystemExit

tokens = resposta.json()

access_token = tokens.get("access_token")
refresh_token = tokens.get("refresh_token")
expires_in = tokens.get("expires_in")

if not access_token:
    print("ERRO: Access Token não veio na resposta.")
    raise SystemExit

# Salva os tokens diretamente no .env sem exibir

set_key(".env", "MERCADO_LIVRE_ACCESS_TOKEN", access_token)

if refresh_token:
    set_key(".env", "MERCADO_LIVRE_REFRESH_TOKEN", refresh_token)


print("\n Autenticação concluída")
print("Access Token recebido:", bool(access_token))
print("Refresh Token recebido:", bool(refresh_token))
print("Expira em:", expires_in, "segundos")
print("\nTokens salvos com segurança no arquivo .env.")
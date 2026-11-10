import os 
import httpx

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")

def testar_autenticacao():
    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    try:
        resposta = httpx.get(
            f"{BASE_URL}/users/me",
            headers=headers,
            timeout=20
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao validar autenticação.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao validar autenticação:", erro)
        return False

    print("Status:", resposta.status_code)

    if resposta.status_code == 200:
        dados = resposta.json()

        print("Mercado Livre conectado!:")
        print("ID da conta:", dados.get("id"))
        print("Nickname:", dados.get("nickname"))
        return True

    else:
        print("Erro:")
        print(resposta.text[:500])
        return False


def testar_api(): 
    url = f"{BASE_URL}/sites/MLB"

    headers = {
            "Authorization": f"Bearer {ACCESS_TOKEN}"
        }
    
    try:
        resposta = httpx.get(
            url,
            headers=headers,
            timeout=10
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao consultar o site MLB.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao consultar o site MLB:", erro)
        return False
    print("Status:", resposta.status_code)
    print(resposta.text)

    if resposta.status_code == 200:
        dados = resposta.json()
        print("Site:", dados.get("name"))
        print("ID:", dados.get("id"))
        return True
    else:
        print("error ao consultar api" )
        print(resposta.text[:500])
        return False

if __name__ == "__main__":
    raise SystemExit(0 if testar_autenticacao() else 1)

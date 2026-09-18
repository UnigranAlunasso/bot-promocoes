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

    resposta = httpx.get(
        f"{BASE_URL}/users/me",
        headers=headers,
        timeout=20
    )

    print("Status:", resposta.status_code)

    if resposta.status_code == 200:
        dados = resposta.json()

        print("Mercado Livre conectado!:")
        print("ID da conta:", dados.get(id))
        print("Nickname:", dados.get("nickname"))

    else:
        print("Erro:")
        print(resposta.text) 


def testar_api(): 
    url = f"{BASE_URL}/sites/MLB"

    headers = {
            "Authorization": f"Bearer {ACCESS_TOKEN}"
        }
    
    resposta = httpx.get (
            f"{BASE_URL}/sites/MBL",
            headers=headers,
            timeout=10
        )
    print("Status:", resposta.status_code)
    print(resposta.text)

    resposta = httpx.get(url, timeout=10)
    print ("Status:", resposta.status_code) 
    if resposta.status_code == 200:
        dados = resposta.json()
        print("Site:", dados.get("name"))
        print("ID:", dados.get("id"))
    else:
        print("error ao consultar api" )
        print(resposta.text)

if __name__ == "__main__":
    testar_autenticacao()
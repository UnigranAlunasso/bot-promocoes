import os 
import httpx 

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")

def buscar_produtos(termo):
    if not ACCESS_TOKEN:
        print("❌ MERCADO_LIVRE_ACCESS_TOKEN não encontrado.")
        return False

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }
    
    params = {
        "site_id": "MLB",
        "status": "active",
        "q": termo,
        "limit": 5
    }

    try:
        resposta = httpx.get(
            f"{BASE_URL}/products/search",
            headers=headers,
            params=params,
            timeout=20
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao buscar produtos.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao buscar produtos:", erro)
        return False
    

    print ("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return False

    dados = resposta.json()

    print("Quantidade encontrada:", len(dados.get("results", [])))
    return True

if __name__ == "__main__":
    raise SystemExit(0 if buscar_produtos("SSD 1TB") else 1)

import os 
import httpx 

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERACADO_LIVRE_ACCESS_TOKEN")

def buscar_produtos(termo):
    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }
    
    params = {
        "site_id": "MLB",
        "status": "active",
        "q": termo,
        "limit": 5
    }

    resposta = httpx.get(
        f"{BASE_URL}/products/search",
        headers=headers,
        params=params,
        timeout=20
    )
    

    print ("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return

    dados = resposta.json()

    print("Quantidade encontrada:", len(dados.get("results", [])))

if __name__ == "__main__":
    buscar_produtos("SSD 1TB")
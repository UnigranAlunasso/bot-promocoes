import os
import httpx

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")


def testar_preco(item_id):
    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    resposta = httpx.get(
        f"{BASE_URL}/items/{item_id}/prices",
        headers=headers,
        timeout=20
    )

    print("Status preços:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return

    dados = resposta.json()

    print("\nRESPOSTA DE PREÇOS\n")
    print(dados)

    precos = dados.get("prices") or dados.get("price") or []

    print("\nPREÇOS ENCONTRADOS\n")

    for preco in precos:
        print("----------------------------")
        print("Tipo:", preco.get("type"))
        print("Preço:", preco.get("amount"))
        print("Preço regular:", preco.get("regular_amount"))
        print("Moeda:", preco.get("currency_id"))


if __name__ == "__main__":
    testar_preco("MLB4322299337")
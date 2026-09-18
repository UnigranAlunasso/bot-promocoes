import os
import httpx

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")


def buscar_mais_vendidos(category_id):
    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    resposta = httpx.get(
        f"{BASE_URL}/highlights/MLB/category/{category_id}",
        headers=headers,
        timeout=20
    )

    print("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return

    dados = resposta.json()

    produtos = dados.get("content", [])

    print("\nMAIS VENDIDOS DA CATEGORIA\n")

    print("Quantidade encontrada:", len(produtos))

    for produto in produtos:
        print(
            "Posição:", produto.get("position"),
            "| ID:", produto.get("id"),
            "| Tipo:", produto.get("type")
        )


if __name__ == "__main__":
    buscar_mais_vendidos("MLB11172")
import os
import httpx

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")


def buscar_mais_vendidos(category_id):
    if not ACCESS_TOKEN:
        print("❌ MERCADO_LIVRE_ACCESS_TOKEN não encontrado.")
        return False

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    try:
        resposta = httpx.get(
            f"{BASE_URL}/highlights/MLB/category/{category_id}",
            headers=headers,
            timeout=20
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao consultar mais vendidos.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao consultar mais vendidos:", erro)
        return False

    print("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return False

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

    return True


if __name__ == "__main__":
    raise SystemExit(0 if buscar_mais_vendidos("MLB11172") else 1)

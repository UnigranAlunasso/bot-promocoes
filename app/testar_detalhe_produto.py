import os
import httpx

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")


def buscar_detalhe_produto(product_id):
    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    resposta = httpx.get(
        f"{BASE_URL}/products/{product_id}",
        headers=headers,
        timeout=20
    )

    print("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return

    produto = resposta.json()

    print("\nDETALHES DO PRODUTO\n")

    print("ID:", produto.get("id"))
    print("Nome:", produto.get("name"))
    print("Status:", produto.get("status"))
    print("Domínio:", produto.get("domain_id"))
    print("Link:", produto.get("permalink"))

    vencedor = produto.get("buy_box_winner")

    if vencedor:
        print("\nOFERTA VENCEDORA")
        print("Item ID:", vencedor.get("item_id"))
        print("Preço:", vencedor.get("price"))
        print("Moeda:", vencedor.get("currency_id"))
        print("Vendedor:", vencedor.get("seller_id"))
    else:
        print("\nNenhuma oferta vencedora encontrada.")


if __name__ == "__main__":
    buscar_detalhe_produto("MLB57081243")
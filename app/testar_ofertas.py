import os
import httpx

from dotenv import load_dotenv
from banco import salvar_oferta

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")


def buscar_ofertas(product_id):
    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    resposta = httpx.get(
        f"{BASE_URL}/products/{product_id}/items",
        headers=headers,
        timeout=20
    )

    print("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return

    dados = resposta.json()

    ofertas = dados.get("results", [])

    if not ofertas:
        print("Nenhuma oferta encontrada.")
        return

    print("\nCAMPOS DISPONÍVEIS NA PRIMEIRA OFERTA:")
    print(ofertas[0].keys())

    print("\nOFERTAS DO PRODUTO\n")
    print("Quantidade encontrada:", len(ofertas))

    for numero, oferta in enumerate(ofertas[:10], start=1):

        shipping = oferta.get("shipping") or {}

        preco = oferta.get("price")
        preco_original = oferta.get("original_price")

        desconto_percentual = None

        if preco_original and preco and preco_original > preco:
            desconto_percentual = (
                (preco_original - preco) / preco_original
            ) * 100

        salvar_oferta(
            product_id,
            oferta.get("item_id"),
            oferta.get("seller_id"),
            preco,
            preco_original,
            desconto_percentual,
            oferta.get("currency_id"),
            oferta.get("official_store_id"),
            1 if shipping.get("free_shipping") else 0
        )

        print("\n----------------------------")
        print("Oferta:", numero)
        print("Item ID:", oferta.get("item_id"))
        print("Preço:", preco)
        print("Preço original:", preco_original)

        if desconto_percentual is not None:
            print(
                "Desconto:",
                round(desconto_percentual, 2),
                "%"
            )
        else:
            print("Desconto: não informado")

        print("Moeda:", oferta.get("currency_id"))
        print("Vendedor:", oferta.get("seller_id"))
        print("Condição:", oferta.get("condition"))
        print("Loja oficial:", oferta.get("official_store_id"))
        print("Deal IDs:", oferta.get("deal_ids"))
        print("Frete grátis:", shipping.get("free_shipping"))


if __name__ == "__main__":
    buscar_ofertas("MLB57081243")
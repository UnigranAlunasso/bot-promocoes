import argparse
import os
import tempfile
from pathlib import Path

import httpx

import banco
from dotenv import load_dotenv


load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")


def buscar_ofertas(product_id, salvar_oferta_fn=None):
    if not ACCESS_TOKEN:
        print("❌ MERCADO_LIVRE_ACCESS_TOKEN não encontrado.")
        return False

    if salvar_oferta_fn is None:
        print("❌ Persistência não configurada. Use executar().")
        return False

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    try:
        resposta = httpx.get(
            f"{BASE_URL}/products/{product_id}/items",
            headers=headers,
            timeout=20
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao consultar ofertas.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao consultar ofertas:", erro)
        return False

    print("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text[:500])
        return False

    try:
        dados = resposta.json()
    except ValueError:
        print("❌ A API retornou uma resposta inválida.")
        return False

    ofertas = dados.get("results", [])

    if not ofertas:
        print("Nenhuma oferta encontrada.")
        return False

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

        salvar_oferta_fn(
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
            print("Desconto:", round(desconto_percentual, 2), "%")
        else:
            print("Desconto: não informado")

        print("Moeda:", oferta.get("currency_id"))
        print("Vendedor:", oferta.get("seller_id"))
        print("Condição:", oferta.get("condition"))
        print("Loja oficial:", oferta.get("official_store_id"))
        print("Deal IDs:", oferta.get("deal_ids"))
        print("Frete grátis:", shipping.get("free_shipping"))

    return True


def executar(product_id="MLB57081243", banco_producao=False):
    caminho_original = banco.CAMINHO_BANCO

    if banco_producao:
        print("⚠️ Banco de produção selecionado explicitamente.")
        return buscar_ofertas(product_id, banco.salvar_oferta)

    with tempfile.TemporaryDirectory(prefix="ml_ofertas_teste_") as pasta:
        banco.CAMINHO_BANCO = str(Path(pasta) / "ofertas_teste.db")

        try:
            banco.criar_tabela_ofertas()
            print("🔒 Usando banco temporário de teste.")
            return buscar_ofertas(product_id, banco.salvar_oferta)
        finally:
            banco.CAMINHO_BANCO = caminho_original


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Consulta ofertas sem gravar no banco de produção por padrão."
    )
    parser.add_argument("--banco-producao", action="store_true")
    argumentos = parser.parse_args()
    raise SystemExit(
        0 if executar(banco_producao=argumentos.banco_producao) else 1
    )

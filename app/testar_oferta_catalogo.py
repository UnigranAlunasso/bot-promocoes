import os
import sqlite3

import httpx
from dotenv import load_dotenv
from caminhos import resolver_caminho_banco


load_dotenv()

CAMINHO_BANCO = resolver_caminho_banco()

ACCESS_TOKEN = os.getenv(
    "MERCADO_LIVRE_ACCESS_TOKEN"
)


# ============================================================
# BUSCAR REGISTRO DA FILA
# ============================================================

def buscar_fila(fila_id):
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            product_id,
            item_id,
            produto,
            preco
        FROM fila_publicacao
        WHERE id = ?
    """, (
        fila_id,
    ))

    resultado = cursor.fetchone()

    conexao.close()

    return resultado


# ============================================================
# CONSULTAR OFERTAS DO PRODUTO
# ============================================================

def consultar_ofertas(product_id):
    url = (
        "https://api.mercadolibre.com/"
        f"products/{product_id}/items"
    )

    try:
        resposta = httpx.get(
            url,
            headers={
                "Authorization":
                    f"Bearer {ACCESS_TOKEN}"
            },
            timeout=20
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao consultar ofertas do catálogo.")
        return None
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao consultar ofertas:", erro)
        return None

    print(
        "Status HTTP:",
        resposta.status_code
    )

    if resposta.status_code != 200:
        print(
            "\n❌ Não foi possível consultar ofertas."
        )

        print(resposta.text[:500])

        return None

    return resposta.json()


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\nTESTE DA OFERTA EXATA DO CATÁLOGO\n"
    )

    if not ACCESS_TOKEN:
        print(
            "❌ Access Token não encontrado."
        )

        return False

    try:
        fila_id = int(
            input(
                "Fila ID: "
            )
        )

    except ValueError:
        print(
            "❌ ID inválido."
        )

        return False

    registro = buscar_fila(
        fila_id
    )

    if not registro:
        print(
            "❌ Produto não encontrado."
        )

        return False

    (
        product_id,
        item_id_radar,
        produto,
        preco_radar
    ) = registro

    print(
        "\nProduto:"
    )

    print(
        produto
    )

    print(
        "\nProduct ID:",
        product_id
    )

    print(
        "Item ID do radar:",
        item_id_radar
    )

    print(
        "Preço do radar:",
        preco_radar
    )

    print()

    dados = consultar_ofertas(
        product_id
    )

    if not dados:
        return False

    resultados = dados.get(
        "results"
    ) or []

    print(
        "\nOfertas retornadas:",
        len(resultados)
    )

    oferta_encontrada = None

    for oferta in resultados:
        if (
            oferta.get("item_id")
            == item_id_radar
        ):
            oferta_encontrada = oferta
            break

    if not oferta_encontrada:
        print(
            "\n❌ O Item ID salvo pelo radar "
            "não apareceu mais entre as ofertas."
        )

        print(
            "⚠️ Essa promoção deve ser "
            "revalidada antes de usar."
        )

        return False

    print(
        "\n================================"
    )

    print(
        "✅ OFERTA EXATA ENCONTRADA"
    )

    print(
        "================================"
    )

    print(
        "Item ID:",
        oferta_encontrada.get(
            "item_id"
        )
    )

    print(
        "Preço atual:",
        oferta_encontrada.get(
            "price"
        )
    )

    print(
        "Seller ID:",
        oferta_encontrada.get(
            "seller_id"
        )
    )

    print(
        "Loja oficial:",
        oferta_encontrada.get(
            "official_store_id"
        )
    )

    shipping = (
        oferta_encontrada.get(
            "shipping"
        )
        or {}
    )

    print(
        "Frete grátis:",
        shipping.get(
            "free_shipping"
        )
    )

    # ========================================================
    # MOSTRAR TODOS OS CAMPOS DISPONÍVEIS
    # ========================================================

    print(
        "\nCampos disponíveis nessa oferta:"
    )

    for chave in sorted(
        oferta_encontrada.keys()
    ):
        print(
            "-",
            chave
        )

    # ========================================================
    # TESTAR CAMPOS DE URL
    # ========================================================

    print(
        "\n================================"
    )

    print(
        "🔗 CAMPOS DE URL"
    )

    print(
        "================================"
    )

    encontrou_url = False

    for campo in [
        "permalink",
        "url",
        "item_url",
        "catalog_product_url"
    ]:
        valor = oferta_encontrada.get(
            campo
        )

        print(
            f"{campo}:",
            valor
        )

        if valor:
            encontrou_url = True

    # ========================================================
    # COMPARAR PREÇO
    # ========================================================

    preco_atual = oferta_encontrada.get(
        "price"
    )

    print(
        "\n================================"
    )

    print(
        "💰 VALIDAÇÃO DO PREÇO"
    )

    print(
        "================================"
    )

    print(
        "Preço salvo:",
        preco_radar
    )

    print(
        "Preço atual API:",
        preco_atual
    )

    if (
        preco_atual is not None
        and preco_radar is not None
    ):
        mesmo_preco = (
            abs(
                float(preco_atual)
                - float(preco_radar)
            )
            < 0.01
        )

        print(
            "Mesmo preço:",
            mesmo_preco
        )

    if not encontrou_url:
        print(
            "\nℹ️ A API confirmou a oferta, "
            "mas não forneceu URL direta."
        )

        print(
            "🔒 Nesse caso não vamos "
            "inventar um endereço."
        )

    return True


if __name__ == "__main__":
    raise SystemExit(0 if executar() else 1)

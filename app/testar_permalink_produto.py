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
# BUSCAR PRODUTO DA FILA
# ============================================================

def buscar_fila(
    fila_id
):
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
# CONSULTAR PRODUTO OFICIAL
# ============================================================

def consultar_produto(
    product_id
):
    url = (
        "https://api.mercadolibre.com/"
        f"products/{product_id}"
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
        print("❌ Timeout ao consultar produto oficial.")
        return None
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao consultar produto oficial:", erro)
        return None

    print(
        "Status HTTP:",
        resposta.status_code
    )

    if resposta.status_code != 200:
        print(
            "\n❌ Não foi possível consultar "
            "o produto."
        )

        print(resposta.text[:500])

        return None

    try:
        return resposta.json()

    except Exception:
        print(
            "❌ Resposta inválida."
        )

        return None


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\nTESTE DE PERMALINK DO PRODUTO\n"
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
            "❌ Produto não encontrado na fila."
        )

        return False

    (
        product_id,
        item_id_radar,
        produto_banco,
        preco_banco
    ) = registro

    print(
        "\nProduto do banco:"
    )

    print(
        produto_banco
    )

    print(
        "\nProduct ID:"
    )

    print(
        product_id
    )

    print(
        "\nItem escolhido pelo radar:"
    )

    print(
        item_id_radar
    )

    print(
        "\nPreço registrado:"
    )

    print(
        preco_banco
    )

    print()

    dados = consultar_produto(
        product_id
    )

    if not dados:
        return False

    # ========================================================
    # DADOS DO PRODUTO
    # ========================================================

    print(
        "\n================================"
    )

    print(
        "📦 PRODUTO OFICIAL"
    )

    print(
        "================================"
    )

    print(
        "ID:",
        dados.get("id")
    )

    print(
        "Nome:",
        dados.get("name")
    )

    print(
        "Status:",
        dados.get("status")
    )

    permalink = dados.get(
        "permalink"
    )

    print(
        "\nPermalink:"
    )

    print(
        permalink
    )

    # ========================================================
    # BUY BOX
    # ========================================================

    vencedor = (
        dados.get(
            "buy_box_winner"
        )
        or {}
    )

    item_vencedor = vencedor.get(
        "item_id"
    )

    preco_vencedor = vencedor.get(
        "price"
    )

    seller_id = vencedor.get(
        "seller_id"
    )

    print(
        "\n================================"
    )

    print(
        "🏆 OFERTA VENCEDORA ATUAL"
    )

    print(
        "================================"
    )

    print(
        "Item vencedor:",
        item_vencedor
    )

    print(
        "Preço vencedor:",
        preco_vencedor
    )

    print(
        "Seller ID:",
        seller_id
    )

    # ========================================================
    # COMPARAÇÃO
    # ========================================================

    print(
        "\n================================"
    )

    print(
        "🔎 COMPARAÇÃO"
    )

    print(
        "================================"
    )

    print(
        "Item do radar:",
        item_id_radar
    )

    print(
        "Item vencedor:",
        item_vencedor
    )

    mesmo_item = (
        item_vencedor
        and item_id_radar
        and item_vencedor == item_id_radar
    )

    print(
        "Mesmo item:",
        bool(mesmo_item)
    )

    if mesmo_item:
        print(
            "\n✅ O item escolhido pelo radar "
            "é o vencedor atual da página."
        )

        if permalink:
            print(
                "✅ Podemos usar este permalink "
                "oficial como página do produto:"
            )

            print(
                permalink
            )

    else:
        print(
            "\n⚠️ O item escolhido pelo radar "
            "não é o vencedor atual."
        )

        print(
            "Não devemos associar automaticamente "
            "o preço do radar ao permalink."
        )

    return True


if __name__ == "__main__":
    raise SystemExit(0 if executar() else 1)

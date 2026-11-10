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
# BUSCAR ITEM DA FILA
# ============================================================

def buscar_item_fila(
    fila_id
):
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            item_id,
            produto
        FROM fila_publicacao
        WHERE id = ?
    """, (
        fila_id,
    ))

    resultado = cursor.fetchone()

    conexao.close()

    return resultado


# ============================================================
# CONSULTAR ITEM
# ============================================================

def consultar_permalink(
    item_id
):
    url = (
        "https://api.mercadolibre.com/"
        "items/bulk"
    )

    try:
        resposta = httpx.get(
            url,
            params={
                "ids": item_id
            },
            headers={
                "Authorization":
                    f"Bearer {ACCESS_TOKEN}"
            },
            timeout=20
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao consultar permalink.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao consultar permalink:", erro)
        return False

    print(
        "Status HTTP:",
        resposta.status_code
    )

    if resposta.status_code != 200:
        print(
            "\n❌ API não permitiu a consulta."
        )

        print(resposta.text[:500])
        return False

    try:
        dados = resposta.json()

    except Exception:
        print(
            "❌ A resposta não é JSON."
        )

        return False

    if not isinstance(
        dados,
        list
    ):
        print(
            "\n❌ Formato inesperado."
        )

        print(
            dados
        )

        return False

    if not dados:
        print(
            "\n❌ Nenhum item retornado."
        )

        return False

    primeiro = dados[0]

    # ========================================================
    # MOSTRAR ESTRUTURA
    # ========================================================

    print(
        "\nChaves retornadas:"
    )

    print(
        list(primeiro.keys())
    )

    # ========================================================
    # STATUS
    # ========================================================

    status_code = primeiro.get(
        "status_code"
    )

    # Compatibilidade com resposta antiga.
    if status_code is None:
        status_code = primeiro.get(
            "code"
        )

    print(
        "Status do item:",
        status_code
    )

    # ========================================================
    # BODY
    # ========================================================

    body = primeiro.get(
        "body"
    )

    if not isinstance(
        body,
        dict
    ):
        print(
            "\n⚠️ Campo body não veio "
            "no formato esperado."
        )

        print(
            "Estrutura recebida:"
        )

        print(
            primeiro
        )

        return False

    # ========================================================
    # DADOS
    # ========================================================

    id_api = body.get(
        "id"
    )

    titulo_api = body.get(
        "title"
    )

    status_anuncio = body.get(
        "status"
    )

    permalink = body.get(
        "permalink"
    )

    print(
        "Item ID:",
        id_api
    )

    print(
        "Título API:",
        titulo_api
    )

    print(
        "Status anúncio:",
        status_anuncio
    )

    # ========================================================
    # PERMALINK
    # ========================================================

    if permalink:
        print(
            "\n✅ PERMALINK OFICIAL:"
        )

        print(
            permalink
        )

        print(
            "\n🔒 Esse é o endereço que "
            "devemos usar no sistema."
        )

    else:
        print(
            "\n⚠️ A resposta do item existe, "
            "mas não trouxe permalink."
        )

    return True


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\nTESTE DE PERMALINK OFICIAL\n"
    )

    if not ACCESS_TOKEN:
        print(
            "❌ MERCADO_LIVRE_ACCESS_TOKEN "
            "não encontrado."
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

    item = buscar_item_fila(
        fila_id
    )

    if not item:
        print(
            "❌ Item não encontrado."
        )

        return False

    item_id, produto = item

    print(
        "\nProduto do banco:"
    )

    print(
        produto
    )

    print(
        "\nItem ID:"
    )

    print(
        item_id
    )

    print()

    return consultar_permalink(
        item_id
    )


if __name__ == "__main__":
    raise SystemExit(0 if executar() else 1)

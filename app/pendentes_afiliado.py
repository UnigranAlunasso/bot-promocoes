import re
import sqlite3
from pathlib import Path


# ============================================================
# CAMINHOS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

CAMINHO_BANCO = (
    BASE_DIR
    / "data"
    / "promocoes.db"
)


# ============================================================
# FORMATAR PREÇO
# ============================================================

def formatar_preco(valor):
    if valor is None:
        return "-"

    texto = f"{valor:,.2f}"

    texto = texto.replace(",", "X")
    texto = texto.replace(".", ",")
    texto = texto.replace("X", ".")

    return f"R$ {texto}"


# ============================================================
# MONTAR PÁGINA DO PRODUTO
# ============================================================

def montar_pagina_produto(product_id):
    """
    Monta a página de catálogo do produto pelo Product ID.

    IMPORTANTE:
    Essa URL identifica o PRODUTO no catálogo.
    Ela não garante o vendedor/oferta exatos do Item ID.

    O Item ID e o preço continuam sendo revalidados
    separadamente antes de salvar o link de afiliado.
    """

    product_id = (
        product_id
        or ""
    ).strip().upper()

    if not re.fullmatch(
        r"MLB\d+",
        product_id
    ):
        return None

    return (
        "https://www.mercadolivre.com.br/p/"
        f"{product_id}"
    )


# ============================================================
# BUSCAR PENDENTES
# ============================================================

def buscar_pendentes():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            categoria,
            termo,
            product_id,
            item_id,
            produto,
            preco,
            trend_score,
            deal_score,
            confianca,
            opportunity_score,
            criado_em

        FROM fila_publicacao

        WHERE status = 'aguardando_afiliado'

          AND (
                affiliate_url IS NULL
                OR TRIM(affiliate_url) = ''
              )

        ORDER BY
            opportunity_score DESC,
            criado_em ASC
    """)

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# MOSTRAR PENDENTES
# ============================================================

def mostrar_pendentes(
    resultados
):
    print(
        "\n================================"
    )

    print(
        "🔗 PENDENTES DE LINK AFILIADO"
    )

    print(
        "================================"
    )

    print(
        "Quantidade:",
        len(resultados)
    )

    for item in resultados:
        (
            fila_id,
            categoria,
            termo,
            product_id,
            item_id,
            produto,
            preco,
            trend_score,
            deal_score,
            confianca,
            opportunity_score,
            criado_em
        ) = item

        pagina_produto = (
            montar_pagina_produto(
                product_id
            )
        )

        print(
            "\n----------------------------"
        )

        print(
            "Fila ID:",
            fila_id
        )

        print(
            "Categoria:",
            categoria
        )

        print(
            "Termo:",
            termo
        )

        print(
            "Produto:",
            produto
        )

        print(
            "Preço verificado:",
            formatar_preco(
                preco
            )
        )

        print(
            "Opportunity Score:",
            round(
                opportunity_score or 0,
                2
            )
        )

        print(
            "Deal Score:",
            round(
                deal_score or 0,
                2
            )
        )

        print(
            "Trend Score:",
            round(
                trend_score or 0,
                2
            )
        )

        print(
            "Confiança:",
            confianca
        )

        print(
            "Product ID:",
            product_id
        )

        print(
            "Item ID:",
            item_id
        )

        print()

        print(
            "🔗 PÁGINA DO PRODUTO:"
        )

        if pagina_produto:
            print(
                pagina_produto
            )
        else:
            print(
                "⚠️ Product ID inválido."
            )

        print()

        print(
            "⚠️ Essa é a página do produto "
            "no catálogo."
        )

        print(
            "O Item ID exato da oferta é:"
        )

        print(
            item_id
        )

        print(
            "O preço registrado para essa oferta é:",
            formatar_preco(
                preco
            )
        )

        print()

        print(
            "➡️ Abra a página acima, confirme "
            "o produto e gere o link oficial "
            "de afiliado."
        )

        print(
            "Depois o afiliado.py revalida "
            "o Item ID e o preço antes de salvar."
        )

        print()

        print(
            "Criado em:",
            criado_em
        )


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\nPAINEL DE LINKS AFILIADOS\n"
    )

    resultados = buscar_pendentes()

    if not resultados:
        print(
            "✅ Nenhuma promoção aguardando "
            "link afiliado."
        )

        return

    mostrar_pendentes(
        resultados
    )

    print(
        "\n================================"
    )

    print(
        "📌 PRÓXIMO PASSO"
    )

    print(
        "================================"
    )

    print(
        "1. Abra a página do produto."
    )

    print(
        "2. Confirme visualmente o produto."
    )

    print(
        "3. Gere o link pela ferramenta "
        "oficial de afiliados."
    )

    print(
        "4. Rode:"
    )

    print()

    print(
        "python .\\app\\afiliado.py"
    )

    print()

    print(
        "🔒 Antes de aceitar o link, "
        "o sistema revalida Item ID e preço."
    )


if __name__ == "__main__":
    executar()
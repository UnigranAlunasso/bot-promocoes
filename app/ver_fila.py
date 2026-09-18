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
# DESCOBRIR COLUNAS EXISTENTES
# ============================================================

def buscar_colunas():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        PRAGMA table_info(fila_publicacao)
    """)

    colunas = {
        linha[1]
        for linha in cursor.fetchall()
    }

    conexao.close()

    return colunas


# ============================================================
# EXPRESSÃO SEGURA PARA COLUNA OPCIONAL
# ============================================================

def coluna_ou_null(
    colunas,
    nome
):
    if nome in colunas:
        return nome

    return f"NULL AS {nome}"


# ============================================================
# BUSCAR FILA
# ============================================================

def buscar_fila():
    colunas = buscar_colunas()

    campos = [
        "id",
        "categoria",
        "termo",
        "produto",
        "product_id",
        "item_id",
        "preco",
        "opportunity_score",
        "status",
        "affiliate_url",
        "criado_em",

        coluna_ou_null(
            colunas,
            "copy_gerada_em"
        ),

        coluna_ou_null(
            colunas,
            "copy_editada_em"
        ),

        coluna_ou_null(
            colunas,
            "mensagem_final"
        ),

        coluna_ou_null(
            colunas,
            "oferta_valida"
        ),

        coluna_ou_null(
            colunas,
            "oferta_revalidada_em"
        )
    ]

    sql = f"""
        SELECT
            {", ".join(campos)}
        FROM fila_publicacao
        ORDER BY
            opportunity_score DESC,
            id ASC
    """

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute(
        sql
    )

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# STATUS DA REVALIDAÇÃO
# ============================================================

def texto_revalidacao(
    oferta_valida,
    oferta_revalidada_em
):
    if not oferta_revalidada_em:
        return (
            "ℹ️ Ainda não revalidada"
        )

    if oferta_valida == 1:
        return (
            "✅ Oferta válida"
        )

    return (
        "❌ Oferta não validada"
    )


# ============================================================
# MOSTRAR FILA
# ============================================================

def mostrar_fila(
    resultados
):
    print(
        "\nFILA DE PUBLICAÇÃO\n"
    )

    if not resultados:
        print(
            "Fila vazia."
        )

        return

    for item in resultados:
        (
            fila_id,
            categoria,
            termo,
            produto,
            product_id,
            item_id,
            preco,
            opportunity_score,
            status,
            affiliate_url,
            criado_em,
            copy_gerada_em,
            copy_editada_em,
            mensagem_final,
            oferta_valida,
            oferta_revalidada_em
        ) = item

        print(
            "----------------------------"
        )

        print(
            "ID:",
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
            "Product ID:",
            product_id
        )

        print(
            "Item ID:",
            item_id
        )

        print(
            "Preço:",
            formatar_preco(
                preco
            )
        )

        print(
            "Opportunity Score:",
            opportunity_score
        )

        print(
            "Status:",
            status
        )

        print(
            "Affiliate URL:",
            (
                affiliate_url
                if affiliate_url
                else "None"
            )
        )

        print(
            "URL pública direta:"
        )

        print(
            "Não armazenada — "
            "não construímos URL manualmente."
        )

        print(
            "Revalidação:",
            texto_revalidacao(
                oferta_valida,
                oferta_revalidada_em
            )
        )

        print(
            "Revalidada em:",
            (
                oferta_revalidada_em
                or "-"
            )
        )

        print(
            "Criado em:",
            criado_em
        )

        print(
            "Copy gerada em:",
            (
                copy_gerada_em
                or "-"
            )
        )

        print(
            "Copy editada em:",
            (
                copy_editada_em
                or "-"
            )
        )

        if mensagem_final:
            print(
                "\n📢 MENSAGEM FINAL:\n"
            )

            print(
                mensagem_final
            )

        else:
            print(
                "Mensagem final: None"
            )

        print()


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    resultados = buscar_fila()

    mostrar_fila(
        resultados
    )


if __name__ == "__main__":
    executar()
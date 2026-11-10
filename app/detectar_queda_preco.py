import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()


def detectar_quedas():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        SELECT DISTINCT item_id
        FROM offers
    """)

    itens = cursor.fetchall()

    print("\nANÁLISE DE PREÇOS\n")

    for (item_id,) in itens:

        cursor.execute("""
            SELECT preco, coletado_em
            FROM offers
            WHERE item_id = ?
            ORDER BY id DESC
            LIMIT 2
        """, (item_id,))

        historico = cursor.fetchall()

        if len(historico) < 2:
            continue

        preco_atual = historico[0][0]
        preco_anterior = historico[1][0]

        if preco_atual < preco_anterior:

            queda_reais = preco_anterior - preco_atual

            queda_percentual = (
                queda_reais / preco_anterior
            ) * 100

            print(
                "🔥 QUEDA DETECTADA",
                "| Item:", item_id,
                "| Antes: R$", preco_anterior,
                "| Agora: R$", preco_atual,
                "| Queda:", round(queda_percentual, 2), "%"
            )

    conexao.close()


if __name__ == "__main__":
    detectar_quedas()

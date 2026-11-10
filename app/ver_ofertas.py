import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()


def ver_ofertas():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            product_id,
            item_id,
            preco,
            preco_original,
            desconto_percentual,
            seller_id,
            official_store_id,
            frete_gratis,
            coletado_em
        FROM offers
        ORDER BY id DESC
        LIMIT 20
    """)

    ofertas = cursor.fetchall()

    conexao.close()

    print("\nOFERTAS SALVAS NO BANCO\n")

    for oferta in ofertas:
        print(
            "ID:", oferta[0],
            "| Product:", oferta[1],
            "| Item:", oferta[2],
            "| Preço:", oferta[3],
            "| Original:", oferta[4],
            "| Desconto:", oferta[5],
            "| Vendedor:", oferta[6],
            "| Loja oficial:", oferta[7],
            "| Frete grátis:", oferta[8],
            "| Data:", oferta[9]
        )


if __name__ == "__main__":
    ver_ofertas()

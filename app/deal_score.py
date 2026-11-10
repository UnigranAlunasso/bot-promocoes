import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()
PRODUCT_ID = "MLB57081243"


def calcular_deal_score():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    # Pega somente o registro mais recente de cada anúncio
    cursor.execute("""
        SELECT
            o.item_id,
            o.preco,
            o.preco_original,
            o.desconto_percentual,
            o.seller_id,
            o.official_store_id,
            o.frete_gratis
        FROM offers o
        INNER JOIN (
            SELECT
                item_id,
                MAX(id) AS ultimo_id
            FROM offers
            WHERE product_id = ?
            GROUP BY item_id
        ) ultimos
            ON o.id = ultimos.ultimo_id
        WHERE o.product_id = ?
    """, (
        PRODUCT_ID,
        PRODUCT_ID
    ))

    ofertas = cursor.fetchall()

    conexao.close()

    if not ofertas:
        print("Nenhuma oferta encontrada.")
        return

    quantidade_ofertas = len(ofertas)

    # ---------------------------------
    # FATOR DE CONFIANÇA
    # ---------------------------------

    if quantidade_ofertas == 1:
        fator_confianca = 0.65

    elif quantidade_ofertas <= 3:
        fator_confianca = 0.80

    elif quantidade_ofertas <= 5:
        fator_confianca = 0.90

    else:
        fator_confianca = 1.0

    menor_preco = min(
        oferta[1]
        for oferta in ofertas
    )

    resultados = []

    for oferta in ofertas:
        item_id = oferta[0]
        preco = oferta[1]
        preco_original = oferta[2]
        desconto = oferta[3] or 0
        seller_id = oferta[4]
        official_store_id = oferta[5]
        frete_gratis = oferta[6]

        # -------------------------
        # 1. SCORE DE PREÇO
        # Máximo: 70 pontos
        # -------------------------

        diferenca_percentual = (
            (preco - menor_preco)
            / menor_preco
        ) * 100

        score_preco = max(
            0,
            70 - (diferenca_percentual * 4)
        )

        # -------------------------
        # 2. SCORE DE DESCONTO
        # Máximo: 10 pontos
        # -------------------------

        score_desconto = min(
            (desconto / 30) * 10,
            10
        )

        # -------------------------
        # 3. LOJA OFICIAL
        # Máximo: 10 pontos
        # -------------------------

        score_loja = (
            10
            if official_store_id
            else 0
        )

        # -------------------------
        # 4. FRETE GRÁTIS
        # Máximo: 10 pontos
        # -------------------------

        score_frete = (
            10
            if frete_gratis
            else 0
        )

        # -------------------------
        # DEAL SCORE BRUTO
        # -------------------------

        deal_score = (
            score_preco
            + score_desconto
            + score_loja
            + score_frete
        )

        # -------------------------
        # AJUSTE PELA CONFIANÇA
        # -------------------------

        deal_score = (
            deal_score
            * fator_confianca
        )

        deal_score = min(
            deal_score,
            100
        )

        resultados.append({
            "item_id": item_id,
            "preco": preco,
            "preco_original": preco_original,
            "desconto": desconto,
            "seller_id": seller_id,
            "official_store_id": official_store_id,
            "frete_gratis": frete_gratis,
            "score": deal_score
        })

    resultados.sort(
        key=lambda oferta: oferta["score"],
        reverse=True
    )

    print("\nDEAL SCORE\n")

    print(
        "Quantidade de ofertas:",
        quantidade_ofertas
    )

    print(
        "Fator de confiança:",
        fator_confianca
    )

    for posicao, oferta in enumerate(
        resultados,
        start=1
    ):

        print("\n----------------------------")
        print("Ranking:", posicao)
        print("Item:", oferta["item_id"])
        print("Preço: R$", oferta["preco"])
        print(
            "Preço original:",
            oferta["preco_original"]
        )

        print(
            "Desconto informado:",
            round(oferta["desconto"], 2),
            "%"
        )

        print(
            "Loja oficial:",
            "Sim"
            if oferta["official_store_id"]
            else "Não"
        )

        print(
            "Frete grátis:",
            "Sim"
            if oferta["frete_gratis"]
            else "Não"
        )

        print(
            "Deal Score:",
            round(oferta["score"], 2)
        )


if __name__ == "__main__":
    calcular_deal_score()

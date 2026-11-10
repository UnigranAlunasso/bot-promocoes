import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()


def buscar_itens():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        SELECT DISTINCT item_id
        FROM offers
        WHERE preco IS NOT NULL
        ORDER BY item_id
    """)

    itens = [
        linha[0]
        for linha in cursor.fetchall()
    ]

    conexao.close()

    return itens


def buscar_historico_item(item_id):
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            preco,
            coletado_em
        FROM offers
        WHERE item_id = ?
          AND preco IS NOT NULL
        ORDER BY id DESC
    """, (
        item_id,
    ))

    historico = cursor.fetchall()

    conexao.close()

    return historico


def analisar_item(item_id):
    historico = buscar_historico_item(
        item_id
    )

    if not historico:
        return None

    preco_atual = historico[0][0]
    data_atual = historico[0][1]

    preco_anterior = None
    data_anterior = None

    # Procuramos o preço anterior DIFERENTE.
    # Isso evita que execuções repetidas com o mesmo
    # preço pareçam uma mudança de preço.
    for preco, data in historico[1:]:

        if preco != preco_atual:
            preco_anterior = preco
            data_anterior = data
            break

    if preco_anterior is None:
        return {
            "item_id": item_id,
            "preco_atual": preco_atual,
            "data_atual": data_atual,
            "preco_anterior": None,
            "data_anterior": None,
            "variacao_percentual": None,
            "queda_percentual": 0
        }

    variacao_percentual = (
        (
            preco_atual
            - preco_anterior
        )
        / preco_anterior
    ) * 100

    queda_percentual = 0

    if preco_atual < preco_anterior:
        queda_percentual = (
            (
                preco_anterior
                - preco_atual
            )
            / preco_anterior
        ) * 100

    return {
        "item_id": item_id,
        "preco_atual": preco_atual,
        "data_atual": data_atual,
        "preco_anterior": preco_anterior,
        "data_anterior": data_anterior,
        "variacao_percentual": variacao_percentual,
        "queda_percentual": queda_percentual
    }


def executar():
    itens = buscar_itens()

    print("\nHISTÓRICO REAL DE PREÇOS\n")

    print(
        "Itens encontrados:",
        len(itens)
    )

    com_historico = 0
    quedas = 0

    for item_id in itens:

        resultado = analisar_item(
            item_id
        )

        if not resultado:
            continue

        preco_anterior = resultado[
            "preco_anterior"
        ]

        # Ainda não temos mudança real de preço
        if preco_anterior is None:
            continue

        com_historico += 1

        print(
            "\n----------------------------"
        )

        print(
            "Item:",
            item_id
        )

        print(
            "Preço anterior: R$",
            round(
                preco_anterior,
                2
            )
        )

        print(
            "Preço atual: R$",
            round(
                resultado["preco_atual"],
                2
            )
        )

        variacao = resultado[
            "variacao_percentual"
        ]

        if variacao < 0:

            quedas += 1

            print(
                "🔥 QUEDA REAL:",
                round(
                    abs(variacao),
                    2
                ),
                "%"
            )

        elif variacao > 0:

            print(
                "📈 AUMENTO:",
                round(
                    variacao,
                    2
                ),
                "%"
            )

        else:

            print(
                "Preço sem alteração."
            )

    print(
        "\n================================"
    )

    print(
        "Itens com mudança histórica:",
        com_historico
    )

    print(
        "Itens com queda real:",
        quedas
    )


if __name__ == "__main__":
    executar()

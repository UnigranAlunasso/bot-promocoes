import sqlite3
from collections import defaultdict

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()


def calcular_score(tipo, posicao_media, aparicoes):
    if tipo == "crescimento":
        peso_tipo = 1.0
        max_posicao = 10

    elif tipo == "mais_desejada":
        peso_tipo = 0.9
        max_posicao = 20

    elif tipo == "popular":
        peso_tipo = 0.8
        max_posicao = 20

    else:
        peso_tipo = 0.5
        max_posicao = 20

    score_posicao = (
        (max_posicao - posicao_media + 1)
        / max_posicao
    ) * 100

    bonus_aparicoes = min(
        (aparicoes - 1) * 5,
        20
    )

    trend_score = (
        score_posicao * peso_tipo
        + bonus_aparicoes
    )

    return min(trend_score, 100)


def mostrar_top_categorias():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            keyword,
            categoria,
            tipo,
            COUNT(DISTINCT coletado_em) AS aparicoes,
            ROUND(AVG(posicao), 2) AS posicao_media
        FROM trends
        WHERE elegivel = 1
          AND util_comercial = 1
          AND categoria IS NOT NULL
          AND categoria != 'outros'
          AND tipo IS NOT NULL
          AND posicao IS NOT NULL
        GROUP BY keyword, categoria, tipo
    """)

    resultados = cursor.fetchall()

    conexao.close()

    categorias = defaultdict(list)

    for resultado in resultados:
        keyword = resultado[0]
        categoria = resultado[1]
        tipo = resultado[2]
        aparicoes = resultado[3]
        posicao_media = resultado[4]

        score = calcular_score(
            tipo,
            posicao_media,
            aparicoes
        )

        categorias[categoria].append({
            "keyword": keyword,
            "tipo": tipo,
            "score": score
        })

    print("\nTOP TENDÊNCIAS POR CATEGORIA\n")

    for categoria in sorted(categorias.keys()):

        produtos = categorias[categoria]

        produtos.sort(
            key=lambda produto: produto["score"],
            reverse=True
        )

        print("\n============================")
        print(categoria.upper())
        print("============================")

        for numero, produto in enumerate(produtos[:3], start=1):
            print(
                numero,
                "-",
                produto["keyword"],
                "| Tipo:",
                produto["tipo"],
                "| Trend Score:",
                round(produto["score"], 2)
            )


if __name__ == "__main__":
    mostrar_top_categorias()

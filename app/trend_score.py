import sqlite3 

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()

def calcular_trend_score():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            keyword,
            tipo,
            COUNT(DISTINCT coletado_em) AS aparicoes,
            MIN(POSICAO) AS melhor_poiscao,
            ROUND(AVG(POSICAO), 2) AS posicao_media
        FROM trends
        WHERE posicao IS NOT NULL
          AND elegivel = 1
          AND util_comercial = 1
          AND tipo IS NOT NULL
        GROUP BY keyword, tipo
        ORDER BY posicao_media ASC
    """)

    resultados = cursor.fetchall()

    conexao.close

    print("\nTREND SCORE\n")

    for resultado in resultados:
        keyword = resultado[0]
        tipo = resultado[1]
        aparicoes = resultado[2]
        melhor_posicao = resultado[3]
        posicao_media = resultado[4]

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

        trend_score = min(trend_score, 100)

        print(
            "Palavra:", keyword,
            "| Tipo:", tipo,
            "| Aparições:", aparicoes,
            "| Melhor posição:", melhor_posicao,
            "| Posição Média:", posicao_media,
            "| Trend Score:", round(trend_score, 2)
        )

        # Quanto menor a posição, maior o score
        score_posicao = max(0, 110 - (posicao_media *10))

        # Bônus se aparecer várias coletas
        bonus_aparicoes = min((aparicoes - 1) * 5, 20)

        trend_score = score_posicao + bonus_aparicoes

        # Nunca deixar passa de 100
        trend_score = min(trend_score, 100)

if __name__ == "__main__":
    calcular_trend_score()

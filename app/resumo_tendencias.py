import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()

def resumir_tendencias():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            keyword,
            COUNT(*) AS aparicoes,
            MIN(posicao) AS melhor_posicao,
            ROUND(AVG(posicao), 2) AS posicao_media
        FROM trends
        WHERE posicao IS NOT NULL
        GROUP BY keyword
        ORDER BY posicao_media ASC  
    """)

    resultados = cursor.fetchall()

    conexao.close()

    print("\nRESUMO DAS TENDÊNCIAS\n")

    for resultado in resultados:
        print(
            "Palavra:", resultado[0],
            "| Aparições:", resultado[1],
            "| Melhor posição:", resultado[2],
            "| Posição média:", resultado[3]   
        )
if __name__ == "__main__":
    resumir_tendencias()

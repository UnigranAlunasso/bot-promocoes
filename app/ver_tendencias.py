import sqlite3 

CAMINHO_BANCO = "data/promocoes.db"

def listar_tendencias():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        SELECT 
            id, 
            keyword, 
            fonte,
            tipo,
            ordem_api, 
             posicao, 
             coletado_em
         FROM trends
         WHERE tipo IS NOT NULL
         ORDER BY id DESC
         LIMIT 50
    """)

    registros = cursor.fetchall()

    conexao.close()

    print("\nTENDÊNCIAS SALVAS NO BANCO DE DADOS\n")

    for registro in registros:
        print(
            "ID:", registro[0],
            "| Palavra:", registro[1],
            "| Fonte:", registro[2],
            "| Tipo:", registro[3],
            "| Ordem API:", registro[4],
            "|Posicao:", registro[5],
            "| Data:", registro[6]
        )

if __name__ == "__main__":
    listar_tendencias()

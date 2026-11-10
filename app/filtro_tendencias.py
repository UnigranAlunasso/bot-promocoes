import sqlite3
import unicodedata

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()


# ============================================================
# NORMALIZAÇÃO
# ============================================================

def normalizar_texto(texto):
    texto = (
        texto
        or ""
    ).lower()

    texto = unicodedata.normalize(
        "NFD",
        texto
    )

    return "".join(
        caractere
        for caractere in texto
        if unicodedata.category(
            caractere
        ) != "Mn"
    )


# ============================================================
# REGRAS DE BLOQUEIO
# ============================================================

REGRAS_BLOQUEIO = {
    "nicotina": [
        "vape",
        "cigarro eletronico",
        "nicotina",
        "bong"
    ],
    "arma_item_regulado": [
        "airsoft"
    ],
    "medicamento_hormonio_peptideo": [
        "masteron",
        "tesamorelin",
        "peptideo",
        "peptideos",
        "minoxidil"
    ],
    "produto_adulto": [
        "vibrador",
        "sex shop"
    ]
}


# ============================================================
# GARANTIR COLUNAS
# ============================================================

def garantir_colunas():
    conexao = sqlite3.connect(
        CAMINHO_BANCO,
        timeout=10
    )

    cursor = conexao.cursor()

    cursor.execute(
        "PRAGMA table_info(trends)"
    )

    colunas = {
        coluna[1]
        for coluna in cursor.fetchall()
    }

    if "elegivel" not in colunas:
        cursor.execute("""
            ALTER TABLE trends
            ADD COLUMN elegivel INTEGER DEFAULT 1
        """)

    if "motivo_bloqueio" not in colunas:
        cursor.execute("""
            ALTER TABLE trends
            ADD COLUMN motivo_bloqueio TEXT
        """)

    if "filtro_tendencias_processado" not in colunas:
        cursor.execute("""
            ALTER TABLE trends
            ADD COLUMN filtro_tendencias_processado
                INTEGER DEFAULT 0
        """)

    conexao.commit()
    conexao.close()


# ============================================================
# VERIFICAR ELEGIBILIDADE
# ============================================================

def verificar_elegibilidade(keyword):
    texto = normalizar_texto(
        keyword
    )

    for motivo, palavras in REGRAS_BLOQUEIO.items():
        for palavra in palavras:
            palavra_normalizada = normalizar_texto(
                palavra
            )

            if palavra_normalizada in texto:
                return 0, motivo

    return 1, None


# ============================================================
# FILTRAR TENDÊNCIAS NOVAS DE HOJE
# ============================================================

def filtrar_tendencias():
    garantir_colunas()

    conexao = sqlite3.connect(
        CAMINHO_BANCO,
        timeout=10
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            keyword
        FROM trends
        WHERE DATE(
            coletado_em,
            'localtime'
        ) = DATE(
            'now',
            'localtime'
        )
          AND COALESCE(
                filtro_tendencias_processado,
                0
              ) = 0
        ORDER BY id ASC
    """)

    tendencias = cursor.fetchall()

    total_elegiveis = 0
    total_bloqueadas = 0

    for id_tendencia, keyword in tendencias:
        elegivel, motivo = verificar_elegibilidade(
            keyword
        )

        cursor.execute("""
            UPDATE trends
            SET elegivel = ?,
                motivo_bloqueio = ?,
                filtro_tendencias_processado = 1
            WHERE id = ?
        """, (
            elegivel,
            motivo,
            id_tendencia
        ))

        if elegivel:
            total_elegiveis += 1

        else:
            total_bloqueadas += 1

            print(
                "Bloqueado:",
                keyword,
                "| Motivo:",
                motivo
            )

    conexao.commit()
    conexao.close()

    print(
        "\nFILTRO CONCLUÍDO"
    )

    print(
        "Novos registros analisados:",
        len(tendencias)
    )

    print(
        "Elegíveis:",
        total_elegiveis
    )

    print(
        "Bloqueados:",
        total_bloqueadas
    )

    return True


if __name__ == "__main__":
    raise SystemExit(
        0
        if filtrar_tendencias()
        else 1
    )

import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()


TERMOS_GENERICOS = {
    "ofertas",
    "produtos",
    "ebazar com br ltda"
}


# ============================================================
# NORMALIZAÇÃO
# ============================================================

def normalizar_keyword(keyword):
    return (
        keyword
        or ""
    ).strip().casefold()


# ============================================================
# UTILIDADE COMERCIAL
# ============================================================

def verificar_utilidade_comercial(keyword):
    texto = normalizar_keyword(
        keyword
    )

    if not texto:
        return 0

    if texto in TERMOS_GENERICOS:
        return 0

    return 1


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

    if "util_comercial" not in colunas:
        cursor.execute("""
            ALTER TABLE trends
            ADD COLUMN util_comercial INTEGER DEFAULT 1
        """)

        print(
            "Coluna util_comercial adicionada."
        )

    if "filtro_comercial_processado" not in colunas:
        cursor.execute("""
            ALTER TABLE trends
            ADD COLUMN filtro_comercial_processado
                INTEGER DEFAULT 0
        """)

        print(
            "Coluna filtro_comercial_processado "
            "adicionada."
        )

    conexao.commit()
    conexao.close()


# ============================================================
# FILTRO COMERCIAL INCREMENTAL
# ============================================================

def filtrar_comercial():
    garantir_colunas()

    conexao = sqlite3.connect(
        CAMINHO_BANCO,
        timeout=10
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            keyword,
            elegivel

        FROM trends

        WHERE DATE(
            coletado_em,
            'localtime'
        ) = DATE(
            'now',
            'localtime'
        )

          AND COALESCE(
                filtro_comercial_processado,
                0
              ) = 0

        ORDER BY id ASC
    """)

    tendencias = cursor.fetchall()

    uteis = 0
    ignoradas = 0
    inelegiveis = 0

    for (
        id_tendencia,
        keyword,
        elegivel
    ) in tendencias:

        # Se já foi bloqueado pelo filtro de tendências,
        # não pode voltar a ser considerado útil.
        if elegivel != 1:
            cursor.execute("""
                UPDATE trends

                SET util_comercial = 0,
                    filtro_comercial_processado = 1

                WHERE id = ?
            """, (
                id_tendencia,
            ))

            inelegiveis += 1
            continue

        util = verificar_utilidade_comercial(
            keyword
        )

        cursor.execute("""
            UPDATE trends

            SET util_comercial = ?,
                filtro_comercial_processado = 1

            WHERE id = ?
        """, (
            util,
            id_tendencia
        ))

        if util == 1:
            uteis += 1

        else:
            ignoradas += 1

            print(
                "IGNORADO:",
                keyword
            )

    conexao.commit()
    conexao.close()

    print(
        "\nFILTRO COMERCIAL CONCLUÍDO"
    )

    print(
        "Novos registros analisados:",
        len(tendencias)
    )

    print(
        "Termos úteis:",
        uteis
    )

    print(
        "Termos ignorados:",
        ignoradas
    )

    print(
        "Já inelegíveis:",
        inelegiveis
    )

    return True


# ============================================================
# INICIAR
# ============================================================

if __name__ == "__main__":
    raise SystemExit(
        0
        if filtrar_comercial()
        else 1
    )

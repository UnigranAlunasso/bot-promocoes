import sqlite3
import unicodedata

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()


REGRAS_CATEGORIAS = {
    "beleza": [
        "kerastase",
        "karseell",
        "carmed",
        "maquiagem",
        "perfume",
        "skincare",
        "shampoo",
        "condicionador"
    ],

    "games": [
        "ps5",
        "controle ps5",
        "xbox",
        "playstation",
        "nintendo",
        "cadeira gamer"
    ],

    "tecnologia": [
        "iphone",
        "xiaomi",
        "redmi",
        "poco",
        "celular",
        "notebook",
        "ryzen",
        "fone de ouvido",
        "starlink",
        "ssd",
        "monitor",
        "teclado",
        "mouse"
    ],

    "casa": [
        "chuveiro",
        "cadeira",
        "poltrona",
        "cadeira escritorio",
        "panela",
        "air fryer",
        "cafeteira",
        "liquidificador"
    ],

    "moda": [
        "bolsa",
        "pulseira",
        "tenis",
        "camiseta",
        "calca",
        "vestido"
    ],

    "automotivo": [
        "pneu",
        "rastreador veicular",
        "capacete",
        "moto eletrica"
    ],

    "esporte": [
        "creatina",
        "album copa",
        "academia",
        "halter",
        "bicicleta"
    ]
}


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
# DESCOBRIR CATEGORIA
# ============================================================

def descobrir_categoria(keyword):
    texto = normalizar_texto(
        keyword
    )

    for (
        categoria,
        palavras
    ) in REGRAS_CATEGORIAS.items():

        for palavra in palavras:
            palavra_normalizada = (
                normalizar_texto(
                    palavra
                )
            )

            if palavra_normalizada in texto:
                return categoria

    return "outros"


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

    if "categoria" not in colunas:
        cursor.execute("""
            ALTER TABLE trends
            ADD COLUMN categoria TEXT
        """)

        print(
            "Coluna categoria adicionada."
        )

    if (
        "classificacao_categoria_processada"
        not in colunas
    ):
        cursor.execute("""
            ALTER TABLE trends
            ADD COLUMN classificacao_categoria_processada
                INTEGER DEFAULT 0
        """)

        print(
            "Coluna classificacao_categoria_processada "
            "adicionada."
        )

    conexao.commit()
    conexao.close()


# ============================================================
# CLASSIFICAÇÃO INCREMENTAL
# ============================================================

def classificar_categorias():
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
            elegivel,
            util_comercial

        FROM trends

        WHERE DATE(
            coletado_em,
            'localtime'
        ) = DATE(
            'now',
            'localtime'
        )

          AND COALESCE(
                classificacao_categoria_processada,
                0
              ) = 0

        ORDER BY id ASC
    """)

    tendencias = cursor.fetchall()

    classificadas = 0
    ignoradas = 0
    outros = 0

    for (
        id_tendencia,
        keyword,
        elegivel,
        util_comercial
    ) in tendencias:

        # Tendência já reprovada nos filtros anteriores.
        if (
            elegivel != 1
            or util_comercial != 1
        ):
            cursor.execute("""
                UPDATE trends

                SET categoria = NULL,
                    classificacao_categoria_processada = 1

                WHERE id = ?
            """, (
                id_tendencia,
            ))

            ignoradas += 1
            continue

        categoria = descobrir_categoria(
            keyword
        )

        cursor.execute("""
            UPDATE trends

            SET categoria = ?,
                classificacao_categoria_processada = 1

            WHERE id = ?
        """, (
            categoria,
            id_tendencia
        ))

        classificadas += 1

        if categoria == "outros":
            outros += 1

        print(
            keyword,
            "->",
            categoria
        )

    conexao.commit()
    conexao.close()

    print(
        "\nCLASSIFICAÇÃO CONCLUÍDA"
    )

    print(
        "Novos registros analisados:",
        len(tendencias)
    )

    print(
        "Classificados:",
        classificadas
    )

    print(
        "Categoria outros:",
        outros
    )

    print(
        "Ignorados pelos filtros:",
        ignoradas
    )

    return True


# ============================================================
# INICIAR
# ============================================================

if __name__ == "__main__":
    raise SystemExit(
        0
        if classificar_categorias()
        else 1
    )

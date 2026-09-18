import sqlite3
from datetime import datetime, timedelta


CAMINHO_BANCO = "data/promocoes.db"


# ============================================================
# DATA OPERACIONAL
# ============================================================

def data_operacional_atual():
    return (
        datetime.now()
        .astimezone()
        .date()
        .isoformat()
    )


def data_operacional_ontem():
    agora = (
        datetime.now()
        .astimezone()
    )

    ontem = (
        agora
        - timedelta(days=1)
    )

    return (
        ontem
        .date()
        .isoformat()
    )


# ============================================================
# CRIAR / MIGRAR TABELA
# ============================================================

def criar_tabela_fila():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS fila_publicacao (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            fonte TEXT NOT NULL,

            categoria TEXT,
            termo TEXT,

            product_id TEXT,
            item_id TEXT NOT NULL,

            produto TEXT NOT NULL,

            preco REAL NOT NULL,

            trend_score REAL,
            deal_score REAL,
            confianca REAL,
            opportunity_score REAL,

            affiliate_url TEXT,

            status TEXT NOT NULL
                DEFAULT 'aguardando_afiliado',

            criado_em DATETIME
                DEFAULT CURRENT_TIMESTAMP,

            data_operacional TEXT,

            origem_oportunidade TEXT
                DEFAULT 'hoje',

            carryover_de_id INTEGER
        )
    """)

    # ========================================================
    # MIGRAÇÃO DE BANCO ANTIGO
    # ========================================================

    cursor.execute(
        "PRAGMA table_info(fila_publicacao)"
    )

    colunas = {
        linha[1]
        for linha in cursor.fetchall()
    }

    if "data_operacional" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN data_operacional TEXT
        """)

    if "origem_oportunidade" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN origem_oportunidade TEXT
                DEFAULT 'hoje'
        """)

    if "carryover_de_id" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN carryover_de_id INTEGER
        """)

    hoje = data_operacional_atual()

    # Registros antigos recebem a data em que foram criados.
    cursor.execute("""
        UPDATE fila_publicacao

        SET data_operacional = COALESCE(
            DATE(criado_em),
            ?
        )

        WHERE data_operacional IS NULL
           OR TRIM(data_operacional) = ''
    """, (
        hoje,
    ))

    cursor.execute("""
        UPDATE fila_publicacao

        SET origem_oportunidade = 'hoje'

        WHERE origem_oportunidade IS NULL
           OR TRIM(origem_oportunidade) = ''
    """)

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS
            idx_fila_item_data

        ON fila_publicacao (
            item_id,
            data_operacional
        )
    """)

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS
            idx_fila_data_score

        ON fila_publicacao (
            data_operacional,
            opportunity_score
        )
    """)

    conexao.commit()
    conexao.close()


# ============================================================
# VERIFICAR DUPLICIDADE DO DIA
# ============================================================

def candidato_ja_existe(
    item_id,
    preco=None,
    data_operacional=None
):
    """
    O argumento preco continua existindo
    para manter compatibilidade com códigos antigos.

    A trava agora é:

    mesmo Item ID + mesmo dia operacional.

    Resultado:

    - hoje não duplica o mesmo item;
    - amanhã ele pode competir novamente;
    - desde que o radar considere que ainda está HOT.
    """

    criar_tabela_fila()

    data_operacional = (
        data_operacional
        or data_operacional_atual()
    )

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            status,
            preco

        FROM fila_publicacao

        WHERE item_id = ?
          AND data_operacional = ?

        ORDER BY id DESC

        LIMIT 1
    """, (
        item_id,
        data_operacional
    ))

    resultado = cursor.fetchone()

    conexao.close()

    return resultado is not None


# ============================================================
# SALVAR CANDIDATO
# ============================================================

def salvar_candidato_fila(
    categoria,
    termo,
    product_id,
    item_id,
    produto,
    preco,
    trend_score,
    deal_score,
    confianca,
    opportunity_score,
    origem_oportunidade="hoje",
    carryover_de_id=None,
    data_operacional=None
):
    criar_tabela_fila()

    data_operacional = (
        data_operacional
        or data_operacional_atual()
    )

    origem_oportunidade = (
        origem_oportunidade
        or "hoje"
    ).strip().lower()

    if origem_oportunidade not in {
        "hoje",
        "carryover"
    }:
        origem_oportunidade = "hoje"

    if candidato_ja_existe(
        item_id=item_id,
        preco=preco,
        data_operacional=data_operacional
    ):
        return False

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        INSERT INTO fila_publicacao (
            fonte,
            categoria,
            termo,
            product_id,
            item_id,
            produto,
            preco,
            trend_score,
            deal_score,
            confianca,
            opportunity_score,
            affiliate_url,
            status,
            data_operacional,
            origem_oportunidade,
            carryover_de_id
        )
        VALUES (
            ?,
            ?,
            ?,
            ?,
            ?,
            ?,
            ?,
            ?,
            ?,
            ?,
            ?,
            NULL,
            'aguardando_afiliado',
            ?,
            ?,
            ?
        )
    """, (
        "mercado_livre",
        categoria,
        termo,
        product_id,
        item_id,
        produto,
        preco,
        trend_score,
        deal_score,
        confianca,
        opportunity_score,
        data_operacional,
        origem_oportunidade,
        carryover_de_id
    ))

    conexao.commit()
    conexao.close()

    return True


# ============================================================
# CAMPEÃO DO DIA ANTERIOR
# ============================================================

def buscar_campeao_dia_anterior():
    """
    Retorna somente o candidato com maior
    Opportunity Score do dia anterior.

    IMPORTANTE:

    Ele ainda NÃO está automaticamente aprovado
    para ser repostado.

    O radar deverá:

    - consultar a oferta novamente;
    - verificar preço atual;
    - verificar se o item ainda existe;
    - recalcular os scores;
    - comparar com os produtos novos de hoje;
    - aplicar a regra SUPER HOT.
    """

    criar_tabela_fila()

    ontem = data_operacional_ontem()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    conexao.row_factory = sqlite3.Row

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            fonte,
            categoria,
            termo,
            product_id,
            item_id,
            produto,
            preco,
            trend_score,
            deal_score,
            confianca,
            opportunity_score,
            affiliate_url,
            status,
            criado_em,
            data_operacional,
            origem_oportunidade,
            carryover_de_id

        FROM fila_publicacao

        WHERE fonte = 'mercado_livre'

          AND data_operacional = ?

          AND opportunity_score IS NOT NULL

        ORDER BY
            opportunity_score DESC,
            id ASC

        LIMIT 1
    """, (
        ontem,
    ))

    resultado = cursor.fetchone()

    conexao.close()

    if not resultado:
        return None

    return dict(
        resultado
    )


# ============================================================
# LISTAR FILA
# ============================================================

def listar_fila():
    """
    Mantém o mesmo formato antigo da função
    para não quebrar os outros scripts.
    """

    criar_tabela_fila()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            categoria,
            termo,
            produto,
            item_id,
            preco,
            opportunity_score,
            status,
            affiliate_url,
            criado_em

        FROM fila_publicacao

        ORDER BY
            opportunity_score DESC
    """)

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# EXECUTAR / TESTE
# ============================================================

if __name__ == "__main__":
    criar_tabela_fila()

    print(
        "Tabela fila_publicacao "
        "criada/verificada com sucesso."
    )

    print(
        "Data operacional de hoje:",
        data_operacional_atual()
    )

    print(
        "Data operacional de ontem:",
        data_operacional_ontem()
    )

    campeao = buscar_campeao_dia_anterior()

    if campeao:
        print(
            "Campeão de ontem:",
            campeao[
                "produto"
            ]
        )

        print(
            "Opportunity Score de ontem:",
            campeao[
                "opportunity_score"
            ]
        )

    else:
        print(
            "Nenhum campeão encontrado "
            "no dia anterior."
        )
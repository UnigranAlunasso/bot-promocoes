import sqlite3
from datetime import datetime, timedelta

from esquema_fila import (
    indice_fila_item_data_valido as _indice_fila_item_data_valido,
    validar_contrato_fila,
)

from caminhos import (
    exigir_banco_existente,
    resolver_caminho_banco,
)
from contratos_sqlite import validar_contratos_publicacao
from expressoes_sqlite import validar_expressoes_esquema
from triggers_publicacao import validar_triggers_publicacao
from validacao_comercial import avaliar_contexto

CAMINHO_BANCO = resolver_caminho_banco()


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
    """Compatibilidade: exige a estrutura instalada pela migração explícita."""

    caminho = exigir_banco_existente(
        CAMINHO_BANCO
    )
    conexao = sqlite3.connect(
        caminho.as_uri() + "?mode=ro",
        uri=True,
    )

    try:
        conexao.execute("SAVEPOINT bot_contrato_fila")
        cursor = conexao.cursor()
        tabela = cursor.execute("""
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'fila_publicacao' COLLATE NOCASE
            LIMIT 1
        """).fetchone()
        if tabela:
            try:
                validar_contrato_fila(cursor)
                validar_expressoes_esquema(cursor)
                validar_contratos_publicacao(cursor, tabelas=("fila_publicacao",))
                validar_triggers_publicacao(cursor, exigir_todos=True, tabelas_gravadas=("fila_publicacao",))
            except ValueError as erro:
                raise RuntimeError(f"Estrutura da fila incompatível: {erro}") from erro
        if not tabela or not _indice_fila_item_data_valido(cursor):
            raise RuntimeError(
                "Fila de publicação não migrada ou sem UNIQUE(item_id, "
                "data_operacional) não parcial com collations consistentes "
                "com as colunas. Execute "
                "migrar_publicacao.py --aplicar antes de inserir candidatos."
            )

    finally:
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
        exigir_banco_existente(CAMINHO_BANCO)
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

    conexao = sqlite3.connect(
        exigir_banco_existente(CAMINHO_BANCO),
        timeout=10,
    )
    conexao.execute(
        "PRAGMA busy_timeout = 10000"
    )

    try:
        cursor = conexao.cursor()

        cursor.execute("BEGIN IMMEDIATE")
        try:
            validar_expressoes_esquema(cursor)
            validar_contrato_fila(cursor)
            validar_contratos_publicacao(cursor, tabelas=("fila_publicacao",))
            validar_triggers_publicacao(cursor, exigir_todos=True, tabelas_gravadas=("fila_publicacao",))
            if not _indice_fila_item_data_valido(cursor):
                raise ValueError("UNIQUE(item_id, data_operacional) incompatível.")
        except ValueError as erro:
            raise RuntimeError(f"Estrutura da fila incompatível: {erro}") from erro

        elegivel, motivo, _ = avaliar_contexto(conexao, product_id=product_id, item_id=item_id,
            produto=produto, preco=preco, data_operacional=data_operacional)
        if not elegivel:
            conexao.rollback()
            print(motivo)
            return False

        # O índice único é a autoridade de concorrência. A cláusula de
        # conflito explicita preserva erros de integridade que não são a
        # duplicidade esperada de item + dia operacional.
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
        ON CONFLICT(item_id, data_operacional) DO NOTHING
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

        inseriu = cursor.rowcount == 1
        conexao.commit()
        return inseriu

    except Exception:
        conexao.rollback()
        raise

    finally:
        conexao.close()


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
        exigir_banco_existente(CAMINHO_BANCO)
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
        exigir_banco_existente(CAMINHO_BANCO)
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

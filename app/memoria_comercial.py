import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()

MIN_PUBLICACOES_GERAL = 20
MIN_PUBLICACOES_PADRAO = 5


# ============================================================
# BUSCAR HISTÓRICO
# ============================================================

def buscar_historico():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            categoria,
            visualizacoes,
            cliques,
            vendas,
            comissao,

            quantidade_palavras,
            quantidade_emojis,
            maiusculas,
            tem_exclamacao,
            tem_pergunta,
            relacionamento,
            problema_solucao,
            curiosidade

        FROM desempenho_publicacao

        WHERE visualizacoes > 0
    """)

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# MÉTRICAS
# ============================================================

def calcular_ctr(
    cliques,
    visualizacoes
):
    if not visualizacoes:
        return 0.0

    return (
        cliques
        / visualizacoes
    ) * 100


def calcular_conversao(
    vendas,
    cliques
):
    if not cliques:
        return 0.0

    return (
        vendas
        / cliques
    ) * 100


def calcular_vendas_por_mil(
    vendas,
    visualizacoes
):
    if not visualizacoes:
        return 0.0

    return (
        vendas
        / visualizacoes
    ) * 1000


# ============================================================
# RESUMIR GRUPO
# ============================================================

def resumir(
    registros
):
    quantidade = len(
        registros
    )

    visualizacoes = sum(
        item[1] or 0
        for item in registros
    )

    cliques = sum(
        item[2] or 0
        for item in registros
    )

    vendas = sum(
        item[3] or 0
        for item in registros
    )

    comissao = sum(
        item[4] or 0
        for item in registros
    )

    return {
        "publicacoes": quantidade,

        "visualizacoes":
            visualizacoes,

        "cliques":
            cliques,

        "vendas":
            vendas,

        "comissao":
            comissao,

        "ctr":
            calcular_ctr(
                cliques,
                visualizacoes
            ),

        "conversao":
            calcular_conversao(
                vendas,
                cliques
            ),

        "vendas_por_mil":
            calcular_vendas_por_mil(
                vendas,
                visualizacoes
            )
    }


# ============================================================
# ANALISAR UMA CARACTERÍSTICA
# ============================================================

def analisar_caracteristica(
    historico,
    indice,
    nome
):
    com_caracteristica = [
        item
        for item in historico
        if item[indice] == 1
    ]

    sem_caracteristica = [
        item
        for item in historico
        if item[indice] == 0
    ]

    print(
        "\n----------------------------"
    )

    print(
        "Característica:",
        nome
    )

    if (
        len(com_caracteristica)
        < MIN_PUBLICACOES_PADRAO
    ):
        print(
            "⚠️ Dados insuficientes."
        )

        print(
            "Publicações com característica:",
            len(com_caracteristica)
        )

        return

    dados_com = resumir(
        com_caracteristica
    )

    print(
        "Publicações:",
        dados_com["publicacoes"]
    )

    print(
        "CTR:",
        f"{dados_com['ctr']:.2f}%"
    )

    print(
        "Conversão:",
        f"{dados_com['conversao']:.2f}%"
    )

    print(
        "Vendas / 1.000 views:",
        f"{dados_com['vendas_por_mil']:.2f}"
    )

    if (
        len(sem_caracteristica)
        >= MIN_PUBLICACOES_PADRAO
    ):
        dados_sem = resumir(
            sem_caracteristica
        )

        print()

        print(
            "Comparação sem característica:"
        )

        print(
            "CTR:",
            f"{dados_sem['ctr']:.2f}%"
        )

        print(
            "Conversão:",
            f"{dados_sem['conversao']:.2f}%"
        )

        print(
            "Vendas / 1.000 views:",
            f"{dados_sem['vendas_por_mil']:.2f}"
        )


# ============================================================
# ANALISAR CATEGORIAS
# ============================================================

def analisar_categorias(
    historico
):
    categorias = {}

    for item in historico:
        categoria = (
            item[0]
            or "outros"
        )

        categorias.setdefault(
            categoria,
            []
        )

        categorias[
            categoria
        ].append(
            item
        )

    print(
        "\n================================"
    )

    print(
        "📦 MEMÓRIA POR CATEGORIA"
    )

    print(
        "================================"
    )

    for categoria, registros in sorted(
        categorias.items()
    ):
        print(
            "\nCategoria:",
            categoria
        )

        print(
            "Publicações:",
            len(registros)
        )

        if (
            len(registros)
            < MIN_PUBLICACOES_PADRAO
        ):
            print(
                "⚠️ Amostra insuficiente."
            )

            continue

        dados = resumir(
            registros
        )

        print(
            "CTR:",
            f"{dados['ctr']:.2f}%"
        )

        print(
            "Conversão:",
            f"{dados['conversao']:.2f}%"
        )

        print(
            "Vendas / 1.000 views:",
            f"{dados['vendas_por_mil']:.2f}"
        )


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    historico = buscar_historico()

    print(
        "\nMEMÓRIA COMERCIAL\n"
    )

    quantidade = len(
        historico
    )

    print(
        "Publicações com métricas:",
        quantidade
    )

    if quantidade < MIN_PUBLICACOES_GERAL:
        print()

        print(
            "🔒 APRENDIZADO AUTOMÁTICO BLOQUEADO."
        )

        print(
            "Motivo: histórico ainda pequeno."
        )

        print(
            "Necessário:",
            MIN_PUBLICACOES_GERAL
        )

        print(
            "Atual:",
            quantidade
        )

        print()

        print(
            "ℹ️ O Gemini ainda não deve receber "
            "esses dados como regra de estratégia."
        )

        return

    print()

    print(
        "✅ Amostra geral suficiente "
        "para procurar padrões."
    )

    analisar_categorias(
        historico
    )

    print(
        "\n================================"
    )

    print(
        "🧠 PADRÕES DE COPY"
    )

    print(
        "================================"
    )

    # Índices da consulta SQL:
    #
    # 7  = maiusculas
    # 8  = tem_exclamacao
    # 9  = tem_pergunta
    # 10 = relacionamento
    # 11 = problema_solucao
    # 12 = curiosidade

    analisar_caracteristica(
        historico,
        7,
        "MAIÚSCULAS"
    )

    analisar_caracteristica(
        historico,
        8,
        "EXCLAMAÇÃO"
    )

    analisar_caracteristica(
        historico,
        9,
        "PERGUNTA"
    )

    analisar_caracteristica(
        historico,
        10,
        "RELACIONAMENTO / PRESENTE"
    )

    analisar_caracteristica(
        historico,
        11,
        "PROBLEMA / SOLUÇÃO"
    )

    analisar_caracteristica(
        historico,
        12,
        "CURIOSIDADE"
    )


if __name__ == "__main__":
    executar()

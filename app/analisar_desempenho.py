import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()


# ============================================================
# FORMATAR PORCENTAGEM
# ============================================================

def formatar_percentual(valor):
    return f"{valor:.2f}%".replace(
        ".",
        ","
    )


# ============================================================
# FORMATAR DINHEIRO
# ============================================================

def formatar_dinheiro(valor):
    valor = valor or 0

    texto = f"{valor:,.2f}"

    texto = texto.replace(",", "X")
    texto = texto.replace(".", ",")
    texto = texto.replace("X", ".")

    return f"R$ {texto}"


# ============================================================
# CALCULAR TAXAS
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


def calcular_comissao_por_clique(
    comissao,
    cliques
):
    if not cliques:
        return 0.0

    return (
        comissao
        / cliques
    )


def calcular_comissao_por_mil_views(
    comissao,
    visualizacoes
):
    if not visualizacoes:
        return 0.0

    return (
        comissao
        / visualizacoes
    ) * 1000


# ============================================================
# BUSCAR PUBLICAÇÕES
# ============================================================

def buscar_publicacoes():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            fila_id,
            canal,
            categoria,
            produto,
            preco,
            opportunity_score,
            titulo,
            origem_titulo,
            visualizacoes,
            cliques,
            vendas,
            comissao,
            publicado_em
        FROM desempenho_publicacao
        ORDER BY publicado_em DESC
    """)

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# RESUMO GERAL
# ============================================================

def mostrar_resumo_geral(
    publicacoes
):
    total_publicacoes = len(
        publicacoes
    )

    visualizacoes = sum(
        item[8] or 0
        for item in publicacoes
    )

    cliques = sum(
        item[9] or 0
        for item in publicacoes
    )

    vendas = sum(
        item[10] or 0
        for item in publicacoes
    )

    comissao = sum(
        item[11] or 0
        for item in publicacoes
    )

    ctr = calcular_ctr(
        cliques,
        visualizacoes
    )

    conversao = calcular_conversao(
        vendas,
        cliques
    )

    vendas_mil = calcular_vendas_por_mil(
        vendas,
        visualizacoes
    )

    print(
        "\n================================"
    )

    print(
        "📊 RESUMO GERAL"
    )

    print(
        "================================"
    )

    print(
        "Publicações:",
        total_publicacoes
    )

    print(
        "Visualizações:",
        visualizacoes
    )

    print(
        "Cliques:",
        cliques
    )

    print(
        "Vendas:",
        vendas
    )

    print(
        "Comissão:",
        formatar_dinheiro(
            comissao
        )
    )

    print(
        "CTR:",
        formatar_percentual(
            ctr
        )
    )

    print(
        "Conversão clique → venda:",
        formatar_percentual(
            conversao
        )
    )

    print(
        "Vendas por 1.000 visualizações:",
        f"{vendas_mil:.2f}"
    )


# ============================================================
# ANÁLISE INDIVIDUAL
# ============================================================

def mostrar_publicacoes(
    publicacoes
):
    print(
        "\n================================"
    )

    print(
        "🔎 DESEMPENHO POR PUBLICAÇÃO"
    )

    print(
        "================================"
    )

    for item in publicacoes:
        (
            fila_id,
            canal,
            categoria,
            produto,
            preco,
            opportunity_score,
            titulo,
            origem_titulo,
            visualizacoes,
            cliques,
            vendas,
            comissao,
            publicado_em
        ) = item

        visualizacoes = (
            visualizacoes or 0
        )

        cliques = (
            cliques or 0
        )

        vendas = (
            vendas or 0
        )

        comissao = (
            comissao or 0
        )

        ctr = calcular_ctr(
            cliques,
            visualizacoes
        )

        conversao = calcular_conversao(
            vendas,
            cliques
        )

        vendas_mil = calcular_vendas_por_mil(
            vendas,
            visualizacoes
        )

        comissao_clique = (
            calcular_comissao_por_clique(
                comissao,
                cliques
            )
        )

        print(
            "\n----------------------------"
        )

        print(
            "Fila ID:",
            fila_id
        )

        print(
            "Canal:",
            canal
        )

        print(
            "Categoria:",
            categoria
        )

        print(
            "Produto:",
            produto
        )

        print(
            "Título:",
            titulo
        )

        print(
            "Origem:",
            origem_titulo
        )

        print(
            "Preço:",
            formatar_dinheiro(
                preco
            )
        )

        print(
            "Opportunity Score:",
            opportunity_score
        )

        print(
            "Visualizações:",
            visualizacoes
        )

        print(
            "Cliques:",
            cliques
        )

        print(
            "Vendas:",
            vendas
        )

        print(
            "CTR:",
            formatar_percentual(
                ctr
            )
        )

        print(
            "Conversão:",
            formatar_percentual(
                conversao
            )
        )

        print(
            "Vendas / 1.000 views:",
            f"{vendas_mil:.2f}"
        )

        print(
            "Comissão:",
            formatar_dinheiro(
                comissao
            )
        )

        print(
            "Comissão / clique:",
            formatar_dinheiro(
                comissao_clique
            )
        )

        print(
            "Publicado em:",
            publicado_em
        )


# ============================================================
# AGRUPAR POR CATEGORIA
# ============================================================

def analisar_categorias(
    publicacoes
):
    categorias = {}

    for item in publicacoes:
        categoria = (
            item[2]
            or "outros"
        )

        if categoria not in categorias:
            categorias[categoria] = {
                "publicacoes": 0,
                "visualizacoes": 0,
                "cliques": 0,
                "vendas": 0,
                "comissao": 0.0
            }

        dados = categorias[
            categoria
        ]

        dados["publicacoes"] += 1

        dados["visualizacoes"] += (
            item[8]
            or 0
        )

        dados["cliques"] += (
            item[9]
            or 0
        )

        dados["vendas"] += (
            item[10]
            or 0
        )

        dados["comissao"] += (
            item[11]
            or 0
        )

    print(
        "\n================================"
    )

    print(
        "📦 DESEMPENHO POR CATEGORIA"
    )

    print(
        "================================"
    )

    for categoria, dados in sorted(
        categorias.items()
    ):
        ctr = calcular_ctr(
            dados["cliques"],
            dados["visualizacoes"]
        )

        conversao = calcular_conversao(
            dados["vendas"],
            dados["cliques"]
        )

        vendas_mil = (
            calcular_vendas_por_mil(
                dados["vendas"],
                dados["visualizacoes"]
            )
        )

        print(
            "\n----------------------------"
        )

        print(
            "Categoria:",
            categoria
        )

        print(
            "Publicações:",
            dados["publicacoes"]
        )

        print(
            "Visualizações:",
            dados["visualizacoes"]
        )

        print(
            "Cliques:",
            dados["cliques"]
        )

        print(
            "CTR:",
            formatar_percentual(
                ctr
            )
        )

        print(
            "Vendas:",
            dados["vendas"]
        )

        print(
            "Conversão:",
            formatar_percentual(
                conversao
            )
        )

        print(
            "Vendas / 1.000 views:",
            f"{vendas_mil:.2f}"
        )

        print(
            "Comissão:",
            formatar_dinheiro(
                dados["comissao"]
            )
        )


# ============================================================
# GEMINI VS MANUAL
# ============================================================

def analisar_origem_titulo(
    publicacoes
):
    origens = {}

    for item in publicacoes:
        origem = (
            item[7]
            or "desconhecida"
        )

        if origem not in origens:
            origens[origem] = {
                "publicacoes": 0,
                "visualizacoes": 0,
                "cliques": 0,
                "vendas": 0,
                "comissao": 0.0
            }

        dados = origens[
            origem
        ]

        dados["publicacoes"] += 1

        dados["visualizacoes"] += (
            item[8]
            or 0
        )

        dados["cliques"] += (
            item[9]
            or 0
        )

        dados["vendas"] += (
            item[10]
            or 0
        )

        dados["comissao"] += (
            item[11]
            or 0
        )

    print(
        "\n================================"
    )

    print(
        "✍️ ORIGEM DOS TÍTULOS"
    )

    print(
        "================================"
    )

    for origem, dados in origens.items():
        ctr = calcular_ctr(
            dados["cliques"],
            dados["visualizacoes"]
        )

        conversao = calcular_conversao(
            dados["vendas"],
            dados["cliques"]
        )

        print(
            "\n----------------------------"
        )

        print(
            "Origem:",
            origem
        )

        print(
            "Publicações:",
            dados["publicacoes"]
        )

        print(
            "CTR:",
            formatar_percentual(
                ctr
            )
        )

        print(
            "Conversão:",
            formatar_percentual(
                conversao
            )
        )

        print(
            "Vendas:",
            dados["vendas"]
        )

        print(
            "Comissão:",
            formatar_dinheiro(
                dados["comissao"]
            )
        )


# ============================================================
# AVISO DE AMOSTRA
# ============================================================

def mostrar_aviso_amostra(
    publicacoes
):
    quantidade = len(
        publicacoes
    )

    print(
        "\n================================"
    )

    print(
        "🧠 MEMÓRIA COMERCIAL"
    )

    print(
        "================================"
    )

    if quantidade < 5:
        print(
            "⚠️ Ainda há poucos dados."
        )

        print(
            "O bot NÃO deve alterar sua estratégia "
            "com base nessa amostra."
        )

    elif quantidade < 20:
        print(
            "ℹ️ Já existem alguns sinais, "
            "mas ainda são preliminares."
        )

    else:
        print(
            "✅ Já existe histórico suficiente "
            "para começar a procurar padrões."
        )


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    publicacoes = buscar_publicacoes()

    print(
        "\nANÁLISE DE DESEMPENHO\n"
    )

    if not publicacoes:
        print(
            "ℹ️ Nenhuma publicação real "
            "disponível para análise."
        )

        return

    mostrar_resumo_geral(
        publicacoes
    )

    mostrar_publicacoes(
        publicacoes
    )

    analisar_categorias(
        publicacoes
    )

    analisar_origem_titulo(
        publicacoes
    )

    mostrar_aviso_amostra(
        publicacoes
    )


if __name__ == "__main__":
    executar()

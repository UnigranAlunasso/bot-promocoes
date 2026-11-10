import sqlite3

from caminhos import resolver_caminho_banco

CAMINHO_BANCO = resolver_caminho_banco()

MIN_PUBLICACOES_GERAL = 20
MIN_PUBLICACOES_CATEGORIA = 5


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


def calcular_vendas_mil(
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
# BUSCAR HISTÓRICO GERAL
# ============================================================

def contar_historico():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT COUNT(*)
        FROM desempenho_publicacao
        WHERE visualizacoes > 0
    """)

    quantidade = cursor.fetchone()[0]

    conexao.close()

    return quantidade


# ============================================================
# BUSCAR DADOS DA CATEGORIA
# ============================================================

def buscar_categoria(
    categoria
):
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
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

        WHERE categoria = ?
          AND visualizacoes > 0
    """, (
        categoria,
    ))

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# RESUMIR PADRÃO
# ============================================================

def resumir_padrao(
    registros,
    indice
):
    selecionados = [
        item
        for item in registros
        if item[indice] == 1
    ]

    if len(selecionados) < 3:
        return None

    visualizacoes = sum(
        item[0] or 0
        for item in selecionados
    )

    cliques = sum(
        item[1] or 0
        for item in selecionados
    )

    vendas = sum(
        item[2] or 0
        for item in selecionados
    )

    return {
        "publicacoes":
            len(selecionados),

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

        "vendas_mil":
            calcular_vendas_mil(
                vendas,
                visualizacoes
            )
    }


# ============================================================
# GERAR CONTEXTO
# ============================================================

def gerar_contexto_memoria(
    categoria
):
    total_geral = contar_historico()

    # ========================================================
    # TRAVA GERAL
    # ========================================================

    if total_geral < MIN_PUBLICACOES_GERAL:
        return ""

    registros = buscar_categoria(
        categoria
    )

    # ========================================================
    # TRAVA POR CATEGORIA
    # ========================================================

    if len(registros) < MIN_PUBLICACOES_CATEGORIA:
        return ""

    visualizacoes = sum(
        item[0] or 0
        for item in registros
    )

    cliques = sum(
        item[1] or 0
        for item in registros
    )

    vendas = sum(
        item[2] or 0
        for item in registros
    )

    ctr_categoria = calcular_ctr(
        cliques,
        visualizacoes
    )

    conversao_categoria = calcular_conversao(
        vendas,
        cliques
    )

    # Índices:
    #
    # 6  maiúsculas
    # 7  exclamação
    # 8  pergunta
    # 9  relacionamento
    # 10 problema/solução
    # 11 curiosidade

    padroes = {
        "maiúsculas":
            resumir_padrao(
                registros,
                6
            ),

        "exclamação":
            resumir_padrao(
                registros,
                7
            ),

        "pergunta":
            resumir_padrao(
                registros,
                8
            ),

        "relacionamento/presente":
            resumir_padrao(
                registros,
                9
            ),

        "problema/solução":
            resumir_padrao(
                registros,
                10
            ),

        "curiosidade":
            resumir_padrao(
                registros,
                11
            )
    }

    linhas = []

    linhas.append(
        "DADOS HISTÓRICOS DO NOSSO CANAL:"
    )

    linhas.append(
        f"Categoria: {categoria}"
    )

    linhas.append(
        f"Publicações analisadas: {len(registros)}"
    )

    linhas.append(
        (
            "CTR médio da categoria: "
            f"{ctr_categoria:.2f}%"
        )
    )

    linhas.append(
        (
            "Conversão média da categoria: "
            f"{conversao_categoria:.2f}%"
        )
    )

    linhas.append("")

    linhas.append(
        "Sinais observados:"
    )

    encontrou_padrao = False

    for nome, dados in padroes.items():
        if not dados:
            continue

        encontrou_padrao = True

        linhas.append(
            (
                f"- {nome}: "
                f"{dados['publicacoes']} posts, "
                f"CTR {dados['ctr']:.2f}%, "
                f"conversão "
                f"{dados['conversao']:.2f}%"
            )
        )

    if not encontrou_padrao:
        linhas.append(
            "- Ainda não há padrões específicos suficientes."
        )

    linhas.append("")

    linhas.append(
        (
            "Use estes dados apenas como contexto. "
            "Não copie títulos anteriores."
        )
    )

    linhas.append(
        (
            "Não invente urgência, desconto, estoque, "
            "qualidade ou qualquer informação do produto."
        )
    )

    return "\n".join(
        linhas
    )


# ============================================================
# TESTE
# ============================================================

def executar():
    print(
        "\nCONTEXTO DE MEMÓRIA PARA GEMINI\n"
    )

    contexto = gerar_contexto_memoria(
        "moda"
    )

    if not contexto:
        print(
            "🔒 Memória ainda não liberada."
        )

        print(
            "Gemini continuará usando apenas "
            "as regras normais do prompt."
        )

        return

    print(
        contexto
    )


if __name__ == "__main__":
    executar()

from desempenho import (
    listar_desempenho,
    atualizar_metricas
)


# ============================================================
# FORMATAR DINHEIRO
# ============================================================

def formatar_dinheiro(valor):
    if valor is None:
        valor = 0

    texto = f"{valor:,.2f}"

    texto = texto.replace(",", "X")
    texto = texto.replace(".", ",")
    texto = texto.replace("X", ".")

    return f"R$ {texto}"


# ============================================================
# LER INTEIRO OPCIONAL
# ============================================================

def ler_inteiro(
    mensagem,
    valor_atual
):
    entrada = input(
        mensagem
    ).strip()

    if not entrada:
        return valor_atual

    try:
        valor = int(
            entrada
        )

        if valor < 0:
            print(
                "❌ O valor não pode ser negativo."
            )

            return None

        return valor

    except ValueError:
        print(
            "❌ Digite um número inteiro."
        )

        return None


# ============================================================
# LER DINHEIRO OPCIONAL
# ============================================================

def ler_dinheiro(
    mensagem,
    valor_atual
):
    entrada = input(
        mensagem
    ).strip()

    if not entrada:
        return valor_atual

    entrada = entrada.replace(
        "R$",
        ""
    )

    entrada = entrada.strip()

    # Aceita:
    # 12,50
    # 12.50
    entrada = entrada.replace(
        ",",
        "."
    )

    try:
        valor = float(
            entrada
        )

        if valor < 0:
            print(
                "❌ O valor não pode ser negativo."
            )

            return None

        return valor

    except ValueError:
        print(
            "❌ Valor de comissão inválido."
        )

        return None


# ============================================================
# MOSTRAR PUBLICAÇÕES
# ============================================================

def mostrar_publicacoes(
    resultados
):
    print(
        "\nPUBLICAÇÕES COM DESEMPENHO\n"
    )

    for item in resultados:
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
            publicado_em,
            atualizado_em
        ) = item

        print(
            "----------------------------"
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
            "Publicado em:",
            publicado_em
        )


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    resultados = listar_desempenho()

    if not resultados:
        print(
            "\nMÉTRICAS DE DESEMPENHO\n"
        )

        print(
            "ℹ️ Ainda não existe publicação real "
            "para atualizar."
        )

        return

    mostrar_publicacoes(
        resultados
    )

    print()

    try:
        fila_id = int(
            input(
                "Fila ID que deseja atualizar: "
            )
        )

    except ValueError:
        print(
            "❌ ID inválido."
        )

        return

    # Procura a publicação escolhida.
    escolhida = None

    for item in resultados:
        if item[0] == fila_id:
            escolhida = item
            break

    if not escolhida:
        print(
            "❌ Publicação não encontrada."
        )

        return

    canal = escolhida[1]

    visualizacoes_atual = escolhida[8]
    cliques_atual = escolhida[9]
    vendas_atual = escolhida[10]
    comissao_atual = escolhida[11]

    print(
        "\nDeixe vazio e pressione ENTER "
        "para manter o valor atual.\n"
    )

    visualizacoes = ler_inteiro(
        (
            f"Visualizações "
            f"[{visualizacoes_atual}]: "
        ),
        visualizacoes_atual
    )

    if visualizacoes is None:
        return

    cliques = ler_inteiro(
        (
            f"Cliques "
            f"[{cliques_atual}]: "
        ),
        cliques_atual
    )

    if cliques is None:
        return

    vendas = ler_inteiro(
        (
            f"Vendas "
            f"[{vendas_atual}]: "
        ),
        vendas_atual
    )

    if vendas is None:
        return

    comissao = ler_dinheiro(
        (
            f"Comissão "
            f"[{formatar_dinheiro(comissao_atual)}]: "
        ),
        comissao_atual
    )

    if comissao is None:
        return

    # ========================================================
    # VERIFICAÇÕES BÁSICAS
    # ========================================================

    if cliques > visualizacoes:
        print(
            "\n⚠️ Cliques estão maiores "
            "que visualizações."
        )

        confirmar = input(
            "Salvar mesmo assim? (s/n): "
        ).strip().lower()

        if confirmar != "s":
            print(
                "❌ Alteração cancelada."
            )

            return

    if vendas > cliques and cliques > 0:
        print(
            "\n⚠️ Vendas estão maiores que cliques."
        )

        confirmar = input(
            "Salvar mesmo assim? (s/n): "
        ).strip().lower()

        if confirmar != "s":
            print(
                "❌ Alteração cancelada."
            )

            return

    # ========================================================
    # MOSTRAR ANTES DE SALVAR
    # ========================================================

    print(
        "\n================================"
    )

    print(
        "📊 NOVAS MÉTRICAS"
    )

    print(
        "================================"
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
        "================================"
    )

    confirmar = input(
        "Salvar métricas? (s/n): "
    ).strip().lower()

    if confirmar != "s":
        print(
            "❌ Alteração cancelada."
        )

        return

    sucesso, mensagem = atualizar_metricas(
        fila_id=fila_id,
        canal=canal,
        visualizacoes=visualizacoes,
        cliques=cliques,
        vendas=vendas,
        comissao=comissao
    )

    if sucesso:
        print(
            "\n✅ Métricas atualizadas."
        )

        print(
            "🧠 Esses dados agora fazem parte "
            "da memória comercial."
        )

    else:
        print(
            "\n❌ Não foi possível atualizar."
        )

        print(
            mensagem
        )


if __name__ == "__main__":
    executar()
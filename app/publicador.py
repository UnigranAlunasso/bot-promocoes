import sqlite3

from caminhos import resolver_caminho_banco

from seguranca_publicacao import (
    garantir_tabelas_seguranca,
    validar_status,
    validar_mensagem,
    validar_link_afiliado,
    registrar_auditoria,
    modo_simulacao,
    publicacao_ativa
)


CAMINHO_BANCO = resolver_caminho_banco()
CANAL = "telegram"


# ============================================================
# BUSCAR MENSAGENS PRONTAS
# ============================================================

def listar_mensagens_prontas():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            categoria,
            produto,
            opportunity_score,
            mensagem_final,
            copy_gerada_em
        FROM fila_publicacao
        WHERE status = 'mensagem_pronta'
          AND mensagem_final IS NOT NULL
          AND affiliate_url IS NOT NULL
        ORDER BY
            opportunity_score DESC,
            id ASC
    """)

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# BUSCAR UMA PROMOÇÃO
# ============================================================

def buscar_promocao(id_fila):
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            categoria,
            produto,
            affiliate_url,
            mensagem_final,
            status
        FROM fila_publicacao
        WHERE id = ?
    """, (
        id_fila,
    ))

    resultado = cursor.fetchone()

    conexao.close()

    return resultado


# ============================================================
# VALIDAR PROMOÇÃO PARA SIMULAÇÃO
# ============================================================

def validar_para_simulacao(
    status,
    mensagem,
    affiliate_url
):
    valido, motivo = validar_status(
        status
    )

    if not valido:
        return False, motivo

    valido, motivo = validar_mensagem(
        mensagem
    )

    if not valido:
        return False, motivo

    valido, motivo = validar_link_afiliado(
        affiliate_url
    )

    if not valido:
        return False, motivo

    return (
        True,
        "Promoção válida para simulação."
    )


# ============================================================
# SIMULAR PUBLICAÇÃO
# ============================================================

def simular_publicacao(promocao):
    (
        id_fila,
        categoria,
        produto,
        affiliate_url,
        mensagem_final,
        status
    ) = promocao

    valido, motivo = validar_para_simulacao(
        status=status,
        mensagem=mensagem_final,
        affiliate_url=affiliate_url
    )

    if not valido:
        print(
            "\n❌ PUBLICAÇÃO BLOQUEADA"
        )

        print(
            "Motivo:",
            motivo
        )

        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=None,
            acao="simulacao_bloqueada",
            motivo=motivo,
            mensagem=mensagem_final
        )

        return

    print(
        "\n================================"
    )

    print(
        "🧪 SIMULAÇÃO DE PUBLICAÇÃO"
    )

    print(
        "================================"
    )

    print(
        f"\nID: {id_fila}"
    )

    print(
        f"Categoria: {categoria}"
    )

    print(
        f"Produto: {produto}"
    )

    print(
        "\n📤 SERIA ENVIADO:\n"
    )

    print(
        mensagem_final
    )

    print(
        "\n================================"
    )

    print(
        "✅ Validação de segurança: OK"
    )

    print(
        "✅ Link afiliado: OK"
    )

    print(
        "✅ Status da promoção: OK"
    )

    print(
        "✅ Mensagem: OK"
    )

    print()

    print(
        "🔒 Nada foi enviado."
    )

    print(
        "🔒 Status continua: mensagem_pronta"
    )

    print(
        "🔒 Publicação real ativa:",
        publicacao_ativa()
    )

    print(
        "🔒 Modo simulação:",
        modo_simulacao()
    )

    registrar_auditoria(
        fila_id=id_fila,
        canal=CANAL,
        destino=None,
        acao="simulacao_aprovada",
        motivo="Todas as validações locais passaram.",
        mensagem=mensagem_final
    )


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    garantir_tabelas_seguranca()

    print(
        "\nPUBLICADOR SEGURO\n"
    )

    print(
        "Modo simulação:",
        modo_simulacao()
    )

    print(
        "Publicação real ativa:",
        publicacao_ativa()
    )

    print()

    promocoes = listar_mensagens_prontas()

    if not promocoes:
        print(
            "Nenhuma promoção pronta para publicar."
        )

        return

    print(
        "Promoções disponíveis:\n"
    )

    for item in promocoes:
        (
            id_fila,
            categoria,
            produto,
            opportunity_score,
            mensagem_final,
            copy_gerada_em
        ) = item

        print(
            "----------------------------"
        )

        print(
            "ID:",
            id_fila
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
            "Opportunity Score:",
            opportunity_score
        )

        print(
            "Copy gerada em:",
            copy_gerada_em
        )

    print()

    try:
        id_escolhido = int(
            input(
                "ID para simular publicação: "
            )
        )

    except ValueError:
        print(
            "❌ ID inválido."
        )

        return

    promocao = buscar_promocao(
        id_escolhido
    )

    if not promocao:
        print(
            "❌ Promoção não encontrada."
        )

        return

    simular_publicacao(
        promocao
    )


if __name__ == "__main__":
    executar()

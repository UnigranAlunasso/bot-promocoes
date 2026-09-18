from llm_router import (
    gerar_copy_gemini,
    separar_copy
)


def executar():
    produto = (
        "Bolsa Feminina Média Transversal "
        "Tote De Mão Cor Amêndoa"
    )

    categoria = "moda"

    print(
        "\nTESTE GEMINI - COPY\n"
    )

    print(
        "Produto:",
        produto
    )

    print(
        "Categoria:",
        categoria
    )

    print(
        "\nChamando Gemini..."
    )

    try:
        resposta = gerar_copy_gemini(
            produto=produto,
            categoria=categoria
        )

        print(
            "\n================================"
        )

        print(
            "RESPOSTA BRUTA"
        )

        print(
            "================================"
        )

        print(
            repr(resposta)
        )

        chamada, restante = separar_copy(
            resposta
        )

        print(
            "\n================================"
        )

        print(
            "RESULTADO PROCESSADO"
        )

        print(
            "================================"
        )

        print(
            "Gancho:",
            chamada
        )

        print(
            "Restante:",
            restante
        )

        print(
            "\n✅ Gemini respondeu sem erro."
        )

    except Exception as erro:
        print(
            "\n❌ GEMINI DEU ERRO"
        )

        print(
            "Tipo:",
            type(erro).__name__
        )

        print(
            "Mensagem:"
        )

        print(
            erro
        )


if __name__ == "__main__":
    executar()
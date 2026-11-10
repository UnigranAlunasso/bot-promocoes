from groq_adapter import gerar_texto_groq

from llm_router import (
    gerar_copy,
    separar_copy,
    montar_prompt_copy,
    escolher_estilo,
    extrair_chamada,
    validar_chamada_contextual,
)


PRODUTO = "Kit Starlink MINI Internet Via Satélite"
CATEGORIA = "tecnologia"


def executar(produto=PRODUTO, categoria=CATEGORIA):
    """Executa o teste somente por chamada explícita."""
    print("\nTESTE MULTI-IA DE TÍTULOS\n")
    print("Produto:", produto)
    print("Categoria:", categoria)

    print("\n🤖 Gerando com Gemini...")

    try:
        resposta_gemini = gerar_copy(
            produto=produto,
            categoria=categoria,
            provedor="gemini",
        )

        titulo_gemini, _ = separar_copy(resposta_gemini)

        passou, motivo = validar_chamada_contextual(
            chamada=titulo_gemini,
            produto=produto,
            categoria=categoria,
        )

        print("\n----------------------------")
        print("IA: Gemini")
        print("Título:", titulo_gemini)
        print("Passou no Python:", passou)
        print("Validação:", motivo)

    except Exception as erro:
        print("\n❌ Gemini falhou:")
        print(erro)

    print("\n⚡ Gerando com Groq...")

    try:
        estilo = escolher_estilo(categoria)
        prompt = montar_prompt_copy(
            produto=produto,
            categoria=categoria,
            estilo=estilo,
        )

        resposta_groq = gerar_texto_groq(prompt, max_tokens=600)
        titulo_groq = extrair_chamada(resposta_groq)

        passou, motivo = validar_chamada_contextual(
            chamada=titulo_groq,
            produto=produto,
            categoria=categoria,
        )

        print("\n----------------------------")
        print("IA: Groq")
        print("Título:", titulo_groq)
        print("Passou no Python:", passou)
        print("Validação:", motivo)

    except Exception as erro:
        print("\n❌ Groq falhou:")
        print(erro)

    print("\n============================")
    print("🔒 TESTE APENAS.")
    print("🔒 Banco não foi alterado.")
    print("🔒 Nada foi enviado ao WhatsApp.")
    print("============================")


if __name__ == "__main__":
    executar()

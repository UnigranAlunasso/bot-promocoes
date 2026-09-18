import os

import httpx
from dotenv import load_dotenv


load_dotenv()


# ============================================================
# CONFIGURAÇÃO
# ============================================================

GROQ_API_KEY = os.getenv(
    "GROQ_API_KEY"
)

GROQ_MODEL = os.getenv(
    "GROQ_MODEL",
    "openai/gpt-oss-120b",
).strip()

GROQ_TIMEOUT = float(
    os.getenv(
        "GROQ_TIMEOUT",
        "30",
    )
)

GROQ_URL = (
    "https://api.groq.com/openai/v1/"
    "chat/completions"
)


# ============================================================
# STATUS
# ============================================================

def status_groq():
    return {
        "ativo":
            bool(GROQ_API_KEY),

        "tem_chave":
            bool(GROQ_API_KEY),

        "modelo":
            GROQ_MODEL,

        "modo":
            (
                "api"
                if GROQ_API_KEY
                else "sem_chave"
            ),
    }


# ============================================================
# EXTRAIR TEXTO
# ============================================================

def extrair_texto_resposta(dados):
    if not isinstance(
        dados,
        dict,
    ):
        return None

    escolhas = dados.get(
        "choices"
    )

    if not isinstance(
        escolhas,
        list,
    ):
        return None

    if not escolhas:
        return None

    primeira = escolhas[0]

    if not isinstance(
        primeira,
        dict,
    ):
        return None

    mensagem = primeira.get(
        "message"
    )

    if not isinstance(
        mensagem,
        dict,
    ):
        return None

    texto = mensagem.get(
        "content"
    )

    if not texto:
        return None

    return str(
        texto
    ).strip()


# ============================================================
# GERAR TEXTO
# ============================================================

def gerar_texto_groq(
    prompt,
    max_tokens=600,
):
    if not GROQ_API_KEY:
        raise RuntimeError(
            "GROQ_API_KEY não encontrada no .env"
        )

    # GPT-OSS usa tokens internos de raciocínio.
    # Para títulos curtos não precisamos de raciocínio pesado.
    limite_tokens = max(
        int(max_tokens),
        600,
    )

    payload = {
        "model":
            GROQ_MODEL,

        "messages": [
            {
                "role":
                    "user",

                "content":
                    prompt,
            }
        ],

        "max_completion_tokens":
            limite_tokens,

        "reasoning_effort":
            "low",

        "include_reasoning":
            False,

        "temperature":
            0.6,

        "top_p":
            0.95,
    }

    headers = {
        "Authorization":
            f"Bearer {GROQ_API_KEY}",

        "Content-Type":
            "application/json",
    }

    with httpx.Client(
        timeout=GROQ_TIMEOUT,
        trust_env=False,
    ) as client:
        resposta = client.post(
            GROQ_URL,
            headers=headers,
            json=payload,
        )

    if resposta.status_code >= 400:
        detalhe = resposta.text[
            :700
        ]

        raise RuntimeError(
            (
                "Groq respondeu HTTP "
                f"{resposta.status_code}: "
                f"{detalhe}"
            )
        )

    dados = resposta.json()

    texto = extrair_texto_resposta(
        dados
    )

    if not texto:
        # Ajuda a descobrir se o limite acabou
        # antes da resposta final.
        finish_reason = None

        try:
            finish_reason = (
                dados["choices"][0].get(
                    "finish_reason"
                )
            )
        except Exception:
            pass

        raise RuntimeError(
            (
                "Groq respondeu sem texto final. "
                "finish_reason="
                f"{finish_reason}"
            )
        )

    return texto


# ============================================================
# TESTE
# ============================================================

def testar_groq():
    print(
        "\nGROQ ADAPTER\n"
    )

    status = status_groq()

    print(
        "Modelo:",
        status["modelo"]
    )

    print(
        "Chave configurada:",
        status["tem_chave"]
    )

    if not status[
        "tem_chave"
    ]:
        print(
            "❌ GROQ_API_KEY não encontrada."
        )

        return

    print(
        "\n🔄 Testando conexão..."
    )

    try:
        resposta = gerar_texto_groq(
            (
                "Responda somente com "
                "a expressão GROQ_OK. "
                "Não escreva mais nada."
            ),
            max_tokens=100,
        )

        print(
            "\nResposta:"
        )

        print(
            resposta
        )

        if (
            "GROQ_OK"
            in resposta.upper()
        ):
            print(
                "\n✅ GROQ CONECTADA."
            )

        else:
            print(
                "\n⚠️ A API respondeu, "
                "mas não seguiu exatamente "
                "o teste."
            )

            print(
                "✅ A conexão está funcionando."
            )

    except Exception as erro:
        print(
            "\n❌ ERRO AO TESTAR GROQ:"
        )

        print(
            erro
        )


if __name__ == "__main__":
    testar_groq()
import os

from dotenv import load_dotenv


load_dotenv()


# ============================================================
# CONFIGURAÇÕES
# ============================================================

XAI_API_KEY = os.getenv(
    "XAI_API_KEY"
)

GROK_ATIVO = (
    os.getenv(
        "GROK_ATIVO",
        "false"
    )
    .strip()
    .lower()
    in {
        "1",
        "true",
        "sim",
        "yes",
        "on"
    }
)


# ============================================================
# STATUS
# ============================================================

def status_grok():
    return {
        "ativo": GROK_ATIVO,
        "tem_chave": bool(
            XAI_API_KEY
        ),
        "modo": (
            "ativo"
            if GROK_ATIVO
            else "desligado"
        )
    }


# ============================================================
# SINAL DE TENDÊNCIA
# ============================================================

def obter_sinal_grok(
    termo
):
    """
    Futuramente consulta Grok/xAI.

    REGRA:
    Grok fornece somente um SINAL.

    Ele NÃO pode decidir:
    - preço
    - desconto
    - cupom
    - Deal Score
    - Opportunity Score
    - publicação

    Enquanto GROK_ATIVO=false,
    nenhuma chamada externa é realizada.
    """

    if not GROK_ATIVO:
        return {
            "disponivel": False,
            "fonte": "grok",
            "termo": termo,
            "motivo": (
                "Grok desativado para "
                "evitar custo de API."
            ),
            "sinal": None
        }

    if not XAI_API_KEY:
        return {
            "disponivel": False,
            "fonte": "grok",
            "termo": termo,
            "motivo": (
                "XAI_API_KEY não configurada."
            ),
            "sinal": None
        }

    # Não fazemos chamada paga ainda.
    #
    # A integração real será colocada aqui
    # somente quando confirmarmos que existe
    # crédito gratuito ou outra forma sem
    # custo adicional.

    return {
        "disponivel": False,
        "fonte": "grok",
        "termo": termo,
        "motivo": (
            "Integração xAI preparada, "
            "mas chamada de API bloqueada "
            "por segurança de custo."
        ),
        "sinal": None
    }


# ============================================================
# TESTE
# ============================================================

if __name__ == "__main__":
    print(
        "\n================================"
    )

    print(
        "🧠 GROK ADAPTER"
    )

    print(
        "================================"
    )

    status = status_grok()

    print(
        "Ativo:",
        status["ativo"]
    )

    print(
        "API key configurada:",
        status["tem_chave"]
    )

    print(
        "Modo:",
        status["modo"]
    )

    print(
        "\nTeste de sinal:"
    )

    resultado = obter_sinal_grok(
        "controle ps5"
    )

    print(
        resultado
    )
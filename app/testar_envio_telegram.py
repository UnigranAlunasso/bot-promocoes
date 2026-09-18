import os

import httpx
from dotenv import load_dotenv

from seguranca_publicacao import (
    registrar_auditoria,
    modo_simulacao,
    publicacao_ativa
)


load_dotenv()


TELEGRAM_BOT_TOKEN = os.getenv(
    "TELEGRAM_BOT_TOKEN"
)

TELEGRAM_CHAT_ID = os.getenv(
    "TELEGRAM_CHAT_ID_AUTORIZADO"
)

TELEGRAM_TESTE_ATIVO = (
    os.getenv(
        "TELEGRAM_TESTE_ATIVO",
        "false"
    )
    .strip()
    .lower()
    in {
        "true",
        "1",
        "sim",
        "yes",
        "on"
    }
)


# ============================================================
# VALIDAR CONFIGURAÇÃO
# ============================================================

def validar_configuracao():
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN não encontrado."
        )

    if not TELEGRAM_CHAT_ID:
        raise RuntimeError(
            "TELEGRAM_CHAT_ID_AUTORIZADO não encontrado."
        )

    # O sistema normal de promoções TEM que continuar travado.
    if not modo_simulacao():
        raise RuntimeError(
            "MODO_SIMULACAO precisa continuar true."
        )

    if publicacao_ativa():
        raise RuntimeError(
            "PUBLICACAO_ATIVA precisa continuar false."
        )

    # Trava exclusiva do teste
    if not TELEGRAM_TESTE_ATIVO:
        raise RuntimeError(
            "TELEGRAM_TESTE_ATIVO está false."
        )


# ============================================================
# API TELEGRAM
# ============================================================

def chamar_api(
    metodo,
    dados=None
):
    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/"
        f"{metodo}"
    )

    resposta = httpx.post(
        url,
        data=dados or {},
        timeout=15
    )

    resultado = resposta.json()

    if not resultado.get("ok"):
        descricao = resultado.get(
            "description",
            "Erro desconhecido."
        )

        raise RuntimeError(
            f"Telegram respondeu: {descricao}"
        )

    return resultado["result"]


# ============================================================
# CONFIRMAR BOT E CANAL
# ============================================================

def verificar_destino():
    bot = chamar_api(
        "getMe"
    )

    chat = chamar_api(
        "getChat",
        {
            "chat_id": TELEGRAM_CHAT_ID
        }
    )

    administradores = chamar_api(
        "getChatAdministrators",
        {
            "chat_id": TELEGRAM_CHAT_ID
        }
    )

    bot_id = bot["id"]

    admin_bot = None

    for admin in administradores:
        usuario = admin.get(
            "user",
            {}
        )

        if usuario.get("id") == bot_id:
            admin_bot = admin
            break

    if not admin_bot:
        raise RuntimeError(
            "Bot não é administrador do canal."
        )

    if not admin_bot.get(
        "can_post_messages",
        False
    ):
        raise RuntimeError(
            "Bot não possui permissão para publicar."
        )

    return (
        bot,
        chat
    )


# ============================================================
# ENVIAR TESTE
# ============================================================

def enviar_teste():
    validar_configuracao()

    print(
        "\nTESTE CONTROLADO DO TELEGRAM\n"
    )

    bot, chat = verificar_destino()

    print(
        "Bot:",
        f"@{bot.get('username')}"
    )

    print(
        "Canal:",
        chat.get("title")
    )

    print()

    print(
        "🔒 Sistema de promoções continua bloqueado."
    )

    print(
        "🔒 Este script só pode enviar a mensagem técnica."
    )

    mensagem = (
        "✅ Teste técnico do bot concluído.\n\n"
        "Canal conectado com sucesso."
    )

    confirmacao = input(
        "\nEnviar mensagem de TESTE para o canal? (s/n): "
    ).strip().lower()

    if confirmacao != "s":
        print(
            "❌ Teste cancelado."
        )

        return

    resultado = chamar_api(
        "sendMessage",
        {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": mensagem
        }
    )

    mensagem_id = resultado.get(
        "message_id"
    )

    registrar_auditoria(
        fila_id=None,
        canal="telegram",
        destino=TELEGRAM_CHAT_ID,
        acao="teste_tecnico_enviado",
        motivo=(
            f"Mensagem técnica enviada. "
            f"message_id={mensagem_id}"
        ),
        mensagem=mensagem
    )

    print(
        "\n✅ TESTE ENVIADO COM SUCESSO."
    )

    print(
        "Message ID:",
        mensagem_id
    )

    print()

    print(
        "🔒 Nenhuma promoção foi enviada."
    )

    print(
        "🔒 PUBLICACAO_ATIVA continua false."
    )

    print(
        "🔒 MODO_SIMULACAO continua true."
    )

    print()

    print(
        "⚠️ Agora volte TELEGRAM_TESTE_ATIVO para false."
    )


if __name__ == "__main__":
    enviar_teste()
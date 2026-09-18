import os

import httpx
from dotenv import load_dotenv


load_dotenv()


TELEGRAM_BOT_TOKEN = os.getenv(
    "TELEGRAM_BOT_TOKEN"
)


def verificar_token():
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN não encontrado no .env"
        )

    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/getMe"
    )

    resposta = httpx.get(
        url,
        timeout=15
    )

    dados = resposta.json()

    if not dados.get("ok"):
        raise RuntimeError(
            "Token do Telegram inválido."
        )

    bot = dados["result"]

    print(
        "✅ Bot conectado:"
    )

    print(
        f"@{bot.get('username')}"
    )


def descobrir_canais():
    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/getUpdates"
    )

    resposta = httpx.get(
        url,
        params={
            "allowed_updates": [
                "channel_post",
                "edited_channel_post",
                "my_chat_member"
            ]
        },
        timeout=15
    )

    dados = resposta.json()

    if not dados.get("ok"):
        print(
            "❌ Não foi possível consultar updates."
        )

        return

    encontrados = {}

    for update in dados.get(
        "result",
        []
    ):
        chat = None

        if "channel_post" in update:
            chat = update[
                "channel_post"
            ].get(
                "chat"
            )

        elif "edited_channel_post" in update:
            chat = update[
                "edited_channel_post"
            ].get(
                "chat"
            )

        elif "my_chat_member" in update:
            chat = update[
                "my_chat_member"
            ].get(
                "chat"
            )

        if not chat:
            continue

        if chat.get("type") != "channel":
            continue

        chat_id = str(
            chat.get("id")
        )

        titulo = chat.get(
            "title",
            "Sem nome"
        )

        encontrados[
            chat_id
        ] = titulo

    if not encontrados:
        print(
            "\n⚠️ Nenhum canal encontrado ainda."
        )

        print(
            "\nFaça o seguinte:"
        )

        print(
            "1. Vá no canal ACHADINHOS CLUB."
        )

        print(
            "2. Envie manualmente uma mensagem:"
        )

        print(
            "teste"
        )

        print(
            "3. Rode este arquivo novamente."
        )

        return

    print(
        "\n📡 CANAIS ENCONTRADOS:\n"
    )

    for chat_id, titulo in encontrados.items():
        print(
            "Canal:",
            titulo
        )

        print(
            "Chat ID:",
            chat_id
        )

        print(
            "----------------------------"
        )


if __name__ == "__main__":
    verificar_token()
    descobrir_canais()
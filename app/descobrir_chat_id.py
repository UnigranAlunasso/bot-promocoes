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

    try:
        resposta = httpx.get(
            url,
            timeout=15
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao validar o bot do Telegram.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao validar o bot do Telegram:", erro)
        return False

    try:
        dados = resposta.json()
    except ValueError:
        print("❌ Telegram retornou JSON inválido ao validar o bot.")
        return False

    if not dados.get("ok"):
        print("❌ Token do Telegram inválido.")
        return False

    bot = dados["result"]

    print(
        "✅ Bot conectado:"
    )

    print(
        f"@{bot.get('username')}"
    )

    return True


def descobrir_canais():
    if not TELEGRAM_BOT_TOKEN:
        print("❌ TELEGRAM_BOT_TOKEN não encontrado no .env")
        return False

    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/getUpdates"
    )

    try:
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
    except httpx.TimeoutException:
        print("❌ Timeout ao consultar updates do Telegram.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao consultar updates do Telegram:", erro)
        return False

    try:
        dados = resposta.json()
    except ValueError:
        print("❌ Telegram retornou JSON inválido ao consultar updates.")
        return False

    if not dados.get("ok"):
        print(
            "❌ Não foi possível consultar updates."
        )

        return False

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

    return True


if __name__ == "__main__":
    token_ok = verificar_token()
    canais_ok = descobrir_canais() if token_ok else False
    raise SystemExit(0 if token_ok and canais_ok else 1)

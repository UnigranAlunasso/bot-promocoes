import os

import httpx
from dotenv import load_dotenv


load_dotenv()


TELEGRAM_BOT_TOKEN = os.getenv(
    "TELEGRAM_BOT_TOKEN"
)

TELEGRAM_CHAT_ID = os.getenv(
    "TELEGRAM_CHAT_ID_AUTORIZADO"
)


# ============================================================
# VALIDAR CONFIGURAÇÕES
# ============================================================

def validar_configuracao():
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN não encontrado no .env"
        )

    if not TELEGRAM_CHAT_ID:
        raise RuntimeError(
            "TELEGRAM_CHAT_ID_AUTORIZADO não encontrado no .env"
        )


# ============================================================
# CHAMAR API DO TELEGRAM
# ============================================================

def chamar_api(metodo, params=None):
    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/"
        f"{metodo}"
    )

    try:
        resposta = httpx.get(
            url,
            params=params,
            timeout=15
        )
    except httpx.TimeoutException as erro:
        raise RuntimeError("Timeout ao chamar a API do Telegram.") from erro
    except httpx.RequestError as erro:
        raise RuntimeError(
            f"Erro de conexão ao chamar a API do Telegram: {erro}"
        ) from erro

    try:
        dados = resposta.json()
    except ValueError as erro:
        raise RuntimeError("Telegram retornou JSON inválido.") from erro

    if not dados.get("ok"):
        descricao = dados.get(
            "description",
            "Erro desconhecido"
        )

        raise RuntimeError(
            f"Telegram respondeu: {descricao}"
        )

    return dados["result"]


# ============================================================
# TESTAR BOT
# ============================================================

def testar():
    try:
        validar_configuracao()
    except RuntimeError as erro:
        print("❌ Configuração inválida:", erro)
        return False

    print(
        "\nTESTE DE PERMISSÕES DO TELEGRAM\n"
    )

    # --------------------------------------------------------
    # DESCOBRIR O BOT
    # --------------------------------------------------------

    try:
        bot = chamar_api("getMe")
        chat = chamar_api(
            "getChat",
            {"chat_id": TELEGRAM_CHAT_ID},
        )
        administradores = chamar_api(
            "getChatAdministrators",
            {"chat_id": TELEGRAM_CHAT_ID},
        )
    except RuntimeError as erro:
        print("❌ Não foi possível verificar permissões:", erro)
        return False

    bot_id = bot["id"]

    print(
        "✅ Bot autenticado:"
    )

    print(
        f"@{bot.get('username')}"
    )

    # --------------------------------------------------------
    # CONFERIR CANAL
    # --------------------------------------------------------

    print()

    print(
        "✅ Canal encontrado:"
    )

    print(
        chat.get(
            "title",
            "Sem nome"
        )
    )

    print(
        "Tipo:",
        chat.get("type")
    )

    # --------------------------------------------------------
    # PROCURAR BOT ENTRE OS ADMINS
    # --------------------------------------------------------

    admin_bot = None

    for admin in administradores:
        usuario = admin.get(
            "user",
            {}
        )

        if usuario.get("id") == bot_id:
            admin_bot = admin
            break

    print()

    if not admin_bot:
        print(
            "❌ Bot não aparece como administrador."
        )

        return False

    print(
        "✅ Bot é administrador do canal."
    )

    status = admin_bot.get(
        "status"
    )

    print(
        "Status:",
        status
    )

    pode_postar = admin_bot.get(
        "can_post_messages",
        False
    )

    pode_editar = admin_bot.get(
        "can_edit_messages",
        False
    )

    pode_apagar = admin_bot.get(
        "can_delete_messages",
        False
    )

    pode_mudar_info = admin_bot.get(
        "can_change_info",
        False
    )

    pode_convidar = admin_bot.get(
        "can_invite_users",
        False
    )

    pode_promover = admin_bot.get(
        "can_promote_members",
        False
    )

    print()

    print(
        "PERMISSÕES:"
    )

    print(
        "Publicar mensagens:",
        pode_postar
    )

    print(
        "Editar mensagens:",
        pode_editar
    )

    print(
        "Apagar mensagens:",
        pode_apagar
    )

    print(
        "Alterar informações:",
        pode_mudar_info
    )

    print(
        "Convidar usuários:",
        pode_convidar
    )

    print(
        "Adicionar administradores:",
        pode_promover
    )

    print()

    # --------------------------------------------------------
    # RESULTADO FINAL
    # --------------------------------------------------------

    if not pode_postar:
        print(
            "❌ FALHA: bot não pode publicar."
        )

        return False

    permissoes_extras = []

    if pode_mudar_info:
        permissoes_extras.append(
            "alterar informações"
        )

    if pode_promover:
        permissoes_extras.append(
            "adicionar administradores"
        )

    if permissoes_extras:
        print(
            "⚠️ Bot possui permissões extras:"
        )

        for permissao in permissoes_extras:
            print(
                "-",
                permissao
            )

        print(
            "\nRecomendo remover essas permissões."
        )

    else:
        print(
            "✅ PERMISSÃO PRINCIPAL OK."
        )

        print(
            "🔒 Bot pode publicar no canal."
        )

        print(
            "🔒 Não pode promover administradores."
        )

        print(
            "🔒 Não pode alterar o canal."
        )

    print()

    print(
        "ℹ️ Nenhuma mensagem foi enviada."
    )

    return True


if __name__ == "__main__":
    raise SystemExit(0 if testar() else 1)

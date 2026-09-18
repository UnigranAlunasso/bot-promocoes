import os
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv, set_key


# ============================================================
# CAMINHOS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"


load_dotenv(
    ENV_PATH
)


# ============================================================
# ENDPOINTS
# ============================================================

URL_TOKEN = (
    "https://api.mercadolibre.com/oauth/token"
)

URL_USUARIO = (
    "https://api.mercadolibre.com/users/me"
)


# ============================================================
# VERIFICAR ACCESS TOKEN
# ============================================================

def verificar_access_token():
    access_token = os.getenv(
        "MERCADO_LIVRE_ACCESS_TOKEN"
    )

    if not access_token:
        print(
            "⚠️ Access Token não encontrado."
        )

        return False

    try:
        resposta = httpx.get(
            URL_USUARIO,
            headers={
                "Authorization":
                    f"Bearer {access_token}"
            },
            timeout=15
        )

    except Exception as erro:
        print(
            "⚠️ Não foi possível verificar "
            "o Access Token."
        )

        print(
            "Erro de conexão:",
            erro
        )

        # None significa:
        # não sabemos se o token está inválido.
        # Pode ser apenas internet/API fora.
        return None

    if resposta.status_code == 200:
        return True

    if resposta.status_code == 401:
        return False

    print(
        "⚠️ Mercado Livre respondeu com status:",
        resposta.status_code
    )

    print(
        "Por segurança, o token NÃO será "
        "renovado automaticamente nesse caso."
    )

    return None


# ============================================================
# RENOVAR TOKEN
# ============================================================

def renovar_token():
    client_id = os.getenv(
        "MERCADO_LIVRE_CLIENT_ID"
    )

    client_secret = os.getenv(
        "MERCADO_LIVRE_CLIENT_SECRET"
    )

    refresh_token = os.getenv(
        "MERCADO_LIVRE_REFRESH_TOKEN"
    )

    if not client_id:
        return (
            False,
            "MERCADO_LIVRE_CLIENT_ID não configurado."
        )

    if not client_secret:
        return (
            False,
            "MERCADO_LIVRE_CLIENT_SECRET não configurado."
        )

    if not refresh_token:
        return (
            False,
            "MERCADO_LIVRE_REFRESH_TOKEN não configurado."
        )

    dados = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token
    }

    print(
        "\n🔄 Renovando Access Token..."
    )

    try:
        resposta = httpx.post(
            URL_TOKEN,
            data=dados,
            timeout=20
        )

    except Exception as erro:
        return (
            False,
            f"Erro de conexão: {erro}"
        )

    try:
        resposta_json = resposta.json()

    except Exception:
        resposta_json = {}

    if resposta.status_code != 200:
        descricao = resposta_json.get(
            "error_description"
        )

        erro_api = resposta_json.get(
            "error"
        )

        motivo = (
            descricao
            or erro_api
            or f"HTTP {resposta.status_code}"
        )

        return (
            False,
            f"Falha ao renovar token: {motivo}"
        )

    access_token = resposta_json.get(
        "access_token"
    )

    novo_refresh_token = resposta_json.get(
        "refresh_token"
    )

    expires_in = resposta_json.get(
        "expires_in",
        21600
    )

    if not access_token:
        return (
            False,
            "A API não retornou Access Token."
        )

    # ========================================================
    # SALVAR ACCESS TOKEN
    # ========================================================

    set_key(
        str(ENV_PATH),
        "MERCADO_LIVRE_ACCESS_TOKEN",
        access_token
    )

    # Atualiza também a memória do processo atual.
    os.environ[
        "MERCADO_LIVRE_ACCESS_TOKEN"
    ] = access_token

    # ========================================================
    # SALVAR NOVO REFRESH TOKEN
    # ========================================================

    if novo_refresh_token:
        set_key(
            str(ENV_PATH),
            "MERCADO_LIVRE_REFRESH_TOKEN",
            novo_refresh_token
        )

        os.environ[
            "MERCADO_LIVRE_REFRESH_TOKEN"
        ] = novo_refresh_token

    else:
        print(
            "⚠️ A API não retornou "
            "um novo Refresh Token."
        )

    # ========================================================
    # SALVAR HORÁRIO APROXIMADO DE EXPIRAÇÃO
    # ========================================================

    try:
        expires_in = int(
            expires_in
        )

    except (TypeError, ValueError):
        expires_in = 21600

    expira_em = int(
        time.time()
    ) + expires_in

    set_key(
        str(ENV_PATH),
        "MERCADO_LIVRE_TOKEN_EXPIRA_EM",
        str(expira_em)
    )

    os.environ[
        "MERCADO_LIVRE_TOKEN_EXPIRA_EM"
    ] = str(expira_em)

    return (
        True,
        (
            "Token renovado com sucesso. "
            f"Validade aproximada: {expires_in} segundos."
        )
    )


# ============================================================
# GARANTIR TOKEN VÁLIDO
# ============================================================

def garantir_token_valido():
    print(
        "\n🔑 VERIFICANDO TOKEN MERCADO LIVRE"
    )

    estado = verificar_access_token()

    # Token funcionando.
    if estado is True:
        print(
            "✅ Access Token válido."
        )

        return True

    # Não conseguimos confirmar porque
    # houve erro diferente de autenticação.
    if estado is None:
        print(
            "⚠️ Não foi possível confirmar "
            "a validade do token."
        )

        print(
            "🔒 Renovação automática cancelada "
            "para evitar gastar o Refresh Token "
            "sem necessidade."
        )

        return False

    # ========================================================
    # TOKEN INVÁLIDO / EXPIRADO
    # ========================================================

    print(
        "⚠️ Access Token expirado ou inválido."
    )

    sucesso, mensagem = renovar_token()

    print(
        mensagem
    )

    if not sucesso:
        return False

    # ========================================================
    # VALIDAR O NOVO TOKEN
    # ========================================================

    print(
        "🔍 Conferindo novo Access Token..."
    )

    novo_estado = verificar_access_token()

    if novo_estado is True:
        print(
            "✅ Novo Access Token confirmado."
        )

        return True

    print(
        "❌ O novo token não pôde "
        "ser confirmado."
    )

    return False


# ============================================================
# EXECUTAR DIRETAMENTE
# ============================================================

def executar():
    sucesso = garantir_token_valido()

    print()

    if sucesso:
        print(
            "✅ AUTENTICAÇÃO PRONTA."
        )

    else:
        print(
            "❌ AUTENTICAÇÃO NÃO DISPONÍVEL."
        )


if __name__ == "__main__":
    executar()
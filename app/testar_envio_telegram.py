"""Teste técnico isolado do Telegram, sem acesso à fila de promoções."""

import argparse
import os

import httpx
from dotenv import load_dotenv

from seguranca_publicacao import (
    modo_simulacao,
    publicacao_ativa,
    registrar_teste_tecnico,
)


load_dotenv()


MENSAGEM_TECNICA = (
    "✅ Teste técnico controlado do bot.\n\n"
    "Nenhuma promoção foi publicada."
)


def _ler_booleano(nome, padrao=False):
    valor = os.getenv(nome)
    if valor is None:
        return padrao
    return valor.strip().lower() in {"true", "1", "sim", "yes", "on"}


def configuracao_teste():
    """Lê somente a configuração exclusiva do teste, sem imprimi-la."""

    return {
        "token": os.getenv("TELEGRAM_TESTE_BOT_TOKEN", "").strip(),
        "destino": os.getenv("TELEGRAM_TESTE_CHAT_ID_AUTORIZADO", "").strip(),
        "destino_producao": os.getenv(
            "TELEGRAM_CHAT_ID_AUTORIZADO",
            "",
        ).strip(),
        "ativo": _ler_booleano("TELEGRAM_TESTE_ATIVO", False),
    }


def validar_configuracao():
    configuracao = configuracao_teste()

    if not configuracao["token"]:
        return False, "TELEGRAM_TESTE_BOT_TOKEN não configurado."

    if not configuracao["destino"]:
        return False, "TELEGRAM_TESTE_CHAT_ID_AUTORIZADO não configurado."

    if configuracao["destino"] == configuracao["destino_producao"]:
        return False, "O destino técnico não pode ser o destino de produção."

    if not modo_simulacao():
        return False, "MODO_SIMULACAO precisa continuar true."

    if publicacao_ativa():
        return False, "PUBLICACAO_ATIVA precisa continuar false."

    if not configuracao["ativo"]:
        return False, "TELEGRAM_TESTE_ATIVO está false."

    return True, "Configuração técnica aprovada."


def chamar_api(metodo, dados=None):
    """Chamada só após opt-in; não expõe URL, token ou resposta sensível."""

    configuracao = configuracao_teste()
    url = f"https://api.telegram.org/bot{configuracao['token']}/{metodo}"

    try:
        resposta = httpx.post(url, data=dados or {}, timeout=15)
    except httpx.TimeoutException as erro:
        raise RuntimeError("Timeout ao chamar a API do Telegram.") from erro
    except httpx.RequestError as erro:
        raise RuntimeError("Erro de conexão ao chamar a API do Telegram.") from erro

    try:
        resultado = resposta.json()
    except ValueError as erro:
        raise RuntimeError("Telegram retornou JSON inválido.") from erro

    if not resultado.get("ok"):
        raise RuntimeError("A API do Telegram recusou a operação técnica.")

    return resultado["result"]


def verificar_destino(destino):
    """Confere bot e permissão antes da única mensagem técnica permitida."""

    bot = chamar_api("getMe")
    _ = chamar_api("getChat", {"chat_id": destino})
    administradores = chamar_api(
        "getChatAdministrators",
        {"chat_id": destino},
    )

    bot_id = bot.get("id")
    administrador = next(
        (
            item
            for item in administradores
            if item.get("user", {}).get("id") == bot_id
        ),
        None,
    )

    if not administrador or not administrador.get("can_post_messages", False):
        raise RuntimeError("O bot de teste não possui permissão para publicar.")


def enviar_teste(confirmacao_humana=None):
    """Envia só a mensagem fixa após ativação e confirmação humanas."""

    valido, motivo = validar_configuracao()
    if not valido:
        print("Teste técnico bloqueado:", motivo)
        return False

    if confirmacao_humana is None:
        confirmacao_humana = input(
            "Digite ENVIAR_TESTE para enviar a mensagem técnica: "
        ).strip()

    if confirmacao_humana != "ENVIAR_TESTE":
        print("Teste técnico cancelado.")
        return False

    destino = configuracao_teste()["destino"]

    try:
        verificar_destino(destino)
        chamar_api(
            "sendMessage",
            {"chat_id": destino, "text": MENSAGEM_TECNICA},
        )
        registrar_teste_tecnico(
            canal="telegram",
            destino=destino,
            acao="teste_tecnico_enviado",
            mensagem=MENSAGEM_TECNICA,
        )
    except RuntimeError as erro:
        print("Teste técnico não concluído:", erro)
        return False

    print("Teste técnico enviado e auditado fora da fila de promoções.")
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Teste técnico isolado do Telegram.",
    )
    parser.add_argument(
        "--enviar-tecnico",
        action="store_true",
        help="Habilita o único caminho que envia a mensagem técnica fixa.",
    )
    argumentos = parser.parse_args(argv)

    if not argumentos.enviar_tecnico:
        print(
            "Nenhuma chamada externa foi feita. Use --enviar-tecnico para "
            "iniciar o teste técnico controlado."
        )
        return 0

    return 0 if enviar_teste() else 1


if __name__ == "__main__":
    raise SystemExit(main())

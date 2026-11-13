"""Teste técnico isolado do Telegram, sem acesso à fila de promoções."""

import argparse
from contextlib import contextmanager
import getpass
import json
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import warnings

import httpx


MENSAGEM_TECNICA = (
    "✅ Teste técnico controlado do bot.\n\n"
    "Nenhuma promoção foi publicada."
)

_CANAL_PRINCIPAL = "ACHADINHOS CLUB"
_BOT_PRINCIPAL = "DrizvBot"


class _AutorizacaoAchadinhos:
    """Autorização local de uso único criada somente pela CLI excepcional."""
    __slots__ = ("destino", "usada")

    def __init__(self, destino):
        self.destino, self.usada = destino, False


def _id_canal_valido(valor):
    return (isinstance(valor, str) and re.fullmatch(r"-100[0-9]{1,16}", valor) is not None
            and -(2**63) < int(valor) < 0)


def _frase_achadinhos(destino):
    return f"ENVIAR_TESTE ACHADINHOS CLUB {destino} PRIVADO"


def _ler_booleano(nome, padrao=False):
    valor = os.getenv(nome)
    if valor is None:
        return padrao
    valor = valor.strip().lower()
    if valor in {"true", "1", "sim", "yes", "on"}: return True
    if valor in {"false", "0", "nao", "não", "no", "off"}: return False
    return None


def configuracao_teste(*, ler_token=True):
    """Lê somente a configuração exclusiva do teste, sem imprimi-la."""

    return {
        "token": os.getenv("TELEGRAM_TESTE_BOT_TOKEN", "").strip() if ler_token else "",
        "destino": os.getenv("TELEGRAM_TESTE_CHAT_ID_AUTORIZADO", "").strip(),
        "destino_producao": os.getenv(
            "TELEGRAM_CHAT_ID_AUTORIZADO",
            "",
        ).strip(),
        "ativo": _ler_booleano("TELEGRAM_TESTE_ATIVO", False),
        "simulacao": _ler_booleano("MODO_SIMULACAO", True),
        "publicacao": _ler_booleano("PUBLICACAO_ATIVA", False),
    }


def validar_configuracao(configuracao=None, *, _autorizacao_achadinhos=None):
    configuracao = configuracao_teste() if configuracao is None else configuracao

    if not configuracao["token"]:
        return False, "TELEGRAM_TESTE_BOT_TOKEN não configurado."

    if not configuracao["destino"]:
        return False, "TELEGRAM_TESTE_CHAT_ID_AUTORIZADO não configurado."

    excepcional = (isinstance(_autorizacao_achadinhos, _AutorizacaoAchadinhos)
        and not _autorizacao_achadinhos.usada
        and configuracao["destino"] == configuracao["destino_producao"] == _autorizacao_achadinhos.destino)
    if _autorizacao_achadinhos is not None and not excepcional:
        return False, "Autorização técnica do ACHADINHOS CLUB inválida ou já utilizada."
    if configuracao["destino"] == configuracao["destino_producao"] and not excepcional:
        return False, "O destino técnico não pode ser o destino de produção."

    if not re.fullmatch(r"[1-9][0-9]{0,19}:[A-Za-z0-9_-]{20,128}", configuracao["token"]):
        return False, "Formato do token técnico inválido."
    # Exigir IDs numéricos canônicos evita comparar @alias com o ID do mesmo
    # canal e concluir incorretamente que os destinos são diferentes.
    for chave in ("destino", "destino_producao"):
        valor = configuracao[chave]
        if not _id_canal_valido(valor):
            return False, "Informe IDs numéricos de canal válidos para teste e produção."

    if configuracao["simulacao"] is not True:
        return False, "MODO_SIMULACAO precisa continuar true."

    if configuracao["publicacao"] is not False:
        return False, "PUBLICACAO_ATIVA precisa continuar false."

    if configuracao["ativo"] is not True:
        return False, "TELEGRAM_TESTE_ATIVO está false."

    return True, "Configuração técnica aprovada."


class FalhaTelegramTecnico(RuntimeError):
    """Somente códigos literais locais; nunca mensagens do transporte/provedor."""
    CODIGOS = frozenset({
        "operacao_tecnica_nao_permitida", "telegram_http_nao_confirmado", "telegram_resposta_invalida",
        "telegram_resposta_excessiva", "telegram_resposta_nao_confirmada", "telegram_timeout",
        "telegram_transporte_falhou", "identidade_bot_nao_confirmada", "destino_tecnico_nao_confirmado",
        "destino_tecnico_publico", "privacidade_canal_nao_confirmada",
        "canal_principal_nao_confirmado",
        "permissao_tecnica_nao_confirmada", "diretorio_temporario_invalido", "recibo_tecnico_nao_confirmado",
    })

    def __init__(self, codigo):
        super().__init__(codigo if codigo in self.CODIGOS else "falha_tecnica_local")


def chamar_api(metodo, dados=None, *, cliente, configuracao):
    """Uma chamada sem redirects/retry; corpo e exceções remotas não são logs."""
    esperados = {
        "getMe": {},
        "getChat": {"chat_id": configuracao["destino"]},
        "getChatAdministrators": {"chat_id": configuracao["destino"]},
        "sendMessage": {"chat_id": configuracao["destino"], "text": MENSAGEM_TECNICA},
    }
    if metodo not in esperados or (dados or {}) != esperados[metodo]:
        raise FalhaTelegramTecnico("operacao_tecnica_nao_permitida")
    url = f"https://api.telegram.org/bot{configuracao['token']}/{metodo}"
    try:
        with cliente.stream("POST", url, data=dados or {}, headers={"Accept-Encoding": "identity"}) as resposta:
            if resposta.status_code != 200:
                raise FalhaTelegramTecnico("telegram_http_nao_confirmado")
            if resposta.headers.get("content-encoding", "identity").lower() != "identity":
                raise FalhaTelegramTecnico("telegram_resposta_invalida")
            corpo = bytearray()
            for bloco in resposta.iter_bytes(chunk_size=4096):
                if len(corpo) + len(bloco) > 65536:
                    raise FalhaTelegramTecnico("telegram_resposta_excessiva")
                corpo.extend(bloco)
        def pares_unicos(pares):
            objeto = {}
            for chave, valor in pares:
                if chave in objeto: raise ValueError()
                objeto[chave] = valor
            return objeto
        def numero_invalido(_):
            raise ValueError()
        resultado = json.loads(corpo, object_pairs_hook=pares_unicos, parse_constant=numero_invalido)
        if not isinstance(resultado, dict) or resultado.get("ok") is not True or "result" not in resultado:
            raise FalhaTelegramTecnico("telegram_resposta_nao_confirmada")
        return resultado["result"]
    except FalhaTelegramTecnico:
        raise
    except httpx.TimeoutException:
        raise FalhaTelegramTecnico("telegram_timeout") from None
    except httpx.RequestError:
        raise FalhaTelegramTecnico("telegram_transporte_falhou") from None
    except Exception:
        raise FalhaTelegramTecnico("telegram_resposta_invalida") from None


def verificar_destino(*, cliente, configuracao, _autorizacao_achadinhos=None):
    """Confere bot e permissão antes da única mensagem técnica permitida."""

    destino = configuracao["destino"]
    bot = chamar_api("getMe", cliente=cliente, configuracao=configuracao)
    if (not isinstance(bot, dict) or type(bot.get("id")) is not int or bot.get("is_bot") is not True
            or bot["id"] != int(configuracao["token"].split(":", 1)[0])):
        raise FalhaTelegramTecnico("identidade_bot_nao_confirmada")
    if _autorizacao_achadinhos is not None and (not isinstance(bot.get("username"), str)
            or bot["username"].casefold() != _BOT_PRINCIPAL.casefold()):
        raise FalhaTelegramTecnico("identidade_bot_nao_confirmada")
    chat = chamar_api("getChat", {"chat_id": destino}, cliente=cliente, configuracao=configuracao)
    if (not isinstance(chat, dict) or type(chat.get("id")) is not int
            or chat["id"] != int(destino) or chat.get("type") != "channel"):
        raise FalhaTelegramTecnico("destino_tecnico_nao_confirmado")
    if _autorizacao_achadinhos is not None and (destino != _autorizacao_achadinhos.destino
            or chat.get("title") != _CANAL_PRINCIPAL):
        raise FalhaTelegramTecnico("canal_principal_nao_confirmado")
    username = chat.get("username", "")
    usernames = chat.get("active_usernames", [])
    if (not isinstance(username, str) or not isinstance(usernames, list)
            or any(not isinstance(nome, str) or not nome for nome in usernames)):
        raise FalhaTelegramTecnico("privacidade_canal_nao_confirmada")
    if username or usernames:
        raise FalhaTelegramTecnico("destino_tecnico_publico")
    # Ausência de username é somente ausência de indício de publicidade.
    # A conferência do tipo Privado no aplicativo continua obrigatória.
    administradores = chamar_api(
        "getChatAdministrators",
        {"chat_id": destino},
        cliente=cliente, configuracao=configuracao,
    )
    if not isinstance(administradores, list):
        raise FalhaTelegramTecnico("permissao_tecnica_nao_confirmada")
    administrador = next(
        (
            item
            for item in administradores
            if isinstance(item, dict) and isinstance(item.get("user"), dict)
            and type(item["user"].get("id")) is int and item["user"]["id"] == bot["id"]
        ),
        None,
    )

    if (not administrador or administrador.get("status") != "administrator"
            or administrador.get("can_post_messages") is not True):
        raise FalhaTelegramTecnico("permissao_tecnica_nao_confirmada")


@contextmanager
def _ambiente_tecnico(caminho):
    # Só guarda/restaura estas opções não sensíveis. Não lê variáveis de
    # credenciais de produção, nem publica o token técnico no ambiente.
    valores = {"PYTHON_DOTENV_DISABLED": "1", "MODO_SIMULACAO": "true", "PUBLICACAO_ATIVA": "false",
               "BOT_PROMOCOES_CAMINHO_BANCO": str(caminho), "SSLKEYLOGFILE": ""}
    anteriores = {k: os.environ.get(k) for k in valores}
    nivel_logs = logging.root.manager.disable
    try:
        os.environ.update(valores)
        # HTTPX pode registrar a URL completa, que contém o token do bot.
        logging.disable(logging.CRITICAL)
        yield
    finally:
        logging.disable(nivel_logs)
        for chave, valor in anteriores.items():
            if valor is None: os.environ.pop(chave, None)
            else: os.environ[chave] = valor


def enviar_teste(confirmacao_humana=None, *, configuracao=None, transporte=None, diretorio_temporario=None):
    """Entrada padrão: continua recusando o destino de produção."""
    return _executar_teste(confirmacao_humana, configuracao=configuracao,
                          transporte=transporte, diretorio_temporario=diretorio_temporario)


def _executar_teste(confirmacao_humana=None, *, configuracao=None, transporte=None,
                    diretorio_temporario=None, _autorizacao_achadinhos=None):
    """Envia só a mensagem fixa; a exceção é fornecida pela CLI, nunca pelo ambiente."""

    configuracao = dict(configuracao_teste() if configuracao is None else configuracao)
    valido, motivo = validar_configuracao(configuracao, _autorizacao_achadinhos=_autorizacao_achadinhos)
    if not valido:
        print("Teste técnico bloqueado:", motivo)
        return False

    frase = _frase_achadinhos(configuracao["destino"]) if _autorizacao_achadinhos is not None else "ENVIAR_TESTE"
    if confirmacao_humana is None:
        if _autorizacao_achadinhos is not None:
            print("ATENÇÃO: esta mensagem será enviada ao canal PRINCIPAL ACHADINHOS CLUB usando @DrizvBot.")
        print("Destino técnico:", configuracao["destino"])
        print(MENSAGEM_TECNICA)
        print("Confirme no Telegram que o canal é PRIVADO; a API não comprova isso por ausência de username.")
        try:
            confirmacao_humana = input(f"Digite {frase} para confirmar este envio técnico: ").strip()
        except (EOFError, KeyboardInterrupt):
            confirmacao_humana = None

    if confirmacao_humana != frase:
        print("Teste técnico cancelado.")
        return False

    if _autorizacao_achadinhos is not None:
        _autorizacao_achadinhos.usada = True

    envio_iniciado = False
    registrar = None
    try:
        base = Path(diretorio_temporario or tempfile.gettempdir()).resolve()
        if (not base.is_relative_to(Path(tempfile.gettempdir()).resolve())
                or base.is_relative_to(Path(__file__).resolve().parent.parent)):
            raise FalhaTelegramTecnico("diretorio_temporario_invalido")
        with tempfile.TemporaryDirectory(prefix="bot-telegram-tecnico-", dir=base) as pasta:
            with _ambiente_tecnico(Path(pasta) / "auditoria_tecnica.sqlite3"):
                # Nenhum import da aplicação antes de desabilitar dotenv e
                # substituir o caminho do banco, inclusive se houver erro.
                from seguranca_publicacao import abrir_auditoria_tecnica_isolada
                with abrir_auditoria_tecnica_isolada(Path(pasta) / "auditoria_tecnica.sqlite3") as auditoria:
                    def registrar(acao):
                        auditoria(canal="telegram", destino=configuracao["destino"], acao=acao, mensagem=MENSAGEM_TECNICA)
                    registrar("teste_tecnico_preparado")
                    try:
                        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False, transport=transporte) as cliente:
                            verificar_destino(cliente=cliente, configuracao=configuracao,
                                              _autorizacao_achadinhos=_autorizacao_achadinhos)
                            registrar("teste_tecnico_envio_iniciado")
                            envio_iniciado = True
                            recibo = chamar_api("sendMessage", {"chat_id": configuracao["destino"], "text": MENSAGEM_TECNICA},
                                cliente=cliente, configuracao=configuracao)
                            if (not isinstance(recibo, dict) or type(recibo.get("message_id")) is not int
                                    or recibo["message_id"] <= 0 or not isinstance(recibo.get("chat"), dict)
                                    or type(recibo["chat"].get("id")) is not int
                                    or recibo["chat"]["id"] != int(configuracao["destino"])):
                                raise FalhaTelegramTecnico("recibo_tecnico_nao_confirmado")
                            registrar("teste_tecnico_enviado")
                    except (Exception, KeyboardInterrupt):
                        try:
                            registrar("teste_tecnico_incerto" if envio_iniciado else "teste_tecnico_sem_envio")
                        except Exception:
                            pass
                        raise
    except (Exception, KeyboardInterrupt) as erro:
        codigo = str(erro) if isinstance(erro, FalhaTelegramTecnico) else "falha_tecnica_local"
        print("Resultado técnico incerto; não repita. Confira o canal." if envio_iniciado
              else "Teste técnico interrompido antes do envio da mensagem.")
        print("Diagnóstico:", codigo)
        return False

    print("Teste técnico confirmado. Auditoria exclusivamente temporária, já descartada.")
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
    parser.add_argument("--autorizar-achadinhos-club", action="store_true",
        help="Exceção técnica de uso único para o canal principal ACHADINHOS CLUB com @DrizvBot.")
    argumentos = parser.parse_args(argv)

    if argumentos.autorizar_achadinhos_club and not argumentos.enviar_tecnico:
        print("A exceção exige também --enviar-tecnico; nenhuma chamada foi feita.")
        return 1

    if not argumentos.enviar_tecnico:
        print(
            "Nenhuma chamada externa foi feita. Use --enviar-tecnico para "
            "iniciar o teste técnico controlado."
        )
        return 0

    if not sys.stdin.isatty():
        print("Teste técnico exige terminal interativo protegido.")
        return 1
    configuracao = configuracao_teste(ler_token=not argumentos.autorizar_achadinhos_club)
    if (configuracao["simulacao"] is not True or configuracao["publicacao"] is not False
            or configuracao["ativo"] is not True):
        print("Teste bloqueado: exige MODO_SIMULACAO=true, PUBLICACAO_ATIVA=false e TELEGRAM_TESTE_ATIVO=true.")
        return 1
    autorizacao = None
    try:
        if argumentos.autorizar_achadinhos_club:
            destino = input("ID numérico exato do canal PRINCIPAL ACHADINHOS CLUB: ").strip()
            if (not _id_canal_valido(destino)
                    or any(configuracao[chave] and configuracao[chave] != destino
                           for chave in ("destino", "destino_producao"))):
                print("ID do ACHADINHOS CLUB inválido ou divergente dos destinos informados.")
                return 1
            configuracao["destino"] = configuracao["destino_producao"] = destino
            autorizacao = _AutorizacaoAchadinhos(destino)
        elif not configuracao["destino_producao"]:
            configuracao["destino_producao"] = input("ID numérico do canal de produção (somente para excluir o destino): ").strip()
        if not configuracao["destino"]:
            configuracao["destino"] = input("ID numérico do canal privado de TESTES: ").strip()
        if not configuracao["token"]:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                prompt = "Token de @DrizvBot (não será salvo): " if autorizacao is not None else "Token exclusivo do bot de TESTES (não será salvo): "
                configuracao["token"] = getpass.getpass(prompt)
    except (Exception, KeyboardInterrupt):
        print("Entrada protegida indisponível; nenhuma chamada foi feita.")
        return 1
    if autorizacao is not None:
        return 0 if _executar_teste(configuracao=configuracao, _autorizacao_achadinhos=autorizacao) else 1
    return 0 if enviar_teste(configuracao=configuracao) else 1


if __name__ == "__main__":
    raise SystemExit(main())

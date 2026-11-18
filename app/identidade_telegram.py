"""Identidades públicas e validação pura de recibos; sem configuração ou I/O."""

CANAL_ID = "-1004428293625"
CANAL_USERNAME = "achadinhosclubr"
BOT_ID = 8986443550
BOT_USERNAME = "DrizvBot"


def validar_destino_oficial(destino):
    if type(destino) is not str or destino != CANAL_ID:
        raise ValueError("identidade_oficial_telegram_divergente")


def validar_identidade_oficial(config):
    validar_destino_oficial(config.get("destino"))
    if (type(config.get("bot_id")) is not int or config["bot_id"] != BOT_ID
            or not isinstance(config.get("bot_username"), str)
            or config["bot_username"].casefold() != BOT_USERNAME.casefold()
            or not isinstance(config.get("canal_username"), str)
            or config["canal_username"].casefold() != CANAL_USERNAME.casefold()):
        raise ValueError("identidade_oficial_telegram_divergente")


class ReciboTelegramInvalido(RuntimeError):
    def __init__(self, codigo, resposta):
        super().__init__(codigo)
        self.codigo = codigo
        # Apenas referências públicas úteis para reconciliação. Nunca copiar
        # resposta, assinatura, nomes pessoais, texto livre ou dados de usuários.
        r = resposta if isinstance(resposta, dict) else {}
        chat = r.get("chat") if isinstance(r.get("chat"), dict) else {}
        self.referencia = dict(message_id=r.get("message_id") if type(r.get("message_id")) is int and r["message_id"] > 0 else None,
            chat_id=chat.get("id") if type(chat.get("id")) is int and chat["id"] < 0 else None)


def validar_recibo_oficial(r, *, mensagem):
    """Message da Bot API -> recibo mínimo; opcionais ausentes não são inventados.

    author_signature é metadado de autoria, não título/foto do canal. A API
    não permite escolher avatar/remetente arbitrário em sendMessage.
    """
    def falhar(codigo):
        raise ReciboTelegramInvalido("recibo_telegram_" + codigo, r)

    def canal_valido(chat):
        return (isinstance(chat, dict) and type(chat.get("id")) is int and chat["id"] == int(CANAL_ID)
            and chat.get("type") == "channel" and ("username" not in chat
                or isinstance(chat["username"], str) and chat["username"].casefold() == CANAL_USERNAME.casefold()))

    if not isinstance(r, dict) or type(r.get("message_id")) is not int or r["message_id"] <= 0:
        falhar("message_id_invalido")
    if not canal_valido(r.get("chat")): falhar("chat_divergente")
    if r.get("text") != mensagem: falhar("texto_divergente")
    if "sender_chat" in r and not canal_valido(r["sender_chat"]): falhar("sender_chat_divergente")
    if "from" in r:
        autor = r["from"]
        if (not isinstance(autor, dict) or type(autor.get("id")) is not int or autor["id"] != BOT_ID
                or autor.get("is_bot") is not True or "username" in autor and (not isinstance(autor["username"], str)
                    or autor["username"].casefold() != BOT_USERNAME.casefold())):
            falhar("from_divergente")
    if "author_signature" in r and (not isinstance(r["author_signature"], str) or len(r["author_signature"]) > 4096):
        falhar("author_signature_invalida")
    return dict(message_id=r["message_id"], chat_id=r["chat"]["id"], chat_tipo="channel",
        chat_username=r["chat"].get("username"), sender_chat_id=r["sender_chat"]["id"] if "sender_chat" in r else None,
        from_bot_id=r["from"]["id"] if "from" in r else None, author_signature_presente="author_signature" in r)

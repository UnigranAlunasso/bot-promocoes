"""Diagnóstico legado de configuração; não é o orquestrador do bot."""
import os


def executar():
    from dotenv import load_dotenv
    load_dotenv()
    print("Client ID carregado:", bool(os.getenv("MERCADO_LIVRE_CLIENT_ID")))
    print("Redirect URI configurado:", bool(os.getenv("MERCADO_LIVRE_REDIRECT_URI")))


if __name__ == "__main__":
    executar()

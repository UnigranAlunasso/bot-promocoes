import base64
import getpass
import hashlib
import secrets
import sys
import warnings
import webbrowser
from urllib.parse import urlencode

from credenciais_oauth import ENV_PATH, PREFIXO, ArmazenamentoOAuth, ErroOAuth, digest, caminho_absoluto
from trocar_token import trocar_token


def gerar_pkce():
    code_verifier = secrets.token_urlsafe(64)

    hash_verifier = hashlib.sha256(
        code_verifier.encode("utf-8")
    ).digest()

    code_challenge = (
        base64.urlsafe_b64encode(hash_verifier)
        .decode("utf-8")
        .rstrip("=")
    )

    return code_verifier, code_challenge


def criar_autorizacao(
    client_id=None,
    redirect_uri=None,
    abrir_navegador=None,
    caminho_config=None,
):
    """Inicia OAuth e mantém os dados PKCE apenas no retorno em memória."""
    configuracao_esperada = None
    if not client_id or not redirect_uri:
        try:
            arquivo = ArmazenamentoOAuth(ENV_PATH if caminho_config is None else caminho_config)
            with arquivo.bloquear():
                snapshot = arquivo.ler()
                client_id = client_id or snapshot.valores.get(PREFIXO + "CLIENT_ID")
                redirect_uri = redirect_uri or snapshot.valores.get(PREFIXO + "REDIRECT_URI")
                configuracao_esperada = digest(snapshot.bruto)
        except ErroOAuth as erro:
            print(erro.codigo)
            return None
        except Exception:
            print("configuracao_oauth_invalida")
            return None

    if not client_id or not redirect_uri:
        print("configuracao_oauth_invalida")
        return None

    code_verifier, code_challenge = gerar_pkce()
    state = secrets.token_urlsafe(24)

    parametros = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    url = (
        "https://auth.mercadolivre.com.br/authorization?"
        + urlencode(parametros)
    )

    print("\n================================")
    print("MERCADO LIVRE - AUTORIZAÇÃO")
    print("================================")
    print("\nDados PKCE foram gerados e permanecerão somente em memória.")
    print("Abrindo Mercado Livre no navegador...\n")

    abrir_navegador = abrir_navegador or webbrowser.open

    try:
        resultado = abrir_navegador(url)
    except Exception:
        print("ERRO: Não foi possível abrir o navegador para a autorização.")
        return None

    if resultado is False:
        print("ERRO: O navegador não aceitou a autorização OAuth.")
        return None

    return {
        "code_verifier": code_verifier,
        "code_challenge": code_challenge,
        "state": state,
        "authorization_url": url,
        "configuracao_esperada": configuracao_esperada,
    }


def executar(
    entrada_segura=None,
    abrir_navegador=None,
    trocar_token_fn=trocar_token,
    caminho_config=None,
):
    """Conclui OAuth no mesmo processo que criou o verifier PKCE."""
    if entrada_segura is None and not sys.stdin.isatty():
        print("terminal_protegido_indisponivel")
        return 1
    autorizacao = criar_autorizacao(abrir_navegador=abrir_navegador, caminho_config=caminho_config)

    if not autorizacao:
        return 1

    entrada_segura = entrada_segura or getpass.getpass
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            redirect_recebido = entrada_segura(
                "Cole a URL completa de retorno OAuth (entrada oculta): "
            ).strip()
    except (Exception, KeyboardInterrupt):
        print("terminal_protegido_falhou")
        return 1

    sucesso, mensagem = trocar_token_fn(
        redirect_recebido,
        autorizacao["code_verifier"],
        autorizacao["state"],
        caminho_config=caminho_config,
        configuracao_esperada=autorizacao["configuracao_esperada"],
    )

    print(mensagem)
    return 0 if sucesso else 1


def main(argv=None):
    """CLI explícita; a API executar e seu armazenamento padrão permanecem."""
    import argparse
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "argumentos_oauth_invalidos; nao forneca credenciais em argumentos.\n")
    parser = Parser(description="Autorização PKCE supervisionada.", allow_abbrev=False)
    parser.add_argument("--config", metavar="ARQUIVO_PRIVADO",
        help="Caminho absoluto autorizado; omitido, mantém o armazenamento padrão.")
    args = parser.parse_args(argv)
    if args.config is not None:
        try:
            caminho_absoluto(args.config)  # Validação sintática, sem abrir arquivo.
        except ErroOAuth as erro:
            print(erro.codigo)
            return 2
    return executar(caminho_config=args.config)


if __name__ == "__main__":
    raise SystemExit(main())

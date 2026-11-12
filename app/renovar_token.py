"""Renovação existente, agora com armazenamento compartilhado e sem I/O no import."""
import argparse

from credenciais_oauth import ENV_PATH, executar_renovacao


def renovar_token(caminho_config=None, **opcoes):
    return executar_renovacao(ENV_PATH if caminho_config is None else caminho_config, **opcoes)


def verificar_access_token(caminho_config=None, **opcoes):
    sucesso, codigo = executar_renovacao(ENV_PATH if caminho_config is None else caminho_config,
                                        apenas_verificar=True, **opcoes)
    return True if sucesso else False if codigo == "access_token_rejeitado" else None


def garantir_token_valido(caminho_config=None, **opcoes):
    sucesso, codigo = executar_renovacao(ENV_PATH if caminho_config is None else caminho_config,
                                        verificar=True, **opcoes)
    print(codigo)
    return sucesso


def executar(argv=None):
    parser = argparse.ArgumentParser(description="Renovação OAuth separada da coleta.")
    parser.add_argument("--renovar-supervisionado", action="store_true", required=True)
    parser.add_argument("--config", required=True, help="Arquivo de configuração absoluto autorizado.")
    args = parser.parse_args(argv)
    sucesso, codigo = renovar_token(args.config)
    print(codigo)
    return 0 if sucesso else 2


if __name__ == "__main__":
    raise SystemExit(executar())

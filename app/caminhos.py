import os

from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
CAMINHO_BANCO_PADRAO = BASE_DIR / "data" / "promocoes.db"
VARIAVEL_CAMINHO_BANCO = "BOT_PROMOCOES_CAMINHO_BANCO"


def resolver_caminho_banco(caminho_explicito=None):
    """
    Resolve o único banco do projeto sem depender do diretório atual.

    Um caminho injetado, inclusive por testes, precisa ser absoluto para não
    transformar uma mudança de CWD em outro banco silencioso.
    """

    valor = (
        caminho_explicito
        if caminho_explicito is not None
        else os.getenv(
            VARIAVEL_CAMINHO_BANCO
        )
    )

    if valor is None or not str(valor).strip():
        return CAMINHO_BANCO_PADRAO.resolve()

    caminho = Path(
        str(valor)
    ).expanduser()

    if not caminho.is_absolute():
        raise ValueError(
            f"{VARIAVEL_CAMINHO_BANCO} precisa ser um caminho absoluto."
        )

    return caminho.resolve()


def exigir_banco_existente(caminho=None):
    caminho_resolvido = resolver_caminho_banco(caminho)

    if not caminho_resolvido.is_file():
        raise FileNotFoundError(
            "Banco SQLite não encontrado em "
            f"{caminho_resolvido}. Execute a migração operacional explícita "
            "ou informe um caminho de teste absoluto."
        )

    return caminho_resolvido


def caminho_bloqueios_publicacao(caminho_banco=None):
    caminho = resolver_caminho_banco(caminho_banco)
    return caminho.parent / "locks_publicacao"

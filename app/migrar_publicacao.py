import argparse
import sqlite3

from pathlib import Path

import seguranca_publicacao as seguranca

from caminhos import (
    exigir_banco_existente,
    resolver_caminho_banco,
)


def criar_backup_sqlite(
    caminho_banco,
    caminho_backup,
):
    """Cria snapshot consistente via SQLite backup API, inclusive com WAL."""

    origem = exigir_banco_existente(
        caminho_banco
    )
    destino = Path(
        caminho_backup
    ).expanduser()

    if not destino.is_absolute():
        raise ValueError(
            "O caminho do backup precisa ser absoluto."
        )

    destino = destino.resolve()

    if destino.exists():
        raise FileExistsError(
            f"Backup já existe: {destino}"
        )

    destino.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    origem_conexao = sqlite3.connect(
        origem.as_uri() + "?mode=ro",
        uri=True,
    )
    destino_conexao = sqlite3.connect(
        destino,
    )

    try:
        origem_conexao.backup(
            destino_conexao,
        )
        integridade = destino_conexao.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0]
        if integridade != "ok":
            raise RuntimeError("O snapshot SQLite não passou no integrity_check.")

    finally:
        destino_conexao.close()
        origem_conexao.close()

    return destino


def executar_pre_verificacao(
    caminho_banco=None,
):
    caminho = resolver_caminho_banco(
        caminho_banco
    )
    seguranca.CAMINHO_BANCO = caminho
    return seguranca.pre_verificar_migracao_publicacao(
        caminho
    )


def aplicar_migracao(
    caminho_banco,
    caminho_backup,
):
    caminho = resolver_caminho_banco(
        caminho_banco
    )
    seguranca.CAMINHO_BANCO = caminho
    diagnostico = executar_pre_verificacao(
        caminho
    )

    if diagnostico["erros"]:
        raise RuntimeError(
            "Pré-verificação reprovada: "
            + "; ".join(
                diagnostico["erros"]
            )
        )

    backup = criar_backup_sqlite(
        caminho,
        caminho_backup,
    )
    seguranca.aplicar_migracao_publicacao()
    seguranca.garantir_tabelas_seguranca()
    posterior = executar_pre_verificacao(
        caminho
    )

    if posterior["erros"]:
        raise RuntimeError(
            "Migração aplicada, mas a verificação posterior falhou: "
            + "; ".join(
                posterior["erros"]
            )
        )

    return backup, posterior


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Pré-verifica e aplica explicitamente a migração de publicação."
        )
    )
    parser.add_argument(
        "--banco",
        help="Caminho absoluto do SQLite; padrão é o banco do projeto.",
    )
    parser.add_argument(
        "--aplicar",
        action="store_true",
        help="Aplica DDL somente após pré-verificação e backup.",
    )
    parser.add_argument(
        "--backup",
        help="Caminho absoluto obrigatório do backup ao usar --aplicar.",
    )
    argumentos = parser.parse_args(argv)

    try:
        diagnostico = executar_pre_verificacao(
            argumentos.banco
        )

        print(
            "Integridade:",
            diagnostico["integridade"],
        )
        print(
            "Duplicidades da fila:",
            diagnostico["duplicidades_fila"],
        )
        print(
            "Nulos na fila:",
            diagnostico["nulos_fila"],
        )
        print(
            "Referências órfãs:",
            diagnostico["referencias_orfas"],
        )
        print(
            "Duplicidades de controle:",
            diagnostico["duplicidades_controle"],
        )
        print(
            "Controles inconsistentes:",
            diagnostico["controles_inconsistentes"],
        )
        print(
            "Históricos inconsistentes:",
            diagnostico["historicos_inconsistentes"],
        )
        print(
            "Duplicidades históricas:",
            diagnostico["duplicidades_historico"],
        )

        if diagnostico["erros"]:
            print(
                "Migração bloqueada:",
                "; ".join(diagnostico["erros"]),
            )
            return 2

        if not argumentos.aplicar:
            print(
                "Pré-verificação aprovada. Use --aplicar --backup CAMINHO "
                "para executar a migração."
            )
            return 0

        if not argumentos.backup:
            print(
                "--backup é obrigatório com --aplicar."
            )
            return 2

        backup, _ = aplicar_migracao(
            argumentos.banco,
            argumentos.backup,
        )
        print(
            "Migração concluída. Backup:",
            backup,
        )
        return 0

    except Exception as erro:
        print(
            "Migração não aplicada:",
            type(erro).__name__,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

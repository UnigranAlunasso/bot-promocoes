import argparse
import sqlite3

from pathlib import Path

import seguranca_publicacao as seguranca
from expressoes_sqlite import validar_expressoes_esquema, verificar_integridade_segura

from caminhos import (
    exigir_banco_existente,
    resolver_caminho_banco,
    validar_conexao_banco,
)


def criar_backup_sqlite(
    caminho_banco,
    caminho_backup,
    *, conexao_origem=None,
):
    """Cria snapshot consistente via SQLite backup API, inclusive com WAL."""

    if caminho_banco is None:
        raise ValueError("O backup exige o caminho explícito do banco de origem.")
    origem = exigir_banco_existente(
        caminho_banco
    )
    if conexao_origem is not None:
        if conexao_origem.in_transaction:
            raise ValueError("Backup exige conexão sem transação pendente; finalize o trabalho do chamador explicitamente.")
        validar_conexao_banco(conexao_origem, origem)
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

    propria = conexao_origem is None
    origem_conexao = conexao_origem if not propria else sqlite3.connect(
        origem.as_uri() + "?mode=ro",
        uri=True,
    )
    destino_conexao = None

    try:
        validar_conexao_banco(origem_conexao, origem)
        validar_expressoes_esquema(origem_conexao.cursor())
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino_conexao = sqlite3.connect(destino)
        origem_conexao.backup(
            destino_conexao,
        )
        integridade = verificar_integridade_segura(destino_conexao)
        if integridade != "ok":
            raise RuntimeError("O snapshot SQLite não passou no integrity_check.")

    finally:
        if destino_conexao is not None:
            destino_conexao.close()
        if propria:
            origem_conexao.close()

    return destino


def executar_pre_verificacao(
    caminho_banco=None,
    *, conexao=None,
):
    caminho = resolver_caminho_banco(
        caminho_banco
    )
    return seguranca.pre_verificar_migracao_publicacao(
        caminho, conexao=conexao,
    )


def _identidade_banco(caminho):
    estado = caminho.stat()
    if not estado.st_ino:
        raise RuntimeError("Identidade do arquivo SQLite não pode ser comprovada neste sistema de arquivos.")
    return estado.st_dev, estado.st_ino


def aplicar_migracao(
    caminho_banco,
    caminho_backup,
):
    if caminho_banco is None:
        raise ValueError("aplicar_migracao exige o caminho explícito do banco.")
    caminho = exigir_banco_existente(caminho_banco)
    identidade = _identidade_banco(caminho)
    conexao = seguranca._abrir_conexao_publicacao(caminho)
    transacao_iniciada = False

    def verificar_identidade():
        try:
            if _identidade_banco(caminho) != identidade:
                raise RuntimeError("Identidade do arquivo SQLite mudou durante a operação.")
            validar_conexao_banco(conexao, caminho)
        except (OSError, sqlite3.DatabaseError) as erro:
            raise RuntimeError("Identidade do banco solicitado não pode mais ser confirmada.") from erro

    try:
        if conexao.in_transaction:
            raise RuntimeError("Conexão de migração já possui uma transação pendente.")
        verificar_identidade()
        diagnostico = executar_pre_verificacao(caminho, conexao=conexao)
        if diagnostico["erros"]:
            raise RuntimeError("Pré-verificação reprovada: " + "; ".join(diagnostico["erros"]))
        verificar_identidade()
        backup = criar_backup_sqlite(caminho, caminho_backup, conexao_origem=conexao)
        verificar_identidade()
        conexao.execute("BEGIN IMMEDIATE")
        transacao_iniciada = True
        seguranca.aplicar_migracao_publicacao(
            caminho, conexao=conexao, verificar_identidade=verificar_identidade,
            gerenciar_transacao=False,
        )
        verificar_identidade()
        seguranca.garantir_tabelas_seguranca(caminho, conexao=conexao)
        posterior = executar_pre_verificacao(caminho, conexao=conexao)
        verificar_identidade()
        if (
            posterior["erros"] or posterior["estado_indice_fila"] != "valido"
            or posterior["caminho_banco"] != str(caminho)
        ):
            raise RuntimeError("Verificação posterior não confirmou o esquema completo e o índice do banco solicitado.")
        posterior["identidade_arquivo"] = identidade
        resultado = backup, posterior
        conexao.execute("COMMIT")
        return resultado
    except BaseException:
        if transacao_iniciada and conexao.in_transaction:
            conexao.execute("ROLLBACK")
        raise
    finally:
        conexao.close()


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
        caminho = exigir_banco_existente(argumentos.banco)
        diagnostico = executar_pre_verificacao(
            caminho
        )

        print(
            "Integridade:",
            diagnostico["integridade"],
        )
        print(
            "Índice da fila:",
            diagnostico["estado_indice_fila"] or "não verificado",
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
            caminho,
            argumentos.backup,
        )
        print(
            "Migração concluída. Backup:",
            backup,
        )
        return 0

    except Exception as erro:
        print(
            "Migração não concluída:",
            type(erro).__name__,
            str(erro),
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

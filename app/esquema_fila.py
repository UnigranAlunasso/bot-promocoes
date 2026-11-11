"""Contrato SQLite compartilhado pela migração e pelos consumidores da fila.

Todas as verificações são somente leitura. Metadados que não possam ser
interpretados com segurança bloqueiam o uso, sem tentar reparar o banco.
"""

import re
import sqlite3


def identificador_sqlite(nome):
    """SQLite compara identificadores sem caixa apenas no alfabeto ASCII."""
    return nome.translate(str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))


def _validar_id_fila(cursor, colunas):
    definicao = cursor.execute("""
        SELECT sql FROM main.sqlite_master
        WHERE type = 'table' AND name = 'fila_publicacao' COLLATE NOCASE
    """).fetchone()
    tabelas = cursor.execute("PRAGMA main.table_list").fetchall()
    tabela = next(
        (t for t in tabelas if t[0] == "main" and identificador_sqlite(t[1]) == "FILA_PUBLICACAO"), None,
    )
    if (
        not definicao or not definicao[0] or not tabela
        or tabela[2] != "table" or tabela[4]
    ):
        raise ValueError(
            "fila_publicacao.id exige tabela comum com rowid; "
            "WITHOUT ROWID e estruturas não classificáveis são incompatíveis."
        )

    coluna_id = colunas.get("ID")
    chaves = [identificador_sqlite(coluna[1]) for coluna in colunas.values() if coluna[5]]
    if (
        not coluna_id
        or identificador_sqlite(coluna_id[2]) != "INTEGER"
        or coluna_id[5] != 1
        or coluna_id[6] != 0
        or chaves != ["ID"]
    ):
        raise ValueError(
            "fila_publicacao.id precisa ser INTEGER PRIMARY KEY, única chave "
            "primária e coluna normal, com geração automática como alias de rowid."
        )

    # INTEGER PRIMARY KEY DESC (na declaração da coluna) é uma exceção do
    # SQLite: cria índice de PK, admite NULL e não gera o valor de id.
    # PRIMARY KEY(id DESC) na restrição da tabela continua sendo alias válido.
    indices = cursor.execute("PRAGMA main.index_list('fila_publicacao')").fetchall()
    if any(indice[3] == "pk" for indice in indices):
        raise ValueError(
            "fila_publicacao.id possui PRIMARY KEY com índice próprio, sem "
            "a garantia de não nulidade e geração automática do alias de rowid."
        )
    # notnull=0 em table_xinfo é normal para INTEGER PRIMARY KEY: a não
    # nulidade, a unicidade e a geração são garantidas pelo próprio rowid.


def _collation_coluna(cursor, nome):
    # table_info/table_xinfo não expõem a collation declarada. EXPLAIN apenas
    # compila a mesma comparação col = ? usada pelos consumidores; não lê
    # registros nem executa a consulta. NOT INDEXED impede inferir a regra
    # a partir do índice que está sendo validado. Evita analisar SQL textual
    # com regex, que confundiria comentários, defaults e nomes entre aspas.
    plano = cursor.execute(
        f'EXPLAIN SELECT "{nome}" = ? FROM main."fila_publicacao" NOT INDEXED',
        (None,),
    ).fetchall()
    comparacoes = [linha[5] for linha in plano if linha[1] == "Eq"]
    metadado = comparacoes[0] if len(comparacoes) == 1 else None
    reconhecido = re.fullmatch(
        r"(BINARY|NOCASE|RTRIM)-(8|16LE|16BE)",
        metadado if isinstance(metadado, str) else "",
        re.IGNORECASE | re.ASCII,
    )
    if not reconhecido:
        raise ValueError(
            f"Collation de fila_publicacao.{nome} não classificável pelos "
            "metadados SQLite; uso bloqueado para revisão manual."
        )
    return identificador_sqlite(reconhecido[1])


def _validar_indices_adicionais(cursor, collations):
    """Aceita UNIQUEs implicados por id ou pela deduplicação canônica.

    Inclui índices parciais redundantes. Expressões e restrições independentes
    exigem revisão manual quando não é possível provar essa implicação.
    BINARY é mais discriminante que NOCASE/RTRIM: igualdade BINARY implica
    igualdade em ambas, mas a implicação inversa não é válida.
    """
    indices = cursor.execute("PRAGMA main.index_list('fila_publicacao')").fetchall()
    for indice in indices:
        if not indice[2] or identificador_sqlite(indice[1]) == "UX_FILA_ITEM_DATA":
            continue
        nome = indice[1].replace("'", "''")
        chaves = [r for r in cursor.execute(f"PRAGMA main.index_xinfo('{nome}')") if r[5]]
        termos = [(identificador_sqlite(r[2]) if r[2] is not None else None,
                   identificador_sqlite(r[4]) if r[4] is not None else None) for r in chaves]
        if any(collation not in {"BINARY", "NOCASE", "RTRIM"} for _, collation in termos):
            raise ValueError(f"Índice UNIQUE adicional {indice[1]!r}: collation não classificável; revisão manual necessária.")
        if any(coluna == "ID" for coluna, _ in termos):
            continue
        if all(any(coluna == identificador_sqlite(esperada) and (collation == regra or collation == "BINARY")
                   for coluna, collation in termos) for esperada, regra in collations.items()):
            continue
        raise ValueError(
            f"Índice UNIQUE adicional {indice[1]!r} não é garantido pelo contrato "
            "de id/item_id/data_operacional e pode rejeitar candidatos distintos. "
            "Expressões ou predicados não comprovados exigem revisão manual; nenhum índice foi removido."
        )


def validar_contrato_fila(cursor):
    """Exige id gerado pelo SQLite e retorna as collations da deduplicação.

    Aceita INTEGER PRIMARY KEY com ou sem AUTOINCREMENT, preservando seu
    comportamento nativo. As collations BINARY, NOCASE e RTRIM são mantidas
    conforme declaradas nas colunas, sem normalizar os valores comerciais.
    """
    try:
        colunas = {
            identificador_sqlite(linha[1]): linha
            for linha in cursor.execute("PRAGMA main.table_xinfo('fila_publicacao')")
        }
        _validar_id_fila(cursor, colunas)
        for nome in ("item_id", "data_operacional"):
            if identificador_sqlite(nome) not in colunas or colunas[identificador_sqlite(nome)][6] != 0:
                raise ValueError(f"fila_publicacao.{nome} precisa ser uma coluna normal existente.")
        collations = {
            nome: _collation_coluna(cursor, nome)
            for nome in ("item_id", "data_operacional")
        }
        _validar_indices_adicionais(cursor, collations)
        return collations
    except sqlite3.DatabaseError as erro:
        raise ValueError(
            "Não foi possível confirmar o contrato de fila_publicacao.id e "
            f"as collations da fila pelos metadados SQLite: {erro}"
        ) from erro


def indice_fila_item_data_valido(cursor):
    """Exige UNIQUE não parcial com as mesmas colunas e collations da fila."""
    try:
        collations = validar_contrato_fila(cursor)
        indices = cursor.execute("PRAGMA main.index_list('fila_publicacao')").fetchall()
        for indice in indices:
            if identificador_sqlite(indice[1]) != "UX_FILA_ITEM_DATA":
                continue
            if not indice[2] or indice[4]:
                return False
            chaves = [
                linha for linha in cursor.execute("PRAGMA main.index_xinfo('ux_fila_item_data')")
                if linha[5]
            ]
            return (
                [identificador_sqlite(linha[2]) if linha[2] is not None else None for linha in chaves]
                == [identificador_sqlite(nome) for nome in collations]
                and [identificador_sqlite(linha[4]) for linha in chaves] == list(collations.values())
            )
    except (ValueError, sqlite3.DatabaseError):
        return False
    return False

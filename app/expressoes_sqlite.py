"""Barreira estática antes de leituras que possam avaliar SQL do esquema.

Não executa expressões para demonstrar segurança. CHECKs fora do controle,
colunas geradas, índices de expressão e defaults fora do perfil reconhecido
exigem revisão manual. Predicados simples de índices legados são preservados.
"""

import sqlite3
from contextlib import contextmanager

from checks_publicacao import _expressao, _extrair_checks, _tokens
from esquema_fila import identificador_sqlite


def _linhas(cursor, sql, campos, parametros=()):
    resultado = cursor.execute(sql, parametros)
    descricao = resultado.description
    if (not isinstance(descricao, (tuple, list)) or len(descricao) != len(campos)
            or any(not isinstance(c, (tuple, list)) or not c for c in descricao)
            or [c[0] for c in descricao] != campos):
        raise ValueError("Metadados das expressões SQLite não reconhecidos.")
    linhas = resultado.fetchall()
    if any(not isinstance(r, (tuple, list, sqlite3.Row)) or len(r) != len(campos) for r in linhas):
        raise ValueError("Metadados das expressões SQLite inválidos.")
    return linhas


def _collations(tokens, tabela):
    for posicao, token in enumerate(tokens):
        if token == ("palavra", "COLLATE"):
            seguinte = tokens[posicao + 1] if posicao + 1 < len(tokens) else None
            if (seguinte is None or seguinte[0] not in {"palavra", "nome", "texto"}
                    or identificador_sqlite(seguinte[1]) not in {"BINARY", "NOCASE", "RTRIM"}):
                raise ValueError(f"Collation desconhecida na tabela {tabela}: {seguinte!r}; revisão manual necessária.")


def _default_seguro(sql, tabela, coluna):
    if sql is None:
        return
    tokens = _tokens(sql)
    # Remove somente pares externos completos; nada após o literal é ignorado.
    while tokens and tokens[0] == ("simbolo", '('):
        nivel = 0
        for fim, token in enumerate(tokens):
            nivel += (token == ("simbolo", '(')) - (token == ("simbolo", ')'))
            if nivel == 0:
                break
        if nivel or fim != len(tokens) - 1:
            break
        tokens = tokens[1:-1]
    if len(tokens) == 2 and tokens[0] in {("simbolo", '+'), ("simbolo", '-')} and tokens[1][0] == "numero":
        tokens = tokens[1:]
    if len(tokens) == 1 and (tokens[0][0] in {"texto", "numero"} or tokens[0] in {
            ("palavra", p) for p in ("NULL", "TRUE", "FALSE", "CURRENT_TIMESTAMP", "CURRENT_DATE", "CURRENT_TIME")}):
        return
    raise ValueError(f"Tabela {tabela}.{coluna}: DEFAULT não classificado ({sql}); revisão manual necessária.")


def _validar_predicado(tokens, colunas, indice):
    _collations(tokens, f"do índice {indice}")
    permitidas = {"AND", "OR", "NOT", "IS", "NULL", "IN", "ISNULL", "NOTNULL", "COLLATE", "BINARY", "NOCASE", "RTRIM"}
    for i, (tipo, valor) in enumerate(tokens):
        if tipo in {"texto", "numero"}:
            continue
        if tipo == "simbolo" and valor in {'(', ')', ',', '=', '==', '<>', '!='}:
            continue
        if tipo in {"palavra", "nome"}:
            if tipo == "palavra" and valor in {"LIKE", "GLOB", "REGEXP", "MATCH", "ESCAPE"}:
                raise ValueError(f"Índice {indice}: operador não classificado ({valor}); revisão manual necessária.")
            if valor not in colunas and (tipo != "palavra" or valor not in permitidas):
                raise ValueError(f"Índice {indice}: predicado desconhecido ({valor}); revisão manual necessária.")
            if i + 1 < len(tokens) and tokens[i + 1] == ("simbolo", '(') and (tipo, valor) not in {
                    ("palavra", "IN"), ("palavra", "NOT")}:
                raise ValueError(f"Índice {indice}: chamada não classificada ({valor}); revisão manual necessária.")
            continue
        raise ValueError(f"Índice {indice}: predicado não classificável; revisão manual necessária.")


def validar_expressoes_esquema(cursor):
    """Classifica todo main antes de integrity_check, consultas ou backfill."""
    try:
        objetos = _linhas(cursor, "SELECT type, name, tbl_name, sql FROM main.sqlite_master",
                         ["type", "name", "tbl_name", "sql"])
        if any(any(not isinstance(v, str) or not v for v in r[:3])
               or r[0] not in {"table", "index", "view", "trigger"}
               or (r[3] is not None and not isinstance(r[3], str)) for r in objetos):
            raise ValueError("Objetos ou tipos do catálogo SQLite não reconhecidos.")
        tabelas = {}
        for tipo, nome, _, sql in objetos:
            if tipo != "table":
                continue
            try:
                checks = _extrair_checks(sql, nome)
            except ValueError as erro:
                raise ValueError(f"Tabela {nome}: definição não classificável (tabelas virtuais não são permitidas): {erro}") from erro
            for expressao in checks:
                try:
                    if identificador_sqlite(nome) != "CONTROLE_PUBLICACAO":
                        raise ValueError("contrato auxiliar não reconhecido")
                    _expressao(expressao)
                except (ValueError, RecursionError) as erro:
                    trecho = ' '.join(v for _, v in expressao)[:200]
                    raise ValueError(f"{nome} CHECK não classificado: {trecho}. {erro}; revisão manual necessária.") from erro
            _collations(_tokens(sql), nome)
            colunas = _linhas(cursor, 'SELECT * FROM pragma_table_xinfo(?, \'main\')',
                             ["cid", "name", "type", "notnull", "dflt_value", "pk", "hidden"], (nome,))
            if not colunas or any(not isinstance(r[1], str) or type(r[6]) is not int or r[6] != 0 for r in colunas):
                raise ValueError(f"Tabela {nome}: coluna gerada, oculta ou metadados desconhecidos; expressão não classificada.")
            for coluna in colunas:
                _default_seguro(coluna[4], nome, coluna[1])
            tabelas[identificador_sqlite(nome)] = {identificador_sqlite(r[1]) for r in colunas}
        for tipo, nome, tabela, sql in objetos:
            if tipo != "index":
                continue
            chaves = _linhas(cursor, 'SELECT * FROM pragma_index_xinfo(?, \'main\')',
                            ["seqno", "cid", "name", "desc", "coll", "key"], (nome,))
            if not chaves or any(type(r[1]) is not int or r[1] < -2 or type(r[5]) is not int or r[5] not in {0, 1} for r in chaves):
                raise ValueError(f"Índice {nome}: metadados não classificáveis.")
            if any(r[1] == -2 for r in chaves):
                raise ValueError(f"Índice {nome}: expressão não classificada; revisão manual necessária.")
            if identificador_sqlite(tabela) not in tabelas or any(
                    r[1] >= 0 and (not isinstance(r[2], str) or identificador_sqlite(r[2]) not in tabelas[identificador_sqlite(tabela)])
                    for r in chaves):
                raise ValueError(f"Índice {nome}: colunas não classificáveis.")
            if any(r[4] is not None and (not isinstance(r[4], str) or identificador_sqlite(r[4]) not in {
                    "BINARY", "NOCASE", "RTRIM"}) for r in chaves):
                raise ValueError(f"Índice {nome}: collation desconhecida; revisão manual necessária.")
            if sql is not None:
                tokens = _tokens(sql)
                onde = [i for i, t in enumerate(tokens) if t == ("palavra", "WHERE")]
                if onde:
                    if len(onde) != 1 or identificador_sqlite(tabela) not in tabelas:
                        raise ValueError(f"Índice {nome}: predicado não classificável.")
                    predicado = tokens[onde[0] + 1:]
                    if predicado and predicado[-1] == ("simbolo", ';'):
                        predicado = predicado[:-1]
                    _validar_predicado(predicado, tabelas[identificador_sqlite(tabela)], nome)
    except (sqlite3.DatabaseError, RecursionError) as erro:
        raise ValueError(f"Não foi possível classificar as expressões SQLite: {erro}") from erro


@contextmanager
def snapshot_validacao(conexao):
    """Fixa o esquema lido sem confirmar nem descartar trabalho do chamador."""
    conexao.execute("SAVEPOINT bot_snapshot_validacao")
    try:
        yield
    finally:
        if conexao.in_transaction:
            conexao.execute("RELEASE bot_snapshot_validacao")


def verificar_integridade_segura(conexao):
    # O snapshot impede DDL concorrente entre a classificação e a avaliação.
    with snapshot_validacao(conexao):
        cursor = conexao.cursor()
        validar_expressoes_esquema(cursor)
        return cursor.execute("PRAGMA main.integrity_check").fetchone()[0]

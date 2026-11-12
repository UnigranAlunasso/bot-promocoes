"""Contratos mínimos dos consumidores da fila/publicação, somente leitura.

Nomes comerciais são TEXT opacos. IDs internos são inteiros; referências de
auditoria e carryover admitem NULL e não exigem pais históricos ainda vivos.
Ausência de tabelas opcionais não instala nem habilita funcionalidades.
"""

import re
import sqlite3
from contextlib import closing
from decimal import Decimal

from checks_publicacao import _tokens
from esquema_fila import identificador_sqlite
from expressoes_sqlite import _linhas, snapshot_validacao, validar_expressoes_esquema
from caminhos import exigir_banco_existente


METRICAS_LEGADAS = frozenset("quantidade_palavras quantidade_emojis maiusculas tem_exclamacao tem_pergunta relacionamento problema_solucao curiosidade".split())


def _campos(texto, afinidade):
    return dict.fromkeys(texto.split(), afinidade)


FILA = {
    **_campos("id carryover_de_id affiliate_url_verificada oferta_valida", "INTEGER"),
    **_campos("fonte categoria termo product_id item_id produto affiliate_url status data_operacional origem_oportunidade mensagem_final affiliate_product_id affiliate_item_id affiliate_url_destino affiliate_verificacao_modo affiliate_social_destino titulo_ia titulo_ia_provedor titulo_manual titulo_final titulo_origem", "TEXT"),
    **_campos("preco trend_score deal_score confianca opportunity_score", "NUMERO"),
    **_campos("criado_em copy_gerada_em copy_editada_em affiliate_url_verificada_em oferta_revalidada_em titulo_gerado_em titulo_editado_em", "DATA"),
}
CONTROLE = {
    **_campos("id fila_id tentativas", "INTEGER"),
    **_campos("canal destino estado token_hash hash_mensagem confirmacao_hash mensagem_id motivo_ultimo_estado", "TEXT"),
    **_campos("confirmado_humanamente_em reservado_em envio_iniciado_em confirmado_em atualizado_em", "DATA"),
}
HISTORICO = {**_campos("id fila_id", "INTEGER"), **_campos("canal destino hash_mensagem mensagem_id", "TEXT"), "enviado_em": "DATA"}
AUDITORIA = {**_campos("id fila_id", "INTEGER"), **_campos("canal destino acao motivo hash_mensagem", "TEXT"), "criado_em": "DATA"}
TECNICA = {"id": "INTEGER", **_campos("canal destino acao hash_mensagem", "TEXT"), "criado_em": "DATA"}
DESEMPENHO = {
    **_campos("id fila_id visualizacoes cliques vendas", "INTEGER"),
    **dict.fromkeys(METRICAS_LEGADAS, "INTEGER"),
    **_campos("canal categoria produto titulo origem_titulo mensagem_id", "TEXT"),
    **_campos("preco opportunity_score comissao", "NUMERO"),
    **_campos("publicado_em atualizado_em", "DATA"),
}
CUPONS = {
    **_campos("id somente_novos_usuarios ativo", "INTEGER"),
    **_campos("codigo descricao tipo_desconto fonte fonte_url", "TEXT"),
    **_campos("valor_desconto desconto_maximo valor_minimo", "NUMERO"),
    **_campos("inicio fim verificado_em", "DATA"),
}
APLICABILIDADE = {**_campos("id cupom_id aplicavel", "INTEGER"), **_campos("product_id item_id categoria observacao", "TEXT"), "verificado_em": "DATA"}
CONTRATOS = {
    "fila_publicacao": FILA, "controle_publicacao": CONTROLE, "publicacoes_enviadas": HISTORICO,
    "auditoria_publicacao": AUDITORIA, "auditoria_teste_tecnico": TECNICA,
    "desempenho_publicacao": DESEMPENHO, "cupons": CUPONS, "cupom_aplicabilidade": APLICABILIDADE,
}
OBRIGATORIAS = {
    "controle_publicacao": {"fila_id", "canal", "destino", "hash_mensagem", "tentativas"},
    "publicacoes_enviadas": {"fila_id", "canal", "destino", "hash_mensagem"},
    "desempenho_publicacao": {"fila_id", "canal"},
    "auditoria_publicacao": {"canal", "acao"}, "auditoria_teste_tecnico": {"canal", "destino", "acao", "hash_mensagem"},
    "cupons": {"codigo"}, "cupom_aplicabilidade": {"cupom_id", "aplicavel"},
}
UNIQUE = {
    "controle_publicacao": ("fila_id", "canal", "destino"), "publicacoes_enviadas": ("fila_id", "canal", "destino"),
    "desempenho_publicacao": ("fila_id", "canal"), "cupons": ("codigo", "fonte"),
    "cupom_aplicabilidade": ("cupom_id", "product_id", "item_id"),
}
DEFAULTS = {
    "fila_publicacao": {"criado_em": "CURRENT_TIMESTAMP", "affiliate_url_verificada": "0", "oferta_valida": "0"},
    "controle_publicacao": {"tentativas": "1"},
    "publicacoes_enviadas": {"enviado_em": "CURRENT_TIMESTAMP"},
    "auditoria_publicacao": {"criado_em": "CURRENT_TIMESTAMP"},
    "auditoria_teste_tecnico": {"criado_em": "CURRENT_TIMESTAMP"},
    "desempenho_publicacao": {**dict.fromkeys(METRICAS_LEGADAS, "0"), **dict.fromkeys(("visualizacoes", "cliques", "vendas", "comissao"), "0"), "atualizado_em": "CURRENT_TIMESTAMP"},
    "cupons": {"valor_minimo": "0", "somente_novos_usuarios": "0", "ativo": "1"},
    "cupom_aplicabilidade": {"aplicavel": "0"},
}
NULAVEIS = {
    "fila_publicacao": {"product_id", "carryover_de_id", "affiliate_url", "mensagem_final", "copy_gerada_em", "copy_editada_em", "affiliate_url_verificada_em", "affiliate_product_id", "affiliate_item_id", "affiliate_url_destino", "affiliate_verificacao_modo", "affiliate_social_destino", "oferta_revalidada_em", "titulo_ia", "titulo_ia_provedor", "titulo_manual", "titulo_final", "titulo_origem", "titulo_gerado_em", "titulo_editado_em"},
    "controle_publicacao": {"token_hash", "confirmacao_hash", "confirmado_humanamente_em", "envio_iniciado_em", "confirmado_em", "mensagem_id"},
    "publicacoes_enviadas": {"mensagem_id"},
    "auditoria_publicacao": {"fila_id", "destino", "motivo", "hash_mensagem"},
    "auditoria_teste_tecnico": set(),
    "desempenho_publicacao": {"categoria", "produto", "preco", "opportunity_score", "titulo", "origem_titulo", "mensagem_id"},
    "cupons": {"descricao", "tipo_desconto", "valor_desconto", "desconto_maximo", "inicio", "fim", "fonte", "fonte_url", "verificado_em"},
    "cupom_aplicabilidade": {"product_id", "item_id", "categoria", "verificado_em", "observacao"},
}
EXATAS = {"fila_id", "cupom_id", "carryover_de_id", "canal", "destino", "estado", "status", "token_hash", "confirmacao_hash", "hash_mensagem", "codigo"}
PAIS = {"controle_publicacao": ("fila_id", "fila_publicacao"), "publicacoes_enviadas": ("fila_id", "fila_publicacao"),
        "desempenho_publicacao": ("fila_id", "fila_publicacao"), "cupom_aplicabilidade": ("cupom_id", "cupons")}
PAIS_OPCIONAIS = {"auditoria_publicacao": ("fila_id", "fila_publicacao"), "fila_publicacao": ("carryover_de_id", "fila_publicacao")}


def afinidade_sqlite(tipo, *, estrito=False):
    if not isinstance(tipo, str):
        raise ValueError("Tipo declarado SQLite não reconhecido.")
    tipo = identificador_sqlite(tipo)
    if estrito and tipo == "ANY":
        return "SEM_AFINIDADE"  # STRICT ANY preserva '007'; não aplica NUMERIC.
    if "INT" in tipo:
        return "INTEGER"
    if any(t in tipo for t in ("CHAR", "CLOB", "TEXT")):
        return "TEXT"
    if "BLOB" in tipo or not tipo:
        return "BLOB"
    if any(t in tipo for t in ("REAL", "FLOA", "DOUB")):
        return "REAL"
    return "NUMERIC"


def _default(sql):
    if sql is None:
        return None
    tokens = _tokens(sql)
    while len(tokens) >= 3 and tokens[0] == ("simbolo", '(') and tokens[-1] == ("simbolo", ')'):
        tokens = tokens[1:-1]
    sinal = 1
    if len(tokens) == 2 and tokens[0] in {("simbolo", '+'), ("simbolo", '-')} and tokens[1][0] == "numero":
        sinal = -1 if tokens[0][1] == '-' else 1
        tokens = tokens[1:]
    if len(tokens) == 1 and tokens[0][0] in {"numero", "texto"} and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", tokens[0][1]):
        valor = sinal * Decimal(tokens[0][1])
        return str(int(valor)) if valor in {0, 1} else None
    if len(tokens) == 1 and tokens[0][0] == "palavra":
        return {"FALSE": "0", "TRUE": "1"}.get(tokens[0][1], tokens[0][1])
    return None


def _id_gerado(cursor, tabela, colunas, indices):
    chave = colunas.get("ID")
    tabelas = _linhas(cursor, "PRAGMA main.table_list", ["schema", "name", "type", "ncol", "wr", "strict"])
    metadados = [r for r in tabelas if r[0] == "main" and identificador_sqlite(r[1]) == identificador_sqlite(tabela)]
    if (len(metadados) != 1 or metadados[0][2] != "table" or metadados[0][4] != 0 or not chave
            or identificador_sqlite(chave[2]) != "INTEGER" or chave[5] != 1
            or [r[1] for r in colunas.values() if r[5]] != [chave[1]]
            or any(r[3] == "pk" for r in indices)
            or (chave[4] is not None and _default(chave[4]) != "NULL")):
        raise ValueError(f"{tabela}.id exige INTEGER PRIMARY KEY como alias de rowid, com geração automática; variante não comprovada.")


def _collation(cursor, tabela, coluna):
    versao = cursor.execute("PRAGMA main.schema_version").fetchone()
    if not versao or len(versao) != 1 or type(versao[0]) is not int:
        raise ValueError(f"{tabela}.{coluna}: versão do esquema não reconhecida.")
    plano = cursor.execute(f'EXPLAIN SELECT "{coluna}" = ? FROM main."{tabela}" NOT INDEXED /* contrato={versao[0]} */', (None,)).fetchall()
    if any(len(r) < 6 for r in plano):
        raise ValueError(f"{tabela}.{coluna}: metadados da collation não reconhecidos.")
    eq = [r[5] for r in plano if r[1] == "Eq"]
    if len(eq) != 1 or not isinstance(eq[0], str) or not re.fullmatch("BINARY-(8|16LE|16BE)", eq[0], re.I | re.ASCII):
        raise ValueError(f"{tabela}.{coluna}: collation incompatível ({eq!r}); exige BINARY para identidade exata.")


def _politicas_conflito(cursor, tabela):
    """index_list não informa algoritmos de conflito das constraints.

    Somente ABORT (explícito ou padrão) preserva o contrato dos consumidores:
    erro sem substituição silenciosa, omissão ou rollback do trabalho alheio.
    Inspeciona tokens do corpo da tabela, nunca literais, comentários ou SQL
    aninhado em CHECK/default. O catálogo já contém SQL aceito pelo SQLite.
    """
    linhas = _linhas(cursor, "SELECT sql FROM main.sqlite_master WHERE type='table' AND name=? COLLATE NOCASE", ["sql"], (tabela,))
    if len(linhas) != 1 or not isinstance(linhas[0][0], str):
        raise ValueError(f"{tabela}: SQL das constraints desconhecido.")
    tokens = _tokens(linhas[0][0])
    profundidade = 0
    for i, token in enumerate(tokens):
        if token == ("simbolo", "("):
            profundidade += 1
        elif token == ("simbolo", ")"):
            profundidade -= 1
        elif profundidade == 1 and token == ("palavra", "ON") and tokens[i + 1:i + 2] == [("palavra", "CONFLICT")]:
            politica = tokens[i + 2:i + 3]
            if politica != [("palavra", "ABORT")]:
                nome = politica[0][1] if politica else "desconhecida"
                raise ValueError(f"{tabela}: ON CONFLICT {nome} incompatível nas constraints; exige ABORT para preservar registros e transações.")


def _unicidade(cursor, tabela, indices):
    esperado = tuple(identificador_sqlite(c) for c in UNIQUE.get(tabela, ()))
    encontrou = not esperado
    for indice in indices:
        if not indice[2]:
            continue
        chaves = _linhas(cursor, 'SELECT * FROM pragma_index_xinfo(?, \'main\')',
                         ["seqno", "cid", "name", "desc", "coll", "key"], (indice[1],))
        termos = {identificador_sqlite(r[2]): identificador_sqlite(r[4]) for r in chaves if r[5] and isinstance(r[2], str) and isinstance(r[4], str)}
        redundante = "ID" in termos or (esperado and set(esperado).issubset(termos) and all(termos[c] == "BINARY" for c in esperado))
        if not redundante:
            raise ValueError(f"{tabela}: UNIQUE adicional {indice[1]!r} pode impedir operações legítimas; revisão manual necessária.")
        if esperado and set(termos) == set(esperado) and not indice[4] and all(termos[c] == "BINARY" for c in esperado):
            encontrou = True
    if not encontrou:
        raise ValueError(f"{tabela}: UNIQUE({', '.join(UNIQUE[tabela])}) completo com collation BINARY ausente ou incompatível.")


def _tabela_comum(cursor, tabela):
    objetos = _linhas(cursor, "SELECT type FROM main.sqlite_master WHERE name=? COLLATE NOCASE", ["type"], (tabela,))
    tipos = [r[0] for r in objetos]
    if tipos.count("table") != 1 or any(t not in {"table", "trigger"} for t in tipos):
        raise ValueError(f"{tabela}: exige tabela comum existente; tipo(s) incompatível(is): {tipos!r}.")


def _referencias_declaradas(cursor, tabela, dados):
    chaves = _linhas(cursor, 'SELECT * FROM pragma_foreign_key_list(?, \'main\')',
                    ["id", "seq", "table", "from", "to", "on_update", "on_delete", "match"], (tabela,))
    vinculo = PAIS.get(tabela, PAIS_OPCIONAIS.get(tabela))
    for fk in chaves:
        if not isinstance(fk[3], str):
            raise ValueError(f"{tabela}: metadados de FK desconhecidos.")
        if vinculo is None or identificador_sqlite(fk[3]) != identificador_sqlite(vinculo[0]):
            raise ValueError(f"{tabela}.{fk[3]}: Foreign Key adicional não demonstrada; pode impedir operações legítimas.")
    if vinculo is None or (tabela not in PAIS and not chaves):
        return
    coluna, pai = vinculo
    _tabela_comum(cursor, pai)
    colunas_pai = _linhas(cursor, 'SELECT * FROM pragma_table_xinfo(?, \'main\')',
                         ["cid", "name", "type", "notnull", "dflt_value", "pk", "hidden"], (pai,))
    indices_pai = _linhas(cursor, 'SELECT * FROM pragma_index_list(?, \'main\')',
                         ["seq", "name", "unique", "origin", "partial"], (pai,))
    if any(not isinstance(r[1], str) or not isinstance(r[2], str) for r in colunas_pai):
        raise ValueError(f"{pai}: metadados da chave pai não reconhecidos.")
    _id_gerado(cursor, pai, {identificador_sqlite(r[1]): r for r in colunas_pai}, indices_pai)
    for fk in chaves:
        if (not isinstance(fk[2], str) or identificador_sqlite(fk[2]) != identificador_sqlite(pai)
                or fk[4] is not None and (not isinstance(fk[4], str) or identificador_sqlite(fk[4]) != "ID")
                or sum(r[0] == fk[0] for r in chaves) != 1):
            raise ValueError(f"{tabela}.{coluna}: Foreign Key incompatível; exige referência simples a {pai}.id.")
    if dados:
        nulos = '1' if tabela in PAIS else f'filha."{coluna}" IS NOT NULL'
        orfaos = cursor.execute(f'''SELECT COUNT(*) FROM main."{tabela}" AS filha
            WHERE ({nulos}) AND NOT EXISTS (SELECT 1 FROM main."{pai}" AS pai WHERE pai.id=filha."{coluna}")''').fetchone()[0]
        if orfaos:
            raise ValueError(f"{tabela}.{coluna} -> {pai}.id: referência nula obrigatória ou sem pai ({orfaos} registros).")


def validar_tabela_publicacao(cursor, tabela, *, permitir_legado=False, dados=True):
    """O chamador classifica expressões antes de permitir consultas aos dados."""
    if tabela not in CONTRATOS:
        raise ValueError(f"Tabela sem contrato mínimo conhecido: {tabela}.")
    try:
        _tabela_comum(cursor, tabela)
        _politicas_conflito(cursor, tabela)
        perfis = _linhas(cursor, "PRAGMA main.table_list", ["schema", "name", "type", "ncol", "wr", "strict"])
        if any(any(not isinstance(v, str) for v in r[:3]) for r in perfis):
            raise ValueError(f"{tabela}: metadados do perfil SQLite desconhecidos.")
        perfil = [r for r in perfis if r[0] == "main" and identificador_sqlite(r[1]) == identificador_sqlite(tabela)]
        if len(perfil) != 1 or perfil[0][2] != "table" or type(perfil[0][5]) is not int or perfil[0][5] not in {0, 1}:
            raise ValueError(f"{tabela}: perfil de tabela comum/STRICT não reconhecido.")
        estrito = perfil[0][5] == 1
        linhas = _linhas(cursor, 'SELECT * FROM pragma_table_xinfo(?, \'main\')',
                         ["cid", "name", "type", "notnull", "dflt_value", "pk", "hidden"], (tabela,))
        if any(not isinstance(r[1], str) or not isinstance(r[2], str) or type(r[3]) is not int
               or r[3] not in {0, 1} or type(r[5]) is not int or type(r[6]) is not int or r[6] != 0 for r in linhas):
            raise ValueError(f"{tabela}: metadados de colunas desconhecidos.")
        colunas = {identificador_sqlite(r[1]): r for r in linhas}
        indices = _linhas(cursor, 'SELECT * FROM pragma_index_list(?, \'main\')',
                         ["seq", "name", "unique", "origin", "partial"], (tabela,))
        if any(not isinstance(r[1], str) or r[2] not in {0, 1} or r[4] not in {0, 1} or r[3] not in {"c", "u", "pk"} for r in indices):
            raise ValueError(f"{tabela}: metadados dos índices desconhecidos.")
        for nome, regra in CONTRATOS[tabela].items():
            coluna = colunas.get(identificador_sqlite(nome))
            if coluna is None:
                if permitir_legado and tabela == "desempenho_publicacao" and nome in METRICAS_LEGADAS:
                    continue
                raise ValueError(f"{tabela}.{nome}: coluna obrigatória ausente.")
            afinidade = afinidade_sqlite(coluna[2], estrito=estrito)
            # INTEGER e NUMERIC têm a mesma coerção em INSERT/comparações; o
            # único desvio nativo é CAST, não usado nestas relações. IDs PK
            # ainda exigem o tipo INTEGER exato, e typeof exige células inteiras.
            aceitas = {"REAL", "INTEGER", "NUMERIC"} if regra == "NUMERO" else {"TEXT", "NUMERIC"} if regra == "DATA" else {"INTEGER", "NUMERIC"} if regra == "INTEGER" else {regra}
            if afinidade not in aceitas:
                raise ValueError(f"{tabela}.{nome}: exige afinidade {regra}; tipo declarado {coluna[2]!r} tem afinidade {afinidade}.")
            if nome in OBRIGATORIAS.get(tabela, ()) and coluna[3] != 1:
                raise ValueError(f"{tabela}.{nome}: NOT NULL obrigatório ausente.")
            if nome in NULAVEIS.get(tabela, ()) and coluna[3]:
                raise ValueError(f"{tabela}.{nome}: deve permitir SQL NULL nas operações legítimas dos consumidores.")
            padrao = DEFAULTS.get(tabela, {}).get(nome)
            if padrao is not None and _default(coluna[4]) != padrao:
                raise ValueError(f"{tabela}.{nome}: exige DEFAULT {padrao}; encontrado {coluna[4]!r}.")
            # Inteiros e identificadores opacos usam comparação exata. A fila
            # mantém as collations comerciais já validadas para item/data.
            if nome in EXATAS:
                _collation(cursor, tabela, nome)
            if dados and nome != "id":
                tipos = ("integer", "real") if regra == "NUMERO" else ("text",) if regra in {"TEXT", "DATA"} else ("integer",)
                permitidos = ','.join("'" + t + "'" for t in tipos)
                requer_valor = coluna[3] or nome in OBRIGATORIAS.get(tabela, ()) or (tabela == "controle_publicacao" and nome == "estado") or (tabela == "fila_publicacao" and nome in {"item_id", "data_operacional"})
                invalidos = cursor.execute(f'''SELECT COUNT(*) FROM main."{tabela}" NOT INDEXED
                    WHERE ("{nome}" IS NULL AND {int(bool(requer_valor))})
                       OR ("{nome}" IS NOT NULL AND typeof("{nome}") NOT IN ({permitidos}))''').fetchone()[0]
                if invalidos:
                    raise ValueError(f"{tabela}.{nome}: {invalidos} valor(es) com tipo armazenado incompatível; exige {regra}, sem normalização automática.")
        _id_gerado(cursor, tabela, colunas, indices)
        _referencias_declaradas(cursor, tabela, dados)
        if tabela != "fila_publicacao":
            _unicidade(cursor, tabela, indices)
        conhecidos = {identificador_sqlite(n) for n in CONTRATOS[tabela]}
        for nome, coluna in colunas.items():
            if nome not in conhecidos and coluna[3] and (coluna[4] is None or _default(coluna[4]) == "NULL"):
                raise ValueError(f"{tabela}.{coluna[1]}: coluna adicional NOT NULL sem DEFAULT impede INSERT dos consumidores.")
    except sqlite3.DatabaseError as erro:
        raise ValueError(f"{tabela}: não foi possível verificar o contrato mínimo SQLite: {erro}") from erro


def validar_contratos_publicacao(cursor, *, permitir_legado=False, tabelas=None, dados=True):
    existentes = _linhas(cursor, "SELECT name FROM main.sqlite_master", ["name"])
    if any(not isinstance(r[0], str) for r in existentes):
        raise ValueError("Metadados dos nomes de objetos SQLite não reconhecidos.")
    nomes = {identificador_sqlite(r[0]) for r in existentes}
    for tabela in (CONTRATOS if tabelas is None else tabelas):
        if identificador_sqlite(tabela) in nomes:
            validar_tabela_publicacao(cursor, tabela, permitir_legado=permitir_legado, dados=dados)


def exigir_contratos_existentes(caminho, tabelas, *, permitir_legado=False):
    """Pré-condição dos consumidores; não cria banco, tabelas ou colunas."""
    caminho = exigir_banco_existente(caminho)
    with closing(sqlite3.connect(caminho.as_uri() + "?mode=ro", uri=True)) as conexao:
        with snapshot_validacao(conexao):
            try:
                validar_expressoes_esquema(conexao.cursor())
                validar_contratos_publicacao(conexao.cursor(), tabelas=tabelas, permitir_legado=permitir_legado)
            except ValueError as erro:
                raise RuntimeError(f"Contrato mínimo SQLite incompatível: {erro}") from erro

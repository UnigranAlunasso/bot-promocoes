"""Contratos dos triggers de publicação; diagnóstico estritamente de leitura.

O analisador reconhece uma gramática pequena de guardas sem efeitos colaterais,
não SQL arbitrário. Compara a estrutura inteira, nunca fragmentos de texto.
Definições fora dessa gramática exigem revisão manual, sem tentar executá-las.
"""

import re
import sqlite3

from esquema_fila import identificador_sqlite


_CONDICAO_FILA = """
    NEW.item_id IS NULL OR TRIM(NEW.item_id) = ''
    OR NEW.data_operacional IS NULL OR TRIM(NEW.data_operacional) = ''
"""
_CONDICAO_CONTROLE = """
    NEW.estado IN ('reservada', 'enviando') AND (
        NEW.token_hash IS NULL OR NEW.confirmacao_hash IS NULL
        OR TRIM(NEW.confirmacao_hash) = '')
"""

TRIGGERS_PUBLICACAO = {
    f"trg_fila_item_data_obrigatorios_{sufixo}": f"""
        CREATE TRIGGER IF NOT EXISTS trg_fila_item_data_obrigatorios_{sufixo}
        BEFORE {evento} ON fila_publicacao WHEN {_CONDICAO_FILA}
        BEGIN
            SELECT RAISE(ABORT, 'item_id e data_operacional são obrigatórios');
        END
    """
    for sufixo, evento in (
        ("insert", "INSERT"), ("update", "UPDATE OF item_id, data_operacional"))
}
TRIGGERS_PUBLICACAO.update({
    f"trg_controle_token_obrigatorio_{sufixo}": f"""
        CREATE TRIGGER IF NOT EXISTS trg_controle_token_obrigatorio_{sufixo}
        BEFORE {evento} ON controle_publicacao WHEN {_CONDICAO_CONTROLE}
        BEGIN
            SELECT RAISE(ABORT, 'token e confirmação são obrigatórios para reserva ativa');
        END
    """
    for sufixo, evento in (
        ("insert", "INSERT"), ("update", "UPDATE OF estado, token_hash, confirmacao_hash"))
})

_TOKEN = re.compile(
    # Separadores do SQLite, não \s do Python (que também inclui Unicode).
    # Comentários -- terminam em LF; CR isolado continua dentro do comentário.
    r"[ \t\r\n\f]+|--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\""
    r"|`(?:[^`]|``)*`|\[[^\]]*\]|[A-Za-z_][A-Za-z_0-9$]*|==|[(),.;=]",
    re.DOTALL,
)


def _tokens(sql):
    if not isinstance(sql, str) or not sql or '\x00' in sql or len(sql) > 32768:
        raise ValueError("SQL ausente, inválido ou fora dos limites de análise.")
    tokens, posicao = [], 0
    for trecho in _TOKEN.finditer(sql):
        if trecho.start() != posicao:
            raise ValueError("SQL contém sintaxe não reconhecida.")
        posicao = trecho.end()
        valor = trecho.group()
        if valor.isspace() or valor.startswith(("--", "/*")):
            continue
        if valor[0] == "'":
            token = ("texto", valor[1:-1].replace("''", "'"))
        elif valor[0] in ('"', '`', '['):
            nome = valor[1:-1]
            if valor[0] != '[':
                nome = nome.replace(valor[0] * 2, valor[0])
            token = ("identificador", identificador_sqlite(nome))
        elif valor[0].isalpha() or valor[0] == '_':
            token = ("palavra", identificador_sqlite(valor))
        else:
            token = ("simbolo", valor)
        tokens.append(token)
    if posicao != len(sql):
        raise ValueError("SQL contém sintaxe não reconhecida.")
    return tokens


def _logica(operador, esquerda, direita):
    # AND/OR são associativos, comutativos e idempotentes também com SQL NULL.
    # Os operandos aceitos são somente NEW, TRIM e constantes, sem efeitos.
    termos = []
    for termo in (esquerda, direita):
        termos.extend(termo[1] if termo[0] == operador else (termo,))
    return operador, tuple(sorted(set(termos), key=repr))


class _Analisador:
    def __init__(self, sql):
        self.tokens = _tokens(sql)
        self.posicao = 0

    def aceitar(self, valor):
        tipo = "palavra" if valor[0].isalpha() else "simbolo"
        if self.posicao < len(self.tokens) and self.tokens[self.posicao] == (tipo, valor):
            self.posicao += 1
            return True
        return False

    def exigir(self, valor):
        if not self.aceitar(valor):
            raise ValueError(f"Esperado {valor}; definição não reconhecida.")

    def nome(self):
        if self.posicao >= len(self.tokens) or self.tokens[self.posicao][0] not in {"palavra", "identificador"}:
            raise ValueError("Identificador SQL não reconhecido.")
        nome = self.tokens[self.posicao][1]
        self.posicao += 1
        return nome

    def objeto_main(self):
        nome = self.nome()
        if self.aceitar('.'):
            if nome != "MAIN":
                raise ValueError("Objeto fora do esquema main.")
            nome = self.nome()
        return nome

    def texto(self):
        if self.posicao >= len(self.tokens) or self.tokens[self.posicao][0] != "texto":
            raise ValueError("Constante de texto não reconhecida.")
        texto = self.tokens[self.posicao][1]
        self.posicao += 1
        return texto

    def expressao(self, precedencia=0):
        if self.aceitar('('):
            esquerda = self.expressao()
            self.exigir(')')
        elif self.posicao < len(self.tokens) and self.tokens[self.posicao][0] == "texto":
            esquerda = ("texto", self.texto())
        else:
            nome = self.nome()
            if nome == "NEW":
                self.exigir('.')
                esquerda = ("coluna", self.nome())
            elif nome == "TRIM":
                self.exigir('(')
                esquerda = ("trim", self.expressao())
                self.exigir(')')
            else:
                raise ValueError("Somente referências NEW e TRIM são reconhecidas na condição.")
        while self.posicao < len(self.tokens):
            tipo, operador = self.tokens[self.posicao]
            niveis = {"OR": 1, "AND": 2, "IS": 3, "ISNULL": 3, "NOTNULL": 3, "IN": 3, "=": 3, "==": 3}
            nivel = niveis.get(operador, -1) if tipo in {"palavra", "simbolo"} else -1
            if nivel < precedencia or nivel < 0:
                break
            self.posicao += 1
            if operador in {"IS", "ISNULL", "NOTNULL"}:
                negado = operador == "NOTNULL"
                if operador == "IS":
                    negado = self.aceitar("NOT")
                    self.exigir("NULL")
                esquerda = ("nao_nulo" if negado else "nulo", esquerda)
            elif operador == "IN":
                self.exigir('(')
                valores = [self.texto()]
                while self.aceitar(','):
                    valores.append(self.texto())
                self.exigir(')')
                esquerda = ("in", esquerda, tuple(sorted(set(valores))))
            else:
                direita = self.expressao(nivel + 1)
                if operador in {"AND", "OR"}:
                    esquerda = _logica(operador, esquerda, direita)
                else:
                    esquerda = ("igual", tuple(sorted((esquerda, direita), key=repr)))
        return esquerda

    def contrato(self):
        self.exigir("CREATE")
        self.exigir("TRIGGER")
        if self.aceitar("IF"):
            self.exigir("NOT")
            self.exigir("EXISTS")
        nome = self.objeto_main()
        momento = "AFTER" if self.aceitar("AFTER") else "BEFORE"
        if momento == "BEFORE":
            self.aceitar("BEFORE")  # BEFORE é também o padrão do SQLite.
        evento = self.nome()
        if evento not in {"INSERT", "UPDATE", "DELETE"}:
            raise ValueError("Evento não reconhecido.")
        colunas = []
        if evento == "UPDATE" and self.aceitar("OF"):
            colunas.append(self.nome())
            while self.aceitar(','):
                colunas.append(self.nome())
        self.exigir("ON")
        tabela = self.objeto_main()
        if self.aceitar("FOR"):
            self.exigir("EACH")
            self.exigir("ROW")
        self.exigir("WHEN")
        condicao = self.expressao()
        self.exigir("BEGIN")
        self.exigir("SELECT")
        self.exigir("RAISE")
        self.exigir('(')
        self.exigir("ABORT")
        self.exigir(',')
        mensagem = self.texto()
        self.exigir(')')
        self.exigir(';')
        self.exigir("END")
        self.aceitar(';')
        if self.posicao != len(self.tokens):
            raise ValueError("Ações adicionais ou SQL não reconhecido após o corpo do trigger.")
        return nome, tabela, momento, evento, tuple(sorted(set(colunas))), condicao, ("RAISE", "ABORT", mensagem)


def _conferir_colunas(resultado, esperadas):
    descricao = resultado.description
    if (not isinstance(descricao, (tuple, list)) or len(descricao) != len(esperadas)
            or any(not isinstance(c, (tuple, list)) or not c for c in descricao)
            or [c[0] for c in descricao] != esperadas):
        raise ValueError("Metadados de triggers ou de suas dependências não reconhecidos.")


TABELAS_ESCRITAS_PUBLICACAO = (
    "controle_publicacao", "fila_publicacao", "publicacoes_enviadas",
    "auditoria_publicacao", "auditoria_teste_tecnico", "desempenho_publicacao",
)


def _tabelas_alcancadas_por_escritas(cursor, tabelas_gravadas):
    """Inclui cascatas possíveis, sem validar ou alterar o contrato das FKs.

    O INSERT do backfill pode provocar DELETE por uma constraint legada com
    política REPLACE. SET NULL/DEFAULT e CASCADE podem então gravar em filhas.
    A análise é conservadora e transitiva para DELETE e UPDATE.
    """
    resultado = cursor.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")
    _conferir_colunas(resultado, ["name"])
    tabelas = resultado.fetchall()
    if any(len(r) != 1 or not isinstance(r[0], str) or not r[0] for r in tabelas):
        raise ValueError("Metadados de tabelas não reconhecidos ao analisar triggers indiretos.")
    dependentes = {}
    politicas = {"NO ACTION", "RESTRICT", "CASCADE", "SET NULL", "SET DEFAULT"}
    for (tabela,) in tabelas:
        # A função tabular falha se o PRAGMA estiver indisponível, em vez de
        # confundir uma resposta vazia desconhecida com ausência de FKs.
        resultado = cursor.execute(
            'SELECT "table", on_update, on_delete FROM pragma_foreign_key_list(?, \'main\')', (tabela,))
        _conferir_colunas(resultado, ["table", "on_update", "on_delete"])
        for fk in resultado.fetchall():
            if len(fk) != 3 or any(not isinstance(v, str) or not v for v in fk):
                raise ValueError("Metadados de FKs não reconhecidos ao analisar triggers indiretos.")
            pai, atualizacao, exclusao = map(identificador_sqlite, fk)
            if atualizacao not in politicas or exclusao not in politicas:
                raise ValueError("Política de FK não reconhecida ao analisar triggers indiretos.")
            if {atualizacao, exclusao} & {"CASCADE", "SET NULL", "SET DEFAULT"}:
                dependentes.setdefault(pai, set()).add(identificador_sqlite(tabela))
    alcancadas, pendentes = set(), [identificador_sqlite(t) for t in tabelas_gravadas]
    while pendentes:
        tabela = pendentes.pop()
        if tabela not in alcancadas:
            alcancadas.add(tabela)
            pendentes.extend(dependentes.get(tabela, ()))
    return alcancadas


def validar_triggers_publicacao(cursor, *, exigir_todos=False, tabelas_gravadas=("controle_publicacao",)):
    """Aceita ausência legada; nunca executa o SQL encontrado no catálogo.

    Por padrão o DML da migração é em controle_publicacao. Consumidores informam
    seu conjunto de escritas; também considera as tabelas alcançadas
    por ações de FKs. Triggers adicionais nessas tabelas só são aceitos se forem
    outra instância comprovada de uma guarda canônica. Nomes canônicos são
    conferidos globalmente, mesmo associados à tabela errada. Triggers TEMP
    são rejeitados em cada chamada, inclusive nas revalidações antes do backfill.
    """
    esperados = {identificador_sqlite(nome): _Analisador(sql).contrato()
                 for nome, sql in TRIGGERS_PUBLICACAO.items()}
    presentes = set()
    if (not isinstance(tabelas_gravadas, (tuple, list, set, frozenset)) or not tabelas_gravadas
            or any(not isinstance(t, str) or not t for t in tabelas_gravadas)):
        raise ValueError("Conjunto de tabelas gravadas não reconhecido ao validar triggers.")
    try:
        resultado = cursor.execute("SELECT name, tbl_name, sql FROM main.sqlite_master WHERE type = 'trigger'")
        _conferir_colunas(resultado, ["name", "tbl_name", "sql"])
        linhas = resultado.fetchall()
        for linha in linhas:
            if len(linha) != 3 or any(not isinstance(v, str) or not v for v in linha):
                raise ValueError("Metadados de triggers inválidos.")
        resultado = cursor.execute("SELECT name FROM temp.sqlite_master WHERE type = 'trigger'")
        _conferir_colunas(resultado, ["name"])
        temporarios = resultado.fetchall()
        if any(len(r) != 1 or not isinstance(r[0], str) or not r[0] for r in temporarios):
            raise ValueError("Metadados de triggers TEMP inválidos.")
        if temporarios:
            raise ValueError("Triggers TEMP não permitidos: " + ", ".join(r[0] for r in temporarios))
        adicionais = any(identificador_sqlite(linha[0]) not in esperados for linha in linhas)
        alcancadas = _tabelas_alcancadas_por_escritas(cursor, tabelas_gravadas) if adicionais else set()
        for nome, tabela, sql in linhas:
            chave = identificador_sqlite(nome)
            if chave not in esperados and identificador_sqlite(tabela) not in alcancadas:
                continue
            try:
                contrato = _Analisador(sql).contrato()
                if contrato[0] != chave or contrato[1] != identificador_sqlite(tabela):
                    raise ValueError("SQL diverge do nome ou da tabela registrados no catálogo.")
                if chave in esperados:
                    if chave in presentes or contrato != esperados[chave]:
                        raise ValueError("Tabela, evento, condição ou ações diferem do contrato canônico.")
                    presentes.add(chave)
                elif not any(contrato[1:] == esperado[1:] for esperado in esperados.values()):
                    raise ValueError("Trigger adicional pode interferir nas gravações e no preenchimento histórico.")
            except (ValueError, RecursionError) as erro:
                raise ValueError(f"Trigger incompatível {nome!r} em {tabela}: {erro} "
                                 "Equivalência não demonstrada; revisão manual necessária.") from erro
    except sqlite3.DatabaseError as erro:
        raise ValueError(f"Não foi possível consultar os metadados dos triggers: {erro}") from erro
    ausentes = sorted(set(esperados) - presentes)
    if exigir_todos and ausentes:
        raise ValueError("Triggers canônicos ausentes: " + ", ".join(ausentes))
    return ausentes

"""Contrato reconhecido dos CHECKs do controle, sem executar SQL do catálogo.

Reconhece expressões completas e identidades booleanas restritas. Não é um
interpretador de SQL: funções, coerções e condições fora do contrato bloqueiam
para revisão manual. Tipos de chaves, defaults e FKs não são validados aqui.
"""

import re
import sqlite3

from esquema_fila import identificador_sqlite


_ESTADOS = "estado IN ('reservada','enviando','confirmada','incerta','cancelada_sem_envio')"
_TOKENS = """(estado IN ('reservada','enviando')
    AND token_hash IS NOT NULL AND confirmacao_hash IS NOT NULL)
    OR (estado IN ('confirmada','incerta','cancelada_sem_envio') AND token_hash IS NULL)"""
_TOKEN = re.compile(
    r"[ \t\r\n\f]+|--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\""
    r"|`(?:[^`]|``)*`|\[[^\]]*\]|[A-Za-z_\u0080-\U0010ffff][A-Za-z_0-9$\u0080-\U0010ffff]*"
    r"|[0-9]+(?:\.[0-9]+)?|<>|!=|==|.", re.DOTALL,
)


def _tokens(sql):
    if not isinstance(sql, str) or not sql or '\x00' in sql or len(sql) > 131072:
        raise ValueError("SQL do contrato CHECK ausente, inválido ou fora dos limites de análise.")
    saida = []
    for trecho in _TOKEN.finditer(sql):
        valor = trecho.group()
        if valor.startswith(("--", "/*")) or valor[0] in " \t\r\n\f":
            continue
        if valor == '/' and sql.startswith('/*', trecho.start()):
            raise ValueError("Comentário SQL não terminado no contrato CHECK.")
        if valor[0] == "'" and len(valor) > 1:
            saida.append(("texto", valor[1:-1].replace("''", "'")))
        elif valor[0] in ('"', '`', '[') and len(valor) > 1:
            nome = valor[1:-1]
            if valor[0] != '[':
                nome = nome.replace(valor[0] * 2, valor[0])
            saida.append(("nome", identificador_sqlite(nome)))
        elif valor[0] in "'\"`[":
            raise ValueError("Aspas SQL não terminadas no contrato CHECK.")
        elif valor[0].isdigit():
            saida.append(("numero", valor))
        elif (valor[0].isascii() and (valor[0].isalpha() or valor[0] == '_')) or ord(valor[0]) >= 128:
            saida.append(("palavra", identificador_sqlite(valor)))
        else:
            saida.append(("simbolo", valor))
    return saida


def _negar(expressao):
    operador = expressao[0]
    if operador == "constante":
        return "constante", not expressao[1]
    if operador == "nulo":
        return "nulo", expressao[1], not expressao[2]
    if operador == "not":
        return expressao[1]
    if operador in {"AND", "OR"}:
        return _juntar("OR" if operador == "AND" else "AND", [_negar(t) for t in expressao[1]])
    return "not", expressao


def _juntar(operador, termos):
    planos = []
    for termo in termos:
        if termo[0] not in {"in", "nulo", "not", "constante", "AND", "OR"}:
            raise ValueError("Operando lógico não reconhecido no CHECK.")
        planos.extend(termo[1] if termo[0] == operador else (termo,))
    dominante = operador == "OR"
    if ("constante", dominante) in planos:
        return "constante", dominante
    planos = [t for t in planos if t != ("constante", not dominante)]
    # Igualdades/IN da mesma coluna podem ser unidos por OR, inclusive com NULL:
    # x IN (a) OR x IN (b) equivale a x IN (a,b).
    if operador == "OR":
        grupos = {}
        for termo in planos:
            if termo[0] == "in":
                grupos.setdefault(termo[1], set()).update(termo[2])
        planos = [t for t in planos if t[0] != "in"]
        planos.extend(("in", nome, tuple(sorted(valores))) for nome, valores in grupos.items())
    planos = sorted(set(planos), key=repr)
    if not planos:
        return "constante", not dominante
    return planos[0] if len(planos) == 1 else (operador, tuple(planos))


class _Analisador:
    def __init__(self, tokens):
        self.tokens, self.posicao = tokens, 0

    def aceitar(self, valor):
        tipo = "palavra" if valor[0].isalpha() else "simbolo"
        if self.posicao < len(self.tokens) and self.tokens[self.posicao] == (tipo, valor):
            self.posicao += 1
            return True
        return False

    def exigir(self, valor):
        if not self.aceitar(valor):
            raise ValueError(f"Sintaxe CHECK não reconhecida: esperado {valor}.")

    def nome(self):
        if self.posicao >= len(self.tokens) or self.tokens[self.posicao][0] not in {"palavra", "nome"}:
            raise ValueError("Identificador do contrato CHECK não reconhecido.")
        nome = self.tokens[self.posicao][1]
        self.posicao += 1
        return nome

    def literal(self):
        if self.posicao >= len(self.tokens) or self.tokens[self.posicao][0] != "texto":
            raise ValueError("CHECK exige constantes de texto reconhecidas.")
        valor = self.tokens[self.posicao][1]
        self.posicao += 1
        return valor

    def expressao(self, nivel=0):
        if self.aceitar('('):
            esquerda = self.expressao()
            self.exigir(')')
        elif self.aceitar("NOT"):
            esquerda = _negar(self.expressao(3))
        elif self.posicao < len(self.tokens) and self.tokens[self.posicao] in {("numero", "0"), ("numero", "1")}:
            esquerda = ("constante", self.tokens[self.posicao][1] == "1")
            self.posicao += 1
        else:
            nome = self.nome()
            if nome not in {"ESTADO", "TOKEN_HASH", "CONFIRMACAO_HASH"}:
                raise ValueError(f"Coluna ou função {nome!r} desconhecida no contrato CHECK.")
            esquerda = "coluna", nome
        while self.posicao < len(self.tokens):
            tipo, operador = self.tokens[self.posicao]
            precedencia = {"OR": 1, "AND": 2, "IS": 3, "ISNULL": 3, "NOTNULL": 3,
                           "IN": 3, "=": 3, "==": 3, "<>": 3, "!=": 3}.get(operador, -1)
            if tipo not in {"palavra", "simbolo"} or precedencia < nivel or precedencia < 0:
                break
            self.posicao += 1
            if operador in {"AND", "OR"}:
                esquerda = _juntar(operador, [esquerda, self.expressao(precedencia + 1)])
                continue
            if esquerda[0] != "coluna":
                raise ValueError("Comparação CHECK não reconhecida.")
            coluna = esquerda[1]
            if operador in {"IS", "ISNULL", "NOTNULL"}:
                negado = operador == "NOTNULL"
                if operador == "IS":
                    negado = self.aceitar("NOT")
                    self.exigir("NULL")
                esquerda = "nulo", coluna, negado
            elif coluna != "ESTADO":
                raise ValueError("Somente a nulidade dos hashes é reconhecida nos CHECKs.")
            else:
                valores = []
                if operador == "IN":
                    self.exigir('(')
                    valores.append(self.literal())
                    while self.aceitar(','):
                        valores.append(self.literal())
                    self.exigir(')')
                else:
                    valores.append(self.literal())
                esquerda = "in", coluna, tuple(sorted(set(valores)))
                if operador in {"<>", "!="}:
                    esquerda = _negar(esquerda)
        return esquerda


def _expressao(tokens):
    # COLLATE é postfixo e pode aparecer também dentro de parênteses. Só
    # removemos o modificador comprovadamente neutro no perfil BINARY exigido.
    sem_collate, posicao = [], 0
    while posicao < len(tokens):
        if tokens[posicao] == ("palavra", "COLLATE"):
            nome = tokens[posicao + 1] if posicao + 1 < len(tokens) else None
            if (nome is None or nome[0] not in {"nome", "palavra", "texto"}
                    or identificador_sqlite(nome[1]) != "BINARY"):
                raise ValueError(f"Collation explícita do CHECK incompatível ou desconhecida: {nome!r}; exige BINARY.")
            posicao += 2
        else:
            sem_collate.append(tokens[posicao])
            posicao += 1
    tokens = sem_collate
    analisador = _Analisador(tokens)
    expressao = analisador.expressao()
    if analisador.posicao != len(tokens) or expressao[0] == "coluna":
        raise ValueError("Expressão CHECK desconhecida ou não reconhecida integralmente.")
    return expressao


def _extrair_checks(sql, tabela="controle_publicacao"):
    analisador = _Analisador(_tokens(sql))
    analisador.exigir("CREATE")
    analisador.exigir("TABLE")
    if analisador.aceitar("IF"):
        analisador.exigir("NOT")
        analisador.exigir("EXISTS")
    nome = analisador.nome()
    if analisador.aceitar('.'):
        if nome != "MAIN":
            raise ValueError("Contrato CHECK fora do esquema main.")
        nome = analisador.nome()
    if nome != identificador_sqlite(tabela):
        raise ValueError(f"SQL do catálogo diverge de {tabela}.")
    analisador.exigir('(')
    nivel, checks = 1, []
    while analisador.posicao < len(analisador.tokens) and nivel:
        token = analisador.tokens[analisador.posicao]
        analisador.posicao += 1
        if nivel == 1 and token == ("palavra", "CHECK"):
            analisador.exigir('(')
            inicio, parenteses = analisador.posicao, 1
            while analisador.posicao < len(analisador.tokens) and parenteses:
                atual = analisador.tokens[analisador.posicao]
                analisador.posicao += 1
                parenteses += (atual == ("simbolo", '(')) - (atual == ("simbolo", ')'))
            if parenteses:
                raise ValueError("Parênteses CHECK não terminados.")
            checks.append(analisador.tokens[inicio:analisador.posicao - 1])
        else:
            nivel += (token == ("simbolo", '(')) - (token == ("simbolo", ')'))
    if nivel:
        raise ValueError("Definição de controle_publicacao não reconhecida integralmente.")
    # Opções de tabela são preservadas. Não interpretamos outros contratos.
    opcoes = analisador.tokens[analisador.posicao:]
    if any(t not in {("palavra", "STRICT"), ("palavra", "WITHOUT"), ("palavra", "ROWID"),
                     ("simbolo", ','), ("simbolo", ';')} for t in opcoes):
        raise ValueError("Opções de tabela não reconhecidas no contrato CHECK.")
    return checks


def _validar_collation_estado(cursor):
    # PRAGMAs de coluna não informam collation. Compila uma comparação da
    # coluna normal sem consultar registros nem executar SQL do catálogo.
    versao = cursor.execute("PRAGMA main.schema_version").fetchone()
    if not versao or len(versao) != 1 or type(versao[0]) is not int:
        raise ValueError("Metadados da versão do esquema não reconhecidos ao validar a collation de estado.")
    # EXPLAIN em cache pode exibir opcodes antigos sem executar VerifyCookie.
    # O cookie no texto força recompilação quando outra conexão altera o esquema.
    plano = cursor.execute(
        f'EXPLAIN SELECT "estado" = ? FROM main."controle_publicacao" NOT INDEXED /* schema_version={versao[0]} */', (None,),
    ).fetchall()
    if any(len(r) < 6 for r in plano):
        raise ValueError("Metadados da collation de controle_publicacao.estado inválidos.")
    comparacoes = [r[5] for r in plano if r[1] == "Eq"]
    metadado = comparacoes[0] if len(comparacoes) == 1 else None
    if not isinstance(metadado, str) or not re.fullmatch(r"BINARY-(8|16LE|16BE)", metadado, re.I | re.ASCII):
        raise ValueError(f"Collation de controle_publicacao.estado incompatível ou desconhecida: {metadado!r}; "
                         "exige BINARY para preservar a comparação exata dos estados no Python.")


def validar_checks_controle(cursor):
    """Exige o vínculo canônico e a não nulidade efetiva de estado, sem DML/DDL."""
    try:
        resultado = cursor.execute("PRAGMA main.table_info('controle_publicacao')")
        descricao = resultado.description
        if (not isinstance(descricao, (tuple, list)) or len(descricao) < 6
                or any(not isinstance(c, (tuple, list)) or not c for c in descricao[:6])
                or [c[0] for c in descricao[:6]] != ["cid", "name", "type", "notnull", "dflt_value", "pk"]):
            raise ValueError("Metadados CHECK de controle_publicacao não reconhecidos.")
        linhas = resultado.fetchall()
        if any(len(r) < 6 or not isinstance(r[1], str) for r in linhas):
            raise ValueError("Metadados CHECK de controle_publicacao inválidos.")
        estados = [r for r in linhas if identificador_sqlite(r[1]) == "ESTADO"]
        if len(estados) != 1 or type(estados[0][3]) is not int or estados[0][3] not in {0, 1}:
            raise ValueError("Metadados CHECK de controle_publicacao.estado não reconhecidos.")
        for nome in ("TOKEN_HASH", "CONFIRMACAO_HASH"):
            hashes = [r for r in linhas if identificador_sqlite(r[1]) == nome]
            if len(hashes) != 1 or type(hashes[0][3]) is not int or hashes[0][3] not in {0, 1}:
                raise ValueError(f"Metadados CHECK de controle_publicacao.{nome.lower()} não reconhecidos.")
            if hashes[0][3]:
                raise ValueError(f"controle_publicacao.{nome.lower()} deve permitir SQL NULL nas operações legítimas do contrato CHECK.")
        resultado = cursor.execute("""
            SELECT sql FROM main.sqlite_master
            WHERE type = 'table' AND name = 'controle_publicacao' COLLATE NOCASE
        """)
        if (not isinstance(resultado.description, (tuple, list)) or len(resultado.description) != 1
                or not resultado.description[0] or resultado.description[0][0] != "sql"):
            raise ValueError("Metadados SQL dos CHECKs de controle_publicacao não reconhecidos.")
        definicoes = resultado.fetchall()
        if len(definicoes) != 1 or len(definicoes[0]) != 1:
            raise ValueError("Definição CHECK de controle_publicacao não reconhecida.")
        checks = _extrair_checks(definicoes[0][0])
        enum = _expressao(_tokens(_ESTADOS))
        vinculo = _expressao(_tokens(_TOKENS))
        nao_nulo = ("nulo", "ESTADO", True)
        termos = set()
        for numero, tokens in enumerate(checks, 1):
            try:
                expressao = _expressao(tokens)
                if expressao == ("constante", True):
                    raise ValueError("CHECK tautológico ou sem efeito.")
                if expressao == ("constante", False):
                    raise ValueError("CHECK sempre falso impede operações legítimas.")
                partes = expressao[1] if expressao[0] == "AND" else (expressao,)
                if any(p not in {enum, vinculo, nao_nulo} for p in partes):
                    raise ValueError("CHECK desconhecido ou incompatível; pode enfraquecer o contrato ou impedir operações legítimas.")
                termos.update(partes)
            except ValueError as erro:
                trecho = ' '.join(v for _, v in tokens)[:200]
                raise ValueError(f"controle_publicacao CHECK #{numero}: {erro} Expressão: {trecho}. "
                                 "Compatibilidade não demonstrada; revisão manual necessária.") from erro
        if vinculo not in termos:
            raise ValueError("controle_publicacao CHECK de vínculo entre estado, token e confirmação ausente ou incompatível.")
        # O vínculo reconhecido já limita os estados à união dos dois grupos;
        # um CHECK separado com o enum é redundante, mas não obrigatório.
        if estados[0][3] != 1 and nao_nulo not in termos:
            raise ValueError("controle_publicacao.estado deve impedir SQL NULL por NOT NULL ou CHECK(estado IS NOT NULL).")
        _validar_collation_estado(cursor)
    except (sqlite3.DatabaseError, RecursionError) as erro:
        raise ValueError(f"Não foi possível verificar os CHECKs de controle_publicacao: {erro}") from erro

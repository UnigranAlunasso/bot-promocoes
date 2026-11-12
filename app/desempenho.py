import sqlite3
from pathlib import Path

from caracteristicas_copy import analisar_titulo
from caminhos import resolver_caminho_banco
from contratos_sqlite import exigir_contratos_existentes, validar_contratos_publicacao
from expressoes_sqlite import validar_expressoes_esquema
from triggers_publicacao import validar_triggers_publicacao
from esquema_fila import identificador_sqlite


CAMINHO_BANCO = resolver_caminho_banco()


def _validar_escrita_desempenho(cursor):
    validar_expressoes_esquema(cursor)
    validar_contratos_publicacao(cursor, tabelas=("desempenho_publicacao",))
    validar_triggers_publicacao(cursor, tabelas_gravadas=("desempenho_publicacao",))


# ============================================================
# GARANTIR COLUNA
# ============================================================

def garantir_coluna(
    cursor,
    nome,
    tipo
):
    cursor.execute("""
        PRAGMA table_info(desempenho_publicacao)
    """)

    colunas = {
        identificador_sqlite(linha[1])
        for linha in cursor.fetchall()
    }

    if identificador_sqlite(nome) not in colunas:
        cursor.execute(
            f"""
            ALTER TABLE desempenho_publicacao
            ADD COLUMN {nome} {tipo}
            """
        )


# ============================================================
# CRIAR / ATUALIZAR TABELA DE DESEMPENHO
# ============================================================

def garantir_tabela_desempenho():
    exigir_contratos_existentes(CAMINHO_BANCO, ("desempenho_publicacao",), permitir_legado=True)
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS desempenho_publicacao (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            fila_id INTEGER NOT NULL,
            canal TEXT NOT NULL,

            categoria TEXT,
            produto TEXT,
            preco REAL,
            opportunity_score REAL,

            titulo TEXT,
            origem_titulo TEXT,

            mensagem_id TEXT,

            publicado_em DATETIME,

            visualizacoes INTEGER DEFAULT 0,
            cliques INTEGER DEFAULT 0,
            vendas INTEGER DEFAULT 0,
            comissao REAL DEFAULT 0,

            atualizado_em DATETIME
                DEFAULT CURRENT_TIMESTAMP,

            UNIQUE (
                fila_id,
                canal
            )
        )
    """)

    # ========================================================
    # CARACTERÍSTICAS DA COPY
    # ========================================================

    garantir_coluna(
        cursor,
        "quantidade_palavras",
        "INTEGER DEFAULT 0"
    )

    garantir_coluna(
        cursor,
        "quantidade_emojis",
        "INTEGER DEFAULT 0"
    )

    garantir_coluna(
        cursor,
        "maiusculas",
        "INTEGER DEFAULT 0"
    )

    garantir_coluna(
        cursor,
        "tem_exclamacao",
        "INTEGER DEFAULT 0"
    )

    garantir_coluna(
        cursor,
        "tem_pergunta",
        "INTEGER DEFAULT 0"
    )

    garantir_coluna(
        cursor,
        "relacionamento",
        "INTEGER DEFAULT 0"
    )

    garantir_coluna(
        cursor,
        "problema_solucao",
        "INTEGER DEFAULT 0"
    )

    garantir_coluna(
        cursor,
        "curiosidade",
        "INTEGER DEFAULT 0"
    )

    conexao.commit()
    conexao.close()


# ============================================================
# PEGAR TÍTULO DA MENSAGEM
# ============================================================

def extrair_titulo(mensagem):
    if not mensagem:
        return None

    for linha in mensagem.splitlines():
        linha = linha.strip()

        if linha:
            return linha.strip("*")

    return None


# ============================================================
# DESCOBRIR ORIGEM DO TÍTULO
# ============================================================

def descobrir_origem_titulo(
    copy_editada_em
):
    if copy_editada_em:
        return "manual"

    return "gemini"


# ============================================================
# REGISTRAR PUBLICAÇÃO
# ============================================================

def registrar_publicacao(
    fila_id,
    canal,
    mensagem_id=None
):
    # A migração operacional cria a tabela. Após o envio externo confirmado,
    # esta rotina nunca deve abrir uma janela de DDL implícito.
    conexao_verificacao = sqlite3.connect(
        Path(CAMINHO_BANCO).resolve().as_uri() + "?mode=ro",
        uri=True,
    )
    try:
        tabela = conexao_verificacao.execute("""
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'desempenho_publicacao' COLLATE NOCASE
        """).fetchone()
    finally:
        conexao_verificacao.close()

    if not tabela:
        return False, "Estrutura de desempenho não migrada."

    try:
        exigir_contratos_existentes(CAMINHO_BANCO, ("desempenho_publicacao",))
    except RuntimeError as erro:
        return False, str(erro)

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    try:
        return _registrar_publicacao_na_conexao(conexao, fila_id, canal, mensagem_id)
    finally:
        # Inclusive falha de leitura/análise após BEGIN: liberar a transação
        # e a trava; métricas nunca deixam uma conexão de escrita pendurada.
        conexao.close()


def _registrar_publicacao_na_conexao(conexao, fila_id, canal, mensagem_id):
    cursor = conexao.cursor()

    try:
        cursor.execute("BEGIN IMMEDIATE")
        _validar_escrita_desempenho(cursor)
    except (ValueError, sqlite3.Error) as erro:
        conexao.rollback()
        return False, f"Contrato de gravação de desempenho incompatível: {erro}"

    cursor.execute("""
        SELECT
            categoria,
            produto,
            preco,
            opportunity_score,
            mensagem_final,
            copy_editada_em
        FROM fila_publicacao
        WHERE id = ?
    """, (
        fila_id,
    ))

    promocao = cursor.fetchone()

    if not promocao:
        return (
            False,
            "Promoção não encontrada."
        )

    (
        categoria,
        produto,
        preco,
        opportunity_score,
        mensagem_final,
        copy_editada_em
    ) = promocao

    titulo = extrair_titulo(
        mensagem_final
    )

    origem_titulo = descobrir_origem_titulo(
        copy_editada_em
    )

    # ========================================================
    # ANALISAR CARACTERÍSTICAS DO TÍTULO
    # ========================================================

    caracteristicas = analisar_titulo(
        titulo
    )

    quantidade_palavras = caracteristicas.get(
        "quantidade_palavras",
        0
    )

    quantidade_emojis = caracteristicas.get(
        "quantidade_emojis",
        0
    )

    maiusculas = int(
        caracteristicas.get(
            "maiusculas",
            False
        )
    )

    tem_exclamacao = int(
        caracteristicas.get(
            "tem_exclamacao",
            False
        )
    )

    tem_pergunta = int(
        caracteristicas.get(
            "tem_pergunta",
            False
        )
    )

    relacionamento = int(
        caracteristicas.get(
            "relacionamento",
            False
        )
    )

    problema_solucao = int(
        caracteristicas.get(
            "problema_solucao",
            False
        )
    )

    curiosidade = int(
        caracteristicas.get(
            "curiosidade",
            False
        )
    )

    try:
        cursor.execute("""
            INSERT INTO desempenho_publicacao (
                fila_id,
                canal,
                categoria,
                produto,
                preco,
                opportunity_score,
                titulo,
                origem_titulo,
                mensagem_id,
                publicado_em,

                quantidade_palavras,
                quantidade_emojis,
                maiusculas,
                tem_exclamacao,
                tem_pergunta,
                relacionamento,
                problema_solucao,
                curiosidade
            )
            VALUES (
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?,
                CURRENT_TIMESTAMP,
                ?, ?, ?, ?, ?, ?, ?, ?
            )
        """, (
            fila_id,
            canal,
            categoria,
            produto,
            preco,
            opportunity_score,
            titulo,
            origem_titulo,
            mensagem_id,

            quantidade_palavras,
            quantidade_emojis,
            maiusculas,
            tem_exclamacao,
            tem_pergunta,
            relacionamento,
            problema_solucao,
            curiosidade
        ))

        conexao.commit()

        return (
            True,
            "Publicação registrada."
        )

    except sqlite3.IntegrityError:
        return (
            False,
            "Essa publicação já está registrada."
        )


# ============================================================
# ATUALIZAR MÉTRICAS
# ============================================================

def atualizar_metricas(
    fila_id,
    canal,
    visualizacoes=None,
    cliques=None,
    vendas=None,
    comissao=None
):
    garantir_tabela_desempenho()

    campos = []
    valores = []

    if visualizacoes is not None:
        campos.append(
            "visualizacoes = ?"
        )

        valores.append(
            visualizacoes
        )

    if cliques is not None:
        campos.append(
            "cliques = ?"
        )

        valores.append(
            cliques
        )

    if vendas is not None:
        campos.append(
            "vendas = ?"
        )

        valores.append(
            vendas
        )

    if comissao is not None:
        campos.append(
            "comissao = ?"
        )

        valores.append(
            comissao
        )

    if not campos:
        return (
            False,
            "Nenhuma métrica informada."
        )

    campos.append(
        "atualizado_em = CURRENT_TIMESTAMP"
    )

    valores.extend([
        fila_id,
        canal
    ])

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    sql = f"""
        UPDATE desempenho_publicacao
        SET {", ".join(campos)}
        WHERE fila_id = ?
          AND canal = ?
    """

    try:
        cursor.execute("BEGIN IMMEDIATE")
        _validar_escrita_desempenho(cursor)
        cursor.execute(sql, valores)
        alterados = cursor.rowcount
        conexao.commit()
    except (ValueError, sqlite3.Error) as erro:
        conexao.rollback()
        return False, f"Contrato de gravação de desempenho incompatível: {erro}"
    finally:
        conexao.close()

    if alterados == 0:
        return (
            False,
            "Registro de desempenho não encontrado."
        )

    return (
        True,
        "Métricas atualizadas."
    )


# ============================================================
# LISTAR DESEMPENHO
# ============================================================

def listar_desempenho():
    garantir_tabela_desempenho()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    # Mantemos este formato para não quebrar
    # atualizar_metricas.py
    cursor.execute("""
        SELECT
            fila_id,
            canal,
            categoria,
            produto,
            preco,
            opportunity_score,
            titulo,
            origem_titulo,
            visualizacoes,
            cliques,
            vendas,
            comissao,
            publicado_em,
            atualizado_em
        FROM desempenho_publicacao
        ORDER BY publicado_em DESC
    """)

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# TESTE
# ============================================================

def executar():
    garantir_tabela_desempenho()

    print(
        "\nBANCO DE DESEMPENHO\n"
    )

    resultados = listar_desempenho()

    if not resultados:
        print(
            "✅ Tabela criada/atualizada com sucesso."
        )

        print(
            "✅ Colunas de características da copy prontas."
        )

        print(
            "ℹ️ Nenhuma publicação real registrada ainda."
        )

        return

    for item in resultados:
        (
            fila_id,
            canal,
            categoria,
            produto,
            preco,
            opportunity_score,
            titulo,
            origem_titulo,
            visualizacoes,
            cliques,
            vendas,
            comissao,
            publicado_em,
            atualizado_em
        ) = item

        print(
            "----------------------------"
        )

        print(
            "Fila ID:",
            fila_id
        )

        print(
            "Canal:",
            canal
        )

        print(
            "Categoria:",
            categoria
        )

        print(
            "Produto:",
            produto
        )

        print(
            "Preço:",
            preco
        )

        print(
            "Opportunity Score:",
            opportunity_score
        )

        print(
            "Título:",
            titulo
        )

        print(
            "Origem do título:",
            origem_titulo
        )

        print(
            "Visualizações:",
            visualizacoes
        )

        print(
            "Cliques:",
            cliques
        )

        print(
            "Vendas:",
            vendas
        )

        print(
            "Comissão:",
            comissao
        )

        print(
            "Publicado em:",
            publicado_em
        )

        print(
            "Atualizado em:",
            atualizado_em
        )


if __name__ == "__main__":
    executar()

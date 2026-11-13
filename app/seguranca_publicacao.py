import hashlib
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import tempfile
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from urllib.parse import (
    urlparse,
)

from dotenv import load_dotenv

from esquema_fila import (
    identificador_sqlite,
    indice_fila_item_data_valido as _indice_fila_item_data_valido,
    validar_contrato_fila,
)

from caminhos import (
    caminho_bloqueios_publicacao,
    exigir_banco_existente,
    resolver_caminho_banco,
    validar_conexao_banco,
)

from triggers_publicacao import TRIGGERS_PUBLICACAO, TABELAS_ESCRITAS_PUBLICACAO, validar_triggers_publicacao
from checks_publicacao import validar_checks_controle
from expressoes_sqlite import snapshot_validacao, validar_expressoes_esquema, verificar_integridade_segura
from contratos_sqlite import validar_contratos_publicacao, validar_tabela_publicacao
from validacao_comercial import validar_fila as validar_fila_comercial
from links_afiliado import (
    link_afiliado_valido as _validar_link_estrutural,
    validar_origin_url_afiliado,
)


# Honrar a barreira também aqui, sem depender da versão do python-dotenv.
# Sem a opção de desativação, o comportamento operacional permanece igual.
if os.environ.get("PYTHON_DOTENV_DISABLED", "").casefold() not in {"1", "true", "t", "yes", "y"}:
    load_dotenv()


CAMINHO_BANCO = resolver_caminho_banco()

# Vínculo adicional da reserva ao contexto aprovado. Não persiste evidências,
# não substitui a confirmação humana e não sobrevive a reinícios: falha fechada.
_CONTEXTOS_COMERCIAIS_APROVADOS = {}
_LOCK_CONTEXTOS_COMERCIAIS = threading.Lock()

SQL_AUDITORIA_TECNICA = """
    CREATE TABLE IF NOT EXISTS auditoria_teste_tecnico (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        canal TEXT NOT NULL,
        destino TEXT NOT NULL,
        acao TEXT NOT NULL,
        hash_mensagem TEXT NOT NULL,
        criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
    )
"""


# ============================================================
# CONFIGURAÇÕES
# ============================================================

def ler_booleano(nome, padrao=False):
    valor = os.getenv(nome)

    if valor is None:
        return padrao

    return valor.strip().lower() in {
        "1",
        "true",
        "sim",
        "yes",
        "on"
    }


def modo_simulacao():
    return ler_booleano(
        "MODO_SIMULACAO",
        True
    )


def publicacao_ativa():
    return ler_booleano(
        "PUBLICACAO_ATIVA",
        False
    )


def ml_telegram_autorizado():
    return ler_booleano(
        "ML_TELEGRAM_AUTORIZADO",
        False
    )


def chat_id_autorizado():
    return os.getenv(
        "TELEGRAM_CHAT_ID_AUTORIZADO",
        ""
    ).strip()


def grupo_whatsapp_autorizado():
    return os.getenv(
        "WHATSAPP_GRUPO_AUTORIZADO",
        "",
    ).strip()


def max_publicacoes_hora():
    valor = os.getenv(
        "MAX_PUBLICACOES_HORA",
        "8"
    )

    try:
        limite = int(valor)

        if limite < 1:
            return 1

        return limite

    except ValueError:
        return 8


def dominios_permitidos():
    valor = os.getenv(
        "DOMINIOS_AFILIADOS_PERMITIDOS",
        "meli.la"
    )

    return {
        dominio.strip().lower()
        for dominio in valor.split(",")
        if dominio.strip()
    }


# ============================================================
# BANCO DE SEGURANÇA
# ============================================================


ESTADOS_CONTROLE_PUBLICACAO = {
    "reservada",
    "enviando",
    "confirmada",
    "incerta",
    "cancelada_sem_envio",
}


def _abrir_conexao_publicacao(caminho_banco=None):
    caminho = exigir_banco_existente(
        CAMINHO_BANCO if caminho_banco is None else caminho_banco
    )

    conexao = sqlite3.connect(
        caminho.as_uri() + "?mode=rw",
        uri=True,
        timeout=10,
    )

    conexao.execute(
        "PRAGMA busy_timeout = 10000"
    )

    # A tabela nova declara sua relação com a fila. A ativação precisa ser
    # feita em cada conexão SQLite para que a proteção tenha efeito.
    conexao.execute(
        "PRAGMA foreign_keys = ON"
    )

    return conexao


def _tabela_existe(cursor, nome):
    cursor.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table'
          AND name = ? COLLATE NOCASE
        LIMIT 1
        """,
        (nome,),
    )

    return cursor.fetchone() is not None


def _tabela_referencial_existe(cursor, nome):
    """Só considera ausência quando o catálogo confirma que não há objeto."""
    resultado = cursor.execute("""
        SELECT type FROM main.sqlite_master WHERE name = ? COLLATE NOCASE
    """, (nome,))
    if not resultado.description or resultado.description[0][0] != "type":
        raise ValueError(f"Metadados do catálogo não reconhecidos para {nome}.")
    objetos = resultado.fetchall()
    if any(len(r) != 1 or not isinstance(r[0], str) for r in objetos):
        raise ValueError(f"Metadados do catálogo não reconhecidos para {nome}.")
    if not objetos:
        return False
    tipos = [r[0] for r in objetos]
    # Triggers têm namespace próprio e podem coexistir com uma tabela homônima.
    if tipos.count("table") != 1 or any(t not in {"table", "trigger"} for t in tipos):
        raise ValueError(f"Objeto incompatível em {nome}: tipo(s) {', '.join(tipos)}; exige tabela comum.")

    resultado = cursor.execute("PRAGMA main.table_list")
    if not resultado.description or [r[0] for r in resultado.description[:3]] != ["schema", "name", "type"]:
        raise ValueError(f"Metadados de table_list não reconhecidos para {nome}.")
    linhas = resultado.fetchall()
    if any(len(r) < 6 or any(not isinstance(v, str) for v in r[:3]) for r in linhas):
        raise ValueError(f"Metadados de table_list não reconhecidos para {nome}.")
    tabelas = [r for r in linhas if r[0] == "main" and identificador_sqlite(r[1]) == identificador_sqlite(nome)]
    if len(tabelas) != 1:
        raise ValueError(f"Metadados de table_list não confirmam a tabela {nome}.")
    if tabelas[0][2] != "table":
        raise ValueError(f"Objeto incompatível em {nome}: tipo {tabelas[0][2]}; exige tabela comum.")
    return True


def diagnosticar_integridade_referencial(cursor):
    """Verifica FKs declaradas e vínculos obrigatórios legados, sem escrever.

    Não cria FKs nem exige vínculos novos para auditoria ou carryover.
    cupom_id já é obrigatório no contrato de cupom_aplicabilidade.
    """
    diagnostico = {"violacoes_foreign_keys": [], "orfaos_por_relacao": {}, "erros": []}
    try:
        violacoes = cursor.execute("PRAGMA main.foreign_key_check").fetchall()
        for tabela, rowid, pai, fk_id in violacoes:
            nome_seguro = tabela.replace('"', '""')
            chaves = sorted(
                (r for r in cursor.execute(f'PRAGMA main.foreign_key_list("{nome_seguro}")')
                 if r[0] == fk_id), key=lambda r: r[1],
            )
            origem = ",".join(r[3] for r in chaves)
            destino = ",".join(r[4] or "<chave primária>" for r in chaves)
            relacao = f"{tabela}.{origem} -> {pai}.{destino}"
            diagnostico["violacoes_foreign_keys"].append({
                "relacao": relacao, "rowid": rowid, "fk_id": fk_id,
            })
            diagnostico["erros"].append(
                f"Foreign Key violada: {relacao} (rowid={rowid}, FK={fk_id})."
            )
    except sqlite3.DatabaseError as erro:
        diagnostico["erros"].append(
            f"Não foi possível verificar as Foreign Keys declaradas: {erro}"
        )

    obrigatorias = (
        ("controle_publicacao", "fila_id", "fila_publicacao", "id"),
        ("desempenho_publicacao", "fila_id", "fila_publicacao", "id"),
        ("publicacoes_enviadas", "fila_id", "fila_publicacao", "id"),
        ("cupom_aplicabilidade", "cupom_id", "cupons", "id"),
    )
    existentes = {}
    for tabela, coluna, pai, chave in obrigatorias:
        relacao = f"{tabela}.{coluna} -> {pai}.{chave}"
        try:
            for nome in (tabela, pai):
                if nome not in existentes:
                    existentes[nome] = _tabela_referencial_existe(cursor, nome)
            if not existentes[tabela]:
                continue
            if not existentes[pai]:
                raise ValueError(f"Tabela pai ausente: {pai}.")
            # Nomes vêm somente da lista fixa acima. Inclui referências NULL:
            # nesses vínculos obrigatórios também não correspondem a um pai.
            orfaos = cursor.execute(f'''
                SELECT COUNT(*) FROM main."{tabela}" AS filha
                WHERE NOT EXISTS (
                    SELECT 1 FROM main."{pai}" AS pai
                    WHERE pai."{chave}" = filha."{coluna}"
                )
            ''').fetchone()[0]
            diagnostico["orfaos_por_relacao"][relacao] = orfaos
            if orfaos:
                diagnostico["erros"].append(
                    f"Referência obrigatória inválida: {relacao}: "
                    f"{orfaos} registro(s) com referência nula ou sem correspondência."
                )
        except (sqlite3.DatabaseError, ValueError) as erro:
            diagnostico["erros"].append(f"Não foi possível verificar a relação {relacao}: {erro}")
    return diagnostico


def _controle_tem_indice_unico(cursor):
    """Verifica a unicidade efetiva, inclusive em tabelas pré-existentes."""

    esperado = ["FILA_ID", "CANAL", "DESTINO"]
    indices = cursor.execute(
        "PRAGMA main.index_list(controle_publicacao)"
    ).fetchall()
    for indice in indices:
        nome_indice = indice[1]
        unico = indice[2]
        if not unico or (len(indice) > 4 and indice[4]):
            continue
        nome_seguro = nome_indice.replace("'", "''")
        colunas = [
            identificador_sqlite(coluna[2]) if isinstance(coluna[2], str) else None
            for coluna in cursor.execute(
                f"PRAGMA main.index_xinfo('{nome_seguro}')"
            )
            if coluna[5] == 1
        ]
        if colunas == esperado:
            return True
    return False


def _estado_indice_fila_item_data(cursor):
    """Distingue ausência de definição incompatível, inclusive nomes ocupados."""

    objetos = cursor.execute("""
        SELECT type, tbl_name
        FROM sqlite_master
        WHERE name = 'ux_fila_item_data' COLLATE NOCASE
          AND type IN ('index', 'table', 'view')
    """).fetchall()

    if not objetos:
        return "ausente"

    if (
        len(objetos) == 1
        and objetos[0][0] == "index"
        and identificador_sqlite(objetos[0][1]) == "FILA_PUBLICACAO"
        and _indice_fila_item_data_valido(cursor)
    ):
        return "valido"

    return "incompativel"


def _colunas_fila_item_data_ausentes(cursor):
    """Exige as colunas usadas pela migração e pelo índice sem alterar a fila."""

    existentes = {
        identificador_sqlite(linha[1])
        for linha in cursor.execute("PRAGMA table_info(fila_publicacao)")
    }
    return sorted(nome for nome in ("id", "item_id", "data_operacional")
                  if identificador_sqlite(nome) not in existentes)


def _colunas_controle(cursor):
    linhas = cursor.execute("PRAGMA main.table_info(controle_publicacao)").fetchall()
    if any(len(linha) < 6 or not isinstance(linha[1], str) for linha in linhas):
        raise ValueError("Metadados de controle_publicacao não reconhecidos.")
    return {identificador_sqlite(linha[1]) for linha in linhas}


def _validar_esquema_controle(cursor):
    """Valida o contrato conhecido sem DDL; preserva o motivo da rejeição."""
    colunas = _colunas_controle(cursor)
    obrigatorias = {
        "fila_id", "canal", "destino", "estado", "token_hash",
        "hash_mensagem", "confirmacao_hash", "confirmado_humanamente_em",
    }
    faltando = sorted(nome for nome in obrigatorias if identificador_sqlite(nome) not in colunas)
    if faltando:
        raise ValueError("controle_publicacao possui colunas obrigatórias ausentes: " + ", ".join(faltando))
    validar_checks_controle(cursor)
    validar_tabela_publicacao(cursor, "controle_publicacao", dados=False)
    if not _controle_tem_indice_unico(cursor):
        raise ValueError("controle_publicacao não possui UNIQUE(fila_id, canal, destino) compatível.")


def _controle_tem_esquema_esperado(cursor):
    """Compatibilidade com os chamadores que precisam apenas de um booleano."""
    try:
        _validar_esquema_controle(cursor)
    except ValueError:
        return False
    return True


def _contar_controles_inconsistentes(cursor):
    obrigatorias = {"ESTADO", "HASH_MENSAGEM", "FILA_ID", "CANAL", "DESTINO", "TOKEN_HASH", "CONFIRMACAO_HASH"}
    if not obrigatorias.issubset(_colunas_controle(cursor)):
        raise ValueError("controle_publicacao não permite verificar os campos obrigatórios dos registros.")
    return cursor.execute("""
        SELECT COUNT(*) FROM main.controle_publicacao
        WHERE estado IS NULL
           OR estado NOT IN ('reservada','enviando','confirmada','incerta','cancelada_sem_envio')
           OR hash_mensagem IS NULL OR TRIM(hash_mensagem) = ''
           OR fila_id IS NULL
           OR canal IS NULL OR TRIM(canal) = ''
           OR destino IS NULL OR TRIM(destino) = ''
           OR (estado IN ('reservada','enviando')
               AND (token_hash IS NULL OR TRIM(token_hash) = ''
                    OR confirmacao_hash IS NULL OR TRIM(confirmacao_hash) = ''))
           OR (estado IN ('confirmada','incerta','cancelada_sem_envio') AND token_hash IS NOT NULL)
    """).fetchone()[0]


def _historico_tem_indice_unico(cursor):
    esperado = ["fila_id", "canal", "destino"]
    indices = cursor.execute(
        "PRAGMA index_list(publicacoes_enviadas)"
    ).fetchall()
    for indice in indices:
        nome_indice = indice[1]
        unico = indice[2]
        if not unico or (len(indice) > 4 and indice[4]):
            continue
        nome_seguro = nome_indice.replace("'", "''")
        colunas = [
            coluna[2]
            for coluna in cursor.execute(
                f"PRAGMA index_xinfo('{nome_seguro}')"
            )
            if coluna[5] == 1
        ]
        if colunas == esperado:
            return True
    return False


class BloqueioPublicacaoOcupado(RuntimeError):
    pass


class BloqueioPublicacao:
    """Lock de arquivo exclusivo, liberado pelo SO se o processo morrer."""

    def __init__(
        self,
        fila_id,
        canal,
        destino,
        caminho_banco=None,
    ):
        self.fila_id = fila_id
        self.canal = str(canal)
        self.destino = str(destino)
        identidade = "|".join(
            (
                str(
                    resolver_caminho_banco(
                        caminho_banco
                        or CAMINHO_BANCO
                    )
                ),
                str(fila_id),
                str(canal),
                str(destino),
            )
        )

        self.caminho = (
            caminho_bloqueios_publicacao(
                caminho_banco
                or CAMINHO_BANCO
            )
            / (
                hashlib.sha256(
                    identidade.encode("utf-8")
                ).hexdigest()
                + ".lock"
            )
        )
        self.arquivo = None
        self.ativo = False

    def adquirir(self):
        self.caminho.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        self.arquivo = open(
            self.caminho,
            "a+b",
        )

        try:
            self.arquivo.seek(0)

            if os.name == "nt":
                import msvcrt

                if self.caminho.stat().st_size == 0:
                    self.arquivo.write(b"0")
                    self.arquivo.flush()
                    self.arquivo.seek(0)

                msvcrt.locking(
                    self.arquivo.fileno(),
                    msvcrt.LK_NBLCK,
                    1,
                )

            else:
                import fcntl

                fcntl.flock(
                    self.arquivo.fileno(),
                    fcntl.LOCK_EX | fcntl.LOCK_NB,
                )

        except OSError as erro:
            self.arquivo.close()
            self.arquivo = None
            raise BloqueioPublicacaoOcupado(
                "Outra operação ainda possui esta publicação."
            ) from erro

        self.ativo = True
        return self

    def liberar(self):
        if not self.arquivo:
            return

        try:
            self.arquivo.seek(0)

            if os.name == "nt":
                import msvcrt

                msvcrt.locking(
                    self.arquivo.fileno(),
                    msvcrt.LK_UNLCK,
                    1,
                )

            else:
                import fcntl

                fcntl.flock(
                    self.arquivo.fileno(),
                    fcntl.LOCK_UN,
                )

        finally:
            self.arquivo.close()
            self.arquivo = None
            self.ativo = False

    def __enter__(self):
        return self if self.ativo else self.adquirir()

    def __exit__(self, tipo, valor, traceback):
        self.liberar()


def adquirir_bloqueio_publicacao(
    fila_id,
    canal,
    destino,
):
    return BloqueioPublicacao(
        fila_id=fila_id,
        canal=canal,
        destino=destino,
        caminho_banco=CAMINHO_BANCO,
    ).adquirir()


def _validar_bloqueio_ativo(
    bloqueio,
    fila_id,
    canal,
    destino,
):
    return isinstance(
        bloqueio,
        BloqueioPublicacao,
    ) and (
        bloqueio.ativo
        and bloqueio.arquivo is not None
        and not bloqueio.arquivo.closed
        and bloqueio.fila_id == fila_id
        and bloqueio.canal == str(canal)
        and bloqueio.destino == str(destino)
        and bloqueio.caminho == BloqueioPublicacao(
            fila_id, canal, destino, caminho_banco=CAMINHO_BANCO,
        ).caminho
    )


def aplicar_migracao_publicacao(
    caminho_banco=None, *, conexao=None, verificar_identidade=None,
    gerenciar_transacao=True,
):
    """
    Aplica a migração já pré-verificada da camada de publicação.

    Esta função é operacional: não é chamada por validações, importações ou
    publicadores. O comando migrar_publicacao.py é seu único ponto de uso.

    Por padrão inicia, valida e conclui a transação, rejeitando trabalho já
    pendente. Com gerenciar_transacao=False, exige conexão e transação ativas:
    o chamador assume as validações finais e o COMMIT/ROLLBACK. Uma conexão
    fornecida nunca é fechada aqui.
    """

    if not gerenciar_transacao and conexao is None:
        raise ValueError("A transação externa exige uma conexão fornecida pelo chamador.")
    caminho = exigir_banco_existente(CAMINHO_BANCO if caminho_banco is None else caminho_banco)
    propria = conexao is None
    if propria:
        conexao = _abrir_conexao_publicacao(caminho)

    transacao_iniciada = False
    try:
        validar_conexao_banco(conexao, caminho)
        if gerenciar_transacao and conexao.in_transaction:
            raise RuntimeError("Conexão de migração já possui uma transação pendente.")
        if not gerenciar_transacao and not conexao.in_transaction:
            raise RuntimeError("A aplicação com transação externa exige uma transação ativa.")
        cursor = conexao.cursor()
        if gerenciar_transacao:
            cursor.execute("BEGIN IMMEDIATE")
            transacao_iniciada = True
        if verificar_identidade is not None:
            verificar_identidade()

        try:
            validar_expressoes_esquema(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Migração interrompida: {erro}") from erro

        if not _tabela_existe(
            cursor,
            "fila_publicacao",
        ):
            raise RuntimeError(
                "Migração interrompida: fila_publicacao não existe."
            )

        colunas_ausentes = _colunas_fila_item_data_ausentes(cursor)
        if colunas_ausentes:
            raise RuntimeError(
                "Migração interrompida: fila_publicacao não possui as colunas "
                "obrigatórias: " + ", ".join(colunas_ausentes)
            )

        try:
            validar_contrato_fila(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Migração interrompida: {erro}") from erro

        referencial = diagnosticar_integridade_referencial(cursor)
        if referencial["erros"]:
            raise RuntimeError("Migração interrompida: " + "; ".join(referencial["erros"]))

        try:
            validar_triggers_publicacao(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Migração interrompida: {erro}") from erro

        duplicidades_fila = cursor.execute("""
            SELECT COUNT(*)
            FROM (
                SELECT item_id, data_operacional
                FROM fila_publicacao
                GROUP BY item_id, data_operacional
                HAVING COUNT(*) > 1
            )
        """).fetchone()[0]

        nulos_fila = cursor.execute("""
            SELECT COUNT(*)
            FROM fila_publicacao
            WHERE item_id IS NULL
               OR TRIM(item_id) = ''
               OR data_operacional IS NULL
               OR TRIM(data_operacional) = ''
        """).fetchone()[0]

        if duplicidades_fila or nulos_fila:
            raise RuntimeError(
                "Migração interrompida: a fila contém duplicidades ou "
                "campos item_id/data_operacional nulos."
            )

        if _estado_indice_fila_item_data(cursor) == "incompativel":
            raise RuntimeError(
                "Migração interrompida: ux_fila_item_data possui nome ocupado "
                "ou não é exatamente UNIQUE(item_id, data_operacional) "
                "não parcial com collations consistentes com as colunas; "
                "revise-o manualmente."
            )

        if _tabela_existe(cursor, "controle_publicacao"):
            try:
                _validar_esquema_controle(cursor)
            except ValueError as erro:
                raise RuntimeError(f"Migração interrompida: {erro}") from erro
            inconsistentes_controle = _contar_controles_inconsistentes(cursor)
            if inconsistentes_controle:
                raise RuntimeError(
                    "Migração interrompida: controle_publicacao contém "
                    "estados ou tokens inconsistentes."
                )

        if _tabela_existe(cursor, "publicacoes_enviadas"):
            colunas_historico = {
                linha[1]
                for linha in cursor.execute(
                    "PRAGMA table_info(publicacoes_enviadas)"
                )
            }
            obrigatorias_historico = {
                "fila_id", "canal", "destino", "hash_mensagem",
            }
            if not obrigatorias_historico.issubset(colunas_historico):
                raise RuntimeError(
                    "Migração interrompida: publicacoes_enviadas possui "
                    "estrutura incompatível; revise-a manualmente."
                )
            if not _historico_tem_indice_unico(cursor):
                raise RuntimeError(
                    "Migração interrompida: publicacoes_enviadas não possui "
                    "UNIQUE(fila_id, canal, destino)."
                )
            duplicidades_historico = cursor.execute("""
                SELECT COUNT(*)
                FROM (
                    SELECT fila_id, canal, destino
                    FROM publicacoes_enviadas
                    GROUP BY fila_id, canal, destino
                    HAVING COUNT(*) > 1
                )
            """).fetchone()[0]
            if duplicidades_historico:
                raise RuntimeError(
                    "Migração interrompida: publicacoes_enviadas contém "
                    "duplicidades históricas."
                )
            historicos_invalidos = cursor.execute("""
                SELECT COUNT(*)
                FROM publicacoes_enviadas
                WHERE fila_id IS NULL
                   OR canal IS NULL OR TRIM(canal) = ''
                   OR destino IS NULL OR TRIM(destino) = ''
                   OR hash_mensagem IS NULL OR TRIM(hash_mensagem) = ''
            """).fetchone()[0]
            if historicos_invalidos:
                raise RuntimeError(
                    "Migração interrompida: publicacoes_enviadas contém "
                    "registros históricos incompletos."
                )

        try:
            validar_contratos_publicacao(cursor, permitir_legado=True)
        except ValueError as erro:
            raise RuntimeError(f"Migração interrompida: {erro}") from erro

        # Guarda tentativas, bloqueios e eventos importantes.
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS auditoria_publicacao (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fila_id INTEGER,
            canal TEXT NOT NULL,
            destino TEXT,
            acao TEXT NOT NULL,
            motivo TEXT,
            hash_mensagem TEXT,
            criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """)

        # Guarda somente envios realmente confirmados.
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS publicacoes_enviadas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fila_id INTEGER NOT NULL,
            canal TEXT NOT NULL,
            destino TEXT NOT NULL,
            hash_mensagem TEXT NOT NULL,
            mensagem_id TEXT,
            enviado_em DATETIME DEFAULT CURRENT_TIMESTAMP,

            UNIQUE (
                fila_id,
                canal,
                destino
            )
        )
        """)

        cursor.execute(SQL_AUDITORIA_TECNICA)

        # Métricas são secundárias ao envio confirmado, mas sua estrutura é
        # preparada nesta migração explícita para que o publicador não faça
        # DDL depois de uma publicação externa bem-sucedida.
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
            atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
            quantidade_palavras INTEGER DEFAULT 0,
            quantidade_emojis INTEGER DEFAULT 0,
            maiusculas INTEGER DEFAULT 0,
            tem_exclamacao INTEGER DEFAULT 0,
            tem_pergunta INTEGER DEFAULT 0,
            relacionamento INTEGER DEFAULT 0,
            problema_solucao INTEGER DEFAULT 0,
            curiosidade INTEGER DEFAULT 0,
            UNIQUE (fila_id, canal)
        )
        """)

        colunas_desempenho = {
            identificador_sqlite(linha[1])
            for linha in cursor.execute(
                "PRAGMA table_info(desempenho_publicacao)"
            )
        }
        colunas_metricas = {
            "quantidade_palavras": "INTEGER DEFAULT 0",
            "quantidade_emojis": "INTEGER DEFAULT 0",
            "maiusculas": "INTEGER DEFAULT 0",
            "tem_exclamacao": "INTEGER DEFAULT 0",
            "tem_pergunta": "INTEGER DEFAULT 0",
            "relacionamento": "INTEGER DEFAULT 0",
            "problema_solucao": "INTEGER DEFAULT 0",
            "curiosidade": "INTEGER DEFAULT 0",
        }
        for nome_coluna, tipo_coluna in colunas_metricas.items():
            if identificador_sqlite(nome_coluna) not in colunas_desempenho:
                cursor.execute(
                    f"ALTER TABLE desempenho_publicacao "
                    f"ADD COLUMN {nome_coluna} {tipo_coluna}"
                )

        # Controle por canal e destino. O token nunca é persistido em texto:
        # apenas seu hash é salvo e ele é invalidado em cancelamentos,
        # confirmações e resultados incertos.
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS controle_publicacao (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fila_id INTEGER NOT NULL,
            canal TEXT NOT NULL,
            destino TEXT NOT NULL,
            estado TEXT NOT NULL
                CHECK (estado IN (
                    'reservada',
                    'enviando',
                    'confirmada',
                    'incerta',
                    'cancelada_sem_envio'
                )),
            token_hash TEXT,
            hash_mensagem TEXT NOT NULL,
            confirmacao_hash TEXT,
            confirmado_humanamente_em DATETIME,
            tentativas INTEGER NOT NULL DEFAULT 1,
            reservado_em DATETIME,
            envio_iniciado_em DATETIME,
            confirmado_em DATETIME,
            atualizado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            mensagem_id TEXT,
            motivo_ultimo_estado TEXT,
        CHECK (
            (
                estado IN ('reservada', 'enviando')
                AND token_hash IS NOT NULL
                AND confirmacao_hash IS NOT NULL
            )
            OR (
                estado IN ('confirmada', 'incerta', 'cancelada_sem_envio')
                AND token_hash IS NULL
            )
        ),
            FOREIGN KEY (fila_id) REFERENCES fila_publicacao(id),
            UNIQUE (fila_id, canal, destino)
        )
        """)

        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
                ux_fila_item_data
            ON fila_publicacao (
                item_id,
                data_operacional
            )
        """)

        if not _indice_fila_item_data_valido(cursor):
            raise RuntimeError(
                "Migração interrompida: não foi possível garantir "
                "UNIQUE(item_id, data_operacional) não parcial na fila."
            )

        try:
            _validar_esquema_controle(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Migração interrompida: {erro}") from erro

        for definicao in TRIGGERS_PUBLICACAO.values():
            cursor.execute(definicao)
        # A criação com IF NOT EXISTS não prova o contrato. Confere os quatro
        # triggers instalados antes de qualquer preenchimento histórico.
        try:
            validar_triggers_publicacao(cursor, exigir_todos=True)
        except ValueError as erro:
            raise RuntimeError(f"Migração interrompida: {erro}") from erro

        try:
            validar_contratos_publicacao(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Migração interrompida: {erro}") from erro

        cursor.execute("""
        CREATE INDEX IF NOT EXISTS
            idx_controle_publicacao_limite
        ON controle_publicacao (
            canal,
            destino,
            reservado_em,
            estado
        )
        """)

        tem_fila = _tabela_existe(
            cursor,
            "fila_publicacao",
        )

        if not tem_fila:
            historicos_sem_fila = cursor.execute("""
                SELECT COUNT(*)
                FROM publicacoes_enviadas
            """).fetchone()[0]

            if historicos_sem_fila:
                raise RuntimeError(
                    "Migração da segurança interrompida: existem "
                    "publicações históricas sem a tabela da fila."
                )

        if tem_fila:
            conflitos = cursor.execute("""
                SELECT COUNT(*)
                FROM publicacoes_enviadas AS enviada
                JOIN controle_publicacao AS controle
                    ON controle.fila_id = enviada.fila_id
                   AND controle.canal = enviada.canal
                   AND controle.destino = enviada.destino
                WHERE controle.estado <> 'confirmada'
                   OR controle.hash_mensagem <> enviada.hash_mensagem
            """).fetchone()[0]

            if conflitos:
                raise RuntimeError(
                    "Migração da segurança interrompida: existem "
                    f"{conflitos} conflito(s) entre envios confirmados "
                    "e o controle de publicação."
                )

            # O histórico confirmado é preservado como confirmado. Não muda
            # o status editorial da fila, pois ele pode refletir versões
            # antigas do fluxo de WhatsApp.
            cursor.execute("""
                INSERT INTO controle_publicacao (
                    fila_id,
                    canal,
                    destino,
                    estado,
                    token_hash,
                    hash_mensagem,
                    tentativas,
                    reservado_em,
                    envio_iniciado_em,
                    confirmado_em,
                    atualizado_em,
                    mensagem_id,
                    motivo_ultimo_estado
                )
                SELECT
                    fila_id,
                    canal,
                    destino,
                    'confirmada',
                    NULL,
                    hash_mensagem,
                    1,
                    enviado_em,
                    enviado_em,
                    enviado_em,
                    enviado_em,
                    mensagem_id,
                    'Migrada de publicacoes_enviadas.'
                FROM publicacoes_enviadas
                WHERE 1
                ON CONFLICT(fila_id, canal, destino) DO NOTHING
            """)

        referencial = diagnosticar_integridade_referencial(cursor)
        if referencial["erros"]:
            raise RuntimeError("Migração interrompida: " + "; ".join(referencial["erros"]))

        try:
            validar_triggers_publicacao(cursor, exigir_todos=True)
        except ValueError as erro:
            raise RuntimeError(f"Migração interrompida: {erro}") from erro

        if gerenciar_transacao:
            garantir_tabelas_seguranca(caminho, conexao=conexao)
            posterior = pre_verificar_migracao_publicacao(caminho, conexao=conexao)
            if (
                posterior["erros"] or posterior["estado_indice_fila"] != "valido"
                or posterior["caminho_banco"] != str(caminho)
            ):
                raise RuntimeError("Verificação posterior não confirmou o esquema completo e o índice do banco solicitado.")

        if verificar_identidade is not None:
            verificar_identidade()
        if gerenciar_transacao:
            # COMMIT SQL também conclui BEGIN explícito com autocommit=True.
            conexao.execute("COMMIT")

    except BaseException:
        if transacao_iniciada and conexao.in_transaction:
            conexao.execute("ROLLBACK")
        raise

    finally:
        if propria:
            conexao.close()


def pre_verificar_migracao_publicacao(
    caminho_banco=None,
    *, conexao=None,
):
    """Diagnóstico somente leitura para a migração operacional."""

    caminho = exigir_banco_existente(
        CAMINHO_BANCO if caminho_banco is None else caminho_banco
    )
    propria = conexao is None
    if propria:
        conexao = sqlite3.connect(
            caminho.as_uri() + "?mode=ro",
            uri=True,
        )

    contextos = ExitStack()
    try:
        validar_conexao_banco(conexao, caminho)
        contextos.enter_context(snapshot_validacao(conexao))
        cursor = conexao.cursor()
        diagnostico = {
            "caminho_banco": str(caminho),
            "integridade": None,
            "erros": [],
            "duplicidades_fila": 0,
            "nulos_fila": 0,
            "referencias_orfas": 0,
            "integridade_referencial": None,
            "duplicidades_controle": 0,
            "controles_inconsistentes": 0,
            "historicos_inconsistentes": 0,
            "duplicidades_historico": 0,
            "estado_indice_fila": None,
            "indice_fila_ausente": False,
            "indice_fila_invalido": False,
            "colunas_fila_ausentes": [],
            "erro_contrato_fila": None,
            "esquema_controle_incompativel": False,
        }

        # integrity_check pode avaliar CHECKs. Primeiro reconhece o contrato,
        # sem executar expressões desconhecidas nem depender dos dados atuais.
        tem_controle = _tabela_existe(cursor, "controle_publicacao")
        if tem_controle:
            try:
                _validar_esquema_controle(cursor)
            except ValueError as erro:
                diagnostico["esquema_controle_incompativel"] = True
                diagnostico["erros"].append(str(erro))
        try:
            validar_expressoes_esquema(cursor)
        except ValueError as erro:
            diagnostico["erros"].append(str(erro))
            # Preenche apenas metadados, sem consultas aos registros do esquema
            # rejeitado. Mantém o contrato diagnóstico do índice da fila.
            estado = _estado_indice_fila_item_data(cursor)
            diagnostico["estado_indice_fila"] = estado
            diagnostico["indice_fila_ausente"] = estado == "ausente"
            diagnostico["indice_fila_invalido"] = estado == "incompativel"
            return diagnostico
        erro_contrato = None
        try:
            validar_contratos_publicacao(cursor, permitir_legado=True, dados=False)
        except ValueError as erro:
            erro_contrato = str(erro)
        if not diagnostico["esquema_controle_incompativel"] and erro_contrato is None:
            diagnostico["integridade"] = verificar_integridade_segura(conexao)

        if not _tabela_existe(
            cursor,
            "fila_publicacao",
        ):
            diagnostico["erros"].append(
                "Tabela fila_publicacao ausente."
            )
            return diagnostico

        diagnostico["colunas_fila_ausentes"] = _colunas_fila_item_data_ausentes(cursor)
        if diagnostico["colunas_fila_ausentes"]:
            diagnostico["erros"].append(
                "fila_publicacao não possui as colunas obrigatórias: "
                + ", ".join(diagnostico["colunas_fila_ausentes"])
            )
            return diagnostico

        try:
            validar_contrato_fila(cursor)
        except ValueError as erro:
            diagnostico["erro_contrato_fila"] = str(erro)
            diagnostico["erros"].append(str(erro))
            return diagnostico

        referencial = diagnosticar_integridade_referencial(cursor)
        diagnostico["integridade_referencial"] = referencial
        diagnostico["erros"].extend(referencial["erros"])
        # Mantém o significado histórico deste campo para os consumidores.
        diagnostico["referencias_orfas"] = referencial["orfaos_por_relacao"].get(
            "publicacoes_enviadas.fila_id -> fila_publicacao.id", 0,
        )

        # Um erro referencial já bloqueia a aplicação; preserva seu diagnóstico
        # sem acrescentar erros derivados de objetos incompatíveis no catálogo.
        if not referencial["erros"]:
            try:
                validar_triggers_publicacao(cursor)
            except ValueError as erro:
                diagnostico["erros"].append(str(erro))

        estado_indice = _estado_indice_fila_item_data(cursor)
        diagnostico["estado_indice_fila"] = estado_indice
        diagnostico["indice_fila_ausente"] = estado_indice == "ausente"
        if estado_indice == "incompativel":
            diagnostico["indice_fila_invalido"] = True
            diagnostico["erros"].append(
                "ux_fila_item_data possui nome ocupado ou é diferente de "
                "UNIQUE(item_id, data_operacional) não parcial com "
                "collations consistentes com as colunas."
            )

        diagnostico["duplicidades_fila"] = cursor.execute("""
            SELECT COUNT(*)
            FROM (
                SELECT item_id, data_operacional
                FROM fila_publicacao
                GROUP BY item_id, data_operacional
                HAVING COUNT(*) > 1
            )
        """).fetchone()[0]

        diagnostico["nulos_fila"] = cursor.execute("""
            SELECT COUNT(*)
            FROM fila_publicacao
            WHERE item_id IS NULL
               OR TRIM(item_id) = ''
               OR data_operacional IS NULL
               OR TRIM(data_operacional) = ''
        """).fetchone()[0]

        if _tabela_existe(
            cursor,
            "publicacoes_enviadas",
        ):
            colunas_historico = {
                linha[1]
                for linha in cursor.execute(
                    "PRAGMA table_info(publicacoes_enviadas)"
                )
            }
            obrigatorias_historico = {
                "fila_id", "canal", "destino", "hash_mensagem",
            }
            if not obrigatorias_historico.issubset(colunas_historico):
                diagnostico["erros"].append(
                    "publicacoes_enviadas possui estrutura incompatível."
                )
            else:
                if not _historico_tem_indice_unico(cursor):
                    diagnostico["erros"].append(
                        "publicacoes_enviadas não possui UNIQUE(fila_id, canal, destino)."
                    )
                diagnostico["duplicidades_historico"] = cursor.execute("""
                    SELECT COUNT(*)
                    FROM (
                        SELECT fila_id, canal, destino
                        FROM publicacoes_enviadas
                        GROUP BY fila_id, canal, destino
                        HAVING COUNT(*) > 1
                    )
                """).fetchone()[0]
                diagnostico["historicos_inconsistentes"] = cursor.execute("""
                    SELECT COUNT(*)
                    FROM publicacoes_enviadas
                    WHERE fila_id IS NULL
                       OR canal IS NULL OR TRIM(canal) = ''
                       OR destino IS NULL OR TRIM(destino) = ''
                       OR hash_mensagem IS NULL OR TRIM(hash_mensagem) = ''
                """).fetchone()[0]

        if tem_controle:
            try:
                # Conta dados inválidos mesmo quando o esquema foi rejeitado,
                # incluindo SQL NULL em estado (NOT IN sozinho não o detecta).
                diagnostico["controles_inconsistentes"] = _contar_controles_inconsistentes(cursor)
                diagnostico["duplicidades_controle"] = cursor.execute("""
                    SELECT COUNT(*)
                    FROM (
                        SELECT fila_id, canal, destino
                        FROM controle_publicacao
                        GROUP BY fila_id, canal, destino
                        HAVING COUNT(*) > 1
                    )
                """).fetchone()[0]
            except ValueError as erro:
                diagnostico["erros"].append(str(erro))

        if diagnostico["integridade"] is not None and diagnostico["integridade"] != "ok":
            diagnostico["erros"].append(
                "integrity_check do SQLite falhou."
            )

        if diagnostico["duplicidades_fila"]:
            diagnostico["erros"].append(
                "Há duplicidades de item_id/data_operacional."
            )

        if diagnostico["nulos_fila"]:
            diagnostico["erros"].append(
                "Há item_id/data_operacional nulos ou vazios."
            )

        if diagnostico["duplicidades_controle"]:
            diagnostico["erros"].append(
                "Há duplicidades em controle_publicacao."
            )

        if diagnostico["controles_inconsistentes"]:
            diagnostico["erros"].append(
                "Há estados ou tokens inconsistentes em controle_publicacao."
            )

        if diagnostico["historicos_inconsistentes"]:
            diagnostico["erros"].append(
                "Há registros históricos incompletos em publicacoes_enviadas."
            )

        if diagnostico["duplicidades_historico"]:
            diagnostico["erros"].append(
                "Há duplicidades históricas em publicacoes_enviadas."
            )

        if not diagnostico["erros"]:
            if erro_contrato is not None:
                diagnostico["erros"].append(erro_contrato)
            else:
                try:
                    validar_contratos_publicacao(cursor, permitir_legado=True)
                except ValueError as erro:
                    diagnostico["erros"].append(str(erro))
        return diagnostico

    finally:
        try:
            contextos.close()
        finally:
            if propria:
                conexao.close()


def garantir_tabelas_seguranca(caminho_banco=None, *, conexao=None, tabelas_gravadas=("controle_publicacao",)):
    """Exige estrutura já migrada; nunca executa DDL ou migração."""

    caminho = exigir_banco_existente(
        CAMINHO_BANCO if caminho_banco is None else caminho_banco
    )
    propria = conexao is None
    if propria:
        conexao = sqlite3.connect(
            caminho.as_uri() + "?mode=ro",
            uri=True,
        )

    contextos = ExitStack()
    try:
        validar_conexao_banco(conexao, caminho)
        contextos.enter_context(snapshot_validacao(conexao))
        cursor = conexao.cursor()
        try:
            validar_expressoes_esquema(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Expressões SQLite incompatíveis: {erro}") from erro
        obrigatorias = {
            "fila_publicacao",
            "auditoria_publicacao",
            "auditoria_teste_tecnico",
            "publicacoes_enviadas",
            "controle_publicacao",
            "desempenho_publicacao",
        }
        existentes = {
            identificador_sqlite(linha[0])
            for linha in cursor.execute("""
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
            """)
        }
        faltando = sorted(
            nome for nome in obrigatorias if identificador_sqlite(nome) not in existentes
        )

        if faltando:
            raise RuntimeError(
                "Estrutura de publicação não migrada. Execute "
                "migrar_publicacao.py --aplicar. Tabelas ausentes: "
                + ", ".join(faltando)
            )

        try:
            validar_triggers_publicacao(cursor, exigir_todos=True, tabelas_gravadas=tabelas_gravadas)
        except ValueError as erro:
            raise RuntimeError(f"Estrutura de triggers incompatível: {erro}") from erro

        try:
            validar_contrato_fila(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Estrutura da fila incompatível: {erro}") from erro

        if not _indice_fila_item_data_valido(cursor):
            raise RuntimeError(
                "Estrutura de publicação não migrada: ux_fila_item_data "
                "precisa ser UNIQUE(item_id, data_operacional) não parcial "
                "com collations consistentes com as colunas. "
                "Execute migrar_publicacao.py --aplicar."
            )

        try:
            _validar_esquema_controle(cursor)
            inconsistentes = _contar_controles_inconsistentes(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Estrutura de controle_publicacao incompatível: {erro}") from erro
        if inconsistentes:
            raise RuntimeError("controle_publicacao contém estado, tokens ou campos obrigatórios inconsistentes.")

        if not _historico_tem_indice_unico(cursor):
            raise RuntimeError(
                "Estrutura de publicação não migrada: UNIQUE(fila_id, canal, "
                "destino) ausente em publicacoes_enviadas. Execute "
                "migrar_publicacao.py --aplicar."
            )

        try:
            validar_contratos_publicacao(cursor)
        except ValueError as erro:
            raise RuntimeError(f"Contrato mínimo SQLite incompatível: {erro}") from erro

    finally:
        try:
            contextos.close()
        finally:
            if propria:
                conexao.close()


def garantir_seguranca_operacional(*, conexao=None):
    """Contrato do caminho de publicação, distinto do DML da migração.

    Dentro de BEGIN IMMEDIATE, usa a conexão do chamador sem confirmar ou
    descartar sua transação. A trava SQLite impede DDL entre validação e DML.
    """
    garantir_tabelas_seguranca(conexao=conexao, tabelas_gravadas=TABELAS_ESCRITAS_PUBLICACAO)


def registrar_teste_tecnico(
    canal,
    destino,
    acao,
    mensagem,
):
    """Audita teste técnico fora da fila de promoções."""

    garantir_seguranca_operacional()
    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)
        _inserir_auditoria_tecnica(cursor, canal, destino, acao, mensagem)
        conexao.commit()

    except Exception:
        conexao.rollback()
        raise

    finally:
        conexao.close()


def _inserir_auditoria_tecnica(cursor, canal, destino, acao, mensagem):
    cursor.execute("""
        INSERT INTO auditoria_teste_tecnico(canal,destino,acao,hash_mensagem)
        VALUES (?, ?, ?, ?)
    """, (canal, str(destino), acao, gerar_hash_mensagem(mensagem)))


@contextmanager
def abrir_auditoria_tecnica_isolada(caminho):
    """Banco novo em temporário, só auditoria técnica; nunca usa CAMINHO_BANCO.

    O chamador possui o diretório descartável e o remove depois de fechar este
    contexto. Reutiliza o esquema, INSERT e validadores existentes.
    """
    caminho = Path(caminho).resolve()
    temporarios = Path(tempfile.gettempdir()).resolve()
    projeto = Path(__file__).resolve().parent.parent
    if (not caminho.is_relative_to(temporarios) or caminho.is_relative_to(projeto)
            or caminho.parent == temporarios or not caminho.parent.is_dir()
            or caminho.exists()):
        raise ValueError("auditoria_tecnica_exige_banco_temporario_novo")
    conexao = sqlite3.connect(caminho, timeout=5)

    def validar():
        validar_conexao_banco(conexao, caminho)
        cursor = conexao.cursor()
        objetos = cursor.execute("SELECT name,type FROM main.sqlite_master").fetchall()
        if any(tipo != "table" or nome not in {"auditoria_teste_tecnico", "sqlite_sequence"}
               for nome, tipo in objetos):
            raise ValueError("auditoria_tecnica_esquema_incompativel")
        validar_expressoes_esquema(cursor)
        validar_tabela_publicacao(cursor, "auditoria_teste_tecnico")
        validar_triggers_publicacao(cursor, tabelas_gravadas=("auditoria_teste_tecnico",))

    def registrar(*, canal, destino, acao, mensagem):
        try:
            conexao.execute("BEGIN IMMEDIATE")
            validar()
            _inserir_auditoria_tecnica(conexao.cursor(), canal, destino, acao, mensagem)
            conexao.commit()
        except BaseException:
            conexao.rollback()
            raise

    try:
        conexao.execute(SQL_AUDITORIA_TECNICA)
        validar()
        conexao.commit()
        yield registrar
    finally:
        conexao.close()


# ============================================================
# HASH DA MENSAGEM
# ============================================================

def gerar_hash_mensagem(mensagem):
    if not mensagem:
        return None

    return hashlib.sha256(
        mensagem.encode("utf-8")
    ).hexdigest()


def _gerar_token_reserva():
    return secrets.token_urlsafe(32)


def _hash_token_reserva(token_reserva):
    if not isinstance(token_reserva, str) or not token_reserva:
        return None

    return hashlib.sha256(
        token_reserva.encode("utf-8")
    ).hexdigest()


def _terminal_interativo():
    """Só permite confirmar em terminal que possa receber resposta humana."""

    entrada = getattr(sys, "stdin", None)
    return bool(entrada and entrada.isatty())


def _chave_contexto_comercial(fila_id, canal, destino, token_hash):
    return str(CAMINHO_BANCO), fila_id, canal, str(destino), token_hash


def _validar_contexto_comercial_reservado(conexao, fila_id, canal, destino, token_hash, mensagem):
    autorizado, motivo = _validar_chaves_publicacao(canal, destino)
    if not autorizado:
        return False, motivo
    elegivel, motivo, contexto_hash = validar_fila_comercial(CAMINHO_BANCO, fila_id, conexao=conexao)
    if not elegivel:
        return False, motivo
    linha = conexao.execute("""
        SELECT c.hash_mensagem,c.confirmacao_hash,f.mensagem_final,f.affiliate_url
        FROM controle_publicacao c JOIN fila_publicacao f ON f.id=c.fila_id
        WHERE c.fila_id=? AND c.canal=? AND c.destino=? AND c.token_hash=?
          AND c.estado IN ('reservada','enviando')
    """, (fila_id, canal, str(destino), token_hash)).fetchone()
    if (linha is None or linha[0] != gerar_hash_mensagem(linha[2])
            or mensagem is not None and linha[0] != gerar_hash_mensagem(mensagem)
            or linha[1] != _hash_confirmacao_humana(fila_id, canal, destino, linha[0])):
        return False, "Reserva ou mensagem não corresponde à confirmação humana."
    autorizado, motivo = validar_prova_afiliado_fila(
        fila_id, linha[3], linha[2], conexao=conexao,
    )
    if not autorizado:
        return False, motivo
    autorizado, motivo = validar_conformidade_ml(linha[3], canal)
    if not autorizado:
        return False, motivo
    with _LOCK_CONTEXTOS_COMERCIAIS:
        vinculo = _CONTEXTOS_COMERCIAIS_APROVADOS.get(_chave_contexto_comercial(fila_id, canal, destino, token_hash))
    if (vinculo is None or vinculo[0] != contexto_hash
            or time.monotonic() - vinculo[1] > 900 or vinculo[3] != os.getpid()):
        return False, "Contexto comercial aprovado ausente, vencido ou alterado; exige nova confirmação humana."
    if vinculo[2] != linha[3]:
        return False, "Link afiliado mudou após a confirmação humana; exige nova aprovação."
    return True, "Contexto comercial e confirmação humana válidos."


def _hash_confirmacao_humana(fila_id, canal, destino, hash_mensagem):
    """Vincula a confirmação à publicação, sem persistir frase ou operador."""

    contexto = "|".join((
        "confirmacao-humana-v1",
        str(fila_id),
        str(canal),
        str(destino),
        str(hash_mensagem),
    ))
    return hashlib.sha256(contexto.encode("utf-8")).hexdigest()


def _solicitar_confirmacao_humana(
    fila_id,
    produto,
    canal,
    destino,
    mensagem,
):
    """Mostra o envio exato e recebe a única confirmação permitida.

    O valor digitado nunca é persistido. O retorno é somente um hash do
    contexto da publicação, que impede reaproveitar uma confirmação de outra
    mensagem, destino ou item.
    """

    if not _terminal_interativo():
        return None, "Confirmação humana exige terminal interativo."

    print("\n================================")
    print("CONFIRMAÇÃO HUMANA OBRIGATÓRIA")
    print("================================")
    print("ID:", fila_id)
    print("Produto:", produto)
    print("Canal:", canal)
    print("Destino:", destino)
    print("\nMENSAGEM EXATA:\n")
    print(mensagem)

    try:
        resposta = input("\nDigite PUBLICAR para confirmar este envio: ").strip()
    except (EOFError, KeyboardInterrupt):
        return None, "Confirmação humana cancelada ou indisponível."

    if resposta != "PUBLICAR":
        return None, "Confirmação humana não realizada."

    return (
        _hash_confirmacao_humana(
            fila_id,
            canal,
            destino,
            gerar_hash_mensagem(mensagem),
        ),
        "Confirmação humana recebida.",
    )


def _carregar_contexto_confirmacao(fila_id):
    conexao = _abrir_conexao_publicacao()
    try:
        return conexao.execute("""
            SELECT produto, status, affiliate_url, mensagem_final
            FROM fila_publicacao
            WHERE id = ?
            LIMIT 1
        """, (fila_id,)).fetchone()
    finally:
        conexao.close()


def _registrar_auditoria_cursor(
    cursor,
    fila_id,
    canal,
    destino,
    acao,
    motivo=None,
    mensagem=None,
):
    cursor.execute("""
        INSERT INTO auditoria_publicacao (
            fila_id,
            canal,
            destino,
            acao,
            motivo,
            hash_mensagem
        )
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        fila_id,
        canal,
        str(destino) if destino else None,
        acao,
        motivo,
        gerar_hash_mensagem(mensagem),
    ))


# ============================================================
# LOG DE AUDITORIA
# ============================================================

def registrar_auditoria(
    fila_id,
    canal,
    destino,
    acao,
    motivo=None,
    mensagem=None
):
    garantir_seguranca_operacional()

    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)
        _registrar_auditoria_cursor(
            cursor,
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            acao=acao,
            motivo=motivo,
            mensagem=mensagem,
        )
        conexao.commit()

    except Exception:
        conexao.rollback()
        raise

    finally:
        conexao.close()


# ============================================================
# VALIDAR STATUS
# ============================================================

def validar_status(status):
    if status != "mensagem_pronta":
        return (
            False,
            (
                "Status não permitido para publicação: "
                f"{status}"
            )
        )

    return (
        True,
        "OK"
    )


# ============================================================
# VALIDAR MENSAGEM
# ============================================================

def validar_mensagem(mensagem):
    if not mensagem:
        return (
            False,
            "Mensagem vazia."
        )

    mensagem = mensagem.strip()

    if len(mensagem) < 20:
        return (
            False,
            "Mensagem curta demais."
        )

    # Limite de texto comum do Telegram
    if len(mensagem) > 4096:
        return (
            False,
            "Mensagem excede 4096 caracteres."
        )

    return (
        True,
        "OK"
    )


# ============================================================
# VALIDAR LINK AFILIADO
# ============================================================

def validar_link_afiliado(url):
    return _validar_link_estrutural(url, dominios=dominios_permitidos())



# ============================================================
# PROVA FORTE DO AFILIADO
# ============================================================

MODO_PROVA_AFILIADO = (
    "gerador_edge"
    "+origin_item_exato"
    "+best_price"
)


def normalizar_ml_id(valor):
    if valor is None:
        return None

    valor = str(
        valor
    ).strip().upper()

    if not re.fullmatch(
        r"MLB\d+",
        valor,
    ):
        return None

    return valor


def host_mercado_livre(host):
    if not host:
        return False

    host = str(
        host
    ).strip().lower()

    return (
        host == "mercadolivre.com.br"
        or host.endswith(
            ".mercadolivre.com.br"
        )
    )


def validar_prova_afiliado_fila(
    fila_id,
    affiliate_url=None,
    mensagem=None,
    *,
    conexao=None,
):
    """
    Valida a consistência da prova persistida pelo afiliado.py, não comissão.

    Uma conexão fornecida permanece sob responsabilidade do chamador.

    Exige:
    - affiliate_url_verificada = 1
    - data de verificação
    - Product ID e Item ID da prova
    - IDs iguais aos IDs atuais da promoção
    - origin_url do Mercado Livre
    - Product ID exato no /p/
    - wid com Item ID exato
    - pdp_filters com Item ID exato
    - offer_type=BEST_PRICE
    - modo de prova aprovado
    - affiliate_url igual ao meli.la salvo na fila
    - mensagem contendo exatamente o link afiliado validado
      quando a mensagem for fornecida
    """

    try:
        with ExitStack() as recursos:
            if conexao is None:
                caminho = exigir_banco_existente(CAMINHO_BANCO)
                conexao = recursos.enter_context(closing(sqlite3.connect(
                    caminho.as_uri() + "?mode=ro", uri=True,
                )))
            else:
                validar_conexao_banco(conexao, CAMINHO_BANCO)
            cursor = conexao.cursor()
            cursor.execute(
                """
                SELECT
                    affiliate_url,
                    affiliate_url_verificada,
                    affiliate_url_verificada_em,
                    affiliate_product_id,
                    affiliate_item_id,
                    affiliate_url_destino,
                    affiliate_verificacao_modo,
                    product_id,
                    item_id
                FROM main.fila_publicacao
                WHERE id = ?
                LIMIT 1
                """,
                (fila_id,),
            )
            linha = cursor.fetchone()

    except (sqlite3.Error, FileNotFoundError):
        return (
            False,
            (
                "Não foi possível consultar "
                "a prova do afiliado."
            ),
        )

    if not linha:
        return (
            False,
            "Fila não encontrada para validar o afiliado.",
        )

    (
        url_salva,
        verificada,
        verificada_em,
        affiliate_product_id,
        affiliate_item_id,
        origin_url,
        modo,
        product_id_fila,
        item_id_fila,
    ) = linha

    # Link curto salvo.
    valido, motivo = validar_link_afiliado(
        url_salva
    )

    if not valido:
        return (
            False,
            (
                "Link afiliado salvo inválido: "
                f"{motivo}"
            ),
        )

    # O link que o publicador pretende enviar precisa ser
    # exatamente o link que foi validado e salvo.
    if affiliate_url is not None:
        if str(
            affiliate_url
        ).strip() != str(
            url_salva
        ).strip():
            return (
                False,
                (
                    "O link que seria publicado não "
                    "é o mesmo link afiliado validado."
                ),
            )

    if verificada != 1:
        return (
            False,
            "affiliate_url_verificada não está marcada como 1.",
        )

    if not verificada_em:
        return (
            False,
            (
                "A prova do afiliado não possui "
                "data de verificação."
            ),
        )

    product_id_prova = normalizar_ml_id(
        affiliate_product_id
    )

    item_id_prova = normalizar_ml_id(
        affiliate_item_id
    )

    product_id_atual = normalizar_ml_id(
        product_id_fila
    )

    item_id_atual = normalizar_ml_id(
        item_id_fila
    )

    if not product_id_prova:
        return (
            False,
            "Product ID da prova do afiliado é inválido.",
        )

    if not item_id_prova:
        return (
            False,
            "Item ID da prova do afiliado é inválido.",
        )

    if not product_id_atual:
        return (
            False,
            "Product ID atual da fila é inválido.",
        )

    if not item_id_atual:
        return (
            False,
            "Item ID atual da fila é inválido.",
        )

    # Impede usar uma prova antiga/de outro produto depois de
    # alguém alterar a fila manualmente.
    if product_id_prova != product_id_atual:
        return (
            False,
            (
                "Product ID da prova não corresponde "
                "ao Product ID atual da fila."
            ),
        )

    if item_id_prova != item_id_atual:
        return (
            False,
            (
                "Item ID da prova não corresponde "
                "ao Item ID atual da fila."
            ),
        )

    if modo != MODO_PROVA_AFILIADO:
        return (
            False,
            (
                "Modo de verificação do afiliado "
                "não autorizado: "
                f"{modo}"
            ),
        )

    if not origin_url:
        return (
            False,
            "Origin URL da prova do afiliado está ausente.",
        )

    origem_ok, motivo = validar_origin_url_afiliado(
        origin_url, product_id_prova, item_id_prova,
    )
    if not origem_ok:
        return False, "Origin URL da prova incompatível: " + motivo

    # A mensagem final precisa publicar justamente o link
    # que passou por toda a validação acima.
    if mensagem is not None:
        mensagem_texto = str(
            mensagem
        )

        # O formato operacional usa URL em texto simples, separada por espaços
        # ou quebras de linha. Um prefixo de outra URL não é o link aprovado.
        if str(url_salva).strip() not in mensagem_texto.split():
            return (
                False,
                (
                    "A mensagem final não contém "
                    "o link afiliado validado."
                ),
            )

    return (
        True,
        "Prova registrada do afiliado consistente; comissão não comprovada.",
    )


# ============================================================
# TRAVA DE CONFORMIDADE MERCADO LIVRE
# ============================================================

def validar_conformidade_ml(
    affiliate_url,
    canal
):
    if not affiliate_url:
        return (
            False,
            "Link afiliado ausente."
        )

    try:
        endereco = urlparse(
            affiliate_url.strip()
        )

    except Exception:
        return (
            False,
            "Não foi possível validar o link afiliado."
        )

    dominio = (
        endereco.hostname
        or ""
    ).lower()

    dominios_ml = {
        "meli.la",
        "mercadolivre.com.br",
        "www.mercadolivre.com.br"
    }

    # A trava só bloqueia links do Mercado Livre
    # quando o destino é Telegram.
    if (
        canal.lower() == "telegram"
        and dominio in dominios_ml
    ):
        if not ml_telegram_autorizado():
            return (
                False,
                (
                    "Mercado Livre no Telegram ainda "
                    "não foi autorizado pela trava "
                    "de conformidade."
                )
            )

    return (
        True,
        "OK"
    )


# ============================================================
# TRAVA DE DESTINO
# ============================================================

def validar_destino(destino):
    autorizado = chat_id_autorizado()

    if not autorizado:
        return (
            False,
            (
                "TELEGRAM_CHAT_ID_AUTORIZADO "
                "ainda não foi configurado."
            )
        )

    if str(destino).strip() != autorizado:
        return (
            False,
            "Destino do Telegram não autorizado."
        )

    return (
        True,
        "OK"
    )


def validar_destino_publicacao(
    canal,
    destino,
):
    canal_normalizado = str(canal).strip().lower()

    if canal_normalizado == "telegram":
        return validar_destino(destino)

    if canal_normalizado == "whatsapp":
        autorizado = grupo_whatsapp_autorizado()

        if not autorizado:
            return (
                False,
                "WHATSAPP_GRUPO_AUTORIZADO ainda não foi configurado.",
            )

        if str(destino).strip() != autorizado:
            return (
                False,
                "Destino do WhatsApp não autorizado.",
            )

        return True, "OK"

    return (
        False,
        "Canal de publicação não autorizado.",
    )


# ============================================================
# ANTI-DUPLICAÇÃO
# ============================================================


def estado_controle_publicacao(
    fila_id,
    canal,
    destino,
):
    garantir_seguranca_operacional()

    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()
        cursor.execute("""
            SELECT estado
            FROM controle_publicacao
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
            LIMIT 1
        """, (
            fila_id,
            canal,
            str(destino),
        ))

        linha = cursor.fetchone()
        return linha[0] if linha else None

    finally:
        conexao.close()


def ja_foi_publicado(
    fila_id,
    canal,
    destino
):
    garantir_seguranca_operacional()

    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()

        cursor.execute("""
            SELECT 1
            FROM publicacoes_enviadas
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
            LIMIT 1
        """, (
            fila_id,
            canal,
            str(destino),
        ))

        if cursor.fetchone() is not None:
            return True

        cursor.execute("""
            SELECT estado
            FROM controle_publicacao
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
            LIMIT 1
        """, (
            fila_id,
            canal,
            str(destino),
        ))

        linha = cursor.fetchone()

        return bool(
            linha
            and linha[0] in {
                "reservada",
                "enviando",
                "confirmada",
                "incerta",
            }
        )

    finally:
        conexao.close()


# ============================================================
# LIMITADOR DE PUBLICAÇÕES
# ============================================================

def quantidade_publicada_ultima_hora(
    canal,
    destino
):
    garantir_seguranca_operacional()

    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()

        # A capacidade horária é consumida assim que a reserva é criada.
        # Falhas depois desse ponto podem ter alcançado o serviço externo,
        # portanto reservada/enviando/incerta também contam neste período.
        cursor.execute("""
        SELECT COUNT(*)
        FROM controle_publicacao
        WHERE canal = ?
          AND destino = ?
          AND estado IN (
              'reservada',
              'enviando',
              'incerta',
              'confirmada'
          )
          AND reservado_em >= datetime(
              'now',
              '-1 hour'
          )
    """, (
        canal,
        str(destino)
        ))

        return cursor.fetchone()[0]

    finally:
        conexao.close()


def validar_limite_horario(
    canal,
    destino
):
    quantidade = quantidade_publicada_ultima_hora(
        canal,
        destino
    )

    limite = max_publicacoes_hora()

    if quantidade >= limite:
        return (
            False,
            (
                "Limite de publicações por hora "
                f"atingido: {quantidade}/{limite}"
            )
        )

    return (
        True,
        "OK"
    )


# ============================================================
# RESERVA E TRANSIÇÕES ATÔMICAS
# ============================================================


def _validar_chaves_publicacao(canal, destino):
    """Reconsulta desligamento e destino também após a reserva, antes do envio."""
    canal_normalizado = str(canal).strip().lower()
    if canal != canal_normalizado or str(destino) != str(destino).strip():
        return False, "Canal ou destino não canônico; espaços e aliases não podem criar outra identidade de publicação."

    if canal_normalizado == "telegram":
        if not publicacao_ativa():
            return False, "PUBLICACAO_ATIVA está desligada."

        if modo_simulacao():
            return False, "MODO_SIMULACAO está ligado."

    elif canal_normalizado == "whatsapp":
        if not ler_booleano("WHATSAPP_PUBLICACAO_ATIVA", False):
            return False, "WHATSAPP_PUBLICACAO_ATIVA está desligada."

        if ler_booleano("WHATSAPP_MODO_SIMULACAO", True):
            return False, "WHATSAPP_MODO_SIMULACAO está ligado."

    else:
        return False, "Canal de publicação não autorizado."

    return validar_destino_publicacao(canal, destino)


def _validar_publicacao_para_reserva(
    fila_id, canal, destino, mensagem, status, affiliate_url, *, conexao=None,
):
    autorizado, motivo = _validar_chaves_publicacao(canal, destino)
    if not autorizado:
        return False, motivo

    for validador, valor in (
        (validar_status, status),
        (validar_mensagem, mensagem),
        (validar_link_afiliado, affiliate_url),
    ):
        valido, motivo = validador(valor)

        if not valido:
            return False, motivo

    valido, motivo = validar_prova_afiliado_fila(
        fila_id=fila_id,
        affiliate_url=affiliate_url,
        mensagem=mensagem,
        conexao=conexao,
    )

    if not valido:
        return False, motivo

    valido, motivo = validar_conformidade_ml(
        affiliate_url,
        canal,
    )

    if not valido:
        return False, motivo

    return validar_destino_publicacao(
        canal,
        destino,
    )


def _quantidade_reservas_ultima_hora_cursor(
    cursor,
    canal,
    destino,
):
    cursor.execute("""
        SELECT COUNT(*)
        FROM controle_publicacao
        WHERE canal = ?
          AND destino = ?
          AND estado IN (
              'reservada',
              'enviando',
              'incerta',
              'confirmada'
          )
          AND reservado_em >= datetime(
              'now',
              '-1 hour'
          )
    """, (
        canal,
        str(destino),
    ))

    return cursor.fetchone()[0]


def reservar_publicacao(
    fila_id,
    canal,
    destino,
    mensagem,
):
    """
    Reserva uma publicação após confirmação humana.

    Retorna (ok, motivo, token). O token existe somente em memória e nunca
    deve ser escrito em logs, auditoria ou console.
    """

    garantir_seguranca_operacional()

    contexto = _carregar_contexto_confirmacao(fila_id)
    if not contexto:
        return False, "Promoção não encontrada na fila.", None

    produto, status, affiliate_url, mensagem_atual = contexto
    affiliate_url_aprovada = affiliate_url
    if mensagem_atual != mensagem:
        return (
            False,
            "A mensagem foi alterada antes da confirmação humana.",
            None,
        )

    valido, motivo = _validar_publicacao_para_reserva(
        fila_id=fila_id,
        canal=canal,
        destino=destino,
        mensagem=mensagem_atual,
        status=status,
        affiliate_url=affiliate_url,
    )
    if not valido:
        return False, motivo, None

    elegivel, motivo, contexto_comercial = validar_fila_comercial(CAMINHO_BANCO, fila_id)
    if not elegivel:
        return False, motivo, None

    confirmacao_hash, motivo = _solicitar_confirmacao_humana(
        fila_id=fila_id,
        produto=produto,
        canal=canal,
        destino=destino,
        mensagem=mensagem_atual,
    )
    if not confirmacao_hash:
        return False, motivo, None

    token_reserva = _gerar_token_reserva()
    token_hash = _hash_token_reserva(token_reserva)
    hash_mensagem = gerar_hash_mensagem(mensagem)
    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)

        cursor.execute("""
            SELECT status, affiliate_url, mensagem_final
            FROM fila_publicacao
            WHERE id = ?
            LIMIT 1
        """, (fila_id,))

        fila = cursor.fetchone()

        if not fila:
            conexao.rollback()
            return False, "Promoção não encontrada na fila.", None

        status, affiliate_url, mensagem_atual = fila

        if affiliate_url != affiliate_url_aprovada:
            conexao.rollback()
            return False, "Link afiliado mudou durante a confirmação humana; exige nova aprovação.", None

        if mensagem_atual != mensagem:
            conexao.rollback()
            return (
                False,
                "A mensagem foi alterada depois da confirmação humana.",
                None,
            )

        if confirmacao_hash != _hash_confirmacao_humana(
            fila_id,
            canal,
            destino,
            gerar_hash_mensagem(mensagem_atual),
        ):
            conexao.rollback()
            return False, "Confirmação humana não corresponde ao envio atual.", None

        valido, motivo = _validar_publicacao_para_reserva(
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            mensagem=mensagem_atual,
            status=status,
            affiliate_url=affiliate_url,
            conexao=conexao,
        )

        if not valido:
            conexao.rollback()
            return False, motivo, None

        elegivel, motivo, contexto_atual = validar_fila_comercial(CAMINHO_BANCO, fila_id, conexao=conexao)
        if not elegivel or contexto_atual != contexto_comercial:
            conexao.rollback()
            return False, motivo if not elegivel else "Contexto comercial mudou após a aprovação humana.", None

        # Dados antigos podem conter aliases que o índice BINARY distingue.
        # Detectar sem normalizar/apagar registros e sem ignorar seu bloqueio.
        for tabela in ("controle_publicacao", "publicacoes_enviadas"):
            for canal_salvo, destino_salvo in cursor.execute(
                f"SELECT canal, destino FROM {tabela} WHERE fila_id = ?", (fila_id,),
            ):
                if (canal_salvo.strip().lower() == canal and destino_salvo.strip() == str(destino)
                        and (canal_salvo != canal or destino_salvo != str(destino))):
                    conexao.rollback()
                    return False, "Identidade legada não canônica exige revisão manual antes de outra reserva.", None

        cursor.execute("""
            SELECT 1
            FROM publicacoes_enviadas
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
            LIMIT 1
        """, (
            fila_id,
            canal,
            str(destino),
        ))

        if cursor.fetchone() is not None:
            conexao.rollback()
            return False, "Essa promoção já foi confirmada como publicada.", None

        cursor.execute("""
            SELECT estado
            FROM controle_publicacao
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
            LIMIT 1
        """, (
            fila_id,
            canal,
            str(destino),
        ))

        controle = cursor.fetchone()

        if controle:
            estado = controle[0]

            if estado == "confirmada":
                conexao.rollback()
                return False, "Essa promoção já foi confirmada como publicada.", None

            if estado == "incerta":
                conexao.rollback()
                return (
                    False,
                    "Publicação com resultado incerto exige reconciliação humana.",
                    None,
                )

            if estado in {"reservada", "enviando"}:
                conexao.rollback()
                return (
                    False,
                    "Já existe uma reserva ativa para esta publicação.",
                    None,
                )

        quantidade = _quantidade_reservas_ultima_hora_cursor(
            cursor,
            canal,
            destino,
        )

        limite = max_publicacoes_hora()

        if quantidade >= limite:
            conexao.rollback()
            return (
                False,
                f"Limite de publicações por hora atingido: {quantidade}/{limite}",
                None,
            )

        if controle:
            cursor.execute("""
                UPDATE controle_publicacao
                SET estado = 'reservada',
                    token_hash = ?,
                    hash_mensagem = ?,
                    confirmacao_hash = ?,
                    confirmado_humanamente_em = CURRENT_TIMESTAMP,
                    tentativas = tentativas + 1,
                    reservado_em = CURRENT_TIMESTAMP,
                    envio_iniciado_em = NULL,
                    confirmado_em = NULL,
                    atualizado_em = CURRENT_TIMESTAMP,
                    mensagem_id = NULL,
                    motivo_ultimo_estado = 'Reserva criada após nova confirmação humana.'
                WHERE fila_id = ?
                  AND canal = ?
                  AND destino = ?
                  AND estado = 'cancelada_sem_envio'
            """, (
                token_hash,
                hash_mensagem,
                confirmacao_hash,
                fila_id,
                canal,
                str(destino),
            ))

            if cursor.rowcount != 1:
                raise RuntimeError(
                    "A reserva deixou de estar disponível durante a transação."
                )

        else:
            cursor.execute("""
                INSERT INTO controle_publicacao (
                    fila_id,
                    canal,
                    destino,
                    estado,
                    token_hash,
                    hash_mensagem,
                    confirmacao_hash,
                    tentativas,
                    reservado_em,
                    confirmado_humanamente_em,
                    atualizado_em,
                    motivo_ultimo_estado
                )
                VALUES (?, ?, ?, 'reservada', ?, ?, ?, 1,
                        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                        'Reserva criada após confirmação humana.')
            """, (
                fila_id,
                canal,
                str(destino),
                token_hash,
                hash_mensagem,
                confirmacao_hash,
            ))

        _registrar_auditoria_cursor(
            cursor,
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            acao="publicacao_reservada",
            motivo="Reserva atômica criada após confirmação humana.",
            mensagem=mensagem,
        )

        conexao.commit()
        instante = time.monotonic()
        with _LOCK_CONTEXTOS_COMERCIAIS:
            for chave, vinculo in list(_CONTEXTOS_COMERCIAIS_APROVADOS.items()):
                if instante - vinculo[1] > 900:
                    _CONTEXTOS_COMERCIAIS_APROVADOS.pop(chave, None)
            _CONTEXTOS_COMERCIAIS_APROVADOS[_chave_contexto_comercial(fila_id, canal, destino, token_hash)] = (
                contexto_comercial, instante, affiliate_url_aprovada, os.getpid(),
            )
        return True, "Reserva criada.", token_reserva

    except sqlite3.Error:
        conexao.rollback()
        return False, "Não foi possível persistir a reserva de publicação.", None

    except Exception:
        conexao.rollback()
        raise

    finally:
        conexao.close()


def iniciar_envio_publicacao(
    fila_id,
    canal,
    destino,
    token_reserva,
    mensagem=None,
    bloqueio=None,
):
    """Confirma no banco que a próxima ação será externa."""

    if not _validar_bloqueio_ativo(
        bloqueio,
        fila_id,
        canal,
        destino,
    ):
        return False, "Bloqueio exclusivo da publicação não está ativo."

    token_hash = _hash_token_reserva(token_reserva)

    if not token_hash:
        return False, "Token de reserva inválido."

    garantir_seguranca_operacional()
    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)
        elegivel, motivo = _validar_contexto_comercial_reservado(conexao, fila_id, canal, destino, token_hash, mensagem)
        if not elegivel:
            conexao.rollback()
            return False, motivo
        cursor.execute("""
            UPDATE controle_publicacao
            SET estado = 'enviando',
                envio_iniciado_em = CURRENT_TIMESTAMP,
                atualizado_em = CURRENT_TIMESTAMP,
                motivo_ultimo_estado = 'Envio externo iniciado.'
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
              AND estado = 'reservada'
              AND token_hash = ?
        """, (
            fila_id,
            canal,
            str(destino),
            token_hash,
        ))

        if cursor.rowcount != 1:
            conexao.rollback()
            return False, "Reserva inválida, expirada ou já utilizada."

        _registrar_auditoria_cursor(
            cursor,
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            acao="publicacao_envio_iniciado",
            motivo="Estado enviando persistido antes da chamada externa.",
            mensagem=mensagem,
        )
        conexao.commit()
        return True, "Envio autorizado para esta reserva."

    except sqlite3.Error:
        conexao.rollback()
        return False, "Não foi possível persistir o início do envio."

    finally:
        conexao.close()


def validar_autorizacao_envio(
    fila_id,
    canal,
    destino,
    token_reserva,
    bloqueio,
    mensagem=None,
    *,
    consumir=False,
):
    """Confere a autorização; transportes exigem consumir=True antes de agir.

    O vínculo em memória é retirado uma única vez sob mutex, sem restauração
    após falhas. O estado enviando já persistido bloqueia outras reservas;
    reinícios perdem todos os vínculos e exigem reconciliação, nunca reenvio.
    A consulta padrão continua somente leitura para os chamadores existentes.
    """

    if consumir and mensagem is None:
        return False, "Consumo da autorização exige a mensagem exata."

    if not _validar_bloqueio_ativo(
        bloqueio,
        fila_id,
        canal,
        destino,
    ):
        return False, "Bloqueio exclusivo da publicação não está ativo."

    token_hash = _hash_token_reserva(token_reserva)
    if not token_hash:
        return False, "Token de reserva inválido."

    garantir_seguranca_operacional()
    conexao = _abrir_conexao_publicacao()
    try:
        conexao.execute("BEGIN")
        linha = conexao.execute("""
            SELECT 1
            FROM controle_publicacao
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
              AND estado = 'enviando'
              AND token_hash = ?
            LIMIT 1
        """, (
            fila_id,
            canal,
            str(destino),
            token_hash,
        )).fetchone()
        if linha is None:
            return False, "Reserva não está autorizada para envio externo."
        valido, motivo = _validar_contexto_comercial_reservado(conexao, fila_id, canal, destino, token_hash, mensagem)
        if not valido or not consumir:
            return valido, motivo
        with _LOCK_CONTEXTOS_COMERCIAIS:
            vinculo = _CONTEXTOS_COMERCIAIS_APROVADOS.pop(
                _chave_contexto_comercial(fila_id, canal, destino, token_hash), None,
            )
        if vinculo is None or time.monotonic() - vinculo[1] > 900 or vinculo[3] != os.getpid():
            return False, "Autorização de transporte já consumida, vencida ou indisponível."
        return True, "Autorização consumida para uma única tentativa de transporte."
    finally:
        conexao.close()


def cancelar_reserva_publicacao(
    fila_id,
    canal,
    destino,
    token_reserva,
    motivo,
    mensagem=None,
):
    """Cancela somente uma reserva que comprovadamente não iniciou envio."""

    token_hash = _hash_token_reserva(token_reserva)

    if not token_hash:
        return False, "Token de reserva inválido."

    garantir_seguranca_operacional()
    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)
        cursor.execute("""
            UPDATE controle_publicacao
            SET estado = 'cancelada_sem_envio',
                token_hash = NULL,
                atualizado_em = CURRENT_TIMESTAMP,
                motivo_ultimo_estado = ?
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
              AND estado = 'reservada'
              AND token_hash = ?
        """, (
            motivo,
            fila_id,
            canal,
            str(destino),
            token_hash,
        ))

        if cursor.rowcount != 1:
            conexao.rollback()
            return False, "A reserva não pode mais ser cancelada."

        _registrar_auditoria_cursor(
            cursor,
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            acao="publicacao_cancelada_sem_envio",
            motivo=motivo,
            mensagem=mensagem,
        )
        conexao.commit()
        return True, "Reserva cancelada sem envio externo."

    except sqlite3.Error:
        conexao.rollback()
        return False, "Não foi possível cancelar a reserva."

    finally:
        conexao.close()


def marcar_publicacao_incerta(
    fila_id,
    canal,
    destino,
    token_reserva,
    motivo,
    mensagem=None,
    bloqueio=None,
):
    """Bloqueia reenvio automático após qualquer resultado externo incerto."""

    if not _validar_bloqueio_ativo(
        bloqueio,
        fila_id,
        canal,
        destino,
    ):
        return False, "Bloqueio exclusivo da publicação não está ativo."

    token_hash = _hash_token_reserva(token_reserva)

    if not token_hash:
        return False, "Token de reserva inválido."

    try:
        garantir_seguranca_operacional()
        conexao = _abrir_conexao_publicacao()
    except (RuntimeError, sqlite3.Error) as erro:
        # Não gravar através de um esquema inseguro após o envio externo.
        # O estado enviando persistido continua impedindo qualquer reenvio.
        return False, f"Reconciliação manual necessária; estado de envio preservado: {erro}"

    try:
        cursor = conexao.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)
        cursor.execute("""
            UPDATE controle_publicacao
            SET estado = 'incerta',
                token_hash = NULL,
                atualizado_em = CURRENT_TIMESTAMP,
                motivo_ultimo_estado = ?
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
              AND estado = 'enviando'
              AND token_hash = ?
        """, (
            motivo,
            fila_id,
            canal,
            str(destino),
            token_hash,
        ))

        if cursor.rowcount != 1:
            conexao.rollback()
            return False, "A reserva não estava em envio para marcar incerteza."

        _registrar_auditoria_cursor(
            cursor,
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            acao="publicacao_incerta",
            motivo=motivo,
            mensagem=mensagem,
        )
        conexao.commit()
        return True, "Publicação marcada como incerta."

    except sqlite3.Error:
        conexao.rollback()
        return False, "Não foi possível persistir o resultado incerto."

    except RuntimeError as erro:
        conexao.rollback()
        return False, f"Reconciliação manual necessária; estado de envio preservado: {erro}"

    finally:
        conexao.close()


def confirmar_publicacao(
    fila_id,
    canal,
    destino,
    token_reserva,
    mensagem,
    mensagem_id=None,
    bloqueio=None,
):
    """Persiste sucesso externo e status da fila em uma única transação."""

    if not _validar_bloqueio_ativo(
        bloqueio,
        fila_id,
        canal,
        destino,
    ):
        return False, "Bloqueio exclusivo da publicação não está ativo."

    token_hash = _hash_token_reserva(token_reserva)

    if not token_hash:
        return False, "Token de reserva inválido."

    try:
        garantir_seguranca_operacional()
        conexao = _abrir_conexao_publicacao()
    except (RuntimeError, sqlite3.Error) as erro:
        return False, f"Confirmação bloqueada; resultado externo requer reconciliação: {erro}"

    try:
        cursor = conexao.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)
        cursor.execute("""
            SELECT hash_mensagem
            FROM controle_publicacao
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
              AND estado = 'enviando'
              AND token_hash = ?
            LIMIT 1
        """, (
            fila_id,
            canal,
            str(destino),
            token_hash,
        ))

        linha = cursor.fetchone()

        if not linha or linha[0] != gerar_hash_mensagem(mensagem):
            conexao.rollback()
            return False, "Reserva inválida para confirmação."

        cursor.execute("""
            INSERT INTO publicacoes_enviadas (
                fila_id,
                canal,
                destino,
                hash_mensagem,
                mensagem_id
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            fila_id,
            canal,
            str(destino),
            linha[0],
            str(mensagem_id) if mensagem_id is not None else None,
        ))

        cursor.execute("""
            UPDATE fila_publicacao
            SET status = 'publicado'
            WHERE id = ?
              AND status = 'mensagem_pronta'
        """, (fila_id,))

        if cursor.rowcount != 1:
            raise RuntimeError(
                "A fila mudou antes da confirmação local do envio."
            )

        cursor.execute("""
            UPDATE controle_publicacao
            SET estado = 'confirmada',
                token_hash = NULL,
                confirmado_em = CURRENT_TIMESTAMP,
                atualizado_em = CURRENT_TIMESTAMP,
                mensagem_id = ?,
                motivo_ultimo_estado = 'Envio externo confirmado e persistido.'
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
              AND estado = 'enviando'
              AND token_hash = ?
        """, (
            str(mensagem_id) if mensagem_id is not None else None,
            fila_id,
            canal,
            str(destino),
            token_hash,
        ))

        if cursor.rowcount != 1:
            raise RuntimeError(
                "Não foi possível confirmar o controle da publicação."
            )

        _registrar_auditoria_cursor(
            cursor,
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            acao="publicacao_confirmada",
            motivo="Resposta externa confirmada e persistida.",
            mensagem=mensagem,
        )
        conexao.commit()
        return True, "Publicação confirmada."

    except sqlite3.Error:
        conexao.rollback()
        return False, "Não foi possível persistir a confirmação do envio."

    except RuntimeError as erro:
        conexao.rollback()
        return False, f"Confirmação bloqueada; resultado externo requer reconciliação: {erro}"

    except Exception:
        conexao.rollback()
        return False, "Não foi possível concluir a confirmação local do envio."

    finally:
        conexao.close()


def reconciliar_publicacoes_interrompidas(
    idade_minima_minutos=15,
):
    """
    Reconciliação explícita para uso após interrupção confirmada do processo.

    Nunca dispara envios. Reservas antigas são canceladas porque o envio não
    havia iniciado; envios interrompidos tornam-se incertos e exigem revisão
    humana antes de qualquer nova tentativa.
    """

    try:
        idade = max(0, int(idade_minima_minutos))
    except (TypeError, ValueError):
        return False, "Idade mínima inválida.", None

    garantir_seguranca_operacional()
    modificador = f"-{idade} minutes"
    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()
        candidatos = cursor.execute("""
            SELECT fila_id, canal, destino, estado
            FROM controle_publicacao
            WHERE estado IN ('reservada', 'enviando')
              AND atualizado_em <= datetime('now', ?)
        """, (modificador,)).fetchall()
    except sqlite3.Error:
        return False, "Não foi possível listar publicações para reconciliação.", None
    finally:
        conexao.close()

    resultado = {
        "reservadas_canceladas": 0,
        "envios_incerto": 0,
        "bloqueios_ativos": 0,
    }

    for fila_id, canal, destino, estado in candidatos:
        try:
            bloqueio = adquirir_bloqueio_publicacao(
                fila_id,
                canal,
                destino,
            )
        except BloqueioPublicacaoOcupado:
            # Um processo ainda detém esta publicação; não há evidência de
            # interrupção e portanto a reconciliação conservadora não toca
            # no estado nem invalida seu token.
            resultado["bloqueios_ativos"] += 1
            continue

        try:
            conexao = _abrir_conexao_publicacao()
            try:
                cursor = conexao.cursor()
                cursor.execute("BEGIN IMMEDIATE")
                garantir_seguranca_operacional(conexao=conexao)

                if estado == "reservada":
                    novo_estado = "cancelada_sem_envio"
                    acao = "reserva_cancelada_reconciliacao"
                    motivo = "Reserva antiga cancelada em reconciliação explícita."
                    contador = "reservadas_canceladas"
                else:
                    novo_estado = "incerta"
                    acao = "publicacao_incerta_reconciliacao"
                    motivo = "Processo interrompido após início de envio."
                    contador = "envios_incerto"

                cursor.execute(f"""
                    UPDATE controle_publicacao
                    SET estado = ?,
                        token_hash = NULL,
                        atualizado_em = CURRENT_TIMESTAMP,
                        motivo_ultimo_estado = ?
                    WHERE fila_id = ?
                      AND canal = ?
                      AND destino = ?
                      AND estado = ?
                      AND atualizado_em <= datetime('now', ?)
                """, (
                    novo_estado,
                    motivo,
                    fila_id,
                    canal,
                    destino,
                    estado,
                    modificador,
                ))

                if cursor.rowcount == 1:
                    _registrar_auditoria_cursor(
                        cursor,
                        fila_id=fila_id,
                        canal=canal,
                        destino=destino,
                        acao=acao,
                        motivo=motivo,
                    )
                    resultado[contador] += 1

                conexao.commit()
            except Exception:
                conexao.rollback()
                raise
            finally:
                conexao.close()
        except sqlite3.Error:
            return False, "Não foi possível reconciliar publicações interrompidas.", None
        finally:
            bloqueio.liberar()

    return (
        True,
        "Reconciliação concluída sem qualquer envio externo.",
        resultado,
    )


def reconciliar_publicacao_incerta(
    fila_id,
    canal,
    destino,
    decisao,
    confirmacao_humana,
    motivo,
    mensagem=None,
    mensagem_id=None,
):
    """
    Resolve uma incerteza somente após revisão humana fora do sistema.

    Não é chamada pelos publicadores. "confirmar_envio" registra uma mensagem
    que o operador verificou externamente; "liberar_nova_tentativa" exige
    prova humana de que nada foi enviado e ainda exigirá um novo PUBLICAR.
    """

    decisoes = {
        "confirmar_envio": "CONFIRMAR_ENVIO_INCERTO",
        "liberar_nova_tentativa": "LIBERAR_INCERTA",
    }

    esperado = decisoes.get(decisao)

    if not esperado or confirmacao_humana != esperado:
        return False, "Reconciliação humana não confirmada."

    if not isinstance(motivo, str) or len(motivo.strip()) < 10:
        return False, "A reconciliação exige um motivo humano registrado."

    garantir_seguranca_operacional()
    conexao = _abrir_conexao_publicacao()

    try:
        cursor = conexao.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)
        cursor.execute("""
            SELECT hash_mensagem
            FROM controle_publicacao
            WHERE fila_id = ?
              AND canal = ?
              AND destino = ?
              AND estado = 'incerta'
            LIMIT 1
        """, (
            fila_id,
            canal,
            str(destino),
        ))

        linha = cursor.fetchone()

        if not linha:
            conexao.rollback()
            return False, "Não há publicação incerta para reconciliar."

        hash_mensagem = linha[0]

        if mensagem is not None and gerar_hash_mensagem(mensagem) != hash_mensagem:
            conexao.rollback()
            return False, "A mensagem informada não corresponde à reserva incerta."

        if decisao == "confirmar_envio":
            cursor.execute("""
                INSERT INTO publicacoes_enviadas (
                    fila_id,
                    canal,
                    destino,
                    hash_mensagem,
                    mensagem_id
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                fila_id,
                canal,
                str(destino),
                hash_mensagem,
                str(mensagem_id) if mensagem_id is not None else None,
            ))

            cursor.execute("""
                UPDATE fila_publicacao
                SET status = 'publicado'
                WHERE id = ?
                  AND status IN ('mensagem_pronta', 'publicado')
            """, (fila_id,))

            if cursor.rowcount != 1:
                raise RuntimeError(
                    "A fila não está em estado compatível com confirmação humana."
                )

            cursor.execute("""
                UPDATE controle_publicacao
                SET estado = 'confirmada',
                    token_hash = NULL,
                    confirmado_em = CURRENT_TIMESTAMP,
                    atualizado_em = CURRENT_TIMESTAMP,
                    mensagem_id = ?,
                    motivo_ultimo_estado = ?
                WHERE fila_id = ?
                  AND canal = ?
                  AND destino = ?
                  AND estado = 'incerta'
            """, (
                str(mensagem_id) if mensagem_id is not None else None,
                motivo.strip(),
                fila_id,
                canal,
                str(destino),
            ))

            acao = "publicacao_incerta_confirmada_humanamente"

        else:
            cursor.execute("""
                UPDATE controle_publicacao
                SET estado = 'cancelada_sem_envio',
                    token_hash = NULL,
                    atualizado_em = CURRENT_TIMESTAMP,
                    motivo_ultimo_estado = ?
                WHERE fila_id = ?
                  AND canal = ?
                  AND destino = ?
                  AND estado = 'incerta'
            """, (
                motivo.strip(),
                fila_id,
                canal,
                str(destino),
            ))

            acao = "publicacao_incerta_liberada_humanamente"

        _registrar_auditoria_cursor(
            cursor,
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            acao=acao,
            motivo=motivo.strip(),
            mensagem=mensagem,
        )
        conexao.commit()
        return True, "Reconciliação humana concluída."

    except sqlite3.Error:
        conexao.rollback()
        return False, "Não foi possível concluir a reconciliação humana."

    except Exception:
        conexao.rollback()
        return False, "Reconciliação humana interrompida por estado incompatível."

    finally:
        conexao.close()


def registrar_envio_confirmado(
    fila_id,
    canal,
    destino,
    mensagem,
    mensagem_id=None,
    token_reserva=None,
    bloqueio=None,
):
    """Compatibilidade segura: confirmação exige reserva válida."""

    return confirmar_publicacao(
        fila_id=fila_id,
        canal=canal,
        destino=destino,
        token_reserva=token_reserva,
        mensagem=mensagem,
        mensagem_id=mensagem_id,
        bloqueio=bloqueio,
    )


# ============================================================
# VALIDAÇÃO COMPLETA
# ============================================================

def validar_publicacao_real(
    fila_id,
    status,
    mensagem,
    affiliate_url,
    canal,
    destino
):
    # --------------------------------------------------------
    # TRAVA 1 - PUBLICAÇÃO GERAL
    # --------------------------------------------------------

    if not publicacao_ativa():
        return (
            False,
            "PUBLICACAO_ATIVA está desligada."
        )

    # --------------------------------------------------------
    # TRAVA 2 - SIMULAÇÃO
    # --------------------------------------------------------

    if modo_simulacao():
        return (
            False,
            "MODO_SIMULACAO está ligado."
        )

    # --------------------------------------------------------
    # TRAVA 3 - STATUS
    # --------------------------------------------------------

    valido, motivo = validar_status(
        status
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 4 - MENSAGEM
    # --------------------------------------------------------

    valido, motivo = validar_mensagem(
        mensagem
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 5 - LINK AFILIADO
    # --------------------------------------------------------

    valido, motivo = validar_link_afiliado(
        affiliate_url
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 6 - PROVA FORTE DO AFILIADO
    # --------------------------------------------------------

    valido, motivo = validar_prova_afiliado_fila(
        fila_id=fila_id,
        affiliate_url=affiliate_url,
        mensagem=mensagem,
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 7 - CONFORMIDADE MERCADO LIVRE
    # --------------------------------------------------------

    valido, motivo = validar_conformidade_ml(
        affiliate_url,
        canal
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 8 - DESTINO AUTORIZADO
    # --------------------------------------------------------

    valido, motivo = validar_destino(
        destino
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 9 - ANTI-DUPLICAÇÃO
    # --------------------------------------------------------

    if ja_foi_publicado(
        fila_id,
        canal,
        destino
    ):
        return (
            False,
            "Essa promoção já foi publicada."
        )

    # --------------------------------------------------------
    # TRAVA 10 - LIMITE POR HORA
    # --------------------------------------------------------

    valido, motivo = validar_limite_horario(
        canal,
        destino
    )

    if not valido:
        return (
            False,
            motivo
        )

    elegivel, motivo, _ = validar_fila_comercial(CAMINHO_BANCO, fila_id)
    return elegivel, motivo if not elegivel else "Publicação autorizada."


# ============================================================
# TESTE LOCAL
# ============================================================

def executar_teste():
    garantir_seguranca_operacional()

    print(
        "\nCAMADA DE SEGURANÇA\n"
    )

    print(
        "Modo simulação:",
        modo_simulacao()
    )

    print(
        "Publicação real ativa:",
        publicacao_ativa()
    )

    print(
        "ML Telegram autorizado:",
        ml_telegram_autorizado()
    )

    print(
        "Limite por hora:",
        max_publicacoes_hora()
    )

    print(
        "Domínios permitidos:",
        ", ".join(
            sorted(
                dominios_permitidos()
            )
        )
    )

    if chat_id_autorizado():
        print(
            "Destino autorizado: configurado"
        )

    else:
        print(
            "Destino autorizado: ainda não configurado"
        )

    print()

    # O estado seguro por padrão
    if (
        modo_simulacao()
        and not publicacao_ativa()
        and not ml_telegram_autorizado()
    ):
        print(
            "✅ ENVIO REAL BLOQUEADO."
        )

        print(
            "🔒 MODO_SIMULACAO está ligado."
        )

        print(
            "🔒 PUBLICACAO_ATIVA está desligada."
        )

        print(
            "🔒 ML_TELEGRAM_AUTORIZADO está desligado."
        )

    else:
        print(
            "⚠️ As configurações não estão "
            "no modo mais seguro."
        )


if __name__ == "__main__":
    executar_teste()

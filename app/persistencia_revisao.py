"""Armazenamento dedicado da revisão declarada; sem configuração ou publicação."""
from contextlib import closing, contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3
import sys


_MARCA = b"BOT_PROMOCOES_REVISAO_MANUAL_V1\n"
_APP_ID = 0x42505256
_SQL = """CREATE TABLE candidatos (
    id INTEGER PRIMARY KEY CHECK(id > 0),
    chave TEXT NOT NULL UNIQUE,
    registro TEXT NOT NULL
)"""
_SQL_PREVIAS = """CREATE TABLE preparacoes (
    candidato_id INTEGER NOT NULL REFERENCES candidatos(id) ON DELETE RESTRICT,
    canal TEXT NOT NULL,
    destino TEXT NOT NULL,
    registro TEXT NOT NULL,
    PRIMARY KEY(candidato_id,canal,destino)
)"""
_SQL_ASSISTIDA = """CREATE TABLE envios_assistidos (
    item_id TEXT NOT NULL,
    canal TEXT NOT NULL CHECK(canal = 'telegram'),
    candidato_id INTEGER NOT NULL REFERENCES candidatos(id) ON DELETE RESTRICT,
    estado TEXT NOT NULL CHECK(estado IN ('CONFERIDA','ENVIANDO','CONFIRMADA','INCERTA','BLOQUEADA')),
    registro TEXT NOT NULL,
    PRIMARY KEY(item_id,canal)
)"""
_SQL_CONFIG_ASSISTIDA = """CREATE TABLE configuracao_assistida (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    registro TEXT NOT NULL
)"""
MAX_BYTES = 1024 * 1024
MAX_CANDIDATOS = 1000


def carregar_json_publico(conteudo):
    """JSON público limitado, com floats de preços, sem duplicatas/NaN/Infinity."""
    def pares(valores):
        if len(valores) != len(dict(valores)):
            raise ValueError("json_publico_invalido")
        return dict(valores)
    def invalido(_):
        raise ValueError("json_publico_invalido")
    try:
        if isinstance(conteudo, str):
            conteudo = conteudo.encode("utf-8")
        if not isinstance(conteudo, bytes) or len(conteudo) > MAX_BYTES:
            raise ValueError()
        objeto = json.loads(conteudo.decode("utf-8-sig"), object_pairs_hook=pares, parse_constant=invalido)
        if not isinstance(objeto, dict):
            raise ValueError()
        pilha, visitados = [(objeto, 0)], 0
        while pilha:
            valor, nivel = pilha.pop()
            visitados += 1
            if nivel > 16 or visitados > 50000 or isinstance(valor, float) and not math.isfinite(valor):
                raise ValueError()
            filhos = valor.values() if isinstance(valor, dict) else valor if isinstance(valor, list) else ()
            pilha.extend((v, nivel + 1) for v in filhos)
        return objeto
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ValueError("json_publico_invalido") from None


def _sem_coleta_ativa():
    perfil = sys.modules.get("perfil_coleta")
    if perfil is not None:
        obter = getattr(perfil, "obter_perfil", None)
        if not callable(obter) or obter() is not None:
            raise ValueError("revisao_durante_coleta_bloqueada")


def _arquivo_regular(caminho, *, ausente=False):
    if caminho.is_symlink() or caminho.is_junction():
        raise ValueError("arquivo_revisao_inseguro")
    if not caminho.exists():
        if ausente:
            return
        raise ValueError("arquivo_revisao_ausente")
    if not caminho.is_file() or caminho.stat().st_nlink != 1:
        raise ValueError("arquivo_revisao_inseguro")


class RepositorioRevisao:
    """Só abre seu nome fixo e um banco previamente marcado como revisão."""
    def __init__(self, diretorio):
        _sem_coleta_ativa()
        raiz = Path(diretorio).absolute()
        if (raiz.name.casefold() != "revisao_manual" or
                any(p.casefold() in {"data", ".git", ".env", "backups", "logs"} for p in raiz.parts)):
            raise ValueError("diretorio_deve_ser_exclusivo_revisao_manual")
        for parte in (raiz, *raiz.parents):
            if parte.is_symlink() or parte.is_junction():
                raise ValueError("diretorio_revisao_inseguro")
        self.raiz = raiz.resolve()
        self.banco = self.raiz / "revisao_manual.sqlite3"
        self.marcador = self.raiz / ".revisao-manual-v1"
        self.raiz.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._arquivos_seguros()
        if self.banco.exists() or self.marcador.exists():
            self._conferir_marca()  # Antes de abrir qualquer banco existente.
        else:
            # Exclusividade evita que duas inicializações sobrescrevam dados.
            with os.fdopen(os.open(self.banco, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"):
                pass
            with closing(sqlite3.connect(self.banco.as_uri() + "?mode=rw", uri=True, timeout=5)) as con:
                with con:
                    con.execute("BEGIN IMMEDIATE")
                    con.execute(_SQL)
                    con.execute(f"PRAGMA application_id={_APP_ID}")
                    con.execute("PRAGMA user_version=1")
            with os.fdopen(os.open(self.marcador, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as arq:
                arq.write(_MARCA)
                arq.flush()
                os.fsync(arq.fileno())
        info = self.banco.stat()
        self._identidade = (info.st_dev, info.st_ino)
        with self.transacao():
            pass

    def _arquivos_seguros(self):
        for caminho in (self.banco, self.marcador, *(Path(str(self.banco) + s) for s in ("-wal", "-shm", "-journal"))):
            _arquivo_regular(caminho, ausente=True)

    def _conferir_marca(self):
        _arquivo_regular(self.banco)
        _arquivo_regular(self.marcador)
        if self.marcador.stat().st_size != len(_MARCA):
            raise ValueError("marcador_revisao_invalido")
        with self.marcador.open("rb") as arq:
            if arq.read(len(_MARCA) + 1) != _MARCA:
                raise ValueError("marcador_revisao_invalido")

    def _validar_esquema(self, con):
        papel = (con.execute("PRAGMA main.application_id").fetchone()[0],
                 con.execute("PRAGMA main.user_version").fetchone()[0])
        objetos = con.execute("SELECT name,type,sql FROM main.sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name").fetchall()
        esperados = [("candidatos", "table", _SQL)]
        if papel == (_APP_ID, 4):
            esperados.append(("configuracao_assistida", "table", _SQL_CONFIG_ASSISTIDA))
        if papel in {(_APP_ID, 3), (_APP_ID, 4)}:
            esperados.append(("envios_assistidos", "table", _SQL_ASSISTIDA))
        if papel in {(_APP_ID, 2), (_APP_ID, 3), (_APP_ID, 4)}:
            esperados.append(("preparacoes", "table", _SQL_PREVIAS))
        if papel not in {(_APP_ID, 1), (_APP_ID, 2), (_APP_ID, 3), (_APP_ID, 4)} or objetos != esperados:
            raise ValueError("esquema_da_revisao_incompativel")

    @contextmanager
    def transacao(self, *, escrever=False):
        _sem_coleta_ativa()
        self._arquivos_seguros()
        self._conferir_marca()
        info = self.banco.stat()
        if (info.st_dev, info.st_ino) != self._identidade:
            raise ValueError("arquivo_revisao_substituido")
        with closing(sqlite3.connect(self.banco.as_uri() + "?mode=rw", uri=True, timeout=10)) as con:
            try:
                con.execute("PRAGMA foreign_keys=ON")
                con.execute("BEGIN IMMEDIATE" if escrever else "BEGIN")
                self._validar_esquema(con)
                yield con
                if escrever:
                    con.commit()
            except BaseException:
                con.rollback()
                raise

    def habilitar_preparacoes(self):
        """Evolução aditiva somente do banco dedicado, após validar o formato v1."""
        with self.transacao(escrever=True) as con:
            if con.execute("PRAGMA main.user_version").fetchone()[0] == 1:
                con.execute(_SQL_PREVIAS)
                con.execute("PRAGMA user_version=2")
            self._validar_esquema(con)

    def ler_preparacao(self, con, id, canal, destino):
        linha = con.execute("SELECT registro FROM main.preparacoes WHERE candidato_id=? AND canal=? AND destino=?",
                            (id, canal, destino)).fetchone()
        return carregar_json_publico(linha[0]) if linha else None

    def habilitar_assistida(self):
        self.habilitar_preparacoes()
        with self.transacao(escrever=True) as con:
            if con.execute("PRAGMA main.user_version").fetchone()[0] == 2:
                con.execute(_SQL_ASSISTIDA)
                con.execute("PRAGMA user_version=3")
            if con.execute("PRAGMA main.user_version").fetchone()[0] == 3:
                con.execute(_SQL_CONFIG_ASSISTIDA)
                con.execute("PRAGMA user_version=4")
            self._validar_esquema(con)

    def exigir_sem_envio_assistido(self, con, item_id):
        if con.execute("PRAGMA main.user_version").fetchone()[0] in (3, 4):
            if con.execute("""SELECT 1 FROM envios_assistidos WHERE item_id=?
                AND estado IN ('ENVIANDO','CONFIRMADA','INCERTA')""", (item_id,)).fetchone():
                raise ValueError("anuncio_assistido_ja_consumido_ou_incerto")

    def salvar_preparacao(self, con, registro):
        con.execute("""INSERT INTO main.preparacoes(candidato_id,canal,destino,registro) VALUES(?,?,?,?)
            ON CONFLICT(candidato_id,canal,destino) DO UPDATE SET registro=excluded.registro""",
            (registro["id"], registro["canal"], registro["destino"],
             json.dumps(registro, ensure_ascii=True, sort_keys=True, allow_nan=False)))

    def carregar(self, con):
        linhas = con.execute("SELECT id,chave,registro FROM main.candidatos ORDER BY id LIMIT ?",
                             (MAX_CANDIDATOS + 1,)).fetchall()
        if len(linhas) > MAX_CANDIDATOS:
            raise ValueError("limite_candidatos_revisao")
        return {id: (chave, carregar_json_publico(texto)) for id, chave, texto in linhas}

    def salvar(self, con, anteriores, registros, chave):
        if len(registros) > MAX_CANDIDATOS:
            raise ValueError("limite_candidatos_revisao")
        for id, registro in registros.items():
            if id in anteriores and registro == anteriores[id][1]:
                continue
            texto = json.dumps(registro, ensure_ascii=True, sort_keys=True, allow_nan=False)
            if len(texto.encode("utf-8")) > MAX_BYTES:
                raise ValueError("registro_revisao_muito_grande")
            con.execute("""INSERT INTO main.candidatos(id,chave,registro) VALUES(?,?,?)
                ON CONFLICT(id) DO UPDATE SET chave=excluded.chave,registro=excluded.registro""",
                (id, chave(registro["oferta"]), texto))

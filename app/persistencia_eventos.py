"""Armazenamento isolado de diagnósticos e pendências da recepção do Plano B."""

from contextlib import closing, contextmanager
from itertools import islice
import json
import os
from pathlib import Path
import sqlite3
import unicodedata

from interpretar_ofertas import _SENSIVEL
from persistencia_revisao import _arquivo_regular, carregar_json_publico
from receptor_ofertas import MAX_EVENTOS, ReceptorOfertas, _id_externo, _resultado


_APP_ID = 0x42504556
_MAX_METADADOS = 16 * 1024
_SQL = f"""CREATE TABLE eventos (
    plataforma TEXT NOT NULL CHECK(plataforma IN ('telegram','feed_parceiro')),
    fonte_id TEXT NOT NULL CHECK(length(fonte_id) BETWEEN 1 AND 64),
    mensagem_id TEXT NOT NULL CHECK(length(mensagem_id) BETWEEN 1 AND 64),
    instante TEXT NOT NULL CHECK(length(instante) BETWEEN 1 AND 40),
    assinatura BLOB NOT NULL CHECK(typeof(assinatura) = 'blob' AND length(assinatura) = 32),
    estado TEXT NOT NULL CHECK(estado IN ('PENDENTE','REJEITADA','FALHA','SOMENTE_CUPOM','FORA_DO_ESCOPO')),
    codigo TEXT NOT NULL CHECK(length(codigo) BETWEEN 1 AND 80),
    metadados TEXT NOT NULL CHECK(length(CAST(metadados AS BLOB)) <= {_MAX_METADADOS}),
    UNIQUE(plataforma, fonte_id, mensagem_id)
)"""


class ReceptorOfertasPersistente(ReceptorOfertas):
    """API local de recepção e consulta. As fichas ficam pendentes de integração."""

    def __init__(self, diretorio, fontes_permitidas=(), *, limite_eventos=MAX_EVENTOS):
        super().__init__(fontes_permitidas, limite_eventos=limite_eventos)
        raiz = Path(diretorio).absolute()
        if (raiz.name != "plano_b_eventos" or any(
                p.casefold() in {".env", ".git", "data", "backups", "logs", "radar_autonomo", "revisao_manual"}
                for p in raiz.parts)):
            raise ValueError("diretorio_deve_ser_exclusivo_plano_b_eventos")
        self._conferir_diretorio(raiz)
        raiz.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._banco = raiz.resolve() / "eventos.sqlite3"
        self._conferir_arquivos()
        try:
            with os.fdopen(os.open(self._banco, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"):
                pass
        except FileExistsError:
            pass
        self._conferir_arquivos()
        info = self._banco.stat()
        self._identidade = info.st_dev, info.st_ino
        # Confere o papel antes de abrir um arquivo existente em mode=rw.
        # Um arquivo vazio permite concluir uma inicialização interrompida.
        with self._banco.open("rb") as arquivo:
            cabecalho = arquivo.read(72)
        if cabecalho and (not cabecalho.startswith(b"SQLite format 3\x00")
                          or cabecalho[68:72] != _APP_ID.to_bytes(4, "big")):
            raise ValueError("banco_eventos_incompativel")
        with self._transacao(escrever=True, inicializar=True):
            pass

    @staticmethod
    def _conferir_diretorio(raiz):
        if any(p.is_symlink() or p.is_junction() for p in (raiz, *raiz.parents)):
            raise ValueError("diretorio_eventos_inseguro")

    def _conferir_arquivos(self):
        self._conferir_diretorio(self._banco.parent)
        for sufixo in ("", "-journal", "-wal", "-shm"):
            try:
                _arquivo_regular(self._banco.with_name(self._banco.name + sufixo), ausente=True)
            except FileNotFoundError:
                if not sufixo:
                    raise

    @contextmanager
    def _transacao(self, *, escrever=False, inicializar=False):
        self._conferir_arquivos()
        info = self._banco.stat()
        if (info.st_dev, info.st_ino) != self._identidade:
            raise ValueError("banco_eventos_substituido")
        uri = self._banco.as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as con, con:
            con.execute("PRAGMA trusted_schema=OFF")
            if escrever:
                con.execute("PRAGMA synchronous=EXTRA")
            else:
                con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN IMMEDIATE" if escrever else "BEGIN")
            papel = (con.execute("PRAGMA application_id").fetchone()[0],
                     con.execute("PRAGMA user_version").fetchone()[0])
            esquema = con.execute("SELECT name,type,sql FROM sqlite_schema").fetchall()
            if inicializar and papel == (0, 0) and not esquema:
                con.execute(_SQL)
                con.execute(f"PRAGMA application_id={_APP_ID}")
                con.execute("PRAGMA user_version=1")
            elif papel != (_APP_ID, 1) or sorted(esquema) != [
                    ("eventos", "table", _SQL), ("sqlite_autoindex_eventos_1", "index", None)]:
                raise ValueError("esquema_eventos_incompativel")
            yield con

    @staticmethod
    def _ler(linha):
        instante, estado, codigo, metadados = linha
        return _resultado(estado, codigo, instante=instante, **carregar_json_publico(metadados))

    def _registrar(self, chave, assinatura, instante, processar):
        try:
            with self._transacao(escrever=True) as con:
                anterior = con.execute(
                    "SELECT assinatura,instante,estado,codigo,metadados FROM eventos "
                    "WHERE plataforma=? AND fonte_id=? AND mensagem_id=?", chave).fetchone()
                if anterior is not None:
                    if anterior[0] != assinatura:
                        return _resultado("REJEITADA", "mensagem_conflitante")
                    return dict(self._ler(anterior[1:]), repetida=True)
                if con.execute("SELECT count(*) FROM eventos").fetchone()[0] >= self._limite:
                    return _resultado("REJEITADA", "limite_eventos_atingido")
                resultado = dict(processar(None), instante=instante)
                declaracao = resultado.get("declaracao", {})
                nome = declaracao.get("dados_publicos", {}).get("nome")
                if nome and _SENSIVEL.search(unicodedata.normalize("NFKC", nome)):
                    resultado = _resultado("REJEITADA", "dados_sensiveis_detectados", instante=instante)
                metadados = {k: resultado[k] for k in ("declaracao", "interpretacao") if k in resultado}
                registro = json.dumps(metadados, ensure_ascii=False, allow_nan=False)
                if len(registro.encode("utf-8")) > _MAX_METADADOS:
                    resultado = _resultado("REJEITADA", "limite_metadados_atingido", instante=instante)
                    registro = "{}"
                con.execute(
                    "INSERT INTO eventos (plataforma,fonte_id,mensagem_id,instante,assinatura,estado,codigo,metadados) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (*chave, instante, assinatura, resultado["estado"], resultado["codigo"], registro))
            return resultado
        except (sqlite3.Error, OSError, ValueError):
            return _resultado("FALHA", "persistencia_nao_confirmada")

    def consultar(self, plataforma, fonte_id, mensagem_id):
        """Lê o diagnóstico confirmado, se o registro pertencer a fonte permitida."""
        if (type(plataforma) is not str or not _id_externo(plataforma, fonte_id)
                or (plataforma, fonte_id) not in self._fontes
                or not _id_externo(plataforma, mensagem_id, mensagem=True)):
            return None
        with self._transacao() as con:
            linha = con.execute(
                "SELECT instante,estado,codigo,metadados FROM eventos "
                "WHERE plataforma=? AND fonte_id=? AND mensagem_id=?",
                (plataforma, fonte_id, mensagem_id)).fetchone()
        return self._ler(linha) if linha is not None else None

    def pendencias(self, *, offset=0, limite=None):
        """Lista por ordem de registro, aplicando a página após o filtro de fontes."""
        if (type(offset) is not int or offset < 0
                or limite is not None and (type(limite) is not int or limite < 1)):
            raise ValueError("paginacao_invalida")
        with self._transacao() as con:
            linhas = con.execute(
                "SELECT plataforma,fonte_id,mensagem_id,instante,estado,codigo,metadados "
                "FROM eventos WHERE estado='PENDENTE' ORDER BY rowid")
            permitidas = (linha for linha in linhas
                          if (linha[0], int(linha[1]) if linha[0] == "telegram" else linha[1]) in self._fontes)
            pagina = islice(permitidas, offset, None if limite is None else offset + limite)
            return [
                dict(plataforma=plataforma,
                     fonte_id=int(fonte) if plataforma == "telegram" else fonte,
                     mensagem_id=int(mensagem) if plataforma == "telegram" else mensagem,
                     **self._ler(campos))
                for plataforma, fonte, mensagem, *campos in pagina
            ]

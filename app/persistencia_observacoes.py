"""Modelo compartilhado e adaptador experimental de snapshots temporários.

Não lê configuração e não é chamado pelo radar/perfil de homologação. Reutiliza
o modelo e a comparação de ofertas_catalogo; não implementa regras comerciais.
O armazenamento permanente radar_autonomo reutiliza o modelo com abertura própria.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

from ofertas_catalogo import _instante, construir_evidencia_historica, criar_observacao_preco


_CAMPOS = ("item_id", "product_id", "seller_id", "variation_id", "price", "currency_id", "observado_em",
           "fonte", "verificado", "grau_verificacao", "variacao_verificada", "observacao_id")
_GRAUS = ("OBSERVADO", "COMERCIAL_VERIFICADO")
_CAMPOS_OFERTA = ("product_id", "item_id", "nome", "vendedor", "preco", "moeda", "observado_em", "url", "variacao")


def _identidade(oferta):
    oferta = oferta if isinstance(oferta, dict) else {}
    variacao = oferta.get("variacao")
    variacao = variacao.get("id") if isinstance(variacao, dict) else None
    if (not all(isinstance(oferta.get(k), str) and re.fullmatch(r"MLB[0-9]{1,29}", oferta[k])
                for k in ("item_id", "product_id"))
            or type(oferta.get("vendedor")) is not int or not 0 < oferta["vendedor"] < 2**63
            or variacao is not None and (type(variacao) is not int or not 0 < variacao < 2**63)
            or oferta.get("moeda") != "BRL"):
        raise ValueError("identidade_observacao_invalida")
    return oferta["item_id"], oferta["product_id"], oferta["vendedor"], variacao, "BRL"


class _HistoricoIsolado:
    SQL = """
            CREATE TABLE IF NOT EXISTS observacoes_preco (
                observacao_id TEXT NOT NULL PRIMARY KEY,
                item_id TEXT NOT NULL,
                product_id TEXT NOT NULL,
                seller_id INTEGER NOT NULL CHECK(typeof(seller_id) = 'integer' AND seller_id > 0),
                variation_id INTEGER CHECK(variation_id IS NULL OR
                    (typeof(variation_id) = 'integer' AND variation_id > 0)),
                price REAL NOT NULL CHECK(price > 0),
                currency_id TEXT NOT NULL CHECK(currency_id = 'BRL'),
                observado_em TEXT NOT NULL,
                fonte TEXT NOT NULL,
                grau_verificacao TEXT NOT NULL,
                verificado INTEGER NOT NULL,
                variacao_verificada INTEGER NOT NULL,
                CHECK((grau_verificacao = 'OBSERVADO' AND fonte = 'products/items'
                       AND verificado = 0 AND variacao_verificada = 0)
                   OR (grau_verificacao = 'COMERCIAL_VERIFICADO' AND fonte = 'items'
                       AND verificado = 1 AND variacao_verificada = 1))
            )
        """

    def __init__(self, conexao):
        self._conexao = conexao
        conexao.execute(self.SQL)

    def registrar(self, oferta, *, evidencias=None, agora=None):
        """Insere uma captura nova; replay idêntico é inócuo, conflito bloqueia."""
        registro = criar_observacao_preco(oferta, evidencias=evidencias, agora=agora)
        # A conexão pertence somente a este contexto, sem trabalho do chamador.
        with self._conexao:
            return self._registrar_registro(registro)

    def reservar_categoria(self, categorias):
        """Cursor experimental persistente; falha remota não causa retry em loop."""
        import hashlib
        import json
        from modalidades_radar import AREAS
        if (not isinstance(categorias, tuple) or not categorias or len(set(categorias)) != len(categorias)
                or any(c not in AREAS for c in categorias)):
            raise ValueError("categorias_radar_invalidas")
        chave = hashlib.sha256(json.dumps(categorias).encode()).hexdigest()
        with self._conexao:
            self._conexao.execute("BEGIN IMMEDIATE")
            self._conexao.execute("CREATE TABLE IF NOT EXISTS cursor_radar (chave TEXT PRIMARY KEY, proximo INTEGER NOT NULL)")
            r = self._conexao.execute("SELECT proximo FROM cursor_radar WHERE chave=?", (chave,)).fetchone()
            indice = r[0] if r else 0
            if type(indice) is not int or not 0 <= indice < len(categorias): raise ValueError("cursor_radar_invalido")
            self._conexao.execute("INSERT INTO cursor_radar VALUES(?,?) ON CONFLICT(chave) DO UPDATE SET proximo=excluded.proximo",
                (chave, (indice+1) % len(categorias)))
        return categorias[indice]

    def _registrar_registro(self, registro):
        valores = tuple(registro[k] for k in _CAMPOS)
        cursor = self._conexao.execute(
            f"INSERT INTO observacoes_preco ({', '.join(_CAMPOS)}) "
            f"VALUES ({', '.join('?' for _ in _CAMPOS)}) "
            "ON CONFLICT(observacao_id) DO NOTHING", valores)
        if cursor.rowcount == 1:
            return True
        anterior = self._conexao.execute(
            f"SELECT {', '.join(_CAMPOS)} FROM observacoes_preco WHERE observacao_id = ?",
            (registro["observacao_id"],)).fetchone()
        if anterior != valores:
            raise ValueError("observacao_conflitante")
        return False

    def preparar_pacote_comercial(self, oferta, *, evidencias=None, agora=None):
        """Persiste captura e junta histórico anterior às provas atuais.

        Fronteira interna de chamador confiável, depois de encerrar a coleta.
        Recebe projeções do cliente protegido, nunca JSON externo como prova.
        Não instala fornecedor operacional, deduplicação ou aprovação humana.
        """
        perfil = sys.modules.get("perfil_coleta")
        if perfil is not None:
            obter = getattr(perfil, "obter_perfil", None)
            if not callable(obter) or obter() is not None:
                raise ValueError("persistencia_durante_coleta_bloqueada")
        origem = oferta if isinstance(oferta, dict) else {}
        oferta = {k: deepcopy(origem[k]) for k in _CAMPOS_OFERTA if k in origem}
        origem_provas = evidencias if isinstance(evidencias, dict) else {}
        provas = {k: deepcopy(origem_provas[k]) for k in ("item", "vendedor") if k in origem_provas}
        momento = agora if agora is not None else datetime.now(timezone.utc)
        registro = criar_observacao_preco(oferta, evidencias=provas, agora=momento)
        # O instante é o da captura/prova do preço, não o de um replay posterior.
        # Isso exclui também uma captura atual já persistida numa execução anterior.
        oferta["observado_em"] = registro["observado_em"]
        with self._conexao:
            self._conexao.execute("BEGIN IMMEDIATE")
            provas["historico"] = self.construir_evidencia(oferta, agora=momento)
            self._registrar_registro(registro)
            pacote = dict(oferta=oferta, evidencias=provas)
        return pacote

    def _consultar(self, oferta, grau, *, janela=None):
        if grau not in _GRAUS:
            raise ValueError("grau_verificacao_invalido")
        parametros = [*_identidade(oferta), grau]
        sql = (f"SELECT {', '.join(_CAMPOS)} FROM observacoes_preco "
               "WHERE item_id = ? AND product_id = ? AND seller_id = ? "
               "AND variation_id IS ? AND currency_id = ? AND grau_verificacao = ?")
        if janela is not None:
            sql += " AND observado_em >= ? AND observado_em < ?"
            parametros.extend(janela)
        # 1001 permite ao comparador existente bloquear excesso, sem escolher
        # uma amostra favorável ou carregar um histórico sem limite em memória.
        sql += " ORDER BY observado_em, observacao_id LIMIT 1001"
        registros = [dict(zip(_CAMPOS, linha)) for linha in self._conexao.execute(sql, parametros)]
        for registro in registros:
            registro["verificado"] = registro["verificado"] == 1
            registro["variacao_verificada"] = registro["variacao_verificada"] == 1
        return registros

    def listar(self, oferta, *, grau_verificacao):
        """Inspeção de um único grau/identidade; nunca mistura os dois graus."""
        return self._consultar(oferta, grau_verificacao)

    def construir_evidencia(self, oferta, *, agora=None):
        """Só observações verificadas, na janela; a regra continua no módulo puro."""
        instante = _instante(oferta.get("observado_em"))
        if instante is None:
            raise ValueError("momento_observacao_invalido")
        janela = ((instante - timedelta(days=30)).isoformat(), instante.isoformat())
        registros = self._consultar(oferta, "COMERCIAL_VERIFICADO", janela=janela)
        return construir_evidencia_historica(oferta, registros, agora=agora)


@contextmanager
def abrir_historico_isolado(diretorio_testes):
    """Abre somente o arquivo fixo dentro de um subdiretório temporário explícito.

    O diretório deve existir e ser dedicado ao teste. Não há caminho padrão,
    configuração operacional, leitura de .env ou aceitação de banco do chamador.
    """
    raiz = Path(diretorio_testes).resolve()
    temporarios = Path(tempfile.gettempdir()).resolve()
    projeto = Path(__file__).resolve().parent.parent
    if raiz.is_relative_to(projeto) or projeto.is_relative_to(raiz):
        raise ValueError("diretorio_teste_invalido")
    if raiz == temporarios or not raiz.is_relative_to(temporarios) or not raiz.is_dir():
        raise ValueError("diretorio_teste_invalido")
    arquivo = raiz / "observacoes_precos.sqlite3"
    if (arquivo.is_symlink() or arquivo.resolve().parent != raiz
            or arquivo.exists() and (not arquivo.is_file() or arquivo.stat().st_nlink != 1)):
        raise ValueError("diretorio_teste_invalido")
    conexao = sqlite3.connect(arquivo, timeout=5)
    try:
        yield _HistoricoIsolado(conexao)
    finally:
        conexao.close()

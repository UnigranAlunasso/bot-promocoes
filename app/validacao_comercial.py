"""Trava comercial compartilhada, sem aquisição de dados ou I/O no import.

A operação não possui ainda fonte de evidências habilitada. Sem ela, bloqueia.
O fornecedor é uma fronteira confiável da aplicação, nunca campos da oferta,
flags de ambiente ou JSON enviado por um cliente. Só os testes o substituem.
"""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

from ofertas_catalogo import _instante, avaliar_oferta_coletada, preco_catalogo_valido


def obter_evidencias_confiaveis(product_id, item_id):
    """Nenhum fornecedor operacional autorizado/implementado nesta etapa."""
    return None


def avaliar_contexto(conexao, *, product_id, item_id, produto, preco, data_operacional, fila_id=None):
    """Somente leitura, inclusive quando chamado dentro da transação da fila."""
    try:
        pacote = obter_evidencias_confiaveis(product_id, item_id)
        if not isinstance(pacote, dict):
            return False, "Triagem comercial: evidencias_comerciais_ausentes.", None
        pacote = deepcopy(pacote)
        oferta, evidencias = pacote.get("oferta"), pacote.get("evidencias")
        if not isinstance(oferta, dict) or not isinstance(evidencias, dict):
            return False, "Triagem comercial: evidencias_comerciais_invalidas.", None
        if (oferta.get("product_id") != product_id or oferta.get("item_id") != item_id
                or not preco_catalogo_valido(preco) or oferta.get("preco") != preco
                or oferta.get("moeda") != "BRL"):
            return False, "Triagem comercial: contexto_comercial_divergente.", None
        agora = datetime.now(timezone.utc)
        # A deduplicação é medida nesta conexão; o fornecedor não pode declará-la.
        duplicado = conexao.execute("""
            SELECT 1 FROM fila_publicacao
            WHERE item_id = ? AND data_operacional = ? AND (? IS NULL OR id != ?)
            LIMIT 1
        """, (item_id, data_operacional, fila_id, fila_id)).fetchone() is not None
        evidencias["deduplicacao"] = dict(verificado=True, fonte="fila_publicacao",
            consultado_em=agora.isoformat(), dados=dict(item_id=item_id,
                data_operacional=data_operacional, ja_existe=duplicado))
        resultado = avaliar_oferta_coletada(oferta, evidencias=evidencias, agora=agora,
                                           data_operacional=data_operacional)
        if resultado["estado"] != "ELEGIVEL_PARA_APROVACAO":
            return False, "Triagem comercial: " + ", ".join(m["codigo"] for m in resultado["motivos"]) + ".", None
        # Somente fatos comerciais, não horários de reconsulta. Renovar uma
        # prova idêntica não altera a aprovação; mudar seus fatos exige outra.
        item = evidencias["item"]["dados"]
        vendedor = evidencias["vendedor"]["dados"]
        observacoes = evidencias["historico"]["dados"]["observacoes"]
        campos = ("item_id", "product_id", "seller_id", "variation_id", "currency_id", "price")
        historico = [dict({k: r[k] for k in campos}, observado_em=_instante(r["observado_em"]).isoformat())
                     for r in observacoes]
        historico.sort(key=lambda r: (r["observado_em"], r["price"]))
        contexto = dict(product_id=product_id, item_id=item_id, produto_fila=produto, preco=preco,
            vendedor=oferta["vendedor"], variacao=oferta.get("variacao"), moeda="BRL", dia=data_operacional,
            item={k: item[k] for k in ("id", "catalog_product_id", "seller_id", "price", "currency_id",
                                      "status", "available_quantity", "variations")},
            usuario={k: vendedor.get(k) for k in ("id", "status", "seller_reputation")}, historico=historico)
        bruto = json.dumps(contexto, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return True, "Triagem comercial elegível.", hashlib.sha256(bruto.encode("ascii")).hexdigest()
    except Exception:
        # Erros de leitura/fornecedor nunca são aprovação e não expõem dados.
        return False, "Triagem comercial: validacao_comercial_inconclusiva.", None


def validar_fila(caminho, fila_id, *, conexao=None):
    def validar(con):
        linha = con.execute("""
            SELECT product_id,item_id,produto,preco,data_operacional
            FROM fila_publicacao WHERE id = ?
        """, (fila_id,)).fetchone()
        if linha is None:
            return False, "Triagem comercial: candidato_ausente.", None
        return avaliar_contexto(con, product_id=linha[0], item_id=linha[1], produto=linha[2],
                                preco=linha[3], data_operacional=linha[4], fila_id=fila_id)
    try:
        if conexao is not None:
            return validar(conexao)
        with closing(sqlite3.connect(Path(caminho).resolve().as_uri() + "?mode=ro", uri=True)) as con:
            return validar(con)
    except Exception:
        return False, "Triagem comercial: validacao_comercial_inconclusiva.", None

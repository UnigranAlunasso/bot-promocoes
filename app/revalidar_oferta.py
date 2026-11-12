import os
import math
import re
import sqlite3
from pathlib import Path

import httpx
from dotenv import load_dotenv

from renovar_token import garantir_token_valido
from caminhos import resolver_caminho_banco
from seguranca_publicacao import garantir_seguranca_operacional


# ============================================================
# CAMINHOS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

ENV_PATH = BASE_DIR / ".env"

CAMINHO_BANCO = resolver_caminho_banco()


load_dotenv(
    ENV_PATH
)


# ============================================================
# CONFIGURAÇÕES
# ============================================================

BASE_URL = "https://api.mercadolibre.com"

HTTP_TIMEOUT = 15

TOLERANCIA_SCORE = 0.01
TOLERANCIA_PRECO = 0.01


# ============================================================
# GARANTIR COLUNAS
# ============================================================

def garantir_colunas():
    # A migração explícita instala o esquema. Revalidação não executa DDL.
    garantir_seguranca_operacional()

def buscar_promocao(
    fila_id
):
    conexao = sqlite3.connect(
        CAMINHO_BANCO,
        timeout=10
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            categoria,
            produto,
            product_id,
            item_id,
            preco,
            deal_score,
            confianca,
            opportunity_score,
            status

        FROM fila_publicacao

        WHERE id = ?
    """, (
        fila_id,
    ))

    resultado = cursor.fetchone()

    conexao.close()

    return resultado


# ============================================================
# CONSULTAR OFERTAS ATUAIS
# ============================================================

def consultar_ofertas(
    product_id
):
    access_token = os.getenv(
        "MERCADO_LIVRE_ACCESS_TOKEN"
    )

    if not access_token:
        return (
            False,
            "Access Token não encontrado.",
            []
        )

    url = (
        f"{BASE_URL}/products/"
        f"{product_id}/items"
    )

    try:
        resposta = httpx.get(
            url,
            headers={
                "Authorization":
                    f"Bearer {access_token}"
            },
            timeout=HTTP_TIMEOUT
        )

    except httpx.TimeoutException:
        return (
            False,
            "Timeout ao consultar ofertas.",
            []
        )

    except httpx.RequestError as erro:
        return (
            False,
            f"Erro de conexão: {erro}",
            []
        )

    if resposta.status_code != 200:
        return (
            False,
            (
                "Mercado Livre respondeu "
                f"HTTP {resposta.status_code}."
            ),
            []
        )

    try:
        dados = resposta.json()

    except ValueError:
        return (
            False,
            "Resposta da API não é JSON.",
            []
        )

    if not isinstance(
        dados,
        dict
    ):
        return (
            False,
            "Formato inesperado da API.",
            []
        )

    resultados = (
        dados.get(
            "results"
        )
        or []
    )

    if not isinstance(
        resultados,
        list
    ):
        resultados = []

    return (
        True,
        "OK",
        resultados
    )


# ============================================================
# DEAL SCORE
# ============================================================

def filtrar_ofertas_catalogo(ofertas):
    """Perfil mínimo verificável da resposta /products/{id}/items.

    Não escolhe variação nem inventa disponibilidade ou reputação. Os detalhes
    do item selecionado ainda precisam ser consultados antes do afiliado/envio.
    """
    if not isinstance(ofertas, list):
        return []
    def preco_valido(valor):
        return type(valor) in (int, float) and math.isfinite(valor) and valor > 0
    return [o for o in ofertas if isinstance(o, dict)
            and isinstance(o.get("item_id"), str) and re.fullmatch(r"MLB\d+", o["item_id"])
            and type(o.get("seller_id")) is int and o["seller_id"] > 0
            and o.get("currency_id") == "BRL" and preco_valido(o.get("price"))
            and (o.get("original_price") is None or preco_valido(o["original_price"]))]


def validar_item_catalogo(product_id, item_id, oferta):
    """Confere identidade, preço, vendedor e perfil sem variação ambígua."""
    try:
        resposta = httpx.get(f"{BASE_URL}/items/{item_id}", headers={
            "Authorization": f"Bearer {os.getenv('MERCADO_LIVRE_ACCESS_TOKEN', '')}"
        }, timeout=HTTP_TIMEOUT)
        if resposta.status_code != 200:
            return False, "Não foi possível confirmar os detalhes do item."
        item = resposta.json()
    except (httpx.TimeoutException, httpx.RequestError, ValueError):
        return False, "Consulta dos detalhes do item inconclusiva."
    if not isinstance(item, dict) or item.get("id") != item_id or item.get("catalog_product_id") != product_id:
        return False, "Produto ou Item ID dos detalhes diverge da oferta selecionada."
    if item.get("status") != "active" or type(item.get("available_quantity")) is not int or item["available_quantity"] <= 0:
        return False, "Item não está comprovadamente disponível para envio da oferta."
    if type(item.get("seller_id")) is not int or item["seller_id"] != oferta.get("seller_id"):
        return False, "Vendedor dos detalhes diverge da oferta selecionada."
    if item.get("variations") != []:
        return False, "Variação ausente ou ambígua: seleção exata não demonstrada; revisão manual necessária."
    if (type(item.get("price")) not in (int, float) or not math.isfinite(item["price"])
            or item["price"] <= 0 or item.get("currency_id") != "BRL"
            or abs(item["price"] - oferta["price"]) >= TOLERANCIA_PRECO):
        return False, "Preço ou moeda dos detalhes diverge da oferta selecionada."
    return True, "Item, vendedor, preço e ausência de variação confirmados."


def calcular_ranking_ofertas(
    ofertas
):
    """
    Mesma lógica determinística usada pelo radar.

    Assim a revalidação consegue descobrir se
    o Item ID salvo ainda é competitivo diante
    das ofertas atuais do catálogo.
    """

    ofertas_validas = filtrar_ofertas_catalogo(ofertas)

    if not ofertas_validas:
        return []

    quantidade_ofertas = len(
        ofertas_validas
    )

    if quantidade_ofertas == 1:
        fator_confianca = 0.65

    elif quantidade_ofertas <= 3:
        fator_confianca = 0.80

    elif quantidade_ofertas <= 5:
        fator_confianca = 0.90

    else:
        fator_confianca = 1.0

    precos = []

    for oferta in ofertas_validas:
        try:
            preco = float(
                oferta.get(
                    "price"
                )
            )

        except (
            TypeError,
            ValueError
        ):
            continue

        precos.append(
            preco
        )

    if not precos:
        return []

    menor_preco = min(
        precos
    )

    ranking = []

    for oferta in ofertas_validas:

        try:
            preco = float(
                oferta.get(
                    "price"
                )
            )

        except (
            TypeError,
            ValueError
        ):
            continue

        preco_original = oferta.get(
            "original_price"
        )

        try:
            if preco_original is not None:
                preco_original = float(
                    preco_original
                )

        except (
            TypeError,
            ValueError
        ):
            preco_original = None

        desconto = 0

        if (
            preco_original
            and preco_original > preco
        ):
            desconto = (
                (
                    preco_original
                    - preco
                )
                / preco_original
            ) * 100

        diferenca_percentual = (
            (
                preco
                - menor_preco
            )
            / menor_preco
        ) * 100

        score_preco = max(
            0,
            70
            - (
                diferenca_percentual
                * 4
            )
        )

        score_desconto = min(
            (
                desconto / 30
            ) * 10,
            10
        )

        score_loja = (
            10
            if oferta.get(
                "official_store_id"
            )
            else 0
        )

        shipping = (
            oferta.get(
                "shipping"
            )
            or {}
        )

        score_frete = (
            10
            if shipping.get(
                "free_shipping"
            )
            else 0
        )

        deal_score = (
            score_preco
            + score_desconto
            + score_loja
            + score_frete
        )

        deal_score *= (
            fator_confianca
        )

        deal_score = min(
            deal_score,
            100
        )

        ranking.append({
            "oferta":
                oferta,

            "preco":
                preco,

            "deal_score":
                round(
                    deal_score,
                    4
                ),

            "confianca":
                fator_confianca,

            "quantidade_ofertas":
                quantidade_ofertas
        })

    ranking.sort(
        key=lambda item: item[
            "deal_score"
        ],
        reverse=True
    )

    return ranking


# ============================================================
# ENCONTRAR ITEM NO RANKING
# ============================================================

def encontrar_item_ranking(
    ranking,
    item_id
):
    for resultado in ranking:
        oferta = resultado.get(
            "oferta"
        ) or {}

        if oferta.get(
            "item_id"
        ) == item_id:
            return resultado

    return None


# ============================================================
# MARCAR REVALIDAÇÃO
# ============================================================

def marcar_oferta_valida(fila_id):
    """Atualiza só a validade; preserva preço e scores históricos."""
    _marcar_oferta(fila_id, 1)


def marcar_oferta_invalida(fila_id):
    """Invalida sem substituir os dados comerciais antigos."""
    _marcar_oferta(fila_id, 0)


def _marcar_oferta(fila_id, valida):
    conexao = sqlite3.connect(CAMINHO_BANCO, timeout=10)
    try:
        conexao.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=conexao)
        conexao.execute("""UPDATE fila_publicacao
            SET oferta_valida=?, oferta_revalidada_em=CURRENT_TIMESTAMP
            WHERE id=?""", (valida, fila_id))
        conexao.commit()
    except BaseException:
        conexao.rollback()
        raise
    finally:
        conexao.close()

def revalidar_fila(
    fila_id
):
    garantir_colunas()

    promocao = buscar_promocao(
        fila_id
    )

    if not promocao:
        return {
            "sucesso": False,
            "motivo":
                "Promoção não encontrada."
        }

    (
        id_fila,
        categoria,
        produto,
        product_id,
        item_id,
        preco_salvo,
        deal_score_salvo,
        confianca_salva,
        opportunity_score_salvo,
        status
    ) = promocao

    if not product_id:
        marcar_oferta_invalida(
            id_fila
        )

        return {
            "sucesso": False,
            "motivo":
                "Product ID não encontrado."
        }

    if not item_id:
        marcar_oferta_invalida(
            id_fila
        )

        return {
            "sucesso": False,
            "motivo":
                "Item ID não encontrado."
        }

    # ========================================================
    # TOKEN
    # ========================================================

    if not garantir_token_valido():
        return {
            "sucesso": False,
            "motivo":
                "Não foi possível validar "
                "a autenticação do Mercado Livre."
        }

    # ========================================================
    # OFERTAS ATUAIS
    # ========================================================

    sucesso, motivo, ofertas = (
        consultar_ofertas(
            product_id
        )
    )

    if not sucesso:
        return {
            "sucesso": False,
            "motivo":
                motivo
        }

    # ========================================================
    # RECALCULAR RANKING ATUAL
    # ========================================================

    ranking = calcular_ranking_ofertas(
        ofertas
    )

    if not ranking:
        marcar_oferta_invalida(
            id_fila
        )

        return {
            "sucesso": False,
            "motivo":
                "Nenhuma oferta válida encontrada."
        }

    resultado_item_salvo = (
        encontrar_item_ranking(
            ranking,
            item_id
        )
    )

    # ========================================================
    # ITEM SUMIU
    # ========================================================

    if not resultado_item_salvo:
        marcar_oferta_invalida(
            id_fila
        )

        return {
            "sucesso": False,
            "motivo":
                "O Item ID salvo não está mais "
                "entre as ofertas atuais."
        }

    melhor_resultado = ranking[0]

    melhor_oferta = (
        melhor_resultado.get(
            "oferta"
        )
        or {}
    )

    oferta_salva_atual = (
        resultado_item_salvo.get(
            "oferta"
        )
        or {}
    )

    item_valido, motivo_item = validar_item_catalogo(product_id, item_id, oferta_salva_atual)
    if not item_valido:
        marcar_oferta_invalida(id_fila)
        return {"sucesso": False, "oferta_valida": False, "motivo": motivo_item}

    melhor_item_id = (
        melhor_oferta.get(
            "item_id"
        )
    )

    melhor_preco = (
        melhor_resultado.get(
            "preco"
        )
    )

    melhor_deal_score = (
        melhor_resultado.get(
            "deal_score"
        )
    )

    preco_atual_item_salvo = (
        resultado_item_salvo.get(
            "preco"
        )
    )

    deal_score_atual_item_salvo = (
        resultado_item_salvo.get(
            "deal_score"
        )
    )

    confianca_atual = (
        resultado_item_salvo.get(
            "confianca"
        )
    )

    try:
        preco_salvo_float = float(
            preco_salvo
        )

    except (
        TypeError,
        ValueError
    ):
        marcar_oferta_invalida(
            id_fila
        )

        return {
            "sucesso": False,
            "motivo":
                "Preço salvo no banco é inválido."
        }

    # ========================================================
    # PREÇO DO ITEM SALVO MUDOU
    # ========================================================

    mudou_preco = (
        abs(
            preco_atual_item_salvo
            - preco_salvo_float
        )
        >= TOLERANCIA_PRECO
    )

    # ========================================================
    # EXISTE OFERTA MELHOR?
    # ========================================================

    outro_item = (
        melhor_item_id
        != item_id
    )

    melhor_score_maior = (
        melhor_deal_score
        >
        (
            deal_score_atual_item_salvo
            + TOLERANCIA_SCORE
        )
    )

    mesmo_score_mas_mais_barato = (
        outro_item
        and abs(
            melhor_deal_score
            - deal_score_atual_item_salvo
        ) < TOLERANCIA_SCORE
        and melhor_preco
        <
        (
            preco_atual_item_salvo
            - TOLERANCIA_PRECO
        )
    )

    existe_oferta_melhor = (
        outro_item
        and (
            melhor_score_maior
            or mesmo_score_mas_mais_barato
        )
    )

    # ========================================================
    # CONDIÇÕES DO ITEM MUDARAM?
    # ========================================================

    deal_score_mudou = False
    confianca_mudou = False

    try:
        if deal_score_salvo is not None:
            deal_score_mudou = (
                abs(
                    float(
                        deal_score_salvo
                    )
                    - float(
                        deal_score_atual_item_salvo
                    )
                )
                >= TOLERANCIA_SCORE
            )

    except (
        TypeError,
        ValueError
    ):
        deal_score_mudou = True

    try:
        if confianca_salva is not None:
            confianca_mudou = (
                abs(
                    float(
                        confianca_salva
                    )
                    - float(
                        confianca_atual
                    )
                )
                >= 0.001
            )

    except (
        TypeError,
        ValueError
    ):
        confianca_mudou = True

    condicoes_mudaram = (
        deal_score_mudou
        or confianca_mudou
    )

    # ========================================================
    # DECISÃO
    # ========================================================

    motivos_invalidacao = []

    if mudou_preco:
        motivos_invalidacao.append(
            "o preço do Item ID salvo mudou"
        )

    if existe_oferta_melhor:
        motivos_invalidacao.append(
            "existe outra oferta atual melhor"
        )

    if condicoes_mudaram:
        motivos_invalidacao.append(
            "Deal Score ou confiança mudaram"
        )

    oferta_valida = (
        len(
            motivos_invalidacao
        )
        == 0
    )

    if oferta_valida:
        marcar_oferta_valida(
            id_fila
        )

    else:
        marcar_oferta_invalida(
            id_fila
        )

    shipping_salvo = (
        oferta_salva_atual.get(
            "shipping"
        )
        or {}
    )

    shipping_melhor = (
        melhor_oferta.get(
            "shipping"
        )
        or {}
    )

    return {
        "sucesso":
            True,

        "fila_id":
            id_fila,

        "produto":
            produto,

        "categoria":
            categoria,

        "product_id":
            product_id,

        "item_id":
            item_id,

        "preco_salvo":
            preco_salvo_float,

        "preco_atual_item":
            preco_atual_item_salvo,

        "deal_score_salvo":
            deal_score_salvo,

        "deal_score_atual":
            deal_score_atual_item_salvo,

        "confianca_salva":
            confianca_salva,

        "confianca_atual":
            confianca_atual,

        "opportunity_score_salvo":
            opportunity_score_salvo,

        "melhor_item_id":
            melhor_item_id,

        "melhor_preco":
            melhor_preco,

        "melhor_deal_score":
            melhor_deal_score,

        "existe_oferta_melhor":
            existe_oferta_melhor,

        "mudou_preco":
            mudou_preco,

        "condicoes_mudaram":
            condicoes_mudaram,

        "oferta_valida":
            oferta_valida,

        "motivos_invalidacao":
            motivos_invalidacao,

        "seller_id":
            oferta_salva_atual.get(
                "seller_id"
            ),

        "official_store_id":
            oferta_salva_atual.get(
                "official_store_id"
            ),

        "frete_gratis":
            bool(
                shipping_salvo.get(
                    "free_shipping"
                )
            ),

        "melhor_seller_id":
            melhor_oferta.get(
                "seller_id"
            ),

        "melhor_official_store_id":
            melhor_oferta.get(
                "official_store_id"
            ),

        "melhor_frete_gratis":
            bool(
                shipping_melhor.get(
                    "free_shipping"
                )
            ),

        "status_fila":
            status
    }


# ============================================================
# FORMATAR PREÇO
# ============================================================

def formatar_preco(
    valor
):
    if valor is None:
        return "-"

    texto = f"{valor:,.2f}"

    texto = texto.replace(
        ",",
        "X"
    )

    texto = texto.replace(
        ".",
        ","
    )

    texto = texto.replace(
        "X",
        "."
    )

    return f"R$ {texto}"


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\n🔎 REVALIDAÇÃO DE OFERTA\n"
    )

    try:
        fila_id = int(
            input(
                "Fila ID: "
            )
        )

    except ValueError:
        print(
            "❌ ID inválido."
        )

        return

    resultado = revalidar_fila(
        fila_id
    )

    if not resultado.get(
        "sucesso"
    ):
        print(
            "\n❌ OFERTA NÃO VALIDADA"
        )

        print(
            "Motivo:",
            resultado.get(
                "motivo"
            )
        )

        return

    print(
        "\n================================"
    )

    print(
        "🔎 RESULTADO DA REVALIDAÇÃO"
    )

    print(
        "================================"
    )

    print(
        "Produto:",
        resultado[
            "produto"
        ]
    )

    print(
        "Product ID:",
        resultado[
            "product_id"
        ]
    )

    print(
        "Item ID salvo:",
        resultado[
            "item_id"
        ]
    )

    print(
        "Preço salvo:",
        formatar_preco(
            resultado[
                "preco_salvo"
            ]
        )
    )

    print(
        "Preço atual deste item:",
        formatar_preco(
            resultado[
                "preco_atual_item"
            ]
        )
    )

    print(
        "Deal Score salvo:",
        resultado.get(
            "deal_score_salvo"
        )
    )

    print(
        "Deal Score atual deste item:",
        round(
            resultado.get(
                "deal_score_atual",
                0
            ),
            2
        )
    )

    print(
        "Confiança salva:",
        resultado.get(
            "confianca_salva"
        )
    )

    print(
        "Confiança atual:",
        resultado.get(
            "confianca_atual"
        )
    )

    print(
        "\n--------------------------------"
    )

    print(
        "🔥 MELHOR OFERTA ATUAL"
    )

    print(
        "--------------------------------"
    )

    print(
        "Item ID:",
        resultado.get(
            "melhor_item_id"
        )
    )

    print(
        "Preço:",
        formatar_preco(
            resultado.get(
                "melhor_preco"
            )
        )
    )

    print(
        "Deal Score:",
        round(
            resultado.get(
                "melhor_deal_score",
                0
            ),
            2
        )
    )

    if resultado.get(
        "oferta_valida"
    ):
        print(
            "\n✅ OFERTA CONTINUA VÁLIDA"
        )

        print(
            "✅ O Item ID salvo continua "
            "competitivo."
        )

        print(
            "✅ Nenhuma condição relevante "
            "mudou."
        )

    else:
        print(
            "\n⚠️ OFERTA BLOQUEADA PARA PUBLICAÇÃO"
        )

        for motivo in resultado.get(
            "motivos_invalidacao",
            []
        ):
            print(
                "•",
                motivo
            )

        if resultado.get(
            "existe_oferta_melhor"
        ):
            print(
                "\n🔥 Foi encontrada uma oferta "
                "atual melhor."
            )

            print(
                "Item antigo:",
                resultado.get(
                    "item_id"
                )
            )

            print(
                "Item melhor:",
                resultado.get(
                    "melhor_item_id"
                )
            )

            print(
                "Preço antigo:",
                formatar_preco(
                    resultado.get(
                        "preco_atual_item"
                    )
                )
            )

            print(
                "Preço melhor:",
                formatar_preco(
                    resultado.get(
                        "melhor_preco"
                    )
                )
            )

        print(
            "\n🔒 O preço e os scores antigos "
            "NÃO foram sobrescritos."
        )

        print(
            "➡️ O radar deve recalcular "
            "a oportunidade antes da publicação."
        )


# ============================================================
# INICIAR
# ============================================================

if __name__ == "__main__":
    executar()

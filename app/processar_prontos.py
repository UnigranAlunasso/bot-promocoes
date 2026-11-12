import re
import sqlite3

from pathlib import Path
from urllib.parse import (
    parse_qs,
    unquote,
    urlparse,
)

from gerar_promocao import (
    garantir_colunas_mensagem,
    listar_prontos,
    buscar_promocao,
    gerar_texto,
    salvar_mensagem_final,
)

from llm_router import (
    PROVEDOR_COPY_PADRAO,
)
from caminhos import resolver_caminho_banco


# ============================================================
# CAMINHOS
# ============================================================

BASE_DIR = Path(
    __file__
).resolve().parent.parent

DB_PATH = resolver_caminho_banco()


# ============================================================
# AUXILIARES
# ============================================================

def normalizar_ml_id(
    valor
):
    if valor is None:
        return None

    valor = str(
        valor
    ).strip().upper()

    encontrado = re.fullmatch(
        r"MLB\d+",
        valor,
    )

    if not encontrado:
        return None

    return valor


def host_mercado_livre(
    host
):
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


def validar_link_curto(
    affiliate_url
):
    if not affiliate_url:
        return False

    try:
        parsed = urlparse(
            str(
                affiliate_url
            ).strip()
        )

    except Exception:
        return False

    return (
        parsed.scheme == "https"
        and (
            parsed.hostname
            or ""
        ).lower()
        == "meli.la"
        and bool(
            parsed.path.strip(
                "/"
            )
        )
    )


# ============================================================
# BUSCAR METADADOS DO TÍTULO
# ============================================================

def buscar_metadados_titulo(
    id_fila
):
    conexao = sqlite3.connect(
        DB_PATH
    )

    cursor = conexao.cursor()

    cursor.execute(
        """
        SELECT
            titulo_ia,
            titulo_ia_provedor,
            titulo_final,
            titulo_origem,
            titulo_gerado_em

        FROM fila_publicacao

        WHERE id = ?

        LIMIT 1
        """,
        (
            id_fila,
        ),
    )

    linha = cursor.fetchone()

    conexao.close()

    if not linha:
        return {
            "titulo_ia": None,
            "titulo_ia_provedor": None,
            "titulo_final": None,
            "titulo_origem": None,
            "titulo_gerado_em": None,
        }

    return {
        "titulo_ia": linha[0],
        "titulo_ia_provedor": linha[1],
        "titulo_final": linha[2],
        "titulo_origem": linha[3],
        "titulo_gerado_em": linha[4],
    }


# ============================================================
# VALIDAR PROVA DO AFILIADO
# ============================================================

def validar_afiliado(
    id_fila
):
    if not DB_PATH.exists():
        return (
            False,
            "Banco de dados não encontrado."
        )

    conexao = sqlite3.connect(
        DB_PATH
    )

    cursor = conexao.cursor()

    try:
        cursor.execute(
            """
            SELECT
                status,
                affiliate_url,
                affiliate_url_verificada,
                affiliate_url_verificada_em,
                affiliate_product_id,
                affiliate_item_id,
                affiliate_url_destino,
                affiliate_verificacao_modo
            FROM fila_publicacao
            WHERE id = ?
            LIMIT 1
            """,
            (
                id_fila,
            ),
        )

        linha = cursor.fetchone()

    except sqlite3.Error as erro:
        return (
            False,
            (
                "Erro ao consultar "
                "verificação do afiliado: "
                f"{erro}"
            )
        )

    finally:
        conexao.close()

    if not linha:
        return (
            False,
            "Fila não encontrada."
        )

    (
        status,
        affiliate_url,
        affiliate_url_verificada,
        affiliate_url_verificada_em,
        affiliate_product_id,
        affiliate_item_id,
        affiliate_url_destino,
        affiliate_verificacao_modo,
    ) = linha

    # --------------------------------------------------------
    # STATUS
    # --------------------------------------------------------

    if status != "pronto_publicar":
        return (
            False,
            (
                "Status inválido. "
                f"Atual: {status}"
            )
        )

    # --------------------------------------------------------
    # FLAG DE VERIFICAÇÃO
    # --------------------------------------------------------

    if affiliate_url_verificada != 1:
        return (
            False,
            "Link afiliado não está verificado."
        )

    if not affiliate_url_verificada_em:
        return (
            False,
            (
                "Link está marcado como verificado, "
                "mas não possui data de verificação."
            )
        )

    # --------------------------------------------------------
    # LINK CURTO
    # --------------------------------------------------------

    if not validar_link_curto(
        affiliate_url
    ):
        return (
            False,
            (
                "affiliate_url não é um "
                "meli.la válido."
            )
        )

    # --------------------------------------------------------
    # IDS
    # --------------------------------------------------------

    product_id = normalizar_ml_id(
        affiliate_product_id
    )

    item_id = normalizar_ml_id(
        affiliate_item_id
    )

    if not product_id:
        return (
            False,
            "Product ID do afiliado inválido."
        )

    if not item_id:
        return (
            False,
            "Item ID do afiliado inválido."
        )

    # --------------------------------------------------------
    # MODO DE PROVA
    # --------------------------------------------------------

    modo_esperado = (
        "gerador_edge"
        "+origin_item_exato"
        "+best_price"
    )

    if (
        affiliate_verificacao_modo
        != modo_esperado
    ):
        return (
            False,
            (
                "Modo de verificação não aceito. "
                "Encontrado: "
                f"{affiliate_verificacao_modo}"
            )
        )

    # --------------------------------------------------------
    # ORIGIN_URL SALVA
    # --------------------------------------------------------

    if not affiliate_url_destino:
        return (
            False,
            (
                "Origin URL da verificação "
                "não foi salva."
            )
        )

    try:
        parsed = urlparse(
            affiliate_url_destino
        )

    except Exception:
        return (
            False,
            "Origin URL inválida."
        )

    if (
        parsed.scheme != "https"
        or not host_mercado_livre(
            parsed.hostname
        )
    ):
        return (
            False,
            (
                "Origin URL não pertence "
                "ao Mercado Livre."
            )
        )

    caminho = unquote(
        parsed.path
        or ""
    ).upper()

    product_encontrado = re.search(
        r"/P/(MLB\d+)",
        caminho,
    )

    if not product_encontrado:
        return (
            False,
            (
                "Product ID não encontrado "
                "na Origin URL."
            )
        )

    product_destino = (
        product_encontrado
        .group(1)
        .upper()
    )

    if product_destino != product_id:
        return (
            False,
            (
                "Product ID da Origin URL "
                "não corresponde ao afiliado."
            )
        )

    query = parse_qs(
        parsed.query,
        keep_blank_values=True,
    )

    wid = normalizar_ml_id(
        (
            query.get(
                "wid"
            )
            or [
                None
            ]
        )[0]
    )

    if wid != item_id:
        return (
            False,
            (
                "wid da Origin URL não "
                "corresponde ao Item ID."
            )
        )

    pdp_filters = unquote(
        (
            query.get(
                "pdp_filters"
            )
            or [
                ""
            ]
        )[0]
    ).upper()

    if item_id not in pdp_filters:
        return (
            False,
            (
                "pdp_filters não contém "
                "o Item ID verificado."
            )
        )

    offer_type = str(
        (
            query.get(
                "offer_type"
            )
            or [
                ""
            ]
        )[0]
    ).upper()

    if offer_type != "BEST_PRICE":
        return (
            False,
            (
                "Origin URL não possui "
                "offer_type=BEST_PRICE."
            )
        )

    return (
        True,
        {
            "affiliate_url":
                affiliate_url,

            "product_id":
                product_id,

            "item_id":
                item_id,

            "destino":
                affiliate_url_destino,

            "modo":
                affiliate_verificacao_modo,
        }
    )


# ============================================================
# PROCESSAR UM ITEM
# ============================================================

def processar_item(
    id_fila
):
    # --------------------------------------------------------
    # TRAVA DE SEGURANÇA DO AFILIADO
    # --------------------------------------------------------

    afiliado_ok, prova = (
        validar_afiliado(
            id_fila
        )
    )

    if not afiliado_ok:
        return (
            False,
            (
                "Afiliado não passou "
                "na verificação: "
                f"{prova}"
            )
        )

    promocao = buscar_promocao(
        id_fila
    )

    if not promocao:
        return (
            False,
            "Produto não encontrado."
        )

    resultado = gerar_texto(
        promocao
    )

    if not resultado:
        return (
            False,
            (
                "Produto ainda não "
                "está pronto."
            )
        )

    (
        id_fila,
        texto,
        llm_funcionou,
        quantidade_cupons,
    ) = resultado

    salvo = salvar_mensagem_final(
        id_fila,
        texto,
    )

    if not salvo:
        return (
            False,
            (
                "Não foi possível "
                "salvar a mensagem."
            )
        )

    titulo_meta = buscar_metadados_titulo(
        id_fila
    )

    return (
        True,
        {
            "id":
                id_fila,

            "llm":
                llm_funcionou,

            "provedor":
                titulo_meta["titulo_ia_provedor"] or "python_fallback",

            "cupons":
                quantidade_cupons,

            "titulo_ia":
                titulo_meta[
                    "titulo_ia"
                ],

            "titulo_ia_provedor":
                titulo_meta[
                    "titulo_ia_provedor"
                ],

            "titulo_final":
                titulo_meta[
                    "titulo_final"
                ],

            "titulo_origem":
                titulo_meta[
                    "titulo_origem"
                ],

            "titulo_gerado_em":
                titulo_meta[
                    "titulo_gerado_em"
                ],

            "texto":
                texto,

            "affiliate_url":
                prova[
                    "affiliate_url"
                ],

            "affiliate_product_id":
                prova[
                    "product_id"
                ],

            "affiliate_item_id":
                prova[
                    "item_id"
                ],
        }
    )


# ============================================================
# PROCESSAR TODOS
# ============================================================

def processar_todos():
    garantir_colunas_mensagem()

    prontos = listar_prontos()

    if not prontos:
        return []

    resultados = []

    for item in prontos:
        id_fila = item[0]

        print(
            "\n================================"
        )

        print(
            "⚙️ PROCESSANDO FILA ID:",
            id_fila,
        )

        print(
            "================================"
        )

        try:
            sucesso, resultado = (
                processar_item(
                    id_fila
                )
            )

        except Exception as erro:
            sucesso = False

            resultado = str(
                erro
            )

        resultados.append(
            (
                id_fila,
                sucesso,
                resultado,
            )
        )

        if sucesso:
            print(
                "✅ Afiliado verificado."
            )

            print(
                "🔗 Link:",
                resultado[
                    "affiliate_url"
                ],
            )

            print(
                "📦 Product ID:",
                resultado[
                    "affiliate_product_id"
                ],
            )

            print(
                "🏷️ Item ID:",
                resultado[
                    "affiliate_item_id"
                ],
            )

            print(
                "✅ Mensagem gerada."
            )

            print(
                "🤖 LLM Router:",
                (
                    "OK"
                    if resultado["llm"]
                    else "fallback Python"
                ),
            )

            print(
                "🧠 Provedor de copy:",
                resultado[
                    "provedor"
                ],
            )

            print(
                "📝 Título final:",
                resultado[
                    "titulo_final"
                ],
            )

            print(
                "🏷️ Origem do título:",
                resultado[
                    "titulo_origem"
                ],
            )

            if resultado[
                "titulo_ia"
            ]:
                print(
                    "🤖 Título IA:",
                    resultado[
                        "titulo_ia"
                    ],
                )

                print(
                    "🧠 IA do título:",
                    resultado[
                        "titulo_ia_provedor"
                    ],
                )

            print(
                "🎟️ Cupons incluídos:",
                resultado[
                    "cupons"
                ],
            )

            print(
                "✅ Novo status: "
                "mensagem_pronta"
            )

        else:
            print(
                "🔒 NÃO PROCESSADO:"
            )

            print(
                resultado
            )

    return resultados


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\nPROCESSADOR AUTOMÁTICO "
        "DE PROMOÇÕES\n"
    )

    print(
        "🤖 Provedor de copy:",
        PROVEDOR_COPY_PADRAO,
    )

    print(
        "🔒 Exigindo afiliado "
        "validado antes de processar."
    )

    resultados = processar_todos()

    if not resultados:
        print(
            "ℹ️ Nenhum produto com "
            "status pronto_publicar."
        )

        return

    total = len(
        resultados
    )

    sucessos = sum(
        1
        for _, sucesso, _ in resultados
        if sucesso
    )

    erros = (
        total
        - sucessos
    )

    print(
        "\n================================"
    )

    print(
        "📊 RESUMO"
    )

    print(
        "================================"
    )

    print(
        "Encontrados:",
        total,
    )

    print(
        "Processados:",
        sucessos,
    )

    print(
        "Bloqueados/Erros:",
        erros,
    )


if __name__ == "__main__":
    executar()

import re
import sqlite3
from contextlib import closing

from pathlib import Path
from links_afiliado import link_afiliado_valido, sanitizar_url

from gerar_promocao import (
    listar_prontos,
    buscar_promocao,
    gerar_texto,
    salvar_mensagem_final,
)

from llm_router import (
    PROVEDOR_COPY_PADRAO,
)
from caminhos import resolver_caminho_banco, exigir_banco_existente
from seguranca_publicacao import garantir_seguranca_operacional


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


def validar_link_curto(affiliate_url):
    return link_afiliado_valido(affiliate_url)[0]


# ============================================================
# BUSCAR METADADOS DO TÍTULO
# ============================================================

def buscar_metadados_titulo(
    id_fila
):
    caminho = exigir_banco_existente(DB_PATH)
    with closing(sqlite3.connect(caminho.as_uri() + "?mode=ro", uri=True)) as conexao:
        cursor = conexao.cursor()
        cursor.execute("""
            SELECT titulo_ia, titulo_ia_provedor, titulo_final, titulo_origem, titulo_gerado_em
            FROM main.fila_publicacao WHERE id = ? LIMIT 1
        """, (id_fila,))
        linha = cursor.fetchone()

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

def garantir_colunas_mensagem():
    """Compatibilidade: valida o esquema instalado, sem migração implícita."""
    garantir_seguranca_operacional()


def validar_afiliado(id_fila):
    """Reutiliza a prova central no mesmo snapshot de leitura, sem gerar links."""
    from contextlib import closing
    from caminhos import exigir_banco_existente
    from seguranca_publicacao import validar_prova_afiliado_fila

    try:
        caminho = exigir_banco_existente(DB_PATH)
        with closing(sqlite3.connect(caminho.as_uri() + "?mode=ro", uri=True)) as conexao:
            cursor = conexao.cursor()
            cursor.execute("BEGIN")
            cursor.execute("""
                SELECT status, affiliate_url, affiliate_product_id, affiliate_item_id,
                       affiliate_url_destino, affiliate_verificacao_modo
                FROM main.fila_publicacao WHERE id = ? LIMIT 1
            """, (id_fila,))
            linha = cursor.fetchone()
            if not linha:
                return False, "Fila não encontrada."
            status, url, produto, item, destino, modo = linha
            if status != "pronto_publicar":
                return False, "Status inválido para preparar mensagem."
            valido, motivo = validar_prova_afiliado_fila(id_fila, url, conexao=conexao)
            if not valido:
                return False, motivo
            return True, dict(affiliate_url=url, product_id=normalizar_ml_id(produto),
                              item_id=normalizar_ml_id(item), destino=destino, modo=modo)
    except (sqlite3.Error, FileNotFoundError):
        return False, "Não foi possível consultar a prova do afiliado."


# ============================================================
# PROCESSAR UM ITEM
# ============================================================

def processar_item(
    id_fila
):
    from validacao_comercial import validar_fila
    elegivel, motivo, contexto_esperado = validar_fila(DB_PATH, id_fila)
    if not elegivel:
        return False, motivo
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

    afiliado_esperado = (prova["product_id"], prova["item_id"], prova["affiliate_url"])
    if (promocao[5], promocao[6], promocao[7]) != afiliado_esperado:
        return False, "Contexto do afiliado mudou antes da preparação da mensagem."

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
        contexto_esperado=contexto_esperado,
        promocao_esperada=promocao,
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

        except Exception:
            sucesso = False

            resultado = "preparacao_mensagem_inconclusiva"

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
                sanitizar_url(resultado["affiliate_url"]) or "link_nao_exibido",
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

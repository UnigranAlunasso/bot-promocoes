import sqlite3
from datetime import datetime

from llm_router import (
    gerar_copy,
    separar_copy,
    PROVEDOR_COPY_PADRAO,
    obter_ultimo_provedor_copy,
)

from cupom_hunter import (
    buscar_cupons_aplicaveis,
    calcular_desconto
)
from caminhos import resolver_caminho_banco
from seguranca_publicacao import garantir_seguranca_operacional


CAMINHO_BANCO = resolver_caminho_banco()

MAX_CUPONS_MENSAGEM = 3

GANCHO_FALLBACK = (
    "🔥 ACHADINHO NO RADAR!"
)


# ============================================================
# GARANTIR COLUNAS
# ============================================================

def garantir_colunas_mensagem():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        PRAGMA table_info(fila_publicacao)
    """)

    colunas = {
        linha[1]
        for linha in cursor.fetchall()
    }

    if "mensagem_final" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN mensagem_final TEXT
        """)

    if "copy_gerada_em" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN copy_gerada_em DATETIME
        """)

    if "titulo_ia" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN titulo_ia TEXT
        """)

    if "titulo_ia_provedor" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN titulo_ia_provedor TEXT
        """)

    if "titulo_final" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN titulo_final TEXT
        """)

    if "titulo_origem" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN titulo_origem TEXT
        """)

    if "titulo_gerado_em" not in colunas:
        cursor.execute("""
            ALTER TABLE fila_publicacao
            ADD COLUMN titulo_gerado_em DATETIME
        """)

    conexao.commit()
    conexao.close()


# ============================================================
# FORMATAR PREÇO
# ============================================================

def formatar_preco(valor):
    if valor is None:
        return "-"

    preco = f"{valor:,.2f}"

    preco = preco.replace(",", "X")
    preco = preco.replace(".", ",")
    preco = preco.replace("X", ".")

    return f"R$ {preco}"


# ============================================================
# FORMATAR NÚMERO
# ============================================================

def formatar_numero(valor):
    if valor is None:
        return "-"

    if float(valor).is_integer():
        return str(
            int(valor)
        )

    return (
        f"{valor:.2f}"
        .replace(".", ",")
    )


# ============================================================
# FORMATAR DATA DE CUPOM
# ============================================================

def formatar_data_cupom(valor):
    if not valor:
        return None

    formatos = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d"
    ]

    for formato in formatos:
        try:
            data = datetime.strptime(
                valor,
                formato
            )

            if formato == "%Y-%m-%d":
                return data.strftime(
                    "%d/%m/%Y"
                )

            return data.strftime(
                "%d/%m/%Y %H:%M"
            )

        except ValueError:
            continue

    return valor


# ============================================================
# LISTAR PRONTOS
# ============================================================

def listar_prontos():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            produto,
            preco,
            categoria

        FROM fila_publicacao

        WHERE status = 'pronto_publicar'

          AND affiliate_url IS NOT NULL

        ORDER BY opportunity_score DESC
    """)

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# BUSCAR PROMOÇÃO
# ============================================================

def buscar_promocao(id_fila):
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            categoria,
            termo,
            produto,
            preco,
            product_id,
            item_id,
            affiliate_url,
            opportunity_score,
            status

        FROM fila_publicacao

        WHERE id = ?
    """, (
        id_fila,
    ))

    resultado = cursor.fetchone()

    conexao.close()

    return resultado


# ============================================================
# EXTRAIR TÍTULO DA MENSAGEM
# ============================================================

def extrair_titulo_mensagem(texto):
    if not texto:
        return None

    for linha in texto.splitlines():
        linha = linha.strip()

        if not linha:
            continue

        return linha.strip("*").strip()

    return None


# ============================================================
# SALVAR MENSAGEM
# ============================================================

def salvar_mensagem_final(
    id_fila,
    texto,
    *, contexto_esperado=None, promocao_esperada=None,
):
    titulo = extrair_titulo_mensagem(
        texto
    )

    usou_fallback = (
        titulo
        == GANCHO_FALLBACK
    )

    if titulo and not usou_fallback:
        titulo_ia = titulo
        titulo_ia_provedor = (
            obter_ultimo_provedor_copy()
            or PROVEDOR_COPY_PADRAO
        )
        titulo_origem = "ia"

    else:
        titulo_ia = None
        titulo_ia_provedor = None
        titulo_origem = "python_fallback"

    titulo_final = (
        titulo
        or GANCHO_FALLBACK
    )

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    try:
        return _persistir_mensagem(conexao, id_fila, texto, titulo_ia,
                                   titulo_ia_provedor, titulo_final, titulo_origem,
                                   contexto_esperado=contexto_esperado, promocao_esperada=promocao_esperada)
    except BaseException:
        conexao.rollback()
        raise
    finally:
        conexao.close()


def _persistir_mensagem(conexao, id_fila, texto, titulo_ia,
                       titulo_ia_provedor, titulo_final, titulo_origem,
                       *, contexto_esperado=None, promocao_esperada=None):
    cursor = conexao.cursor()
    cursor.execute("BEGIN IMMEDIATE")
    garantir_seguranca_operacional(conexao=conexao)
    from validacao_comercial import validar_fila
    elegivel, _, contexto_atual = validar_fila(CAMINHO_BANCO, id_fila, conexao=conexao)
    if not elegivel or contexto_esperado is not None and contexto_atual != contexto_esperado:
        conexao.rollback()
        return False
    atual = cursor.execute("""SELECT id,categoria,termo,produto,preco,product_id,item_id,
        affiliate_url,opportunity_score,status FROM main.fila_publicacao WHERE id=?""", (id_fila,)).fetchone()
    if promocao_esperada is not None and atual != tuple(promocao_esperada):
        conexao.rollback()
        return False
    from seguranca_publicacao import validar_prova_afiliado_fila
    if not validar_prova_afiliado_fila(id_fila, mensagem=texto, conexao=conexao)[0]:
        conexao.rollback()
        return False
    cursor.execute("""
        UPDATE fila_publicacao

        SET
            mensagem_final = ?,
            copy_gerada_em = CURRENT_TIMESTAMP,
            titulo_ia = ?,
            titulo_ia_provedor = ?,
            titulo_final = ?,
            titulo_origem = ?,
            titulo_gerado_em = CURRENT_TIMESTAMP,
            status = 'mensagem_pronta'

        WHERE id = ?
    """, (
        texto,
        titulo_ia,
        titulo_ia_provedor,
        titulo_final,
        titulo_origem,
        id_fila
    ))

    conexao.commit()

    alterados = cursor.rowcount

    return alterados > 0


# ============================================================
# FORMATAR UM CUPOM
# ============================================================

def formatar_cupom_mensagem(
    cupom,
    preco
):
    linhas = []

    if cupom.get(
        "somente_novos_usuarios"
    ):
        linhas.append(
            "🎟️ CUPOM — SOMENTE NOVOS USUÁRIOS"
        )

    else:
        linhas.append(
            "🎟️ CUPOM VERIFICADO"
        )

    linhas.append(
        f"Código: {cupom['codigo']}"
    )

    tipo = (
        cupom.get(
            "tipo_desconto"
        )
        or ""
    ).lower()

    valor_desconto = (
        cupom.get(
            "valor_desconto"
        )
        or 0
    )

    if tipo == "percentual":
        linhas.append(
            (
                "Desconto: "
                f"{formatar_numero(valor_desconto)}%"
            )
        )

    elif tipo == "fixo":
        linhas.append(
            (
                "Desconto: "
                f"{formatar_preco(valor_desconto)}"
            )
        )

    valor_minimo = (
        cupom.get(
            "valor_minimo"
        )
        or 0
    )

    if valor_minimo > 0:
        linhas.append(
            (
                "Compra mínima: "
                f"{formatar_preco(valor_minimo)}"
            )
        )

    desconto_maximo = cupom.get(
        "desconto_maximo"
    )

    if desconto_maximo is not None:
        linhas.append(
            (
                "Desconto máximo: "
                f"{formatar_preco(desconto_maximo)}"
            )
        )

    desconto_estimado = calcular_desconto(
        cupom,
        preco
    )

    if desconto_estimado is not None:
        preco_estimado = max(
            0,
            preco - desconto_estimado
        )

        linhas.append(
            (
                "Se aplicado integralmente: "
                f"{formatar_preco(preco_estimado)}"
            )
        )

    fim = formatar_data_cupom(
        cupom.get(
            "fim"
        )
    )

    if fim:
        linhas.append(
            f"Validade informada: {fim}"
        )

    return "\n".join(
        linhas
    )


# ============================================================
# BUSCAR CUPONS VERIFICADOS
# ============================================================

def buscar_cupons_promocao(
    product_id,
    item_id,
    categoria,
    preco
):
    try:
        # novo_usuario=True aqui NÃO significa que
        # quem está lendo é novo usuário.
        #
        # Significa que queremos trazer também
        # cupons restritos a novos usuários para
        # identificá-los claramente na mensagem.

        cupons = buscar_cupons_aplicaveis(
            product_id=product_id,
            item_id=item_id,
            categoria=categoria,
            preco=preco,
            novo_usuario=True
        )

    except Exception as erro:
        print(
            "\n⚠️ Erro consultando cupons:"
        )

        print(
            erro
        )

        return []

    # ========================================================
    # ORDENAR PELO DESCONTO REAL PARA ESTE PREÇO
    # ========================================================

    def valor_desconto_real(cupom):
        desconto = calcular_desconto(
            cupom,
            preco
        )

        if desconto is None:
            return 0

        return desconto

    cupons.sort(
        key=valor_desconto_real,
        reverse=True
    )

    return cupons[
        :MAX_CUPONS_MENSAGEM
    ]


# ============================================================
# MONTAR BLOCO DE CUPONS
# ============================================================

def montar_bloco_cupons(
    product_id,
    item_id,
    categoria,
    preco
):
    cupons = buscar_cupons_promocao(
        product_id=product_id,
        item_id=item_id,
        categoria=categoria,
        preco=preco
    )

    if not cupons:
        return (
            "",
            0
        )

    blocos = []

    for cupom in cupons:
        blocos.append(
            formatar_cupom_mensagem(
                cupom,
                preco
            )
        )

    texto = "\n\n".join(
        blocos
    )

    return (
        texto,
        len(cupons)
    )


# ============================================================
# GERAR TEXTO
# ============================================================

def gerar_texto(promocao):
    from validacao_comercial import validar_fila
    if not validar_fila(CAMINHO_BANCO, promocao[0])[0]:
        return None
    (
        id_fila,
        categoria,
        termo,
        produto,
        preco,
        product_id,
        item_id,
        affiliate_url,
        opportunity_score,
        status
    ) = promocao

    if status != "pronto_publicar":
        return None

    if not affiliate_url:
        return None

    preco_formatado = formatar_preco(
        preco
    )

    # ========================================================
    # CUPONS: SOMENTE DADOS VERIFICADOS
    # ========================================================

    bloco_cupons, quantidade_cupons = (
        montar_bloco_cupons(
            product_id=product_id,
            item_id=item_id,
            categoria=categoria,
            preco=preco
        )
    )

    # ========================================================
    # LLM ROUTER GERA SOMENTE O GANCHO
    # ========================================================

    try:
        resposta_llm = gerar_copy(
            produto=produto,
            categoria=categoria
        )

        chamada, _ = separar_copy(
            resposta_llm
        )

        usou_fallback = (
            chamada
            == GANCHO_FALLBACK
        )

        llm_funcionou = (
            not usou_fallback
        )

    except Exception:
        print("\n⚠️ LLM Router indisponível; usando fallback Python.")

        chamada = GANCHO_FALLBACK

        llm_funcionou = False

    # ========================================================
    # PYTHON MONTA SOMENTE FATOS
    # ========================================================

    partes = [
        f"*{chamada}*",
        produto,
        f"💸 Por: {preco_formatado} 📡"
    ]

    if bloco_cupons:
        partes.append(
            bloco_cupons
        )

    partes.append(
        (
            "🛒 Ver oferta:\n"
            f"{affiliate_url}"
        )
    )

    texto = "\n\n".join(
        partes
    )

    return (
        id_fila,
        texto,
        llm_funcionou,
        quantidade_cupons
    )


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    garantir_colunas_mensagem()

    print(
        "\nGERADOR DE PROMOÇÕES\n"
    )

    print(
        "🤖 Provedor de copy configurado:",
        PROVEDOR_COPY_PADRAO
    )

    prontos = listar_prontos()

    if not prontos:
        print(
            "Nenhum produto aguardando "
            "geração de mensagem."
        )

        return

    print(
        "Produtos disponíveis:\n"
    )

    for item in prontos:
        id_fila = item[0]
        produto = item[1]
        preco = item[2]
        categoria = item[3]

        print(
            f"ID {id_fila} | "
            f"{categoria} | "
            f"{produto} | "
            f"{formatar_preco(preco)}"
        )

    print()

    try:
        id_escolhido = int(
            input(
                "ID da promoção: "
            )
        )

    except ValueError:
        print(
            "❌ ID inválido."
        )

        return

    promocao = buscar_promocao(
        id_escolhido
    )

    if not promocao:
        print(
            "❌ Produto não encontrado."
        )

        return

    from validacao_comercial import validar_fila
    elegivel, _, contexto_esperado = validar_fila(CAMINHO_BANCO, id_escolhido)
    if not elegivel:
        print("Triagem comercial bloqueou a preparação.")
        return

    resultado = gerar_texto(
        promocao
    )

    if not resultado:
        print(
            "❌ Esse produto ainda não está "
            "pronto para gerar mensagem."
        )

        return

    (
        id_fila,
        texto,
        llm_funcionou,
        quantidade_cupons
    ) = resultado

    print(
        "\n================================"
    )

    print(
        "📢 TEXTO FINAL DA PROMOÇÃO"
    )

    print(
        "================================\n"
    )

    print(
        texto
    )

    print(
        "\n================================"
    )

    if llm_funcionou:
        print(
            "🤖 Gancho criado pelo "
            "LLM Router."
        )

        print(
            "Provedor configurado:",
            PROVEDOR_COPY_PADRAO
        )

        print(
            "IA realmente escolhida:",
            obter_ultimo_provedor_copy()
            or PROVEDOR_COPY_PADRAO
        )

        print(
            "💾 Título será salvo como "
            "origem: ia"
        )

    else:
        print(
            "⚠️ Foi usado o gancho padrão "
            "do Python."
        )

        print(
            "💾 Título será salvo como "
            "origem: python_fallback"
        )

    print(
        "🔒 Produto, preço, link e cupons "
        "vieram de dados verificados."
    )

    if quantidade_cupons:
        print(
            "🎟️ Cupons incluídos:",
            quantidade_cupons
        )

    else:
        print(
            "ℹ️ Nenhum cupom verificado "
            "aplicável foi incluído."
        )

    salvo = salvar_mensagem_final(
        id_fila,
        texto,
        contexto_esperado=contexto_esperado,
        promocao_esperada=promocao,
    )

    if salvo:
        print(
            "💾 Mensagem salva no banco."
        )

        print(
            "✅ Status alterado para: "
            "mensagem_pronta"
        )

    else:
        print(
            "❌ Não foi possível salvar "
            "a mensagem."
        )


if __name__ == "__main__":
    executar()

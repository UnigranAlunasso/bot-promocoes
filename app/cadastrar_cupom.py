import sqlite3
from datetime import datetime
from pathlib import Path

from cupom_hunter import garantir_tabelas


# ============================================================
# CAMINHOS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

CAMINHO_BANCO = (
    BASE_DIR
    / "data"
    / "promocoes.db"
)


# ============================================================
# FORMATAR DINHEIRO
# ============================================================

def formatar_dinheiro(valor):
    if valor is None:
        return "-"

    return (
        f"R$ {valor:.2f}"
        .replace(".", ",")
    )


# ============================================================
# BUSCAR PRODUTO DA FILA
# ============================================================

def buscar_produto_fila(
    fila_id
):
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            categoria,
            product_id,
            item_id,
            produto,
            preco,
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
# LER FLOAT OPCIONAL
# ============================================================

def ler_float(
    mensagem,
    padrao=None
):
    entrada = input(
        mensagem
    ).strip()

    if not entrada:
        return padrao

    entrada = (
        entrada
        .replace("R$", "")
        .replace(" ", "")
        .replace(",", ".")
    )

    try:
        valor = float(
            entrada
        )

    except ValueError:
        print(
            "❌ Número inválido."
        )

        return None

    if valor < 0:
        print(
            "❌ O valor não pode ser negativo."
        )

        return None

    return valor


# ============================================================
# LER SIM / NÃO
# ============================================================

def ler_booleano(
    mensagem
):
    while True:
        entrada = input(
            mensagem
        ).strip().lower()

        if entrada in {
            "s",
            "sim"
        }:
            return True

        if entrada in {
            "n",
            "nao",
            "não"
        }:
            return False

        print(
            "Digite s ou n."
        )


# ============================================================
# VALIDAR DATA
# ============================================================

def validar_data(
    entrada
):
    if not entrada:
        return None

    formatos = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d"
    ]

    for formato in formatos:
        try:
            data = datetime.strptime(
                entrada,
                formato
            )

            return data.strftime(
                "%Y-%m-%d %H:%M:%S"
            )

        except ValueError:
            continue

    return False


# ============================================================
# CADASTRAR CUPOM
# ============================================================

def salvar_cupom(
    codigo,
    descricao,
    tipo_desconto,
    valor_desconto,
    desconto_maximo,
    valor_minimo,
    somente_novos,
    inicio,
    fim,
    fonte,
    fonte_url,
    categoria,
    product_id,
    item_id
):
    garantir_tabelas()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    agora = datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    # ========================================================
    # CUPOM
    # ========================================================

    cursor.execute("""
        INSERT INTO cupons (
            codigo,
            descricao,
            tipo_desconto,
            valor_desconto,
            desconto_maximo,
            valor_minimo,
            somente_novos_usuarios,
            inicio,
            fim,
            fonte,
            fonte_url,
            verificado_em,
            ativo
        )
        VALUES (
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            1
        )

        ON CONFLICT (
            codigo,
            fonte
        )

        DO UPDATE SET
            descricao =
                excluded.descricao,

            tipo_desconto =
                excluded.tipo_desconto,

            valor_desconto =
                excluded.valor_desconto,

            desconto_maximo =
                excluded.desconto_maximo,

            valor_minimo =
                excluded.valor_minimo,

            somente_novos_usuarios =
                excluded.somente_novos_usuarios,

            inicio =
                excluded.inicio,

            fim =
                excluded.fim,

            fonte_url =
                excluded.fonte_url,

            verificado_em =
                excluded.verificado_em,

            ativo = 1
    """, (
        codigo,
        descricao,
        tipo_desconto,
        valor_desconto,
        desconto_maximo,
        valor_minimo,
        int(somente_novos),
        inicio,
        fim,
        fonte,
        fonte_url,
        agora
    ))

    # ========================================================
    # DESCOBRIR ID DO CUPOM
    # ========================================================

    cursor.execute("""
        SELECT id
        FROM cupons
        WHERE codigo = ?
          AND fonte = ?
    """, (
        codigo,
        fonte
    ))

    resultado = cursor.fetchone()

    if not resultado:
        conexao.close()

        return (
            False,
            "Não foi possível localizar o cupom salvo."
        )

    cupom_id = resultado[0]

    # ========================================================
    # APLICABILIDADE AO PRODUTO
    # ========================================================

    cursor.execute("""
        INSERT INTO cupom_aplicabilidade (
            cupom_id,
            product_id,
            item_id,
            categoria,
            aplicavel,
            verificado_em,
            observacao
        )

        VALUES (
            ?, ?, ?, ?,
            1,
            ?,
            ?
        )

        ON CONFLICT (
            cupom_id,
            product_id,
            item_id
        )

        DO UPDATE SET
            categoria =
                excluded.categoria,

            aplicavel = 1,

            verificado_em =
                excluded.verificado_em,

            observacao =
                excluded.observacao
    """, (
        cupom_id,
        product_id,
        item_id,
        categoria,
        agora,
        "Aplicabilidade confirmada manualmente."
    ))

    conexao.commit()
    conexao.close()

    return (
        True,
        cupom_id
    )


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    garantir_tabelas()

    print(
        "\n🎟️ CADASTRAR CUPOM VERIFICADO\n"
    )

    try:
        fila_id = int(
            input(
                "Fila ID do produto: "
            )
        )

    except ValueError:
        print(
            "❌ ID inválido."
        )

        return

    produto = buscar_produto_fila(
        fila_id
    )

    if not produto:
        print(
            "❌ Produto não encontrado na fila."
        )

        return

    (
        id_fila,
        categoria,
        product_id,
        item_id,
        nome_produto,
        preco,
        status
    ) = produto

    print(
        "\n================================"
    )

    print(
        "📦 PRODUTO"
    )

    print(
        "================================"
    )

    print(
        "Fila ID:",
        id_fila
    )

    print(
        "Produto:",
        nome_produto
    )

    print(
        "Categoria:",
        categoria
    )

    print(
        "Product ID:",
        product_id
    )

    print(
        "Item ID:",
        item_id
    )

    print(
        "Preço:",
        formatar_dinheiro(
            preco
        )
    )

    print(
        "Status:",
        status
    )

    # ========================================================
    # CÓDIGO
    # ========================================================

    codigo = input(
        "\nCódigo do cupom: "
    ).strip().upper()

    if not codigo:
        print(
            "❌ Código obrigatório."
        )

        return

    descricao = input(
        "Descrição curta do cupom: "
    ).strip()

    # ========================================================
    # TIPO
    # ========================================================

    print(
        "\nTipo de desconto:"
    )

    print(
        "1 = valor fixo"
    )

    print(
        "2 = percentual"
    )

    tipo = input(
        "Escolha: "
    ).strip()

    if tipo == "1":
        tipo_desconto = "fixo"

    elif tipo == "2":
        tipo_desconto = "percentual"

    else:
        print(
            "❌ Tipo inválido."
        )

        return

    valor_desconto = ler_float(
        "Valor do desconto: "
    )

    if valor_desconto is None:
        return

    # ========================================================
    # LIMITE MÁXIMO
    # ========================================================

    if tipo_desconto == "percentual":
        desconto_maximo = ler_float(
            (
                "Desconto máximo em R$ "
                "(ENTER se não houver): "
            ),
            None
        )

    else:
        desconto_maximo = None

    # ========================================================
    # COMPRA MÍNIMA
    # ========================================================

    valor_minimo = ler_float(
        (
            "Valor mínimo da compra "
            "(ENTER = R$ 0): "
        ),
        0
    )

    if valor_minimo is None:
        return

    # ========================================================
    # NOVO USUÁRIO
    # ========================================================

    somente_novos = ler_booleano(
        "Somente novos usuários? (s/n): "
    )

    # ========================================================
    # VALIDADE
    # ========================================================

    print(
        "\nDatas podem ficar vazias."
    )

    print(
        "Formato recomendado:"
    )

    print(
        "2026-09-30 23:59:59"
    )

    inicio_input = input(
        "Início: "
    ).strip()

    inicio = validar_data(
        inicio_input
    )

    if inicio is False:
        print(
            "❌ Data inicial inválida."
        )

        return

    fim_input = input(
        "Fim: "
    ).strip()

    fim = validar_data(
        fim_input
    )

    if fim is False:
        print(
            "❌ Data final inválida."
        )

        return

    if (
        inicio
        and fim
        and fim < inicio
    ):
        print(
            "❌ A data final não pode "
            "ser anterior à inicial."
        )

        return

    # ========================================================
    # FONTE
    # ========================================================

    print(
        "\n⚠️ Informe de onde você confirmou "
        "esse cupom."
    )

    fonte = input(
        "Fonte (ex: Mercado Livre): "
    ).strip()

    if not fonte:
        print(
            "❌ A fonte é obrigatória."
        )

        return

    fonte_url = input(
        "URL pública da fonte (se houver): "
    ).strip()

    # ========================================================
    # RESUMO
    # ========================================================

    print(
        "\n================================"
    )

    print(
        "🎟️ RESUMO DO CUPOM"
    )

    print(
        "================================"
    )

    print(
        "Produto:",
        nome_produto
    )

    print(
        "Código:",
        codigo
    )

    print(
        "Tipo:",
        tipo_desconto
    )

    if tipo_desconto == "percentual":
        print(
            "Desconto:",
            f"{valor_desconto}%"
        )

    else:
        print(
            "Desconto:",
            formatar_dinheiro(
                valor_desconto
            )
        )

    print(
        "Compra mínima:",
        formatar_dinheiro(
            valor_minimo
        )
    )

    print(
        "Desconto máximo:",
        formatar_dinheiro(
            desconto_maximo
        )
    )

    print(
        "Somente novos usuários:",
        somente_novos
    )

    print(
        "Início:",
        inicio or "-"
    )

    print(
        "Fim:",
        fim or "-"
    )

    print(
        "Fonte:",
        fonte
    )

    if fonte_url:
        print(
            "URL:",
            fonte_url
        )

    print(
        "\n⚠️ Ao confirmar, você declara que "
        "verificou que esse cupom se aplica "
        "a ESTE produto."
    )

    confirmacao = input(
        "Digite VERIFICADO para salvar: "
    ).strip()

    if confirmacao != "VERIFICADO":
        print(
            "❌ Cadastro cancelado."
        )

        return

    # ========================================================
    # SALVAR
    # ========================================================

    sucesso, resultado = salvar_cupom(
        codigo=codigo,
        descricao=descricao,
        tipo_desconto=tipo_desconto,
        valor_desconto=valor_desconto,
        desconto_maximo=desconto_maximo,
        valor_minimo=valor_minimo,
        somente_novos=somente_novos,
        inicio=inicio,
        fim=fim,
        fonte=fonte,
        fonte_url=fonte_url,
        categoria=categoria,
        product_id=product_id,
        item_id=item_id
    )

    if sucesso:
        print(
            "\n✅ CUPOM SALVO."
        )

        print(
            "Cupom ID:",
            resultado
        )

        print(
            "✅ Aplicabilidade ao produto "
            "também foi registrada."
        )

    else:
        print(
            "\n❌ Não foi possível salvar."
        )

        print(
            resultado
        )


if __name__ == "__main__":
    executar()
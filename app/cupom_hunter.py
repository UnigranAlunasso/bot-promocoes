import sqlite3
from datetime import datetime
from pathlib import Path

from caminhos import resolver_caminho_banco
from contratos_sqlite import exigir_contratos_existentes


# ============================================================
# CAMINHOS
# ============================================================

CAMINHO_BANCO = resolver_caminho_banco()


# ============================================================
# CRIAR TABELAS
# ============================================================

def garantir_tabelas():
    exigir_contratos_existentes(CAMINHO_BANCO, ("cupons", "cupom_aplicabilidade"))
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    # --------------------------------------------------------
    # CUPONS
    # --------------------------------------------------------

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cupons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            codigo TEXT NOT NULL,

            descricao TEXT,

            tipo_desconto TEXT,
            valor_desconto REAL,
            desconto_maximo REAL,

            valor_minimo REAL DEFAULT 0,

            somente_novos_usuarios INTEGER DEFAULT 0,

            inicio DATETIME,
            fim DATETIME,

            fonte TEXT,
            fonte_url TEXT,

            verificado_em DATETIME,

            ativo INTEGER DEFAULT 1,

            UNIQUE (
                codigo,
                fonte
            )
        )
    """)

    # --------------------------------------------------------
    # APLICABILIDADE POR PRODUTO
    # --------------------------------------------------------

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cupom_aplicabilidade (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            cupom_id INTEGER NOT NULL,

            product_id TEXT,
            item_id TEXT,
            categoria TEXT,

            aplicavel INTEGER NOT NULL DEFAULT 0,

            verificado_em DATETIME,

            observacao TEXT,

            UNIQUE (
                cupom_id,
                product_id,
                item_id
            ),

            FOREIGN KEY (
                cupom_id
            )
            REFERENCES cupons(id)
        )
    """)

    conexao.commit()
    conexao.close()


# ============================================================
# VERIFICAR DATA
# ============================================================

def cupom_no_periodo(
    inicio,
    fim
):
    agora = datetime.now()

    if inicio:
        try:
            data_inicio = datetime.fromisoformat(
                inicio
            )

            if agora < data_inicio:
                return False

        except ValueError:
            return False

    if fim:
        try:
            data_fim = datetime.fromisoformat(
                fim
            )

            if agora > data_fim:
                return False

        except ValueError:
            return False

    return True


# ============================================================
# BUSCAR CUPONS APLICÁVEIS
# ============================================================

def buscar_cupons_aplicaveis(
    product_id,
    item_id,
    categoria,
    preco,
    novo_usuario=False
):
    garantir_tabelas()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            c.id,
            c.codigo,
            c.descricao,
            c.tipo_desconto,
            c.valor_desconto,
            c.desconto_maximo,
            c.valor_minimo,
            c.somente_novos_usuarios,
            c.inicio,
            c.fim,
            c.fonte,
            c.fonte_url,
            c.verificado_em,

            a.product_id,
            a.item_id,
            a.categoria,
            a.aplicavel,
            a.verificado_em

        FROM cupons c

        INNER JOIN cupom_aplicabilidade a
            ON a.cupom_id = c.id

        WHERE c.ativo = 1
          AND a.aplicavel = 1

          AND (
                a.item_id = ?
                OR a.product_id = ?
          )

        ORDER BY
            c.valor_desconto DESC,
            c.id ASC
    """, (
        item_id,
        product_id
    ))

    resultados = cursor.fetchall()

    conexao.close()

    aplicaveis = []

    for item in resultados:
        (
            cupom_id,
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
            cupom_verificado_em,

            product_id_validado,
            item_id_validado,
            categoria_validada,
            aplicavel,
            aplicabilidade_verificada_em
        ) = item

        # ====================================================
        # VALIDADE
        # ====================================================

        if not cupom_no_periodo(
            inicio,
            fim
        ):
            continue

        # ====================================================
        # VALOR MÍNIMO
        # ====================================================

        valor_minimo = (
            valor_minimo
            or 0
        )

        if preco < valor_minimo:
            continue

        # ====================================================
        # NOVO USUÁRIO
        # ====================================================

        if (
            somente_novos
            and not novo_usuario
        ):
            continue

        # ====================================================
        # EXIGE VERIFICAÇÃO
        # ====================================================

        if not cupom_verificado_em:
            continue

        if not aplicabilidade_verificada_em:
            continue

        aplicaveis.append({
            "id":
                cupom_id,

            "codigo":
                codigo,

            "descricao":
                descricao,

            "tipo_desconto":
                tipo_desconto,

            "valor_desconto":
                valor_desconto,

            "desconto_maximo":
                desconto_maximo,

            "valor_minimo":
                valor_minimo,

            "somente_novos_usuarios":
                bool(somente_novos),

            "inicio":
                inicio,

            "fim":
                fim,

            "fonte":
                fonte,

            "fonte_url":
                fonte_url,

            "verificado_em":
                cupom_verificado_em
        })

    return aplicaveis


# ============================================================
# CALCULAR DESCONTO ESTIMADO
# ============================================================

def calcular_desconto(
    cupom,
    preco
):
    tipo = (
        cupom.get(
            "tipo_desconto"
        )
        or ""
    ).lower()

    valor = (
        cupom.get(
            "valor_desconto"
        )
        or 0
    )

    maximo = cupom.get(
        "desconto_maximo"
    )

    if tipo == "fixo":
        desconto = valor

    elif tipo == "percentual":
        desconto = (
            preco
            * valor
            / 100
        )

    else:
        return None

    if maximo is not None:
        desconto = min(
            desconto,
            maximo
        )

    desconto = min(
        desconto,
        preco
    )

    return round(
        desconto,
        2
    )


# ============================================================
# FORMATAR CUPOM
# ============================================================

def formatar_cupom(
    cupom,
    preco
):
    linhas = []

    if cupom[
        "somente_novos_usuarios"
    ]:
        linhas.append(
            "🎟️ CUPOM PARA NOVOS USUÁRIOS"
        )

    else:
        linhas.append(
            "🎟️ CUPOM VERIFICADO"
        )

    linhas.append(
        f"Código: {cupom['codigo']}"
    )

    if (
        cupom["valor_minimo"]
        and cupom["valor_minimo"] > 0
    ):
        linhas.append(
            (
                "Compra mínima: "
                f"R$ {cupom['valor_minimo']:.2f}"
            ).replace(
                ".",
                ","
            )
        )

    desconto = calcular_desconto(
        cupom,
        preco
    )

    if desconto is not None:
        linhas.append(
            (
                "Desconto estimado: "
                f"R$ {desconto:.2f}"
            ).replace(
                ".",
                ","
            )
        )

    if cupom["fim"]:
        linhas.append(
            f"Validade: {cupom['fim']}"
        )

    return "\n".join(
        linhas
    )


# ============================================================
# PROCURAR CUPOM PARA ITEM DA FILA
# ============================================================

def procurar_para_fila(
    fila_id,
    novo_usuario=False
):
    garantir_tabelas()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            product_id,
            item_id,
            categoria,
            produto,
            preco
        FROM fila_publicacao
        WHERE id = ?
    """, (
        fila_id,
    ))

    resultado = cursor.fetchone()

    conexao.close()

    if not resultado:
        return (
            False,
            "Produto da fila não encontrado.",
            []
        )

    (
        product_id,
        item_id,
        categoria,
        produto,
        preco
    ) = resultado

    cupons = buscar_cupons_aplicaveis(
        product_id=product_id,
        item_id=item_id,
        categoria=categoria,
        preco=preco,
        novo_usuario=novo_usuario
    )

    return (
        True,
        produto,
        cupons
    )


# ============================================================
# TESTE
# ============================================================

def executar():
    garantir_tabelas()

    print(
        "\n🎟️ CUPOM HUNTER\n"
    )

    print(
        "✅ Banco de cupons preparado."
    )

    print(
        "✅ Aplicabilidade por produto preparada."
    )

    print(
        "✅ Regra de valor mínimo preparada."
    )

    print(
        "✅ Regra de novo usuário preparada."
    )

    print(
        "✅ Validade preparada."
    )

    print(
        "✅ Verificação obrigatória preparada."
    )

    print()

    try:
        fila_id = int(
            input(
                "Fila ID para procurar cupom: "
            )
        )

    except ValueError:
        print(
            "❌ ID inválido."
        )

        return

    sucesso, produto, cupons = (
        procurar_para_fila(
            fila_id=fila_id,
            novo_usuario=False
        )
    )

    if not sucesso:
        print(
            produto
        )

        return

    print(
        "\nProduto:"
    )

    print(
        produto
    )

    if not cupons:
        print(
            "\nℹ️ Nenhum cupom VERIFICADO "
            "para esse produto."
        )

        print(
            "O bot não vai inventar "
            "nem exibir cupom duvidoso."
        )

        return

    print(
        "\n🔥 CUPONS APLICÁVEIS\n"
    )

    for cupom in cupons:
        print(
            "----------------------------"
        )

        print(
            formatar_cupom(
                cupom,
                preco=0
            )
        )


if __name__ == "__main__":
    executar()

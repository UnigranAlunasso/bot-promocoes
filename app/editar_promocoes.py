import sqlite3

from llm_router import (
    validar_chamada,
)
from caminhos import resolver_caminho_banco


CAMINHO_BANCO = resolver_caminho_banco()


# ============================================================
# FORMATAR PREÇO
# ============================================================

def formatar_preco(valor):
    preco = f"{valor:,.2f}"

    preco = preco.replace(",", "X")
    preco = preco.replace(".", ",")
    preco = preco.replace("X", ".")

    return f"R$ {preco}"


# ============================================================
# GARANTIR COLUNAS DE TÍTULO
# ============================================================

def garantir_colunas_titulo():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute(
        """
        PRAGMA table_info(fila_publicacao)
        """
    )

    colunas = {
        linha[1]
        for linha in cursor.fetchall()
    }

    desejadas = {
        "copy_editada_em":
            "DATETIME",

        "titulo_ia":
            "TEXT",

        "titulo_ia_provedor":
            "TEXT",

        "titulo_manual":
            "TEXT",

        "titulo_final":
            "TEXT",

        "titulo_origem":
            "TEXT",

        "titulo_gerado_em":
            "DATETIME",

        "titulo_editado_em":
            "DATETIME",
    }

    for nome, tipo in desejadas.items():
        if nome not in colunas:
            cursor.execute(
                f"""
                ALTER TABLE fila_publicacao
                ADD COLUMN {nome} {tipo}
                """
            )

    conexao.commit()
    conexao.close()


# ============================================================
# LISTAR MENSAGENS PRONTAS
# ============================================================

def listar_mensagens():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute(
        """
        SELECT
            id,
            produto,
            preco,
            mensagem_final,
            titulo_final,
            titulo_origem,
            titulo_ia_provedor
        FROM fila_publicacao
        WHERE status = 'mensagem_pronta'
          AND mensagem_final IS NOT NULL
        ORDER BY opportunity_score DESC
        """
    )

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

    cursor.execute(
        """
        SELECT
            id,
            produto,
            preco,
            affiliate_url,
            mensagem_final,
            status,
            titulo_ia,
            titulo_ia_provedor,
            titulo_manual,
            titulo_final,
            titulo_origem
        FROM fila_publicacao
        WHERE id = ?
        """,
        (
            id_fila,
        ),
    )

    resultado = cursor.fetchone()

    conexao.close()

    return resultado


# ============================================================
# TÍTULO / MENSAGEM
# ============================================================

def pegar_titulo_atual(mensagem):
    if not mensagem:
        return None

    for linha in mensagem.splitlines():
        linha = linha.strip()

        if linha:
            return linha.strip(
                "*"
            ).strip()

    return None


def substituir_titulo(
    mensagem,
    titulo
):
    if not mensagem:
        return None

    linhas = mensagem.splitlines()

    for indice, linha in enumerate(
        linhas
    ):
        if linha.strip():
            linhas[
                indice
            ] = (
                f"*{titulo}*"
            )

            return "\n".join(
                linhas
            )

    return None


# ============================================================
# SALVAR EDIÇÃO MANUAL
# ============================================================

def salvar_titulo_manual(
    id_fila,
    novo_titulo,
    mensagem_nova,
):
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute(
        """
        UPDATE fila_publicacao
        SET
            mensagem_final = ?,
            titulo_manual = ?,
            titulo_final = ?,
            titulo_origem = 'manual',
            titulo_editado_em = CURRENT_TIMESTAMP,
            copy_editada_em = CURRENT_TIMESTAMP
        WHERE id = ?
          AND status = 'mensagem_pronta'
        """,
        (
            mensagem_nova,
            novo_titulo,
            novo_titulo,
            id_fila,
        ),
    )

    conexao.commit()

    alterados = cursor.rowcount

    conexao.close()

    return alterados > 0


def restaurar_titulo_ia(
    id_fila,
    titulo_ia,
    titulo_ia_provedor,
    mensagem_atual,
):
    if not titulo_ia:
        return False

    mensagem_nova = substituir_titulo(
        mensagem_atual,
        titulo_ia,
    )

    if not mensagem_nova:
        return False

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute(
        """
        UPDATE fila_publicacao
        SET
            mensagem_final = ?,
            titulo_manual = NULL,
            titulo_final = ?,
            titulo_origem = ?,
            titulo_editado_em = CURRENT_TIMESTAMP,
            copy_editada_em = CURRENT_TIMESTAMP
        WHERE id = ?
          AND status = 'mensagem_pronta'
        """,
        (
            mensagem_nova,
            titulo_ia,
            (
                titulo_ia_provedor
                or "ia"
            ),
            id_fila,
        ),
    )

    conexao.commit()

    alterados = cursor.rowcount

    conexao.close()

    return alterados > 0


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    garantir_colunas_titulo()

    print(
        "\nEDITAR TÍTULO DA PROMOÇÃO\n"
    )

    mensagens = listar_mensagens()

    if not mensagens:
        print(
            "Nenhuma mensagem pronta para editar."
        )

        return

    for item in mensagens:
        (
            id_fila,
            produto,
            preco,
            mensagem,
            titulo_final,
            titulo_origem,
            titulo_ia_provedor,
        ) = item

        titulo_atual = (
            titulo_final
            or pegar_titulo_atual(
                mensagem
            )
        )

        print(
            "----------------------------"
        )

        print(
            "ID:",
            id_fila
        )

        print(
            "Produto:",
            produto
        )

        print(
            "Preço:",
            formatar_preco(
                preco
            )
        )

        print(
            "Título atual:",
            titulo_atual
        )

        print(
            "Origem:",
            (
                titulo_origem
                or titulo_ia_provedor
                or "-"
            )
        )

    print()

    try:
        id_escolhido = int(
            input(
                "ID que deseja editar: "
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
            "❌ Promoção não encontrada."
        )

        return

    (
        id_fila,
        produto,
        preco,
        affiliate_url,
        mensagem_atual,
        status,
        titulo_ia,
        titulo_ia_provedor,
        titulo_manual,
        titulo_final,
        titulo_origem,
    ) = promocao

    if status != "mensagem_pronta":
        print(
            "❌ Essa promoção ainda não "
            "possui mensagem pronta."
        )

        return

    titulo_atual = (
        titulo_final
        or pegar_titulo_atual(
            mensagem_atual
        )
    )

    print(
        "\nTítulo atual:"
    )

    print(
        titulo_atual
    )

    print(
        "\nDigite /IA para restaurar "
        "o título original da IA."
    )

    print()

    entrada = input(
        "Novo título: "
    ).strip()

    if not entrada:
        print(
            "❌ O título não pode ficar vazio."
        )

        return

    if entrada.upper() == "/IA":
        if not titulo_ia:
            print(
                "❌ Não existe título da IA salvo."
            )

            return

        mensagem_nova = substituir_titulo(
            mensagem_atual,
            titulo_ia,
        )

        print(
            "\n================================"
        )

        print(
            "📢 TÍTULO DA IA RESTAURADO"
        )

        print(
            "================================\n"
        )

        print(
            mensagem_nova
        )

        salvar = input(
            "\nRestaurar? (s/n): "
        ).strip().lower()

        if salvar != "s":
            print(
                "❌ Alteração cancelada."
            )

            return

        salvo = restaurar_titulo_ia(
            id_fila=id_fila,
            titulo_ia=titulo_ia,
            titulo_ia_provedor=
                titulo_ia_provedor,
            mensagem_atual=
                mensagem_atual,
        )

        if salvo:
            print(
                "✅ Título da IA restaurado."
            )

        else:
            print(
                "❌ Não foi possível restaurar."
            )

        return

    novo_titulo = entrada.strip(
        "*"
    ).strip()

    valido, motivo = validar_chamada(
        novo_titulo
    )

    if not valido:
        print(
            "❌ Título manual rejeitado."
        )

        print(
            "Motivo:",
            motivo,
        )

        return

    mensagem_nova = substituir_titulo(
        mensagem_atual,
        novo_titulo,
    )

    if not mensagem_nova:
        print(
            "❌ Não foi possível preservar "
            "a mensagem original."
        )

        return

    print(
        "\n================================"
    )

    print(
        "📢 NOVA MENSAGEM"
    )

    print(
        "================================\n"
    )

    print(
        mensagem_nova
    )

    print(
        "\n================================"
    )

    print(
        "🔒 Somente o título foi alterado."
    )

    print(
        "🔒 Produto, preço, cupons e link "
        "foram preservados."
    )

    salvar = input(
        "Salvar alteração? (s/n): "
    ).strip().lower()

    if salvar != "s":
        print(
            "❌ Alteração cancelada."
        )

        return

    salvo = salvar_titulo_manual(
        id_fila=id_fila,
        novo_titulo=novo_titulo,
        mensagem_nova=mensagem_nova,
    )

    if salvo:
        print(
            "✅ Título manual salvo."
        )

    else:
        print(
            "❌ Não foi possível salvar."
        )


if __name__ == "__main__":
    executar()

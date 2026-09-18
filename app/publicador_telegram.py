import os
import sqlite3

import httpx
from dotenv import load_dotenv

from seguranca_publicacao import (
    validar_publicacao_real,
    registrar_auditoria,
    registrar_envio_confirmado,
    modo_simulacao,
    publicacao_ativa
)

from desempenho import registrar_publicacao


load_dotenv()


CAMINHO_BANCO = "data/promocoes.db"

TELEGRAM_BOT_TOKEN = os.getenv(
    "TELEGRAM_BOT_TOKEN"
)

TELEGRAM_CHAT_ID = os.getenv(
    "TELEGRAM_CHAT_ID_AUTORIZADO"
)

CANAL = "telegram"


# ============================================================
# LISTAR PROMOÇÕES PRONTAS
# ============================================================

def listar_promocoes():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            id,
            categoria,
            produto,
            preco,
            opportunity_score,
            affiliate_url,
            mensagem_final,
            status
        FROM fila_publicacao
        WHERE status = 'mensagem_pronta'
          AND mensagem_final IS NOT NULL
          AND affiliate_url IS NOT NULL
        ORDER BY
            opportunity_score DESC,
            id ASC
    """)

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# BUSCAR UMA PROMOÇÃO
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
            produto,
            preco,
            opportunity_score,
            affiliate_url,
            mensagem_final,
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
# ENVIAR PARA TELEGRAM
# ============================================================

def enviar_para_telegram(mensagem):
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN não configurado."
        )

    if not TELEGRAM_CHAT_ID:
        raise RuntimeError(
            "TELEGRAM_CHAT_ID_AUTORIZADO não configurado."
        )

    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/"
        "sendMessage"
    )

    resposta = httpx.post(
        url,
        data={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": mensagem
        },
        timeout=15
    )

    dados = resposta.json()

    if not dados.get("ok"):
        descricao = dados.get(
            "description",
            "Erro desconhecido."
        )

        raise RuntimeError(
            f"Telegram respondeu: {descricao}"
        )

    return dados["result"]


# ============================================================
# MARCAR COMO PUBLICADO
# ============================================================

def marcar_publicado(id_fila):
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        UPDATE fila_publicacao
        SET status = 'publicado'
        WHERE id = ?
          AND status = 'mensagem_pronta'
    """, (
        id_fila,
    ))

    conexao.commit()

    alterados = cursor.rowcount

    conexao.close()

    return alterados > 0


# ============================================================
# TENTAR PUBLICAR
# ============================================================

def publicar(promocao):
    (
        id_fila,
        categoria,
        produto,
        preco,
        opportunity_score,
        affiliate_url,
        mensagem_final,
        status
    ) = promocao

    print(
        "\n================================"
    )

    print(
        "📢 PROMOÇÃO SELECIONADA"
    )

    print(
        "================================\n"
    )

    print(
        mensagem_final
    )

    print(
        "\n================================"
    )

    # ========================================================
    # TODAS AS TRAVAS DE SEGURANÇA
    # ========================================================

    autorizado, motivo = validar_publicacao_real(
        fila_id=id_fila,
        status=status,
        mensagem=mensagem_final,
        affiliate_url=affiliate_url,
        canal=CANAL,
        destino=TELEGRAM_CHAT_ID
    )

    if not autorizado:
        print(
            "\n🔒 ENVIO REAL BLOQUEADO"
        )

        print(
            "Motivo:",
            motivo
        )

        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            acao="publicacao_bloqueada",
            motivo=motivo,
            mensagem=mensagem_final
        )

        return

    # ========================================================
    # CONFIRMAÇÃO HUMANA
    # ========================================================

    print(
        "\n⚠️ ENVIO REAL AUTORIZADO PELAS TRAVAS."
    )

    confirmacao = input(
        "Digite PUBLICAR para confirmar: "
    ).strip()

    if confirmacao != "PUBLICAR":
        print(
            "❌ Publicação cancelada."
        )

        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            acao="publicacao_cancelada",
            motivo="Confirmação humana não realizada.",
            mensagem=mensagem_final
        )

        return

    # ========================================================
    # ENVIO REAL
    # ========================================================

    try:
        resultado = enviar_para_telegram(
            mensagem_final
        )

        mensagem_id = resultado.get(
            "message_id"
        )

        # ----------------------------------------------------
        # REGISTRA ANTI-DUPLICAÇÃO
        # ----------------------------------------------------

        registrar_envio_confirmado(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            mensagem=mensagem_final,
            mensagem_id=str(mensagem_id)
        )

        # ----------------------------------------------------
        # MUDA STATUS DA FILA
        # ----------------------------------------------------

        marcou_publicado = marcar_publicado(
            id_fila
        )

        # ----------------------------------------------------
        # CRIA MEMÓRIA DE DESEMPENHO
        # ----------------------------------------------------

        desempenho_ok, desempenho_motivo = (
            registrar_publicacao(
                fila_id=id_fila,
                canal=CANAL,
                mensagem_id=str(mensagem_id)
            )
        )

        # ----------------------------------------------------
        # AUDITORIA
        # ----------------------------------------------------

        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            acao="publicacao_confirmada",
            motivo=(
                f"Telegram message_id="
                f"{mensagem_id}"
            ),
            mensagem=mensagem_final
        )

        print(
            "\n✅ PUBLICAÇÃO CONFIRMADA."
        )

        print(
            "Message ID:",
            mensagem_id
        )

        if marcou_publicado:
            print(
                "✅ Status alterado para: publicado"
            )

        else:
            print(
                "⚠️ Não foi possível alterar "
                "o status da fila."
            )

        if desempenho_ok:
            print(
                "🧠 Desempenho registrado no banco."
            )

        else:
            print(
                "⚠️ Registro de desempenho:"
            )

            print(
                desempenho_motivo
            )

    except Exception as erro:
        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            acao="erro_publicacao",
            motivo=str(erro),
            mensagem=mensagem_final
        )

        print(
            "\n❌ ERRO NO ENVIO:"
        )

        print(
            erro
        )


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\nPUBLICADOR TELEGRAM\n"
    )

    print(
        "Modo simulação:",
        modo_simulacao()
    )

    print(
        "Publicação real ativa:",
        publicacao_ativa()
    )

    print()

    promocoes = listar_promocoes()

    if not promocoes:
        print(
            "Nenhuma promoção pronta."
        )

        return

    for item in promocoes:
        (
            id_fila,
            categoria,
            produto,
            preco,
            opportunity_score,
            affiliate_url,
            mensagem_final,
            status
        ) = item

        print(
            "----------------------------"
        )

        print(
            "ID:",
            id_fila
        )

        print(
            "Categoria:",
            categoria
        )

        print(
            "Produto:",
            produto
        )

        print(
            "Preço:",
            preco
        )

        print(
            "Opportunity Score:",
            opportunity_score
        )

        print(
            "Status:",
            status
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
            "❌ Promoção não encontrada."
        )

        return

    publicar(
        promocao
    )


if __name__ == "__main__":
    executar()
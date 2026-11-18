import os
import sqlite3
import logging

import httpx
from dotenv import load_dotenv
from identidade_telegram import BOT_ID, validar_destino_oficial, validar_recibo_oficial, ReciboTelegramInvalido

from seguranca_publicacao import (
    BloqueioPublicacaoOcupado,
    adquirir_bloqueio_publicacao,
    cancelar_reserva_publicacao,
    confirmar_publicacao,
    garantir_tabelas_seguranca,
    iniciar_envio_publicacao,
    marcar_publicacao_incerta,
    validar_autorizacao_envio,
    validar_publicacao_real,
    registrar_auditoria,
    reservar_publicacao,
    modo_simulacao,
    publicacao_ativa
)

from caminhos import (
    exigir_banco_existente,
    resolver_caminho_banco,
)

from desempenho import registrar_publicacao
from revalidar_oferta import revalidar_fila


load_dotenv()


CAMINHO_BANCO = resolver_caminho_banco()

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
        exigir_banco_existente(CAMINHO_BANCO)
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
        exigir_banco_existente(CAMINHO_BANCO)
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

def enviar_para_telegram(
    mensagem,
    fila_id=None,
    token_reserva=None,
    bloqueio=None,
):
    # Nenhum transporte comercial pode herdar outro destino por configuração.
    try:
        validar_destino_oficial(TELEGRAM_CHAT_ID)
    except ValueError:
        raise RuntimeError("identidade_oficial_telegram_divergente") from None
    autorizado, motivo = validar_autorizacao_envio(
        fila_id,
        CANAL,
        TELEGRAM_CHAT_ID,
        token_reserva,
        bloqueio,
        mensagem=mensagem,
        consumir=True,
    )
    if not autorizado:
        raise RuntimeError("Envio ao Telegram bloqueado: " + motivo)

    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN não configurado."
        )

    if not TELEGRAM_CHAT_ID:
        raise RuntimeError(
            "TELEGRAM_CHAT_ID_AUTORIZADO não configurado."
        )

    if not isinstance(TELEGRAM_BOT_TOKEN, str) or TELEGRAM_BOT_TOKEN.partition(":")[0] != str(BOT_ID):
        raise RuntimeError("identidade_bot_oficial_divergente")

    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/"
        "sendMessage"
    )

    nivel_logging = logging.root.manager.disable
    logging.disable(max(nivel_logging, logging.CRITICAL))
    try:
        try:
            resposta = httpx.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": mensagem},
                timeout=15, trust_env=False, follow_redirects=False)
        except Exception:
            # A URL da API contém credencial. Não propagar a exceção original.
            raise RuntimeError("telegram_transporte_inconclusivo") from None
        status = resposta.status_code
        if type(status) is not int or not 100 <= status <= 599:
            raise RuntimeError("telegram_status_invalido")
        if status != 200:
            raise RuntimeError(f"telegram_http_{status}")
        try:
            dados = resposta.json()
        except Exception:
            raise RuntimeError("telegram_resposta_invalida") from None
    finally:
        logging.disable(nivel_logging)

    if not isinstance(dados, dict) or dados.get("ok") is not True:
        raise RuntimeError("telegram_recibo_nao_confirmado")

    resultado = dados.get("result")
    try:
        validar_recibo_oficial(resultado, mensagem=mensagem)
    except ReciboTelegramInvalido as erro:
        # O chamador mantém a reserva consumida/INCERTA, mesmo com HTTP 200.
        raise RuntimeError(erro.codigo) from None
    return resultado


# ============================================================
# TENTAR PUBLICAR
# ============================================================

def publicar(promocao, *, verificar_contexto=None):
    # Veto adicional para a revisão persistente. Não substitui nenhuma trava
    # nem a confirmação PUBLICAR da reserva operacional.
    def contexto_vigente():
        if verificar_contexto is None:
            return True
        try:
            return verificar_contexto() is True
        except Exception:
            return False

    if not contexto_vigente():
        return False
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

        return False

    # ========================================================
    # RESERVA ATÔMICA COM CONFIRMAÇÃO HUMANA NA CAMADA DE SEGURANÇA
    # ========================================================

    reservado, motivo, token_reserva = reservar_publicacao(
        fila_id=id_fila,
        canal=CANAL,
        destino=TELEGRAM_CHAT_ID,
        mensagem=mensagem_final,
    )

    if not reservado:
        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            acao="publicacao_reserva_bloqueada",
            motivo=motivo,
            mensagem=mensagem_final,
        )

        print(
            "\n🔒 ENVIO REAL BLOQUEADO"
        )

        print(
            "Motivo:",
            motivo,
        )

        return False

    try:
        bloqueio = adquirir_bloqueio_publicacao(
            id_fila,
            CANAL,
            TELEGRAM_CHAT_ID,
        )
    except BloqueioPublicacaoOcupado:
        cancelar_reserva_publicacao(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            token_reserva=token_reserva,
            motivo="Outro processo ainda controla esta publicação.",
            mensagem=mensagem_final,
        )
        print("\n🔒 PUBLICAÇÃO JÁ ESTÁ EM PROCESSAMENTO.")
        return False

    with bloqueio:
        # A aprovação humana pode demorar. Reusar a mesma revalidação do
        # afiliado depois dela, ainda em reservada e antes de iniciar o envio.
        try:
            revalidacao = revalidar_fila(id_fila)
            oferta_atual = (isinstance(revalidacao, dict) and revalidacao.get("sucesso")
                            and revalidacao.get("oferta_valida"))
        except Exception:
            oferta_atual = False
            revalidacao = {"motivo": "Revalidação comercial inconclusiva."}
        if not oferta_atual or not contexto_vigente():
            motivo = str(revalidacao.get("motivo") or revalidacao.get("motivos_invalidacao") or "Oferta atual não comprovada.") if isinstance(revalidacao, dict) else "Revalidação comercial inválida."
            cancelar_reserva_publicacao(id_fila, CANAL, TELEGRAM_CHAT_ID, token_reserva,
                                       motivo=motivo, mensagem=mensagem_final)
            print("\n🔒 ENVIO NÃO INICIADO:", motivo)
            return False

        iniciou, motivo = iniciar_envio_publicacao(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            token_reserva=token_reserva,
            mensagem=mensagem_final,
            bloqueio=bloqueio,
        )

        if not iniciou:
            cancelar_reserva_publicacao(
                fila_id=id_fila,
                canal=CANAL,
                destino=TELEGRAM_CHAT_ID,
                token_reserva=token_reserva,
                motivo="Falha antes de iniciar o envio externo.",
                mensagem=mensagem_final,
            )
            print("\n❌ NÃO FOI POSSÍVEL INICIAR O ENVIO.")
            return False

        try:
            if not contexto_vigente():
                raise RuntimeError("contexto_revisao_alterado_apos_inicio")
            resultado = enviar_para_telegram(
                mensagem_final,
                fila_id=id_fila,
                token_reserva=token_reserva,
                bloqueio=bloqueio,
            )
            mensagem_id = resultado.get("message_id")
        except Exception:
            marcou_incerta, _ = marcar_publicacao_incerta(
                fila_id=id_fila,
                canal=CANAL,
                destino=TELEGRAM_CHAT_ID,
                token_reserva=token_reserva,
                motivo=(
                    "Falha ou confirmação inconclusiva depois do início "
                    "do envio ao Telegram."
                ),
                mensagem=mensagem_final,
                bloqueio=bloqueio,
            )
            print("\n❌ ENVIO INCONCLUSIVO.")
            print("A publicação foi bloqueada para reenvio automático.")
            if not marcou_incerta:
                print("A reconciliação manual deverá verificar o estado persistido.")
            return False

        confirmado, motivo = confirmar_publicacao(
            fila_id=id_fila,
            canal=CANAL,
            destino=TELEGRAM_CHAT_ID,
            token_reserva=token_reserva,
            mensagem=mensagem_final,
            mensagem_id=mensagem_id,
            bloqueio=bloqueio,
        )

        if not confirmado:
            marcar_publicacao_incerta(
                fila_id=id_fila,
                canal=CANAL,
                destino=TELEGRAM_CHAT_ID,
                token_reserva=token_reserva,
                motivo=(
                    "Telegram aceitou a mensagem, mas a confirmação local "
                    "não foi concluída."
                ),
                mensagem=mensagem_final,
                bloqueio=bloqueio,
            )
            print("\n⚠️ ENVIO COM RESULTADO INCERTO.")
            print("Nenhum reenvio automático será realizado.")
            return False

    # Métricas são secundárias: o sucesso principal já foi gravado em uma
    # transação atômica e não pode ser revertido por falha analítica.
    try:
        desempenho_ok, desempenho_motivo = registrar_publicacao(
            fila_id=id_fila,
            canal=CANAL,
            mensagem_id=str(mensagem_id),
        )
    except Exception:
        desempenho_ok = False
        desempenho_motivo = "Registro de desempenho indisponível."

    print(
        "\n✅ PUBLICAÇÃO CONFIRMADA."
    )

    print(
        "Message ID:",
        mensagem_id,
    )

    print(
        "✅ Status alterado para: publicado"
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

    return True


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    # Migração é uma ação explícita do fluxo executável, nunca da importação.
    garantir_tabelas_seguranca()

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

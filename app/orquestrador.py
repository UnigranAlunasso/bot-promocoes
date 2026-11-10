import os
import re
import sqlite3
import subprocess
import sys
import time

from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

from renovar_token import garantir_token_valido
from caminhos import resolver_caminho_banco


# ============================================================
# CAMINHOS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = BASE_DIR / "app"
ENV_PATH = BASE_DIR / ".env"

CAMINHO_BANCO = resolver_caminho_banco()

ARQUIVO_COLETOR_TENDENCIAS = (
    APP_DIR
    / "testar_tendencias.py"
)

ARQUIVO_FILTRO_TENDENCIAS = (
    APP_DIR
    / "filtro_tendencias.py"
)

ARQUIVO_FILTRO_COMERCIAL = (
    APP_DIR
    / "filtro_comercial.py"
)

ARQUIVO_CLASSIFICADOR_CATEGORIAS = (
    APP_DIR
    / "classificar_categorias.py"
)

ARQUIVO_RADAR = (
    APP_DIR
    / "radar_mercadolivrre.py"
)

ARQUIVO_PROCESSADOR = (
    APP_DIR
    / "processar_prontos.py"
)


# ============================================================
# CONFIGURAÇÕES
# ============================================================

load_dotenv(
    ENV_PATH
)

# Radar de novas oportunidades.
INTERVALO_RADAR_MINUTOS = 30

# Verifica links afiliados já adicionados.
INTERVALO_PROCESSADOR_SEGUNDOS = 30

# Se radar/API/token der erro.
RETENTATIVA_ERRO_MINUTOS = 5

# Loop interno leve.
INTERVALO_LOOP_SEGUNDOS = 5

# Status no terminal.
INTERVALO_STATUS_SEGUNDOS = 60


# ============================================================
# BOOLEANO DO .ENV
# ============================================================

def ler_booleano(
    nome,
    padrao=False
):
    valor = os.getenv(nome)

    if valor is None:
        return padrao

    return valor.strip().lower() in {
        "1",
        "true",
        "sim",
        "yes",
        "on"
    }


# ============================================================
# HORÁRIO
# ============================================================

def agora():
    return datetime.now()


def horario_formatado():
    return agora().strftime(
        "%d/%m/%Y %H:%M:%S"
    )


def formatar_tempo_restante(
    proxima_execucao
):
    if not proxima_execucao:
        return "agora"

    segundos = int(
        (
            proxima_execucao
            - agora()
        ).total_seconds()
    )

    segundos = max(
        0,
        segundos
    )

    minutos = segundos // 60

    segundos_restantes = (
        segundos % 60
    )

    return (
        f"{minutos:02d}m "
        f"{segundos_restantes:02d}s"
    )


# ============================================================
# FORMATAR PREÇO
# ============================================================

def formatar_preco(valor):
    if valor is None:
        return "-"

    texto = f"{valor:,.2f}"

    texto = texto.replace(",", "X")
    texto = texto.replace(".", ",")
    texto = texto.replace("X", ".")

    return f"R$ {texto}"


# ============================================================
# MONTAR PÁGINA DO PRODUTO
# ============================================================

def montar_pagina_produto(
    product_id
):
    """
    Monta a página de catálogo do produto pelo Product ID.

    IMPORTANTE:
    Essa URL identifica o produto no catálogo.

    Ela NÃO garante o vendedor/oferta exatos
    representados pelo Item ID.

    O Item ID e o preço são mantidos separadamente
    para revalidação antes de aceitar link afiliado.
    """

    product_id = (
        product_id
        or ""
    ).strip().upper()

    if not re.fullmatch(
        r"MLB\d+",
        product_id
    ):
        return None

    return (
        "https://www.mercadolivre.com.br/p/"
        f"{product_id}"
    )


# ============================================================
# SEGURANÇA
# ============================================================

def verificar_seguranca():
    modo_simulacao = ler_booleano(
        "MODO_SIMULACAO",
        True
    )

    publicacao_ativa = ler_booleano(
        "PUBLICACAO_ATIVA",
        False
    )

    ml_autorizado = ler_booleano(
        "ML_TELEGRAM_AUTORIZADO",
        False
    )

    print(
        "\n🔐 VERIFICAÇÃO DE SEGURANÇA"
    )

    print(
        "MODO_SIMULACAO:",
        modo_simulacao
    )

    print(
        "PUBLICACAO_ATIVA:",
        publicacao_ativa
    )

    print(
        "ML_TELEGRAM_AUTORIZADO:",
        ml_autorizado
    )

    if not modo_simulacao:
        raise RuntimeError(
            "MODO_SIMULACAO precisa estar true."
        )

    if publicacao_ativa:
        raise RuntimeError(
            "PUBLICACAO_ATIVA precisa estar false."
        )

    if ml_autorizado:
        raise RuntimeError(
            "ML_TELEGRAM_AUTORIZADO precisa estar false."
        )

    print(
        "✅ Modo 24h seguro autorizado."
    )


# ============================================================
# PENDENTES DE LINK AFILIADO
# ============================================================

def buscar_ids_pendentes():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT id

        FROM fila_publicacao

        WHERE status = 'aguardando_afiliado'

          AND (
                affiliate_url IS NULL
                OR TRIM(affiliate_url) = ''
              )
    """)

    ids = {
        linha[0]
        for linha in cursor.fetchall()
    }

    conexao.close()

    return ids


def contar_pendentes():
    return len(
        buscar_ids_pendentes()
    )


# ============================================================
# CONTAR PRONTOS PARA PROCESSAR
# ============================================================

def contar_prontos_publicar():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT COUNT(*)

        FROM fila_publicacao

        WHERE status = 'pronto_publicar'

          AND affiliate_url IS NOT NULL

          AND TRIM(affiliate_url) != ''
    """)

    quantidade = cursor.fetchone()[0]

    conexao.close()

    return quantidade


# ============================================================
# CONTAR MENSAGENS PRONTAS
# ============================================================

def contar_mensagens_prontas():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT COUNT(*)

        FROM fila_publicacao

        WHERE status = 'mensagem_pronta'

          AND mensagem_final IS NOT NULL
    """)

    quantidade = cursor.fetchone()[0]

    conexao.close()

    return quantidade


# ============================================================
# DETALHES DE NOVOS PENDENTES
# ============================================================

def buscar_detalhes_pendentes(
    ids
):
    if not ids:
        return []

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    placeholders = ",".join(
        "?"
        for _ in ids
    )

    sql = f"""
        SELECT
            id,
            categoria,
            termo,
            produto,
            preco,
            trend_score,
            deal_score,
            confianca,
            opportunity_score,
            product_id,
            item_id

        FROM fila_publicacao

        WHERE id IN ({placeholders})

        ORDER BY
            opportunity_score DESC,
            id ASC
    """

    cursor.execute(
        sql,
        tuple(ids)
    )

    resultados = cursor.fetchall()

    conexao.close()

    return resultados


# ============================================================
# MOSTRAR NOVAS OPORTUNIDADES
# ============================================================

def mostrar_novos_pendentes(
    novos_ids
):
    if not novos_ids:
        print(
            "\nℹ️ Nenhuma NOVA oportunidade "
            "entrou na fila neste ciclo."
        )

        return

    resultados = (
        buscar_detalhes_pendentes(
            novos_ids
        )
    )

    print(
        "\n================================"
    )

    print(
        "🆕 NOVAS OPORTUNIDADES NA FILA"
    )

    print(
        "================================"
    )

    print(
        "Quantidade:",
        len(resultados)
    )

    for item in resultados:
        (
            fila_id,
            categoria,
            termo,
            produto,
            preco,
            trend_score,
            deal_score,
            confianca,
            opportunity_score,
            product_id,
            item_id
        ) = item

        pagina_produto = (
            montar_pagina_produto(
                product_id
            )
        )

        print(
            "\n----------------------------"
        )

        print(
            "Fila ID:",
            fila_id
        )

        print(
            "Categoria:",
            categoria
        )

        print(
            "Termo:",
            termo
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
            "Opportunity Score:",
            round(
                opportunity_score or 0,
                2
            )
        )

        print(
            "Deal Score:",
            round(
                deal_score or 0,
                2
            )
        )

        print(
            "Trend Score:",
            round(
                trend_score or 0,
                2
            )
        )

        print(
            "Confiança:",
            confianca
        )

        print(
            "Product ID:",
            product_id
        )

        print(
            "Item ID:",
            item_id
        )

        print()

        print(
            "🔗 PÁGINA DO PRODUTO:"
        )

        if pagina_produto:
            print(
                pagina_produto
            )
        else:
            print(
                "⚠️ Product ID inválido."
            )

        print()

        print(
            "⚠️ Essa é a página do produto "
            "no catálogo."
        )

        print(
            "Ela não garante o vendedor "
            "exato do Item ID."
        )

        print()

        print(
            "Item ID exato da oferta:"
        )

        print(
            item_id
        )

        print(
            "Preço registrado da oferta:",
            formatar_preco(
                preco
            )
        )

        print()

        print(
            "➡️ Abra a página acima, "
            "confirme o produto e gere "
            "o link oficial de afiliado."
        )

        print(
            "Depois use o afiliado.py."
        )

        print(
            "O sistema vai revalidar "
            "Item ID + preço antes de salvar."
        )

    print(
        "\n📌 Esses itens ainda precisam "
        "do link afiliado oficial."
    )


# ============================================================
# EXECUTAR SCRIPT
# ============================================================

def executar_script(
    caminho,
    nome,
    timeout=300,
    argumentos=None,
):
    if not caminho.exists():
        print(
            "\n❌ Arquivo não encontrado:"
        )

        print(
            caminho
        )

        return False

    print(
        "\n================================"
    )

    print(
        f"⚙️ EXECUTANDO: {nome}"
    )

    print(
        "Horário:",
        horario_formatado()
    )

    print(
        "================================\n"
    )

    try:
        comando = [
            sys.executable,
            str(caminho),
        ] + list(argumentos or ())

        resultado = subprocess.run(
            comando,
            cwd=str(
                BASE_DIR
            ),
            env=os.environ.copy(),
            timeout=timeout
        )

        if resultado.returncode == 0:
            print(
                f"\n✅ {nome} finalizado."
            )

            return True

        print(
            f"\n⚠️ {nome} terminou "
            f"com código "
            f"{resultado.returncode}."
        )

        return False

    except subprocess.TimeoutExpired:
        print(
            f"\n⚠️ {nome} ultrapassou "
            f"{timeout} segundos."
        )

        return False

    except Exception as erro:
        print(
            f"\n❌ Erro executando {nome}:"
        )

        print(
            erro
        )

        return False


# ============================================================
# PROCESSAR LINKS AFILIADOS ADICIONADOS
# ============================================================

def verificar_processamento():
    quantidade = contar_prontos_publicar()

    if quantidade <= 0:
        return True

    print(
        "\n================================"
    )

    print(
        "🔗 LINK AFILIADO DETECTADO"
    )

    print(
        "================================"
    )

    print(
        "Produtos aguardando geração:",
        quantidade
    )

    print(
        "🎟️ Consultando cupons verificados..."
    )

    print(
        "🤖 Preparando geração de copy..."
    )

    return executar_script(
        ARQUIVO_PROCESSADOR,
        "PROCESSADOR DE PROMOÇÕES",
        timeout=180
    )


# ============================================================
# PIPELINE DE TENDÊNCIAS + RADAR
# ============================================================

def executar_radar():
    """
    Executa o ciclo completo que alimenta o radar:

    1. renova/valida token;
    2. coleta trends atuais do Mercado Livre;
    3. aplica filtro de elegibilidade;
    4. aplica filtro comercial;
    5. classifica categorias;
    6. executa o radar;
    7. mostra apenas os novos itens que entraram na fila.

    Se qualquer etapa falhar, o ciclo é interrompido.
    """

    print(
        "\n🔑 PREPARANDO AUTENTICAÇÃO"
    )

    token_ok = garantir_token_valido()

    if not token_ok:
        print(
            "\n🔒 CICLO DO RADAR NÃO EXECUTADO."
        )

        print(
            "Motivo: autenticação do "
            "Mercado Livre indisponível."
        )

        return False

    print(
        "\n✅ Autenticação pronta."
    )

    pendentes_antes = (
        buscar_ids_pendentes()
    )

    etapas = [
        (
            ARQUIVO_COLETOR_TENDENCIAS,
            "COLETA DE TENDÊNCIAS",
            120,
            ("--banco-producao",),
        ),
        (
            ARQUIVO_FILTRO_TENDENCIAS,
            "FILTRO DE TENDÊNCIAS",
            120
        ),
        (
            ARQUIVO_FILTRO_COMERCIAL,
            "FILTRO COMERCIAL",
            120
        ),
        (
            ARQUIVO_CLASSIFICADOR_CATEGORIAS,
            "CLASSIFICAÇÃO DE CATEGORIAS",
            120
        ),
        (
            ARQUIVO_RADAR,
            "RADAR MERCADO LIVRE",
            300
        )
    ]

    for etapa in etapas:
        caminho, nome, timeout = etapa[:3]
        argumentos = etapa[3] if len(etapa) > 3 else None

        sucesso = executar_script(
            caminho,
            nome,
            timeout=timeout,
            argumentos=argumentos,
        )

        if not sucesso:
            print(
                "\n⚠️ Pipeline interrompido na etapa:"
            )

            print(
                nome
            )

            return False

    pendentes_depois = (
        buscar_ids_pendentes()
    )

    novos_ids = (
        pendentes_depois
        - pendentes_antes
    )

    mostrar_novos_pendentes(
        novos_ids
    )

    print(
        "\n📦 Total aguardando link afiliado:",
        len(pendentes_depois)
    )

    return True


# ============================================================
# STATUS
# ============================================================

def mostrar_status(
    ultimo_radar,
    proxima_execucao
):
    print(
        "\n--------------------------------"
    )

    print(
        "🤖 ORQUESTRADOR 24H ATIVO"
    )

    print(
        "Horário:",
        horario_formatado()
    )

    if ultimo_radar:
        print(
            "Último radar:",
            ultimo_radar.strftime(
                "%d/%m/%Y %H:%M:%S"
            )
        )

    else:
        print(
            "Último radar: "
            "ainda não concluído"
        )

    print(
        "Próximo radar em:",
        formatar_tempo_restante(
            proxima_execucao
        )
    )

    print(
        "Pendentes de link afiliado:",
        contar_pendentes()
    )

    print(
        "Prontos para gerar copy:",
        contar_prontos_publicar()
    )

    print(
        "Mensagens prontas:",
        contar_mensagens_prontas()
    )

    print(
        "🌙 Madrugada: ATIVO"
    )

    print(
        "🔄 Renovação de token: AUTOMÁTICA"
    )

    print(
        "🤖 Geração após link: AUTOMÁTICA"
    )

    print(
        "🎟️ Cupom Hunter: ATIVO"
    )

    print(
        "🔒 Publicação Telegram: BLOQUEADA"
    )

    print(
        "--------------------------------"
    )


# ============================================================
# MODO 24 HORAS
# ============================================================

def executar():
    print(
        "\n================================"
    )

    print(
        "🤖 BOT PROMOÇÕES - MODO 24 HORAS"
    )

    print(
        "================================"
    )

    verificar_seguranca()

    ultimo_radar = None
    ultimo_status = None

    proximo_radar = agora()
    proximo_processador = agora()

    print(
        "\n✅ Orquestrador iniciado."
    )

    print(
        "🌙 Funcionamento sem limite "
        "de horário."
    )

    print(
        "🔄 Renovação automática "
        "de token ativada."
    )

    print(
        "📡 Coleta automática de tendências "
        "ativada."
    )

    print(
        "🧹 Filtros e classificação "
        "automáticos ativados."
    )

    print(
        "🆕 Detector de oportunidades "
        "ativado."
    )

    print(
        "🔗 Página do produto "
        "ativada para novas oportunidades."
    )

    print(
        "🤖 Processamento automático "
        "após link afiliado ativado."
    )

    print(
        "🎟️ Cupom Hunter integrado."
    )

    print(
        "Para encerrar: CTRL + C"
    )

    while True:
        try:
            momento = agora()

            # =================================================
            # RADAR
            # =================================================

            if momento >= proximo_radar:
                sucesso = executar_radar()

                if sucesso:
                    ultimo_radar = agora()

                    proximo_radar = (
                        agora()
                        + timedelta(
                            minutes=
                            INTERVALO_RADAR_MINUTOS
                        )
                    )

                else:
                    print(
                        "\n⚠️ Ciclo do radar "
                        "não concluído."
                    )

                    print(
                        "Nova tentativa em "
                        f"{RETENTATIVA_ERRO_MINUTOS} "
                        "minutos."
                    )

                    proximo_radar = (
                        agora()
                        + timedelta(
                            minutes=
                            RETENTATIVA_ERRO_MINUTOS
                        )
                    )

            # =================================================
            # PROCESSADOR DE LINKS
            # =================================================

            if momento >= proximo_processador:
                verificar_processamento()

                proximo_processador = (
                    agora()
                    + timedelta(
                        seconds=
                        INTERVALO_PROCESSADOR_SEGUNDOS
                    )
                )

            # =================================================
            # STATUS
            # =================================================

            mostrar = False

            if ultimo_status is None:
                mostrar = True

            else:
                passou = (
                    agora()
                    - ultimo_status
                ).total_seconds()

                if passou >= INTERVALO_STATUS_SEGUNDOS:
                    mostrar = True

            if mostrar:
                mostrar_status(
                    ultimo_radar,
                    proximo_radar
                )

                ultimo_status = agora()

            # =================================================
            # ESPERA LEVE
            # =================================================

            time.sleep(
                INTERVALO_LOOP_SEGUNDOS
            )

        except KeyboardInterrupt:
            print(
                "\n\n🛑 Orquestrador encerrado."
            )

            print(
                "Nenhuma publicação real "
                "foi liberada."
            )

            break

        except Exception as erro:
            print(
                "\n⚠️ Erro no ciclo principal:"
            )

            print(
                erro
            )

            time.sleep(
                10
            )


if __name__ == "__main__":
    executar()

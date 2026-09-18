VERSAO_MONITOR = "quase_tempo_real_v3_round_robin"

import sys
import time
from datetime import datetime, timedelta
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent

if str(APP_DIR) not in sys.path:
    sys.path.insert(
        0,
        str(APP_DIR),
    )


import analisar_grupos_telegram as telegram
import analisar_grupos_wpp as whatsapp
import analisar_grupos_multifonte as multifonte

from copy_intelligence import (
    analisar_promocao,
    gerar_resumo_agregado,
    gerar_resumo_multifonte,
    salvar_resumo_agregado,
    salvar_resumo_multifonte,
)


# ============================================================
# CONFIGURAÇÃO DO MONITOR
# ============================================================

# Checagem quase em tempo real.
# Com 1 grupo no Telegram e 1 no WhatsApp, uma nova mensagem
# costuma ser percebida em poucos segundos.
INTERVALO_VERIFICACAO_SEGUNDOS = 3

# Uma mensagem que parece inválida não é descartada na primeira leitura.
# Telegram/WhatsApp podem renderizar primeiro uma parte do card e completar
# texto, preço, cupom e link alguns segundos depois.
CONFIRMACOES_PARA_IGNORAR = 3

# Pendências existem somente em RAM.
PENDENTES_INVALIDOS = {
    "telegram": {},
    "whatsapp": {},
}

# A cada hora faz uma varredura completa dos últimos 7 dias.
# Isso serve como "auto-cura" caso alguma mensagem tenha sido
# perdida pelo monitor visual.
INTERVALO_RESYNC_SEGUNDOS = 60 * 60

# Hoje + 6 dias anteriores = 7 datas de calendário.
DIAS_JANELA = 7


# ============================================================
# ENTRADA
# ============================================================

def ler_lista(
    rotulo,
):
    texto = input(
        rotulo
    ).strip()

    if not texto:
        return []

    return [
        item.strip()
        for item in texto.split(";")
        if item.strip()
    ]


def formatar_lista(
    itens,
):
    if not itens:
        return "nenhum"

    return "; ".join(
        itens
    )


# ============================================================
# JANELA MÓVEL
# ============================================================

def interpretar_timestamp(
    valor,
):
    if not valor:
        return None

    try:
        return datetime.fromisoformat(
            str(
                valor
            )
            .strip()
            .replace(
                "Z",
                "+00:00",
            )
        )
    except Exception:
        return None


def limites_janela():
    hoje = datetime.now().date()

    inicio = (
        hoje
        - timedelta(
            days=DIAS_JANELA - 1
        )
    )

    return (
        inicio,
        hoje,
    )


def registro_na_janela(
    item,
):
    if not isinstance(
        item,
        dict,
    ):
        return False

    momento = interpretar_timestamp(
        item.get(
            "timestamp"
        )
    )

    if momento is None:
        return False

    inicio, fim = limites_janela()

    return (
        inicio
        <= momento.date()
        <= fim
    )


def filtrar_promocoes_validas(
    mensagens,
    plataforma,
):
    saida = []

    for item in mensagens:
        if not isinstance(
            item,
            dict,
        ):
            continue

        if not registro_na_janela(
            item
        ):
            continue

        registro = dict(
            item
        )

        registro[
            "plataforma"
        ] = plataforma

        # Aplica exatamente as regras do Copy Intelligence:
        # ruído de UI, entrada por convite, CTA solto etc.
        if analisar_promocao(
            registro
        ) is None:
            continue

        saida.append(
            registro
        )

    return saida


def aparar_cache(
    cache,
):
    inicio, fim = limites_janela()

    novos = []

    for item in cache:
        momento = interpretar_timestamp(
            item.get(
                "timestamp"
            )
            if isinstance(
                item,
                dict,
            )
            else None
        )

        if momento is None:
            continue

        if (
            inicio
            <= momento.date()
            <= fim
        ):
            novos.append(
                item
            )

    return novos


# ============================================================
# DIAGNÓSTICO / ESTABILIDADE DE NOVAS MENSAGENS
# ============================================================

def diagnosticar_registro(
    item,
    plataforma,
):
    """
    Retorna (registro_valido, motivo).

    Não imprime nem salva o texto bruto.
    """

    if not isinstance(
        item,
        dict,
    ):
        return (
            None,
            "registro_nao_dict",
        )

    momento = interpretar_timestamp(
        item.get(
            "timestamp"
        )
    )

    if momento is None:
        return (
            None,
            "timestamp_ausente_ou_invalido",
        )

    inicio, fim = limites_janela()

    if not (
        inicio
        <= momento.date()
        <= fim
    ):
        return (
            None,
            "fora_da_janela_de_7_dias",
        )

    registro = dict(
        item
    )

    registro[
        "plataforma"
    ] = plataforma

    analisado = analisar_promocao(
        registro
    )

    if analisado is None:
        return (
            None,
            "sem_sinal_promocional_apos_limpeza",
        )

    return (
        registro,
        "promocao_valida",
    )


def registrar_pendente_invalido(
    plataforma,
    nome,
    chave,
    motivo,
):
    """
    Só confirma o descarte após várias leituras.
    Isso evita perder cards que ainda estão sendo renderizados.
    """

    mapa = PENDENTES_INVALIDOS[
        plataforma
    ]

    chave_pendente = (
        nome,
        repr(
            chave
        ),
    )

    dados = mapa.get(
        chave_pendente,
        {
            "leituras":
                0,

            "motivo":
                motivo,
        },
    )

    dados[
        "leituras"
    ] += 1

    dados[
        "motivo"
    ] = motivo

    mapa[
        chave_pendente
    ] = dados

    # Limite defensivo de RAM.
    if len(
        mapa
    ) > 500:
        primeiras = list(
            mapa.keys()
        )[:100]

        for antiga in primeiras:
            mapa.pop(
                antiga,
                None,
            )

    return (
        dados[
            "leituras"
        ],
        chave_pendente,
    )


def limpar_pendente(
    plataforma,
    nome,
    chave,
):
    PENDENTES_INVALIDOS[
        plataforma
    ].pop(
        (
            nome,
            repr(
                chave
            ),
        ),
        None,
    )


# ============================================================
# CHAVES / DEDUP LOCAL EM RAM
# ============================================================

def chave_telegram(
    item,
):
    try:
        return telegram.chave_registro_mensagem(
            item
        )
    except Exception:
        return (
            str(
                item.get(
                    "timestamp"
                )
                if isinstance(
                    item,
                    dict,
                )
                else ""
            ),
            str(
                item.get(
                    "texto"
                )
                if isinstance(
                    item,
                    dict,
                )
                else item
            ),
        )


def chave_whatsapp(
    item,
):
    try:
        return whatsapp.chave_registro(
            item
        )
    except Exception:
        return (
            str(
                item.get(
                    "timestamp"
                )
                if isinstance(
                    item,
                    dict,
                )
                else ""
            ),
            str(
                item.get(
                    "texto"
                )
                if isinstance(
                    item,
                    dict,
                )
                else item
            ),
        )


# ============================================================
# SALVAMENTO AGREGADO
# ============================================================

def salvar_estatisticas(
    cache_telegram,
    cache_whatsapp,
):
    cache_telegram[:] = aparar_cache(
        cache_telegram
    )

    cache_whatsapp[:] = aparar_cache(
        cache_whatsapp
    )

    if cache_telegram:
        resumo_tg = gerar_resumo_agregado(
            cache_telegram
        )

        salvar_resumo_agregado(
            resumo_tg,
            fonte="telegram",
        )

    if cache_whatsapp:
        resumo_wpp = gerar_resumo_agregado(
            cache_whatsapp
        )

        salvar_resumo_agregado(
            resumo_wpp,
            fonte="whatsapp",
        )

    todas = (
        cache_telegram
        + cache_whatsapp
    )

    if not todas:
        return

    resumo = gerar_resumo_multifonte(
        todas,
        janela_minutos=45,
    )

    inicio, fim = limites_janela()

    resumo[
        "janela_analise"
    ] = {
        "data_inicial":
            inicio.isoformat(),

        "data_final":
            fim.isoformat(),

        "dias":
            DIAS_JANELA,

        "modo":
            "monitor_quase_tempo_real",
    }

    salvar_resumo_multifonte(
        resumo
    )

    dedup = resumo.get(
        "deduplicacao_multifonte",
        {},
    )

    print(
        "Resumo atualizado | únicas:",
        dedup.get(
            "promocoes_unicas",
            resumo.get(
                "quantidade_promocoes",
                0,
            ),
        ),
        "| espelhamentos removidos:",
        dedup.get(
            "duplicatas_entre_plataformas",
            0,
        ),
    )


# ============================================================
# ABERTURA DAS SESSÕES
# ============================================================

def abrir_sessao_telegram():
    resultado = telegram.abrir_telegram()

    if (
        not isinstance(
            resultado,
            tuple,
        )
        or len(
            resultado
        ) < 4
    ):
        return (
            None,
            None,
            None,
            "retorno inesperado de abrir_telegram()",
        )

    return resultado


def abrir_sessao_whatsapp():
    resultado = whatsapp.abrir_whatsapp()

    if (
        not isinstance(
            resultado,
            tuple,
        )
        or len(
            resultado
        ) < 4
    ):
        return (
            None,
            None,
            None,
            "retorno inesperado de abrir_whatsapp()",
        )

    return resultado


# ============================================================
# BOOTSTRAP DOS 7 DIAS
# ============================================================

def bootstrap_telegram(
    sock,
    grupos,
):
    cache = []
    vistos = {
        nome:
            set()
        for nome in grupos
    }

    for nome in grupos:
        print(
            "\nTelegram - sincronizando 7 dias:"
        )

        print(
            "Grupo/canal:",
            nome,
        )

        ok, motivo = multifonte.abrir_chat_telegram_com_retry(
            sock,
            nome,
        )

        if not ok:
            print(
                "Telegram - grupo ignorado:"
            )

            print(
                motivo
            )

            continue

        mensagens = multifonte.coletar_janela_telegram(
            sock
        )

        promocoes = filtrar_promocoes_validas(
            mensagens,
            "telegram",
        )

        for item in mensagens:
            vistos[
                nome
            ].add(
                chave_telegram(
                    item
                )
            )

        cache.extend(
            promocoes
        )

        print(
            "Telegram - promoções válidas em RAM:",
            len(
                promocoes
            ),
        )

        # Reabre o chat para voltar ao fluxo atual.
        # Se falhar, a próxima checagem tentará abrir novamente.
        multifonte.abrir_chat_telegram_com_retry(
            sock,
            nome,
        )

    return (
        cache,
        vistos,
    )


def bootstrap_whatsapp(
    sock,
    grupos,
):
    cache = []
    vistos = {
        nome:
            set()
        for nome in grupos
    }

    for nome in grupos:
        print(
            "\nWhatsApp - sincronizando 7 dias:"
        )

        print(
            "Grupo:",
            nome,
        )

        ok, motivo = multifonte.abrir_grupo_whatsapp_com_retry(
            sock,
            nome,
        )

        if not ok:
            print(
                "WhatsApp - grupo ignorado:"
            )

            print(
                motivo
            )

            continue

        mensagens = multifonte.coletar_janela_whatsapp(
            sock
        )

        promocoes = filtrar_promocoes_validas(
            mensagens,
            "whatsapp",
        )

        for item in mensagens:
            vistos[
                nome
            ].add(
                chave_whatsapp(
                    item
                )
            )

        cache.extend(
            promocoes
        )

        print(
            "WhatsApp - promoções válidas em RAM:",
            len(
                promocoes
            ),
        )

    return (
        cache,
        vistos,
    )


# ============================================================
# CHECAGEM DE NOVAS MENSAGENS
# ============================================================

def checar_novas_telegram(
    sock,
    nome,
    vistos,
    cache,
    identificador,
    precisa_abrir=False,
):
    if precisa_abrir:
        ok, motivo = multifonte.abrir_chat_telegram_com_retry(
            sock,
            nome,
        )

        if not ok:
            print(
                "Telegram - não consegui abrir",
                nome,
                "|",
                motivo,
            )

            return 0

    try:
        lote = telegram.extrair_mensagens_visiveis(
            sock,
            identificador,
        )
    except Exception as erro:
        print(
            "Telegram - erro de leitura:",
            type(
                erro
            ).__name__,
        )

        return 0

    validas = []
    ignoradas_confirmadas = []

    for item in lote:
        chave = chave_telegram(
            item
        )

        if chave in vistos[
            nome
        ]:
            continue

        registro, motivo = diagnosticar_registro(
            item,
            "telegram",
        )

        if registro is not None:
            vistos[
                nome
            ].add(
                chave
            )

            limpar_pendente(
                "telegram",
                nome,
                chave,
            )

            validas.append(
                registro
            )

            continue

        leituras, chave_pendente = registrar_pendente_invalido(
            "telegram",
            nome,
            chave,
            motivo,
        )

        if (
            leituras
            >= CONFIRMACOES_PARA_IGNORAR
        ):
            vistos[
                nome
            ].add(
                chave
            )

            PENDENTES_INVALIDOS[
                "telegram"
            ].pop(
                chave_pendente,
                None,
            )

            ignoradas_confirmadas.append(
                motivo
            )

    if validas:
        cache.extend(
            validas
        )

        print(
            "\n[NOVA PROMOÇÃO] Telegram |",
            nome,
            "|",
            len(
                validas
            ),
            "nova(s) promoção(ões) analisada(s) às",
            datetime.now().strftime(
                "%H:%M:%S"
            ),
        )

    if ignoradas_confirmadas:
        contagem = {}

        for motivo in ignoradas_confirmadas:
            contagem[
                motivo
            ] = (
                contagem.get(
                    motivo,
                    0,
                )
                + 1
            )

        print(
            "\nTelegram |",
            nome,
            "| mensagem(ns) ignorada(s) somente após",
            CONFIRMACOES_PARA_IGNORAR,
            "leituras estáveis | motivos:",
            contagem,
        )

    return len(
        validas
    )


def checar_novas_whatsapp(
    sock,
    nome,
    vistos,
    cache,
    identificador,
    precisa_abrir=False,
):
    if precisa_abrir:
        ok, motivo = multifonte.abrir_grupo_whatsapp_com_retry(
            sock,
            nome,
        )

        if not ok:
            print(
                "WhatsApp - não consegui abrir",
                nome,
                "|",
                motivo,
            )

            return 0

    try:
        lote = whatsapp.extrair_mensagens_visiveis(
            sock,
            identificador,
        )
    except Exception as erro:
        print(
            "WhatsApp - erro de leitura:",
            type(
                erro
            ).__name__,
        )

        return 0

    validas = []
    ignoradas_confirmadas = []

    for item in lote:
        chave = chave_whatsapp(
            item
        )

        if chave in vistos[
            nome
        ]:
            continue

        registro, motivo = diagnosticar_registro(
            item,
            "whatsapp",
        )

        if registro is not None:
            vistos[
                nome
            ].add(
                chave
            )

            limpar_pendente(
                "whatsapp",
                nome,
                chave,
            )

            validas.append(
                registro
            )

            continue

        leituras, chave_pendente = registrar_pendente_invalido(
            "whatsapp",
            nome,
            chave,
            motivo,
        )

        if (
            leituras
            >= CONFIRMACOES_PARA_IGNORAR
        ):
            vistos[
                nome
            ].add(
                chave
            )

            PENDENTES_INVALIDOS[
                "whatsapp"
            ].pop(
                chave_pendente,
                None,
            )

            ignoradas_confirmadas.append(
                motivo
            )

    if validas:
        cache.extend(
            validas
        )

        print(
            "\n[NOVA PROMOÇÃO] WhatsApp |",
            nome,
            "|",
            len(
                validas
            ),
            "nova(s) promoção(ões) analisada(s) às",
            datetime.now().strftime(
                "%H:%M:%S"
            ),
        )

    if ignoradas_confirmadas:
        contagem = {}

        for motivo in ignoradas_confirmadas:
            contagem[
                motivo
            ] = (
                contagem.get(
                    motivo,
                    0,
                )
                + 1
            )

        print(
            "\nWhatsApp |",
            nome,
            "| mensagem(ns) ignorada(s) somente após",
            CONFIRMACOES_PARA_IGNORAR,
            "leituras estáveis | motivos:",
            contagem,
        )

    return len(
        validas
    )


# ============================================================
# RESYNC DE SEGURANÇA
# ============================================================

def ressincronizar(
    sock_tg,
    grupos_tg,
    cache_tg,
    vistos_tg,
    sock_wpp,
    grupos_wpp,
    cache_wpp,
    vistos_wpp,
):
    print(
        "\n============================================================"
    )

    print(
        "RESSINCRONIZAÇÃO COMPLETA DOS ÚLTIMOS 7 DIAS"
    )

    print(
        datetime.now().strftime(
            "%d/%m/%Y %H:%M:%S"
        )
    )

    print(
        "============================================================"
    )

    if sock_tg is not None:
        novo_cache_tg, novos_vistos_tg = bootstrap_telegram(
            sock_tg,
            grupos_tg,
        )

        cache_tg[:] = novo_cache_tg

        vistos_tg.clear()
        vistos_tg.update(
            novos_vistos_tg
        )

    if sock_wpp is not None:
        novo_cache_wpp, novos_vistos_wpp = bootstrap_whatsapp(
            sock_wpp,
            grupos_wpp,
        )

        cache_wpp[:] = novo_cache_wpp

        vistos_wpp.clear()
        vistos_wpp.update(
            novos_vistos_wpp
        )

    salvar_estatisticas(
        cache_tg,
        cache_wpp,
    )


# ============================================================
# MONITOR PRINCIPAL
# ============================================================

def validar_multifonte():
    obrigatorias = [
        "abrir_chat_telegram_com_retry",
        "abrir_grupo_whatsapp_com_retry",
        "coletar_janela_telegram",
        "coletar_janela_whatsapp",
    ]

    faltando = [
        nome
        for nome in obrigatorias
        if not hasattr(
            multifonte,
            nome,
        )
    ]

    if faltando:
        raise RuntimeError(
            "analisar_grupos_multifonte.py incompatível. "
            "Funções ausentes: "
            + ", ".join(
                faltando
            )
        )

    print(
        "Versão do monitor:",
        VERSAO_MONITOR,
    )

    print(
        "Multifonte carregado de:",
        getattr(
            multifonte,
            "__file__",
            "desconhecido",
        ),
    )

    print(
        "Versão multifonte:",
        getattr(
            multifonte,
            "VERSAO_MULTIFONTE",
            "sem marcador",
        ),
    )


def main():
    validar_multifonte()
    print(
        "\nMONITOR COPY INTELLIGENCE - QUASE TEMPO REAL\n"
    )

    print(
        "Somente leitura."
    )

    print(
        "Nenhuma rotina de publicação é chamada."
    )

    print(
        "Novas mensagens são verificadas a cada",
        INTERVALO_VERIFICACAO_SEGUNDOS,
        "segundos."
    )

    print(
        "Quando chega uma promoção nova, ela é analisada "
        "e o resumo agregado é atualizado imediatamente."
    )

    print(
        "A cada 1 hora ocorre uma ressincronização completa "
        "dos últimos 7 dias."
    )

    print(
        "Mensagens completas permanecem somente em RAM."
    )

    print(
        "\nPara vários grupos, separe com ponto e vírgula (;)."
    )

    grupos_tg = ler_lista(
        "\nTelegram: "
    )

    grupos_wpp = ler_lista(
        "WhatsApp: "
    )

    if (
        not grupos_tg
        and not grupos_wpp
    ):
        print(
            "\nNenhum grupo informado."
        )

        return

    print(
        "\nTelegram:",
        formatar_lista(
            grupos_tg
        ),
    )

    print(
        "WhatsApp:",
        formatar_lista(
            grupos_wpp
        ),
    )

    print(
        "\nModo multi-grupo: ROUND-ROBIN."
    )

    print(
        "A cada ciclo, o monitor verifica no máximo "
        "1 grupo do Telegram e 1 grupo do WhatsApp."
    )

    if grupos_tg:
        print(
            "Telegram - intervalo teórico por grupo:",
            INTERVALO_VERIFICACAO_SEGUNDOS
            * len(
                grupos_tg
            ),
            "segundos + tempo de troca/carregamento."
        )

    if grupos_wpp:
        print(
            "WhatsApp - intervalo teórico por grupo:",
            INTERVALO_VERIFICACAO_SEGUNDOS
            * len(
                grupos_wpp
            ),
            "segundos + tempo de troca/carregamento."
        )

    processo_tg = None
    sock_tg = None
    porta_tg = None

    processo_wpp = None
    sock_wpp = None
    porta_wpp = None

    cache_tg = []
    cache_wpp = []

    vistos_tg = {
        nome:
            set()
        for nome in grupos_tg
    }

    vistos_wpp = {
        nome:
            set()
        for nome in grupos_wpp
    }

    try:
        if grupos_tg:
            (
                processo_tg,
                sock_tg,
                porta_tg,
                erro_tg,
            ) = abrir_sessao_telegram()

            if erro_tg:
                print(
                    "\nTelegram indisponível:",
                    erro_tg,
                )

                sock_tg = None

            else:
                cache_tg, vistos_tg = bootstrap_telegram(
                    sock_tg,
                    grupos_tg,
                )

        if grupos_wpp:
            (
                processo_wpp,
                sock_wpp,
                porta_wpp,
                erro_wpp,
            ) = abrir_sessao_whatsapp()

            if erro_wpp:
                print(
                    "\nWhatsApp indisponível:",
                    erro_wpp,
                )

                sock_wpp = None

            else:
                cache_wpp, vistos_wpp = bootstrap_whatsapp(
                    sock_wpp,
                    grupos_wpp,
                )

        salvar_estatisticas(
            cache_tg,
            cache_wpp,
        )

        print(
            "\n============================================================"
        )

        print(
            "MONITOR AO VIVO ATIVO"
        )

        print(
            "============================================================"
        )

        print(
            "Pressione Ctrl+C para encerrar."
        )

        ultimo_resync = time.monotonic()

        contador = 0

        atual_tg = (
            grupos_tg[-1]
            if grupos_tg
            else None
        )

        atual_wpp = (
            grupos_wpp[-1]
            if grupos_wpp
            else None
        )

        indice_tg_live = 0
        indice_wpp_live = 0

        while True:
            contador += 1

            houve_promocao = 0

            # ====================================================
            # TELEGRAM - 1 grupo por ciclo
            # ====================================================
            if (
                sock_tg is not None
                and grupos_tg
            ):
                nome_tg = grupos_tg[
                    indice_tg_live
                ]

                # Com vários grupos, sempre reabre explicitamente
                # o grupo da vez. Com apenas um, mantém a conversa
                # aberta para detecção mais rápida.
                precisa_abrir_tg = (
                    len(
                        grupos_tg
                    )
                    > 1
                )

                houve_promocao += checar_novas_telegram(
                    sock_tg,
                    nome_tg,
                    vistos_tg,
                    cache_tg,
                    20000
                    + (
                        contador
                        * 100
                    )
                    + indice_tg_live,
                    precisa_abrir=
                        precisa_abrir_tg,
                )

                atual_tg = nome_tg

                indice_tg_live = (
                    indice_tg_live
                    + 1
                ) % len(
                    grupos_tg
                )

            # ====================================================
            # WHATSAPP - 1 grupo por ciclo
            # ====================================================
            if (
                sock_wpp is not None
                and grupos_wpp
            ):
                nome_wpp = grupos_wpp[
                    indice_wpp_live
                ]

                precisa_abrir_wpp = (
                    len(
                        grupos_wpp
                    )
                    > 1
                )

                houve_promocao += checar_novas_whatsapp(
                    sock_wpp,
                    nome_wpp,
                    vistos_wpp,
                    cache_wpp,
                    30000
                    + (
                        contador
                        * 100
                    )
                    + indice_wpp_live,
                    precisa_abrir=
                        precisa_abrir_wpp,
                )

                atual_wpp = nome_wpp

                indice_wpp_live = (
                    indice_wpp_live
                    + 1
                ) % len(
                    grupos_wpp
                )

            if houve_promocao:
                salvar_estatisticas(
                    cache_tg,
                    cache_wpp,
                )

            if (
                time.monotonic()
                - ultimo_resync
                >= INTERVALO_RESYNC_SEGUNDOS
            ):
                ressincronizar(
                    sock_tg,
                    grupos_tg,
                    cache_tg,
                    vistos_tg,
                    sock_wpp,
                    grupos_wpp,
                    cache_wpp,
                    vistos_wpp,
                )

                ultimo_resync = time.monotonic()

                # A ressincronização termina no último grupo
                # configurado de cada plataforma.
                atual_tg = (
                    grupos_tg[-1]
                    if grupos_tg
                    else None
                )

                atual_wpp = (
                    grupos_wpp[-1]
                    if grupos_wpp
                    else None
                )

                # Recomeça o round-robin pelo primeiro grupo.
                indice_tg_live = 0
                indice_wpp_live = 0

            time.sleep(
                INTERVALO_VERIFICACAO_SEGUNDOS
            )

    except KeyboardInterrupt:
        print(
            "\nMonitor encerrado pelo usuário."
        )

    finally:
        if sock_tg is not None:
            try:
                sock_tg.close()
            except Exception:
                pass

        if sock_wpp is not None:
            try:
                sock_wpp.close()
            except Exception:
                pass

        _ = processo_tg
        _ = porta_tg
        _ = processo_wpp
        _ = porta_wpp


if __name__ == "__main__":
    main()

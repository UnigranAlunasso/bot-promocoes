VERSAO_MULTIFONTE = "v7"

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

from copy_intelligence import (
    gerar_resumo_agregado,
    gerar_resumo_multifonte,
    salvar_resumo_agregado,
    salvar_resumo_multifonte,
)


# ============================================================
# JANELA DE ANÁLISE
# ============================================================

DIAS_PARA_TRAS = 6

# Hoje + 6 dias anteriores = 7 datas de calendário.
# Ex.: sexta -> sexta, quinta, quarta, terça, segunda, domingo e sábado.
HOJE = datetime.now().date()

DATA_LIMITE = (
    HOJE
    - timedelta(
        days=DIAS_PARA_TRAS
    )
)

# Trava de segurança para não ficar rolando indefinidamente.
MAX_SCROLLS_JANELA = 220


# ============================================================
# DATAS
# ============================================================

def interpretar_timestamp(
    valor,
):
    if not valor:
        return None

    texto = str(
        valor
    ).strip()

    if not texto:
        return None

    try:
        return datetime.fromisoformat(
            texto.replace(
                "Z",
                "+00:00",
            )
        )
    except Exception:
        return None


def data_registro(
    item,
):
    if not isinstance(
        item,
        dict,
    ):
        return None

    momento = interpretar_timestamp(
        item.get(
            "timestamp"
        )
    )

    if momento is None:
        return None

    return momento.date()


def esta_na_janela(
    item,
):
    data = data_registro(
        item
    )

    if data is None:
        return False

    return (
        DATA_LIMITE
        <= data
        <= HOJE
    )


def lote_passou_do_limite(
    lote,
):
    """
    Retorna True quando o lote já contém mensagem anterior
    à data-limite. Nesse ponto não precisamos continuar
    rolando para mensagens ainda mais antigas.
    """

    datas = [
        data_registro(
            item
        )
        for item in lote
    ]

    datas = [
        data
        for data in datas
        if data is not None
    ]

    if not datas:
        return False

    return min(
        datas
    ) < DATA_LIMITE


def filtrar_janela(
    mensagens,
    plataforma,
):
    dentro = []

    sem_timestamp = 0
    fora = 0

    for item in mensagens:
        data = data_registro(
            item
        )

        if data is None:
            sem_timestamp += 1
            continue

        if (
            DATA_LIMITE
            <= data
            <= HOJE
        ):
            registro = dict(
                item
            )

            registro[
                "plataforma"
            ] = plataforma

            dentro.append(
                registro
            )
        else:
            fora += 1

    print(
        f"Janela {plataforma}: "
        f"{DATA_LIMITE.strftime('%d/%m/%Y')} "
        f"até {HOJE.strftime('%d/%m/%Y')}"
    )

    print(
        "Mensagens dentro da janela:",
        len(
            dentro
        ),
    )

    if fora:
        print(
            "Mensagens antigas/futuras descartadas:",
            fora,
        )

    if sem_timestamp:
        print(
            "Mensagens sem data/hora descartadas:",
            sem_timestamp,
        )

    return dentro


# ============================================================
# UTILITÁRIOS
# ============================================================

def normalizar_resultado_abertura(
    resultado,
):
    if isinstance(
        resultado,
        tuple,
    ):
        ok = bool(
            resultado[0]
        ) if resultado else False

        motivo = (
            resultado[1]
            if len(
                resultado
            ) > 1
            else ""
        )

        return (
            ok,
            str(
                motivo
                or ""
            ),
        )

    return (
        bool(
            resultado
        ),
        "",
    )


def imprimir_resumo_fonte(
    nome,
    resumo,
):
    print(
        "\n================================"
    )

    print(
        f"RESUMO {nome.upper()}"
    )

    print(
        "================================"
    )

    print(
        "Promoções analisadas:",
        resumo.get(
            "quantidade_promocoes",
            0,
        ),
    )

    cupons = resumo.get(
        "cupons",
        {},
    )

    print(
        "Posts com cupom:",
        cupons.get(
            "posts_com_cupom",
            0,
        ),
    )

    print(
        "Posts só de cupom:",
        cupons.get(
            "posts_so_de_cupom",
            0,
        ),
    )

    print(
        "Marketplaces:",
        resumo.get(
            "marketplaces",
            {},
        ),
    )

    horarios = resumo.get(
        "horarios",
        {},
    )

    print(
        "Mensagens com horário:",
        horarios.get(
            "mensagens_com_horario",
            0,
        ),
    )

    print(
        "Distribuição por hora:",
        horarios.get(
            "por_hora",
            {},
        ),
    )

    print(
        "Distribuição por dia:",
        horarios.get(
            "por_dia_semana",
            {},
        ),
    )


def imprimir_resumo_multifonte(
    resumo,
):
    dedup = resumo.get(
        "deduplicacao_multifonte",
        {},
    )

    print(
        "\n================================"
    )

    print(
        "RESUMO MULTIFONTE DEDUPLICADO"
    )

    print(
        "================================"
    )

    print(
        "Período analisado:",
        DATA_LIMITE.strftime(
            "%d/%m/%Y"
        ),
        "até",
        HOJE.strftime(
            "%d/%m/%Y"
        ),
    )

    print(
        "Observações válidas:",
        dedup.get(
            "observacoes_validas",
            0,
        ),
    )

    print(
        "Promoções únicas:",
        dedup.get(
            "promocoes_unicas",
            0,
        ),
    )

    print(
        "Espelhamentos removidos:",
        dedup.get(
            "duplicatas_entre_plataformas",
            0,
        ),
    )

    print(
        "Percentual duplicado:",
        str(
            dedup.get(
                "percentual_duplicado",
                0,
            )
        )
        + "%",
    )

    print(
        "Por fonte:",
        dedup.get(
            "por_fonte",
            {},
        ),
    )

    print(
        "Pares de fontes:",
        dedup.get(
            "pares_de_fontes",
            {},
        ),
    )

    print(
        "Marketplaces após dedup:",
        resumo.get(
            "marketplaces",
            {},
        ),
    )

    cupons = resumo.get(
        "cupons",
        {},
    )

    print(
        "Posts com cupom após dedup:",
        cupons.get(
            "posts_com_cupom",
            0,
        ),
    )

    horarios = resumo.get(
        "horarios",
        {},
    )

    print(
        "Distribuição por dia após dedup:",
        horarios.get(
            "por_dia_semana",
            {},
        ),
    )

    produtos = (
        resumo.get(
            "produtos",
            {},
        )
        .get(
            "produtos_mais_repetidos",
            [],
        )
    )

    print(
        "\nProdutos mais repetidos após dedup:"
    )

    if not produtos:
        print(
            "  - nenhum produto identificado"
        )
    else:
        for item in produtos[:10]:
            print(
                "  -",
                item.get(
                    "produto"
                ),
                "| ocorrências:",
                item.get(
                    "ocorrencias",
                    0,
                ),
                "| menor preço:",
                item.get(
                    "menor_preco"
                ),
            )


# ============================================================
# COLETA TELEGRAM ATÉ A DATA-LIMITE
# ============================================================

def _ir_para_final_telegram(sock, identificador=9000):
    """
    Retorna a conversa do Telegram para as mensagens mais recentes.
    """
    try:
        resultado = telegram.avaliar(
            sock,
            identificador,
            """
            (() => {
                const principal = document.querySelector('main');
                if (!principal) return false;

                const candidatos = Array.from(
                    principal.querySelectorAll('div')
                );

                const rolaveis = candidatos.filter((el) => {
                    const estilo = getComputedStyle(el);
                    return (
                        el.scrollHeight > el.clientHeight + 50 &&
                        (
                            estilo.overflowY === 'auto' ||
                            estilo.overflowY === 'scroll'
                        )
                    );
                });

                if (!rolaveis.length) return false;

                rolaveis.sort(
                    (a, b) =>
                        (b.scrollHeight - b.clientHeight) -
                        (a.scrollHeight - a.clientHeight)
                );

                const el = rolaveis[0];
                el.scrollTop = el.scrollHeight;
                el.dispatchEvent(
                    new Event('scroll', {bubbles: true})
                );

                return true;
            })()
            """
        )

        time.sleep(1.5)
        return bool(resultado)

    except Exception as exc:
        print(
            "Telegram: n?o foi poss?vel retornar ao final do chat:",
            exc
        )
        return False


def coletar_janela_telegram(
    sock,
):
    mensagens = []
    vistos = set()

    identificador = 1000

    # Aguarda o primeiro lote real.
    limite_espera = (
        time.monotonic()
        + 12
    )

    while (
        time.monotonic()
        < limite_espera
    ):
        lote = telegram.extrair_mensagens_visiveis(
            sock,
            identificador,
        )

        identificador += 1

        if lote:
            break

        time.sleep(
            0.5
        )
    else:
        lote = []

    for rodada in range(
        MAX_SCROLLS_JANELA
        + 1
    ):
        for item in lote:
            chave = telegram.chave_registro_mensagem(
                item
            )

            if chave in vistos:
                continue

            vistos.add(
                chave
            )

            mensagens.append(
                item
            )

        if lote_passou_do_limite(
            lote
        ):
            print(
                "Telegram: data-limite alcançada; "
                "parando de buscar mensagens antigas."
            )
            break

        if (
            rodada
            >= MAX_SCROLLS_JANELA
        ):
            print(
                "Telegram: limite de rolagens atingido."
            )
            break

        moveu = telegram.subir_chat(
            sock,
            1100 + rodada,
        )

        if not moveu:
            break

        time.sleep(
            getattr(
                telegram,
                "TEMPO_ENTRE_SCROLLS",
                1.0,
            )
        )

        lote = telegram.extrair_mensagens_visiveis(
            sock,
            1200 + rodada,
        )

    print(
        "Telegram - mensagens brutas lidas em memória:",
        len(
            mensagens
        ),
    )

    # Retorna ao final do chat ap?s a coleta hist?rica.
    _ir_para_final_telegram(
        sock,
        9001,
    )

    return filtrar_janela(
        mensagens,
        "telegram",
    )


# ============================================================
# COLETA WHATSAPP ATÉ A DATA-LIMITE
# ============================================================

MAX_SEM_AVANCO_WPP = 12


def _data_mais_antiga_lote(
    lote,
):
    datas = [
        data_registro(
            item
        )
        for item in lote
    ]

    datas = [
        data
        for data in datas
        if data is not None
    ]

    if not datas:
        return None

    return min(
        datas
    )


def _area_scroll_whatsapp(
    sock,
    identificador,
):
    """
    Localiza a área rolável da conversa.
    Retorna somente coordenadas/estado técnico; não lê identidade.
    """

    try:
        return whatsapp.avaliar(
            sock,
            identificador,
            r"""
(() => {
    const candidatos = [
        ...document.querySelectorAll('div')
    ]
    .filter(el => {
        try {
            const r =
                el.getBoundingClientRect();

            return (
                r.left > 350
                && r.width > 400
                && r.height > 250
                && el.scrollHeight
                    > el.clientHeight + 100
            );
        } catch (_) {
            return false;
        }
    })
    .sort(
        (a, b) =>
            b.scrollHeight
            - a.scrollHeight
    );

    if (!candidatos.length) {
        return null;
    }

    const alvo =
        candidatos[0];

    const r =
        alvo.getBoundingClientRect();

    return {
        x:
            Math.round(
                r.left
                + r.width * 0.55
            ),

        y:
            Math.round(
                r.top
                + r.height * 0.40
            ),

        scrollTop:
            Math.round(
                alvo.scrollTop
            ),

        scrollHeight:
            Math.round(
                alvo.scrollHeight
            ),

        clientHeight:
            Math.round(
                alvo.clientHeight
            )
    };
})()
""",
        )
    except Exception:
        return None


def _wheel_whatsapp_real(
    sock,
    identificador,
    repeticoes=2,
    delta=-420,
):
    """
    Fallback com evento físico via CDP.

    O scroll antigo do WhatsApp usa alteração de scrollTop por JS.
    Em listas virtualizadas isso pode parar de carregar histórico.
    O mouseWheel real força o mesmo tipo de interação de uma
    rolagem humana, sem clicar em botões nem enviar mensagens.
    """

    area = _area_scroll_whatsapp(
        sock,
        identificador,
    )

    if not isinstance(
        area,
        dict,
    ):
        return False

    x = area.get(
        "x"
    )

    y = area.get(
        "y"
    )

    if (
        not isinstance(
            x,
            (int, float),
        )
        or not isinstance(
            y,
            (int, float),
        )
    ):
        return False

    try:
        whatsapp.cdp(
            sock,
            identificador + 1,
            "Input.dispatchMouseEvent",
            {
                "type":
                    "mouseMoved",

                "x":
                    x,

                "y":
                    y,
            },
        )

        for indice in range(
            repeticoes
        ):
            whatsapp.cdp(
                sock,
                identificador
                + 10
                + indice,
                "Input.dispatchMouseEvent",
                {
                    "type":
                        "mouseWheel",

                    "x":
                        x,

                    "y":
                        y,

                    "deltaX":
                        0,

                    "deltaY":
                        delta,
                },
            )

            time.sleep(
                0.20
            )

        return True

    except Exception:
        return False


def _forcar_carregamento_whatsapp(
    sock,
    identificador,
    intensidade=1,
):
    """
    Scroll físico gradual.

    Importante: não dispara dezenas de wheels de uma vez.
    O WhatsApp usa lista virtualizada e uma rolagem muito agressiva
    pode pular dias antes de o histórico intermediário ser renderizado.
    """

    if intensidade <= 1:
        repeticoes = 2
        delta = -420
        espera = 1.0
    else:
        repeticoes = 3
        delta = -520
        espera = 1.4

    funcionou = _wheel_whatsapp_real(
        sock,
        identificador,
        repeticoes=repeticoes,
        delta=delta,
    )

    if funcionou:
        time.sleep(
            espera
        )

    return funcionou


def _ir_para_final_whatsapp(
    sock,
    identificador,
):
    """
    Volta fisicamente até o FIM REAL da conversa.

    Importante:
    - não considera suficiente apenas encontrar uma mensagem de hoje;
    - continua rolando para baixo enquanto o viewport muda;
    - só conclui depois de várias tentativas sem nenhuma mudança
      nas mensagens visíveis.

    Isso evita parar, por exemplo, numa mensagem de hoje às 09:14
    quando ainda existem mensagens mais recentes abaixo.
    """

    assinatura_anterior = None
    sem_mudanca = 0

    for rodada in range(
        60
    ):
        try:
            lote_antes = whatsapp.extrair_mensagens_visiveis(
                sock,
                identificador
                + 100
                + (
                    rodada
                    * 20
                ),
            )
        except Exception:
            lote_antes = []

        assinatura_antes = tuple(
            whatsapp.chave_registro(
                item
            )
            for item in lote_antes
            if isinstance(
                item,
                dict,
            )
        )

        # Se o viewport já estava estável antes desta rodada,
        # ainda fazemos wheel para baixo para confirmar.
        area = _area_scroll_whatsapp(
            sock,
            identificador
            + 300
            + (
                rodada
                * 20
            ),
        )

        if not isinstance(
            area,
            dict,
        ):
            return False

        x = area.get(
            "x"
        )

        y = area.get(
            "y"
        )

        if (
            not isinstance(
                x,
                (int, float),
            )
            or not isinstance(
                y,
                (int, float),
            )
        ):
            return False

        try:
            whatsapp.cdp(
                sock,
                identificador
                + 500
                + (
                    rodada
                    * 20
                ),
                "Input.dispatchMouseEvent",
                {
                    "type":
                        "mouseMoved",

                    "x":
                        x,

                    "y":
                        y,
                },
            )

            # Rola para BAIXO. Mantém intensidade moderada:
            # já sabemos que esse mecanismo move a conversa.
            for indice in range(
                6
            ):
                whatsapp.cdp(
                    sock,
                    identificador
                    + 510
                    + (
                        rodada
                        * 20
                    )
                    + indice,
                    "Input.dispatchMouseEvent",
                    {
                        "type":
                            "mouseWheel",

                        "x":
                            x,

                        "y":
                            y,

                        "deltaX":
                            0,

                        "deltaY":
                            1050,
                    },
                )

                time.sleep(
                    0.10
                )

            time.sleep(
                0.9
            )

        except Exception:
            return False

        try:
            lote_depois = whatsapp.extrair_mensagens_visiveis(
                sock,
                identificador
                + 700
                + (
                    rodada
                    * 20
                ),
            )
        except Exception:
            lote_depois = []

        assinatura_depois = tuple(
            whatsapp.chave_registro(
                item
            )
            for item in lote_depois
            if isinstance(
                item,
                dict,
            )
        )

        # Houve movimento real se a composição das mensagens
        # visíveis mudou.
        mudou = (
            assinatura_depois
            != assinatura_antes
            and bool(
                assinatura_depois
            )
        )

        if mudou:
            sem_mudanca = 0
        else:
            # Se o viewport não mudou mesmo após wheel para baixo,
            # estamos muito provavelmente no fim da conversa.
            sem_mudanca += 1

        # Segunda proteção: se o viewport está repetindo entre
        # rodadas, conta como estabilidade adicional.
        if (
            assinatura_depois
            and assinatura_depois
            == assinatura_anterior
        ):
            sem_mudanca += 1

        assinatura_anterior = assinatura_depois

        if sem_mudanca >= 4:
            return True

    return False


def coletar_janela_whatsapp(
    sock,
):
    mensagens = []
    vistos = set()

    identificador = 2000

    # Garante que cada ciclo do monitor comece nas mensagens mais novas.
    _ir_para_final_whatsapp(
        sock,
        1950,
    )

    limite_espera = (
        time.monotonic()
        + 12
    )

    while (
        time.monotonic()
        < limite_espera
    ):
        lote = whatsapp.extrair_mensagens_visiveis(
            sock,
            identificador,
        )

        identificador += 1

        if lote:
            break

        time.sleep(
            0.5
        )
    else:
        lote = []

    sem_avanco = 0
    mais_antiga_global = None
    datas_vistas = set()

    try:
        for rodada in range(
            MAX_SCROLLS_JANELA
            + 1
        ):
            novas = 0

            for item in lote:
                chave = whatsapp.chave_registro(
                    item
                )

                if chave in vistos:
                    continue

                vistos.add(
                    chave
                )

                mensagens.append(
                    item
                )

                novas += 1

                data_item = data_registro(
                    item
                )

                if data_item is not None:
                    datas_vistas.add(
                        data_item
                    )

            mais_antiga = _data_mais_antiga_lote(
                lote
            )

            if (
                mais_antiga is not None
                and (
                    mais_antiga_global is None
                    or mais_antiga < mais_antiga_global
                )
            ):
                mais_antiga_global = mais_antiga

                print(
                    "WhatsApp - avançou até:",
                    mais_antiga.strftime(
                        "%d/%m/%Y"
                    ),
                )

            if novas > 0:
                sem_avanco = 0
            else:
                sem_avanco += 1

            # Só para depois de PROCESSAR o lote que já cruzou
            # a data-limite. Assim o último dia útil da janela
            # já foi coletado antes do encerramento.
            if lote_passou_do_limite(
                lote
            ):
                print(
                    "WhatsApp: data-limite alcançada; "
                    "parando de buscar mensagens antigas."
                )
                break

            if (
                rodada
                >= MAX_SCROLLS_JANELA
            ):
                print(
                    "WhatsApp: limite de segurança de rolagens atingido."
                )
                break

            # Scroll sempre gradual. Cada pequeno passo é seguido
            # de nova extração, evitando saltar sábado/domingo.
            intensidade = (
                1
                if sem_avanco < 3
                else 2
            )

            funcionou = _forcar_carregamento_whatsapp(
                sock,
                5000 + (
                    rodada
                    * 20
                ),
                intensidade=intensidade,
            )

            if not funcionou:
                # Fallback para o método antigo, mas apenas uma vez.
                whatsapp.subir_chat(
                    sock,
                    7000 + rodada,
                )

                time.sleep(
                    1.0
                )

            proximo_lote = whatsapp.extrair_mensagens_visiveis(
                sock,
                8000 + rodada,
            )

            if sem_avanco >= 4:
                print(
                    "WhatsApp: aguardando histórico intermediário carregar..."
                )

                time.sleep(
                    1.5
                )

                proximo_lote = whatsapp.extrair_mensagens_visiveis(
                    sock,
                    9000 + rodada,
                )

            if sem_avanco >= MAX_SEM_AVANCO_WPP:
                print(
                    "WhatsApp: o histórico não avançou após várias "
                    "tentativas. Encerrando esta coleta para não "
                    "ficar preso indefinidamente."
                )
                break

            lote = proximo_lote

    finally:
        # Deixa a conversa novamente no presente para o próximo
        # ciclo horário do monitor.
        voltou = _ir_para_final_whatsapp(
            sock,
            15000,
        )

        if voltou:
            print(
                "WhatsApp: conversa reposicionada nas mensagens mais recentes."
            )

    print(
        "WhatsApp - mensagens brutas lidas em memória:",
        len(
            mensagens
        ),
    )

    if datas_vistas:
        print(
            "WhatsApp - datas encontradas:",
            [
                data.strftime(
                    "%d/%m/%Y"
                )
                for data in sorted(
                    datas_vistas
                )
            ],
        )

    return filtrar_janela(
        mensagens,
        "whatsapp",
    )


# ============================================================
# TELEGRAM
# ============================================================

def abrir_chat_telegram_com_retry(
    sock,
    nome,
):
    """
    O Telegram Web pode localizar/clicar o resultado antes de a
    conversa terminar de montar. Faz uma segunda tentativa curta.
    """

    ultimo_motivo = ""

    for tentativa in range(
        1,
        3,
    ):
        ok, motivo = normalizar_resultado_abertura(
            telegram.abrir_chat(
                sock,
                nome,
            )
        )

        if ok:
            return (
                True,
                "",
            )

        ultimo_motivo = motivo

        if tentativa == 1:
            print(
                "Telegram ainda não carregou a conversa. "
                "Aguardando 5 segundos e tentando novamente..."
            )

            time.sleep(
                5
            )

    return (
        False,
        ultimo_motivo,
    )


def coletar_telegram():
    grupos = telegram.carregar_grupos_analise()

    if not grupos:
        print(
            "\nTelegram: nenhum grupo/canal informado."
        )

        return []

    processo = None
    sock = None
    porta = None

    try:
        resultado = telegram.abrir_telegram()

        if not isinstance(
            resultado,
            tuple,
        ) or len(
            resultado
        ) < 4:
            print(
                "\nTelegram: retorno inesperado de abrir_telegram()."
            )

            return []

        processo, sock, porta, erro = resultado

        if erro:
            print(
                "\nTelegram: não foi possível abrir."
            )

            print(
                "Motivo:",
                erro,
            )

            return []

        todas = []

        for nome in grupos:
            print(
                "\nTelegram:"
            )

            print(
                "Canal/grupo:",
                nome,
            )

            ok, motivo = abrir_chat_telegram_com_retry(
                sock,
                nome,
            )

            if not ok:
                print(
                    "Grupo/canal ignorado."
                )

                if motivo:
                    print(
                        "Motivo:",
                        motivo,
                    )

                continue

            print(
                "Grupo/canal aberto."
            )

            mensagens = coletar_janela_telegram(
                sock
            )

            todas.extend(
                mensagens
            )

        return todas

    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

        _ = processo
        _ = porta


# ============================================================
# WHATSAPP
# ============================================================

def abrir_grupo_whatsapp_com_retry(
    sock,
    nome,
):
    """
    O WhatsApp Web às vezes termina de carregar depois do CDP
    já estar conectado. Faz uma segunda tentativa somente de leitura.
    """

    ultimo_motivo = ""

    for tentativa in range(
        1,
        3,
    ):
        ok, motivo = normalizar_resultado_abertura(
            whatsapp.abrir_grupo(
                sock,
                nome,
            )
        )

        if ok:
            return (
                True,
                "",
            )

        ultimo_motivo = motivo

        if tentativa == 1:
            print(
                "WhatsApp ainda não ficou pronto. "
                "Aguardando 8 segundos e tentando novamente..."
            )

            time.sleep(
                8
            )

    return (
        False,
        ultimo_motivo,
    )


def coletar_whatsapp():
    grupos = whatsapp.grupos_autorizados()

    if not grupos:
        print(
            "\nWhatsApp: nenhum grupo informado."
        )

        return []

    processo = None
    sock = None
    porta = None

    try:
        resultado = whatsapp.abrir_whatsapp()

        if not isinstance(
            resultado,
            tuple,
        ) or len(
            resultado
        ) < 4:
            print(
                "\nWhatsApp: retorno inesperado de abrir_whatsapp()."
            )

            return []

        processo, sock, porta, erro = resultado

        if erro:
            print(
                "\nWhatsApp: não foi possível abrir."
            )

            print(
                "Motivo:",
                erro,
            )

            return []

        todas = []

        for nome in grupos:
            print(
                "\nWhatsApp:"
            )

            print(
                "Grupo:",
                nome,
            )

            ok, motivo = abrir_grupo_whatsapp_com_retry(
                sock,
                nome,
            )

            if not ok:
                print(
                    "Grupo ignorado."
                )

                if motivo:
                    print(
                        "Motivo:",
                        motivo,
                    )

                continue

            print(
                "Grupo aberto."
            )

            mensagens = coletar_janela_whatsapp(
                sock
            )

            todas.extend(
                mensagens
            )

        return todas

    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

        _ = processo
        _ = porta


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\nCOPY INTELLIGENCE - MULTIFONTE\n"
    )

    print(
        "MODO SOMENTE LEITURA."
    )

    print(
        "Nenhuma rotina de envio é chamada."
    )

    print(
        "Mensagens completas ficam somente em memória."
    )

    print(
        "Nenhuma identidade de remetente é salva."
    )

    print(
        "\nJanela temporal:"
    )

    print(
        DATA_LIMITE.strftime(
            "%d/%m/%Y"
        ),
        "até",
        HOJE.strftime(
            "%d/%m/%Y"
        ),
        "(inclusive)",
    )

    mensagens_telegram = coletar_telegram()

    mensagens_whatsapp = coletar_whatsapp()

    if (
        not mensagens_telegram
        and not mensagens_whatsapp
    ):
        print(
            "\nNenhuma mensagem da janela foi coletada."
        )

        return

    if mensagens_telegram:
        resumo_telegram = gerar_resumo_agregado(
            mensagens_telegram
        )

        salvar_resumo_agregado(
            resumo_telegram,
            fonte="telegram",
        )

        imprimir_resumo_fonte(
            "telegram",
            resumo_telegram,
        )

    if mensagens_whatsapp:
        resumo_whatsapp = gerar_resumo_agregado(
            mensagens_whatsapp
        )

        salvar_resumo_agregado(
            resumo_whatsapp,
            fonte="whatsapp",
        )

        imprimir_resumo_fonte(
            "whatsapp",
            resumo_whatsapp,
        )

    todas = (
        mensagens_telegram
        + mensagens_whatsapp
    )

    resumo_multifonte = gerar_resumo_multifonte(
        todas,
        janela_minutos=45,
    )

    # Metadado agregado da janela; sem conteúdo bruto.
    resumo_multifonte[
        "janela_analise"
    ] = {
        "data_inicial":
            DATA_LIMITE.isoformat(),

        "data_final":
            HOJE.isoformat(),

        "dias_para_tras":
            DIAS_PARA_TRAS,

        "datas_inclusivas":
            DIAS_PARA_TRAS + 1,
    }

    salvar_resumo_multifonte(
        resumo_multifonte
    )

    imprimir_resumo_multifonte(
        resumo_multifonte
    )

    mensagens_telegram.clear()
    mensagens_whatsapp.clear()
    todas.clear()

    print(
        "\nResumo combinado deduplicado salvo."
    )

    print(
        "Somente mensagens entre "
        f"{DATA_LIMITE.strftime('%d/%m/%Y')} "
        f"e {HOJE.strftime('%d/%m/%Y')} "
        "entraram nas estatísticas."
    )

    print(
        "Mensagens completas não foram salvas."
    )

    print(
        "Nenhuma mensagem foi enviada."
    )


if __name__ == "__main__":
    executar()

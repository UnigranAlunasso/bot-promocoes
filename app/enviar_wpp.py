import os
import sqlite3
import subprocess
import time

from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

from afiliado import (
    cdp,
    listar_alvos_devtools,
    localizar_navegador,
    porta_local_livre,
    resultado_runtime,
    ws_conectar,
)

from seguranca_publicacao import (
    BloqueioPublicacaoOcupado,
    adquirir_bloqueio_publicacao,
    cancelar_reserva_publicacao,
    confirmar_publicacao,
    garantir_tabelas_seguranca,
    iniciar_envio_publicacao,
    ja_foi_publicado,
    marcar_publicacao_incerta,
    registrar_auditoria,
    reservar_publicacao,
    validar_conformidade_ml,
    validar_destino_publicacao,
    validar_limite_horario,
    validar_link_afiliado,
    validar_mensagem,
    validar_autorizacao_envio,
    validar_prova_afiliado_fila,
    validar_status,
)

from caminhos import (
    exigir_banco_existente,
    resolver_caminho_banco,
)


# ============================================================
# CONFIGURAÇÃO
# ============================================================

BASE_DIR = Path(
    __file__
).resolve().parent.parent

DB_PATH = resolver_caminho_banco()

ENV_PATH = (
    BASE_DIR
    / ".env"
)

load_dotenv(
    ENV_PATH
)

GRUPO_AUTORIZADO = os.getenv(
    "WHATSAPP_GRUPO_AUTORIZADO",
    "ACHADINHOS CLUB",
).strip()

EDGE_WHATSAPP_PROFILE = Path(
    os.getenv(
        "WHATSAPP_EDGE_PROFILE",
        str(
            BASE_DIR
            / "data"
            / "edge_whatsapp"
        ),
    )
)

WHATSAPP_TIMEOUT = 60

DEVTOOLS_START_TIMEOUT = 20

CANAL = "whatsapp"


def ler_booleano_env(nome, padrao=False):
    valor = os.getenv(nome)

    if valor is None:
        return padrao

    return valor.strip().lower() in {
        "1",
        "true",
        "sim",
        "yes",
        "on",
    }


def whatsapp_publicacao_ativa():
    return ler_booleano_env(
        "WHATSAPP_PUBLICACAO_ATIVA",
        False,
    )


def whatsapp_modo_simulacao():
    return ler_booleano_env(
        "WHATSAPP_MODO_SIMULACAO",
        True,
    )


def encerrar_edge_whatsapp_existente():
    """
    Encerra SOMENTE processos do Edge que estiverem usando
    o perfil dedicado data\\edge_whatsapp.

    Não mexe no Edge normal do usuário.
    """
    if os.name != "nt":
        return

    perfil = str(
        EDGE_WHATSAPP_PROFILE
    ).replace(
        "'",
        "''",
    )

    comando = (
        "$p = Get-CimInstance Win32_Process "
        "-Filter \"Name = 'msedge.exe'\" "
        "| Where-Object { "
        "$_.CommandLine -and "
        "$_.CommandLine -like '*"
        + perfil
        + "*' }; "
        "$p | ForEach-Object { "
        "Stop-Process -Id $_.ProcessId -Force "
        "-ErrorAction SilentlyContinue "
        "}"
    )

    try:
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                comando,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )

        time.sleep(
            1.0
        )

    except Exception:
        pass


def devtools_esta_ativo(
    porta
):
    try:
        import httpx

        with httpx.Client(
            timeout=1.0,
            trust_env=False,
        ) as client:
            resposta = client.get(
                f"http://127.0.0.1:{porta}/json/version"
            )

            return resposta.status_code == 200

    except Exception:
        return False


# ============================================================
# BANCO
# ============================================================

def listar_mensagens_prontas():
    """
    Lista somente promoções que já estão em mensagem_pronta
    E que também passam pela prova forte do afiliado.

    Assim itens antigos/incompletos nem aparecem como opção.
    """

    conexao = sqlite3.connect(
        exigir_banco_existente(DB_PATH)
    )

    cursor = conexao.cursor()

    cursor.execute(
        """
        SELECT
            id,
            produto,
            opportunity_score,
            mensagem_final,
            affiliate_url,
            status
        FROM fila_publicacao
        WHERE status = 'mensagem_pronta'
          AND mensagem_final IS NOT NULL
          AND affiliate_url IS NOT NULL
        ORDER BY
            opportunity_score DESC,
            id ASC
        """
    )

    candidatos = cursor.fetchall()

    conexao.close()

    resultados = []

    for (
        id_fila,
        produto,
        opportunity_score,
        mensagem_final,
        affiliate_url,
        status,
    ) in candidatos:
        valido_status, _ = validar_status(
            status
        )

        if not valido_status:
            continue

        valido_mensagem, _ = validar_mensagem(
            mensagem_final
        )

        if not valido_mensagem:
            continue

        valido_link, _ = validar_link_afiliado(
            affiliate_url
        )

        if not valido_link:
            continue

        valido_prova, _ = validar_prova_afiliado_fila(
            fila_id=id_fila,
            affiliate_url=affiliate_url,
            mensagem=mensagem_final,
        )

        if not valido_prova:
            continue

        if ja_foi_publicado(
            id_fila,
            CANAL,
            GRUPO_AUTORIZADO,
        ):
            continue

        resultados.append(
            (
                id_fila,
                produto,
                opportunity_score,
                mensagem_final,
            )
        )

    return resultados

def buscar_promocao(
    id_fila
):
    conexao = sqlite3.connect(
        exigir_banco_existente(DB_PATH)
    )

    cursor = conexao.cursor()

    cursor.execute(
        """
        SELECT
            id,
            produto,
            affiliate_url,
            mensagem_final,
            status
        FROM fila_publicacao
        WHERE id = ?
        LIMIT 1
        """,
        (
            id_fila,
        ),
    )

    resultado = cursor.fetchone()

    conexao.close()

    return resultado


# ============================================================
# SEGURANÇA LOCAL
# ============================================================

def validar_promocao(
    promocao
):
    if not promocao:
        return (
            False,
            "Promoção não encontrada.",
        )

    (
        id_fila,
        produto,
        affiliate_url,
        mensagem_final,
        status,
    ) = promocao

    valido, motivo = validar_status(
        status
    )

    if not valido:
        return (
            False,
            motivo,
        )

    valido, motivo = validar_mensagem(
        mensagem_final
    )

    if not valido:
        return (
            False,
            motivo,
        )

    valido, motivo = validar_link_afiliado(
        affiliate_url
    )

    if not valido:
        return (
            False,
            motivo,
        )

    valido, motivo = validar_prova_afiliado_fila(
        fila_id=id_fila,
        affiliate_url=affiliate_url,
        mensagem=mensagem_final,
    )

    if not valido:
        return (
            False,
            motivo,
        )

    return (
        True,
        "Promoção validada.",
    )


# ============================================================
# EDGE / WHATSAPP WEB
# ============================================================

def abrir_whatsapp():
    navegador = localizar_navegador()

    if not navegador:
        return (
            None,
            None,
            None,
            "Edge/Chrome não encontrado.",
        )

    if not EDGE_WHATSAPP_PROFILE.exists():
        return (
            None,
            None,
            None,
            (
                "Perfil do WhatsApp não encontrado: "
                f"{EDGE_WHATSAPP_PROFILE}"
            ),
        )

    # O Edge pode continuar rodando em segundo plano mesmo
    # depois de todas as janelas serem fechadas. Nesse caso,
    # ele reaproveita o processo antigo e ignora a nova porta
    # de remote-debugging. Encerramos somente o perfil dedicado.
    encerrar_edge_whatsapp_existente()

    porta = porta_local_livre()

    comando = [
        navegador,
        "--disable-gpu",
        "--disable-background-mode",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--new-window",
        "--remote-allow-origins=*",
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={porta}",
        f"--user-data-dir={EDGE_WHATSAPP_PROFILE}",
        "https://web.whatsapp.com/",
    ]

    processo = subprocess.Popen(
        comando,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    # Primeiro confirma que o DevTools realmente subiu nessa porta.
    limite_devtools = (
        time.monotonic()
        + DEVTOOLS_START_TIMEOUT
    )

    while time.monotonic() < limite_devtools:
        if devtools_esta_ativo(
            porta
        ):
            break

        if processo.poll() is not None:
            return (
                processo,
                None,
                porta,
                (
                    "O Edge encerrou antes de iniciar "
                    "o controle de automação."
                ),
            )

        time.sleep(
            0.25
        )

    else:
        return (
            processo,
            None,
            porta,
            (
                "O Edge abriu, mas a porta de automação "
                "não ficou disponível. Pode ter sobrado "
                "um processo antigo do perfil edge_whatsapp."
            ),
        )

    limite = (
        time.monotonic()
        + WHATSAPP_TIMEOUT
    )

    target = None
    qualquer_pagina = None

    while time.monotonic() < limite:
        alvos = listar_alvos_devtools(
            porta
        )

        for candidato in alvos:
            if candidato.get(
                "type"
            ) != "page":
                continue

            if qualquer_pagina is None:
                qualquer_pagina = candidato

            url = candidato.get(
                "url"
            ) or ""

            try:
                host = (
                    urlparse(
                        url
                    ).hostname
                    or ""
                ).lower()

            except Exception:
                continue

            if host == "web.whatsapp.com":
                target = candidato
                break

        if target:
            break

        # Se o Edge abriu outra página (restauração, nova guia etc.),
        # usa essa aba e navega para o WhatsApp pelo próprio DevTools.
        if qualquer_pagina:
            try:
                sock_temp = ws_conectar(
                    qualquer_pagina[
                        "webSocketDebuggerUrl"
                    ],
                    timeout=5,
                )

                cdp(
                    sock_temp,
                    900,
                    "Page.navigate",
                    {
                        "url":
                            "https://web.whatsapp.com/"
                    },
                    timeout=5,
                )

                sock_temp.close()
                qualquer_pagina = None

            except Exception:
                qualquer_pagina = None

        time.sleep(
            0.35
        )

    if not target:
        return (
            processo,
            None,
            porta,
            (
                "O controle do Edge iniciou, mas não foi "
                "possível localizar/navegar uma aba para "
                "web.whatsapp.com."
            ),
        )

    try:
        sock = ws_conectar(
            target[
                "webSocketDebuggerUrl"
            ],
            timeout=5,
        )

    except Exception as erro:
        return (
            processo,
            None,
            porta,
            (
                "Não foi possível conectar ao "
                f"WhatsApp Web: {erro}"
            ),
        )

    return (
        processo,
        sock,
        porta,
        None,
    )


def avaliar(
    sock,
    identificador,
    expressao,
):
    resposta = cdp(
        sock,
        identificador,
        "Runtime.evaluate",
        {
            "expression":
                expressao,

            "returnByValue":
                True,
        },
        timeout=5,
    )

    return resultado_runtime(
        resposta
    )


def esperar_interface(
    sock
):
    """
    Considera o WhatsApp pronto quando a interface autenticada
    estiver visível. Não exige mais um contenteditable específico,
    porque o WhatsApp Web muda bastante o HTML interno.
    """

    limite = (
        time.monotonic()
        + WHATSAPP_TIMEOUT
    )

    identificador = 100

    while time.monotonic() < limite:
        try:
            estado = avaliar(
                sock,
                identificador,
                f"""
(() => {{
    const texto =
        (document.body?.innerText || "").trim();

    const textoLower =
        texto.toLowerCase();

    const grupo =
        {repr(GRUPO_AUTORIZADO)};

    const sinaisQr = [
        "escaneie o código qr",
        "escaneie o codigo qr",
        "scan qr code",
        "use whatsapp on your computer",
        "use o whatsapp no seu computador"
    ];

    const temTextoQr =
        sinaisQr.some(t =>
            textoLower.includes(t)
        );

    const temQrVisual =
        !!document.querySelector(
            'canvas'
        )
        && temTextoQr;

    const paneSide =
        document.querySelector(
            '#pane-side'
        );

    const listaAria =
        [...document.querySelectorAll(
            '[aria-label]'
        )]
        .some(el => {{
            const aria =
                (el.getAttribute("aria-label") || "")
                .toLowerCase();

            return (
                aria.includes("chat list")
                || aria.includes("lista de conversas")
                || aria.includes("lista de chats")
            );
        }});

    const buscaVisivel =
        [...document.querySelectorAll(
            'input, [contenteditable="true"], [role="textbox"]'
        )]
        .some(el => {{
            const r =
                el.getBoundingClientRect();

            if (
                el.offsetParent === null
                || r.width < 10
                || r.height < 10
            ) {{
                return false;
            }}

            const aria =
                (
                    el.getAttribute("aria-label")
                    || el.getAttribute("placeholder")
                    || ""
                )
                .toLowerCase();

            return (
                aria.includes("pesquis")
                || aria.includes("search")
                || (
                    r.left < 650
                    && r.top < 250
                )
            );
        }});

    const grupoNaTela =
        texto.includes(
            grupo
        );

    const pronto =
        document.readyState === "complete"
        && !temQrVisual
        && (
            !!paneSide
            || listaAria
            || buscaVisivel
            || grupoNaTela
        );

    return {{
        ready:
            document.readyState,

        temQr:
            temQrVisual,

        paneSide:
            !!paneSide,

        listaAria:
            listaAria,

        buscaVisivel:
            buscaVisivel,

        grupoNaTela:
            grupoNaTela,

        pronto:
            pronto,

        titulo:
            document.title || ""
    }};
}})()
""",
            )

            identificador += 1

            if isinstance(
                estado,
                dict
            ):
                if estado.get(
                    "temQr"
                ):
                    return (
                        False,
                        (
                            "O WhatsApp Web pediu QR Code. "
                            "Faça login novamente no perfil separado."
                        ),
                    )

                if estado.get(
                    "pronto"
                ):
                    return (
                        True,
                        "Interface autenticada carregada.",
                    )

        except Exception:
            pass

        time.sleep(
            0.5
        )

    return (
        False,
        (
            "O WhatsApp Web abriu, mas a interface autenticada "
            "não foi reconhecida dentro do tempo esperado."
        ),
    )

def verificar_grupo_aberto(
    sock,
    identificador,
):
    grupo_js = repr(
        GRUPO_AUTORIZADO
    )

    return avaliar(
        sock,
        identificador,
        f"""
(() => {{
    const nome =
        {grupo_js};

    const visivel = (el) => {{
        try {{
            const r =
                el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 2
                && r.height > 2
            );
        }} catch (_) {{
            return false;
        }}
    }};

    const candidatos =
        [...document.querySelectorAll(
            '[title], [aria-label], span, div'
        )]
        .filter(el => {{
            if (!visivel(el)) {{
                return false;
            }}

            const title =
                (el.getAttribute("title") || "").trim();

            const aria =
                (el.getAttribute("aria-label") || "").trim();

            const texto =
                (el.textContent || "").trim();

            return (
                title === nome
                || aria === nome
                || texto === nome
            );
        }})
        .map(el => {{
            const r =
                el.getBoundingClientRect();

            return {{
                left:
                    r.left,

                top:
                    r.top,

                width:
                    r.width,

                height:
                    r.height
            }};
        }});

    const cabecalho =
        candidatos.find(x =>
            x.top < 220
            && x.left > 300
        );

    return {{
        aberto:
            !!cabecalho,

        encontrados:
            candidatos.length
    }};
}})()
""",
    )


def localizar_grupo_visivel(
    sock,
    identificador,
):
    grupo_js = repr(
        GRUPO_AUTORIZADO
    )

    return avaliar(
        sock,
        identificador,
        f"""
(() => {{
    const nome =
        {grupo_js};

    const visivel = (el) => {{
        try {{
            const r =
                el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 3
                && r.height > 3
            );
        }} catch (_) {{
            return false;
        }}
    }};

    const itens =
        [...document.querySelectorAll(
            '[title], [aria-label], span, div'
        )]
        .filter(el => {{
            if (!visivel(el)) {{
                return false;
            }}

            const r =
                el.getBoundingClientRect();

            if (r.left > 700) {{
                return false;
            }}

            const title =
                (el.getAttribute("title") || "").trim();

            const aria =
                (el.getAttribute("aria-label") || "").trim();

            const texto =
                (el.textContent || "").trim();

            return (
                title === nome
                || aria === nome
                || texto === nome
            );
        }})
        .map(el => {{
            let alvo = el;

            for (
                let i = 0;
                i < 8
                && alvo
                && alvo.parentElement;
                i++
            ) {{
                const role =
                    alvo.getAttribute?.("role") || "";

                const r =
                    alvo.getBoundingClientRect();

                if (
                    (
                        role === "row"
                        || role === "listitem"
                        || role === "gridcell"
                        || role === "button"
                    )
                    && r.width > 120
                    && r.height > 25
                ) {{
                    break;
                }}

                if (
                    r.width > 180
                    && r.height > 35
                    && r.left < 700
                ) {{
                    break;
                }}

                alvo =
                    alvo.parentElement;
            }}

            const r =
                alvo.getBoundingClientRect();

            return {{
                x:
                    r.left + Math.min(
                        r.width / 2,
                        220
                    ),

                y:
                    r.top + r.height / 2,

                left:
                    r.left,

                top:
                    r.top,

                width:
                    r.width,

                height:
                    r.height
            }};
        }})
        .filter(x =>
            x.left < 700
            && x.top > 100
        )
        .sort((a, b) =>
            a.top - b.top
        );

    return itens.length
        ? itens[0]
        : null;
}})()
""",
    )


def localizar_caixa_busca(
    sock,
    identificador,
):
    return avaliar(
        sock,
        identificador,
        r"""
(() => {
    const visivel = (el) => {
        try {
            const r =
                el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 10
                && r.height > 10
            );
        } catch (_) {
            return false;
        }
    };

    const candidatos =
        [...document.querySelectorAll(
            'input, textarea, [contenteditable="true"], [role="textbox"]'
        )]
        .filter(el => {
            if (!visivel(el)) {
                return false;
            }

            const r =
                el.getBoundingClientRect();

            if (
                r.left > 750
                || r.top > 300
            ) {
                return false;
            }

            const aria =
                (
                    el.getAttribute("aria-label")
                    || ""
                ).toLowerCase();

            const placeholder =
                (
                    el.getAttribute("placeholder")
                    || ""
                ).toLowerCase();

            const dataTab =
                el.getAttribute("data-tab")
                || "";

            const nome =
                (
                    aria
                    + " "
                    + placeholder
                );

            const pareceBusca =
                nome.includes("pesquis")
                || nome.includes("search")
                || nome.includes("procur")
                || dataTab === "3"
                || dataTab === "2";

            return (
                pareceBusca
                || (
                    r.left < 650
                    && r.top < 230
                )
            );
        })
        .map((el, indice) => {
            const r =
                el.getBoundingClientRect();

            return {
                indice,
                tag:
                    el.tagName,

                aria:
                    el.getAttribute("aria-label")
                    || "",

                placeholder:
                    el.getAttribute("placeholder")
                    || "",

                contenteditable:
                    el.getAttribute("contenteditable")
                    || "",

                left:
                    r.left,

                top:
                    r.top,

                width:
                    r.width,

                height:
                    r.height
            };
        })
        .sort((a, b) => {
            const aBusca =
                (
                    a.aria
                    + " "
                    + a.placeholder
                ).toLowerCase();

            const bBusca =
                (
                    b.aria
                    + " "
                    + b.placeholder
                ).toLowerCase();

            const ap =
                (
                    aBusca.includes("pesquis")
                    || aBusca.includes("search")
                )
                ? 0
                : 1;

            const bp =
                (
                    bBusca.includes("pesquis")
                    || bBusca.includes("search")
                )
                ? 0
                : 1;

            return (
                ap - bp
                || a.top - b.top
                || a.left - b.left
            );
        });

    return candidatos.length
        ? candidatos[0]
        : null;
})()
""",
    )


def clicar_icone_busca(
    sock,
    identificador,
):
    return avaliar(
        sock,
        identificador,
        r"""
(() => {
    const visivel = (el) => {
        try {
            const r =
                el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 5
                && r.height > 5
            );
        } catch (_) {
            return false;
        }
    };

    const botoes =
        [...document.querySelectorAll(
            'button, [role="button"], [aria-label], [title]'
        )]
        .filter(el => {
            if (!visivel(el)) {
                return false;
            }

            const r =
                el.getBoundingClientRect();

            if (
                r.left > 750
                || r.top > 300
            ) {
                return false;
            }

            const texto =
                (
                    (el.getAttribute("aria-label") || "")
                    + " "
                    + (el.getAttribute("title") || "")
                    + " "
                    + (el.textContent || "")
                ).toLowerCase();

            return (
                texto.includes("pesquis")
                || texto.includes("search")
                || texto.includes("procur")
            );
        })
        .map(el => {
            const r =
                el.getBoundingClientRect();

            return {
                el,
                top:
                    r.top,

                left:
                    r.left
            };
        })
        .sort((a, b) =>
            a.top - b.top
            || a.left - b.left
        );

    if (!botoes.length) {
        return false;
    }

    botoes[0].el.click();

    return true;
})()
""",
    )


def focar_busca(
    sock,
    identificador,
):
    return avaliar(
        sock,
        identificador,
        r"""
(() => {
    const visivel = (el) => {
        try {
            const r =
                el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 10
                && r.height > 10
            );
        } catch (_) {
            return false;
        }
    };

    const caixas =
        [...document.querySelectorAll(
            'input, textarea, [contenteditable="true"], [role="textbox"]'
        )]
        .filter(el => {
            if (!visivel(el)) {
                return false;
            }

            const r =
                el.getBoundingClientRect();

            if (
                r.left > 750
                || r.top > 300
            ) {
                return false;
            }

            const texto =
                (
                    (el.getAttribute("aria-label") || "")
                    + " "
                    + (el.getAttribute("placeholder") || "")
                ).toLowerCase();

            return (
                texto.includes("pesquis")
                || texto.includes("search")
                || texto.includes("procur")
                || (
                    r.left < 650
                    && r.top < 230
                )
            );
        })
        .sort((a, b) => {
            const ra =
                a.getBoundingClientRect();

            const rb =
                b.getBoundingClientRect();

            return (
                ra.top - rb.top
                || ra.left - rb.left
            );
        });

    if (!caixas.length) {
        return false;
    }

    const alvo =
        caixas[0];

    alvo.focus();

    if (
        alvo.tagName === "INPUT"
        || alvo.tagName === "TEXTAREA"
    ) {
        alvo.value = "";

        alvo.dispatchEvent(
            new Event(
                "input",
                {
                    bubbles:
                        true
                }
            )
        );

        return true;
    }

    try {
        const selecao =
            window.getSelection();

        const intervalo =
            document.createRange();

        intervalo.selectNodeContents(
            alvo
        );

        selecao.removeAllRanges();
        selecao.addRange(
            intervalo
        );

        document.execCommand(
            "delete"
        );

    } catch (_) {
        alvo.textContent = "";
    }

    return true;
})()
""",
    )


def clicar_coordenadas(
    sock,
    base_id,
    alvo
):
    x = alvo.get(
        "x"
    )

    y = alvo.get(
        "y"
    )

    if not isinstance(
        x,
        (int, float),
    ) or not isinstance(
        y,
        (int, float),
    ):
        return False

    cdp(
        sock,
        base_id,
        "Input.dispatchMouseEvent",
        {
            "type":
                "mouseMoved",

            "x":
                x,

            "y":
                y,
        },
        timeout=5,
    )

    cdp(
        sock,
        base_id + 1,
        "Input.dispatchMouseEvent",
        {
            "type":
                "mousePressed",

            "x":
                x,

            "y":
                y,

            "button":
                "left",

            "clickCount":
                1,
        },
        timeout=5,
    )

    cdp(
        sock,
        base_id + 2,
        "Input.dispatchMouseEvent",
        {
            "type":
                "mouseReleased",

            "x":
                x,

            "y":
                y,

            "button":
                "left",

            "clickCount":
                1,
        },
        timeout=5,
    )

    return True


def buscar_grupo(
    sock
):
    # 1) Se o grupo já estiver aberto, encerra a busca.
    estado = verificar_grupo_aberto(
        sock,
        300,
    )

    if (
        isinstance(
            estado,
            dict
        )
        and estado.get(
            "aberto"
        )
    ):
        return (
            True,
            "Grupo já estava aberto.",
        )

    # 2) Tenta localizar o grupo já visível na lista,
    # antes de usar a caixa de pesquisa.
    alvo_visivel = localizar_grupo_visivel(
        sock,
        301,
    )

    if isinstance(
        alvo_visivel,
        dict
    ):
        if clicar_coordenadas(
            sock,
            302,
            alvo_visivel,
        ):
            time.sleep(
                1.0
            )

            estado = verificar_grupo_aberto(
                sock,
                306,
            )

            if (
                isinstance(
                    estado,
                    dict
                )
                and estado.get(
                    "aberto"
                )
            ):
                return (
                    True,
                    (
                        "Grupo encontrado diretamente "
                        "na lista e aberto."
                    ),
                )

    # 3) Procura a caixa de pesquisa em vários formatos.
    caixa = localizar_caixa_busca(
        sock,
        310,
    )

    # 4) Se ainda não houver caixa, tenta clicar no botão/ícone
    # de pesquisa e procura novamente.
    if not isinstance(
        caixa,
        dict
    ):
        clicou_busca = clicar_icone_busca(
            sock,
            311,
        )

        if clicou_busca:
            time.sleep(
                0.8
            )

            caixa = localizar_caixa_busca(
                sock,
                312,
            )

    if not isinstance(
        caixa,
        dict
    ):
        return (
            False,
            (
                "Não encontrei a caixa de pesquisa nem "
                "o grupo visível na lista do WhatsApp Web."
            ),
        )

    focou = focar_busca(
        sock,
        313,
    )

    if not focou:
        return (
            False,
            "Não foi possível focar a pesquisa.",
        )

    # Digita pelo DevTools para funcionar tanto em input
    # quanto em contenteditable.
    cdp(
        sock,
        314,
        "Input.insertText",
        {
            "text":
                GRUPO_AUTORIZADO
        },
        timeout=5,
    )

    time.sleep(
        1.5
    )

    # 5) Depois da pesquisa, procura o grupo por title,
    # aria-label ou texto exato.
    alvo = localizar_grupo_visivel(
        sock,
        315,
    )

    if not isinstance(
        alvo,
        dict
    ):
        return (
            False,
            (
                "O grupo autorizado não apareceu "
                "depois da pesquisa."
            ),
        )

    if not clicar_coordenadas(
        sock,
        316,
        alvo,
    ):
        return (
            False,
            "Coordenadas do grupo inválidas.",
        )

    time.sleep(
        1.0
    )

    estado = verificar_grupo_aberto(
        sock,
        320,
    )

    if (
        isinstance(
            estado,
            dict
        )
        and estado.get(
            "aberto"
        )
    ):
        return (
            True,
            "Grupo localizado e aberto.",
        )

    return (
        False,
        (
            "O grupo apareceu, mas não consegui "
            "confirmar que foi aberto."
        ),
    )

# ============================================================
# CAIXA DE MENSAGEM / ENVIO REAL
# ============================================================

def normalizar_texto_whatsapp(texto):
    return (
        str(texto or "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )


def _avaliar_compositor(sock, identificador):
    return avaliar(
        sock,
        identificador,
        r"""
(() => {
    const visivel = (el) => {
        try {
            const r = el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 50
                && r.height > 20
                && r.left > 250
                && r.bottom > window.innerHeight * 0.55
            );
        } catch (_) {
            return false;
        }
    };

    const candidatos =
        [...document.querySelectorAll(
            '[contenteditable="true"][role="textbox"], '
            + '[contenteditable="true"][data-tab], '
            + 'div[contenteditable="true"]'
        )]
        .filter(visivel)
        .sort((a, b) =>
            b.getBoundingClientRect().top
            - a.getBoundingClientRect().top
        );

    if (!candidatos.length) {
        return null;
    }

    const alvo = candidatos[0];
    const r = alvo.getBoundingClientRect();

    return {
        x: r.left + Math.min(r.width / 2, 300),
        y: r.top + r.height / 2,
        texto: alvo.innerText || alvo.textContent || "",
        vazio: !(alvo.innerText || alvo.textContent || "").trim()
    };
})()
""",
    )


def focar_limpar_compositor(sock, identificador):
    return avaliar(
        sock,
        identificador,
        r"""
(() => {
    const visivel = (el) => {
        try {
            const r = el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 50
                && r.height > 20
                && r.left > 250
                && r.bottom > window.innerHeight * 0.55
            );
        } catch (_) {
            return false;
        }
    };

    const candidatos =
        [...document.querySelectorAll(
            '[contenteditable="true"][role="textbox"], '
            + '[contenteditable="true"][data-tab], '
            + 'div[contenteditable="true"]'
        )]
        .filter(visivel)
        .sort((a, b) =>
            b.getBoundingClientRect().top
            - a.getBoundingClientRect().top
        );

    if (!candidatos.length) {
        return false;
    }

    const alvo = candidatos[0];
    alvo.focus();

    try {
        const selecao = window.getSelection();
        const intervalo = document.createRange();

        intervalo.selectNodeContents(alvo);
        selecao.removeAllRanges();
        selecao.addRange(intervalo);

        document.execCommand("delete");
    } catch (_) {
        alvo.textContent = "";
    }

    return true;
})()
""",
    )


def preparar_mensagem(sock, mensagem):
    grupo = verificar_grupo_aberto(
        sock,
        500,
    )

    if not isinstance(grupo, dict) or not grupo.get("aberto"):
        return (
            False,
            "O grupo autorizado não está aberto.",
        )

    if not focar_limpar_compositor(
        sock,
        501,
    ):
        return (
            False,
            "Não encontrei/focalizei a caixa de mensagem.",
        )

    cdp(
        sock,
        502,
        "Input.insertText",
        {
            "text": mensagem,
        },
        timeout=8,
    )

    time.sleep(0.8)

    estado = _avaliar_compositor(
        sock,
        503,
    )

    if not isinstance(estado, dict):
        return (
            False,
            "Não consegui conferir a mensagem preparada.",
        )

    esperado = normalizar_texto_whatsapp(
        mensagem
    )

    encontrado = normalizar_texto_whatsapp(
        estado.get("texto")
    )

    if encontrado != esperado:
        return (
            False,
            (
                "O texto preparado no WhatsApp não corresponde "
                "exatamente à mensagem validada."
            ),
        )

    return (
        True,
        "Mensagem preparada e conferida.",
    )


def limpar_compositor(sock):
    try:
        focar_limpar_compositor(
            sock,
            550,
        )
    except Exception:
        pass


def validar_travas_envio_real(
    id_fila,
):
    if not whatsapp_publicacao_ativa():
        return (
            False,
            "WHATSAPP_PUBLICACAO_ATIVA está desligada.",
        )

    if whatsapp_modo_simulacao():
        return (
            False,
            "WHATSAPP_MODO_SIMULACAO está ligado.",
        )

    valido, motivo = validar_destino_publicacao(
        CANAL,
        GRUPO_AUTORIZADO,
    )

    if not valido:
        return (
            False,
            motivo,
        )

    if ja_foi_publicado(
        id_fila,
        CANAL,
        GRUPO_AUTORIZADO,
    ):
        return (
            False,
            "Essa promoção já foi enviada para este grupo.",
        )

    valido, motivo = validar_limite_horario(
        CANAL,
        GRUPO_AUTORIZADO,
    )

    if not valido:
        return (
            False,
            motivo,
        )

    return (
        True,
        "OK",
    )


def validar_mensagem_preparada(
    sock,
    mensagem,
):
    grupo = verificar_grupo_aberto(
        sock,
        600,
    )

    if not isinstance(grupo, dict) or not grupo.get("aberto"):
        return (
            False,
            "O grupo autorizado deixou de estar aberto.",
        )

    estado = _avaliar_compositor(
        sock,
        601,
    )

    if not isinstance(estado, dict):
        return (
            False,
            "Não consegui reconferir a caixa de mensagem.",
        )

    esperado = normalizar_texto_whatsapp(
        mensagem
    )

    encontrado = normalizar_texto_whatsapp(
        estado.get("texto")
    )

    if encontrado != esperado:
        return (
            False,
            "O texto mudou antes do envio. Envio bloqueado.",
        )

    return (
        True,
        "Mensagem preparada e conferida.",
    )


def enviar_mensagem_preparada(
    sock,
    mensagem,
    fila_id=None,
    token_reserva=None,
    bloqueio=None,
    validar_antes=True,
):
    # Mantém compatibilidade para chamadores antigos, mas o fluxo protegido
    # valida antes de marcar o estado enviando e usa validar_antes=False.
    autorizado, motivo = validar_autorizacao_envio(
        fila_id,
        CANAL,
        GRUPO_AUTORIZADO,
        token_reserva,
        bloqueio,
        mensagem=mensagem,
        consumir=True,
    )
    if not autorizado:
        return False, motivo

    if validar_antes:
        valido, motivo = validar_mensagem_preparada(
            sock,
            mensagem,
        )

        if not valido:
            return False, motivo

    cdp(
        sock,
        602,
        "Input.dispatchKeyEvent",
        {
            "type": "keyDown",
            "key": "Enter",
            "code": "Enter",
            "windowsVirtualKeyCode": 13,
            "nativeVirtualKeyCode": 13,
        },
        timeout=5,
    )

    cdp(
        sock,
        603,
        "Input.dispatchKeyEvent",
        {
            "type": "keyUp",
            "key": "Enter",
            "code": "Enter",
            "windowsVirtualKeyCode": 13,
            "nativeVirtualKeyCode": 13,
        },
        timeout=5,
    )

    limite = time.monotonic() + 12

    while time.monotonic() < limite:
        time.sleep(0.4)

        estado = _avaliar_compositor(
            sock,
            604,
        )

        if isinstance(estado, dict) and estado.get("vazio"):
            return (
                True,
                "A caixa esvaziou após o envio.",
            )

    return (
        False,
        (
            "O Enter foi acionado, mas não consegui confirmar "
            "que a caixa esvaziou."
        ),
    )


# ============================================================
# SIMULAÇÃO
# ============================================================

def processar_whatsapp(
    promocao
):
    (
        id_fila,
        produto,
        affiliate_url,
        mensagem_final,
        status,
    ) = promocao

    valido, motivo = validar_promocao(
        promocao
    )

    if not valido:
        print(
            "\n❌ PROCESSAMENTO BLOQUEADO"
        )

        print(
            "Motivo:",
            motivo,
        )

        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=GRUPO_AUTORIZADO,
            acao="whatsapp_bloqueado",
            motivo=motivo,
            mensagem=mensagem_final,
        )

        return False

    # Em condições bloqueadas não há motivo para abrir o navegador. A
    # simulação é inteiramente local e não acessa o grupo do WhatsApp.
    if (
        whatsapp_modo_simulacao()
        or not whatsapp_publicacao_ativa()
    ):
        print(
            "\n================================"
        )

        print(
            "🧪 SIMULAÇÃO WHATSAPP"
        )

        print(
            "================================"
        )

        print(
            "ID:",
            id_fila,
        )

        print(
            "Produto:",
            produto,
        )

        print(
            "Grupo autorizado:",
            GRUPO_AUTORIZADO,
        )

        print(
            "\n📤 SERIA ENVIADO:\n"
        )

        print(
            mensagem_final,
        )

        print(
            "🔒 NADA FOI ENVIADO E O NAVEGADOR NÃO FOI ABERTO."
        )

        return True

    valido, motivo = validar_travas_envio_real(
        id_fila,
    )

    if not valido:
        print(
            "\n❌ ENVIO REAL BLOQUEADO"
        )

        print(
            "Motivo:",
            motivo,
        )

        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=GRUPO_AUTORIZADO,
            acao="whatsapp_bloqueado",
            motivo=motivo,
            mensagem=mensagem_final,
        )

        return False

    valido, motivo = validar_conformidade_ml(
        affiliate_url,
        CANAL,
    )

    if not valido:
        print(
            "\n❌ ENVIO REAL BLOQUEADO"
        )

        print(
            "Motivo:",
            motivo,
        )

        registrar_auditoria(
            fila_id=id_fila,
            canal=CANAL,
            destino=GRUPO_AUTORIZADO,
            acao="whatsapp_bloqueado",
            motivo=motivo,
            mensagem=mensagem_final,
        )

        return False

    print(
        "\n🔒 Afiliado e mensagem validados."
    )

    print(
        "🌐 Abrindo WhatsApp Web "
        "no perfil separado..."
    )

    processo, sock, porta, erro = abrir_whatsapp()

    if erro:
        print(
            "\n❌ NÃO FOI POSSÍVEL ABRIR O WHATSAPP."
        )

        print(
            "Motivo:",
            erro,
        )

        return False

    bloqueio = None

    try:
        pronto, motivo = esperar_interface(
            sock
        )

        if not pronto:
            print(
                "\n❌ WHATSAPP NÃO ESTÁ PRONTO."
            )

            print(
                "Motivo:",
                motivo,
            )

            return False

        encontrou, motivo = buscar_grupo(
            sock
        )

        if not encontrou:
            print(
                "\n❌ GRUPO NÃO CONFIRMADO."
            )

            print(
                "Motivo:",
                motivo,
            )

            return False

        preparado, motivo = preparar_mensagem(
            sock,
            mensagem_final,
        )

        if not preparado:
            print(
                "\n❌ NÃO FOI POSSÍVEL PREPARAR A MENSAGEM."
            )

            print(
                "Motivo:",
                motivo,
            )

            limpar_compositor(
                sock
            )

            return False

        print(
            "\n================================"
        )

        print(
            "⚠️ ENVIO REAL PREPARADO"
        )

        print(
            "================================"
        )

        print(
            "ID:",
            id_fila,
        )

        print(
            "Produto:",
            produto,
        )

        print(
            "Grupo:",
            GRUPO_AUTORIZADO,
        )

        print(
            "\n📤 MENSAGEM EXATA:\n"
        )

        print(
            mensagem_final
        )

        print(
            "\n⚠️ A mensagem está preenchida "
            "no WhatsApp, mas ainda NÃO foi enviada."
        )

        # Revalidação imediatamente antes da reserva e do Enter. A própria
        # reserva solicita a confirmação humana vinculada à mensagem exata.
        promocao_final = buscar_promocao(
            id_fila
        )

        valido, motivo = validar_promocao(
            promocao_final
        )

        if not valido:
            limpar_compositor(
                sock
            )

            print(
                "\n❌ A promoção deixou de ser válida."
            )

            print(
                "Motivo:",
                motivo,
            )

            return False

        valido, motivo = validar_travas_envio_real(
            id_fila
        )

        if not valido:
            limpar_compositor(
                sock
            )

            print(
                "\n❌ As travas mudaram antes do envio."
            )

            print(
                "Motivo:",
                motivo,
            )

            return False

        reservado, motivo, token_reserva = reservar_publicacao(
            fila_id=id_fila,
            canal=CANAL,
            destino=GRUPO_AUTORIZADO,
            mensagem=mensagem_final,
        )

        if not reservado:
            limpar_compositor(
                sock
            )

            print(
                "\n🔒 RESERVA DE PUBLICAÇÃO BLOQUEADA"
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
                GRUPO_AUTORIZADO,
            )
        except BloqueioPublicacaoOcupado:
            cancelar_reserva_publicacao(
                fila_id=id_fila,
                canal=CANAL,
                destino=GRUPO_AUTORIZADO,
                token_reserva=token_reserva,
                motivo="Outro processo ainda controla esta publicação.",
                mensagem=mensagem_final,
            )
            limpar_compositor(sock)
            print("\n🔒 PUBLICAÇÃO JÁ ESTÁ EM PROCESSAMENTO.")
            return False

        # Esta checagem ainda ocorre antes do estado enviando e antes do
        # Enter. Se falhar, é seguro invalidar a reserva sem classificar o
        # resultado como incerto.
        preparado, motivo = validar_mensagem_preparada(
            sock,
            mensagem_final,
        )

        if not preparado:
            cancelar_reserva_publicacao(
                fila_id=id_fila,
                canal=CANAL,
                destino=GRUPO_AUTORIZADO,
                token_reserva=token_reserva,
                motivo="Falha antes de iniciar o envio externo do WhatsApp.",
                mensagem=mensagem_final,
            )

            limpar_compositor(
                sock
            )

            print(
                "\n❌ A MENSAGEM NÃO ESTÁ PRONTA PARA ENVIO."
            )

            print(
                "Motivo:",
                motivo,
            )

            return False

        iniciou, motivo = iniciar_envio_publicacao(
            fila_id=id_fila,
            canal=CANAL,
            destino=GRUPO_AUTORIZADO,
            token_reserva=token_reserva,
            mensagem=mensagem_final,
            bloqueio=bloqueio,
        )

        if not iniciou:
            cancelar_reserva_publicacao(
                fila_id=id_fila,
                canal=CANAL,
                destino=GRUPO_AUTORIZADO,
                token_reserva=token_reserva,
                motivo="Falha antes de iniciar o envio externo do WhatsApp.",
                mensagem=mensagem_final,
            )

            limpar_compositor(
                sock
            )

            print(
                "\n❌ NÃO FOI POSSÍVEL INICIAR O ENVIO."
            )

            return False

        try:
            enviado, motivo = enviar_mensagem_preparada(
                sock,
                mensagem_final,
                fila_id=id_fila,
                token_reserva=token_reserva,
                bloqueio=bloqueio,
                validar_antes=False,
            )
        except Exception:
            enviado = False
            motivo = "Falha técnica após o estado enviando ser persistido."

        if not enviado:
            marcou_incerta, _ = marcar_publicacao_incerta(
                fila_id=id_fila,
                canal=CANAL,
                destino=GRUPO_AUTORIZADO,
                token_reserva=token_reserva,
                motivo=(
                    "O Enter foi acionado ou o resultado não pôde ser "
                    "confirmado no WhatsApp."
                ),
                mensagem=mensagem_final,
                bloqueio=bloqueio,
            )

            print(
                "\n❌ ENVIO INCONCLUSIVO"
            )

            print(
                "A publicação foi bloqueada para reenvio automático.",
            )

            if not marcou_incerta:
                print(
                    "A reconciliação manual deverá verificar o estado persistido."
                )

            return False

        confirmado, motivo = confirmar_publicacao(
            fila_id=id_fila,
            canal=CANAL,
            destino=GRUPO_AUTORIZADO,
            token_reserva=token_reserva,
            mensagem=mensagem_final,
            mensagem_id=None,
            bloqueio=bloqueio,
        )

        if not confirmado:
            marcar_publicacao_incerta(
                fila_id=id_fila,
                canal=CANAL,
                destino=GRUPO_AUTORIZADO,
                token_reserva=token_reserva,
                motivo=(
                    "WhatsApp aceitou a mensagem, mas a confirmação local "
                    "não foi concluída."
                ),
                mensagem=mensagem_final,
                bloqueio=bloqueio,
            )

            print(
                "\n⚠️ ENVIO COM RESULTADO INCERTO."
            )

            print(
                "Nenhum reenvio automático será realizado."
            )

            return False

        print(
            "\n✅ MENSAGEM ENVIADA."
        )

        print(
            "✅ Grupo:",
            GRUPO_AUTORIZADO,
        )

        print(
            "✅ ID:",
            id_fila,
        )

        print(
            "✅ Envio registrado contra duplicação e fila atualizada."
        )

        return True

    finally:
        if bloqueio is not None:
            bloqueio.liberar()

        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

        # Deixa o Edge aberto para inspeção visual.
        _ = processo
        _ = porta


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    # Migração explícita do fluxo executável; importar este módulo não toca
    # no banco nem no navegador.
    garantir_tabelas_seguranca()

    print(
        "\nWHATSAPP - PUBLICADOR CONTROLADO\n"
    )

    print(
        "🔒 Grupo autorizado:",
        GRUPO_AUTORIZADO,
    )

    print(
        "WhatsApp publicação ativa:",
        whatsapp_publicacao_ativa(),
    )

    print(
        "WhatsApp modo simulação:",
        whatsapp_modo_simulacao(),
    )

    if (
        not whatsapp_publicacao_ativa()
        or whatsapp_modo_simulacao()
    ):
        print(
            "🔒 ENVIO REAL BLOQUEADO."
        )
    else:
        print(
            "⚠️ ENVIO REAL HABILITADO."
        )

        print(
            "⚠️ Ainda exige confirmação manual PUBLICAR."
        )

    promocoes = listar_mensagens_prontas()

    if not promocoes:
        print(
            "\nℹ️ Nenhuma promoção válida e "
            "ainda não enviada para o WhatsApp."
        )

        return

    print(
        "\nPromoções disponíveis:\n"
    )

    for (
        id_fila,
        produto,
        opportunity_score,
        mensagem_final,
    ) in promocoes:
        print(
            "----------------------------"
        )

        print(
            "ID:",
            id_fila,
        )

        print(
            "Produto:",
            produto,
        )

        print(
            "Opportunity Score:",
            opportunity_score,
        )

    try:
        id_escolhido = int(
            input(
                "\nID para processar no WhatsApp: "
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

    processar_whatsapp(
        promocao
    )


if __name__ == "__main__":
    executar()

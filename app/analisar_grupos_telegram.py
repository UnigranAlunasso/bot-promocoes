import os
import re
import subprocess
import time
from datetime import datetime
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

from copy_intelligence import (
    gerar_resumo_agregado,
    salvar_resumo_agregado,
)


# ============================================================
# CAMINHOS / CONFIGURAÇÃO
# ============================================================

BASE_DIR = Path(
    __file__
).resolve().parent.parent

ENV_PATH = (
    BASE_DIR
    / ".env"
)

load_dotenv(
    ENV_PATH
)

EDGE_TELEGRAM_PROFILE = Path(
    os.getenv(
        "TELEGRAM_EDGE_PROFILE",
        str(
            BASE_DIR
            / "data"
            / "edge_telegram"
        ),
    )
)

TELEGRAM_URL = os.getenv(
    "TELEGRAM_WEB_URL",
    "https://web.telegram.org/k/",
).strip()

TELEGRAM_TIMEOUT = int(
    os.getenv(
        "TELEGRAM_TIMEOUT",
        "180",
    )
)

DEVTOOLS_START_TIMEOUT = 20

MAX_RODADAS_SCROLL = int(
    os.getenv(
        "TELEGRAM_ANALISE_RODADAS_SCROLL",
        "5",
    )
)

TEMPO_ENTRE_SCROLLS = float(
    os.getenv(
        "TELEGRAM_ANALISE_ESPERA_SCROLL",
        "0.8",
    )
)


# ============================================================
# ALLOWLIST DE GRUPOS
# ============================================================

def carregar_grupos_analise():
    """
    Exemplo opcional no .env:

    TELEGRAM_GRUPOS_ANALISE=Grupo 1|Canal 2|Grupo 3

    Sem variável, pede um nome exato no terminal.
    """

    bruto = os.getenv(
        "TELEGRAM_GRUPOS_ANALISE",
        "",
    ).strip()

    if bruto:
        grupos = [
            parte.strip()
            for parte in bruto.replace(
                ";",
                "|",
            ).split("|")
            if parte.strip()
        ]

        return list(
            dict.fromkeys(
                grupos
            )
        )

    nome = input(
        "\nNome EXATO de um grupo/canal do Telegram "
        "para analisar: "
    ).strip()

    if not nome:
        return []

    return [
        nome
    ]


# ============================================================
# EDGE / TELEGRAM WEB
# ============================================================

def encerrar_edge_telegram_existente():
    """
    Encerra somente processos Edge usando o perfil dedicado
    data\\edge_telegram.

    Não mexe no navegador normal do usuário.
    """

    if os.name != "nt":
        return

    perfil = str(
        EDGE_TELEGRAM_PROFILE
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

            return (
                resposta.status_code
                == 200
            )

    except Exception:
        return False


def abrir_telegram():
    navegador = localizar_navegador()

    if not navegador:
        return (
            None,
            None,
            None,
            "Edge/Chrome não encontrado.",
        )

    EDGE_TELEGRAM_PROFILE.mkdir(
        parents=True,
        exist_ok=True,
    )

    encerrar_edge_telegram_existente()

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
        f"--user-data-dir={EDGE_TELEGRAM_PROFILE}",
        TELEGRAM_URL,
    ]

    processo = subprocess.Popen(
        comando,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    limite_devtools = (
        time.monotonic()
        + DEVTOOLS_START_TIMEOUT
    )

    while (
        time.monotonic()
        < limite_devtools
    ):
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
                "não ficou disponível."
            ),
        )

    limite = (
        time.monotonic()
        + 30
    )

    target = None
    qualquer_pagina = None

    while (
        time.monotonic()
        < limite
    ):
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

            url = (
                candidato.get(
                    "url"
                )
                or ""
            )

            try:
                host = (
                    urlparse(
                        url
                    ).hostname
                    or ""
                ).lower()

            except Exception:
                continue

            if host == "web.telegram.org":
                target = candidato
                break

        if target:
            break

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
                            TELEGRAM_URL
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
                "Não foi possível localizar "
                "a aba do Telegram Web."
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
                "Não foi possível conectar "
                f"ao Telegram Web: {erro}"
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
        timeout=8,
    )

    return resultado_runtime(
        resposta
    )


# ============================================================
# LOGIN / INTERFACE
# ============================================================

def esperar_interface(
    sock
):
    """
    Primeiro uso:
    - o Edge dedicado pode pedir login no Telegram;
    - faça o login normalmente nessa janela;
    - o script espera a interface autenticada aparecer.

    Não lê nem copia cookies, sessão, token ou código.
    """

    limite = (
        time.monotonic()
        + TELEGRAM_TIMEOUT
    )

    identificador = 100

    avisou_login = False

    while (
        time.monotonic()
        < limite
    ):
        try:
            estado = avaliar(
                sock,
                identificador,
                r"""
(() => {
    const texto =
        (document.body?.innerText || "")
        .toLowerCase();

    const caixas =
        [...document.querySelectorAll(
            'input, [contenteditable="true"], [role="textbox"]'
        )];

    const temBusca =
        caixas.some(el => {
            const aria =
                (
                    el.getAttribute("aria-label")
                    || el.getAttribute("placeholder")
                    || ""
                ).toLowerCase();

            return (
                aria.includes("search")
                || aria.includes("pesquis")
            );
        });

    const temListaChats =
        !!document.querySelector(
            '.chatlist, .chat-list, '
            + '[class*="chatlist"], '
            + '[class*="ChatList"]'
        );

    const pareceLogin =
        texto.includes("log in")
        || texto.includes("sign in")
        || texto.includes("entrar")
        || texto.includes("phone number")
        || texto.includes("número de telefone")
        || texto.includes("qr code");

    return {
        ready:
            document.readyState,

        temBusca:
            temBusca,

        temListaChats:
            temListaChats,

        pareceLogin:
            pareceLogin,

        pronto:
            (
                document.readyState === "complete"
                && (
                    temBusca
                    || temListaChats
                )
                && !pareceLogin
            )
    };
})()
""",
            )

            identificador += 1

            if isinstance(
                estado,
                dict,
            ):
                if estado.get(
                    "pronto"
                ):
                    return (
                        True,
                        "Interface autenticada carregada.",
                    )

                if (
                    estado.get(
                        "pareceLogin"
                    )
                    and not avisou_login
                ):
                    print(
                        "\n🔐 Primeiro acesso ao Telegram."
                    )

                    print(
                        "Faça o login normalmente na janela "
                        "do Edge que abriu."
                    )

                    print(
                        "O script ficará esperando a interface."
                    )

                    avisou_login = True

        except Exception:
            pass

        time.sleep(
            0.7
        )

    return (
        False,
        (
            "O Telegram Web não ficou pronto "
            "dentro do tempo esperado."
        ),
    )


# ============================================================
# BUSCA / ABRIR GRUPO OU CANAL
# ============================================================

def focar_busca(
    sock,
    identificador,
):
    """
    Telegram Web atual:
    a busca pode ser um INPUT sem aria-label e com placeholder vazio,
    usando a classe input-search-input.

    Prioriza esse campo específico e mantém fallbacks antigos.
    """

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
                && r.width > 20
                && r.height > 15
                && r.left < 800
                && r.top < 180
            );
        } catch (_) {
            return false;
        }
    };

    const todos = [
        ...document.querySelectorAll(
            'input, textarea, '
            + '[contenteditable="true"], '
            + '[role="textbox"]'
        )
    ]
    .filter(visivel);

    if (!todos.length) {
        return false;
    }

    const pontuar = (el) => {
        const r =
            el.getBoundingClientRect();

        const classe =
            (
                typeof el.className === "string"
                ? el.className
                : ""
            ).toLowerCase();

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

        const nome =
            (
                classe
                + " "
                + aria
                + " "
                + placeholder
            );

        let pontos = 0;

        if (
            classe.includes(
                "input-search-input"
            )
        ) {
            pontos += 100;
        }

        if (
            nome.includes("search")
            || nome.includes("pesquis")
            || nome.includes("procur")
        ) {
            pontos += 50;
        }

        if (
            el.tagName === "INPUT"
            && (
                el.getAttribute("type")
                || ""
            ).toLowerCase() === "text"
        ) {
            pontos += 20;
        }

        if (
            r.left < 450
            && r.top < 100
        ) {
            pontos += 15;
        }

        return pontos;
    };

    const candidatos =
        todos
        .map(el => ({
            el,
            pontos:
                pontuar(el),

            top:
                el.getBoundingClientRect().top,

            left:
                el.getBoundingClientRect().left
        }))
        .sort((a, b) =>
            b.pontos - a.pontos
            || a.top - b.top
            || a.left - b.left
        );

    const alvo =
        candidatos[0]?.el;

    if (!alvo) {
        return false;
    }

    alvo.focus();

    if (
        alvo.tagName === "INPUT"
        || alvo.tagName === "TEXTAREA"
    ) {
        const setter =
            Object.getOwnPropertyDescriptor(
                HTMLInputElement.prototype,
                "value"
            )?.set;

        try {
            if (setter) {
                setter.call(
                    alvo,
                    ""
                );
            } else {
                alvo.value = "";
            }
        } catch (_) {
            alvo.value = "";
        }

        alvo.dispatchEvent(
            new Event(
                "input",
                {
                    bubbles: true
                }
            )
        );

        alvo.dispatchEvent(
            new Event(
                "change",
                {
                    bubbles: true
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

        alvo.dispatchEvent(
            new Event(
                "input",
                {
                    bubbles: true
                }
            )
        );

    } catch (_) {
        alvo.textContent = "";
    }

    return true;
})()
""",
    )


def localizar_chat_visivel(
    sock,
    identificador,
    nome_chat,
):
    # Procura o texto exato mesmo quando ele está em um span pequeno,
    # mas só aceita como alvo final um item real de conversa.

    nome_js = repr(
        nome_chat
    )

    return avaliar(
        sock,
        identificador,
        fr"""
(() => {{
    const nome = {nome_js};

    const normalizar = (valor) =>
        (valor || "")
        .replace(/\s+/g, " ")
        .trim();

    const visivelTexto = (el) => {{
        try {{
            const r =
                el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 3
                && r.height > 3
                && r.left < 800
                && r.top > 60
            );
        }} catch (_) {{
            return false;
        }}
    }};

    const contemNomeExato = (el) => {{
        const title =
            normalizar(
                el.getAttribute?.("title")
            );

        const aria =
            normalizar(
                el.getAttribute?.("aria-label")
            );

        const texto =
            normalizar(
                el.textContent
            );

        return (
            title === nome
            || aria === nome
            || texto === nome
        );
    }};

    const ehItemReal = (el) => {{
        if (!el) {{
            return false;
        }}

        let r;

        try {{
            r =
                el.getBoundingClientRect();
        }} catch (_) {{
            return false;
        }}

        if (
            el.offsetParent === null
            || r.width < 180
            || r.height < 35
            || r.left >= 800
            || r.top <= 60
        ) {{
            return false;
        }}

        const tag =
            (el.tagName || "")
            .toLowerCase();

        const role =
            (el.getAttribute?.("role") || "")
            .toLowerCase();

        const classe =
            (
                typeof el.className === "string"
                ? el.className
                : ""
            )
            .toLowerCase();

        const href =
            el.getAttribute?.("href") || "";

        if (
            classe.includes(
                "search-super-nav-scrollable"
            )
        ) {{
            return false;
        }}

        return (
            (
                tag === "a"
                && href.startsWith("#")
            )
            || classe.includes(
                "chatlist-chat"
            )
            || classe.includes(
                "row-clickable"
            )
            || role === "row"
            || role === "listitem"
        );
    }};

    const elementos = [
        ...document.querySelectorAll(
            '[title], [aria-label], span, div, a'
        )
    ]
    .filter(
        el =>
            visivelTexto(el)
            && contemNomeExato(el)
    );

    const candidatos = [];

    for (const el of elementos) {{
        let atual = el;

        for (
            let i = 0;
            i < 14
            && atual;
            i++
        ) {{
            if (ehItemReal(atual)) {{
                const r =
                    atual.getBoundingClientRect();

                const classe =
                    typeof atual.className
                        === "string"
                    ? atual.className
                    : "";

                candidatos.push({{
                    x:
                        r.left
                        + Math.min(
                            r.width / 2,
                            250
                        ),

                    y:
                        r.top
                        + r.height / 2,

                    left:
                        r.left,

                    top:
                        r.top,

                    width:
                        r.width,

                    height:
                        r.height,

                    tag:
                        atual.tagName || "",

                    role:
                        atual.getAttribute?.(
                            "role"
                        ) || "",

                    classe:
                        classe.slice(
                            0,
                            180
                        ),

                    href:
                        atual.getAttribute?.(
                            "href"
                        ) || ""
                }});

                break;
            }}

            atual =
                atual.parentElement;
        }}
    }}

    const score = item => {{
        let total = 0;

        const classe =
            (
                item.classe || ""
            ).toLowerCase();

        if (
            (
                item.tag || ""
            ).toLowerCase()
            === "a"
            && (
                item.href || ""
            ).startsWith("#")
        ) {{
            total += 100;
        }}

        if (
            classe.includes(
                "chatlist-chat"
            )
        ) {{
            total += 80;
        }}

        if (
            classe.includes(
                "row-clickable"
            )
        ) {{
            total += 60;
        }}

        if (
            (
                item.role || ""
            ).toLowerCase()
            === "row"
        ) {{
            total += 30;
        }}

        return total;
    }};

    candidatos.sort(
        (a, b) =>
            score(b)
            - score(a)
            || a.top
            - b.top
    );

    return candidatos.length
        ? candidatos[0]
        : null;
}})()
""",
    )


def clicar_coordenadas(
    sock,
    base_id,
    alvo,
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


def verificar_chat_aberto(
    sock,
    identificador,
    nome_chat,
):
    """
    O Telegram Web atual nem sempre repete o nome exato do chat
    em um elemento simples do cabeçalho.

    Considera o chat aberto quando a coluna central está ativa
    e há estrutura real de conversa carregada.
    """

    nome_js = repr(
        nome_chat
    )

    return avaliar(
        sock,
        identificador,
        f"""
(() => {{
    const nome = {nome_js};

    const centro =
        document.querySelector(
            '#column-center'
        )
        || document.querySelector(
            '[class*="middle-column"]'
        )
        || document.querySelector(
            '[class*="MiddleColumn"]'
        );

    const mensagens =
        document.querySelectorAll(
            '#column-center .message, '
            + '#column-center [class*="message"], '
            + '#column-center [class*="Message"], '
            + '#column-center [data-message-id]'
        ).length;

    const bolhas =
        document.querySelectorAll(
            '#column-center [class*="bubble"], '
            + '#column-center [class*="Bubble"]'
        ).length;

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

    const nomeExato =
        [...document.querySelectorAll(
            '#column-center [title], '
            + '#column-center [aria-label], '
            + '#column-center span, '
            + '#column-center div'
        )]
        .filter(visivel)
        .some(el => {{
            const r =
                el.getBoundingClientRect();

            if (r.top > 260) {{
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
        }});

    const href =
        location.href || "";

    const hash =
        location.hash || "";

    const temRotaChat =
        hash.length > 1
        && hash !== "#";

    const aberto =
        !!centro
        && (
            mensagens > 0
            || bolhas > 0
            || nomeExato
        );

    return {{
        aberto:
            aberto,

        nomeExato:
            nomeExato,

        columnCenter:
            !!centro,

        mensagens:
            mensagens,

        bolhas:
            bolhas,

        href:
            href,

        hash:
            hash
    }};
}})()
""",
    )



def esperar_focar_busca(
    sock,
    timeout=15,
):
    """
    O Telegram pode considerar a interface pronta antes de montar
    o campo de busca. Tenta por alguns segundos antes de desistir.
    """

    limite = (
        time.monotonic()
        + timeout
    )

    identificador = 305

    while (
        time.monotonic()
        < limite
    ):
        try:
            focou = focar_busca(
                sock,
                identificador,
            )

            identificador += 1

            if focou:
                return True

        except Exception:
            identificador += 1

        time.sleep(
            0.5
        )

    return False


def clicar_resultado_chat_dom(
    sock,
    identificador,
    nome_chat,
):
    # Clica apenas em resultado real de conversa.
    # O texto do nome pode estar em um span pequeno.

    nome_js = repr(
        nome_chat
    )

    return avaliar(
        sock,
        identificador,
        fr"""
(() => {{
    const nome = {nome_js};

    const normalizar = (valor) =>
        (valor || "")
        .replace(/\s+/g, " ")
        .trim();

    const visivelTexto = (el) => {{
        try {{
            const r =
                el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 3
                && r.height > 3
                && r.left < 800
                && r.top > 60
            );
        }} catch (_) {{
            return false;
        }}
    }};

    const contemNomeExato = (el) => {{
        const title =
            normalizar(
                el.getAttribute?.("title")
            );

        const aria =
            normalizar(
                el.getAttribute?.("aria-label")
            );

        const texto =
            normalizar(
                el.textContent
            );

        return (
            title === nome
            || aria === nome
            || texto === nome
        );
    }};

    const ehItemReal = (el) => {{
        if (!el) {{
            return false;
        }}

        let r;

        try {{
            r =
                el.getBoundingClientRect();
        }} catch (_) {{
            return false;
        }}

        if (
            el.offsetParent === null
            || r.width < 180
            || r.height < 35
            || r.left >= 800
            || r.top <= 60
        ) {{
            return false;
        }}

        const tag =
            (el.tagName || "")
            .toLowerCase();

        const role =
            (el.getAttribute?.("role") || "")
            .toLowerCase();

        const classe =
            (
                typeof el.className === "string"
                ? el.className
                : ""
            )
            .toLowerCase();

        const href =
            el.getAttribute?.("href") || "";

        if (
            classe.includes(
                "search-super-nav-scrollable"
            )
        ) {{
            return false;
        }}

        return (
            (
                tag === "a"
                && href.startsWith("#")
            )
            || classe.includes(
                "chatlist-chat"
            )
            || classe.includes(
                "row-clickable"
            )
            || role === "row"
            || role === "listitem"
        );
    }};

    const matches = [
        ...document.querySelectorAll(
            '[title], [aria-label], span, div, a'
        )
    ]
    .filter(
        el =>
            visivelTexto(el)
            && contemNomeExato(el)
    );

    const candidatos = [];

    for (const match of matches) {{
        let atual = match;

        for (
            let i = 0;
            i < 14
            && atual;
            i++
        ) {{
            if (ehItemReal(atual)) {{
                candidatos.push(
                    atual
                );

                break;
            }}

            atual =
                atual.parentElement;
        }}
    }}

    const unicos = [
        ...new Set(
            candidatos
        )
    ];

    if (!unicos.length) {{
        return {{
            clicou:
                false,

            motivo:
                "resultado_real_nao_encontrado"
        }};
    }}

    const score = el => {{
        let total = 0;

        const tag =
            (el.tagName || "")
            .toLowerCase();

        const classe =
            (
                typeof el.className === "string"
                ? el.className
                : ""
            )
            .toLowerCase();

        const href =
            el.getAttribute?.("href") || "";

        if (
            tag === "a"
            && href.startsWith("#")
        ) {{
            total += 100;
        }}

        if (
            classe.includes(
                "chatlist-chat"
            )
        ) {{
            total += 80;
        }}

        if (
            classe.includes(
                "row-clickable"
            )
        ) {{
            total += 60;
        }}

        if (
            (
                el.getAttribute?.("role")
                || ""
            ).toLowerCase()
            === "row"
        ) {{
            total += 30;
        }}

        return total;
    }};

    unicos.sort(
        (a, b) =>
            score(b)
            - score(a)
    );

    const alvo =
        unicos[0];

    try {{
        alvo.scrollIntoView({{
            block:
                "center"
        }});
    }} catch (_) {{
    }}

    try {{
        alvo.click();
    }} catch (_) {{
        const evento =
            new MouseEvent(
                "click",
                {{
                    bubbles:
                        true,

                    cancelable:
                        true,

                    view:
                        window
                }}
            );

        alvo.dispatchEvent(
            evento
        );
    }}

    const r =
        alvo.getBoundingClientRect();

    return {{
        clicou:
            true,

        tag:
            alvo.tagName || "",

        role:
            alvo.getAttribute?.(
                "role"
            ) || "",

        classe:
            typeof alvo.className
                === "string"
            ? alvo.className.slice(
                0,
                180
            )
            : "",

        href:
            alvo.getAttribute?.(
                "href"
            ) || "",

        left:
            Math.round(
                r.left
            ),

        top:
            Math.round(
                r.top
            ),

        width:
            Math.round(
                r.width
            ),

        height:
            Math.round(
                r.height
            )
    }};
}})()
""",
    )


def esperar_chat_carregar(
    sock,
    nome_chat,
    timeout=15,
):
    limite = (
        time.monotonic()
        + timeout
    )

    identificador = 317
    ultimo_estado = None

    while (
        time.monotonic()
        < limite
    ):
        estado = verificar_chat_aberto(
            sock,
            identificador,
            nome_chat,
        )

        identificador += 1

        if isinstance(
            estado,
            dict,
        ):
            ultimo_estado = estado

            if estado.get(
                "aberto"
            ):
                return (
                    True,
                    estado,
                )

        time.sleep(
            0.4
        )

    return (
        False,
        ultimo_estado,
    )

def abrir_chat(
    sock,
    nome_chat,
):
    estado = verificar_chat_aberto(
        sock,
        300,
        nome_chat,
    )

    if (
        isinstance(
            estado,
            dict,
        )
        and estado.get(
            "aberto"
        )
        and estado.get(
            "nomeExato"
        )
    ):
        return (
            True,
            "Chat já estava aberto.",
        )

    focou = esperar_focar_busca(
        sock,
        timeout=15,
    )

    if not focou:
        return (
            False,
            (
                "O Telegram carregou, mas o campo de busca "
                "não apareceu em até 15 segundos."
            ),
        )

    cdp(
        sock,
        311,
        "Input.insertText",
        {
            "text":
                nome_chat
        },
        timeout=5,
    )

    time.sleep(
        1.8
    )

    # 1) Primeiro tenta clique direto no DOM do resultado exato.
    clique_dom = clicar_resultado_chat_dom(
        sock,
        312,
        nome_chat,
    )

    if (
        isinstance(
            clique_dom,
            dict,
        )
        and clique_dom.get(
            "clicou"
        )
    ):
        carregou, estado = esperar_chat_carregar(
            sock,
            nome_chat,
            timeout=12,
        )

        if carregou:
            return (
                True,
                (
                    "Grupo/canal localizado e aberto via DOM. "
                    f"Mensagens detectadas: "
                    f"{estado.get('mensagens', 0)}."
                ),
            )

    # 2) Fallback: usa a técnica antiga por coordenadas.
    alvo = localizar_chat_visivel(
        sock,
        340,
        nome_chat,
    )

    if not isinstance(
        alvo,
        dict,
    ):
        return (
            False,
            (
                "O grupo/canal apareceu na busca, mas não foi "
                "possível localizar uma área clicável."
            ),
        )

    if not clicar_coordenadas(
        sock,
        341,
        alvo,
    ):
        return (
            False,
            "Coordenadas do chat inválidas.",
        )

    carregou, estado = esperar_chat_carregar(
        sock,
        nome_chat,
        timeout=12,
    )

    if carregou:
        return (
            True,
            (
                "Grupo/canal localizado e aberto por coordenadas. "
                f"Mensagens detectadas: "
                f"{estado.get('mensagens', 0)}."
            ),
        )

    return (
        False,
        (
            "O resultado foi localizado e clicado, mas o Telegram "
            "não carregou a conversa. "
            f"Último estado: {estado}. "
            f"Detalhe do clique DOM: {clique_dom}"
        ),
    )



# ============================================================
# LEITURA DAS MENSAGENS
# ============================================================

def converter_timestamp_telegram(
    valor
):
    """
    Exemplo observado no Telegram Web:

    17 September 2026, 11:42:08
    Views: 1 302

    O fallback do elemento <time> expõe o mesmo instante em
    datetime, no formato ISO local:
    2026-09-17T11:42:08

    Retorna ISO local:
    2026-09-17T11:42:08
    """

    if not valor:
        return None

    primeira_linha = str(
        valor
    ).splitlines()[0].strip()

    # O seletor ``time[datetime]`` usado na extração pode não ter
    # o título textual .time-inner. Aceita somente o ISO local
    # completo que esse atributo expõe, evitando inferir formatos
    # genéricos ou datas ambíguas.
    if re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T"
        r"\d{2}:\d{2}:\d{2}",
        primeira_linha,
    ):
        try:
            return datetime.fromisoformat(
                primeira_linha
            ).isoformat(
                timespec="seconds"
            )
        except ValueError:
            return None

    match = re.match(
        r"^(\d{1,2})\s+"
        r"([A-Za-z]+)\s+"
        r"(\d{4}),\s+"
        r"(\d{1,2}):"
        r"(\d{2}):"
        r"(\d{2})$",
        primeira_linha,
    )

    if not match:
        return None

    meses = {
        "january": 1,
        "february": 2,
        "march": 3,
        "april": 4,
        "may": 5,
        "june": 6,
        "july": 7,
        "august": 8,
        "september": 9,
        "october": 10,
        "november": 11,
        "december": 12,
    }

    dia = int(
        match.group(1)
    )

    mes = meses.get(
        match.group(2).lower()
    )

    ano = int(
        match.group(3)
    )

    hora = int(
        match.group(4)
    )

    minuto = int(
        match.group(5)
    )

    segundo = int(
        match.group(6)
    )

    if not mes:
        return None

    try:
        return (
            f"{ano:04d}-"
            f"{mes:02d}-"
            f"{dia:02d}T"
            f"{hora:02d}:"
            f"{minuto:02d}:"
            f"{segundo:02d}"
        )

    except Exception:
        return None


def extrair_mensagens_visiveis(
    sock,
    identificador,
):
    """
    Extrai somente:
    - texto visível da mensagem;
    - data/hora pública exibida pelo próprio Telegram.

    Não consulta nomes, telefones, usernames,
    cookies, sessão ou tokens.
    """

    resultado = avaliar(
        sock,
        identificador,
        r"""
(() => {
    const principal =
        document.querySelector(
            'main, #column-center, '
            + '[class*="middle-column"], '
            + '[class*="MiddleColumn"]'
        )
        || document.body;

    const seletores = [
        '.message',
        '[class*="message"]',
        '[class*="Message"]',
        '[data-message-id]'
    ];

    const nos = [
        ...principal.querySelectorAll(
            seletores.join(',')
        )
    ];

    const limpar = (texto) =>
        String(texto || "")
        .replace(/\r/g, "")
        .trim();

    const extrairTexto = (no) => {
        const partes = [
            ...no.querySelectorAll(
                '.text-content, '
                + '[class*="text-content"], '
                + '[class*="message-text"], '
                + '[class*="MessageText"], '
                + '.translatable-message, '
                + '[dir="auto"]'
            )
        ];

        const textos = [];
        const locais = new Set();

        for (const parte of partes) {
            const texto =
                limpar(
                    parte.innerText
                    || parte.textContent
                    || ""
                );

            if (
                !texto
                || texto.length < 2
                || texto.length > 4000
                || locais.has(texto)
            ) {
                continue;
            }

            locais.add(texto);
            textos.push(texto);
        }

        return limpar(
            textos.join("\n")
        );
    };

    const extrairHorario = (no) => {
        const tempo =
            no.querySelector(
                '.time-inner[title], '
                + '[class*="time-inner"][title], '
                + 'time[datetime], '
                + '[data-timestamp], '
                + '[data-time]'
            );

        if (!tempo) {
            return "";
        }

        return limpar(
            tempo.getAttribute("title")
            || tempo.getAttribute("datetime")
            || tempo.getAttribute("data-timestamp")
            || tempo.getAttribute("data-time")
            || ""
        );
    };

    const saida = [];
    const vistos = new Set();
    const textosComHorario = new Set();

    // Primeiro prioriza containers que carregam horário próprio.
    for (const no of nos) {
        const horario =
            extrairHorario(no);

        if (!horario) {
            continue;
        }

        const mensagem =
            extrairTexto(no);

        if (
            !mensagem
            || mensagem.length < 3
        ) {
            continue;
        }

        const chave =
            mensagem
            + "\n@@TIME@@"
            + horario;

        if (vistos.has(chave)) {
            continue;
        }

        vistos.add(chave);
        textosComHorario.add(mensagem);

        saida.push({
            texto:
                mensagem,

            timestamp_bruto:
                horario
        });
    }

    // Fallback para mensagens cujo container não expôs horário.
    for (const no of nos) {
        const mensagem =
            extrairTexto(no);

        if (
            !mensagem
            || mensagem.length < 3
            || textosComHorario.has(mensagem)
        ) {
            continue;
        }

        const chave =
            mensagem
            + "\n@@NO_TIME@@";

        if (vistos.has(chave)) {
            continue;
        }

        vistos.add(chave);

        saida.push({
            texto:
                mensagem,

            timestamp_bruto:
                ""
        });
    }

    return saida;
})()
""",
    )

    if not isinstance(
        resultado,
        list,
    ):
        return []

    registros = []

    for item in resultado:
        if not isinstance(
            item,
            dict,
        ):
            continue

        mensagem = str(
            item.get(
                "texto"
            )
            or ""
        ).strip()

        if not mensagem:
            continue

        timestamp = converter_timestamp_telegram(
            item.get(
                "timestamp_bruto"
            )
        )

        registros.append(
            {
                "texto":
                    mensagem,

                "timestamp":
                    timestamp,

                "plataforma":
                    "telegram",
            }
        )

    return registros


def chave_registro_mensagem(
    registro
):
    if isinstance(
        registro,
        dict,
    ):
        return (
            str(
                registro.get(
                    "texto"
                )
                or ""
            ).strip(),

            str(
                registro.get(
                    "timestamp"
                )
                or ""
            ).strip(),
        )

    return (
        str(
            registro
            or ""
        ).strip(),
        "",
    )


def subir_chat(
    sock,
    identificador,
):
    return avaliar(
        sock,
        identificador,
        r"""
(() => {
    const principal =
        document.querySelector(
            'main, #column-center, '
            + '[class*="middle-column"], '
            + '[class*="MiddleColumn"]'
        )
        || document.body;

    const candidatos = [
        ...principal.querySelectorAll('div')
    ]
    .filter(el => {
        try {
            const r =
                el.getBoundingClientRect();

            return (
                el.scrollHeight
                > el.clientHeight + 100
                && el.clientHeight > 150
                && r.width > 300
            );
        } catch (_) {
            return false;
        }
    })
    .sort((a, b) =>
        b.scrollHeight
        - a.scrollHeight
    );

    if (!candidatos.length) {
        return false;
    }

    const alvo =
        candidatos[0];

    const antes =
        alvo.scrollTop;

    alvo.scrollTop =
        Math.max(
            0,
            alvo.scrollTop
            - alvo.clientHeight * 1.8
        );

    alvo.dispatchEvent(
        new Event(
            'scroll',
            {
                bubbles: true
            }
        )
    );

    return (
        alvo.scrollTop !== antes
        || alvo.scrollTop === 0
    );
})()
""",
    )


def coletar_amostra_chat(
    sock
):
    mensagens = []
    vistos = set()

    # O Telegram pode atualizar a URL antes de montar o texto
    # das mensagens. Aguarda um primeiro lote real.
    limite_primeiro_lote = (
        time.monotonic()
        + 12
    )

    primeiro_lote = []

    identificador_inicial = 480

    while (
        time.monotonic()
        < limite_primeiro_lote
    ):
        primeiro_lote = extrair_mensagens_visiveis(
            sock,
            identificador_inicial,
        )

        identificador_inicial += 1

        if primeiro_lote:
            break

        time.sleep(
            0.5
        )

    for mensagem in primeiro_lote:
        chave = chave_registro_mensagem(
            mensagem
        )

        if chave in vistos:
            continue

        vistos.add(
            chave
        )

        mensagens.append(
            mensagem
        )

    for rodada in range(
        MAX_RODADAS_SCROLL
        + 1
    ):
        lote = extrair_mensagens_visiveis(
            sock,
            500 + (
                rodada
                * 10
            ),
        )

        for mensagem in lote:
            chave = chave_registro_mensagem(
                mensagem
            )

            if chave in vistos:
                continue

            vistos.add(
                chave
            )

            mensagens.append(
                mensagem
            )

        if (
            rodada
            >= MAX_RODADAS_SCROLL
        ):
            break

        moveu = subir_chat(
            sock,
            505 + (
                rodada
                * 10
            ),
        )

        if not moveu:
            break

        time.sleep(
            TEMPO_ENTRE_SCROLLS
        )

    print(
        "📥 Mensagens de texto lidas em memória:",
        len(
            mensagens
        ),
    )

    com_horario = sum(
        1
        for item in mensagens
        if isinstance(
            item,
            dict,
        )
        and item.get(
            "timestamp"
        )
    )

    print(
        "🕒 Mensagens com data/hora capturada:",
        com_horario,
    )

    return mensagens


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    print(
        "\nTELEGRAM - COPY INTELLIGENCE\n"
    )

    print(
        "🔒 MODO SOMENTE LEITURA."
    )

    print(
        "🔒 Não existe rotina de envio neste arquivo."
    )

    print(
        "🔒 Não salva nomes, telefones, usernames "
        "nem mensagens completas."
    )

    grupos = carregar_grupos_analise()

    if not grupos:
        print(
            "\n❌ Nenhum grupo/canal foi informado."
        )

        return

    print(
        "\nGrupos/canais autorizados para análise:",
        len(
            grupos
        ),
    )

    processo, sock, porta, erro = (
        abrir_telegram()
    )

    if erro:
        print(
            "\n❌ Não foi possível abrir "
            "o Telegram Web."
        )

        print(
            "Motivo:",
            erro,
        )

        return

    todas_mensagens = []

    try:
        pronto, motivo = esperar_interface(
            sock
        )

        if not pronto:
            print(
                "\n❌ Telegram não está pronto."
            )

            print(
                "Motivo:",
                motivo,
            )

            return

        for indice, grupo in enumerate(
            grupos,
            start=1,
        ):
            print(
                "\n================================"
            )

            print(
                f"📚 CHAT {indice}/{len(grupos)}"
            )

            print(
                "Nome:",
                grupo,
            )

            print(
                "================================"
            )

            abriu, motivo = abrir_chat(
                sock,
                grupo,
            )

            if not abriu:
                print(
                    "⚠️ Chat ignorado."
                )

                print(
                    "Motivo:",
                    motivo,
                )

                continue

            print(
                "✅ Grupo/canal aberto."
            )

            mensagens = coletar_amostra_chat(
                sock
            )

            todas_mensagens.extend(
                mensagens
            )

            mensagens.clear()

        if not todas_mensagens:
            print(
                "\nℹ️ Nenhuma mensagem de texto "
                "foi coletada."
            )

            return

        resumo = gerar_resumo_agregado(
            todas_mensagens
        )

        combinado = salvar_resumo_agregado(
            resumo,
            fonte="telegram",
        )

        todas_mensagens.clear()

        print(
            "\n================================"
        )

        print(
            "📊 RESUMO TELEGRAM"
        )

        print(
            "================================"
        )

        titulos = resumo.get(
            "titulos",
            {},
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

        cupons = resumo.get(
            "cupons",
            {},
        )

        marketplaces = resumo.get(
            "marketplaces",
            {},
        )

        print(
            "Promoções analisadas:",
            resumo.get(
                "quantidade_promocoes",
                0,
            ),
        )

        print(
            "Média de palavras nos títulos:",
            titulos.get(
                "media_palavras",
                0,
            ),
        )

        print(
            "Média de emojis nos títulos:",
            titulos.get(
                "media_emojis",
                0,
            ),
        )

        print(
            "Tipos de gancho:",
            titulos.get(
                "ganchos",
                {},
            ),
        )

        print(
            "Marketplaces:",
            marketplaces,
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

        horarios = resumo.get(
            "horarios",
            {},
        )

        print(
            "Mensagens com horário analisado:",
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
            "Distribuição por dia da semana:",
            horarios.get(
                "por_dia_semana",
                {},
            ),
        )

        print(
            "\n🏆 Produtos mais repetidos:"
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

        fontes = combinado.get(
            "fontes",
            {},
        )

        if isinstance(
            fontes,
            dict,
        ):
            fontes = list(
                fontes.keys()
            )

        print(
            "\nFontes no resumo combinado:",
            fontes,
        )

        print(
            "\n✅ Estatísticas do Telegram salvas."
        )

        print(
            "✅ Resumo combinado atualizado."
        )

        print(
            "✅ Mensagens completas não foram salvas."
        )

        print(
            "✅ Nenhuma mensagem foi enviada."
        )

    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

        # Mantém a janela aberta para inspeção visual.
        _ = processo
        _ = porta


if __name__ == "__main__":
    executar()

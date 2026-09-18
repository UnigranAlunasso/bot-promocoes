import time

from analisar_grupos_telegram import (
    abrir_telegram,
    esperar_interface,
    avaliar,
    cdp,
)


def esperar_busca(sock, timeout=15):
    limite = time.monotonic() + timeout
    identificador = 1200

    while time.monotonic() < limite:
        estado = avaliar(
            sock,
            identificador,
            r"""
(() => {
    const el =
        document.querySelector(
            'input.input-search-input'
        )
        || document.querySelector(
            '.input-search-input'
        );

    if (!el) {
        return {
            achou: false
        };
    }

    const r =
        el.getBoundingClientRect();

    return {
        achou:
            el.offsetParent !== null
            && r.width > 20
            && r.height > 15,

        tag:
            el.tagName,

        classe:
            typeof el.className === "string"
            ? el.className
            : "",

        left:
            Math.round(r.left),

        top:
            Math.round(r.top),

        width:
            Math.round(r.width),

        height:
            Math.round(r.height)
    };
})()
""",
        )

        identificador += 1

        if (
            isinstance(estado, dict)
            and estado.get("achou")
        ):
            return estado

        time.sleep(0.5)

    return None


def limpar_e_focar_busca(sock):
    return avaliar(
        sock,
        1300,
        r"""
(() => {
    const alvo =
        document.querySelector(
            'input.input-search-input'
        )
        || document.querySelector(
            '.input-search-input'
        );

    if (!alvo) {
        return false;
    }

    alvo.focus();

    try {
        const setter =
            Object.getOwnPropertyDescriptor(
                HTMLInputElement.prototype,
                "value"
            )?.set;

        if (setter) {
            setter.call(alvo, "");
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
})()
""",
    )


def localizar_resultado(sock, nome_chat):
    nome_js = repr(nome_chat)

    return avaliar(
        sock,
        1310,
        f"""
(() => {{
    const nome = {nome_js};

    const visivel = (el) => {{
        try {{
            const r = el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 3
                && r.height > 3
            );
        }} catch (_) {{
            return false;
        }}
    }};

    const matches =
        [...document.querySelectorAll(
            '[title], [aria-label], span, div'
        )]
        .filter(el => {{
            if (!visivel(el)) {{
                return false;
            }}

            const r =
                el.getBoundingClientRect();

            if (
                r.left > 800
                || r.top < 60
            ) {{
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

    if (!matches.length) {{
        return {{
            achou: false
        }};
    }}

    let alvo = matches[0];

    for (
        let i = 0;
        i < 8
        && alvo
        && alvo.parentElement;
        i++
    ) {{
        const r =
            alvo.getBoundingClientRect();

        const role =
            alvo.getAttribute?.("role") || "";

        if (
            (
                role === "row"
                || role === "listitem"
                || role === "button"
            )
            && r.width > 120
            && r.height > 30
        ) {{
            break;
        }}

        if (
            r.width > 180
            && r.height > 35
            && r.left < 800
        ) {{
            break;
        }}

        alvo =
            alvo.parentElement;
    }}

    const r =
        alvo.getBoundingClientRect();

    return {{
        achou: true,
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
            Math.round(r.left),

        top:
            Math.round(r.top),

        width:
            Math.round(r.width),

        height:
            Math.round(r.height)
    }};
}})()
""",
    )


def clicar(sock, alvo):
    x = alvo.get("x")
    y = alvo.get("y")

    if not isinstance(x, (int, float)):
        return False

    if not isinstance(y, (int, float)):
        return False

    for i, tipo in enumerate(
        [
            "mouseMoved",
            "mousePressed",
            "mouseReleased",
        ]
    ):
        params = {
            "type": tipo,
            "x": x,
            "y": y,
        }

        if tipo != "mouseMoved":
            params.update(
                {
                    "button": "left",
                    "clickCount": 1,
                }
            )

        cdp(
            sock,
            1320 + i,
            "Input.dispatchMouseEvent",
            params,
            timeout=5,
        )

    return True


def diagnosticar_abertura(sock, nome_chat):
    nome_js = repr(nome_chat)

    return avaliar(
        sock,
        1400,
        f"""
(() => {{
    const nome = {nome_js};

    const visivel = (el) => {{
        try {{
            const r = el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 2
                && r.height > 2
            );
        }} catch (_) {{
            return false;
        }}
    }};

    const todos =
        [...document.querySelectorAll(
            '[title], [aria-label], span, div, header'
        )]
        .filter(visivel);

    const matches =
        todos.filter(el => {{
            const r =
                el.getBoundingClientRect();

            if (
                r.left < 280
                || r.top > 260
            ) {{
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

    const classesMatch =
        matches.slice(0, 10).map(el => {{
            const r =
                el.getBoundingClientRect();

            return {{
                tag:
                    el.tagName,

                classe:
                    typeof el.className === "string"
                    ? el.className.slice(0, 180)
                    : "",

                left:
                    Math.round(r.left),

                top:
                    Math.round(r.top),

                width:
                    Math.round(r.width),

                height:
                    Math.round(r.height),

                titleMatch:
                    (el.getAttribute("title") || "").trim()
                    === nome,

                ariaMatch:
                    (el.getAttribute("aria-label") || "").trim()
                    === nome,

                textMatch:
                    (el.textContent || "").trim()
                    === nome
            }};
        }});

    const contagens = {{
        columnCenter:
            !!document.querySelector(
                '#column-center'
            ),

        main:
            !!document.querySelector(
                'main'
            ),

        messages:
            document.querySelectorAll(
                '.message, [class*="message"], '
                + '[class*="Message"], [data-message-id]'
            ).length,

        bubbles:
            document.querySelectorAll(
                '[class*="bubble"], [class*="Bubble"]'
            ).length,

        search:
            document.querySelectorAll(
                '.input-search-input'
            ).length
    }};

    return {{
        url:
            location.href,

        nomeNoCabecalho:
            matches.length > 0,

        quantidadeMatches:
            matches.length,

        contagens,
        classesMatch
    }};
}})()
""",
    )


def executar():
    print(
        "\nDIAGNÓSTICO TELEGRAM - FLUXO COMPLETO\n"
    )

    print(
        "🔒 Não imprime mensagens, telefones, usernames "
        "nem nomes de outros chats.\n"
    )

    nome_chat = input(
        "Nome EXATO do grupo/canal para testar: "
    ).strip()

    if not nome_chat:
        print("❌ Nome vazio.")
        return

    processo, sock, porta, erro = abrir_telegram()

    if erro:
        print(
            "❌ Não foi possível abrir o Telegram."
        )
        print("Motivo:", erro)
        return

    try:
        pronto, motivo = esperar_interface(sock)

        if not pronto:
            print("❌ Telegram não ficou pronto.")
            print("Motivo:", motivo)
            return

        busca = esperar_busca(sock)

        if not busca:
            print(
                "❌ O campo .input-search-input "
                "não apareceu em até 15 segundos."
            )
            return

        print(
            "✅ Busca localizada:",
            busca,
        )

        if not limpar_e_focar_busca(sock):
            print(
                "❌ Não foi possível focar a busca."
            )
            return

        cdp(
            sock,
            1301,
            "Input.insertText",
            {
                "text":
                    nome_chat
            },
            timeout=5,
        )

        time.sleep(2.0)

        alvo = localizar_resultado(
            sock,
            nome_chat,
        )

        print(
            "Resultado da pesquisa:",
            alvo,
        )

        if not (
            isinstance(alvo, dict)
            and alvo.get("achou")
        ):
            print(
                "❌ O chat não apareceu "
                "como resultado exato."
            )
            return

        if not clicar(sock, alvo):
            print(
                "❌ Não foi possível clicar "
                "no resultado."
            )
            return

        print("✅ Clique realizado.")

        time.sleep(2.5)

        estrutura = diagnosticar_abertura(
            sock,
            nome_chat,
        )

        print(
            "\nESTADO APÓS O CLIQUE:\n"
        )

        print(estrutura)

    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

        _ = processo
        _ = porta


if __name__ == "__main__":
    executar()

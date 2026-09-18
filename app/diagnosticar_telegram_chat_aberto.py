import time

from analisar_grupos_telegram import (
    abrir_telegram,
    esperar_interface,
    focar_busca,
    localizar_chat_visivel,
    clicar_coordenadas,
    avaliar,
    cdp,
)


def executar():
    print(
        "\nDIAGNÓSTICO TELEGRAM - CHAT ABERTO\n"
    )

    print(
        "🔎 Diagnóstico estrutural da área central."
    )

    print(
        "🔒 Não imprime mensagens, usernames, telefones "
        "nem nomes de outros chats.\n"
    )

    nome_chat = input(
        "Nome EXATO do grupo/canal para testar: "
    ).strip()

    if not nome_chat:
        print(
            "❌ Nome vazio."
        )

        return

    processo, sock, porta, erro = abrir_telegram()

    if erro:
        print(
            "❌ Não foi possível abrir o Telegram."
        )

        print(
            "Motivo:",
            erro,
        )

        return

    try:
        pronto, motivo = esperar_interface(
            sock
        )

        if not pronto:
            print(
                "❌ Telegram não ficou pronto."
            )

            print(
                "Motivo:",
                motivo,
            )

            return

        if not focar_busca(
            sock,
            1000,
        ):
            print(
                "❌ Busca não localizada."
            )

            return

        cdp(
            sock,
            1001,
            "Input.insertText",
            {
                "text":
                    nome_chat
            },
            timeout=5,
        )

        time.sleep(
            1.5
        )

        alvo = localizar_chat_visivel(
            sock,
            1002,
            nome_chat,
        )

        if not isinstance(
            alvo,
            dict,
        ):
            print(
                "❌ Resultado do chat não localizado."
            )

            return

        print(
            "✅ Resultado localizado."
        )

        if not clicar_coordenadas(
            sock,
            1003,
            alvo,
        ):
            print(
                "❌ Não foi possível clicar no resultado."
            )

            return

        print(
            "✅ Clique realizado."
        )

        time.sleep(
            2.0
        )

        nome_js = repr(
            nome_chat
        )

        resultado = avaliar(
            sock,
            1010,
            f"""
(() => {{
    const nome = {nome_js};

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

    const centros = [
        document.querySelector('#column-center'),
        document.querySelector('main'),
        document.querySelector('[class*="middle-column"]'),
        document.querySelector('[class*="MiddleColumn"]')
    ].filter(Boolean);

    const principal =
        centros[0]
        || document.body;

    const candidatos =
        [...principal.querySelectorAll(
            '[title], [aria-label], span, div, header'
        )]
        .filter(visivel)
        .map(el => {{
            const r =
                el.getBoundingClientRect();

            if (
                r.left < 250
                || r.top > 260
            ) {{
                return null;
            }}

            const title =
                (el.getAttribute("title") || "").trim();

            const aria =
                (el.getAttribute("aria-label") || "").trim();

            const texto =
                (el.textContent || "").trim();

            const classe =
                typeof el.className === "string"
                ? el.className
                : "";

            return {{
                tag:
                    el.tagName,

                role:
                    el.getAttribute("role")
                    || "",

                classe:
                    classe.slice(0, 180),

                titleMatch:
                    title === nome,

                ariaMatch:
                    aria === nome,

                textMatch:
                    texto === nome,

                textLen:
                    texto.length,

                left:
                    Math.round(r.left),

                top:
                    Math.round(r.top),

                width:
                    Math.round(r.width),

                height:
                    Math.round(r.height)
            }};
        }})
        .filter(Boolean)
        .sort((a, b) =>
            a.top - b.top
            || a.left - b.left
        )
        .slice(
            0,
            60
        );

    const contagens = {{
        columnCenter:
            !!document.querySelector(
                '#column-center'
            ),

        main:
            !!document.querySelector(
                'main'
            ),

        middleColumn:
            !!document.querySelector(
                '[class*="middle-column"], [class*="MiddleColumn"]'
            ),

        message:
            document.querySelectorAll(
                '.message, [class*="message"], '
                + '[class*="Message"], [data-message-id]'
            ).length,

        bubbles:
            document.querySelectorAll(
                '[class*="bubble"], [class*="Bubble"]'
            ).length,

        inputSearch:
            document.querySelectorAll(
                '.input-search-input'
            ).length
    }};

    const encontrouNome =
        candidatos.some(
            x =>
                x.titleMatch
                || x.ariaMatch
                || x.textMatch
        );

    return {{
        encontrouNome,
        contagens,
        candidatos
    }};
}})()
""",
        )

        print(
            "\nESTRUTURA DA ÁREA CENTRAL:\n"
        )

        if not isinstance(
            resultado,
            dict,
        ):
            print(
                "❌ Não consegui obter diagnóstico."
            )

            return

        print(
            "Nome exato detectado no cabeçalho:",
            resultado.get(
                "encontrouNome"
            ),
        )

        print(
            "Contagens:",
            resultado.get(
                "contagens"
            ),
        )

        print(
            "\nElementos estruturais:"
        )

        for item in (
            resultado.get(
                "candidatos"
            )
            or []
        ):
            print(
                item
            )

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

import time

from enviar_wpp import (
    abrir_whatsapp,
    esperar_interface,
    avaliar,
)

from analisar_grupos_wpp import (
    esperar_busca,
    preencher_busca,
)


def diagnosticar_resultado(
    sock,
    nome,
):
    import json

    nome_js = json.dumps(
        str(nome),
        ensure_ascii=False,
    )

    return avaliar(
        sock,
        950,
        f"""
(() => {{
    const nome = {nome_js};

    const campo =
        document.querySelector(
            'input[aria-label="Pesquisar ou começar uma nova conversa"]'
        )
        || document.querySelector(
            'input[placeholder="Pesquisar ou começar uma nova conversa"]'
        )
        || document.querySelector(
            'input[role="textbox"][data-tab="3"]'
        );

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

    const exatos = [];
    const contem = [];

    for (const el of document.querySelectorAll(
        '[title], span, div'
    )) {{
        if (!visivel(el)) {{
            continue;
        }}

        const r =
            el.getBoundingClientRect();

        if (
            r.left > 700
            || r.top < 90
        ) {{
            continue;
        }}

        const title =
            (
                el.getAttribute("title")
                || ""
            ).trim();

        const texto =
            (
                el.textContent
                || ""
            ).trim();

        const item = {{
            tag:
                el.tagName || "",

            role:
                el.getAttribute("role") || "",

            title:
                title === nome
                ? nome
                : "",

            textoExato:
                texto === nome,

            contemNome:
                (
                    texto.includes(nome)
                    || title.includes(nome)
                ),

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
        }};

        if (
            title === nome
            || texto === nome
        ) {{
            exatos.push(item);
        }}
        else if (
            texto.includes(nome)
            || title.includes(nome)
        ) {{
            contem.push(item);
        }}
    }}

    const rowsVisiveis =
        [...document.querySelectorAll(
            '[role="row"], '
            + '[role="listitem"], '
            + '[data-testid*="cell"], '
            + '[data-testid*="chat"]'
        )]
        .filter(visivel)
        .filter(el => {{
            const r =
                el.getBoundingClientRect();

            return (
                r.left < 700
                && r.top > 90
            );
        }})
        .length;

    return {{
        valorBusca:
            campo
            ? campo.value
            : null,

        campoExiste:
            !!campo,

        exatos:
            exatos.slice(
                0,
                20
            ),

        contem:
            contem.slice(
                0,
                20
            ),

        rowsVisiveis
    }};
}})()
""",
    )


def executar():
    print(
        "\nDIAGNÓSTICO WHATSAPP - RESULTADO DA BUSCA\n"
    )

    print(
        "🔒 Não imprime outros contatos, números ou mensagens."
    )

    nome = input(
        "\nNome EXATO do grupo: "
    ).strip()

    if not nome:
        print(
            "❌ Nome não informado."
        )

        return

    processo, sock, porta, erro = abrir_whatsapp()

    if erro:
        print(
            "❌ Não foi possível abrir o WhatsApp:",
            erro,
        )

        return

    try:
        pronto, motivo = esperar_interface(
            sock
        )

        if not pronto:
            print(
                "❌ WhatsApp não ficou pronto:",
                motivo,
            )

            return

        if not esperar_busca(
            sock,
            timeout=15,
        ):
            print(
                "❌ Campo de busca não apareceu."
            )

            return

        if not preencher_busca(
            sock,
            nome,
            940,
        ):
            print(
                "❌ Não consegui preencher a busca."
            )

            return

        time.sleep(
            2.5
        )

        resultado = diagnosticar_resultado(
            sock,
            nome,
        )

        print(
            "\nESTADO DA BUSCA:"
        )

        print(
            resultado
        )

    finally:
        try:
            sock.close()
        except Exception:
            pass


if __name__ == "__main__":
    executar()

import time

from enviar_wpp import (
    abrir_whatsapp,
    esperar_interface,
    avaliar,
)

from analisar_grupos_wpp import (
    esperar_busca,
    preencher_busca,
    clicar_resultado_exato,
)


def diagnosticar_estado_chat(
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
        980,
        f"""
(() => {{
    const nome = {nome_js};

    const normalizar = (valor) =>
        String(valor || "")
        .replace(/[\\u200B-\\u200D\\uFEFF]/g, "")
        .replace(/\\s+/g, " ")
        .trim()
        .toLowerCase();

    const alvo = normalizar(nome);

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

    const header = document.querySelector('header');

    const headerContemNome =
        !!header
        && normalizar(
            header.innerText
            || header.textContent
            || ""
        ).includes(alvo);

    const elementosHeaderComNome = [
        ...document.querySelectorAll(
            'header [title], header span, header div'
        )
    ]
    .filter(visivel)
    .filter(el => {{
        const title = normalizar(
            el.getAttribute?.("title") || ""
        );

        const texto = normalizar(
            el.innerText
            || el.textContent
            || ""
        );

        return (
            title.includes(alvo)
            || texto.includes(alvo)
        );
    }})
    .slice(0, 10)
    .map(el => {{
        const r = el.getBoundingClientRect();

        return {{
            tag: el.tagName || "",
            role: el.getAttribute?.("role") || "",
            titleExato:
                normalizar(
                    el.getAttribute?.("title") || ""
                ) === alvo,
            textoExato:
                normalizar(
                    el.innerText
                    || el.textContent
                    || ""
                ) === alvo,
            left: Math.round(r.left),
            top: Math.round(r.top),
            width: Math.round(r.width),
            height: Math.round(r.height)
        }};
    }});

    const seletoresMensagem = {{
        dataId:
            document.querySelectorAll(
                '[data-id]'
            ).length,

        msgContainer:
            document.querySelectorAll(
                '[data-testid="msg-container"]'
            ).length,

        messageIn:
            document.querySelectorAll(
                '.message-in'
            ).length,

        messageOut:
            document.querySelectorAll(
                '.message-out'
            ).length,

        prePlain:
            document.querySelectorAll(
                '[data-pre-plain-text]'
            ).length
    }};

    const composer = [
        ...document.querySelectorAll(
            '[contenteditable="true"], [role="textbox"]'
        )
    ]
    .filter(visivel)
    .filter(el => {{
        const r = el.getBoundingClientRect();

        return (
            r.left > 400
            && r.top > 500
        );
    }})
    .slice(0, 10)
    .map(el => {{
        const r = el.getBoundingClientRect();

        return {{
            tag: el.tagName || "",
            role: el.getAttribute?.("role") || "",
            contenteditable:
                el.getAttribute?.("contenteditable") || "",
            aria:
                el.getAttribute?.("aria-label") || "",
            dataTab:
                el.getAttribute?.("data-tab") || "",
            left: Math.round(r.left),
            top: Math.round(r.top),
            width: Math.round(r.width),
            height: Math.round(r.height)
        }};
    }});

    const paineis = [
        ...document.querySelectorAll(
            'main, [role="application"], [role="region"]'
        )
    ]
    .filter(visivel)
    .slice(0, 15)
    .map(el => {{
        const r = el.getBoundingClientRect();

        return {{
            tag: el.tagName || "",
            role: el.getAttribute?.("role") || "",
            aria: el.getAttribute?.("aria-label") || "",
            left: Math.round(r.left),
            top: Math.round(r.top),
            width: Math.round(r.width),
            height: Math.round(r.height)
        }};
    }});

    return {{
        href:
            location.href,

        headerExiste:
            !!header,

        headerContemNome,

        elementosHeaderComNome,

        seletoresMensagem,

        composer,

        paineis
    }};
}})()
""",
    )


def executar():
    print(
        "\nDIAGNÓSTICO WHATSAPP - CHAT ABERTO\n"
    )

    print(
        "🔒 Somente estrutura da interface."
    )

    print(
        "🔒 Não imprime mensagens, contatos ou números."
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
            960,
        ):
            print(
                "❌ Não consegui preencher a busca."
            )
            return

        time.sleep(
            2.0
        )

        clique = clicar_resultado_exato(
            sock,
            nome,
            961,
        )

        print(
            "\nResultado do clique:",
            clique,
        )

        time.sleep(
            3.0
        )

        estado = diagnosticar_estado_chat(
            sock,
            nome,
        )

        print(
            "\nESTADO APÓS O CLIQUE:"
        )

        print(
            estado
        )

    finally:
        try:
            sock.close()
        except Exception:
            pass


if __name__ == "__main__":
    executar()

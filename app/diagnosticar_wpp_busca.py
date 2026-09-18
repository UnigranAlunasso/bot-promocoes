import time

from enviar_wpp import (
    abrir_whatsapp,
    esperar_interface,
    avaliar,
)


def diagnosticar_busca(
    sock
):
    """
    Inspeciona apenas a estrutura visível do campo de busca
    do WhatsApp Web.

    Não lê nomes de contatos, números, mensagens,
    cookies, sessão ou tokens.
    """

    return avaliar(
        sock,
        900,
        r"""
(() => {
    const visivel = (el) => {
        try {
            const r =
                el.getBoundingClientRect();

            return (
                el.offsetParent !== null
                && r.width > 3
                && r.height > 3
            );
        } catch (_) {
            return false;
        }
    };

    const candidatos = [
        ...document.querySelectorAll(
            'input, '
            + '[contenteditable="true"], '
            + '[role="textbox"], '
            + '[aria-label], '
            + '[data-tab]'
        )
    ];

    const saida = [];
    const vistos = new Set();

    for (const el of candidatos) {
        if (!visivel(el)) {
            continue;
        }

        const r =
            el.getBoundingClientRect();

        // Foca apenas na área superior/esquerda onde fica
        // a pesquisa da lista de conversas.
        if (
            r.top > 180
            || r.left > 650
        ) {
            continue;
        }

        const item = {
            tag:
                el.tagName || "",

            role:
                el.getAttribute("role") || "",

            type:
                el.getAttribute("type") || "",

            aria:
                el.getAttribute("aria-label") || "",

            placeholder:
                el.getAttribute("placeholder") || "",

            contenteditable:
                el.getAttribute("contenteditable") || "",

            dataTab:
                el.getAttribute("data-tab") || "",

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
        };

        const chave =
            JSON.stringify(item);

        if (vistos.has(chave)) {
            continue;
        }

        vistos.add(chave);
        saida.push(item);
    }

    return saida.slice(0, 50);
})()
""",
    )


def executar():
    print(
        "\nDIAGNÓSTICO WHATSAPP - BUSCA\n"
    )

    print(
        "🔒 Somente estrutura da interface."
    )

    print(
        "🔒 Não imprime contatos, números ou mensagens."
    )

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

        time.sleep(
            1.5
        )

        resultado = diagnosticar_busca(
            sock
        )

        print(
            "\nElementos visíveis encontrados:",
            len(resultado)
            if isinstance(
                resultado,
                list,
            )
            else 0,
        )

        if isinstance(
            resultado,
            list,
        ):
            for item in resultado:
                print(
                    item
                )

    finally:
        try:
            sock.close()
        except Exception:
            pass


if __name__ == "__main__":
    executar()

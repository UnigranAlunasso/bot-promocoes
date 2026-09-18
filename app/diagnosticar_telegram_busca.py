from analisar_grupos_telegram import (
    abrir_telegram,
    esperar_interface,
    avaliar,
)


def executar():
    print(
        "\nDIAGNÓSTICO TELEGRAM - BUSCA\n"
    )

    print(
        "🔎 Apenas estrutura visual da interface será inspecionada."
    )

    print(
        "🔒 Não imprime nomes de chats, mensagens, telefones ou usernames.\n"
    )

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

        resultado = avaliar(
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
                && r.width > 5
                && r.height > 5
                && r.left < 900
                && r.top < 350
            );
        } catch (_) {
            return false;
        }
    };

    const elementos = [
        ...document.querySelectorAll(
            'input, textarea, '
            + '[contenteditable="true"], '
            + '[role="textbox"], '
            + 'button, [role="button"], '
            + '[aria-label], [placeholder]'
        )
    ]
    .filter(visivel)
    .map((el, indice) => {
        const r =
            el.getBoundingClientRect();

        const classe =
            typeof el.className === "string"
            ? el.className
            : "";

        return {
            indice,
            tag:
                el.tagName,

            role:
                el.getAttribute("role")
                || "",

            type:
                el.getAttribute("type")
                || "",

            aria:
                el.getAttribute("aria-label")
                || "",

            placeholder:
                el.getAttribute("placeholder")
                || "",

            contenteditable:
                el.getAttribute("contenteditable")
                || "",

            classe:
                classe.slice(0, 180),

            left:
                Math.round(r.left),

            top:
                Math.round(r.top),

            width:
                Math.round(r.width),

            height:
                Math.round(r.height)
        };
    })
    .sort((a, b) =>
        a.top - b.top
        || a.left - b.left
    );

    return elementos.slice(
        0,
        80
    );
})()
""",
        )

        if not isinstance(
            resultado,
            list,
        ):
            print(
                "❌ Não consegui ler a estrutura visual."
            )

            return

        print(
            "Elementos visíveis encontrados:",
            len(
                resultado
            ),
        )

        print()

        for item in resultado:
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

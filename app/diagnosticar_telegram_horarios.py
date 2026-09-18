import time

from analisar_grupos_telegram import (
    abrir_telegram,
    esperar_interface,
    abrir_chat,
    avaliar,
)


def diagnosticar_horarios(
    sock
):
    """
    Inspeciona apenas sinais de data/hora no DOM.

    Não lê nomes, telefones, usernames, cookies, tokens
    nem imprime o texto completo das mensagens.
    """

    return avaliar(
        sock,
        900,
        r"""
(() => {
    const principal =
        document.querySelector(
            'main, #column-center, '
            + '[class*="middle-column"], '
            + '[class*="MiddleColumn"]'
        )
        || document.body;

    const mensagens = [
        ...principal.querySelectorAll(
            '.message, '
            + '[class*="message"], '
            + '[class*="Message"], '
            + '[data-message-id]'
        )
    ];

    const resultados = [];
    const vistos = new Set();

    const pareceHora = (valor) => {
        const t =
            String(valor || "")
            .trim();

        return (
            /^\d{1,2}:\d{2}$/.test(t)
            || /^\d{1,2}\.\d{2}$/.test(t)
            || /^\d{1,2}\s*h\s*\d{0,2}$/i.test(t)
            || /^\d{1,2}\/\d{1,2}(?:\/\d{2,4})?$/.test(t)
            || /^\d{4}-\d{2}-\d{2}/.test(t)
            || /^\d{10,13}$/.test(t)
        );
    };

    const registrar = (
        origem,
        chave,
        valor,
        classe
    ) => {
        const v =
            String(valor || "")
            .trim();

        if (
            !v
            || v.length > 120
        ) {
            return;
        }

        const chaveLower =
            String(chave || "")
            .toLowerCase();

        const classeLower =
            String(classe || "")
            .toLowerCase();

        const nomeSugereTempo =
            chaveLower.includes("time")
            || chaveLower.includes("date")
            || chaveLower.includes("timestamp")
            || classeLower.includes("time")
            || classeLower.includes("date")
            || classeLower.includes("timestamp");

        if (
            !nomeSugereTempo
            && !pareceHora(v)
        ) {
            return;
        }

        const id =
            [
                origem,
                chave,
                v,
                classe
            ].join("|");

        if (vistos.has(id)) {
            return;
        }

        vistos.add(id);

        resultados.push({
            origem,
            chave,
            valor: v,
            classe:
                String(classe || "")
                .slice(0, 140)
        });
    };

    for (const mensagem of mensagens) {
        const elementos = [
            mensagem,
            ...mensagem.querySelectorAll(
                'time, '
                + '[datetime], '
                + '[data-time], '
                + '[data-date], '
                + '[data-timestamp], '
                + '[class*="time"], '
                + '[class*="Time"], '
                + '[class*="date"], '
                + '[class*="Date"]'
            )
        ];

        for (const el of elementos) {
            const classe =
                typeof el.className === "string"
                ? el.className
                : "";

            for (const attr of [
                "datetime",
                "data-time",
                "data-date",
                "data-timestamp",
                "title",
                "aria-label"
            ]) {
                const valor =
                    el.getAttribute?.(attr);

                if (valor) {
                    registrar(
                        "atributo",
                        attr,
                        valor,
                        classe
                    );
                }
            }

            const txt =
                (
                    el.innerText
                    || el.textContent
                    || ""
                ).trim();

            if (
                txt
                && txt.length <= 40
                && pareceHora(txt)
            ) {
                registrar(
                    "texto_curto",
                    "text",
                    txt,
                    classe
                );
            }
        }

        if (
            resultados.length >= 40
        ) {
            break;
        }
    }

    return {
        quantidadeNosMensagem:
            mensagens.length,

        sinaisEncontrados:
            resultados.slice(
                0,
                40
            )
    };
})()
""",
    )


def executar():
    print(
        "\nDIAGNÓSTICO TELEGRAM - HORÁRIOS\n"
    )

    print(
        "🔒 Somente leitura."
    )

    print(
        "🔒 Não imprime mensagens completas nem identidade de remetentes."
    )

    nome = input(
        "\nNome EXATO do grupo/canal: "
    ).strip()

    if not nome:
        print(
            "❌ Nome não informado."
        )

        return

    processo, sock, porta, erro = abrir_telegram()

    if erro:
        print(
            "❌ Não foi possível abrir o Telegram:",
            erro,
        )

        return

    try:
        pronto, motivo = esperar_interface(
            sock
        )

        if not pronto:
            print(
                "❌ Telegram não ficou pronto:",
                motivo,
            )

            return

        abriu, motivo = abrir_chat(
            sock,
            nome,
        )

        if not abriu:
            print(
                "❌ Não consegui abrir o chat:",
                motivo,
            )

            return

        print(
            "✅ Chat aberto."
        )

        time.sleep(
            1.5
        )

        resultado = diagnosticar_horarios(
            sock
        )

        print(
            "\nQuantidade de nós de mensagem detectados:",
            resultado.get(
                "quantidadeNosMensagem",
                0,
            )
            if isinstance(
                resultado,
                dict,
            )
            else 0,
        )

        sinais = (
            resultado.get(
                "sinaisEncontrados",
                [],
            )
            if isinstance(
                resultado,
                dict,
            )
            else []
        )

        print(
            "Sinais de data/hora encontrados:",
            len(
                sinais
            ),
        )

        for item in sinais:
            print(
                item
            )

        if not sinais:
            print(
                "\n⚠️ Nenhum sinal de horário encontrado nos seletores atuais."
            )

    finally:
        try:
            sock.close()
        except Exception:
            pass


if __name__ == "__main__":
    executar()

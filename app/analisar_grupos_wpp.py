import os
import re
import time

from enviar_wpp import (
    abrir_whatsapp,
    esperar_interface,
    avaliar,
    cdp,
)

from copy_intelligence import (
    gerar_resumo_agregado,
    salvar_resumo_agregado,
)


MAX_RODADAS_SCROLL = 8


def _js_string(valor):
    import json
    return json.dumps(
        str(valor),
        ensure_ascii=False,
    )


def focar_busca(
    sock,
    identificador=300,
):
    """
    WhatsApp Web atual observado:
    INPUT role=textbox
    aria/placeholder:
    'Pesquisar ou começar uma nova conversa'
    data-tab=3
    """

    return avaliar(
        sock,
        identificador,
        r"""
(() => {
    const seletores = [
        'input[aria-label="Pesquisar ou começar uma nova conversa"]',
        'input[placeholder="Pesquisar ou começar uma nova conversa"]',
        'input[role="textbox"][data-tab="3"]',
        'input[type="text"][role="textbox"]'
    ];

    let campo = null;

    for (const seletor of seletores) {
        campo =
            document.querySelector(
                seletor
            );

        if (campo) {
            break;
        }
    }

    if (!campo) {
        return false;
    }

    try {
        campo.focus();

        const setter =
            Object.getOwnPropertyDescriptor(
                HTMLInputElement.prototype,
                "value"
            ).set;

        setter.call(
            campo,
            ""
        );

        campo.dispatchEvent(
            new Event(
                "input",
                {
                    bubbles: true
                }
            )
        );

        campo.dispatchEvent(
            new Event(
                "change",
                {
                    bubbles: true
                }
            )
        );

        return true;

    } catch (_) {
        return false;
    }
})()
""",
    )


def preencher_busca(
    sock,
    nome,
    identificador=301,
):
    nome_js = _js_string(
        nome
    )

    return avaliar(
        sock,
        identificador,
        f"""
(() => {{
    const campo =
        document.querySelector(
            'input[aria-label="Pesquisar ou começar uma nova conversa"]'
        )
        || document.querySelector(
            'input[placeholder="Pesquisar ou começar uma nova conversa"]'
        )
        || document.querySelector(
            'input[role="textbox"][data-tab="3"]'
        )
        || document.querySelector(
            'input[type="text"][role="textbox"]'
        );

    if (!campo) {{
        return false;
    }}

    try {{
        campo.focus();

        const setter =
            Object.getOwnPropertyDescriptor(
                HTMLInputElement.prototype,
                "value"
            ).set;

        setter.call(
            campo,
            {nome_js}
        );

        campo.dispatchEvent(
            new Event(
                "input",
                {{
                    bubbles: true
                }}
            )
        );

        campo.dispatchEvent(
            new Event(
                "change",
                {{
                    bubbles: true
                }}
            )
        );

        return true;

    }} catch (_) {{
        return false;
    }}
}})()
""",
    )


def esperar_busca(
    sock,
    timeout=15,
):
    limite = (
        time.monotonic()
        + timeout
    )

    identificador = 310

    while (
        time.monotonic()
        < limite
    ):
        try:
            if focar_busca(
                sock,
                identificador,
            ):
                return True
        except Exception:
            pass

        identificador += 1

        time.sleep(
            0.5
        )

    return False


def localizar_resultado_exato(
    sock,
    nome,
    identificador=330,
):
    nome_js = _js_string(
        nome
    )

    return avaliar(
        sock,
        identificador,
        f"""
(() => {{
    const nome = {nome_js};

    const normalizar = (valor) =>
        String(valor || "")
        .replace(/[\\u200B-\\u200D\\uFEFF]/g, "")
        .replace(/\\s+/g, " ")
        .trim()
        .toLowerCase();

    const alvoNome =
        normalizar(
            nome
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

    const linhas = [
        ...document.querySelectorAll(
            '[role="row"]'
        )
    ]
    .filter(
        visivel
    )
    .filter(el => {{
        const r =
            el.getBoundingClientRect();

        return (
            r.left < 700
            && r.top > 120
        );
    }})
    .sort(
        (a, b) =>
            a.getBoundingClientRect().top
            - b.getBoundingClientRect().top
    );

    for (const linha of linhas) {{
        const textoLinha =
            normalizar(
                linha.innerText
                || linha.textContent
                || ""
            );

        if (
            !textoLinha.includes(
                alvoNome
            )
        ) {{
            continue;
        }}

        const descendentes = [
            ...linha.querySelectorAll(
                'span, div'
            )
        ];

        const nomeNoConteudo =
            descendentes.some(el => {{
                if (!visivel(el)) {{
                    return false;
                }}

                const t =
                    normalizar(
                        el.innerText
                        || el.textContent
                        || ""
                    );

                return (
                    t === alvoNome
                    || (
                        t.includes(
                            alvoNome
                        )
                        && t.length
                            <= alvoNome.length + 40
                    )
                );
            }});

        if (!nomeNoConteudo) {{
            continue;
        }}

        try {{
            linha.scrollIntoView({{
                block:
                    "center"
            }});
        }} catch (_) {{
        }}

        const r =
            linha.getBoundingClientRect();

        return {{
            achou:
                true,

            x:
                Math.round(
                    r.left
                    + (
                        r.width
                        * 0.55
                    )
                ),

            y:
                Math.round(
                    r.top
                    + (
                        r.height
                        / 2
                    )
                ),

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
    }}

    return {{
        achou:
            false
    }};
}})()
""",
    )


def clicar_mouse_real(
    sock,
    identificador,
    alvo,
):
    if not isinstance(
        alvo,
        dict,
    ):
        return False

    try:
        x = float(
            alvo.get(
                "x"
            )
        )

        y = float(
            alvo.get(
                "y"
            )
        )

    except Exception:
        return False

    try:
        cdp(
            sock,
            identificador,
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
            identificador + 1,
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
            identificador + 2,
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

    except Exception:
        return False


def verificar_grupo_aberto(
    sock,
    nome,
    identificador=350,
):
    nome_js = _js_string(nome)

    return avaliar(
        sock,
        identificador,
        f"""
(() => {{
    const nome = {nome_js};

    const normalizar = (valor) =>
        String(valor || "")
        .replace(/[\\u200B-\\u200D\\uFEFF]/g, "")
        .replace(/\\s+/g, " ")
        .trim()
        .toLowerCase();

    const alvoNome = normalizar(nome);

    const headers = [
        ...document.querySelectorAll(
            'header [title], header span, header div'
        )
    ];

    const nomeExato = headers.some(el => {{
        const title = normalizar(
            el.getAttribute?.("title")
            || ""
        );

        const conteudo = normalizar(
            el.innerText
            || el.textContent
            || ""
        );

        return (
            title === alvoNome
            || conteudo === alvoNome
            || (
                conteudo.includes(alvoNome)
                && conteudo.length <= alvoNome.length + 40
            )
        );
    }});

    const mensagens = document.querySelectorAll(
        '[data-id], '
        + '[data-testid="msg-container"], '
        + '.message-in, '
        + '.message-out'
    ).length;

    return {{
        aberto: nomeExato,
        nomeExato,
        mensagens
    }};
}})()
""",
    )


def abrir_grupo(
    sock,
    nome,
):
    if not esperar_busca(
        sock,
        timeout=15,
    ):
        return (
            False,
            (
                "O WhatsApp carregou, mas o campo de busca "
                "não apareceu em até 15 segundos."
            ),
        )

    if not preencher_busca(
        sock,
        nome,
        320,
    ):
        return (
            False,
            "Não consegui preencher a busca do WhatsApp.",
        )

    time.sleep(
        2.0
    )

    limite = (
        time.monotonic()
        + 10
    )

    identificador = 330
    alvo = None

    while (
        time.monotonic()
        < limite
    ):
        alvo = localizar_resultado_exato(
            sock,
            nome,
            identificador,
        )

        identificador += 1

        if (
            isinstance(
                alvo,
                dict,
            )
            and alvo.get(
                "achou"
            )
        ):
            break

        time.sleep(
            0.5
        )

    if not (
        isinstance(
            alvo,
            dict,
        )
        and alvo.get(
            "achou"
        )
    ):
        return (
            False,
            "O grupo não apareceu na pesquisa.",
        )

    if not clicar_mouse_real(
        sock,
        380,
        alvo,
    ):
        return (
            False,
            (
                "Encontrei o grupo, mas o clique físico "
                "não pôde ser executado."
            ),
        )

    time.sleep(
        1.0
    )

    limite = (
        time.monotonic()
        + 12
    )

    ultimo_estado = None

    while (
        time.monotonic()
        < limite
    ):
        estado = verificar_grupo_aberto(
            sock,
            nome,
            identificador,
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
                    "Grupo aberto.",
                )

        time.sleep(
            0.4
        )

    return (
        False,
        (
            "O grupo foi localizado e recebeu clique físico, "
            "mas a conversa não confirmou carregamento. "
            f"Último estado: {ultimo_estado}"
        ),
    )


def converter_timestamp_wpp(
    bruto
):
    """
    O WhatsApp costuma expor algo como:
    [11:42, 17/09/2026]

    Retorna:
    2026-09-17T11:42:00
    """

    if not bruto:
        return None

    match = re.search(
        r"\[(\d{1,2}):(\d{2}),\s*"
        r"(\d{1,2})/(\d{1,2})/(\d{2,4})\]",
        str(
            bruto
        ),
    )

    if not match:
        return None

    hora = int(
        match.group(1)
    )

    minuto = int(
        match.group(2)
    )

    dia = int(
        match.group(3)
    )

    mes = int(
        match.group(4)
    )

    ano = int(
        match.group(5)
    )

    if ano < 100:
        ano += 2000

    return (
        f"{ano:04d}-"
        f"{mes:02d}-"
        f"{dia:02d}T"
        f"{hora:02d}:"
        f"{minuto:02d}:00"
    )


def extrair_mensagens_visiveis(
    sock,
    identificador,
):
    resultado = avaliar(
        sock,
        identificador,
        r"""
(() => {
    const candidatos = [
        ...document.querySelectorAll(
            '[data-testid="msg-container"], '
            + '.message-in, '
            + '.message-out, '
            + '[data-id]'
        )
    ];

    const saida = [];
    const vistos = new Set();

    for (const no of candidatos) {
        let texto = "";

        const partes = [
            ...no.querySelectorAll(
                '.selectable-text, '
                + '[data-testid="msg-text"], '
                + 'span.selectable-text'
            )
        ];

        const textos = [];

        for (const parte of partes) {
            const t =
                (
                    parte.innerText
                    || parte.textContent
                    || ""
                ).trim();

            if (
                t
                && t.length >= 2
                && t.length <= 4000
            ) {
                textos.push(
                    t
                );
            }
        }

        texto =
            [...new Set(textos)]
            .join("\n")
            .trim();

        if (!texto) {
            continue;
        }

        const meta =
            no.querySelector(
                '[data-pre-plain-text]'
            )
            || no.closest?.(
                '[data-pre-plain-text]'
            );

        const timestamp_bruto =
            meta?.getAttribute(
                "data-pre-plain-text"
            )
            || "";

        const chave =
            texto
            + "\n@@TIME@@"
            + timestamp_bruto;

        if (vistos.has(chave)) {
            continue;
        }

        vistos.add(chave);

        saida.push({
            texto,
            timestamp_bruto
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

        texto = str(
            item.get(
                "texto"
            )
            or ""
        ).strip()

        if not texto:
            continue

        registros.append(
            {
                "texto":
                    texto,

                "timestamp":
                    converter_timestamp_wpp(
                        item.get(
                            "timestamp_bruto"
                        )
                    ),

                "plataforma":
                    "whatsapp",
            }
        )

    return registros


def chave_registro(
    registro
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


def subir_chat(
    sock,
    identificador,
):
    return avaliar(
        sock,
        identificador,
        r"""
(() => {
    const candidatos = [
        ...document.querySelectorAll(
            'div'
        )
    ];

    const rolaveis =
        candidatos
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

    if (!rolaveis.length) {
        return false;
    }

    const alvo =
        rolaveis[0];

    alvo.scrollTop =
        Math.max(
            0,
            alvo.scrollTop
            - Math.max(
                700,
                alvo.clientHeight * 0.85
            )
        );

    alvo.dispatchEvent(
        new Event(
            "scroll",
            {
                bubbles: true
            }
        )
    );

    return true;
})()
""",
    )


def coletar_amostra_grupo(
    sock
):
    mensagens = []
    vistos = set()

    limite = (
        time.monotonic()
        + 12
    )

    primeiro = []

    identificador = 500

    while (
        time.monotonic()
        < limite
    ):
        primeiro = extrair_mensagens_visiveis(
            sock,
            identificador,
        )

        identificador += 1

        if primeiro:
            break

        time.sleep(
            0.5
        )

    for item in primeiro:
        chave = chave_registro(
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

    for rodada in range(
        MAX_RODADAS_SCROLL
    ):
        subir_chat(
            sock,
            600 + rodada,
        )

        time.sleep(
            1.2
        )

        lote = extrair_mensagens_visiveis(
            sock,
            700 + rodada,
        )

        for item in lote:
            chave = chave_registro(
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

    return mensagens


def grupos_autorizados():
    env = (
        os.getenv(
            "WHATSAPP_GRUPOS_ANALISE",
            "",
        )
        .strip()
    )

    if env:
        return [
            item.strip()
            for item in env.split(";")
            if item.strip()
        ]

    nome = input(
        "\nNome EXATO de um grupo de promoções para analisar: "
    ).strip()

    return (
        [
            nome
        ]
        if nome
        else []
    )


def imprimir_resumo(
    resumo,
    combinado,
):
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

    horarios = resumo.get(
        "horarios",
        {},
    )

    print(
        "\n================================"
    )

    print(
        "📊 RESUMO WHATSAPP"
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
        resumo.get(
            "marketplaces",
            {},
        ),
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


def executar():
    print(
        "\nWHATSAPP - COPY INTELLIGENCE\n"
    )

    print(
        "🔒 MODO SOMENTE LEITURA."
    )

    print(
        "🔒 Este arquivo não possui rotina de envio."
    )

    print(
        "🔒 Não salva nomes, telefones nem mensagens completas."
    )

    grupos = grupos_autorizados()

    if not grupos:
        print(
            "\nℹ️ Nenhum grupo informado."
        )

        return

    print(
        "\nGrupos autorizados para análise:",
        len(
            grupos
        ),
    )

    processo, sock, porta, erro = abrir_whatsapp()

    if erro:
        print(
            "❌ Não foi possível abrir o WhatsApp:",
            erro,
        )

        return

    todas = []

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

        for indice, nome in enumerate(
            grupos,
            start=1,
        ):
            print(
                "\n================================"
            )

            print(
                f"📚 GRUPO {indice}/{len(grupos)}"
            )

            print(
                "Nome:",
                nome,
            )

            print(
                "================================"
            )

            abriu, motivo = abrir_grupo(
                sock,
                nome,
            )

            if not abriu:
                print(
                    "⚠️ Grupo ignorado."
                )

                print(
                    "Motivo:",
                    motivo,
                )

                continue

            print(
                "✅ Grupo aberto."
            )

            mensagens = coletar_amostra_grupo(
                sock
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
                if item.get(
                    "timestamp"
                )
            )

            print(
                "🕒 Mensagens com data/hora capturada:",
                com_horario,
            )

            todas.extend(
                mensagens
            )

        if not todas:
            print(
                "\nℹ️ Nenhuma mensagem de texto foi coletada."
            )

            return

        resumo = gerar_resumo_agregado(
            todas
        )

        combinado = salvar_resumo_agregado(
            resumo,
            fonte="whatsapp",
        )

        imprimir_resumo(
            resumo,
            combinado,
        )

        print(
            "\n✅ Estatísticas do WhatsApp salvas."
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
        try:
            sock.close()
        except Exception:
            pass


if __name__ == "__main__":
    executar()

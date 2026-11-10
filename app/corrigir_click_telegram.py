from pathlib import Path
import argparse
import re
import shutil

ARQUIVO = Path(r"app\analisar_grupos_telegram.py")
BACKUP = Path(r"app\analisar_grupos_telegram_antes_click_v2.bak")

NOVA_LOCALIZAR = 'def localizar_chat_visivel(\n    sock,\n    identificador,\n    nome_chat,\n):\n    # Procura o texto exato mesmo quando ele está em um span pequeno,\n    # mas só aceita como alvo final um item real de conversa.\n\n    nome_js = repr(\n        nome_chat\n    )\n\n    return avaliar(\n        sock,\n        identificador,\n        fr"""\n(() => {{\n    const nome = {nome_js};\n\n    const normalizar = (valor) =>\n        (valor || "")\n        .replace(/\\s+/g, " ")\n        .trim();\n\n    const visivelTexto = (el) => {{\n        try {{\n            const r =\n                el.getBoundingClientRect();\n\n            return (\n                el.offsetParent !== null\n                && r.width > 3\n                && r.height > 3\n                && r.left < 800\n                && r.top > 60\n            );\n        }} catch (_) {{\n            return false;\n        }}\n    }};\n\n    const contemNomeExato = (el) => {{\n        const title =\n            normalizar(\n                el.getAttribute?.("title")\n            );\n\n        const aria =\n            normalizar(\n                el.getAttribute?.("aria-label")\n            );\n\n        const texto =\n            normalizar(\n                el.textContent\n            );\n\n        return (\n            title === nome\n            || aria === nome\n            || texto === nome\n        );\n    }};\n\n    const ehItemReal = (el) => {{\n        if (!el) {{\n            return false;\n        }}\n\n        let r;\n\n        try {{\n            r =\n                el.getBoundingClientRect();\n        }} catch (_) {{\n            return false;\n        }}\n\n        if (\n            el.offsetParent === null\n            || r.width < 180\n            || r.height < 35\n            || r.left >= 800\n            || r.top <= 60\n        ) {{\n            return false;\n        }}\n\n        const tag =\n            (el.tagName || "")\n            .toLowerCase();\n\n        const role =\n            (el.getAttribute?.("role") || "")\n            .toLowerCase();\n\n        const classe =\n            (\n                typeof el.className === "string"\n                ? el.className\n                : ""\n            )\n            .toLowerCase();\n\n        const href =\n            el.getAttribute?.("href") || "";\n\n        if (\n            classe.includes(\n                "search-super-nav-scrollable"\n            )\n        ) {{\n            return false;\n        }}\n\n        return (\n            (\n                tag === "a"\n                && href.startsWith("#")\n            )\n            || classe.includes(\n                "chatlist-chat"\n            )\n            || classe.includes(\n                "row-clickable"\n            )\n            || role === "row"\n            || role === "listitem"\n        );\n    }};\n\n    const elementos = [\n        ...document.querySelectorAll(\n            \'[title], [aria-label], span, div, a\'\n        )\n    ]\n    .filter(\n        el =>\n            visivelTexto(el)\n            && contemNomeExato(el)\n    );\n\n    const candidatos = [];\n\n    for (const el of elementos) {{\n        let atual = el;\n\n        for (\n            let i = 0;\n            i < 14\n            && atual;\n            i++\n        ) {{\n            if (ehItemReal(atual)) {{\n                const r =\n                    atual.getBoundingClientRect();\n\n                const classe =\n                    typeof atual.className\n                        === "string"\n                    ? atual.className\n                    : "";\n\n                candidatos.push({{\n                    x:\n                        r.left\n                        + Math.min(\n                            r.width / 2,\n                            250\n                        ),\n\n                    y:\n                        r.top\n                        + r.height / 2,\n\n                    left:\n                        r.left,\n\n                    top:\n                        r.top,\n\n                    width:\n                        r.width,\n\n                    height:\n                        r.height,\n\n                    tag:\n                        atual.tagName || "",\n\n                    role:\n                        atual.getAttribute?.(\n                            "role"\n                        ) || "",\n\n                    classe:\n                        classe.slice(\n                            0,\n                            180\n                        ),\n\n                    href:\n                        atual.getAttribute?.(\n                            "href"\n                        ) || ""\n                }});\n\n                break;\n            }}\n\n            atual =\n                atual.parentElement;\n        }}\n    }}\n\n    const score = item => {{\n        let total = 0;\n\n        const classe =\n            (\n                item.classe || ""\n            ).toLowerCase();\n\n        if (\n            (\n                item.tag || ""\n            ).toLowerCase()\n            === "a"\n            && (\n                item.href || ""\n            ).startsWith("#")\n        ) {{\n            total += 100;\n        }}\n\n        if (\n            classe.includes(\n                "chatlist-chat"\n            )\n        ) {{\n            total += 80;\n        }}\n\n        if (\n            classe.includes(\n                "row-clickable"\n            )\n        ) {{\n            total += 60;\n        }}\n\n        if (\n            (\n                item.role || ""\n            ).toLowerCase()\n            === "row"\n        ) {{\n            total += 30;\n        }}\n\n        return total;\n    }};\n\n    candidatos.sort(\n        (a, b) =>\n            score(b)\n            - score(a)\n            || a.top\n            - b.top\n    );\n\n    return candidatos.length\n        ? candidatos[0]\n        : null;\n}})()\n""",\n    )\n'
NOVA_CLICAR_DOM = 'def clicar_resultado_chat_dom(\n    sock,\n    identificador,\n    nome_chat,\n):\n    # Clica apenas em resultado real de conversa.\n    # O texto do nome pode estar em um span pequeno.\n\n    nome_js = repr(\n        nome_chat\n    )\n\n    return avaliar(\n        sock,\n        identificador,\n        fr"""\n(() => {{\n    const nome = {nome_js};\n\n    const normalizar = (valor) =>\n        (valor || "")\n        .replace(/\\s+/g, " ")\n        .trim();\n\n    const visivelTexto = (el) => {{\n        try {{\n            const r =\n                el.getBoundingClientRect();\n\n            return (\n                el.offsetParent !== null\n                && r.width > 3\n                && r.height > 3\n                && r.left < 800\n                && r.top > 60\n            );\n        }} catch (_) {{\n            return false;\n        }}\n    }};\n\n    const contemNomeExato = (el) => {{\n        const title =\n            normalizar(\n                el.getAttribute?.("title")\n            );\n\n        const aria =\n            normalizar(\n                el.getAttribute?.("aria-label")\n            );\n\n        const texto =\n            normalizar(\n                el.textContent\n            );\n\n        return (\n            title === nome\n            || aria === nome\n            || texto === nome\n        );\n    }};\n\n    const ehItemReal = (el) => {{\n        if (!el) {{\n            return false;\n        }}\n\n        let r;\n\n        try {{\n            r =\n                el.getBoundingClientRect();\n        }} catch (_) {{\n            return false;\n        }}\n\n        if (\n            el.offsetParent === null\n            || r.width < 180\n            || r.height < 35\n            || r.left >= 800\n            || r.top <= 60\n        ) {{\n            return false;\n        }}\n\n        const tag =\n            (el.tagName || "")\n            .toLowerCase();\n\n        const role =\n            (el.getAttribute?.("role") || "")\n            .toLowerCase();\n\n        const classe =\n            (\n                typeof el.className === "string"\n                ? el.className\n                : ""\n            )\n            .toLowerCase();\n\n        const href =\n            el.getAttribute?.("href") || "";\n\n        if (\n            classe.includes(\n                "search-super-nav-scrollable"\n            )\n        ) {{\n            return false;\n        }}\n\n        return (\n            (\n                tag === "a"\n                && href.startsWith("#")\n            )\n            || classe.includes(\n                "chatlist-chat"\n            )\n            || classe.includes(\n                "row-clickable"\n            )\n            || role === "row"\n            || role === "listitem"\n        );\n    }};\n\n    const matches = [\n        ...document.querySelectorAll(\n            \'[title], [aria-label], span, div, a\'\n        )\n    ]\n    .filter(\n        el =>\n            visivelTexto(el)\n            && contemNomeExato(el)\n    );\n\n    const candidatos = [];\n\n    for (const match of matches) {{\n        let atual = match;\n\n        for (\n            let i = 0;\n            i < 14\n            && atual;\n            i++\n        ) {{\n            if (ehItemReal(atual)) {{\n                candidatos.push(\n                    atual\n                );\n\n                break;\n            }}\n\n            atual =\n                atual.parentElement;\n        }}\n    }}\n\n    const unicos = [\n        ...new Set(\n            candidatos\n        )\n    ];\n\n    if (!unicos.length) {{\n        return {{\n            clicou:\n                false,\n\n            motivo:\n                "resultado_real_nao_encontrado"\n        }};\n    }}\n\n    const score = el => {{\n        let total = 0;\n\n        const tag =\n            (el.tagName || "")\n            .toLowerCase();\n\n        const classe =\n            (\n                typeof el.className === "string"\n                ? el.className\n                : ""\n            )\n            .toLowerCase();\n\n        const href =\n            el.getAttribute?.("href") || "";\n\n        if (\n            tag === "a"\n            && href.startsWith("#")\n        ) {{\n            total += 100;\n        }}\n\n        if (\n            classe.includes(\n                "chatlist-chat"\n            )\n        ) {{\n            total += 80;\n        }}\n\n        if (\n            classe.includes(\n                "row-clickable"\n            )\n        ) {{\n            total += 60;\n        }}\n\n        if (\n            (\n                el.getAttribute?.("role")\n                || ""\n            ).toLowerCase()\n            === "row"\n        ) {{\n            total += 30;\n        }}\n\n        return total;\n    }};\n\n    unicos.sort(\n        (a, b) =>\n            score(b)\n            - score(a)\n    );\n\n    const alvo =\n        unicos[0];\n\n    try {{\n        alvo.scrollIntoView({{\n            block:\n                "center"\n        }});\n    }} catch (_) {{\n    }}\n\n    try {{\n        alvo.click();\n    }} catch (_) {{\n        const evento =\n            new MouseEvent(\n                "click",\n                {{\n                    bubbles:\n                        true,\n\n                    cancelable:\n                        true,\n\n                    view:\n                        window\n                }}\n            );\n\n        alvo.dispatchEvent(\n            evento\n        );\n    }}\n\n    const r =\n        alvo.getBoundingClientRect();\n\n    return {{\n        clicou:\n            true,\n\n        tag:\n            alvo.tagName || "",\n\n        role:\n            alvo.getAttribute?.(\n                "role"\n            ) || "",\n\n        classe:\n            typeof alvo.className\n                === "string"\n            ? alvo.className.slice(\n                0,\n                180\n            )\n            : "",\n\n        href:\n            alvo.getAttribute?.(\n                "href"\n            ) || "",\n\n        left:\n            Math.round(\n                r.left\n            ),\n\n        top:\n            Math.round(\n                r.top\n            ),\n\n        width:\n            Math.round(\n                r.width\n            ),\n\n        height:\n            Math.round(\n                r.height\n            )\n    }};\n}})()\n""",\n    )\n'


def substituir_funcao(texto, nome, novo):
    padrao = re.compile(
        rf"^def {re.escape(nome)}\("
        rf".*?(?=^def |\Z)",
        re.MULTILINE | re.DOTALL,
    )

    novo_texto, quantidade = padrao.subn(
        lambda _match: novo.rstrip() + "\n\n\n",
        texto,
        count=1,
    )

    if quantidade != 1:
        raise RuntimeError(
            f"Não encontrei exatamente uma função {nome}()."
        )

    return novo_texto


def main(aplicar=False):
    if not aplicar:
        print("🔒 Patch não aplicado. Use --aplicar para autorizar a reescrita do código.")
        return 2

    if not ARQUIVO.exists():
        print("❌ Arquivo não encontrado:", ARQUIVO)
        return 1

    original = ARQUIVO.read_text(encoding="utf-8")

    shutil.copy2(
        ARQUIVO,
        BACKUP,
    )

    try:
        novo = substituir_funcao(
            original,
            "localizar_chat_visivel",
            NOVA_LOCALIZAR,
        )

        novo = substituir_funcao(
            novo,
            "clicar_resultado_chat_dom",
            NOVA_CLICAR_DOM,
        )

        compile(
            novo,
            str(ARQUIVO),
            "exec",
        )

        ARQUIVO.write_text(
            novo,
            encoding="utf-8",
        )

    except Exception:
        shutil.copy2(
            BACKUP,
            ARQUIVO,
        )
        raise

    print("✅ Patch Telegram v2 aplicado.")
    print("✅ O nome pode estar em span pequeno.")
    print("✅ O alvo final continua restrito a item real de conversa.")
    print("✅ search-super-nav-scrollable continua bloqueado.")
    print("✅ Warnings de \\s removidos usando f-string raw.")
    print("Backup:", BACKUP)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Aplica patch manual no analisador do Telegram."
    )
    parser.add_argument("--aplicar", action="store_true")
    argumentos = parser.parse_args()
    raise SystemExit(main(aplicar=argumentos.aplicar))

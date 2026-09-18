import re


# ============================================================
# CONTAR EMOJIS
# ============================================================

def contar_emojis(texto):
    if not texto:
        return 0

    padrao = re.compile(
        "["
        "\U0001F300-\U0001FAFF"
        "\U00002600-\U000027BF"
        "]",
        flags=re.UNICODE
    )

    return len(
        padrao.findall(texto)
    )


# ============================================================
# CONTAR PALAVRAS
# ============================================================

def contar_palavras(texto):
    if not texto:
        return 0

    palavras = re.findall(
        r"\b[\wÀ-ÿ]+\b",
        texto,
        flags=re.UNICODE
    )

    return len(palavras)


# ============================================================
# VERIFICAR MAIÚSCULAS
# ============================================================

def esta_em_maiusculas(texto):
    if not texto:
        return False

    letras = "".join(
        caractere
        for caractere in texto
        if caractere.isalpha()
    )

    if not letras:
        return False

    return letras == letras.upper()


# ============================================================
# DETECTAR RELACIONAMENTO / PRESENTE
# ============================================================

def detectar_relacionamento(texto):
    texto = (
        texto
        or ""
    ).lower()

    termos = {
        "amada",
        "amado",
        "namorada",
        "namorado",
        "esposa",
        "esposo",
        "marido",
        "mulher",
        "presente",
        "presentear",
        "mãe",
        "mae",
        "pai"
    }

    palavras = set(
        re.findall(
            r"\b[\wÀ-ÿ]+\b",
            texto,
            flags=re.UNICODE
        )
    )

    return bool(
        palavras.intersection(
            termos
        )
    )


# ============================================================
# DETECTAR PROBLEMA / SOLUÇÃO
# ============================================================

def detectar_problema_solucao(texto):
    texto = (
        texto
        or ""
    ).lower()

    padroes = [
        "troca essa",
        "troque essa",
        "chega de",
        "cansado de",
        "cansada de",
        "precisando de",
        "hora de trocar",
        "hora de mudar"
    ]

    return any(
        padrao in texto
        for padrao in padroes
    )


# ============================================================
# DETECTAR CURIOSIDADE
# ============================================================

def detectar_curiosidade(texto):
    texto = (
        texto
        or ""
    ).lower()

    padroes = [
        "olha isso",
        "olha essa",
        "olha esse",
        "olha o que",
        "apareceu",
        "achei",
        "achadinho",
        "no radar"
    ]

    return any(
        padrao in texto
        for padrao in padroes
    )


# ============================================================
# ANALISAR TÍTULO
# ============================================================

def analisar_titulo(titulo):
    if not titulo:
        return {}

    titulo = titulo.strip(
        "* "
    )

    return {
        "titulo": titulo,

        "quantidade_palavras":
            contar_palavras(titulo),

        "quantidade_emojis":
            contar_emojis(titulo),

        "maiusculas":
            esta_em_maiusculas(titulo),

        "tem_exclamacao":
            "!" in titulo,

        "tem_pergunta":
            "?" in titulo,

        "relacionamento":
            detectar_relacionamento(
                titulo
            ),

        "problema_solucao":
            detectar_problema_solucao(
                titulo
            ),

        "curiosidade":
            detectar_curiosidade(
                titulo
            )
    }


# ============================================================
# MOSTRAR ANÁLISE
# ============================================================

def mostrar_analise(dados):
    print(
        "\nCARACTERÍSTICAS DA COPY\n"
    )

    print(
        "Título:",
        dados.get("titulo")
    )

    print(
        "Palavras:",
        dados.get(
            "quantidade_palavras"
        )
    )

    print(
        "Emojis:",
        dados.get(
            "quantidade_emojis"
        )
    )

    print(
        "Maiúsculas:",
        dados.get(
            "maiusculas"
        )
    )

    print(
        "Exclamação:",
        dados.get(
            "tem_exclamacao"
        )
    )

    print(
        "Pergunta:",
        dados.get(
            "tem_pergunta"
        )
    )

    print(
        "Relacionamento/presente:",
        dados.get(
            "relacionamento"
        )
    )

    print(
        "Problema/solução:",
        dados.get(
            "problema_solucao"
        )
    )

    print(
        "Curiosidade:",
        dados.get(
            "curiosidade"
        )
    )


# ============================================================
# TESTE
# ============================================================

def executar():
    titulo_teste = (
        "TROCA ESSA BOLSA VELHA "
        "SUA AMADA MERECE"
    )

    dados = analisar_titulo(
        titulo_teste
    )

    mostrar_analise(
        dados
    )


if __name__ == "__main__":
    executar()
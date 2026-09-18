import json
import re
import statistics
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, parse_qsl


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

ARQUIVO_SAIDA = DATA_DIR / "copy_intelligence.json"

ARQUIVOS_FONTE = {
    "whatsapp": DATA_DIR / "copy_intelligence_whatsapp.json",
    "telegram": DATA_DIR / "copy_intelligence_telegram.json",
}


# ============================================================
# NORMALIZAÇÃO
# ============================================================

def normalizar_texto(texto):
    texto = (texto or "").strip().lower()
    texto = unicodedata.normalize("NFD", texto)

    return "".join(
        c
        for c in texto
        if unicodedata.category(c) != "Mn"
    )


def contar_palavras(texto):
    return len(
        re.findall(
            r"\b[\wÀ-ÿ]+\b",
            texto or "",
            flags=re.UNICODE,
        )
    )


def contar_emojis(texto):
    if not texto:
        return 0

    padrao = re.compile(
        "["
        "\U0001F300-\U0001FAFF"
        "\U00002600-\U000027BF"
        "]",
        flags=re.UNICODE,
    )

    return len(padrao.findall(texto))


def proporcao_maiusculas(texto):
    letras = [
        c
        for c in (texto or "")
        if c.isalpha()
    ]

    if not letras:
        return 0.0

    return round(
        sum(
            1
            for c in letras
            if c.isupper()
        )
        / len(letras),
        3,
    )


# ============================================================
# ENTRADA
# ============================================================

def normalizar_registro(item):
    """
    Compatível com o formato antigo:
        "texto da mensagem"

    E com o formato novo:
        {
            "texto": "...",
            "timestamp": "2026-09-17T22:30:00",
            "plataforma": "telegram"
        }

    Nenhum nome, telefone ou identificador de remetente
    é necessário.
    """

    if isinstance(item, str):
        return {
            "texto": item.strip(),
            "timestamp": None,
            "plataforma": None,
        }

    if isinstance(item, dict):
        return {
            "texto": str(
                item.get("texto")
                or item.get("mensagem")
                or ""
            ).strip(),

            "timestamp":
                item.get("timestamp")
                or item.get("data_hora"),

            "plataforma":
                item.get("plataforma"),
        }

    return {
        "texto": "",
        "timestamp": None,
        "plataforma": None,
    }



# ============================================================
# LIMPEZA DE RUÍDO DE INTERFACE
# ============================================================

_RE_HORARIO_ISOLADO = re.compile(
    r"^\s*\d{1,2}\s*[:h.]\s*\d{2}\s*$",
    flags=re.IGNORECASE,
)

_RE_HORARIO_NORMALIZADO = re.compile(
    r"^\s*\d{1,2}\s+\d{2}\s*$",
    flags=re.IGNORECASE,
)

_RE_DATA_ISOLADA = re.compile(
    r"^\s*\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\s*$"
)


def linha_ruido_interface(linha):
    """
    Remove apenas linhas que parecem metadados visuais do chat,
    como horário isolado. Não remove horários que façam parte
    de frases de validade/oferta.
    """

    bruto = str(linha or "").strip()

    if not bruto:
        return True

    if _RE_HORARIO_ISOLADO.fullmatch(
        bruto
    ):
        return True

    normalizado = normalizar_texto(
        bruto
    )

    if _RE_HORARIO_NORMALIZADO.fullmatch(
        normalizado
    ):
        return True

    # Datas isoladas podem aparecer como separadores do chat.
    if _RE_DATA_ISOLADA.fullmatch(
        bruto
    ):
        return True

    if normalizado in {
        "hoje",
        "ontem",
    }:
        return True

    return False


def limpar_ruido_interface(texto):
    linhas = []

    for linha in str(
        texto
        or ""
    ).splitlines():
        if linha_ruido_interface(
            linha
        ):
            continue

        linhas.append(
            linha
        )

    return "\n".join(
        linhas
    ).strip()


def linha_cta_generica(linha):
    t = normalizar_texto(
        linha
    ).strip()

    if not t:
        return True

    frases = {
        "resgate aqui",
        "pegue aqui",
        "clique aqui",
        "compre aqui",
        "confira aqui",
        "acesse aqui",
        "garanta aqui",
        "aproveite aqui",
        "ver oferta",
        "veja aqui",
        "link aqui",
    }

    if t in frases:
        return True

    if re.fullmatch(
        r"(?:resgate|pegue|clique|compre|confira|acesse|garanta|aproveite|veja)"
        r"\s+(?:aqui|agora)",
        t,
        flags=re.IGNORECASE,
    ):
        return True

    return False


# ============================================================
# DETECÇÃO DE PROMOÇÃO
# ============================================================

def parece_promocao(mensagem):
    texto = normalizar_texto(mensagem)

    sinais = [
        "r$",
        "cupom",
        "oferta",
        "desconto",
        "promo",
        "por:",
        "de:",
        "ver oferta",
        "comprar",
        "aproveite",
        "meli.la",
        "mercadolivre",
        "mercado livre",
        "amazon",
        "shopee",
        "magalu",
        "kabum",
        "aliexpress",
    ]

    return sum(
        1
        for sinal in sinais
        if sinal in texto
    ) >= 1


# ============================================================
# TÍTULO / ESTRUTURA
# ============================================================

def extrair_titulo_promocao(mensagem):
    linhas = []

    for linha in (
        mensagem
        or ""
    ).splitlines():
        linha = linha.strip()

        if not linha:
            continue

        if linha_ruido_interface(
            linha
        ):
            continue

        if re.fullmatch(
            r"https?://\\S+",
            linha,
            flags=re.IGNORECASE,
        ):
            continue

        linhas.append(
            linha
        )

    if not linhas:
        return None

    return (
        linhas[0]
        .strip("*")
        .strip()
        or None
    )


def classificar_gancho(titulo):
    texto = normalizar_texto(titulo)

    if not texto:
        return "vazio"

    if "?" in titulo:
        return "pergunta"

    if any(
        termo in texto
        for termo in [
            "olha",
            "apareceu",
            "achei",
            "se liga",
        ]
    ):
        return "curiosidade"

    if any(
        termo in texto
        for termo in [
            "radar",
            "achadinho",
            "achado",
        ]
    ):
        return "radar_achadinho"

    if any(
        termo in texto
        for termo in [
            "corre",
            "agora",
            "ultimas",
            "acabando",
            "vai acabar",
            "vai esgotar",
        ]
    ):
        return "urgencia"

    if re.search(r"r\$\s*\d", texto):
        return "preco_no_titulo"

    if any(c.isdigit() for c in titulo):
        return "numero_no_titulo"

    return "direto"


# ============================================================
# PREÇOS / DESCONTOS
# ============================================================

_RE_PRECO = re.compile(
    r"R\$\s*"
    r"(\d{1,3}(?:\.\d{3})*|\d+)"
    r"(?:,(\d{1,2}))?",
    flags=re.IGNORECASE,
)

_RE_PERCENTUAL = re.compile(
    r"(?<!\d)(\d{1,3})\s*%",
    flags=re.IGNORECASE,
)


def _valor_preco(inteiro, centavos):
    texto = inteiro.replace(".", "")

    if centavos:
        texto += "." + centavos.ljust(2, "0")[:2]

    try:
        return round(float(texto), 2)
    except ValueError:
        return None


def extrair_precos(texto):
    valores = []

    for inteiro, centavos in _RE_PRECO.findall(texto or ""):
        valor = _valor_preco(
            inteiro,
            centavos,
        )

        if valor is not None:
            valores.append(valor)

    return valores


def extrair_percentuais(texto):
    saida = []

    for valor in _RE_PERCENTUAL.findall(texto or ""):
        try:
            numero = int(valor)
        except ValueError:
            continue

        if 0 < numero <= 100:
            saida.append(numero)

    return saida



def extrair_precos_produto(texto):
    """
    Extrai valores com cara de preço do produto.

    Evita usar como preço:
    - compra mínima do cupom;
    - desconto em reais;
    - cashback/vale/crédito;
    - valor solto em linha de cupom.
    """

    valores = []

    for linha in str(
        texto
        or ""
    ).splitlines():
        linha_limpa = linha.strip()

        if not linha_limpa:
            continue

        t = normalizar_texto(
            linha_limpa
        )

        if not re.search(
            r"r\$\s*\d",
            t,
        ):
            continue

        contexto_nao_preco = any(
            termo in t
            for termo in [
                "compra minima",
                "compras acima",
                "acima de r$",
                "minimo r$",
                "minima r$",
                "cashback",
                "vale de r$",
                "credito de r$",
                "economize r$",
            ]
        )

        # Valor monetário descrito como desconto/benefício não é
        # preço do produto, a menos que a mesma linha informe
        # explicitamente o preço final ("por R$", "sai por R$"...).
        if (
            any(
                termo in t
                for termo in [
                    "desconto",
                    "off",
                    "economize",
                    "cashback",
                ]
            )
            and not any(
                termo in t
                for termo in [
                    "por r$",
                    "sai por r$",
                    "fica por r$",
                    "preco r$",
                    "preço r$",
                ]
            )
        ):
            contexto_nao_preco = True

        # Linha de cupom só entra se também trouxer contexto explícito
        # de preço final, como "por" / "sai por".
        if (
            "cupom" in t
            and not any(
                termo in t
                for termo in [
                    "por r$",
                    "sai por r$",
                    "fica por r$",
                    "preco r$",
                    "preço r$",
                ]
            )
        ):
            contexto_nao_preco = True

        if contexto_nao_preco:
            continue

        valores.extend(
            extrair_precos(
                linha_limpa
            )
        )

    return valores


# ============================================================
# CUPONS
# ============================================================

_RE_CUPOM_CONTEXTO = re.compile(
    r"(?:cupom|c[oó]digo|use)\s*[:\-]?\s*"
    r"([A-Z0-9][A-Z0-9_\-]{3,24})",
    flags=re.IGNORECASE,
)


def extrair_cupons(texto):
    """
    Extrai códigos de cupom sem confundir títulos como
    "CUPOM MERCADO LIVRE" com o código "MERCADO".
    """

    if not texto:
        return []

    bloqueados = {
        "MERCADO",
        "LIVRE",
        "MERCADOLIVRE",
        "SHOPEE",
        "AMAZON",
        "MAGALU",
        "MAGAZINE",
        "LUIZA",
        "KABUM",
        "ALIEXPRESS",
        "ALI",
        "EXPRESS",
        "DESCONTO",
        "OFERTA",
        "PROMO",
        "PROMOCAO",
        "CUPOM",
        "CODIGO",
        "HOJE",
        "AGORA",
    }

    padroes = [
        re.compile(
            r"(?:cupom|c[oó]digo)\s*[:=\-]\s*"
            r"([A-Z0-9][A-Z0-9_\-]{3,24})",
            flags=re.IGNORECASE,
        ),
        re.compile(
            r"(?:use|aplique)\s*(?:o\s+cupom\s*)?[:=\-]?\s*"
            r"([A-Z0-9][A-Z0-9_\-]{3,24})",
            flags=re.IGNORECASE,
        ),
        re.compile(
            r"\bcupom\s+"
            r"([A-Z0-9][A-Z0-9_\-]{3,24})\b",
            flags=re.IGNORECASE,
        ),
    ]

    codigos = []

    for padrao in padroes:
        for codigo in padrao.findall(
            texto
        ):
            codigo = (
                codigo
                .upper()
                .strip()
            )

            if codigo in bloqueados:
                continue

            if codigo not in codigos:
                codigos.append(
                    codigo
                )

    return codigos


# ============================================================
# CUPONS / MARKETPLACES / TIPO DE CONTEÚDO
# ============================================================

MARKETPLACES = {
    "Mercado Livre": {
        "termos": [
            "mercado livre",
            "mercadolivre",
            "meli.la",
        ],
        "dominios": [
            "mercadolivre.com.br",
            "mercadolivre.com",
            "meli.la",
        ],
    },

    "Shopee": {
        "termos": [
            "shopee",
            "shope.ee",
        ],
        "dominios": [
            "shopee.com.br",
            "shope.ee",
        ],
    },

    "Amazon": {
        "termos": [
            "amazon",
            "amzn.to",
        ],
        "dominios": [
            "amazon.com.br",
            "amazon.com",
            "amzn.to",
        ],
    },

    "Magalu": {
        "termos": [
            "magalu",
            "magazine luiza",
            "magazineluiza",
        ],
        "dominios": [
            "magazineluiza.com.br",
            "magalu.com",
        ],
    },

    "KaBuM": {
        "termos": [
            "kabum",
        ],
        "dominios": [
            "kabum.com.br",
        ],
    },

    "AliExpress": {
        "termos": [
            "aliexpress",
            "ali express",
        ],
        "dominios": [
            "aliexpress.com",
        ],
    },
}


def detectar_marketplace(
    texto,
    dominios=None,
):
    texto_norm = normalizar_texto(
        texto
    )

    dominios = [
        str(dominio or "").lower()
        for dominio in (
            dominios
            or []
        )
    ]

    encontrados = []

    for nome, regras in MARKETPLACES.items():
        achou_texto = any(
            normalizar_texto(
                termo
            ) in texto_norm
            for termo in regras[
                "termos"
            ]
        )

        achou_dominio = any(
            dominio == esperado
            or dominio.endswith(
                "." + esperado
            )
            for dominio in dominios
            for esperado in regras[
                "dominios"
            ]
        )

        if achou_texto or achou_dominio:
            encontrados.append(
                nome
            )

    if len(encontrados) == 1:
        return encontrados[0]

    if len(encontrados) > 1:
        return "Multiplos"

    return "Nao identificado"


_RE_COMPRA_MINIMA = re.compile(
    r"(?:"
    r"acima\s+de"
    r"|a\s+partir\s+de"
    r"|minim[oa]"
    r"|valor\s+minim[oa]"
    r"|compras?\s+(?:de|acima\s+de)"
    r")"
    r"\s*:?\s*R\$\s*"
    r"(\d{1,3}(?:\.\d{3})*|\d+)"
    r"(?:,(\d{1,2}))?",
    flags=re.IGNORECASE,
)


def extrair_compra_minima(
    texto
):
    valores = []

    texto_normalizado = normalizar_texto(
        texto
        or ""
    )

    for inteiro, centavos in _RE_COMPRA_MINIMA.findall(
        texto_normalizado
    ):
        valor = _valor_preco(
            inteiro,
            centavos,
        )

        if valor is not None:
            valores.append(
                valor
            )

    if not valores:
        return None

    return min(
        valores
    )


def classificar_validade_cupom(
    texto
):
    t = normalizar_texto(
        texto
    )

    tipos = []

    if any(
        termo in t
        for termo in [
            "so hoje",
            "somente hoje",
            "valido hoje",
            "vale hoje",
            "ate hoje",
        ]
    ):
        tipos.append(
            "hoje"
        )

    if re.search(
        r"\b(?:ate|valido ate|validade|expira(?: em)?)\s*:?\s*"
        r"\d{1,2}/\d{1,2}(?:/\d{2,4})?\b",
        t,
    ):
        tipos.append(
            "data_informada"
        )

    # Só considera horário quando existe contexto explícito de validade.
    if re.search(
        r"\b(?:ate|valido ate|vale ate|expira(?: as| em)?|validade ate)\s*:?\s*"
        r"\d{1,2}(?::\d{2})?\s*(?:h|hrs|horas)?\b",
        t,
    ):
        tipos.append(
            "hora_informada"
        )

    if any(
        termo in t
        for termo in [
            "enquanto durar",
            "enquanto durarem",
            "limitado",
            "quantidade limitada",
        ]
    ):
        tipos.append(
            "limitado"
        )

    if not tipos:
        return [
            "nao_informada"
        ]

    return list(
        dict.fromkeys(
            tipos
        )
    )


def _nome_produto_parece_cupom(
    nome_produto
):
    if not nome_produto:
        return True

    t = normalizar_texto(
        nome_produto
    ).strip(
        "*_~`#>• "
    )

    if t.startswith(
        (
            "cupom ",
            "cupons ",
            "resgate ",
            "resgatar ",
            "pegue ",
            "clique ",
            "confira ",
            "acesse ",
            "somente para assinantes",
            "exclusivo para assinantes",
            "apenas para assinantes",
            "para assinantes",
        )
    ):
        return True

    palavras_marketplace = {
        "mercado",
        "livre",
        "mercadolivre",
        "shopee",
        "amazon",
        "magalu",
        "magazine",
        "luiza",
        "kabum",
        "aliexpress",
        "ali",
        "express",
        "cupom",
        "cupons",
        "codigo",
        "desconto",
        "off",
    }

    tokens = {
        token
        for token in re.findall(
            r"[a-z0-9à-ÿ]+",
            t,
        )
        if len(
            token
        ) > 1
    }

    if (
        "cupom" in tokens
        or "cupons" in tokens
    ):
        return True

    if tokens and tokens.issubset(
        palavras_marketplace
    ):
        return True

    return False


def classificar_tipo_conteudo(
    titulo,
    texto,
    nome_produto,
    cupons,
):
    texto_norm = normalizar_texto(
        texto
    )

    titulo_norm = normalizar_texto(
        titulo
    )

    tem_cupom = bool(
        cupons
        or re.search(
            r"\bcupom\b",
            texto_norm,
        )
    )

    titulo_focado_cupom = bool(
        re.search(
            r"\bcupom\b",
            titulo_norm,
        )
    )

    if (
        tem_cupom
        and (
            titulo_focado_cupom
            or _nome_produto_parece_cupom(
                nome_produto
            )
        )
    ):
        return "cupom_marketplace"

    if (
        tem_cupom
        and nome_produto
    ):
        return "produto_com_cupom"

    if nome_produto:
        return "produto_promocao"

    if tem_cupom:
        return "cupom_marketplace"

    return "oferta_geral"


def resumo_titulos_subset(
    itens
):
    if not itens:
        return {
            "quantidade": 0,
            "media_palavras": 0,
            "media_emojis": 0,
            "media_maiusculas": 0,
            "percentual_exclamacao": 0,
            "percentual_pergunta": 0,
            "ganchos": {},
        }

    quantidade = len(
        itens
    )

    return {
        "quantidade":
            quantidade,

        "media_palavras":
            round(
                statistics.fmean(
                    item[
                        "titulo_palavras"
                    ]
                    for item in itens
                ),
                2,
            ),

        "media_emojis":
            round(
                statistics.fmean(
                    item[
                        "titulo_emojis"
                    ]
                    for item in itens
                ),
                2,
            ),

        "media_maiusculas":
            round(
                statistics.fmean(
                    item[
                        "titulo_maiusculas"
                    ]
                    for item in itens
                ),
                3,
            ),

        "percentual_exclamacao":
            round(
                100
                * sum(
                    1
                    for item in itens
                    if item[
                        "titulo_exclamacao"
                    ]
                )
                / quantidade,
                1,
            ),

        "percentual_pergunta":
            round(
                100
                * sum(
                    1
                    for item in itens
                    if item[
                        "titulo_pergunta"
                    ]
                )
                / quantidade,
                1,
            ),

        "ganchos":
            dict(
                Counter(
                    item[
                        "gancho"
                    ]
                    for item in itens
                ).most_common()
            ),
    }


# ============================================================
# LINKS / DOMÍNIOS
# ============================================================

_RE_URL = re.compile(
    r"https?://[^\s<>()\[\]{}\"']+",
    flags=re.IGNORECASE,
)

PARAMS_AFILIADO_COMUNS = {
    "tag",
    "aff",
    "aff_id",
    "affiliate",
    "affiliate_id",
    "ref",
    "ref_",
    "referrer",
    "partner",
    "partner_id",
    "utm_source",
    "utm_medium",
}


def limpar_url(url):
    return (
        url.rstrip(
            ".,;:!?)]}>"
        )
    )


def extrair_links(texto):
    return [
        limpar_url(url)
        for url in _RE_URL.findall(texto or "")
    ]


def analisar_link(url):
    try:
        parsed = urlparse(url)
    except Exception:
        return None

    dominio = (
        parsed.hostname
        or ""
    ).lower()

    if dominio.startswith("www."):
        dominio = dominio[4:]

    params = {
        chave.lower()
        for chave, _ in parse_qsl(
            parsed.query,
            keep_blank_values=True,
        )
    }

    indicadores = sorted(
        params.intersection(
            PARAMS_AFILIADO_COMUNS
        )
    )

    return {
        "dominio": dominio,
        "possiveis_indicadores_afiliado": indicadores,
    }


# ============================================================
# HORÁRIO
# ============================================================

def interpretar_timestamp(valor):
    if not valor:
        return None

    if isinstance(valor, datetime):
        return valor

    texto = str(valor).strip()

    candidatos = [
        texto,
        texto.replace("Z", "+00:00"),
    ]

    for candidato in candidatos:
        try:
            return datetime.fromisoformat(candidato)
        except ValueError:
            pass

    return None


# ============================================================
# CTA / FORMATO
# ============================================================

def classificar_cta(texto):
    t = normalizar_texto(texto)

    encontrados = []

    mapa = {
        "ver_oferta": [
            "ver oferta",
            "veja a oferta",
        ],
        "comprar": [
            "comprar",
            "compre",
        ],
        "aproveitar": [
            "aproveite",
            "aproveitar",
        ],
        "link": [
            "link:",
            "acesse",
            "confira",
        ],
    }

    for nome, termos in mapa.items():
        if any(
            termo in t
            for termo in termos
        ):
            encontrados.append(nome)

    return encontrados


# ============================================================
# ANÁLISE INDIVIDUAL EM MEMÓRIA
# ============================================================

def analisar_promocao(item):
    registro = normalizar_registro(
        item
    )

    texto = registro[
        "texto"
    ]

    texto = limpar_ruido_interface(
        texto
    )

    if (
        not texto
        or not parece_promocao(
            texto
        )
    ):
        return None

    titulo = (
        extrair_titulo_promocao(
            texto
        )
        or ""
    )

    precos = extrair_precos_produto(
        texto
    )

    percentuais = extrair_percentuais(
        texto
    )

    cupons = extrair_cupons(
        texto
    )

    links = extrair_links(
        texto
    )

    dominios = []
    indicadores_afiliado = []

    for url in links:
        info = analisar_link(
            url
        )

        if not info:
            continue

        dominio = info[
            "dominio"
        ]

        if dominio:
            dominios.append(
                dominio
            )

        indicadores_afiliado.extend(
            info[
                "possiveis_indicadores_afiliado"
            ]
        )

    marketplace = detectar_marketplace(
        texto,
        dominios=dominios,
    )

    timestamp = interpretar_timestamp(
        registro[
            "timestamp"
        ]
    )

    linhas = [
        linha.strip()
        for linha in texto.splitlines()
        if linha.strip()
    ]

    nome_produto = extrair_nome_produto(
        texto
    )

    if _nome_produto_parece_cupom(
        nome_produto
    ):
        nome_produto = None

    tipo_conteudo = classificar_tipo_conteudo(
        titulo=titulo,
        texto=texto,
        nome_produto=nome_produto,
        cupons=cupons,
    )

    # Em post puro de cupom, "CUPOM MERCADO LIVRE"
    # não deve virar produto.
    if (
        tipo_conteudo
        == "cupom_marketplace"
        and _nome_produto_parece_cupom(
            nome_produto
        )
    ):
        nome_produto = None

    compra_minima = extrair_compra_minima(
        texto
    )

    if (
        compra_minima is not None
        and compra_minima in precos
    ):
        precos = list(
            precos
        )

        precos.remove(
            compra_minima
        )

    validade_cupom = classificar_validade_cupom(
        texto
    )

    return {
        "nome_produto":
            nome_produto,

        "tipo_conteudo":
            tipo_conteudo,

        "marketplace":
            marketplace,

        "dia_calendario":
            timestamp.date().isoformat()
            if timestamp
            else None,

        "titulo_palavras":
            contar_palavras(
                titulo
            ),

        "titulo_emojis":
            contar_emojis(
                titulo
            ),

        "titulo_maiusculas":
            proporcao_maiusculas(
                titulo
            ),

        "titulo_exclamacao":
            "!" in titulo,

        "titulo_pergunta":
            "?" in titulo,

        "gancho":
            classificar_gancho(
                titulo
            ),

        "quantidade_linhas":
            len(
                linhas
            ),

        "quantidade_palavras_corpo":
            contar_palavras(
                texto
            ),

        "precos":
            precos,

        "percentuais":
            percentuais,

        "tem_cupom":
            bool(
                re.search(
                    r"\bcupom\b",
                    normalizar_texto(
                        texto
                    ),
                )
                or cupons
            ),

        "cupons":
            cupons,

        "compra_minima":
            compra_minima,

        "validade_cupom":
            validade_cupom,

        "dominios":
            dominios,

        "quantidade_links":
            len(
                links
            ),

        "indicadores_afiliado":
            indicadores_afiliado,

        "ctas":
            classificar_cta(
                texto
            ),

        "hora":
            timestamp.hour
            if timestamp
            else None,

        "dia_semana":
            timestamp.weekday()
            if timestamp
            else None,
    }



# ============================================================
# DEDUPLICAÇÃO MULTIFONTE
# ============================================================

def _plataforma_registro(item):
    if isinstance(item, dict):
        return str(item.get("plataforma") or "").strip().lower()
    return ""


def _timestamp_registro(item):
    registro = normalizar_registro(item)
    return interpretar_timestamp(registro.get("timestamp"))


def _produto_chave(analisado):
    return normalizar_texto(analisado.get("nome_produto") or "").strip()


def _precos_chave(analisado):
    return {
        round(float(valor), 2)
        for valor in analisado.get("precos", [])
        if isinstance(valor, (int, float))
    }


def _cupons_chave(analisado):
    return {
        normalizar_texto(cupom).replace(" ", "").upper()
        for cupom in analisado.get("cupons", [])
        if str(cupom or "").strip()
    }


def _marketplace_chave(analisado):
    return normalizar_texto(analisado.get("marketplace") or "").strip()


def _tempo_compativel(item_a, item_b, janela_minutos):
    ta = _timestamp_registro(item_a)
    tb = _timestamp_registro(item_b)

    if ta is None or tb is None:
        return None

    diferenca = abs((ta - tb).total_seconds())
    return diferenca <= (janela_minutos * 60)


def _mesma_promocao_entre_fontes(
    item_a,
    analisado_a,
    item_b,
    analisado_b,
    janela_minutos=45,
):
    """Deduplica somente entre plataformas diferentes."""

    fonte_a = _plataforma_registro(item_a)
    fonte_b = _plataforma_registro(item_b)

    if not fonte_a or not fonte_b or fonte_a == fonte_b:
        return False

    marketplace_a = _marketplace_chave(analisado_a)
    marketplace_b = _marketplace_chave(analisado_b)

    marketplace_compativel = (
        not marketplace_a
        or not marketplace_b
        or marketplace_a == "nao identificado"
        or marketplace_b == "nao identificado"
        or marketplace_a == marketplace_b
    )

    if not marketplace_compativel:
        return False

    produto_a = _produto_chave(analisado_a)
    produto_b = _produto_chave(analisado_b)
    precos_a = _precos_chave(analisado_a)
    precos_b = _precos_chave(analisado_b)
    cupons_a = _cupons_chave(analisado_a)
    cupons_b = _cupons_chave(analisado_b)
    tempo = _tempo_compativel(item_a, item_b, janela_minutos)

    # Promoção de produto espelhada.
    if produto_a and produto_b and produto_a == produto_b:
        preco_compativel = bool(precos_a & precos_b)
        cupom_compativel = bool(cupons_a & cupons_b)

        if tempo is True:
            return (
                preco_compativel
                or cupom_compativel
                or (
                    not precos_a
                    and not precos_b
                    and not cupons_a
                    and not cupons_b
                )
            )

        if tempo is None:
            mesmos_precos = bool(precos_a) and precos_a == precos_b
            mesmos_cupons = bool(cupons_a) and cupons_a == cupons_b
            return mesmos_precos or mesmos_cupons

        return False

    # Post puro de cupom espelhado.
    tipo_a = analisado_a.get("tipo_conteudo")
    tipo_b = analisado_b.get("tipo_conteudo")

    if (
        tipo_a == "cupom_marketplace"
        and tipo_b == "cupom_marketplace"
        and cupons_a
        and cupons_b
        and bool(cupons_a & cupons_b)
    ):
        if tempo is True:
            return True
        if tempo is None:
            return cupons_a == cupons_b

    return False


def _qualidade_para_dedup(item, analisado):
    """Escolhe a cópia mais rica apenas para montar o resumo final."""
    registro = normalizar_registro(item)
    texto = str(registro.get("texto") or "")

    return (
        4 * bool(analisado.get("nome_produto"))
        + 2 * len(analisado.get("precos", []))
        + 2 * len(analisado.get("cupons", []))
        + len(analisado.get("dominios", []))
        + bool(_timestamp_registro(item))
        + min(len(texto), 500) / 500
    )


def deduplicar_promocoes_multifonte(mensagens, janela_minutos=45):
    """
    Remove espelhamentos entre Telegram e WhatsApp somente em RAM.

    Repetições dentro da mesma plataforma continuam contando.
    Nenhuma mensagem completa, identidade ou fingerprint é salva.
    """
    validos = []
    por_fonte = Counter()

    for item in mensagens:
        analisado = analisar_promocao(item)
        if not analisado:
            continue

        fonte = _plataforma_registro(item) or "nao_identificada"
        por_fonte[fonte] += 1
        validos.append({
            "item": item,
            "analisado": analisado,
            "fonte": fonte,
        })

    mantidos = []
    duplicatas = 0
    pares_fontes = Counter()

    for atual in validos:
        indice_duplicado = None

        for indice, existente in enumerate(mantidos):
            if _mesma_promocao_entre_fontes(
                atual["item"],
                atual["analisado"],
                existente["item"],
                existente["analisado"],
                janela_minutos=janela_minutos,
            ):
                indice_duplicado = indice
                break

        if indice_duplicado is None:
            mantidos.append(atual)
            continue

        duplicatas += 1
        existente = mantidos[indice_duplicado]
        par = tuple(sorted({atual["fonte"], existente["fonte"]}))
        if len(par) == 2:
            pares_fontes[" + ".join(par)] += 1

        if _qualidade_para_dedup(
            atual["item"], atual["analisado"]
        ) > _qualidade_para_dedup(
            existente["item"], existente["analisado"]
        ):
            mantidos[indice_duplicado] = atual

    unicos = [registro["item"] for registro in mantidos]
    quantidade_validas = len(validos)

    relatorio = {
        "observacoes_validas": quantidade_validas,
        "promocoes_unicas": len(unicos),
        "duplicatas_entre_plataformas": duplicatas,
        "percentual_duplicado": round(
            (100 * duplicatas / quantidade_validas)
            if quantidade_validas
            else 0,
            2,
        ),
        "por_fonte": dict(sorted(por_fonte.items())),
        "pares_de_fontes": dict(pares_fontes.most_common()),
        "janela_minutos": janela_minutos,
        "criterio": (
            "Deduplicação apenas entre plataformas diferentes, usando "
            "produto/cupom, marketplace, preço e proximidade de horário. "
            "Repetições dentro da mesma plataforma continuam contando."
        ),
    }

    return unicos, relatorio


def gerar_resumo_multifonte(mensagens, janela_minutos=45):
    unicos, relatorio = deduplicar_promocoes_multifonte(
        mensagens,
        janela_minutos=janela_minutos,
    )

    resumo = gerar_resumo_agregado(unicos)
    resumo["deduplicacao_multifonte"] = relatorio
    return resumo


# ============================================================
# PRODUTOS / REPETIÇÃO
# ============================================================

TERMOS_PROMO_GENERICOS = {
    "oferta",
    "ofertas",
    "promo",
    "promocao",
    "promocao",
    "desconto",
    "cupom",
    "achado",
    "achadinho",
    "radar",
    "corre",
    "agora",
    "olha",
    "isso",
    "apareceu",
    "imperdivel",
    "imperdivel",
    "aproveite",
    "comprar",
    "compre",
    "ver",
    "confira",
    "link",
    "por",
    "de",
    "off",
}

STOPWORDS_PRODUTO = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas",
    "de", "da", "do", "das", "dos", "com", "sem", "para",
    "pra", "por", "no", "na", "nos", "nas", "em", "e",
    "ou", "the", "and", "for",
}


def limpar_linha_produto(linha):
    texto = linha or ""

    texto = _RE_URL.sub(" ", texto)
    texto = _RE_PRECO.sub(" ", texto)
    texto = _RE_PERCENTUAL.sub(" ", texto)
    texto = re.sub(
        r"[*_~`>#|•·✓✅🔥🚨⚡💥💸🛒🎯👀👉]+",
        " ",
        texto,
    )

    texto = normalizar_texto(texto)

    texto = re.sub(
        r"\b(?:cupom|codigo|use|por|de|off|desconto)\b"
        r"\s*[:\-]?\s*[a-z0-9_\-]*",
        " ",
        texto,
        flags=re.IGNORECASE,
    )

    texto = re.sub(
        r"[^a-z0-9à-ÿ+\-/. ]+",
        " ",
        texto,
        flags=re.IGNORECASE,
    )

    texto = re.sub(
        r"\s+",
        " ",
        texto,
    ).strip()

    palavras = [
        p
        for p in texto.split()
        if p not in TERMOS_PROMO_GENERICOS
    ]

    return " ".join(palavras).strip()


def _linha_parece_metadado(linha):
    t = normalizar_texto(
        linha
    ).strip(
        "*_~`#>• "
    )

    if not t:
        return True

    if linha_ruido_interface(
        linha
    ):
        return True

    if linha_cta_generica(
        linha
    ):
        return True

    if "http://" in t or "https://" in t:
        return True

    if re.search(
        r"r\$\s*\d",
        t,
    ):
        return True

    if re.search(
        r"\b\d{1,3}\s*%\b",
        t,
    ):
        return True

    prefixos_nao_produto = (
        "cupom",
        "cupons",
        "codigo",
        "use ",
        "por:",
        "de:",
        "ver oferta",
        "comprar",
        "aproveite",
        "link",
        "frete",
        "valido",
        "validade",
        "somente hoje",
        "so hoje",
        "ate hoje",
        "resgate ",
        "resgatar ",
        "pegue ",
        "clique ",
        "confira ",
        "acesse ",
        "garanta ",
        "somente para assinantes",
        "exclusivo para assinantes",
        "apenas para assinantes",
        "para assinantes",
        "loja no anuncio",
        "beneficio ",
        "benefícios ",
        "beneficios ",
    )

    if t.startswith(
        prefixos_nao_produto
    ):
        return True

    # Ruídos conhecidos de interface/anúncio incorporado.
    # O Telegram pode usar apóstrofo curvo em "AdWhat’s this".
    # Normalizamos pontuação para espaços antes de comparar.
    t_chave = re.sub(
        r"[^a-z0-9à-ÿ]+",
        " ",
        t,
        flags=re.IGNORECASE,
    )

    t_chave = re.sub(
        r"\s+",
        " ",
        t_chave,
    ).strip()

    ruido_ui = {
        "adwhat s this",
        "what s this",
        "advertisement",
        "anuncio",
        "publicidade",
    }

    if t_chave in ruido_ui:
        return True

    if t_chave.startswith(
        (
            "adwhat ",
            "advertisement ",
            "publicidade ",
        )
    ):
        return True

    return False


def extrair_nome_produto(texto):
    """
    Heurística local:
    procura uma linha curta com cara de nome/modelo de produto,
    ignorando preço, cupom, link e chamadas promocionais.

    Não usa IA externa e não salva a mensagem original.
    """

    linhas = [
        linha.strip()
        for linha in (texto or "").splitlines()
        if linha.strip()
    ]

    candidatos = []

    for indice, linha in enumerate(linhas[:8]):
        if _linha_parece_metadado(linha):
            continue

        limpo = limpar_linha_produto(linha)

        if not limpo:
            continue

        palavras = limpo.split()

        if len(palavras) < 2 or len(palavras) > 18:
            continue

        # Linha totalmente genérica/hype não serve como produto.
        relevantes = [
            p
            for p in palavras
            if p not in TERMOS_PROMO_GENERICOS
            and p not in STOPWORDS_PRODUTO
        ]

        if len(relevantes) < 2:
            continue

        pontos = 0

        # Linhas logo após um título chamativo costumam carregar o produto.
        if indice in (1, 2):
            pontos += 3

        # Números/modelos ajudam a identificar produto.
        if any(
            any(c.isdigit() for c in p)
            for p in palavras
        ):
            pontos += 2

        # Nome não muito longo tende a ser produto.
        if 2 <= len(palavras) <= 10:
            pontos += 2

        # Penaliza frases genéricas.
        if any(
            termo in normalizar_texto(linha)
            for termo in [
                "olha isso",
                "achadinho",
                "no radar",
                "corre",
                "aproveite",
                "resgate aqui",
                "pegue aqui",
                "clique aqui",
                "compre aqui",
                "confira aqui",
                "acesse aqui",
            ]
        ):
            pontos -= 8

        candidatos.append(
            (
                pontos,
                -indice,
                limpo,
            )
        )

    if not candidatos:
        return None

    candidatos.sort(
        reverse=True
    )

    return candidatos[0][2]


def tokens_produto(nome):
    tokens = []

    for token in re.findall(
        r"[a-z0-9à-ÿ]+",
        normalizar_texto(nome),
        flags=re.IGNORECASE,
    ):
        if token in STOPWORDS_PRODUTO:
            continue

        if token in TERMOS_PROMO_GENERICOS:
            continue

        if len(token) <= 1:
            continue

        tokens.append(token)

    return set(tokens)


def similaridade_produto(a, b):
    ta = tokens_produto(a)
    tb = tokens_produto(b)

    if not ta or not tb:
        return 0.0

    inter = len(
        ta.intersection(tb)
    )

    menor = min(
        len(ta),
        len(tb),
    )

    if menor == 0:
        return 0.0

    return inter / menor


def agrupar_produtos(registros):
    """
    Agrupa variações simples do mesmo produto por sobreposição de tokens.
    Ex.: "iphone 15 128gb preto" e "iphone 15 128gb".
    """

    grupos = []

    for registro in registros:
        nome = registro.get(
            "nome_produto"
        )

        if not nome:
            continue

        melhor = None
        melhor_sim = 0.0

        for grupo in grupos:
            sim = similaridade_produto(
                nome,
                grupo["nome_referencia"],
            )

            if sim > melhor_sim:
                melhor_sim = sim
                melhor = grupo

        if melhor is not None and melhor_sim >= 0.75:
            grupo = melhor

        else:
            grupo = {
                "nome_referencia": nome,
                "nomes": Counter(),
                "ocorrencias": 0,
                "dias": set(),
                "horas": Counter(),
                "precos": [],
                "com_cupom": 0,
                "dominios": Counter(),
            }

            grupos.append(
                grupo
            )

        grupo["nomes"][nome] += 1
        grupo["ocorrencias"] += 1

        dia = registro.get(
            "dia_calendario"
        )

        if dia:
            grupo["dias"].add(
                dia
            )

        hora = registro.get(
            "hora"
        )

        if hora is not None:
            grupo["horas"][hora] += 1

        grupo["precos"].extend(
            registro.get(
                "precos",
                [],
            )
        )

        if registro.get(
            "tem_cupom"
        ):
            grupo["com_cupom"] += 1

        for dominio in registro.get(
            "dominios",
            [],
        ):
            grupo["dominios"][dominio] += 1

    saida = []

    for grupo in grupos:
        nomes_ordenados = sorted(
            grupo["nomes"].items(),
            key=lambda item: (
                -item[1],
                -len(item[0]),
                item[0],
            ),
        )

        nome_canonico = (
            nomes_ordenados[0][0]
            if nomes_ordenados
            else grupo["nome_referencia"]
        )

        precos = grupo["precos"]

        saida.append(
            {
                "produto":
                    nome_canonico,

                "ocorrencias":
                    grupo["ocorrencias"],

                "dias_distintos":
                    len(
                        grupo["dias"]
                    ),

                "com_cupom":
                    grupo["com_cupom"],

                "preco_medio":
                    round(
                        statistics.fmean(
                            precos
                        ),
                        2,
                    )
                    if precos
                    else None,

                "menor_preco":
                    min(precos)
                    if precos
                    else None,

                "maior_preco":
                    max(precos)
                    if precos
                    else None,

                "dominios":
                    dict(
                        grupo["dominios"].most_common(5)
                    ),

                "horarios_mais_comuns":
                    {
                        f"{hora:02d}:00":
                            qtd
                        for hora, qtd
                        in grupo["horas"].most_common(5)
                    },
            }
        )

    saida.sort(
        key=lambda item: (
            -item["ocorrencias"],
            -item["dias_distintos"],
            item["produto"],
        )
    )

    return saida


def analisar_produto_ancora(produtos):
    """
    Identifica o produto mais recorrente no material coletado.

    Isso é um PROXY de prioridade/promovibilidade.
    Não prova venda real, conversão ou faturamento.
    """

    if not produtos:
        return None

    melhor = produtos[0].copy()

    melhor["interpretacao"] = (
        "Produto mais recorrente no material coletado. "
        "A repetição pode indicar que o grupo considera a oferta "
        "forte ou recorrente, mas não prova que seja o item mais vendido."
    )

    return melhor



# ============================================================
# RESUMO AGREGADO
# ============================================================

def gerar_resumo_agregado(mensagens):
    analisados = []

    for item in mensagens:
        analisado = analisar_promocao(item)

        if analisado:
            analisados.append(analisado)

    agora = datetime.now().isoformat(
        timespec="seconds"
    )

    if not analisados:
        return {
            "quantidade_promocoes": 0,
            "tipos_conteudo": {},
            "marketplaces": {},
            "produtos": {
                "produtos_mais_repetidos": [],
                "candidato_produto_ancora": None,
            },
            "titulos": {},
            "precos": {},
            "cupons": {
                "posts_com_cupom": 0,
                "posts_so_de_cupom": 0,
                "percentual_promocoes_com_cupom": 0,
                "codigos_mais_frequentes": {},
                "codigos_por_marketplace": {},
                "titulos_posts_de_cupom": {},
                "titulos_cupom_por_marketplace": {},
                "posts_com_compra_minima": 0,
                "compra_minima_media": None,
                "validade_informada": {},
            },
            "links": {},
            "horarios": {},
            "estrutura": {},
            "gerado_em": agora,
        }

    quantidade = len(
        analisados
    )

    titulo_palavras = [
        x["titulo_palavras"]
        for x in analisados
    ]

    titulo_emojis = [
        x["titulo_emojis"]
        for x in analisados
    ]

    titulo_maiusculas = [
        x["titulo_maiusculas"]
        for x in analisados
    ]

    ganchos = Counter(
        x["gancho"]
        for x in analisados
    )

    todos_precos = [
        preco
        for x in analisados
        for preco in x["precos"]
    ]

    todos_percentuais = [
        percentual
        for x in analisados
        for percentual in x["percentuais"]
    ]

    todos_cupons = Counter(
        cupom
        for x in analisados
        for cupom in x["cupons"]
    )

    dominios = Counter(
        dominio
        for x in analisados
        for dominio in x["dominios"]
    )

    indicadores_afiliado = Counter(
        indicador
        for x in analisados
        for indicador in x["indicadores_afiliado"]
    )

    ctas = Counter(
        cta
        for x in analisados
        for cta in x["ctas"]
    )

    horas = Counter(
        x["hora"]
        for x in analisados
        if x["hora"] is not None
    )

    dias = Counter(
        x["dia_semana"]
        for x in analisados
        if x["dia_semana"] is not None
    )

    nomes_dias = {
        0: "segunda",
        1: "terca",
        2: "quarta",
        3: "quinta",
        4: "sexta",
        5: "sabado",
        6: "domingo",
    }

    produtos_agrupados = agrupar_produtos(
        analisados
    )

    produto_ancora = analisar_produto_ancora(
        produtos_agrupados
    )

    tipos_conteudo = Counter(
        x["tipo_conteudo"]
        for x in analisados
    )

    por_marketplace = Counter(
        x["marketplace"]
        for x in analisados
        if x["marketplace"]
        != "Nao identificado"
    )

    posts_cupom = [
        x
        for x in analisados
        if x["tem_cupom"]
    ]

    posts_cupom_marketplace = [
        x
        for x in analisados
        if x["tipo_conteudo"]
        == "cupom_marketplace"
    ]

    cupons_por_marketplace = {}

    for item in posts_cupom:
        marketplace = item[
            "marketplace"
        ]

        if marketplace not in cupons_por_marketplace:
            cupons_por_marketplace[
                marketplace
            ] = Counter()

        for cupom in item[
            "cupons"
        ]:
            cupons_por_marketplace[
                marketplace
            ][
                cupom
            ] += 1

    cupons_por_marketplace = {
        marketplace:
            dict(
                contador.most_common(
                    20
                )
            )
        for marketplace, contador
        in sorted(
            cupons_por_marketplace.items()
        )
    }

    titulos_cupom_por_marketplace = {}

    marketplaces_cupom = sorted(
        {
            item["marketplace"]
            for item in posts_cupom_marketplace
        }
    )

    for marketplace in marketplaces_cupom:
        subconjunto = [
            item
            for item in posts_cupom_marketplace
            if item["marketplace"]
            == marketplace
        ]

        titulos_cupom_por_marketplace[
            marketplace
        ] = resumo_titulos_subset(
            subconjunto
        )

    compras_minimas = [
        x["compra_minima"]
        for x in posts_cupom
        if x["compra_minima"]
        is not None
    ]

    validade_cupons = Counter(
        tipo
        for x in posts_cupom
        for tipo in x[
            "validade_cupom"
        ]
    )

    return {
        "quantidade_promocoes":
            quantidade,

        "tipos_conteudo":
            dict(
                tipos_conteudo.most_common()
            ),

        "marketplaces":
            dict(
                por_marketplace.most_common()
            ),

        "produtos": {
            "produtos_mais_repetidos":
                produtos_agrupados[:20],

            "candidato_produto_ancora":
                produto_ancora,

            "observacao":
                (
                    "Repetição mostra frequência de promoção, "
                    "não venda real. Para afirmar 'mais vendido', "
                    "seriam necessários dados de conversão/pedidos."
                ),
        },

        "titulos": {
            "media_palavras":
                round(
                    statistics.fmean(
                        titulo_palavras
                    ),
                    2,
                ),

            "media_emojis":
                round(
                    statistics.fmean(
                        titulo_emojis
                    ),
                    2,
                ),

            "media_maiusculas":
                round(
                    statistics.fmean(
                        titulo_maiusculas
                    ),
                    3,
                ),

            "percentual_exclamacao":
                round(
                    100
                    * sum(
                        1
                        for x in analisados
                        if x["titulo_exclamacao"]
                    )
                    / quantidade,
                    1,
                ),

            "percentual_pergunta":
                round(
                    100
                    * sum(
                        1
                        for x in analisados
                        if x["titulo_pergunta"]
                    )
                    / quantidade,
                    1,
                ),

            "ganchos":
                dict(
                    ganchos.most_common()
                ),
        },

        "precos": {
            "promocoes_com_preco":
                sum(
                    1
                    for x in analisados
                    if x["precos"]
                ),

            "quantidade_valores_encontrados":
                len(
                    todos_precos
                ),

            "media":
                round(
                    statistics.fmean(
                        todos_precos
                    ),
                    2,
                )
                if todos_precos
                else None,

            "mediana":
                round(
                    statistics.median(
                        todos_precos
                    ),
                    2,
                )
                if todos_precos
                else None,

            "menor":
                min(
                    todos_precos
                )
                if todos_precos
                else None,

            "maior":
                max(
                    todos_precos
                )
                if todos_precos
                else None,

            "percentuais_desconto_encontrados":
                len(
                    todos_percentuais
                ),

            "desconto_percentual_medio":
                round(
                    statistics.fmean(
                        todos_percentuais
                    ),
                    2,
                )
                if todos_percentuais
                else None,
        },

        "cupons": {
            "posts_com_cupom":
                len(
                    posts_cupom
                ),

            "posts_so_de_cupom":
                len(
                    posts_cupom_marketplace
                ),

            "percentual_promocoes_com_cupom":
                round(
                    100
                    * len(
                        posts_cupom
                    )
                    / quantidade,
                    1,
                ),

            "codigos_mais_frequentes":
                dict(
                    todos_cupons.most_common(
                        30
                    )
                ),

            "codigos_por_marketplace":
                cupons_por_marketplace,

            "titulos_posts_de_cupom":
                resumo_titulos_subset(
                    posts_cupom_marketplace
                ),

            "titulos_cupom_por_marketplace":
                titulos_cupom_por_marketplace,

            "posts_com_compra_minima":
                len(
                    compras_minimas
                ),

            "compra_minima_media":
                round(
                    statistics.fmean(
                        compras_minimas
                    ),
                    2,
                )
                if compras_minimas
                else None,

            "validade_informada":
                dict(
                    validade_cupons.most_common()
                ),

            "observacao":
                (
                    "Código, desconto, compra mínima e validade "
                    "são extraídos do texto observado. Antes de "
                    "publicar, o bot ainda deve validar o cupom "
                    "na fonte oficial/checkout quando possível."
                ),
        },

        "links": {
            "quantidade_links":
                sum(
                    x["quantidade_links"]
                    for x in analisados
                ),

            "dominios_mais_usados":
                dict(
                    dominios.most_common(
                        30
                    )
                ),

            "possiveis_parametros_afiliado":
                dict(
                    indicadores_afiliado.most_common()
                ),

            "ctas":
                dict(
                    ctas.most_common()
                ),

            "observacao":
                (
                    "Domínio ou parâmetro de URL pode indicar "
                    "uso promocional/afiliado, mas não prova "
                    "vínculo de afiliação por si só."
                ),
        },

        "horarios": {
            "mensagens_com_horario":
                sum(
                    horas.values()
                ),

            "por_hora":
                {
                    f"{hora:02d}:00":
                        horas.get(
                            hora,
                            0,
                        )
                    for hora in range(
                        24
                    )
                    if horas.get(
                        hora,
                        0,
                    ) > 0
                },

            "por_dia_semana":
                {
                    nomes_dias[dia]:
                        dias.get(
                            dia,
                            0,
                        )
                    for dia in range(
                        7
                    )
                    if dias.get(
                        dia,
                        0,
                    ) > 0
                },
        },

        "estrutura": {
            "media_linhas":
                round(
                    statistics.fmean(
                        x["quantidade_linhas"]
                        for x in analisados
                    ),
                    2,
                ),

            "media_palavras_mensagem":
                round(
                    statistics.fmean(
                        x[
                            "quantidade_palavras_corpo"
                        ]
                        for x in analisados
                    ),
                    2,
                ),
        },

        "gerado_em":
            agora,
    }


# ============================================================
# JSON / MULTIFONTE
# ============================================================

def _salvar_json(caminho, dados):
    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    caminho.write_text(
        json.dumps(
            dados,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def _ler_json(caminho):
    if not caminho.exists():
        return None

    try:
        return json.loads(
            caminho.read_text(
                encoding="utf-8"
            )
        )
    except Exception:
        return None


def salvar_resumo_agregado(
    resumo,
    fonte=None,
):
    """
    Salva resumo estruturado por plataforma.

    O resumo combinado, por enquanto, preserva os dois
    relatórios completos lado a lado. Isso evita perder
    detalhes e evita médias incorretas entre versões.
    """

    if fonte is None:
        _salvar_json(
            ARQUIVO_SAIDA,
            resumo,
        )

        return resumo

    fonte = str(fonte).strip().lower()

    if fonte not in ARQUIVOS_FONTE:
        raise ValueError(
            "Fonte inválida. Use "
            "'whatsapp' ou 'telegram'."
        )

    _salvar_json(
        ARQUIVOS_FONTE[fonte],
        resumo,
    )

    combinado = {
        "fontes": {},
        "gerado_em":
            datetime.now().isoformat(
                timespec="seconds"
            ),
    }

    for nome, caminho in ARQUIVOS_FONTE.items():
        dados = _ler_json(caminho)

        if isinstance(dados, dict):
            combinado["fontes"][
                nome
            ] = dados

    _salvar_json(
        ARQUIVO_SAIDA,
        combinado,
    )

    return combinado


def salvar_resumo_multifonte(resumo_multifonte):
    """Salva o combinado deduplicado sem persistir mensagens individuais."""
    combinado = {
        "modo": "multifonte_deduplicado",
        "resumo_deduplicado": resumo_multifonte,
        "fontes": {},
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
    }

    for nome, caminho in ARQUIVOS_FONTE.items():
        dados = _ler_json(caminho)
        if isinstance(dados, dict):
            combinado["fontes"][nome] = dados

    _salvar_json(ARQUIVO_SAIDA, combinado)
    return combinado


# ============================================================
# TESTE LOCAL
# ============================================================

def executar_teste():
    mensagens_teste = [
        {
            "texto": (
                "*MONITOR NO RADAR*\n"
                "Monitor LG UltraGear 24GN60R\n"
                "Por: R$ 899,00\n"
                "Cupom: GAMER100\n"
                "https://amazon.com.br/exemplo"
            ),
            "timestamp": "2026-09-17T15:03:00",
            "plataforma": "telegram",
        },
        {
            "texto": (
                "*MONITOR NO RADAR*\n"
                "Monitor LG UltraGear 24GN60R\n"
                "Por: R$ 899,00\n"
                "Cupom: GAMER100\n"
                "https://amazon.com.br/exemplo2"
            ),
            "timestamp": "2026-09-17T15:05:00",
            "plataforma": "whatsapp",
        },
        {
            "texto": (
                "*AIR FRYER NO RADAR*\n"
                "Air Fryer Mondial 4L\n"
                "R$ 299,90\n"
                "https://mercadolivre.com.br/produto"
            ),
            "timestamp": "2026-09-17T21:30:00",
            "plataforma": "telegram",
        },
        {
            "texto": (
                "*AIR FRYER DE NOVO*\n"
                "Air Fryer Mondial 4L\n"
                "R$ 299,90\n"
                "https://mercadolivre.com.br/produto"
            ),
            "timestamp": "2026-09-17T23:10:00",
            "plataforma": "telegram",
        },
        {
            "texto": (
                "*CUPOM SHOPEE*\n"
                "Cupom: SHOPEE100AF\n"
                "20% OFF\n"
                "https://s.shopee.com.br/exemplo"
            ),
            "timestamp": "2026-09-17T12:00:00",
            "plataforma": "telegram",
        },
        {
            "texto": (
                "*CUPOM SHOPEE*\n"
                "Cupom: SHOPEE100AF\n"
                "20% OFF\n"
                "https://s.shopee.com.br/outro"
            ),
            "timestamp": "2026-09-17T12:02:00",
            "plataforma": "whatsapp",
        },
    ]

    resumo = gerar_resumo_multifonte(
        mensagens_teste,
        janela_minutos=45,
    )

    print("\nCOPY INTELLIGENCE - DEDUP MULTIFONTE\n")
    print(json.dumps({
        "quantidade_promocoes": resumo.get("quantidade_promocoes"),
        "deduplicacao": resumo.get("deduplicacao_multifonte"),
        "produtos": resumo.get("produtos", {}).get(
            "produtos_mais_repetidos", []
        ),
    }, ensure_ascii=False, indent=2))

    dedup = resumo["deduplicacao_multifonte"]
    assert dedup["observacoes_validas"] == 6
    assert dedup["duplicatas_entre_plataformas"] == 2
    assert dedup["promocoes_unicas"] == 4
    assert resumo["quantidade_promocoes"] == 4

    produtos = resumo.get("produtos", {}).get(
        "produtos_mais_repetidos", []
    )
    air = next(
        (
            item
            for item in produtos
            if item.get("produto") == "air fryer mondial 4l"
        ),
        None,
    )
    assert air is not None
    assert air["ocorrencias"] == 2

    print("\n✅ Espelhamento Telegram + WhatsApp foi deduplicado.")
    print("✅ Repetição dentro da mesma plataforma continuou contando.")
    print("✅ Nenhuma mensagem completa ou identidade é salva pela deduplicação.")


if __name__ == "__main__":
    executar_teste()

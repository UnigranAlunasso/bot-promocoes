import os
import re
import unicodedata

from dotenv import load_dotenv
from google import genai
from google.genai import types


# ============================================================
# ADAPTERS OPCIONAIS
# ============================================================

try:
    from grok_adapter import (
        obter_sinal_grok,
        status_grok,
    )

    GROK_ADAPTER_IMPORTADO = True

except ImportError:
    GROK_ADAPTER_IMPORTADO = False

    def status_grok():
        return {
            "ativo": False,
            "tem_chave": False,
            "modo": "indisponivel",
        }

    def obter_sinal_grok(
        termo
    ):
        return {
            "disponivel": False,
            "fonte": "grok",
            "termo": termo,
            "motivo": (
                "grok_adapter.py não foi encontrado."
            ),
            "sinal": None,
        }


try:
    from groq_adapter import (
        gerar_texto_groq,
        status_groq,
    )

    GROQ_ADAPTER_IMPORTADO = True

except ImportError:
    GROQ_ADAPTER_IMPORTADO = False

    def status_groq():
        return {
            "ativo": False,
            "tem_chave": False,
            "modelo": None,
            "modo": "indisponivel",
        }

    def gerar_texto_groq(
        prompt,
        max_tokens=600,
    ):
        raise RuntimeError(
            "groq_adapter.py não foi encontrado."
        )


try:
    from gemini_produto_adapter import (
        analisar_produto as analisar_produto_gemini,
        analise_fallback as analise_produto_fallback,
    )

    GEMINI_PRODUTO_IMPORTADO = True

except ImportError:
    GEMINI_PRODUTO_IMPORTADO = False

    def analise_produto_fallback(
        produto,
        categoria=None
    ):
        return {
            "nome_original": produto,
            "nome_normalizado": produto,
            "marca": None,
            "modelo": None,
            "categoria": categoria,
            "subcategoria": None,
            "caracteristicas": [],
            "fonte": "python_fallback",
        }

    def analisar_produto_gemini(
        produto,
        categoria=None
    ):
        return analise_produto_fallback(
            produto=produto,
            categoria=categoria,
        )


load_dotenv()


# ============================================================
# CONFIGURAÇÕES
# ============================================================

GEMINI_API_KEY = os.getenv(
    "GEMINI_API_KEY"
)

MODELO_GEMINI = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.5-flash-lite",
)

MAX_TENTATIVAS_GEMINI = 3
MAX_TENTATIVAS_GROQ = 3

GANCHO_FALLBACK = (
    "🔥 ACHADINHO NO RADAR!"
)


# ============================================================
# PROVEDORES POR FUNÇÃO
# ============================================================

PROVEDOR_COPY_PADRAO = os.getenv(
    "LLM_COPY_PROVIDER",
    "gemini",
).strip().lower()

ULTIMO_PROVEDOR_COPY = None


def registrar_ultimo_provedor_copy(
    provedor
):
    global ULTIMO_PROVEDOR_COPY

    ULTIMO_PROVEDOR_COPY = provedor


def obter_ultimo_provedor_copy():
    return ULTIMO_PROVEDOR_COPY


PROVEDOR_PRODUTO_PADRAO = os.getenv(
    "LLM_PRODUCT_PROVIDER",
    "gemini",
).strip().lower()


PROVEDOR_TENDENCIA_PADRAO = os.getenv(
    "LLM_TREND_PROVIDER",
    "grok",
).strip().lower()


PROVEDOR_REVISAO_PADRAO = os.getenv(
    "LLM_REVIEW_PROVIDER",
    "claude",
).strip().lower()


# ============================================================
# STATUS DOS PROVEDORES
# ============================================================

def obter_status_provedores():
    status_tendencia = status_grok()

    produto_implementado = (
        (
            PROVEDOR_PRODUTO_PADRAO
            == "gemini"
            and GEMINI_PRODUTO_IMPORTADO
        )
        or PROVEDOR_PRODUTO_PADRAO
        in {
            "python",
            "sem_llm",
            "none",
        }
    )

    return {
        "copy": {
            "provedor":
                PROVEDOR_COPY_PADRAO,

            "implementado":
                (
                    PROVEDOR_COPY_PADRAO
                    in {
                        "gemini",
                        "multi",
                        "python",
                        "sem_llm",
                        "none",
                    }
                    or (
                        PROVEDOR_COPY_PADRAO == "groq"
                        and GROQ_ADAPTER_IMPORTADO
                    )
                ),
        },

        "produto": {
            "provedor":
                PROVEDOR_PRODUTO_PADRAO,

            "implementado":
                produto_implementado,
        },

        "tendencia": {
            "provedor":
                PROVEDOR_TENDENCIA_PADRAO,

            "implementado":
                (
                    GROK_ADAPTER_IMPORTADO
                    and PROVEDOR_TENDENCIA_PADRAO
                    == "grok"
                ),

            "ativo":
                status_tendencia.get(
                    "ativo",
                    False,
                ),
        },

        "revisao": {
            "provedor":
                PROVEDOR_REVISAO_PADRAO,

            "implementado":
                False,
        },
    }


# ============================================================
# CLIENTE GEMINI
# ============================================================

def criar_cliente_gemini():
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY não encontrada no .env"
        )

    return genai.Client(
        api_key=GEMINI_API_KEY
    )


# ============================================================
# COMPATIBILIDADE
# ============================================================

def criar_cliente():
    """
    Mantém compatibilidade com códigos antigos.
    """

    return criar_cliente_gemini()


# ============================================================
# ESCOLHER ESTILO
# ============================================================

def escolher_estilo(
    categoria
):
    categoria = (
        categoria
        or ""
    ).lower()

    if categoria in {
        "tecnologia",
        "games",
    }:
        return "direto"

    if categoria in {
        "moda",
        "beleza",
        "casa",
    }:
        return "contextual"

    if categoria in {
        "automotivo",
        "esporte",
    }:
        return "criativo"

    return "misto"


# ============================================================
# NORMALIZAR TEXTO
# ============================================================

def normalizar_texto(
    texto
):
    texto = (
        texto
        or ""
    ).lower()

    texto = unicodedata.normalize(
        "NFD",
        texto,
    )

    texto = "".join(
        caractere
        for caractere in texto
        if unicodedata.category(
            caractere
        ) != "Mn"
    )

    return texto


# ============================================================
# LIMPAR CHAMADA
# ============================================================

def limpar_chamada(
    chamada
):
    chamada = (
        chamada
        or ""
    ).strip()

    chamada = chamada.strip(
        '"'
    )

    chamada = chamada.strip(
        "'"
    )

    chamada = chamada.strip(
        "*"
    )

    chamada = " ".join(
        chamada.split()
    )

    return chamada


# ============================================================
# EXTRAIR CHAMADA
# ============================================================

def extrair_chamada(
    texto
):
    if not texto:
        return ""

    for linha in texto.splitlines():
        linha = linha.strip()

        if linha.upper().startswith(
            "CHAMADA:"
        ):
            chamada = linha.split(
                ":",
                1,
            )[1].strip()

            return limpar_chamada(
                chamada
            )

    return ""


# ============================================================
# CONTAR PALAVRAS
# ============================================================

def contar_palavras(
    texto
):
    palavras = re.findall(
        r"\b[\wÀ-ÿ]+\b",
        texto or "",
        flags=re.UNICODE,
    )

    return len(
        palavras
    )


# ============================================================
# CONTAR EMOJIS
# ============================================================

def contar_emojis(
    texto
):
    if not texto:
        return 0

    padrao = re.compile(
        "["
        "\U0001F300-\U0001FAFF"
        "\U00002600-\U000027BF"
        "]",
        flags=re.UNICODE,
    )

    return len(
        padrao.findall(
            texto
        )
    )


# ============================================================
# VALIDAR GANCHO
# ============================================================

def validar_chamada(
    chamada
):
    chamada = limpar_chamada(
        chamada
    )

    if not chamada:
        return (
            False,
            "gancho vazio",
        )

    quantidade_palavras = contar_palavras(
        chamada
    )

    if quantidade_palavras > 7:
        return (
            False,
            (
                "gancho possui "
                f"{quantidade_palavras} palavras; "
                "máximo permitido é 7"
            ),
        )

    quantidade_emojis = contar_emojis(
        chamada
    )

    if quantidade_emojis > 2:
        return (
            False,
            "gancho possui mais de 2 emojis",
        )

    texto = normalizar_texto(
        chamada
    )

    termos_bloqueados = [
        "imperdivel",
        "incrivel",
        "sensacional",
        "perfeito",
        "perfeita",
        "baratissimo",
        "baratissima",
        "premium",
        "maravilhoso",
        "maravilhosa",
        "melhor preco",
        "menor preco",
        "menor preco historico",
        "ultimas unidades",
        "esta acabando",
        "corre que acaba",
        "vai acabar",
        "vai esgotar",
        "garantido",
        "garantida",
        "custo beneficio",
        "combina com tudo",
        "mais vendido",
        "mais vendida",
        "novidade",
        "lancamento",
        "sem limite",
        "ilimitado",
        "ilimitada",
        "joga sem limite",
        "internet ilimitada",
        "velocidade garantida",
        "conexao garantida",
        "sinal garantido",
    ]

    for termo in termos_bloqueados:
        if termo in texto:
            return (
                False,
                (
                    "expressão bloqueada: "
                    f"{termo}"
                ),
            )

    palavras_bloqueadas = {
        "nova",
        "novo",
    }

    palavras = set(
        re.findall(
            r"\b[\w]+\b",
            texto,
        )
    )

    bloqueadas = (
        palavras_bloqueadas
        .intersection(
            palavras
        )
    )

    if bloqueadas:
        palavra = sorted(
            bloqueadas
        )[0]

        return (
            False,
            (
                "palavra bloqueada: "
                f"{palavra}"
            ),
        )

    return (
        True,
        "OK",
    )


# ============================================================
# COMPATIBILIDADE
# ============================================================


# ============================================================
# VALIDAR GANCHO COM CONTEXTO DO PRODUTO
# ============================================================

def _tokens_relevantes(texto):
    texto = normalizar_texto(texto)

    tokens = re.findall(
        r"\b[a-z0-9]+\b",
        texto,
    )

    ignorar = {
        "a", "o", "as", "os",
        "um", "uma", "uns", "umas",
        "de", "da", "do", "das", "dos",
        "em", "no", "na", "nos", "nas",
        "por", "para", "com",
        "e", "ou", "que", "se",
        "ao", "aos",
    }

    return {
        token
        for token in tokens
        if token not in ignorar
    }


def validar_chamada_contextual(
    chamada,
    produto,
    categoria=None,
):
    """
    Segunda camada de segurança.

    validar_chamada() cuida da forma e das
    expressões proibidas.

    Esta função tenta impedir que o título
    introduza benefício, uso ou promessa que
    não esteja sustentado pelo nome do produto.
    """

    segura, motivo = validar_chamada(
        chamada
    )

    if not segura:
        return (
            False,
            motivo,
        )

    texto = normalizar_texto(
        chamada
    )

    produto_normalizado = normalizar_texto(
        produto or ""
    )

    frases_risco = [
        "qualquer lugar",
        "todo lugar",
        "em todo lugar",
        "onde quiser",
        "joga livre",
        "jogue livre",
        "navega livre",
        "navegue livre",
        "uso livre",
        "sem limites",
        "sem restricao",
        "sem restricoes",
        "funciona sempre",
        "funciona em qualquer lugar",
        "sinal em qualquer lugar",
    ]

    for frase in frases_risco:
        if frase in texto:
            return (
                False,
                (
                    "afirmação não comprovada pelo "
                    f"produto: {frase}"
                ),
            )

    tokens_produto = _tokens_relevantes(
        produto_normalizado
    )

    tokens_chamada = _tokens_relevantes(
        texto
    )

    genericas_seguras = {
        "achadinho",
        "achado",
        "radar",
        "olha",
        "apareceu",
        "hoje",
        "oferta",
        "promo",
        "promocao",
        "tech",
        "tecnologia",
        "games",
        "game",
        "casa",
        "cozinha",
        "beleza",
        "moda",
        "auto",
        "esporte",
        "esportes",
    }

    equivalencias = set()

    if {
        "internet",
        "starlink",
        "satelite",
    }.intersection(
        tokens_produto
    ):
        equivalencias.update(
            {
                "conexao",
                "satelital",
                "espacial",
                "internet",
                "starlink",
                "satelite",
            }
        )

    if {
        "console",
        "playstation",
        "xbox",
        "controle",
        "gamer",
        "game",
        "jogo",
    }.intersection(
        tokens_produto
    ):
        equivalencias.update(
            {
                "game",
                "games",
                "gamer",
                "jogo",
                "jogos",
            }
        )

    if {
        "bolsa",
        "mochila",
        "carteira",
    }.intersection(
        tokens_produto
    ):
        equivalencias.update(
            {
                "bolsa",
                "look",
                "moda",
            }
        )

    permitidos = (
        tokens_produto
        | genericas_seguras
        | equivalencias
    )

    termos_funcionais_risco = {
        "joga",
        "jogue",
        "jogar",
        "roda",
        "rodar",
        "navega",
        "navegue",
        "navegar",
        "funciona",
        "funcionar",
        "garante",
        "garantir",
        "aguenta",
        "dura",
        "rapido",
        "rapida",
        "veloz",
        "potente",
        "forte",
        "livre",
        "ilimitado",
        "ilimitada",
        "confortavel",
        "resistente",
    }

    for termo in termos_funcionais_risco:
        if (
            termo in tokens_chamada
            and termo not in permitidos
        ):
            return (
                False,
                (
                    "benefício/uso não comprovado "
                    f"pelo produto: {termo}"
                ),
            )

    desconhecidos = (
        tokens_chamada
        - permitidos
    )

    neutras = {
        "chegou",
        "chegando",
        "passando",
        "veio",
        "vem",
        "mais",
        "esse",
        "essa",
        "pra",
        "pro",
        "aqui",
    }

    desconhecidos = (
        desconhecidos
        - neutras
    )

    if len(
        desconhecidos
    ) > 2:
        return (
            False,
            (
                "gancho introduz muitos termos "
                "sem apoio no nome do produto: "
                + ", ".join(
                    sorted(
                        desconhecidos
                    )
                )
            ),
        )

    return (
        True,
        "OK",
    )


def copy_e_segura(
    chamada
):
    segura, _ = validar_chamada(
        chamada
    )

    return segura


# ============================================================
# PROMPT DE COPY
# ============================================================

def montar_prompt_copy(
    produto,
    categoria,
    estilo,
    chamada_rejeitada=None,
    motivo_rejeicao=None,
):
    aviso_tentativa = ""

    if chamada_rejeitada:
        aviso_tentativa = f"""
ATENÇÃO:

O gancho anterior foi rejeitado.

GANCHO REJEITADO:
{chamada_rejeitada}

MOTIVO:
{motivo_rejeicao}

Crie OUTRO gancho.

Não reutilize a expressão rejeitada.
Não tente somente trocar emojis.
Mude de verdade a frase.
"""

    return f"""
Você cria APENAS o gancho inicial de uma mensagem
para um canal brasileiro de promoções.

PRODUTO:
{produto}

CATEGORIA:
{categoria}

ESTILO:
{estilo}

{aviso_tentativa}

ESTILOS:

DIRETO:
- curto
- objetivo
- tecnologia e games
- sem texto desnecessário

CONTEXTUAL:
- relacionado ao tipo de produto
- situação cotidiana curta
- moda, beleza e casa

CRIATIVO:
- humor leve
- frase curta
- personalidade
- sem inventar informações

Crie somente UM GANCHO.

REGRAS:

- português do Brasil
- no máximo 7 palavras
- preferencialmente em MAIÚSCULAS
- no máximo 2 emojis
- chamativo
- natural
- curto
- varie a escrita
- NÃO repita o nome completo do produto
- NÃO escreva uma segunda frase
- NÃO escreva preço
- NÃO escreva link
- NÃO escreva cupom
- use o nome do produto como fonte factual
- NÃO invente um uso para o produto
- NÃO invente benefício ou desempenho
- NÃO prometa que funciona em qualquer lugar
- NÃO associe o produto a games se isso não estiver no nome

NÃO INVENTE:

- desconto
- porcentagem
- preço anterior
- cupom
- parcelamento
- frete
- estoque
- número de vendas
- avaliação
- nota
- disponibilidade
- material
- benefício
- qualidade
- desempenho
- urgência
- se o produto é novo
- se é novidade
- se é lançamento

NÃO USE:

- imperdível
- incrível
- sensacional
- perfeito
- perfeita
- baratíssimo
- baratíssima
- premium
- maravilhoso
- maravilhosa
- melhor preço
- menor preço
- últimas unidades
- está acabando
- corre que acaba
- vai esgotar
- novidade
- lançamento
- novo
- nova

IMPORTANTE:

As palavras NOVO e NOVA são proibidas
mesmo como expressão publicitária.

NÃO AFIRME:

- combina com tudo
- excelente custo-benefício
- resistente
- confortável
- melhor do mercado
- mais vendido
- sem limite
- ilimitado
- ilimitada
- internet ilimitada
- velocidade garantida
- conexão garantida
- sinal garantido

EXEMPLOS DE TOM:

ACHADINHO NO RADAR 🛍️
TECH PASSANDO NO RADAR 💻
OLHA O QUE APARECEU HOJE 👀
MAIS UM PRA COZINHA 🍳
GAMES NO RADAR 🎮

Não copie obrigatoriamente os exemplos.

Responda EXATAMENTE:

CHAMADA: seu gancho
"""


# ============================================================
# GEMINI — COPY
# ============================================================

def _gerar_copy_com_gemini(
    produto,
    categoria,
):
    cliente = criar_cliente_gemini()

    estilo = escolher_estilo(
        categoria
    )

    chamada_rejeitada = None
    motivo_rejeicao = None

    for tentativa in range(
        1,
        MAX_TENTATIVAS_GEMINI + 1,
    ):
        prompt = montar_prompt_copy(
            produto=produto,
            categoria=categoria,
            estilo=estilo,
            chamada_rejeitada=
                chamada_rejeitada,
            motivo_rejeicao=
                motivo_rejeicao,
        )

        resposta = (
            cliente.models.generate_content(
                model=MODELO_GEMINI,
                contents=prompt,
                config=
                    types.GenerateContentConfig(
                        automatic_function_calling=
                            types.AutomaticFunctionCallingConfig(
                                disable=True
                            )
                    ),
            )
        )

        texto = resposta.text

        if not texto:
            raise RuntimeError(
                "Gemini retornou resposta vazia."
            )

        chamada = extrair_chamada(
            texto
        )

        segura, motivo = validar_chamada_contextual(
            chamada=chamada,
            produto=produto,
            categoria=categoria,
        )

        if segura:
            if tentativa > 1:
                print(
                    "✅ Gemini gerou gancho "
                    f"seguro na tentativa "
                    f"{tentativa}."
                )

            return (
                f"CHAMADA: {chamada}"
            )

        print(
            "\n⚠️ Gancho do Gemini rejeitado "
            f"(tentativa {tentativa}/"
            f"{MAX_TENTATIVAS_GEMINI})."
        )

        print(
            "Gancho:",
            chamada or "(vazio)",
        )

        print(
            "Motivo:",
            motivo,
        )

        chamada_rejeitada = (
            chamada
            or "(resposta inválida)"
        )

        motivo_rejeicao = motivo

    raise RuntimeError(
        (
            "Gemini não conseguiu gerar "
            "um gancho seguro após "
            f"{MAX_TENTATIVAS_GEMINI} "
            "tentativas."
        )
    )


# ============================================================
# GROQ — COPY
# ============================================================

def _gerar_copy_com_groq(
    produto,
    categoria,
):
    if not GROQ_ADAPTER_IMPORTADO:
        raise RuntimeError(
            "groq_adapter.py não foi encontrado."
        )

    estilo = escolher_estilo(
        categoria
    )

    chamada_rejeitada = None
    motivo_rejeicao = None

    for tentativa in range(
        1,
        MAX_TENTATIVAS_GROQ + 1,
    ):
        prompt = montar_prompt_copy(
            produto=produto,
            categoria=categoria,
            estilo=estilo,
            chamada_rejeitada=
                chamada_rejeitada,
            motivo_rejeicao=
                motivo_rejeicao,
        )

        texto = gerar_texto_groq(
            prompt,
            max_tokens=600,
        )

        if not texto:
            raise RuntimeError(
                "Groq retornou resposta vazia."
            )

        chamada = extrair_chamada(
            texto
        )

        segura, motivo = validar_chamada_contextual(
            chamada=chamada,
            produto=produto,
            categoria=categoria,
        )

        if segura:
            if tentativa > 1:
                print(
                    "✅ Groq gerou gancho "
                    f"seguro na tentativa "
                    f"{tentativa}."
                )

            return (
                f"CHAMADA: {chamada}"
            )

        print(
            "\n⚠️ Gancho da Groq rejeitado "
            f"(tentativa {tentativa}/"
            f"{MAX_TENTATIVAS_GROQ})."
        )

        print(
            "Gancho:",
            chamada or "(vazio)",
        )

        print(
            "Motivo:",
            motivo,
        )

        chamada_rejeitada = (
            chamada
            or "(resposta inválida)"
        )

        motivo_rejeicao = motivo

    raise RuntimeError(
        (
            "Groq não conseguiu gerar "
            "um gancho seguro após "
            f"{MAX_TENTATIVAS_GROQ} "
            "tentativas."
        )
    )


# ============================================================
# MULTI-IA — GEMINI + GROQ
# ============================================================

def _pontuar_candidato_multi(
    chamada,
    produto,
    categoria,
):
    """
    Pontuação determinística em Python.

    A IA não decide fatos nem publicação.
    O objetivo aqui é escolher, entre títulos já
    validados, o que tem mais relação com o produto
    e menos aparência de frase genérica.
    """

    segura, motivo = validar_chamada_contextual(
        chamada=chamada,
        produto=produto,
        categoria=categoria,
    )

    if not segura:
        return (
            -999,
            motivo,
        )

    tokens_produto = _tokens_relevantes(
        produto
    )

    tokens_chamada = _tokens_relevantes(
        chamada
    )

    palavras_genericas = {
        "achadinho",
        "achado",
        "radar",
        "olha",
        "apareceu",
        "hoje",
        "oferta",
        "promo",
        "promocao",
        "tech",
        "tecnologia",
        "chegou",
        "chegando",
        "passando",
        "mais",
        "esse",
        "essa",
        "aqui",
    }

    sobreposicao = (
        tokens_produto
        .intersection(
            tokens_chamada
        )
    )

    palavras = contar_palavras(
        chamada
    )

    score = 0

    # Recompensa ligação explícita com o produto.
    score += (
        len(sobreposicao)
        * 12
    )

    # Títulos curtos tendem a funcionar melhor como gancho.
    if 2 <= palavras <= 5:
        score += 8

    elif palavras <= 7:
        score += 4

    # Evita escolher uma frase totalmente genérica quando
    # existe outra opção igualmente segura e mais específica.
    termos_nao_genericos = (
        tokens_chamada
        - palavras_genericas
    )

    if not termos_nao_genericos:
        score -= 10

    # Pequeno bônus por citar marca/modelo realmente presente
    # no nome do produto.
    for token in sobreposicao:
        if len(token) >= 5:
            score += 3

    return (
        score,
        "OK",
    )


def _gerar_copy_multi(
    produto,
    categoria,
):
    candidatos = []

    # --------------------------------------------------------
    # GEMINI
    # --------------------------------------------------------

    try:
        resposta_gemini = (
            _gerar_copy_com_gemini(
                produto=produto,
                categoria=categoria,
            )
        )

        chamada_gemini = extrair_chamada(
            resposta_gemini
        )

        score_gemini, motivo_gemini = (
            _pontuar_candidato_multi(
                chamada=chamada_gemini,
                produto=produto,
                categoria=categoria,
            )
        )

        if score_gemini > -999:
            candidatos.append(
                {
                    "provedor": "gemini",
                    "chamada": chamada_gemini,
                    "score": score_gemini,
                }
            )

            print(
                "🤖 Candidato Gemini:",
                chamada_gemini,
                f"| score Python: {score_gemini}",
            )

        else:
            print(
                "⚠️ Candidato Gemini rejeitado:",
                motivo_gemini,
            )

    except Exception as erro:
        print(
            "⚠️ Gemini falhou no modo multi:",
            erro,
        )

    # --------------------------------------------------------
    # GROQ
    # --------------------------------------------------------

    try:
        resposta_groq = (
            _gerar_copy_com_groq(
                produto=produto,
                categoria=categoria,
            )
        )

        chamada_groq = extrair_chamada(
            resposta_groq
        )

        score_groq, motivo_groq = (
            _pontuar_candidato_multi(
                chamada=chamada_groq,
                produto=produto,
                categoria=categoria,
            )
        )

        if score_groq > -999:
            candidatos.append(
                {
                    "provedor": "groq",
                    "chamada": chamada_groq,
                    "score": score_groq,
                }
            )

            print(
                "⚡ Candidato Groq:",
                chamada_groq,
                f"| score Python: {score_groq}",
            )

        else:
            print(
                "⚠️ Candidato Groq rejeitado:",
                motivo_groq,
            )

    except Exception as erro:
        print(
            "⚠️ Groq falhou no modo multi:",
            erro,
        )

    if not candidatos:
        raise RuntimeError(
            "Gemini e Groq não produziram "
            "nenhum candidato seguro."
        )

    # Não há bônus por provedor.
    # Em empate, prioriza:
    # 1) maior score;
    # 2) menos palavras;
    # 3) ordem alfabética do texto, só para tornar
    #    o resultado determinístico.
    candidatos.sort(
        key=lambda item: (
            -item["score"],
            contar_palavras(
                item["chamada"]
            ),
            normalizar_texto(
                item["chamada"]
            ),
        )
    )

    escolhido = candidatos[0]

    registrar_ultimo_provedor_copy(
        escolhido["provedor"]
    )

    print(
        "🏆 Multi-IA escolheu:",
        escolhido["provedor"],
        "|",
        escolhido["chamada"],
    )

    return (
        f"CHAMADA: {escolhido['chamada']}"
    )


# ============================================================
# FALLBACK PYTHON
# ============================================================

def gerar_copy_python():
    """
    Não usa LLM.
    """

    return (
        f"CHAMADA: {GANCHO_FALLBACK}"
    )


# ============================================================
# ROTEADOR CENTRAL DE COPY
# ============================================================

def gerar_copy(
    produto,
    categoria,
    provedor=None,
):
    provedor = (
        provedor
        or PROVEDOR_COPY_PADRAO
        or "gemini"
    ).strip().lower()

    if provedor == "multi":
        try:
            return _gerar_copy_multi(
                produto=produto,
                categoria=categoria,
            )

        except Exception as erro:
            print(
                "\n⚠️ Multi-IA indisponível "
                "para copy."
            )

            print(
                "Motivo:",
                erro,
            )

            print(
                "🐍 Usando fallback Python."
            )

            registrar_ultimo_provedor_copy(
                "python_fallback"
            )

            return gerar_copy_python()

    if provedor == "gemini":
        try:
            resposta = _gerar_copy_com_gemini(
                produto=produto,
                categoria=categoria,
            )

            registrar_ultimo_provedor_copy(
                "gemini"
            )

            return resposta

        except Exception as erro:
            print(
                "\n⚠️ Gemini indisponível "
                "para copy."
            )

            print(
                "Motivo:",
                erro,
            )

            print(
                "🐍 Usando fallback Python."
            )

            registrar_ultimo_provedor_copy(
                "python_fallback"
            )

            return gerar_copy_python()

    if provedor == "groq":
        try:
            resposta = _gerar_copy_com_groq(
                produto=produto,
                categoria=categoria,
            )

            registrar_ultimo_provedor_copy(
                "groq"
            )

            return resposta

        except Exception as erro:
            print(
                "\n⚠️ Groq indisponível "
                "para copy."
            )

            print(
                "Motivo:",
                erro,
            )

            print(
                "🐍 Usando fallback Python."
            )

            registrar_ultimo_provedor_copy(
                "python_fallback"
            )

            return gerar_copy_python()

    if provedor in {
        "python",
        "sem_llm",
        "none",
    }:
        registrar_ultimo_provedor_copy(
            "python_fallback"
        )

        return gerar_copy_python()

    print(
        "\n⚠️ Provedor de copy "
        f"'{provedor}' não implementado."
    )

    print(
        "🐍 Usando fallback Python."
    )

    registrar_ultimo_provedor_copy(
        "python_fallback"
    )

    return gerar_copy_python()


# ============================================================
# COMPATIBILIDADE COM CÓDIGO ANTIGO
# ============================================================

def gerar_copy_gemini(
    produto,
    categoria,
):
    return _gerar_copy_com_gemini(
        produto=produto,
        categoria=categoria,
    )


def gerar_copy_groq(
    produto,
    categoria,
):
    return _gerar_copy_com_groq(
        produto=produto,
        categoria=categoria,
    )


def gerar_copy_multi(
    produto,
    categoria,
):
    return _gerar_copy_multi(
        produto=produto,
        categoria=categoria,
    )


# ============================================================
# SEPARAR RESPOSTA
# ============================================================

def separar_copy(
    texto
):
    chamada = extrair_chamada(
        texto
    )

    if not chamada:
        return (
            GANCHO_FALLBACK,
            "",
        )

    segura, _ = validar_chamada(
        chamada
    )

    if not segura:
        return (
            GANCHO_FALLBACK,
            "",
        )

    return (
        chamada,
        "",
    )


# ============================================================
# ANÁLISE DE PRODUTO
# ============================================================

def analisar_produto_llm(
    produto,
    provedor=None,
    categoria=None,
):
    """
    O LLM pode organizar dados presentes no título.

    Ele NÃO decide:
    - preço
    - desconto
    - cupom
    - Deal Score
    - Opportunity Score
    - publicação
    """

    provedor = (
        provedor
        or PROVEDOR_PRODUTO_PADRAO
        or "gemini"
    ).strip().lower()

    if provedor == "gemini":
        if GEMINI_PRODUTO_IMPORTADO:
            return analisar_produto_gemini(
                produto=produto,
                categoria=categoria,
            )

        return analise_produto_fallback(
            produto=produto,
            categoria=categoria,
        )

    if provedor in {
        "python",
        "sem_llm",
        "none",
    }:
        return analise_produto_fallback(
            produto=produto,
            categoria=categoria,
        )

    print(
        "\n⚠️ Provedor de análise de produto "
        f"'{provedor}' não implementado."
    )

    print(
        "🐍 Usando fallback Python."
    )

    return analise_produto_fallback(
        produto=produto,
        categoria=categoria,
    )


# ============================================================
# SINAL DE TENDÊNCIA
# ============================================================

def obter_sinal_tendencia_llm(
    termo,
    provedor=None,
):
    """
    Grok fornece somente um sinal opcional.

    A decisão final continua no Python.
    """

    provedor = (
        provedor
        or PROVEDOR_TENDENCIA_PADRAO
        or "grok"
    ).strip().lower()

    if provedor == "grok":
        return obter_sinal_grok(
            termo
        )

    return {
        "disponivel": False,
        "fonte": provedor,
        "termo": termo,
        "motivo": (
            "Provedor de tendência "
            f"'{provedor}' não implementado."
        ),
        "sinal": None,
    }


# ============================================================
# REVISÃO
# ============================================================

def revisar_sistema_llm(
    conteudo,
    provedor=None,
):
    provedor = (
        provedor
        or PROVEDOR_REVISAO_PADRAO
    )

    raise NotImplementedError(
        (
            "Revisor LLM ainda não integrado. "
            f"Provedor planejado: {provedor}"
        )
    )


# ============================================================
# TESTE
# ============================================================

if __name__ == "__main__":
    print(
        "\n================================"
    )

    print(
        "🤖 LLM ROUTER"
    )

    print(
        "================================"
    )

    print(
        "\nProvedores configurados:"
    )

    status = obter_status_provedores()

    for tarefa, dados in status.items():
        linha = (
            f"{tarefa}: "
            f"{dados['provedor']} "
            f"| implementado: "
            f"{dados['implementado']}"
        )

        if "ativo" in dados:
            linha += (
                f" | ativo: "
                f"{dados['ativo']}"
            )

        print(
            linha
        )

    print(
        "\n================================"
    )

    print(
        "TESTE DE COPY"
    )

    print(
        "================================"
    )

    texto = gerar_copy(
        produto=(
            "Bolsa Feminina Média "
            "Transversal Tote De Mão "
            "Cor Amêndoa"
        ),
        categoria="moda",
    )

    chamada, _ = separar_copy(
        texto
    )

    print(
        "\nCHAMADA:"
    )

    print(
        chamada
    )

    print(
        "\n================================"
    )

    print(
        "TESTE DE TENDÊNCIA"
    )

    print(
        "================================"
    )

    sinal = obter_sinal_tendencia_llm(
        "controle ps5"
    )

    print(
        "\nSINAL:"
    )

    print(
        sinal
    )

    print(
        "\n================================"
    )

    print(
        "TESTE DE ANÁLISE DE PRODUTO"
    )

    print(
        "================================"
    )

    produto_analisado = analisar_produto_llm(
        produto=(
            "Console Sony Playstation 5 "
            "Edição Slim Disk 1tb Branco"
        ),
        categoria="games",
    )

    print(
        "\nRESULTADO:"
    )

    print(
        produto_analisado
    )
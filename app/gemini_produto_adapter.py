import json
import os
import re

from dotenv import load_dotenv
from google import genai
from google.genai import types


load_dotenv()


# ============================================================
# CONFIGURAÇÕES
# ============================================================

GEMINI_API_KEY = os.getenv(
    "GEMINI_API_KEY"
)

MODELO_GEMINI = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.5-flash-lite"
)


# ============================================================
# CLIENTE
# ============================================================

def criar_cliente():
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY não encontrada no .env"
        )

    return genai.Client(
        api_key=GEMINI_API_KEY
    )


# ============================================================
# FALLBACK PYTHON
# ============================================================

def analise_fallback(
    produto,
    categoria=None
):
    """
    Fallback totalmente seguro.

    Não tenta adivinhar marca, modelo
    ou características.
    """

    return {
        "nome_original": produto,
        "nome_normalizado": produto,
        "marca": None,
        "modelo": None,
        "categoria": categoria,
        "subcategoria": None,
        "caracteristicas": [],
        "fonte": "python_fallback"
    }


# ============================================================
# EXTRAIR JSON
# ============================================================

def extrair_json(texto):
    if not texto:
        raise RuntimeError(
            "Gemini retornou resposta vazia."
        )

    texto = texto.strip()

    # Remove bloco markdown caso venha ```json
    texto = re.sub(
        r"^```(?:json)?\s*",
        "",
        texto,
        flags=re.IGNORECASE
    )

    texto = re.sub(
        r"\s*```$",
        "",
        texto
    )

    try:
        return json.loads(
            texto
        )

    except json.JSONDecodeError:
        pass

    # Segunda tentativa:
    # pega somente o primeiro objeto JSON.
    inicio = texto.find(
        "{"
    )

    fim = texto.rfind(
        "}"
    )

    if (
        inicio == -1
        or fim == -1
        or fim <= inicio
    ):
        raise RuntimeError(
            "Não foi possível localizar JSON "
            "na resposta do Gemini."
        )

    trecho = texto[
        inicio:
        fim + 1
    ]

    return json.loads(
        trecho
    )


# ============================================================
# LIMPAR TEXTO
# ============================================================

def limpar_texto(valor):
    if valor is None:
        return None

    if not isinstance(
        valor,
        str
    ):
        valor = str(
            valor
        )

    valor = " ".join(
        valor.split()
    ).strip()

    if not valor:
        return None

    return valor


# ============================================================
# LIMPAR CARACTERÍSTICAS
# ============================================================

def limpar_caracteristicas(
    caracteristicas
):
    if not isinstance(
        caracteristicas,
        list
    ):
        return []

    resultado = []

    for item in caracteristicas:
        texto = limpar_texto(
            item
        )

        if not texto:
            continue

        if texto not in resultado:
            resultado.append(
                texto
            )

    # Limite de segurança.
    return resultado[:8]


# ============================================================
# NORMALIZAR RESULTADO
# ============================================================

def normalizar_resultado(
    dados,
    produto,
    categoria_original=None
):
    if not isinstance(
        dados,
        dict
    ):
        raise RuntimeError(
            "Resposta do Gemini não é um objeto JSON."
        )

    return {
        "nome_original":
            produto,

        "nome_normalizado":
            limpar_texto(
                dados.get(
                    "nome_normalizado"
                )
            )
            or produto,

        "marca":
            limpar_texto(
                dados.get(
                    "marca"
                )
            ),

        "modelo":
            limpar_texto(
                dados.get(
                    "modelo"
                )
            ),

        "categoria":
            limpar_texto(
                dados.get(
                    "categoria"
                )
            )
            or categoria_original,

        "subcategoria":
            limpar_texto(
                dados.get(
                    "subcategoria"
                )
            ),

        "caracteristicas":
            limpar_caracteristicas(
                dados.get(
                    "caracteristicas"
                )
            ),

        "fonte":
            "gemini"
    }


# ============================================================
# PROMPT
# ============================================================

def montar_prompt(
    produto,
    categoria=None
):
    categoria_texto = (
        categoria
        if categoria
        else "não informada"
    )

    return f"""
Você analisa títulos de produtos de e-commerce.

Analise SOMENTE as informações presentes
no título fornecido.

TÍTULO:
{produto}

CATEGORIA ATUAL:
{categoria_texto}

Sua função é organizar o título.

Você pode identificar:

- nome mais limpo do produto
- marca
- modelo
- categoria
- subcategoria
- características explicitamente presentes

REGRAS IMPORTANTES:

- NÃO invente informações
- NÃO pesquise informações externas
- NÃO invente especificações
- NÃO invente capacidade
- NÃO invente material
- NÃO invente cor
- NÃO invente tamanho
- NÃO invente compatibilidade
- NÃO invente benefícios
- NÃO invente qualidade

Se uma informação não estiver clara,
use null.

Características devem vir SOMENTE
do próprio título.

NUNCA analise ou invente:

- preço
- desconto
- cupom
- frete
- estoque
- avaliação
- número de vendas
- histórico de preço
- comissão
- oportunidade de compra

Retorne SOMENTE JSON válido.

Formato exato:

{{
    "nome_normalizado": "string ou null",
    "marca": "string ou null",
    "modelo": "string ou null",
    "categoria": "string ou null",
    "subcategoria": "string ou null",
    "caracteristicas": [
        "característica explicitamente presente"
    ]
}}
"""


# ============================================================
# ANALISAR COM GEMINI
# ============================================================

def analisar_produto_gemini(
    produto,
    categoria=None
):
    produto = limpar_texto(
        produto
    )

    if not produto:
        raise ValueError(
            "Produto vazio."
        )

    cliente = criar_cliente()

    prompt = montar_prompt(
        produto=produto,
        categoria=categoria
    )

    resposta = (
        cliente.models.generate_content(
            model=MODELO_GEMINI,
            contents=prompt,
            config=
                types.GenerateContentConfig(
                    temperature=0.1,

                    automatic_function_calling=
                        types.AutomaticFunctionCallingConfig(
                            disable=True
                        )
                )
        )
    )

    dados = extrair_json(
        resposta.text
    )

    return normalizar_resultado(
        dados=dados,
        produto=produto,
        categoria_original=categoria
    )


# ============================================================
# FUNÇÃO SEGURA
# ============================================================

def analisar_produto(
    produto,
    categoria=None
):
    """
    Função para uso pelo LLM Router.

    Se Gemini falhar, retorna fallback
    Python sem inventar dados.
    """

    try:
        return analisar_produto_gemini(
            produto=produto,
            categoria=categoria
        )

    except Exception as erro:
        print(
            "\n⚠️ Gemini falhou na análise "
            "do produto."
        )

        print(
            "Motivo:",
            erro
        )

        print(
            "🐍 Usando fallback Python."
        )

        return analise_fallback(
            produto=produto,
            categoria=categoria
        )


# ============================================================
# TESTE
# ============================================================

if __name__ == "__main__":
    print(
        "\n================================"
    )

    print(
        "🧠 GEMINI - ANALISADOR DE PRODUTO"
    )

    print(
        "================================"
    )

    produto_teste = (
        "Console Sony Playstation 5 "
        "Edição Slim Disk 1tb Branco"
    )

    resultado = analisar_produto(
        produto=produto_teste,
        categoria="games"
    )

    print(
        "\nProduto original:"
    )

    print(
        produto_teste
    )

    print(
        "\nResultado:"
    )

    print(
        json.dumps(
            resultado,
            indent=4,
            ensure_ascii=False
        )
    )
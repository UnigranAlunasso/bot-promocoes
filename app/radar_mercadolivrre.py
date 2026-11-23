import os
import re
import sqlite3
import time
import unicodedata

import httpx

from dotenv import load_dotenv
from banco import salvar_oferta
from caminhos import resolver_caminho_banco
from fila_publicacao import (
    salvar_candidato_fila,
    buscar_campeao_dia_anterior,
    data_operacional_atual
)
from ofertas_catalogo import filtrar_ofertas_catalogo, priorizar_candidatos
from perfil_coleta import obter_perfil


load_dotenv()


# ============================================================
# CONFIGURAÇÕES
# ============================================================

BASE_URL = "https://api.mercadolibre.com"

ACCESS_TOKEN = os.getenv(
    "MERCADO_LIVRE_ACCESS_TOKEN"
)

CAMINHO_BANCO = resolver_caminho_banco()

LIMITE_POR_CATEGORIA = 1
LIMITE_OFERTAS = 10

MIN_OPPORTUNITY_SCORE = 75
MIN_DEAL_SCORE = 70
MIN_CONFIANCA = 0.80

SUPER_HOT_SCORE_MIN = 90
SUPER_HOT_DIFERENCA_MIN = 12
FATOR_TREND_CARRYOVER_SEM_TREND_HOJE = 0.60

# Cada chamada HTTP individual tem um limite curto.
HTTP_TIMEOUT = 8

# Um termo ruim não pode segurar o radar inteiro.
LIMITE_SEGUNDOS_POR_TERMO = 30


# ============================================================
# NORMALIZAÇÃO
# ============================================================

def normalizar_texto(texto):
    texto = (
        texto
        or ""
    ).lower()

    texto = unicodedata.normalize(
        "NFD",
        texto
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
# FORMATAR PREÇO
# ============================================================

def formatar_preco(valor):
    if valor is None:
        return "-"

    texto = f"{valor:,.2f}"

    texto = texto.replace(
        ",",
        "X"
    )

    texto = texto.replace(
        ".",
        ","
    )

    texto = texto.replace(
        "X",
        "."
    )

    return f"R$ {texto}"


# ============================================================
# PÁGINA DO PRODUTO
# ============================================================

def montar_pagina_produto(
    product_id
):
    """
    Monta somente a página de catálogo do produto.

    NÃO adicionamos Item ID na URL.

    O Item ID continua separado e é usado
    posteriormente para revalidar a oferta.
    """

    product_id = (
        product_id
        or ""
    ).strip().upper()

    if not re.fullmatch(
        r"MLB\d+",
        product_id
    ):
        return None

    return (
        "https://www.mercadolivre.com.br/p/"
        f"{product_id}"
    )


# ============================================================
# ATUALIZAR NOME DO PRODUTO NA FILA
# ============================================================

def atualizar_nome_produto_fila(
    product_id,
    item_id,
    nome_normalizado
):
    """
    Atualiza somente o nome exibido do produto na fila.

    Product ID, Item ID, preço e scores continuam
    vindo do fluxo determinístico em Python.
    """

    nome_normalizado = (
        nome_normalizado
        or ""
    ).strip()

    if not nome_normalizado:
        return False

    try:
        conexao = sqlite3.connect(
            CAMINHO_BANCO
        )

        cursor = conexao.cursor()

        if item_id:
            cursor.execute(
                """
                UPDATE fila_publicacao

                SET produto = ?

                WHERE product_id = ?
                  AND item_id = ?
                """,
                (
                    nome_normalizado,
                    product_id,
                    item_id
                )
            )

        else:
            cursor.execute(
                """
                UPDATE fila_publicacao

                SET produto = ?

                WHERE product_id = ?
                """,
                (
                    nome_normalizado,
                    product_id
                )
            )

        atualizado = (
            cursor.rowcount > 0
        )

        conexao.commit()
        conexao.close()

        return atualizado

    except sqlite3.Error as erro:
        print(
            "⚠️ Não foi possível atualizar "
            "o nome do produto na fila."
        )

        print(
            "Motivo:",
            erro
        )

        return False


# ============================================================
# ANALISAR PRODUTO NOVO DA FILA
# ============================================================

def analisar_produto_novo_fila(
    oportunidade
):
    """
    Chama o LLM Router somente DEPOIS que um produto
    novo realmente entrou na fila.

    Isso evita gastar chamada de Gemini em:
    - produtos reprovados
    - produtos já existentes na fila

    O LLM não altera preço, scores, IDs ou aprovação.
    """

    if obter_perfil() is not None:
        obter_perfil().vetar("ia_bloqueada")
    produto_original = (
        oportunidade.get(
            "produto"
        )
        or ""
    )

    categoria = oportunidade.get(
        "categoria"
    )

    try:
        from llm_router import analisar_produto_llm
        analise = analisar_produto_llm(
            produto=produto_original,
            categoria=categoria
        )

    except Exception as erro:
        print(
            "⚠️ Análise de produto indisponível."
        )

        print(
            "Motivo:",
            erro
        )

        return None

    if not isinstance(
        analise,
        dict
    ):
        print(
            "⚠️ Análise de produto retornou "
            "formato inválido."
        )

        return None

    fonte = analise.get(
        "fonte"
    )

    print(
        "🧠 Análise do produto:",
        fonte
        or "desconhecida"
    )

    marca = analise.get(
        "marca"
    )

    modelo = analise.get(
        "modelo"
    )

    subcategoria = analise.get(
        "subcategoria"
    )

    if marca:
        print(
            "   Marca:",
            marca
        )

    if modelo:
        print(
            "   Modelo:",
            modelo
        )

    if subcategoria:
        print(
            "   Subcategoria:",
            subcategoria
        )

    nome_normalizado = (
        analise.get(
            "nome_normalizado"
        )
        or ""
    ).strip()

    # Só o resultado real do Gemini pode sugerir
    # um nome normalizado para a fila.
    if fonte != "gemini":
        print(
            "🐍 Mantido o nome original "
            "do Mercado Livre."
        )

        return analise

    if (
        not nome_normalizado
        or nome_normalizado
        == produto_original
    ):
        print(
            "📝 Nome do produto já estava adequado."
        )

        return analise

    # Validação determinística antes de aceitar
    # o nome organizado pelo LLM.
    if not produto_combina_com_termo(
        oportunidade.get(
            "termo"
        ),
        nome_normalizado
    ):
        print(
            "⚠️ Nome normalizado não passou "
            "na validação do termo."
        )

        print(
            "📝 Nome original preservado."
        )

        return analise

    atualizado = atualizar_nome_produto_fila(
        product_id=
            oportunidade.get(
                "product_id"
            ),

        item_id=
            oportunidade.get(
                "item_id"
            ),

        nome_normalizado=
            nome_normalizado
    )

    if atualizado:
        print(
            "📝 Nome normalizado salvo na fila:"
        )

        print(
            "  ",
            nome_normalizado
        )

    else:
        print(
            "⚠️ A análise foi concluída, "
            "mas o nome original foi preservado."
        )

    return analise


# ============================================================
# TREND SCORE
# ============================================================

def calcular_trend_score(
    tipo,
    posicao_media,
    aparicoes
):
    if tipo == "crescimento":
        peso_tipo = 1.0
        max_posicao = 10

    elif tipo == "mais_desejada":
        peso_tipo = 0.9
        max_posicao = 20

    elif tipo == "popular":
        peso_tipo = 0.8
        max_posicao = 20

    else:
        peso_tipo = 0.5
        max_posicao = 20

    score_posicao = (
        (
            max_posicao
            - posicao_media
            + 1
        )
        / max_posicao
    ) * 100

    bonus_aparicoes = min(
        (aparicoes - 1) * 5,
        20
    )

    score = (
        score_posicao
        * peso_tipo
        + bonus_aparicoes
    )

    return min(
        score,
        100
    )


# ============================================================
# TOP TERMOS
# ============================================================

def buscar_top_termos():
    """
    Descobre somente tendências coletadas HOJE.

    Dados de dias anteriores continuam no banco
    para histórico e aprendizado, mas não entram
    como novas oportunidades do radar atual.
    """

    hoje = data_operacional_atual()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            keyword,
            categoria,
            tipo,
            COUNT(
                DISTINCT coletado_em
            ) AS aparicoes,
            ROUND(
                AVG(posicao),
                2
            ) AS posicao_media

        FROM trends

        WHERE elegivel = 1

          AND util_comercial = 1

          AND categoria IS NOT NULL

          AND categoria != 'outros'

          AND tipo IS NOT NULL

          AND posicao IS NOT NULL

          AND DATE(
                coletado_em,
                'localtime'
              ) = ?

        GROUP BY
            keyword,
            categoria,
            tipo
    """, (
        hoje,
    ))

    resultados = cursor.fetchall()

    conexao.close()

    candidatos = []

    for resultado in resultados:
        keyword = resultado[0]
        categoria = resultado[1]
        tipo = resultado[2]
        aparicoes = resultado[3]
        posicao_media = resultado[4]

        score = calcular_trend_score(
            tipo,
            posicao_media,
            aparicoes
        )

        candidatos.append({
            "keyword": keyword,
            "categoria": categoria,
            "tipo": tipo,
            "trend_score": score
        })

    candidatos.sort(
        key=lambda item: item[
            "trend_score"
        ],
        reverse=True
    )

    escolhidos = []

    quantidade_por_categoria = {}

    for candidato in candidatos:
        categoria = candidato[
            "categoria"
        ]

        quantidade = (
            quantidade_por_categoria.get(
                categoria,
                0
            )
        )

        if (
            quantidade
            >= LIMITE_POR_CATEGORIA
        ):
            continue

        escolhidos.append(
            candidato
        )

        quantidade_por_categoria[
            categoria
        ] = quantidade + 1

    return escolhidos


def buscar_trend_score_hoje(
    termo,
    categoria
):
    """
    Procura o mesmo termo do campeão de ontem
    nas tendências de HOJE.

    Se ele reapareceu hoje, usamos Trend Score
    atual. Se não reapareceu, o carryover usa
    um decaimento do score de ontem.
    """

    if not termo:
        return None

    hoje = data_operacional_atual()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT
            tipo,
            COUNT(
                DISTINCT coletado_em
            ) AS aparicoes,
            ROUND(
                AVG(posicao),
                2
            ) AS posicao_media

        FROM trends

        WHERE elegivel = 1

          AND util_comercial = 1

          AND tipo IS NOT NULL

          AND posicao IS NOT NULL

          AND DATE(
                coletado_em,
                'localtime'
              ) = ?

          AND LOWER(keyword) = LOWER(?)

          AND (
                ? IS NULL
                OR LOWER(categoria) = LOWER(?)
          )

        GROUP BY
            tipo
    """, (
        hoje,
        termo,
        categoria,
        categoria
    ))

    resultados = cursor.fetchall()

    conexao.close()

    if not resultados:
        return None

    scores = []

    for resultado in resultados:
        tipo = resultado[0]
        aparicoes = resultado[1]
        posicao_media = resultado[2]

        score = calcular_trend_score(
            tipo,
            posicao_media,
            aparicoes
        )

        scores.append(
            score
        )

    if not scores:
        return None

    return max(
        scores
    )


# ============================================================
# CONTROLE DE TEMPO DAS BUSCAS
# ============================================================

class PrazoTermoEsgotado(Exception):
    pass


def verificar_prazo_termo(deadline):
    if obter_perfil() is not None:
        obter_perfil().restante()
        return
    if deadline is None:
        return

    if time.monotonic() >= deadline:
        raise PrazoTermoEsgotado


def timeout_http(deadline=None):
    if deadline is None:
        return HTTP_TIMEOUT

    restante = deadline - time.monotonic()

    if restante <= 0:
        raise PrazoTermoEsgotado

    return max(
        1,
        min(
            HTTP_TIMEOUT,
            restante
        )
    )


def get_ml(
    url,
    headers,
    params=None,
    deadline=None
):
    if obter_perfil() is not None:
        return obter_perfil().request("GET", url, headers=headers, params=params)
    verificar_prazo_termo(
        deadline
    )

    try:
        return httpx.get(
            url,
            headers=headers,
            params=params,
            timeout=timeout_http(
                deadline
            )
        )

    except httpx.TimeoutException:
        if deadline is not None:
            verificar_prazo_termo(
                deadline
            )

        return None

    except httpx.RequestError as erro:
        print(
            "⚠️ Erro de conexão com Mercado Livre:",
            erro
        )

        return None


def _json_ml(resposta, formato):
    perfil = obter_perfil()
    if perfil is not None:
        return perfil.json(resposta, formato)
    try:
        dados = resposta.json()
    except (ValueError, RecursionError):
        return None
    if formato == "categorias":
        return dados if isinstance(dados, list) and all(isinstance(v, dict) for v in dados) else None
    return dados if isinstance(dados, dict) else None


# ============================================================
# DESCOBRIR CATEGORIAS
# ============================================================

def descobrir_categorias_ml(
    termo,
    headers,
    deadline=None
):
    resposta = get_ml(
        (
            f"{BASE_URL}/sites/MLB/"
            "domain_discovery/search"
        ),
        headers=headers,
        params={
            "q": termo,
            "limit": 1 if obter_perfil() is not None else 5
        },
        deadline=deadline
    )

    if resposta is None:
        return []

    if resposta.status_code == 401:
        print(
            "Access Token expirou."
        )

        print(
            "O orquestrador tentará "
            "renovar automaticamente."
        )

        return []

    if resposta.status_code != 200:
        print(
            "Erro ao descobrir categorias:",
            resposta.status_code
        )

        return []

    dados = _json_ml(resposta, "categorias")
    if obter_perfil() is not None:
        return dados[:1]

    return (
        dados
        if isinstance(
            dados,
            list
        )
        else []
    )


# ============================================================
# CAMINHO DA CATEGORIA
# ============================================================

def buscar_caminho_categoria(
    category_id,
    headers,
    deadline=None
):
    resposta = get_ml(
        (
            f"{BASE_URL}/categories/"
            f"{category_id}"
        ),
        headers=headers,
        deadline=deadline
    )

    if (
        resposta is None
        or resposta.status_code != 200
    ):
        return [
            category_id
        ]

    dados = _json_ml(resposta, "categoria")
    if not isinstance(dados, dict):
        return [category_id]

    caminho = dados.get(
        "path_from_root",
        []
    )
    if not isinstance(caminho, list) or any(not isinstance(c, dict) for c in caminho):
        return [category_id]

    ids = [
        categoria.get(
            "id"
        )
        for categoria in caminho
        if categoria.get(
            "id"
        )
    ]

    ids.reverse()

    if category_id not in ids:
        ids.insert(
            0,
            category_id
        )

    return ids


# ============================================================
# MAIS VENDIDOS
# ============================================================

def buscar_mais_vendidos(
    category_id,
    headers,
    deadline=None
):
    resposta = get_ml(
        (
            f"{BASE_URL}/highlights/"
            f"MLB/category/{category_id}"
        ),
        headers=headers,
        deadline=deadline
    )

    if (
        resposta is None
        or resposta.status_code != 200
    ):
        return []

    dados = _json_ml(resposta, "produtos")
    if not isinstance(dados, dict) or not isinstance(dados.get("content", []), list):
        return []

    return dados.get(
        "content",
        []
    )


# ============================================================
# DETALHES DO PRODUTO
# ============================================================

def buscar_detalhes_produto(
    product_id,
    headers,
    deadline=None
):
    resposta = get_ml(
        (
            f"{BASE_URL}/products/"
            f"{product_id}"
        ),
        headers=headers,
        deadline=deadline
    )

    if (
        resposta is None
        or resposta.status_code != 200
    ):
        return None

    dados = _json_ml(resposta, "produto")
    perfil = obter_perfil()
    if perfil is not None:
        contagem = perfil.contagem["produtos"]
        if perfil.revisita is not None:
            contagem["recebidos"] += 1
        if dados["id"] != product_id:
            contagem["motivos"]["identidade_divergente"] += 1
            perfil.falhar("resposta_incompativel")
    return dados


# ============================================================
# PRODUTO COMBINA COM O TERMO?
# ============================================================

def produto_combina_com_termo(
    termo,
    nome_produto
):
    """
    Validação determinística entre a trend original
    e o título real do produto.

    A busca pode usar uma variação mais ampla, mas
    o produto SEMPRE precisa combinar com o termo
    original da trend.
    """

    termo_normalizado = normalizar_texto(
        termo
    )

    nome_normalizado = normalizar_texto(
        nome_produto
    )

    if termo_normalizado == "ps5":
        tokens = set(re.findall(r"[^\W_]+", nome_normalizado))
        return (
            "ps5" in tokens or {"playstation", "5"} <= tokens or "playstation5" in tokens
        )

    palavras_ignoradas = {
        "de",
        "da",
        "do",
        "das",
        "dos",
        "para",
        "com",
        "e"
    }

    palavras = [
        palavra
        for palavra
        in re.findall(r"[^\W_]+", termo_normalizado)
        if palavra
        not in palavras_ignoradas
        and (palavra.isdigit() or len(
            palavra
        ) >= 2)
    ]

    if not palavras:
        return False

    palavras_nome = set(
        re.findall(r"[^\W_]+", nome_normalizado)
    )

    # --------------------------------------------------------
    # CONFLITOS SEMÂNTICOS ÓBVIOS
    # --------------------------------------------------------
    # Evita, por exemplo:
    # "moto eletrica adulta" -> "moto eletrica infantil".

    grupos_conflitantes = [
        (
            {
                "adulto",
                "adulta",
                "adultos",
                "adultas"
            },
            {
                "infantil",
                "crianca",
                "criancas",
                "kids",
                "kid",
                "juvenil"
            }
        ),
        (
            {
                "feminino",
                "feminina"
            },
            {
                "masculino",
                "masculina"
            }
        )
    ]

    palavras_termo = set(
        palavras
    )

    for grupo_a, grupo_b in (
        grupos_conflitantes
    ):
        termo_tem_a = bool(
            palavras_termo & grupo_a
        )

        termo_tem_b = bool(
            palavras_termo & grupo_b
        )

        nome_tem_a = bool(
            palavras_nome & grupo_a
        )

        nome_tem_b = bool(
            palavras_nome & grupo_b
        )

        if termo_tem_a and nome_tem_b:
            return False

        if termo_tem_b and nome_tem_a:
            return False

    # --------------------------------------------------------
    # QUALIFICADORES QUE NÃO PODEM SUMIR
    # --------------------------------------------------------
    # Termos como "mini", "pro" e modelos com números
    # diferenciam produtos parecidos e precisam aparecer
    # no título encontrado.

    qualificadores = {
        "mini",
        "pro",
        "max",
        "plus",
        "ultra",
        "slim",
        "adulto",
        "adulta",
        "adultos",
        "adultas",
        "infantil",
        "feminino",
        "feminina",
        "masculino",
        "masculina"
    }

    obrigatorias = []

    for palavra in palavras:
        contem_numero = any(
            caractere.isdigit()
            for caractere in palavra
        )

        if (
            palavra in qualificadores
            or contem_numero
        ):
            obrigatorias.append(
                palavra
            )

    for palavra in obrigatorias:
        if palavra not in palavras_nome:
            return False

    # Marca/modelo não podem desaparecer por uma correspondência parcial de
    # 60%. Sem inferir marcas ou aliases desconhecidos, exigir os tokens da
    # consulta específica inteira quando ela contém um modelo numérico.
    if any(any(c.isdigit() for c in p) for p in palavras):
        return set(palavras) <= palavras_nome

    quantidade_encontrada = sum(
        1
        for palavra in palavras
        if palavra
        in palavras_nome
    )

    proporcao = (
        quantidade_encontrada
        / len(
            palavras
        )
    )

    return proporcao >= 0.6


# ============================================================
# ENCONTRAR PRODUTO
# ============================================================

def encontrar_produto(
    termo_validacao,
    mais_vendidos,
    headers,
    deadline=None
):
    perfil = obter_perfil()
    contagem = perfil.contagem["produtos"] if perfil is not None else None
    if contagem is not None:
        contagem["recebidos"] += len(mais_vendidos)
    automatico = perfil is not None and perfil.modalidade == "automatico"
    conhecidos, desconhecidos = [], []
    vistos = set(perfil._produtos_consultados) if perfil is not None else set()
    if perfil is not None: vistos.update(perfil.produtos_ignorados)
    for resultado in mais_vendidos:
        verificar_prazo_termo(deadline)
        if (not isinstance(resultado, dict) or resultado.get("type") != "PRODUCT"
                or not isinstance(resultado.get("id"), str)
                or not re.fullmatch(r"MLB[0-9]+", resultado["id"])):
            if contagem is not None: contagem["motivos"]["identidade_invalida"] += 1
            continue
        if resultado["id"] in vistos:
            if perfil is not None: perfil.busca["duplicados"] += 1
            if contagem is not None: contagem["motivos"]["repetido_ou_recente"] += 1
            continue
        vistos.add(resultado["id"])
        nome = resultado.get("name")
        if isinstance(nome, str) and nome.strip():
            if not automatico and not produto_combina_com_termo(termo_validacao, nome):
                if perfil is not None: perfil.busca["descartados_metadados"] += 1
                if contagem is not None: contagem["motivos"]["termo_incompativel"] += 1
                continue
            conhecidos.append(dict(nome=nome, candidato=resultado))
        else:
            desconhecidos.append(resultado)
    ordenados = [r["candidato"] for r in priorizar_candidatos(termo_validacao, conhecidos)] + desconhecidos
    if perfil is not None:
        perfil.busca["conclusao"] = "sem_correspondencia_na_listagem" if not ordenados else "em_busca"
    for indice, resultado in enumerate(ordenados):

        perfil = obter_perfil()
        if not isinstance(resultado, dict):
            continue

        verificar_prazo_termo(
            deadline
        )

        if resultado.get(
            "type"
        ) != "PRODUCT":
            continue

        product_id = resultado.get(
            "id"
        )

        if not product_id:
            continue

        if perfil is not None:
            if perfil.produtos >= perfil.max_produtos:
                contagem["fora_da_amostra"] += len(ordenados) - indice
                perfil.busca["conclusao"] = "orcamento_esgotado"
                perfil.falhar("limite_produtos_atingido")
            perfil.produtos += 1
            perfil._produtos_consultados.add(product_id)

        produto = buscar_detalhes_produto(
            product_id,
            headers,
            deadline=deadline
        )

        if not produto:
            if contagem is not None: contagem["motivos"]["detalhes_ausentes"] += 1
            continue

        nome = (
            produto.get(
                "name"
            )
            or ""
        )

        if automatico or produto_combina_com_termo(
            termo_validacao,
            nome
        ):
            if perfil is not None:
                contagem["selecionados"] += 1
                contagem["fora_da_amostra"] += len(ordenados) - indice - 1
                perfil.produto_selecionado = produto
                perfil.busca["conclusao"] = "produto_compativel"
            return produto

        if perfil is not None:
            perfil.busca["detalhes_incompativeis"] += 1
            contagem["motivos"]["termo_incompativel"] += 1

    if perfil is not None and ordenados:
        perfil.busca["conclusao"] = "sem_correspondencia_na_amostra"
    return None


# ============================================================
# PROCURA EM VÁRIAS CATEGORIAS
# ============================================================

def encontrar_produto_por_categorias(
    termo_busca,
    categorias_ml,
    headers,
    termo_validacao=None,
    deadline=None
):
    termo_validacao = (
        termo_validacao
        or termo_busca
    )
    categorias_testadas = set()

    for categoria in categorias_ml:

        verificar_prazo_termo(
            deadline
        )

        category_id = categoria.get(
            "category_id"
        )

        category_name = categoria.get(
            "category_name"
        )

        if not category_id:
            continue

        perfil = obter_perfil()
        if perfil is not None:
            if perfil.categorias and category_id not in perfil.categorias:
                perfil.falhar("limite_categorias_atingido")
            perfil.categorias.add(category_id)

        caminho = buscar_caminho_categoria(
            category_id,
            headers,
            deadline=deadline
        )
        if perfil is not None:
            caminho = [category_id]

        for categoria_teste in caminho:

            verificar_prazo_termo(
                deadline
            )

            if (
                categoria_teste
                in categorias_testadas
            ):
                continue

            categorias_testadas.add(
                categoria_teste
            )

            mais_vendidos = (
                buscar_mais_vendidos(
                    categoria_teste,
                    headers,
                    deadline=deadline
                )
            )

            if not mais_vendidos:
                if perfil is not None:
                    perfil.busca["conclusao"] = "sem_correspondencia_na_listagem"
                continue

            produto = encontrar_produto(
                termo_validacao,
                mais_vendidos,
                headers,
                deadline=deadline
            )

            if produto:
                return {
                    "produto": produto,
                    "category_id":
                        categoria_teste,
                    "category_name":
                        category_name
                }

    return None


# ============================================================
# BUSCAR OFERTAS
# ============================================================

def buscar_ofertas(
    product_id,
    headers,
    deadline=None
):
    resposta = get_ml(
        (
            f"{BASE_URL}/products/"
            f"{product_id}/items"
        ),
        headers=headers,
        deadline=deadline
    )

    if resposta is None:
        return []

    if resposta.status_code != 200:
        print(
            "Erro ao buscar ofertas:",
            resposta.status_code
        )

        return []

    dados = _json_ml(resposta, "ofertas")
    if not isinstance(dados, dict):
        return []
    ofertas = dados.get("results", [])
    perfil = obter_perfil()
    if perfil is not None:
        contagem = perfil.contagem["ofertas"]
        contagem["recebidos"] += len(ofertas)
        if perfil.revisita is not None:
            alvo = perfil.revisita
            # Filtrar a identidade antes do teto de processamento. A resposta
            # completa continua limitada pelo streaming do perfil (256 KiB).
            # Presença no catálogo não comprova estoque, variação ou comissão.
            correspondentes = [o for o in ofertas if isinstance(o,dict) and o.get("item_id") == alvo["item_id"]
                and type(o.get("seller_id")) is int and o["seller_id"] == alvo["vendedor"]
                and (o.get("variation_id") is None if alvo["variacao"]["id"] is None else
                    type(o.get("variation_id")) is int and o["variation_id"] == alvo["variacao"]["id"])]
            contagem["motivos"]["identidade_divergente"] += len(ofertas) - len(correspondentes)
            ofertas = correspondentes
        disponiveis = len(ofertas)
        ofertas = ofertas[:max(0, perfil.max_ofertas - perfil.examinadas)]
        contagem["fora_da_amostra"] += disponiveis - len(ofertas)
        validas = filtrar_ofertas_catalogo(ofertas, descartes=contagem["motivos"])
        perfil.observar(getattr(perfil, "produto_selecionado", {"id": product_id, "name": "Não informado"}), ofertas, validas)
        contagem["selecionados"] += len(validas)
    else:
        validas = filtrar_ofertas_catalogo(ofertas)
    return validas


# ============================================================
# DEAL SCORE
# ============================================================

def calcular_deal_score(
    ofertas
):
    ofertas_validas = [
        oferta
        for oferta in ofertas
        if oferta.get(
            "price"
        ) is not None
    ]

    if not ofertas_validas:
        return None

    quantidade_ofertas = len(
        ofertas_validas
    )

    if quantidade_ofertas == 1:
        fator_confianca = 0.65

    elif quantidade_ofertas <= 3:
        fator_confianca = 0.80

    elif quantidade_ofertas <= 5:
        fator_confianca = 0.90

    else:
        fator_confianca = 1.0

    menor_preco = min(
        oferta.get(
            "price"
        )
        for oferta
        in ofertas_validas
    )

    ranking = []

    for oferta in ofertas_validas:

        preco = oferta.get(
            "price"
        )

        preco_original = oferta.get(
            "original_price"
        )

        desconto = 0

        if (
            preco_original
            and preco
            and preco_original > preco
        ):
            desconto = (
                (
                    preco_original
                    - preco
                )
                / preco_original
            ) * 100

        diferenca_percentual = (
            (
                preco
                - menor_preco
            )
            / menor_preco
        ) * 100

        score_preco = max(
            0,
            70
            - (
                diferenca_percentual
                * 4
            )
        )

        score_desconto = min(
            (
                desconto / 30
            ) * 10,
            10
        )

        score_loja = (
            10
            if oferta.get(
                "official_store_id"
            )
            else 0
        )

        shipping = (
            oferta.get(
                "shipping"
            )
            or {}
        )

        score_frete = (
            10
            if shipping.get(
                "free_shipping"
            )
            else 0
        )

        deal_score = (
            score_preco
            + score_desconto
            + score_loja
            + score_frete
        )

        deal_score = (
            deal_score
            * fator_confianca
        )

        deal_score = min(
            deal_score,
            100
        )

        ranking.append({
            "oferta": oferta,
            "deal_score":
                deal_score,
            "desconto":
                desconto,
            "fator_confianca":
                fator_confianca,
            "quantidade_ofertas":
                quantidade_ofertas
        })

    ranking.sort(
        key=lambda item: item[
            "deal_score"
        ],
        reverse=True
    )

    return ranking


# ============================================================
# SALVAR OFERTAS
# ============================================================

def salvar_ofertas_no_banco(
    product_id,
    ofertas
):
    if obter_perfil() is not None:
        obter_perfil().vetar("persistencia_bloqueada")
    ofertas_validas = [
        oferta
        for oferta in ofertas
        if oferta.get(
            "price"
        ) is not None
    ]

    ofertas_validas.sort(
        key=lambda oferta:
            oferta.get(
                "price"
            )
    )

    for oferta in (
        ofertas_validas[
            :LIMITE_OFERTAS
        ]
    ):
        shipping = (
            oferta.get(
                "shipping"
            )
            or {}
        )

        preco = oferta.get(
            "price"
        )

        preco_original = oferta.get(
            "original_price"
        )

        desconto_percentual = None

        if (
            preco_original
            and preco
            and preco_original > preco
        ):
            desconto_percentual = (
                (
                    preco_original
                    - preco
                )
                / preco_original
            ) * 100

        salvar_oferta(
            product_id,
            oferta.get(
                "item_id"
            ),
            oferta.get(
                "seller_id"
            ),
            preco,
            preco_original,
            desconto_percentual,
            oferta.get(
                "currency_id"
            ),
            oferta.get(
                "official_store_id"
            ),
            (
                1
                if shipping.get(
                    "free_shipping"
                )
                else 0
            )
        )


# ============================================================
# VARIAÇÕES DO TERMO
# ============================================================

def gerar_variacoes_termo(
    termo
):
    palavras = termo.split()

    variacoes = [
        termo
    ]

    if len(
        palavras
    ) > 1:
        variacoes.append(
            palavras[0]
        )

    return list(
        dict.fromkeys(
            variacoes
        )
    )


# ============================================================
# OPPORTUNITY SCORE
# ============================================================

def calcular_opportunity_score(
    trend_score,
    deal_score
):
    trend_score = max(
        0,
        min(
            trend_score,
            100
        )
    )

    deal_score = max(
        0,
        min(
            deal_score,
            100
        )
    )

    peso_trend = 0.40
    peso_deal = 0.60

    opportunity_score = (
        trend_score
        * peso_trend
        + deal_score
        * peso_deal
    )

    if deal_score < 50:
        opportunity_score *= 0.70

    elif deal_score < 65:
        opportunity_score *= 0.85

    return round(
        min(
            opportunity_score,
            100
        ),
        2
    )



# ============================================================
# APROVAÇÃO
# ============================================================

def oportunidade_aprovada(
    oportunidade
):
    if not oportunidade:
        return False

    return (
        oportunidade.get(
            "opportunity_score",
            0
        )
        >= MIN_OPPORTUNITY_SCORE

        and oportunidade.get(
            "deal_score",
            0
        )
        >= MIN_DEAL_SCORE

        and oportunidade.get(
            "confianca",
            0
        )
        >= MIN_CONFIANCA
    )


# ============================================================
# REVALIDAR CAMPEÃO DE ONTEM
# ============================================================

def revalidar_campeao_ontem(
    headers
):
    """
    Pega somente o campeão de ontem e revalida a oferta atual.

    Regra de identidade da oferta:

    - mesmo Product ID + mesmo Item ID:
      continua sendo carryover verdadeiro;

    - mesmo Product ID + Item ID diferente:
      NÃO herda condição de carryover.
      É tratada como uma nova oferta de hoje.

    A pontuação antiga NÃO é reaproveitada cegamente.
    Deal Score, Trend Score e Opportunity Score são
    recalculados com os dados atuais.
    """

    campeao = buscar_campeao_dia_anterior()

    if not campeao:
        return None

    product_id = campeao.get(
        "product_id"
    )

    item_id_ontem = campeao.get(
        "item_id"
    )

    if not product_id:
        return None

    print(
        "\n\n================================"
    )

    print(
        "👑 REVALIDANDO CAMPEÃO DE ONTEM"
    )

    print(
        "================================"
    )

    print(
        "Produto de ontem:",
        campeao.get(
            "produto"
        )
    )

    print(
        "Item de ontem:",
        item_id_ontem
    )

    print(
        "Score salvo ontem:",
        campeao.get(
            "opportunity_score"
        )
    )

    produto_atual = buscar_detalhes_produto(
        product_id,
        headers
    )

    if not produto_atual:
        print(
            "❌ Produto de ontem não está "
            "mais disponível para revalidação."
        )

        return None

    ofertas = buscar_ofertas(
        product_id,
        headers
    )

    if not ofertas:
        print(
            "❌ Campeão de ontem está sem "
            "oferta atual."
        )

        return None

    salvar_ofertas_no_banco(
        product_id,
        ofertas
    )

    ranking = calcular_deal_score(
        ofertas
    )

    if not ranking:
        print(
            "❌ Não foi possível recalcular "
            "o Deal Score do campeão."
        )

        return None

    melhor = ranking[0]

    melhor_oferta = melhor[
        "oferta"
    ]

    item_id_atual = melhor_oferta.get(
        "item_id"
    )

    preco_atual = melhor_oferta.get(
        "price"
    )

    if not item_id_atual:
        print(
            "❌ A melhor oferta atual não possui "
            "Item ID válido."
        )

        return None

    mesmo_item = (
        bool(
            item_id_ontem
        )
        and item_id_ontem
        == item_id_atual
    )

    nova_oferta_mesmo_produto = (
        not mesmo_item
    )

    trend_hoje = buscar_trend_score_hoje(
        termo=campeao.get(
            "termo"
        ),
        categoria=campeao.get(
            "categoria"
        )
    )

    if trend_hoje is not None:
        trend_score_atual = trend_hoje
        origem_trend = "trend de hoje"

    else:
        trend_antigo = (
            campeao.get(
                "trend_score"
            )
            or 0
        )

        trend_score_atual = (
            trend_antigo
            * FATOR_TREND_CARRYOVER_SEM_TREND_HOJE
        )

        origem_trend = (
            "score de ontem com decaimento"
        )

    opportunity_score_atual = (
        calcular_opportunity_score(
            trend_score_atual,
            melhor[
                "deal_score"
            ]
        )
    )

    nome_atual = (
        produto_atual.get(
            "name"
        )
        or campeao.get(
            "produto"
        )
    )

    if nova_oferta_mesmo_produto:
        origem_oportunidade = "hoje"
        carryover_de_id = None

    else:
        origem_oportunidade = "carryover"
        carryover_de_id = campeao.get(
            "id"
        )

    oportunidade = {
        "categoria":
            campeao.get(
                "categoria"
            ),

        "termo":
            campeao.get(
                "termo"
            ),

        "produto":
            nome_atual,

        "product_id":
            product_id,

        "item_id":
            item_id_atual,

        "pagina_produto":
            montar_pagina_produto(
                product_id
            ),

        "preco":
            preco_atual,

        "trend_score":
            trend_score_atual,

        "deal_score":
            melhor[
                "deal_score"
            ],

        "confianca":
            melhor[
                "fator_confianca"
            ],

        "opportunity_score":
            opportunity_score_atual,

        "origem_oportunidade":
            origem_oportunidade,

        "carryover_de_id":
            carryover_de_id,

        "score_ontem":
            campeao.get(
                "opportunity_score"
            ),

        "trend_origem":
            origem_trend,

        "super_hot":
            False,

        "nova_oferta_mesmo_produto":
            nova_oferta_mesmo_produto,

        "item_id_anterior":
            item_id_ontem
    }

    print(
        "Item atual:",
        item_id_atual
    )

    print(
        "Preço atual:",
        formatar_preco(
            preco_atual
        )
    )

    print(
        "Trend atual:",
        round(
            trend_score_atual,
            2
        ),
        f"({origem_trend})"
    )

    print(
        "Deal Score atual:",
        round(
            oportunidade[
                "deal_score"
            ],
            2
        )
    )

    print(
        "Confiança atual:",
        oportunidade[
            "confianca"
        ]
    )

    print(
        "Opportunity Score atual:",
        oportunidade[
            "opportunity_score"
        ]
    )

    if nova_oferta_mesmo_produto:
        print(
            "🔄 O Product ID continua o mesmo, "
            "mas o Item ID mudou."
        )

        print(
            "➡️ Isso é uma NOVA OFERTA de hoje, "
            "não um carryover."
        )

    if oportunidade_aprovada(
        oportunidade
    ):
        if nova_oferta_mesmo_produto:
            print(
                "✅ Nova oferta do produto de ontem "
                "está elegível hoje."
            )

        else:
            print(
                "✅ Campeão de ontem continua "
                "elegível como carryover."
            )

    else:
        if nova_oferta_mesmo_produto:
            print(
                "❌ A nova oferta do produto de ontem "
                "não atingiu os mínimos atuais."
            )

        else:
            print(
                "❌ Campeão de ontem perdeu força "
                "e não será carregado para hoje."
            )

        return None

    return oportunidade


# ============================================================
# PRIORIDADE: HOJE X CARRYOVER
# ============================================================

def montar_ranking_final(
    oportunidades_hoje,
    carryover
):
    """
    Regra principal:

    1. Novos de hoje têm prioridade.
    2. Só um campeão de ontem pode sobreviver.
    3. O campeão antigo só passa na frente se:
       - score atual >= SUPER_HOT_SCORE_MIN
       - diferença para o melhor novo aprovado
         >= SUPER_HOT_DIFERENCA_MIN
    """

    novas_aprovadas = [
        oportunidade
        for oportunidade
        in oportunidades_hoje
        if oportunidade_aprovada(
            oportunidade
        )
    ]

    novas_reprovadas = [
        oportunidade
        for oportunidade
        in oportunidades_hoje
        if not oportunidade_aprovada(
            oportunidade
        )
    ]

    novas_aprovadas.sort(
        key=lambda item: item[
            "opportunity_score"
        ],
        reverse=True
    )

    novas_reprovadas.sort(
        key=lambda item: item[
            "opportunity_score"
        ],
        reverse=True
    )

    # Se o mesmo Product ID reapareceu nas trends
    # de hoje, ele já é tratado como oportunidade
    # atual. Não duplicamos como carryover.
    if carryover:
        repetido_hoje = any(
            oportunidade.get(
                "product_id"
            )
            == carryover.get(
                "product_id"
            )
            for oportunidade
            in oportunidades_hoje
        )

        if repetido_hoje:
            print(
                "\nℹ️ O campeão de ontem reapareceu "
                "nas tendências de hoje."
            )

            print(
                "Ele será tratado como oportunidade "
                "de HOJE, sem duplicar carryover."
            )

            carryover = None

    if not carryover:
        return (
            novas_aprovadas
            + novas_reprovadas
        )

    if not oportunidade_aprovada(
        carryover
    ):
        return (
            novas_aprovadas
            + novas_reprovadas
        )

    if not novas_aprovadas:
        print(
            "\n👑 Não há novo aprovado hoje."
        )

        print(
            "O campeão revalidado de ontem "
            "fica como primeira opção atual."
        )

        return (
            [carryover]
            + novas_reprovadas
        )

    melhor_novo = novas_aprovadas[0]

    diferenca = (
        carryover[
            "opportunity_score"
        ]
        - melhor_novo[
            "opportunity_score"
        ]
    )

    super_hot = (
        carryover[
            "opportunity_score"
        ]
        >= SUPER_HOT_SCORE_MIN

        and diferenca
        >= SUPER_HOT_DIFERENCA_MIN
    )

    carryover[
        "super_hot"
    ] = super_hot

    carryover[
        "diferenca_melhor_novo"
    ] = round(
        diferenca,
        2
    )

    carryover[
        "melhor_novo_score"
    ] = melhor_novo[
        "opportunity_score"
    ]

    if super_hot:
        print(
            "\n🚨 SUPER HOT — CAMPEÃO ANTIGO"
        )

        print(
            "Produto:",
            carryover[
                "produto"
            ]
        )

        print(
            "Score atual:",
            carryover[
                "opportunity_score"
            ]
        )

        print(
            "Melhor novo de hoje:",
            melhor_novo[
                "opportunity_score"
            ]
        )

        print(
            "Diferença:",
            f"+{round(diferenca, 2)}"
        )

        print(
            "⚡ Prioridade excepcional aplicada."
        )

        return (
            [carryover]
            + novas_aprovadas
            + novas_reprovadas
        )

    print(
        "\n👑 Campeão de ontem continua HOT, "
        "mas os NOVOS DE HOJE têm prioridade."
    )

    print(
        "Campeão atual:",
        carryover[
            "opportunity_score"
        ]
    )

    print(
        "Melhor novo:",
        melhor_novo[
            "opportunity_score"
        ]
    )

    print(
        "Diferença:",
        round(
            diferenca,
            2
        )
    )

    return (
        novas_aprovadas
        + [carryover]
        + novas_reprovadas
    )

# ============================================================
# EXECUTAR RADAR
# ============================================================

def executar_radar(*, homologacao=None):

    perfil = obter_perfil()
    if homologacao is not perfil:
        raise ValueError("Homologação exige o perfil ativo e suas barreiras.")
    if perfil is not None:
        perfil.restante()
    access_token = perfil._token if perfil is not None else ACCESS_TOKEN

    if not access_token:
        print(
            "Access Token não encontrado "
            "no .env"
        )

        return

    headers = {
        "Authorization":
            f"Bearer {access_token}"
    }

    hoje = "homologacao" if perfil is not None else data_operacional_atual()

    termos = ([dict(keyword=perfil.termo, categoria="homologacao", trend_score=0)]
              if perfil is not None else buscar_top_termos())

    oportunidades_hoje = []

    print(
        "\nRADAR MERCADO LIVRE\n"
    )

    print(
        "Data operacional:",
        hoje
    )

    print(
        "Termos de HOJE selecionados:",
        len(
            termos
        )
    )

    if not termos:
        print(
            "ℹ️ Nenhuma tendência nova "
            "coletada hoje."
        )

        print(
            "O radar NÃO vai transformar "
            "trends antigas em novidades."
        )

    # ========================================================
    # NOVAS OPORTUNIDADES DE HOJE
    # ========================================================

    for termo in termos:

        keyword = termo[
            "keyword"
        ]

        categoria_interna = termo[
            "categoria"
        ]

        trend_score = termo[
            "trend_score"
        ]

        print(
            "\n================================"
        )

        print(
            "Categoria:",
            categoria_interna.upper()
        )

        print(
            "Termo:",
            keyword
        )

        print(
            "Origem: 🆕 HOJE"
        )

        print(
            "Trend Score:",
            round(
                trend_score,
                2
            )
        )

        resultado_produto = None
        termo_encontrado = None

        deadline_termo = (
            time.monotonic()
            + LIMITE_SEGUNDOS_POR_TERMO
        )
        if perfil is not None:
            deadline_termo = perfil.deadline

        try:
            for variacao in (
                ([keyword] if perfil is not None else gerar_variacoes_termo(keyword))
            ):
                verificar_prazo_termo(
                    deadline_termo
                )

                print(
                    "Tentando busca com:",
                    variacao
                )

                categorias_ml = (
                    descobrir_categorias_ml(
                        variacao,
                        headers,
                        deadline=deadline_termo
                    )
                )

                if not categorias_ml:
                    continue

                resultado_produto = (
                    encontrar_produto_por_categorias(
                        variacao,
                        categorias_ml,
                        headers,
                        termo_validacao=keyword,
                        deadline=deadline_termo
                    )
                )

                if resultado_produto:
                    termo_encontrado = (
                        variacao
                    )

                    break

        except PrazoTermoEsgotado:
            print(
                "⏱️ Limite de",
                LIMITE_SEGUNDOS_POR_TERMO,
                "segundos atingido para este termo."
            )

            print(
                "➡️ Termo ignorado; radar continua "
                "com os próximos."
            )

            continue

        if not resultado_produto:
            print(
                "Nenhum produto compatível "
                "encontrado nas categorias "
                "candidatas."
            )

            continue

        produto = resultado_produto[
            "produto"
        ]

        category_id = (
            resultado_produto[
                "category_id"
            ]
        )

        category_name = (
            resultado_produto[
                "category_name"
            ]
        )

        product_id = produto.get(
            "id"
        )

        nome_produto = produto.get(
            "name"
        )

        print(
            "Termo usado na busca:",
            termo_encontrado
        )

        print(
            "Categoria utilizada:",
            category_name,
            "|",
            category_id
        )

        print(
            "Produto:",
            nome_produto
        )

        try:
            ofertas = buscar_ofertas(
                product_id,
                headers,
                deadline=deadline_termo
            )

        except PrazoTermoEsgotado:
            print(
                "⏱️ O termo atingiu o limite "
                "antes da consulta de ofertas."
            )

            print(
                "➡️ Termo ignorado; radar continua."
            )

            continue

        if not ofertas:
            print(
                "Nenhuma oferta encontrada."
            )

            continue

        print(
            "Ofertas encontradas:",
            len(
                ofertas
            )
        )

        if perfil is None:
            salvar_ofertas_no_banco(product_id, ofertas)

        ranking = calcular_deal_score(
            ofertas
        )

        if not ranking:
            print(
                "Não foi possível calcular "
                "Deal Score."
            )

            continue

        melhor = ranking[0]

        melhor_oferta = melhor[
            "oferta"
        ]

        item_id = melhor_oferta.get(
            "item_id"
        )

        pagina_produto = (
            montar_pagina_produto(
                product_id
            )
        )

        shipping = (
            melhor_oferta.get(
                "shipping"
            )
            or {}
        )

        preco = melhor_oferta.get(
            "price"
        )

        opportunity_score = (
            calcular_opportunity_score(
                trend_score,
                melhor[
                    "deal_score"
                ]
            )
        )

        print(
            "\n🔥 MELHOR OFERTA"
        )

        print(
            "Product ID:",
            product_id
        )

        print(
            "Item ID:",
            item_id
        )

        print()

        print(
            "🔗 Página do produto:"
        )

        print(
            pagina_produto
            or "Não disponível."
        )

        print()

        print(
            "⚠️ Item ID exato da oferta:",
            item_id
        )

        print(
            "Preço:",
            formatar_preco(
                preco
            )
        )

        print(
            "Loja oficial:",
            (
                "Sim"
                if melhor_oferta.get(
                    "official_store_id"
                )
                else "Não"
            )
        )

        print(
            "Frete grátis:",
            (
                "Sim"
                if shipping.get(
                    "free_shipping"
                )
                else "Não"
            )
        )

        print(
            "Deal Score:",
            round(
                melhor[
                    "deal_score"
                ],
                2
            )
        )

        print(
            "Confiança:",
            melhor[
                "fator_confianca"
            ]
        )

        print(
            "Opportunity Score:",
            opportunity_score
        )

        oportunidades_hoje.append({
            "categoria":
                categoria_interna,

            "termo":
                keyword,

            "produto":
                nome_produto,

            "product_id":
                product_id,

            "item_id":
                item_id,

            "pagina_produto":
                pagina_produto,

            "preco":
                preco,

            "trend_score":
                trend_score,

            "deal_score":
                melhor[
                    "deal_score"
                ],

            "confianca":
                melhor[
                    "fator_confianca"
                ],

            "opportunity_score":
                opportunity_score,

            "origem_oportunidade":
                "hoje",

            "carryover_de_id":
                None,

            "super_hot":
                False
        })

    # ========================================================
    # CAMPEÃO DE ONTEM / NOVA OFERTA DO MESMO PRODUTO
    # ========================================================

    if perfil is not None:
        perfil.restante()
        return perfil.resumo()

    revalidado_ontem = revalidar_campeao_ontem(
        headers
    )

    carryover = None

    if revalidado_ontem:
        if revalidado_ontem.get(
            "nova_oferta_mesmo_produto"
        ):
            item_revalidado = revalidado_ontem.get(
                "item_id"
            )

            ja_esta_nas_oportunidades = any(
                oportunidade.get(
                    "item_id"
                )
                == item_revalidado
                for oportunidade
                in oportunidades_hoje
            )

            if ja_esta_nas_oportunidades:
                print(
                    "\nℹ️ A nova oferta do produto "
                    "de ontem já apareceu no radar "
                    "de hoje."
                )

                print(
                    "Ela não será duplicada."
                )

            else:
                print(
                    "\n🆕 A melhor oferta atual do "
                    "produto de ontem usa outro Item ID."
                )

                print(
                    "Ela entra no grupo de oportunidades "
                    "de HOJE."
                )

                oportunidades_hoje.append(
                    revalidado_ontem
                )

        else:
            carryover = revalidado_ontem

    # ========================================================
    # RANKING COM PRIORIDADE TEMPORAL
    # ========================================================

    ranking_final = montar_ranking_final(
        oportunidades_hoje,
        carryover
    )

    if not ranking_final:
        print(
            "\nNenhuma oportunidade atual "
            "encontrada."
        )

        return

    print(
        "\n\n================================"
    )

    print(
        "🏆 RANKING FINAL DE OPORTUNIDADES"
    )

    print(
        "================================"
    )

    print(
        "Regra:"
    )

    print(
        "🆕 Novos de hoje primeiro."
    )

    print(
        "👑 Campeão de ontem depois."
    )

    print(
        "🚨 Exceto se for SUPER HOT."
    )

    for posicao, oportunidade in enumerate(
        ranking_final,
        start=1
    ):
        print(
            "\n----------------------------"
        )

        print(
            "Prioridade:",
            posicao
        )

        origem = oportunidade.get(
            "origem_oportunidade",
            "hoje"
        )

        if origem == "carryover":
            if oportunidade.get(
                "super_hot"
            ):
                print(
                    "Origem: 🚨 SUPER HOT "
                    "DE ONTEM"
                )

            else:
                print(
                    "Origem: 👑 CAMPEÃO "
                    "DE ONTEM"
                )

        elif oportunidade.get(
            "nova_oferta_mesmo_produto"
        ):
            print(
                "Origem: 🆕 NOVA OFERTA DE HOJE "
                "(produto de ontem)"
            )

            print(
                "Item anterior:",
                oportunidade.get(
                    "item_id_anterior"
                )
            )

        else:
            print(
                "Origem: 🆕 OPORTUNIDADE "
                "DE HOJE"
            )

        categoria = (
            oportunidade.get(
                "categoria"
            )
            or "-"
        )

        print(
            "Categoria:",
            categoria.upper()
        )

        print(
            "Termo:",
            oportunidade.get(
                "termo"
            )
        )

        print(
            "Produto:",
            oportunidade.get(
                "produto"
            )
        )

        print(
            "Product ID:",
            oportunidade.get(
                "product_id"
            )
        )

        print(
            "Item ID:",
            oportunidade.get(
                "item_id"
            )
        )

        print()

        print(
            "🔗 Página do produto:"
        )

        print(
            oportunidade.get(
                "pagina_produto"
            )
            or "Não disponível."
        )

        print()

        print(
            "⚠️ Item ID exato da oferta:",
            oportunidade.get(
                "item_id"
            )
        )

        print(
            "Preço:",
            formatar_preco(
                oportunidade.get(
                    "preco"
                )
            )
        )

        print(
            "Trend Score:",
            round(
                oportunidade.get(
                    "trend_score",
                    0
                ),
                2
            )
        )

        if origem == "carryover":
            print(
                "Trend origem:",
                oportunidade.get(
                    "trend_origem"
                )
            )

            print(
                "Score de ontem:",
                oportunidade.get(
                    "score_ontem"
                )
            )

        print(
            "Deal Score:",
            round(
                oportunidade.get(
                    "deal_score",
                    0
                ),
                2
            )
        )

        print(
            "Confiança:",
            oportunidade.get(
                "confianca"
            )
        )

        print(
            "Opportunity Score:",
            round(
                oportunidade.get(
                    "opportunity_score",
                    0
                ),
                2
            )
        )

        if oportunidade.get(
            "super_hot"
        ):
            print(
                "🚨 SUPER HOT confirmado."
            )

            print(
                "Diferença para o melhor novo:",
                oportunidade.get(
                    "diferenca_melhor_novo"
                )
            )

        aprovado = oportunidade_aprovada(
            oportunidade
        )

        if aprovado:
            entrou_na_fila = (
                salvar_candidato_fila(
                    categoria=
                        oportunidade.get(
                            "categoria"
                        ),

                    termo=
                        oportunidade.get(
                            "termo"
                        ),

                    product_id=
                        oportunidade.get(
                            "product_id"
                        ),

                    item_id=
                        oportunidade.get(
                            "item_id"
                        ),

                    produto=
                        oportunidade.get(
                            "produto"
                        ),

                    preco=
                        oportunidade.get(
                            "preco"
                        ),

                    trend_score=
                        oportunidade.get(
                            "trend_score"
                        ),

                    deal_score=
                        oportunidade.get(
                            "deal_score"
                        ),

                    confianca=
                        oportunidade.get(
                            "confianca"
                        ),

                    opportunity_score=
                        oportunidade.get(
                            "opportunity_score"
                        ),

                    origem_oportunidade=
                        origem,

                    carryover_de_id=
                        oportunidade.get(
                            "carryover_de_id"
                        )
                )
            )

            if entrou_na_fila:
                print(
                    "Status: ✅ ADICIONADO À FILA"
                )

                if origem == "hoje":
                    if oportunidade.get(
                        "nova_oferta_mesmo_produto"
                    ):
                        print(
                            "🔄 Nova oferta do mesmo produto: "
                            "não repetimos chamada de Gemini "
                            "sem necessidade."
                        )

                    else:
                        analisar_produto_novo_fila(
                            oportunidade
                        )

                else:
                    print(
                        "👑 Carryover revalidado: "
                        "não repetimos chamada de "
                        "Gemini sem necessidade."
                    )

                print(
                    "➡️ Abra a página do produto "
                    "acima para gerar o link "
                    "oficial de afiliado."
                )

            else:
                print(
                    "Status: 🔒 NÃO ADMITIDA — duplicidade ou triagem comercial bloqueada."
                )

        else:
            print(
                "Status: ❌ NÃO APROVADO"
            )


# ============================================================
# INICIAR
# ============================================================

if __name__ == "__main__":
    executar_radar()

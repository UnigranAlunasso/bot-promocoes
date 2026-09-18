import os

import httpx
from dotenv import load_dotenv

from banco import salvar_tendencia


load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv(
    "MERCADO_LIVRE_ACCESS_TOKEN"
)

HTTP_TIMEOUT = 15


def buscar_tendencias():
    if not ACCESS_TOKEN:
        print(
            "❌ MERCADO_LIVRE_ACCESS_TOKEN "
            "não encontrado."
        )

        return False

    headers = {
        "Authorization":
            f"Bearer {ACCESS_TOKEN}"
    }

    try:
        resposta = httpx.get(
            f"{BASE_URL}/trends/MLB",
            headers=headers,
            timeout=HTTP_TIMEOUT
        )

    except httpx.TimeoutException:
        print(
            "❌ Timeout ao consultar tendências "
            "do Mercado Livre."
        )

        return False

    except httpx.RequestError as erro:
        print(
            "❌ Erro de conexão ao consultar "
            "tendências:"
        )

        print(
            erro
        )

        return False

    print(
        "Status:",
        resposta.status_code
    )

    if resposta.status_code != 200:
        print(
            "Erro:"
        )

        print(
            resposta.text[:1000]
        )

        return False

    try:
        tendencias = resposta.json()

    except Exception as erro:
        print(
            "❌ A resposta de tendências "
            "não é JSON válido:"
        )

        print(
            erro
        )

        return False

    if not isinstance(
        tendencias,
        list
    ):
        print(
            "❌ Formato inesperado na "
            "resposta de tendências."
        )

        return False

    print(
        "Quantidade recebida pela API:",
        len(
            tendencias
        )
    )

    if not tendencias:
        print(
            "ℹ️ A API retornou zero tendências."
        )

        return False

    print(
        "\nPrimeira tendência completa:"
    )

    print(
        tendencias[0]
    )

    print(
        "\nTENDÊNCIAS DO MERCADO LIVRE\n"
    )

    salvas = 0

    for ordem_api, tendencia in enumerate(
        tendencias,
        start=1
    ):
        keyword = (
            tendencia.get(
                "keyword"
            )
            if isinstance(
                tendencia,
                dict
            )
            else None
        )

        url = (
            tendencia.get(
                "url"
            )
            if isinstance(
                tendencia,
                dict
            )
            else None
        )

        if not keyword:
            print(
                "⚠️ Tendência ignorada "
                "sem keyword | ordem:",
                ordem_api
            )

            continue

        if ordem_api <= 10:
            tipo = "crescimento"
            posicao = ordem_api

        elif ordem_api <= 30:
            tipo = "mais_desejada"
            posicao = (
                ordem_api
                - 10
            )

        else:
            tipo = "popular"
            posicao = (
                ordem_api
                - 30
            )

        print(
            ordem_api,
            "-",
            keyword,
            "| Tipo:",
            tipo,
            "| Posição no grupo:",
            posicao
        )

        salvar_tendencia(
            keyword,
            url,
            "mercado_livre",
            posicao,
            tipo,
            ordem_api
        )

        salvas += 1

    print(
        "\nTendências salvas:",
        salvas
    )

    return (
        salvas > 0
    )


if __name__ == "__main__":
    raise SystemExit(
        0
        if buscar_tendencias()
        else 1
    )
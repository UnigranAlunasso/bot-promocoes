import argparse
import os
import sqlite3
import tempfile
from pathlib import Path

import httpx

import banco
from dotenv import load_dotenv


load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")
HTTP_TIMEOUT = 15


def buscar_tendencias(salvar_tendencia_fn=None):
    if not ACCESS_TOKEN:
        print("❌ MERCADO_LIVRE_ACCESS_TOKEN não encontrado.")
        return False

    if salvar_tendencia_fn is None:
        print("❌ Persistência não configurada. Use executar().")
        return False

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    try:
        resposta = httpx.get(
            f"{BASE_URL}/trends/MLB",
            headers=headers,
            timeout=HTTP_TIMEOUT
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao consultar tendências do Mercado Livre.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao consultar tendências:", erro)
        return False

    print("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text[:500])
        return False

    try:
        tendencias = resposta.json()
    except ValueError as erro:
        print("❌ A resposta de tendências não é JSON válido:", erro)
        return False

    if not isinstance(tendencias, list):
        print("❌ Formato inesperado na resposta de tendências.")
        return False

    print("Quantidade recebida pela API:", len(tendencias))

    if not tendencias:
        print("ℹ️ A API retornou zero tendências.")
        return False

    print("\nTENDÊNCIAS DO MERCADO LIVRE\n")

    salvas = 0

    for ordem_api, tendencia in enumerate(tendencias, start=1):
        keyword = (
            tendencia.get("keyword")
            if isinstance(tendencia, dict)
            else None
        )
        url = (
            tendencia.get("url")
            if isinstance(tendencia, dict)
            else None
        )

        if not keyword:
            print(
                "⚠️ Tendência ignorada sem keyword | ordem:",
                ordem_api,
            )
            continue

        if ordem_api <= 10:
            tipo = "crescimento"
            posicao = ordem_api
        elif ordem_api <= 30:
            tipo = "mais_desejada"
            posicao = ordem_api - 10
        else:
            tipo = "popular"
            posicao = ordem_api - 30

        print(
            ordem_api,
            "-",
            keyword,
            "| Tipo:",
            tipo,
            "| Posição no grupo:",
            posicao,
        )

        salvar_tendencia_fn(
            keyword,
            url,
            "mercado_livre",
            posicao,
            tipo,
            ordem_api,
        )
        salvas += 1

    print("\nTendências salvas:", salvas)
    return salvas > 0


def preparar_banco_teste(caminho):
    conexao = sqlite3.connect(caminho)
    try:
        conexao.execute(
            """
            CREATE TABLE trends (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword TEXT NOT NULL,
                url TEXT,
                fonte TEXT NOT NULL,
                posicao INTEGER,
                tipo TEXT,
                ordem_api INTEGER
            )
            """
        )
        conexao.commit()
    finally:
        conexao.close()


def executar(banco_producao=False):
    caminho_original = banco.CAMINHO_BANCO

    if banco_producao:
        print("⚠️ Banco de produção selecionado explicitamente.")
        return buscar_tendencias(banco.salvar_tendencia)

    with tempfile.TemporaryDirectory(prefix="ml_tendencias_teste_") as pasta:
        caminho_teste = str(Path(pasta) / "tendencias_teste.db")
        preparar_banco_teste(caminho_teste)
        banco.CAMINHO_BANCO = caminho_teste

        try:
            print("🔒 Usando banco temporário de teste.")
            return buscar_tendencias(banco.salvar_tendencia)
        finally:
            banco.CAMINHO_BANCO = caminho_original


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Coleta tendências em banco temporário por padrão."
    )
    parser.add_argument("--banco-producao", action="store_true")
    argumentos = parser.parse_args()
    raise SystemExit(
        0 if executar(banco_producao=argumentos.banco_producao) else 1
    )

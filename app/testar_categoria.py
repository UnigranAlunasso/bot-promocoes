import os
import httpx

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")


def descobrir_categoria(termo):
    if not ACCESS_TOKEN:
        print("❌ MERCADO_LIVRE_ACCESS_TOKEN não encontrado.")
        return False

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    params = {
        "q": termo,
        "limit": 1
    }

    try:
        resposta = httpx.get(
            f"{BASE_URL}/sites/MLB/domain_discovery/search",
            headers=headers,
            params=params,
            timeout=20
        )
    except httpx.TimeoutException:
        print("❌ Timeout ao descobrir categoria.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão ao descobrir categoria:", erro)
        return False

    print("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return False

    resultados = resposta.json()

    if not resultados:
        print("Nenhuma categoria encontrada.")
        return False

    categoria = resultados[0]

    print("\nCATEGORIA ENCONTRADA\n")
    print("Termo:", termo)
    print("Categoria ID:", categoria.get("category_id"))
    print("Categoria:", categoria.get("category_name"))
    print("Domínio:", categoria.get("domain_id"))
    return True


if __name__ == "__main__":
    raise SystemExit(0 if descobrir_categoria("ps5") else 1)

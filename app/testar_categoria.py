import os
import httpx

from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.mercadolibre.com"
ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")


def descobrir_categoria(termo):
    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    params = {
        "q": termo,
        "limit": 1
    }

    resposta = httpx.get(
        f"{BASE_URL}/sites/MLB/domain_discovery/search",
        headers=headers,
        params=params,
        timeout=20
    )

    print("Status:", resposta.status_code)

    if resposta.status_code != 200:
        print("Erro:")
        print(resposta.text)
        return

    resultados = resposta.json()

    if not resultados:
        print("Nenhuma categoria encontrada.")
        return

    categoria = resultados[0]

    print("\nCATEGORIA ENCONTRADA\n")
    print("Termo:", termo)
    print("Categoria ID:", categoria.get("category_id"))
    print("Categoria:", categoria.get("category_name"))
    print("Domínio:", categoria.get("domain_id"))


if __name__ == "__main__":
    descobrir_categoria("ps5")
import os
from urllib.parse import urlsplit, urlunsplit

import httpx
from dotenv import load_dotenv


load_dotenv()

ACCESS_TOKEN = os.getenv("MERCADO_LIVRE_ACCESS_TOKEN")

URL_API_OFICIAL = "https://api.mercadolibre.com/users/me"
URL_AFILIADOS = (
    "https://www.mercadolivre.com.br/"
    "affiliate-program/api/v2/stripe/user/tags"
)

TIMEOUT = 15.0


def url_sem_query(url):
    """Mostra host/caminho sem expor parâmetros potencialmente sensíveis."""
    try:
        partes = urlsplit(str(url))
        return urlunsplit((partes.scheme, partes.netloc, partes.path, "", ""))
    except Exception:
        return "<url indisponível>"


def titulo_html(texto):
    if not texto:
        return None

    lower = texto.lower()
    inicio = lower.find("<title")
    if inicio < 0:
        return None

    inicio = lower.find(">", inicio)
    if inicio < 0:
        return None

    fim = lower.find("</title>", inicio + 1)
    if fim < 0:
        return None

    titulo = texto[inicio + 1:fim]
    titulo = " ".join(titulo.split())
    return titulo[:160] or None


def tipo_resposta(resposta):
    content_type = (
        resposta.headers.get("content-type") or ""
    ).lower()

    if "application/json" in content_type:
        return "json"

    if "text/html" in content_type:
        return "html"

    return content_type or "desconhecido"


def testar_token_api_oficial(cliente):
    print("\n================================")
    print("1) TOKEN NA API OFICIAL")
    print("================================")

    try:
        resposta = cliente.get(
            URL_API_OFICIAL,
            headers={
                "Authorization": f"Bearer {ACCESS_TOKEN}",
                "Accept": "application/json",
            },
            follow_redirects=False,
        )
    except httpx.TimeoutException:
        print("❌ Timeout na API oficial.")
        return False
    except httpx.RequestError as erro:
        print("❌ Erro de conexão na API oficial:", erro)
        return False

    print("Status:", resposta.status_code)
    print("Content-Type:", resposta.headers.get("content-type"))

    if resposta.status_code != 200:
        print("❌ O token não foi confirmado pela API oficial.")
        return False

    try:
        dados = resposta.json()
    except ValueError:
        print("❌ A API oficial respondeu 200 sem JSON.")
        return False

    if not isinstance(dados, dict) or not dados.get("id"):
        print("❌ JSON recebido, mas sem identidade de usuário confirmada.")
        return False

    print("✅ Access Token confirmado pela API oficial do Mercado Livre.")
    print("✅ Nenhum token foi exibido.")
    return True


def testar_endpoint_afiliados(cliente):
    print("\n================================")
    print("2) ENDPOINT WEB DE AFILIADOS")
    print("================================")

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}",
        "Accept": "application/json",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0 Safari/537.36"
        ),
    }

    try:
        inicial = cliente.get(
            URL_AFILIADOS,
            headers=headers,
            follow_redirects=False,
        )
    except httpx.TimeoutException:
        print("❌ Timeout no endpoint de afiliados.")
        return
    except httpx.RequestError as erro:
        print("❌ Erro de conexão no endpoint de afiliados:", erro)
        return

    print("Status inicial:", inicial.status_code)
    print("Tipo inicial:", tipo_resposta(inicial))
    print("URL inicial:", url_sem_query(inicial.url))

    location = inicial.headers.get("location")
    if location:
        print("Redirect para:", url_sem_query(location))

    # Caso ideal: o endpoint realmente aceitou a autenticação e devolveu JSON.
    if inicial.status_code == 200 and tipo_resposta(inicial) == "json":
        try:
            dados = inicial.json()
        except ValueError:
            dados = None

        tags = dados.get("tags") if isinstance(dados, dict) else None
        if isinstance(tags, list):
            print("✅ Endpoint de afiliados respondeu JSON diretamente.")
            print("Tags encontradas:", len(tags))
            print("➡️ O Bearer Token pode ser usado neste endpoint.")
            return

        print("⚠️ Veio JSON, mas não no formato esperado de tags.")
        return

    # Se já veio HTML 200, o principal bug do teste antigo aparece aqui.
    if inicial.status_code == 200 and tipo_resposta(inicial) == "html":
        titulo = titulo_html(inicial.text)
        print("⚠️ Resposta 200 é HTML, não JSON.")
        if titulo:
            print("Título da página:", titulo)
        print(
            "➡️ Isso NÃO prova acesso à API de afiliados. "
            "O teste antigo tratava esse cenário de forma ambígua."
        )

    # Segue redirects apenas para diagnóstico, sem mostrar querystring.
    try:
        final = cliente.get(
            URL_AFILIADOS,
            headers=headers,
            follow_redirects=True,
        )
    except (httpx.TimeoutException, httpx.RequestError) as erro:
        print("⚠️ Não foi possível concluir o diagnóstico de redirects:", erro)
        return

    print("\n--- DIAGNÓSTICO APÓS REDIRECTS ---")
    print("Status final:", final.status_code)
    print("Tipo final:", tipo_resposta(final))
    print("URL final:", url_sem_query(final.url))
    print("Quantidade de redirects:", len(final.history))

    if final.history:
        for indice, etapa in enumerate(final.history, start=1):
            destino = etapa.headers.get("location")
            print(
                f"Redirect {indice}: "
                f"{etapa.status_code} -> "
                f"{url_sem_query(destino) if destino else '<sem location>'}"
            )

    if tipo_resposta(final) == "html":
        titulo = titulo_html(final.text)
        if titulo:
            print("Título final:", titulo)

        print("\n================================")
        print("CONCLUSÃO")
        print("================================")
        print(
            "❌ O Access Token da API oficial não demonstrou acesso "
            "ao endpoint web de afiliados."
        )
        print(
            "ℹ️ Não vamos copiar cookies, tokens de sessão ou credenciais "
            "do navegador para contornar isso."
        )
        print(
            "➡️ A validação do afiliado.py deve continuar independente "
            "da sessão privada do navegador."
        )
        return

    print("\n⚠️ Resultado diferente do esperado; use a saída acima para diagnóstico.")


def main():
    print("\nTESTE SEGURO DA API / ENDPOINT DE AFILIADOS\n")

    if not ACCESS_TOKEN:
        print("❌ MERCADO_LIVRE_ACCESS_TOKEN não encontrado no .env")
        raise SystemExit(1)

    with httpx.Client(timeout=TIMEOUT) as cliente:
        token_ok = testar_token_api_oficial(cliente)

        if not token_ok:
            print(
                "\n🔒 Teste encerrado: primeiro precisamos de um Access "
                "Token válido na API oficial."
            )
            raise SystemExit(2)

        testar_endpoint_afiliados(cliente)


if __name__ == "__main__":
    main()

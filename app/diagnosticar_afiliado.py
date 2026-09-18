import base64
import json
import re
import socket
import subprocess
import tempfile
import time
from urllib.parse import urlparse

from afiliado import (
    BROWSER_TIMEOUT,
    buscar_item_fila,
    cdp,
    listar_alvos_devtools,
    localizar_navegador,
    normalizar_ml_id,
    porta_local_livre,
    preparar_social_para_browser,
    resolver_http,
    url_social_ml,
    ws_conectar,
    ws_enviar,
    ws_receber,
)


def endpoint_sem_query(url):
    try:
        p = urlparse(url)
        return f"{p.scheme}://{p.netloc}{p.path}"
    except Exception:
        return url


def host_ml(host):
    host = (host or "").lower().rstrip(".")

    return (
        host == "mercadolivre.com.br"
        or host.endswith(".mercadolivre.com.br")
        or host == "mercadolibre.com"
        or host.endswith(".mercadolibre.com")
    )


def achar_caminhos(objeto, procurado, limite=15):
    procurado = (procurado or "").upper()

    if not procurado:
        return []

    saida = []
    visitados = 0

    def andar(valor, caminho="$", profundidade=0):
        nonlocal visitados

        if (
            profundidade > 12
            or len(saida) >= limite
            or visitados > 40000
        ):
            return

        visitados += 1

        if isinstance(valor, (str, int, float)):
            if procurado in str(valor).upper():
                saida.append(caminho)

            return

        if isinstance(valor, list):
            for indice, item in enumerate(valor[:200]):
                andar(
                    item,
                    f"{caminho}[{indice}]",
                    profundidade + 1,
                )

            return

        if isinstance(valor, dict):
            for chave, item in list(valor.items())[:300]:
                andar(
                    item,
                    f"{caminho}.{chave}",
                    profundidade + 1,
                )

    andar(objeto)

    return saida


def capturar_rede(
    social_url,
    item_esperado,
    product_esperado,
):
    navegador = localizar_navegador()

    if not navegador:
        print("❌ Edge/Chrome não encontrado.")
        return

    porta = porta_local_livre()

    with tempfile.TemporaryDirectory(
        prefix="ml_diag_net_"
    ) as perfil:

        comando = [
            navegador,
            "--headless=new",
            "--disable-gpu",
            "--disable-extensions",
            "--disable-sync",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-cache",
            "--disable-application-cache",
            "--window-size=1280,900",
            "--lang=pt-BR",
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={porta}",
            f"--user-data-dir={perfil}",
            preparar_social_para_browser(
                social_url
            ),
        ]

        processo = subprocess.Popen(
            comando,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        try:
            limite = (
                time.monotonic()
                + BROWSER_TIMEOUT
            )

            target = None

            while time.monotonic() < limite:
                for candidato in listar_alvos_devtools(
                    porta
                ):
                    if (
                        candidato.get("type") == "page"
                        and candidato.get(
                            "webSocketDebuggerUrl"
                        )
                        and url_social_ml(
                            candidato.get("url")
                            or ""
                        )
                    ):
                        target = candidato
                        break

                if target:
                    break

                time.sleep(0.25)

            if not target:
                print(
                    "❌ A /social não apareceu no DevTools."
                )
                return

            sock = ws_conectar(
                target[
                    "webSocketDebuggerUrl"
                ],
                timeout=5,
            )

            try:
                cdp(
                    sock,
                    1,
                    "Network.enable",
                    {},
                    timeout=5,
                )

                cdp(
                    sock,
                    2,
                    "Page.enable",
                    {},
                    timeout=5,
                )

                cdp(
                    sock,
                    3,
                    "Network.setCacheDisabled",
                    {
                        "cacheDisabled": True
                    },
                    timeout=5,
                )

                # IMPORTANTE:
                #
                # Não usamos cdp() para Page.reload.
                #
                # A versão anterior fazia isso e,
                # enquanto cdp() esperava a resposta
                # do reload, eventos Network.responseReceived
                # podiam ser descartados.
                #
                # Agora enviamos o comando cru e
                # imediatamente começamos a ler TODOS
                # os eventos do socket.

                ws_enviar(
                    sock,
                    json.dumps({
                        "id": 100,
                        "method": "Page.reload",
                        "params": {
                            "ignoreCache": True
                        },
                    }),
                )

                respostas = {}

                fim = (
                    time.monotonic()
                    + 15
                )

                while time.monotonic() < fim:
                    sock.settimeout(
                        0.75
                    )

                    try:
                        mensagem = json.loads(
                            ws_receber(
                                sock
                            )
                        )

                    except socket.timeout:
                        continue

                    except Exception:
                        continue

                    if (
                        mensagem.get("method")
                        != "Network.responseReceived"
                    ):
                        continue

                    params = (
                        mensagem.get("params")
                        or {}
                    )

                    resposta = (
                        params.get("response")
                        or {}
                    )

                    url = (
                        resposta.get("url")
                        or ""
                    )

                    try:
                        host = urlparse(
                            url
                        ).hostname

                    except Exception:
                        continue

                    if not host_ml(
                        host
                    ):
                        continue

                    request_id = params.get(
                        "requestId"
                    )

                    if not request_id:
                        continue

                    respostas[
                        request_id
                    ] = {
                        "url":
                            url,

                        "status":
                            resposta.get(
                                "status"
                            ),

                        "mime":
                            resposta.get(
                                "mimeType"
                            )
                            or "",

                        "tipo":
                            params.get(
                                "type"
                            )
                            or "",
                    }

                print()
                print(
                    "================================"
                )
                print(
                    "🌐 NETWORK CAPTURADO"
                )
                print(
                    "================================"
                )

                print(
                    "Respostas ML capturadas:",
                    len(respostas)
                )

                candidatos = []
                achados = []

                proximo_id = 1000

                for (
                    request_id,
                    meta
                ) in respostas.items():

                    url_lower = (
                        meta["url"]
                        .lower()
                    )

                    mime_lower = (
                        meta["mime"]
                        .lower()
                    )

                    interessante = (
                        meta["tipo"]
                        in {
                            "XHR",
                            "Fetch"
                        }
                        or "json"
                        in mime_lower
                        or "/api/"
                        in url_lower
                        or "affiliate"
                        in url_lower
                        or "offer"
                        in url_lower
                        or "social"
                        in url_lower
                        or "landing"
                        in url_lower
                        or "reco"
                        in url_lower
                        or "recommend"
                        in url_lower
                    )

                    if not interessante:
                        continue

                    candidatos.append(
                        meta
                    )

                    try:
                        resposta_body = cdp(
                            sock,
                            proximo_id,
                            "Network.getResponseBody",
                            {
                                "requestId":
                                    request_id
                            },
                            timeout=4,
                        )

                        proximo_id += 1

                        resultado = (
                            resposta_body.get(
                                "result",
                                {}
                            )
                        )

                        corpo = (
                            resultado.get(
                                "body"
                            )
                            or ""
                        )

                        if resultado.get(
                            "base64Encoded"
                        ):
                            corpo = (
                                base64
                                .b64decode(
                                    corpo
                                )
                                .decode(
                                    "utf-8",
                                    errors="replace",
                                )
                            )

                    except Exception:
                        continue

                    corpo_upper = (
                        corpo.upper()
                    )

                    contem_item = bool(
                        item_esperado
                        and item_esperado.upper()
                        in corpo_upper
                    )

                    contem_product = bool(
                        product_esperado
                        and product_esperado.upper()
                        in corpo_upper
                    )

                    if (
                        not contem_item
                        and not contem_product
                    ):
                        continue

                    ids_mlb = sorted(
                        set(
                            valor.upper()
                            for valor
                            in re.findall(
                                r"\bMLB\d{5,}\b",
                                corpo,
                                flags=re.IGNORECASE,
                            )
                        )
                    )

                    caminhos_item = []
                    caminhos_product = []

                    try:
                        dados = json.loads(
                            corpo
                        )

                        if contem_item:
                            caminhos_item = achar_caminhos(
                                dados,
                                item_esperado,
                            )

                        if contem_product:
                            caminhos_product = achar_caminhos(
                                dados,
                                product_esperado,
                            )

                    except Exception:
                        pass

                    achados.append({
                        **meta,

                        "contem_item":
                            contem_item,

                        "contem_product":
                            contem_product,

                        "ids_mlb":
                            ids_mlb,

                        "caminhos_item":
                            caminhos_item,

                        "caminhos_product":
                            caminhos_product,
                    })

                print(
                    "Respostas candidatas:",
                    len(candidatos)
                )

                # ================================================
                # MOSTRAR ENDPOINTS CANDIDATOS
                # ================================================

                print()
                print(
                    "================================"
                )
                print(
                    "📡 ENDPOINTS CANDIDATOS"
                )
                print(
                    "================================"
                )

                if not candidatos:
                    print(
                        "Nenhum endpoint XHR/Fetch/API "
                        "candidato foi capturado."
                    )

                else:
                    vistos = set()

                    for meta in candidatos:
                        endpoint = endpoint_sem_query(
                            meta["url"]
                        )

                        chave = (
                            endpoint,
                            meta["status"],
                            meta["tipo"],
                            meta["mime"],
                        )

                        if chave in vistos:
                            continue

                        vistos.add(
                            chave
                        )

                        print(
                            f"{meta['status']} | "
                            f"{meta['tipo'] or '-'} | "
                            f"{meta['mime'] or '-'} | "
                            f"{endpoint}"
                        )

                # ================================================
                # RESPOSTAS COM OS IDs ESPERADOS
                # ================================================

                print()
                print(
                    "================================"
                )
                print(
                    "🎯 RESPOSTAS COM A IDENTIDADE ESPERADA"
                )
                print(
                    "================================"
                )

                if not achados:
                    print(
                        "Nenhuma resposta capturada continha "
                        "o Item ID ou Product ID esperado."
                    )

                    return

                for indice, achado in enumerate(
                    achados,
                    start=1,
                ):
                    print()
                    print(
                        f"Recurso {indice}"
                    )

                    print(
                        "Endpoint:",
                        endpoint_sem_query(
                            achado[
                                "url"
                            ]
                        )
                    )

                    print(
                        "HTTP:",
                        achado[
                            "status"
                        ]
                    )

                    print(
                        "Tipo:",
                        achado[
                            "tipo"
                        ]
                    )

                    print(
                        "Content-Type:",
                        achado[
                            "mime"
                        ]
                    )

                    print(
                        "Contém Item ID esperado:",
                        (
                            "sim"
                            if achado[
                                "contem_item"
                            ]
                            else "não"
                        ),
                    )

                    print(
                        "Contém Product ID esperado:",
                        (
                            "sim"
                            if achado[
                                "contem_product"
                            ]
                            else "não"
                        ),
                    )

                    print(
                        "Quantidade de IDs MLB no corpo:",
                        len(
                            achado[
                                "ids_mlb"
                            ]
                        ),
                    )

                    if achado[
                        "caminhos_item"
                    ]:
                        print(
                            "Caminhos do Item ID esperado:"
                        )

                        for caminho in achado[
                            "caminhos_item"
                        ]:
                            print(
                                "  -",
                                caminho
                            )

                    if achado[
                        "caminhos_product"
                    ]:
                        print(
                            "Caminhos do Product ID esperado:"
                        )

                        for caminho in achado[
                            "caminhos_product"
                        ]:
                            print(
                                "  -",
                                caminho
                            )

            finally:
                try:
                    sock.close()

                except Exception:
                    pass

        finally:
            try:
                processo.terminate()

                processo.wait(
                    timeout=3
                )

            except Exception:
                try:
                    processo.kill()

                except Exception:
                    pass


def executar():
    print()
    print(
        "DIAGNÓSTICO DE REDE DO LINK AFILIADO - V2"
    )
    print(
        "NÃO ALTERA O BANCO"
    )
    print()

    try:
        id_fila = int(
            input(
                "ID da fila: "
            ).strip()
        )

    except ValueError:
        print(
            "❌ ID inválido."
        )

        return

    item = buscar_item_fila(
        id_fila
    )

    if not item:
        print(
            "❌ ID da fila não encontrado."
        )

        return

    product_id = normalizar_ml_id(
        item[2]
    )

    item_id = normalizar_ml_id(
        item[3]
    )

    print(
        "Product ID esperado:",
        product_id
    )

    print(
        "Item ID esperado:",
        item_id
    )

    affiliate_url = input(
        "Cole o link meli.la: "
    ).strip()

    resolucao = resolver_http(
        affiliate_url
    )

    if not resolucao.get(
        "sucesso"
    ):
        print(
            "❌ Não foi possível seguir o meli.la."
        )

        print(
            resolucao.get(
                "motivo"
            )
        )

        return

    destino = resolucao.get(
        "destino"
    )

    if (
        not destino
        or not url_social_ml(
            destino
        )
    ):
        print(
            "Destino não terminou em /social."
        )

        print(
            "Destino:",
            endpoint_sem_query(
                destino
            )
        )

        return

    print()
    print(
        "✅ /social encontrada."
    )

    print(
        "Capturando a rede sem descartar "
        "eventos do reload..."
    )

    capturar_rede(
        destino,
        item_id,
        product_id,
    )


if __name__ == "__main__":
    executar()
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import struct
import subprocess
import time
from html import unescape as html_unescape
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse

import httpx
from dotenv import load_dotenv

from revalidar_oferta import revalidar_fila
from caminhos import resolver_caminho_banco
from seguranca_publicacao import garantir_seguranca_operacional


# ============================================================
# CONFIGURAÇÃO
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent
CAMINHO_BANCO = resolver_caminho_banco()
ENV_PATH = BASE_DIR / ".env"

load_dotenv(ENV_PATH)

HTTP_TIMEOUT = 15
CDP_HTTP_TIMEOUT = 1.5
EDGE_AFILIADO_TIMEOUT = 25

EDGE_AFILIADO_PROFILE = Path(
    os.getenv(
        "MERCADO_LIVRE_EDGE_AFILIADO_PROFILE",
        str(BASE_DIR / "data" / "edge_afiliado"),
    )
)

# Etiqueta observada no próprio gerador de afiliados.
# Se um dia trocar, basta definir MERCADO_LIVRE_AFILIADO_TAG no .env.
MERCADO_LIVRE_AFILIADO_TAG = os.getenv(
    "MERCADO_LIVRE_AFILIADO_TAG",
    "araujohugo20221206191104",
).strip()


# ============================================================
# UTILITÁRIOS
# ============================================================

def normalizar_ml_id(valor):
    valor = str(valor or "").strip().upper()
    achado = re.fullmatch(r"MLB[-_]?(\d+)", valor)
    return f"MLB{achado.group(1)}" if achado else None


def formatar_preco(valor):
    if valor is None:
        return "-"

    try:
        valor = float(valor)
    except (TypeError, ValueError):
        return str(valor)

    texto = (
        f"{valor:,.2f}"
        .replace(",", "X")
        .replace(".", ",")
        .replace("X", ".")
    )
    return f"R$ {texto}"


def host_mercado_livre(host):
    host = (host or "").lower().rstrip(".")
    return (
        host == "mercadolivre.com.br"
        or host.endswith(".mercadolivre.com.br")
    )


def url_social_ml(url):
    try:
        parsed = urlparse(url)
    except Exception:
        return False

    if not host_mercado_livre(parsed.hostname):
        return False

    path = unquote(parsed.path or "").lower()
    return path == "/social" or path.startswith("/social/")


def normalizar_url(valor):
    if not valor:
        return None

    valor = html_unescape(str(valor).strip().strip("\"'"))
    valor = (
        valor
        .replace(r"\/", "/")
        .replace(r"\u002F", "/")
        .replace(r"\u002f", "/")
        .replace(r"\u003A", ":")
        .replace(r"\u003a", ":")
        .replace(r"\u0026", "&")
    )

    if valor.startswith("//"):
        valor = "https:" + valor

    try:
        parsed = urlparse(valor)
    except Exception:
        return None

    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None

    return valor


def sanitizar_url(url):
    """Remove tracking e mantém somente parâmetros usados como prova."""
    if not url:
        return None

    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query, keep_blank_values=True)

        manter = {}
        for chave in (
            "item_id",
            "wid",
            "pdp_filters",
            "offer_type",
        ):
            if chave in qs:
                manter[chave] = qs[chave]

        query = urlencode(manter, doseq=True)

        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            query,
            "",
        ))
    except Exception:
        return url


# ============================================================
# LINK MELI.LA
# ============================================================

def dominios_permitidos():
    bruto = os.getenv("DOMINIOS_AFILIADOS_PERMITIDOS", "meli.la")
    return {x.strip().lower() for x in bruto.split(",") if x.strip()}


def link_afiliado_valido(url):
    if not url:
        return False, "Link vazio."

    try:
        parsed = urlparse(url)
    except Exception:
        return False, "Não foi possível interpretar o link."

    if parsed.scheme != "https":
        return False, "O link precisa usar HTTPS."

    host = (parsed.hostname or "").lower()

    if host not in dominios_permitidos():
        return False, f"Domínio não permitido: {host or '-'}"

    if not parsed.path or parsed.path == "/":
        return False, "O link não possui caminho válido."

    return True, "OK"


# ============================================================
# BANCO
# ============================================================

def garantir_colunas_afiliado():
    con = sqlite3.connect(CAMINHO_BANCO, timeout=10)

    try:
        cur = con.cursor()
        cur.execute("PRAGMA table_info(fila_publicacao)")
        existentes = {linha[1] for linha in cur.fetchall()}

        colunas = {
            "affiliate_url_verificada": "INTEGER DEFAULT 0",
            "affiliate_url_verificada_em": "DATETIME",
            "affiliate_product_id": "TEXT",
            "affiliate_item_id": "TEXT",
            "affiliate_url_destino": "TEXT",
            "affiliate_verificacao_modo": "TEXT",
            "affiliate_social_destino": "TEXT",
        }

        for nome, tipo in colunas.items():
            if nome not in existentes:
                cur.execute(
                    f"ALTER TABLE fila_publicacao ADD COLUMN {nome} {tipo}"
                )

        con.commit()
    finally:
        con.close()


def buscar_item_fila(id_fila):
    con = sqlite3.connect(CAMINHO_BANCO, timeout=10)

    try:
        cur = con.cursor()
        cur.execute(
            """
            SELECT
                id,
                produto,
                product_id,
                item_id,
                preco,
                status,
                affiliate_url,
                opportunity_score,
                deal_score,
                trend_score,
                oferta_valida,
                affiliate_url_destino,
                affiliate_verificacao_modo,
                affiliate_social_destino
            FROM fila_publicacao
            WHERE id = ?
            """,
            (id_fila,),
        )
        return cur.fetchone()
    finally:
        con.close()


def registrar_verificacao_link(id_fila, affiliate_url, verificacao, alterar_status):
    con = sqlite3.connect(CAMINHO_BANCO, timeout=10)

    try:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        garantir_seguranca_operacional(conexao=con)

        if alterar_status:
            cur.execute(
                """
                UPDATE fila_publicacao
                SET
                    affiliate_url = ?,
                    affiliate_url_verificada = 1,
                    affiliate_url_verificada_em = CURRENT_TIMESTAMP,
                    affiliate_product_id = ?,
                    affiliate_item_id = ?,
                    affiliate_url_destino = ?,
                    affiliate_verificacao_modo = ?,
                    affiliate_social_destino = ?,
                    status = 'pronto_publicar'
                WHERE id = ?
                  AND status = 'aguardando_afiliado'
                """,
                (
                    affiliate_url,
                    verificacao.get("product_id"),
                    verificacao.get("item_id"),
                    verificacao.get("destino"),
                    verificacao.get("modo"),
                    verificacao.get("social_destino"),
                    id_fila,
                ),
            )
        else:
            cur.execute(
                """
                UPDATE fila_publicacao
                SET
                    affiliate_url_verificada = 1,
                    affiliate_url_verificada_em = CURRENT_TIMESTAMP,
                    affiliate_product_id = ?,
                    affiliate_item_id = ?,
                    affiliate_url_destino = ?,
                    affiliate_verificacao_modo = ?,
                    affiliate_social_destino = ?
                WHERE id = ?
                  AND affiliate_url = ?
                """,
                (
                    verificacao.get("product_id"),
                    verificacao.get("item_id"),
                    verificacao.get("destino"),
                    verificacao.get("modo"),
                    verificacao.get("social_destino"),
                    id_fila,
                    affiliate_url,
                ),
            )

        alteradas = cur.rowcount
        con.commit()
        return alteradas == 1
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def invalidar_link_existente(id_fila):
    con = sqlite3.connect(CAMINHO_BANCO, timeout=10)

    try:
        cur = con.cursor()
        cur.execute(
            """
            UPDATE fila_publicacao
            SET
                affiliate_url = NULL,
                affiliate_url_verificada = 0,
                affiliate_url_verificada_em = NULL,
                affiliate_product_id = NULL,
                affiliate_item_id = NULL,
                affiliate_url_destino = NULL,
                affiliate_verificacao_modo = NULL,
                affiliate_social_destino = NULL,
                status = 'aguardando_afiliado'
            WHERE id = ?
            """,
            (id_fila,),
        )
        con.commit()
    finally:
        con.close()


# ============================================================
# IDENTIDADE E URL EXATA DA OFERTA
# ============================================================

def classificar_url_ml(url):
    """Extrai IDs somente de posições estruturais da URL."""
    url = normalizar_url(url)

    resultado = {
        "url": url,
        "item_ids": set(),
        "product_ids": set(),
    }

    if not url:
        return resultado

    try:
        parsed = urlparse(url)
    except Exception:
        return resultado

    if not host_mercado_livre(parsed.hostname):
        return resultado

    if url_social_ml(url):
        return resultado

    path = unquote(parsed.path or "")

    m = re.search(r"/p/(MLB\d{5,})(?:/|$)", path, flags=re.IGNORECASE)
    if m:
        resultado["product_ids"].add(m.group(1).upper())

    if "/p/" not in path.lower():
        for m in re.finditer(
            r"(?:^|/)(MLB[-_]?\d{5,})(?:[-_/]|$)",
            path,
            flags=re.IGNORECASE,
        ):
            item_id = normalizar_ml_id(m.group(1))
            if item_id:
                resultado["item_ids"].add(item_id)

    texto_url = unquote(url)

    for padrao in (
        r"(?:[?&#]|^)wid=(MLB[-_]?\d{5,})",
        r"(?:[?&#]|^)item_id=(MLB[-_]?\d{5,})",
        r"item_id[:=](MLB[-_]?\d{5,})",
    ):
        for m in re.finditer(padrao, texto_url, flags=re.IGNORECASE):
            item_id = normalizar_ml_id(m.group(1))
            if item_id:
                resultado["item_ids"].add(item_id)

    return resultado


def montar_pagina_produto(product_id, item_id):
    product_id = normalizar_ml_id(product_id)
    item_id = normalizar_ml_id(item_id)

    if not product_id or not item_id:
        return None

    return (
        "https://www.mercadolivre.com.br/p/"
        f"{product_id}"
        f"?pdp_filters=item_id%3A{item_id}"
        f"&wid={item_id}"
        "&offer_type=BEST_PRICE"
    )


def validar_origin_url_afiliado(origin_url, product_id_esperado, item_id_esperado):
    product_id_esperado = normalizar_ml_id(product_id_esperado)
    item_id_esperado = normalizar_ml_id(item_id_esperado)

    if not product_id_esperado or not item_id_esperado:
        return False, "Product ID ou Item ID esperado inválido."

    origin_url = normalizar_url(origin_url)
    if not origin_url:
        return False, "origin_url inválido."

    cls = classificar_url_ml(origin_url)

    if cls["product_ids"] != {product_id_esperado}:
        return False, (
            "origin_url aponta para outro Product ID. "
            f"Esperado: {product_id_esperado}."
        )

    if cls["item_ids"] != {item_id_esperado}:
        return False, (
            "origin_url aponta para outro Item ID. "
            f"Esperado: {item_id_esperado}."
        )

    parsed = urlparse(origin_url)
    qs = parse_qs(parsed.query, keep_blank_values=True)

    wid = normalizar_ml_id((qs.get("wid") or [None])[0])
    filtros = unquote((qs.get("pdp_filters") or [""])[0])
    offer_type = str((qs.get("offer_type") or [""])[0]).upper()

    if wid != item_id_esperado:
        return False, "origin_url não preservou wid do Item ID exato."

    if item_id_esperado not in filtros.upper():
        return False, "origin_url não preservou pdp_filters do Item ID exato."

    if offer_type != "BEST_PRICE":
        return False, "origin_url não preservou offer_type=BEST_PRICE."

    return True, "OK"


# ============================================================
# EDGE SEPARADO + CHAMADA DO GERADOR DE AFILIADOS
# ============================================================

def localizar_navegador():
    candidatos = [
        shutil.which("msedge"),
        shutil.which("msedge.exe"),
        shutil.which("chrome"),
        shutil.which("chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]

    for candidato in candidatos:
        if candidato and Path(candidato).exists():
            return str(Path(candidato))

    return None


def porta_local_livre():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def listar_alvos_devtools(porta):
    try:
        with httpx.Client(timeout=CDP_HTTP_TIMEOUT, trust_env=False) as client:
            resposta = client.get(f"http://127.0.0.1:{porta}/json/list")
            if resposta.status_code == 200:
                return resposta.json()
    except Exception:
        pass

    return []


def ws_ler_exato(sock, tamanho):
    partes = []
    restante = tamanho

    while restante:
        bloco = sock.recv(restante)
        if not bloco:
            raise ConnectionError("WebSocket encerrado.")
        partes.append(bloco)
        restante -= len(bloco)

    return b"".join(partes)


def ws_enviar(sock, texto):
    payload = texto.encode("utf-8")
    mascara = secrets.token_bytes(4)
    tamanho = len(payload)

    frame = bytearray([0x81])

    if tamanho < 126:
        frame.append(0x80 | tamanho)
    elif tamanho < 65536:
        frame.append(0x80 | 126)
        frame.extend(struct.pack("!H", tamanho))
    else:
        frame.append(0x80 | 127)
        frame.extend(struct.pack("!Q", tamanho))

    frame.extend(mascara)
    frame.extend(
        byte ^ mascara[i % 4]
        for i, byte in enumerate(payload)
    )

    sock.sendall(frame)


def ws_receber(sock):
    while True:
        b1, b2 = ws_ler_exato(sock, 2)
        opcode = b1 & 0x0F
        tamanho = b2 & 0x7F
        mascarado = bool(b2 & 0x80)

        if tamanho == 126:
            tamanho = struct.unpack("!H", ws_ler_exato(sock, 2))[0]
        elif tamanho == 127:
            tamanho = struct.unpack("!Q", ws_ler_exato(sock, 8))[0]

        mascara = ws_ler_exato(sock, 4) if mascarado else None
        payload = ws_ler_exato(sock, tamanho)

        if mascara:
            payload = bytes(
                byte ^ mascara[i % 4]
                for i, byte in enumerate(payload)
            )

        if opcode == 0x8:
            raise ConnectionError("WebSocket encerrado pelo navegador.")

        if opcode == 0x9:
            pong = bytearray([0x8A, len(payload)])
            pong.extend(payload)
            sock.sendall(pong)
            continue

        if opcode == 0x1:
            return payload.decode("utf-8", errors="replace")


def ws_conectar(ws_url, timeout=5):
    parsed = urlparse(ws_url)

    if parsed.scheme != "ws" or not parsed.hostname:
        raise ValueError("URL WebSocket inválida.")

    porta = parsed.port or 80
    sock = socket.create_connection((parsed.hostname, porta), timeout=timeout)
    sock.settimeout(timeout)

    caminho = parsed.path or "/"
    if parsed.query:
        caminho += "?" + parsed.query

    chave = base64.b64encode(secrets.token_bytes(16)).decode("ascii")

    pedido = (
        f"GET {caminho} HTTP/1.1\r\n"
        f"Host: {parsed.hostname}:{porta}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {chave}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    )

    sock.sendall(pedido.encode("ascii"))
    resposta = b""

    while b"\r\n\r\n" not in resposta:
        resposta += sock.recv(4096)
        if len(resposta) > 65536:
            break

    primeira = resposta.split(b"\r\n", 1)[0]

    if b" 101 " not in primeira:
        sock.close()
        raise ConnectionError("DevTools recusou o WebSocket.")

    esperado = base64.b64encode(
        hashlib.sha1(
            (chave + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
        ).digest()
    ).decode("ascii")

    resposta_texto = resposta.decode("latin-1", errors="replace").lower()

    if (
        "sec-websocket-accept:" in resposta_texto
        and esperado.lower() not in resposta_texto
    ):
        sock.close()
        raise ConnectionError("Handshake WebSocket inválido.")

    return sock


def cdp(sock, identificador, metodo, params=None, timeout=8):
    mensagem = {"id": identificador, "method": metodo}
    if params is not None:
        mensagem["params"] = params

    ws_enviar(sock, json.dumps(mensagem))
    limite = time.monotonic() + timeout

    while time.monotonic() < limite:
        sock.settimeout(max(0.2, limite - time.monotonic()))
        recebido = json.loads(ws_receber(sock))
        if recebido.get("id") == identificador:
            return recebido

    raise TimeoutError(f"Timeout no CDP: {metodo}")


def resultado_runtime(resposta):
    try:
        return resposta["result"]["result"].get("value")
    except Exception:
        return None


def montar_js_gerar_afiliado(origin_url, tag):
    return f"""
(async () => {{
    const resposta = await fetch(
        "/affiliate-program/api/v2/stripe/user/links",
        {{
            method: "POST",
            credentials: "include",
            cache: "no-store",
            headers: {{
                "Accept": "application/json, text/plain, */*",
                "Content-Type": "application/json"
            }},
            body: JSON.stringify({{
                tag: {json.dumps(tag)},
                url: {json.dumps(origin_url)}
            }})
        }}
    );

    const texto = await resposta.text();
    let dados = null;

    try {{
        dados = JSON.parse(texto);
    }} catch (_) {{
        dados = null;
    }}

    return {{
        ok: resposta.ok,
        status: resposta.status,
        dados: dados,
        texto: dados === null ? texto.slice(0, 300) : null
    }};
}})()
"""


def requisitar_link_afiliado_no_edge(origin_url):
    """
    Abre o perfil separado do Edge de forma visível.

    O bot:
      1. abre a oferta exata;
      2. injeta um observador APENAS para a chamada /user/links;
      3. faz clique físico no botão Compartilhar;
      4. lê somente request/response desse gerador.

    Não lê cookies, Authorization ou tokens.
    """

    navegador = localizar_navegador()

    if not navegador:
        return {
            "sucesso": False,
            "motivo": "Edge/Chrome não encontrado.",
        }

    if not EDGE_AFILIADO_PROFILE.exists():
        return {
            "sucesso": False,
            "motivo": (
                "Perfil separado de afiliados não encontrado: "
                f"{EDGE_AFILIADO_PROFILE}"
            ),
        }

    porta = porta_local_livre()

    comando = [
        navegador,
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--remote-allow-origins=*",
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={porta}",
        f"--user-data-dir={EDGE_AFILIADO_PROFILE}",
        origin_url,
    ]

    proc = subprocess.Popen(
        comando,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    sock = None

    try:
        limite = time.monotonic() + EDGE_AFILIADO_TIMEOUT
        target = None

        while time.monotonic() < limite:
            for candidato in listar_alvos_devtools(porta):
                if candidato.get("type") != "page":
                    continue

                ws_url = candidato.get("webSocketDebuggerUrl")
                url = normalizar_url(candidato.get("url"))

                if not ws_url or not url:
                    continue

                try:
                    host = urlparse(url).hostname
                except Exception:
                    continue

                if host_mercado_livre(host):
                    target = candidato
                    break

            if target:
                break

            time.sleep(0.25)

        if not target:
            return {
                "sucesso": False,
                "motivo": (
                    "O Edge separado abriu, mas nenhuma aba "
                    "do Mercado Livre apareceu no DevTools."
                ),
            }

        sock = ws_conectar(
            target["webSocketDebuggerUrl"],
            timeout=5,
        )

        cdp(sock, 1, "Page.enable", timeout=5)
        cdp(sock, 2, "Runtime.enable", timeout=5)

        cdp(
            sock,
            3,
            "Page.navigate",
            {"url": origin_url},
            timeout=5,
        )

        # Espera a página e encontra o botão Compartilhar do topo.
        coordenadas = None
        limite_pagina = time.monotonic() + 15

        js_botao = r"""
(() => {
    const visivel = (el) => {
        try {
            const r = el.getBoundingClientRect();
            const s = getComputedStyle(el);

            return (
                el.offsetParent !== null &&
                s.visibility !== "hidden" &&
                s.display !== "none" &&
                r.width > 4 &&
                r.height > 4
            );
        } catch (_) {
            return false;
        }
    };

    const candidatos = [...document.querySelectorAll("button,a")]
        .filter(el =>
            (el.textContent || "").trim() === "Compartilhar"
            && visivel(el)
        )
        .map(el => {
            const r = el.getBoundingClientRect();

            return {
                x: r.left + r.width / 2,
                y: r.top + r.height / 2,
                top: r.top,
                left: r.left,
                text: (el.textContent || "").trim()
            };
        })
        .sort((a, b) => a.top - b.top || b.left - a.left);

    return {
        ready: document.readyState,
        afiliados: (document.body?.innerText || "").includes("Afiliados"),
        total: candidatos.length,
        alvo: candidatos.length ? candidatos[0] : null
    };
})()
"""

        while time.monotonic() < limite_pagina:
            try:
                resp = cdp(
                    sock,
                    10,
                    "Runtime.evaluate",
                    {
                        "expression": js_botao,
                        "returnByValue": True,
                    },
                    timeout=3,
                )

                estado = resultado_runtime(resp)

                if (
                    isinstance(estado, dict)
                    and estado.get("ready") == "complete"
                    and estado.get("afiliados")
                    and estado.get("total", 0) >= 1
                    and isinstance(estado.get("alvo"), dict)
                ):
                    coordenadas = estado["alvo"]
                    break

            except Exception:
                pass

            time.sleep(0.5)

        if not coordenadas:
            return {
                "sucesso": False,
                "motivo": (
                    "A página abriu, mas o botão Compartilhar "
                    "da barra de Afiliados não ficou disponível."
                ),
            }

        # Observador restrito ao endpoint /user/links.
        # Ele não coleta headers, cookies, Authorization nem tokens.
        js_observador = r"""
(() => {
    const alvo = "/affiliate-program/api/v2/stripe/user/links";

    window.__mlAffiliateCapture = {
        request: null,
        response: null,
        status: null,
        erro: null
    };

    if (!window.__mlAffiliateFetchOriginal) {
        window.__mlAffiliateFetchOriginal = window.fetch.bind(window);

        window.fetch = async function(input, init) {
            const url = (
                typeof input === "string"
                    ? input
                    : (input && input.url) || ""
            );

            if (!String(url).includes(alvo)) {
                return window.__mlAffiliateFetchOriginal(input, init);
            }

            try {
                let body = init && init.body ? String(init.body) : null;

                if (body) {
                    try {
                        window.__mlAffiliateCapture.request = JSON.parse(body);
                    } catch (_) {
                        window.__mlAffiliateCapture.request = body;
                    }
                }

                const resposta =
                    await window.__mlAffiliateFetchOriginal(input, init);

                window.__mlAffiliateCapture.status = resposta.status;

                try {
                    const texto = await resposta.clone().text();

                    try {
                        window.__mlAffiliateCapture.response =
                            JSON.parse(texto);
                    } catch (_) {
                        window.__mlAffiliateCapture.response = texto;
                    }
                } catch (erro) {
                    window.__mlAffiliateCapture.erro =
                        "response_read:" + String(erro);
                }

                return resposta;

            } catch (erro) {
                window.__mlAffiliateCapture.erro =
                    "fetch:" + String(erro);

                throw erro;
            }
        };
    }

    if (
        !window.__mlAffiliateXHROriginalOpen
        && window.XMLHttpRequest
    ) {
        window.__mlAffiliateXHROriginalOpen =
            XMLHttpRequest.prototype.open;

        window.__mlAffiliateXHROriginalSend =
            XMLHttpRequest.prototype.send;

        XMLHttpRequest.prototype.open =
            function(method, url, ...rest) {
                this.__mlAffiliateURL = String(url || "");

                return window.__mlAffiliateXHROriginalOpen.call(
                    this,
                    method,
                    url,
                    ...rest
                );
            };

        XMLHttpRequest.prototype.send =
            function(body) {
                if (
                    this.__mlAffiliateURL
                    && this.__mlAffiliateURL.includes(alvo)
                ) {
                    if (body) {
                        try {
                            window.__mlAffiliateCapture.request =
                                JSON.parse(String(body));
                        } catch (_) {
                            window.__mlAffiliateCapture.request =
                                String(body);
                        }
                    }

                    this.addEventListener(
                        "load",
                        () => {
                            window.__mlAffiliateCapture.status =
                                this.status;

                            try {
                                window.__mlAffiliateCapture.response =
                                    JSON.parse(this.responseText);
                            } catch (_) {
                                window.__mlAffiliateCapture.response =
                                    this.responseText;
                            }
                        },
                        { once: true }
                    );

                    this.addEventListener(
                        "error",
                        () => {
                            window.__mlAffiliateCapture.erro =
                                "xhr_error";
                        },
                        { once: true }
                    );
                }

                return window.__mlAffiliateXHROriginalSend.call(
                    this,
                    body
                );
            };
    }

    return true;
})()
"""

        cdp(
            sock,
            20,
            "Runtime.evaluate",
            {
                "expression": js_observador,
                "returnByValue": True,
            },
            timeout=5,
        )

        x = coordenadas.get("x")
        y = coordenadas.get("y")

        if not isinstance(x, (int, float)) or not isinstance(
            y,
            (int, float),
        ):
            return {
                "sucesso": False,
                "motivo": (
                    "O botão Compartilhar foi encontrado, "
                    "mas sem coordenadas confiáveis."
                ),
            }

        # Clique físico/trusted via Chrome DevTools Protocol.
        cdp(
            sock,
            30,
            "Input.dispatchMouseEvent",
            {
                "type": "mouseMoved",
                "x": x,
                "y": y,
            },
            timeout=5,
        )

        cdp(
            sock,
            31,
            "Input.dispatchMouseEvent",
            {
                "type": "mousePressed",
                "x": x,
                "y": y,
                "button": "left",
                "clickCount": 1,
            },
            timeout=5,
        )

        cdp(
            sock,
            32,
            "Input.dispatchMouseEvent",
            {
                "type": "mouseReleased",
                "x": x,
                "y": y,
                "button": "left",
                "clickCount": 1,
            },
            timeout=5,
        )

        # Aguarda o próprio front-end gerar o link.
        captura = None
        limite_gerador = time.monotonic() + 15
        identificador = 40

        while time.monotonic() < limite_gerador:
            try:
                resp = cdp(
                    sock,
                    identificador,
                    "Runtime.evaluate",
                    {
                        "expression": """
(() => {
    const c = window.__mlAffiliateCapture || null;

    return {
        captura: c,
        texto_modal: [...document.querySelectorAll("body *")]
            .filter(el => el.offsetParent !== null)
            .map(el => (el.textContent || "").trim())
            .find(t => t.includes("meli.la/")) || null
    };
})()
""",
                        "returnByValue": True,
                    },
                    timeout=3,
                )

                identificador += 1

                estado = resultado_runtime(resp)

                if isinstance(estado, dict):
                    cap = estado.get("captura")

                    if isinstance(cap, dict):
                        if (
                            cap.get("response") is not None
                            or cap.get("erro")
                        ):
                            captura = cap
                            break

            except Exception:
                pass

            time.sleep(0.35)

        if not isinstance(captura, dict):
            return {
                "sucesso": False,
                "motivo": (
                    "O clique físico foi feito, mas a interface "
                    "não expôs uma resposta do gerador /user/links."
                ),
            }

        if captura.get("erro"):
            return {
                "sucesso": False,
                "motivo": (
                    "A interface tentou gerar o afiliado, mas "
                    f"houve erro: {captura.get('erro')}"
                ),
            }

        status_http = captura.get("status")
        dados = captura.get("response")
        carga = captura.get("request")

        if (
            status_http is not None
            and int(status_http) != 200
        ):
            return {
                "sucesso": False,
                "motivo": (
                    "O gerador do Mercado Livre respondeu "
                    f"HTTP {status_http}."
                ),
                "status": status_http,
            }

        if isinstance(carga, dict):
            url_enviada = normalizar_url(
                carga.get("url")
            )
            tag_enviada = str(
                carga.get("tag") or ""
            ).strip()

            if url_enviada != normalizar_url(origin_url):
                return {
                    "sucesso": False,
                    "motivo": (
                        "A interface tentou gerar o afiliado "
                        "para outra URL de origem."
                    ),
                }

            if (
                MERCADO_LIVRE_AFILIADO_TAG
                and tag_enviada
                != MERCADO_LIVRE_AFILIADO_TAG
            ):
                return {
                    "sucesso": False,
                    "motivo": (
                        "A interface usou outra etiqueta "
                        "de afiliado."
                    ),
                }

        if not isinstance(dados, dict):
            return {
                "sucesso": False,
                "motivo": (
                    "O gerador respondeu, mas o conteúdo "
                    "não era JSON válido."
                ),
            }

        return {
            "sucesso": True,
            "status": status_http or 200,
            "dados": dados,
        }

    except Exception as erro:
        return {
            "sucesso": False,
            "motivo": (
                "Falha ao automatizar a interface de Afiliados: "
                f"{type(erro).__name__}: {erro}"
            ),
        }

    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass



def validar_resposta_gerador_afiliado(dados, product_id_esperado, item_id_esperado):
    if not isinstance(dados, dict):
        return {"valido": False, "motivo": "Resposta do gerador inválida."}

    short_url = normalizar_url(dados.get("short_url"))
    origin_url = normalizar_url(dados.get("origin_url"))
    long_url = normalizar_url(dados.get("long_url"))
    tag = str(dados.get("tag") or "").strip()

    if tag != MERCADO_LIVRE_AFILIADO_TAG:
        return {
            "valido": False,
            "motivo": "O gerador retornou outra etiqueta de afiliado.",
        }

    valido, motivo = link_afiliado_valido(short_url)
    if not valido:
        return {
            "valido": False,
            "motivo": f"O gerador não retornou meli.la válido: {motivo}",
        }

    origem_ok, motivo = validar_origin_url_afiliado(
        origin_url,
        product_id_esperado,
        item_id_esperado,
    )

    if not origem_ok:
        return {"valido": False, "motivo": motivo}

    id_resposta = str(dados.get("id") or "").strip()
    id_short = urlparse(short_url).path.strip("/")

    if id_resposta and id_short != id_resposta:
        return {
            "valido": False,
            "motivo": "O id retornado não corresponde ao short_url.",
        }

    social_destino = None
    if long_url and url_social_ml(long_url):
        social_destino = long_url

    return {
        "valido": True,
        "affiliate_url": short_url,
        "product_id": normalizar_ml_id(product_id_esperado),
        "item_id": normalizar_ml_id(item_id_esperado),
        "destino": sanitizar_url(origin_url),
        "social_destino": social_destino,
        "modo": "gerador_edge+origin_item_exato+best_price",
    }


def gerar_link_afiliado_automatico(resultado, silencioso=False):
    product_id = normalizar_ml_id(resultado.get("product_id"))
    item_id = normalizar_ml_id(resultado.get("item_id"))
    melhor_item = normalizar_ml_id(resultado.get("melhor_item_id"))

    if not product_id or not item_id:
        return {"valido": False, "motivo": "Product ID ou Item ID inválido."}

    if melhor_item != item_id:
        return {
            "valido": False,
            "motivo": "O Item ID não é mais a melhor oferta atual.",
        }

    origin_url = montar_pagina_produto(product_id, item_id)

    if not silencioso:
        print("\n🤖 GERANDO LINK DE AFILIADO AUTOMATICAMENTE...")
        print("Origem exata:")
        print(origin_url)

    resposta = requisitar_link_afiliado_no_edge(origin_url)

    if not resposta.get("sucesso"):
        return {"valido": False, "motivo": resposta.get("motivo")}

    return validar_resposta_gerador_afiliado(
        resposta.get("dados"),
        product_id,
        item_id,
    )


# ============================================================
# REVALIDAÇÃO
# ============================================================

def mostrar_revalidacao(resultado):
    print("\n================================")
    print("🔎 RESULTADO DA REVALIDAÇÃO")
    print("================================")
    print("Produto:", resultado.get("produto"))
    print("Product ID:", resultado.get("product_id"))
    print("Item ID salvo:", resultado.get("item_id"))
    print("Preço salvo:", formatar_preco(resultado.get("preco_salvo")))
    print("Preço atual deste item:", formatar_preco(resultado.get("preco_atual_item")))
    print("Deal Score salvo:", resultado.get("deal_score_salvo"))
    print("Deal Score atual:", resultado.get("deal_score_atual"))
    print("Confiança salva:", resultado.get("confianca_salva"))
    print("Confiança atual:", resultado.get("confianca_atual"))

    if resultado.get("melhor_item_id"):
        print("\n--------------------------------")
        print("🔥 MELHOR OFERTA ATUAL")
        print("--------------------------------")
        print("Item ID:", resultado.get("melhor_item_id"))
        print("Preço:", formatar_preco(resultado.get("melhor_preco")))
        print("Deal Score:", resultado.get("melhor_deal_score"))


def mostrar_bloqueio(resultado):
    print("\n❌ LINK AFILIADO NÃO SERÁ SALVO")
    print("🔒 A oferta não está liberada para continuar.")

    motivos = resultado.get("motivos_invalidacao") or []

    if motivos:
        print("\nMotivos:")
        for motivo in motivos:
            print("•", motivo)
    elif resultado.get("motivo"):
        print("Motivo:", resultado.get("motivo"))

    print("\n➡️ Rode o radar novamente.")
    print("➡️ Depois use a oportunidade atualizada da fila.")


def revalidar_para_afiliado(id_fila):
    resultado = revalidar_fila(id_fila)

    if not isinstance(resultado, dict):
        print("\n❌ Revalidação retornou formato inválido.")
        return None

    if not resultado.get("sucesso"):
        print("\n❌ OFERTA NÃO VALIDADA")
        print("Motivo:", resultado.get("motivo"))
        return None

    mostrar_revalidacao(resultado)

    if not resultado.get("oferta_valida", False):
        mostrar_bloqueio(resultado)
        return None

    return resultado


def validar_origem_para_gerar_link(resultado):
    if not resultado.get("oferta_valida"):
        return False, "Oferta não está válida."

    product_id = normalizar_ml_id(resultado.get("product_id"))
    item_id = normalizar_ml_id(resultado.get("item_id"))
    melhor_item = normalizar_ml_id(resultado.get("melhor_item_id"))

    if not product_id:
        return False, "Product ID inválido."

    if not item_id:
        return False, "Item ID inválido."

    if melhor_item != item_id:
        return False, "O Item ID da fila não é mais a melhor oferta atual."

    return True, "OK"


# ============================================================
# CADASTRAR NOVO LINK AUTOMATICAMENTE
# ============================================================

def salvar_link_afiliado(id_fila):
    garantir_seguranca_operacional()
    garantir_colunas_afiliado()

    item = buscar_item_fila(id_fila)

    if not item:
        print("\n❌ ID da fila não encontrado.")
        return False

    if item[5] != "aguardando_afiliado":
        print("\n❌ Status não permitido para cadastrar link.")
        print("Status atual:", item[5])
        return False

    print("\n🔎 REVALIDANDO OFERTA...")
    resultado = revalidar_para_afiliado(id_fila)

    if not resultado:
        return False

    verificacao = gerar_link_afiliado_automatico(resultado)

    if not verificacao.get("valido"):
        print("\n❌ NÃO FOI POSSÍVEL GERAR/VALIDAR O LINK AFILIADO.")
        print("Motivo:", verificacao.get("motivo"))
        print("\n🔒 Nenhum link foi salvo.")
        return False

    affiliate_url = verificacao.get("affiliate_url")

    print("\n✅ LINK GERADO E CONFERIDO.")
    print("Link que será publicado:", affiliate_url)
    print("Product ID confirmado:", verificacao.get("product_id"))
    print("Item ID confirmado:", verificacao.get("item_id"))
    print("Origem confirmada:", verificacao.get("destino"))
    print("Modo de prova:", verificacao.get("modo"))

    print("\n================================")
    print("✅ OFERTA + LINK CONFERIDOS")
    print("================================")
    print("Produto:", resultado.get("produto"))
    print("Preço:", formatar_preco(resultado.get("preco_atual_item")))
    print("Item ID:", resultado.get("item_id"))
    print("Link afiliado de publicação:", affiliate_url)

    confirmacao = input("\nDigite SALVAR para confirmar: ").strip()

    if confirmacao != "SALVAR":
        print("\n❌ Operação cancelada.")
        return False

    print("\n🔎 REVALIDAÇÃO FINAL DA OFERTA...")
    resultado_final = revalidar_fila(id_fila)

    if (
        not isinstance(resultado_final, dict)
        or not resultado_final.get("sucesso")
        or not resultado_final.get("oferta_valida")
    ):
        print("\n❌ A oferta mudou antes de salvar.")
        print("Nenhum link foi salvo.")
        return False

    if (
        normalizar_ml_id(resultado_final.get("product_id"))
        != normalizar_ml_id(resultado.get("product_id"))
        or normalizar_ml_id(resultado_final.get("item_id"))
        != normalizar_ml_id(resultado.get("item_id"))
        or normalizar_ml_id(resultado_final.get("melhor_item_id"))
        != normalizar_ml_id(resultado_final.get("item_id"))
    ):
        print("\n❌ Product ID, Item ID ou melhor oferta mudou antes de salvar.")
        print("Nenhum link foi salvo.")
        return False

    try:
        preco_antes = float(resultado.get("preco_atual_item"))
        preco_agora = float(resultado_final.get("preco_atual_item"))
    except (TypeError, ValueError):
        print("\n❌ Não foi possível confirmar o preço final.")
        return False

    if abs(preco_antes - preco_agora) >= 0.01:
        print("\n❌ O preço mudou antes de salvar.")
        print("Nenhum link foi salvo.")
        return False

    # A prova do gerador já foi obtida e validada antes do SALVAR.
    # Aqui NÃO geramos o meli.la novamente. Apenas confirmamos que
    # a oferta final ainda é exatamente a mesma oferta que produziu
    # a prova original.
    if (
        normalizar_ml_id(verificacao.get("product_id"))
        != normalizar_ml_id(resultado_final.get("product_id"))
        or normalizar_ml_id(verificacao.get("item_id"))
        != normalizar_ml_id(resultado_final.get("item_id"))
    ):
        print("\n❌ A prova do link não corresponde mais à oferta final.")
        print("Nenhum link foi salvo.")
        return False

    if verificacao.get("affiliate_url") != affiliate_url:
        print("\n❌ O link validado mudou antes de salvar.")
        print("Nenhum link foi salvo.")
        return False

    salvo = registrar_verificacao_link(
        id_fila=id_fila,
        affiliate_url=affiliate_url,
        verificacao=verificacao,
        alterar_status=True,
    )

    if not salvo:
        print("\n❌ O banco recusou a alteração.")
        print("Nenhum link foi salvo.")
        return False

    print("\n✅ LINK AFILIADO SALVO E VERIFICADO.")
    print("✅ Link de publicação:", affiliate_url)
    print("✅ Product ID:", verificacao.get("product_id"))
    print("✅ Item ID:", verificacao.get("item_id"))
    print("✅ Origem:", verificacao.get("destino"))
    print("✅ Modo:", verificacao.get("modo"))
    print("✅ Status: pronto_publicar")
    return True


# ============================================================
# AUDITAR LINK JÁ SALVO
# ============================================================

def auditar_link_existente(id_fila, affiliate_url):
    print("\n🔎 AUDITANDO LINK AFILIADO JÁ SALVO...")

    resultado = revalidar_para_afiliado(id_fila)

    if not resultado:
        print("\n❌ Oferta não passou na revalidação.")
        print("🔒 Removendo link antigo e voltando para aguardando_afiliado.")
        invalidar_link_existente(id_fila)
        return False

    verificacao = gerar_link_afiliado_automatico(
        resultado,
        silencioso=True,
    )

    if not verificacao.get("valido"):
        # Falha técnica de sessão/browser não deve apagar um link por engano.
        print("\n⚠️ Auditoria automática inconclusiva.")
        print("Motivo:", verificacao.get("motivo"))
        print("🔒 O link existente NÃO foi alterado.")
        return False

    if verificacao.get("affiliate_url") != affiliate_url:
        print("\n❌ O gerador oficial retornou outro meli.la para a oferta atual.")
        print("🔒 Link antigo removido; status voltou para aguardando_afiliado.")
        invalidar_link_existente(id_fila)
        return False

    salvo = registrar_verificacao_link(
        id_fila=id_fila,
        affiliate_url=affiliate_url,
        verificacao=verificacao,
        alterar_status=False,
    )

    if not salvo:
        print("\n❌ Não foi possível registrar a auditoria no banco.")
        return False

    print("\n✅ LINK AFILIADO CONTINUA VÁLIDO.")
    print("Link de publicação:", affiliate_url)
    print("Product ID:", verificacao.get("product_id"))
    print("Item ID:", verificacao.get("item_id"))
    print("Modo:", verificacao.get("modo"))
    return True


# ============================================================
# EXECUTAR
# ============================================================

def executar():
    garantir_colunas_afiliado()

    print("\nCADASTRAR / AUDITAR LINK DE AFILIADO\n")

    try:
        id_fila = int(input("ID da fila: "))
    except ValueError:
        print("❌ ID inválido.")
        return

    item = buscar_item_fila(id_fila)

    if not item:
        print("❌ Item não encontrado.")
        return

    (
        fila_id,
        produto,
        product_id,
        item_id,
        preco,
        status,
        affiliate_url,
        opportunity_score,
        deal_score,
        trend_score,
        oferta_valida,
        affiliate_url_destino,
        affiliate_verificacao_modo,
        affiliate_social_destino,
    ) = item

    print("\n================================")
    print("📦 PROMOÇÃO")
    print("================================")
    print("Fila ID:", fila_id)
    print("Produto:", produto)
    print("Product ID:", product_id)
    print("Item ID:", item_id)
    print("Preço salvo:", formatar_preco(preco))
    print("Opportunity Score:", opportunity_score)
    print("Deal Score:", deal_score)
    print("Trend Score:", trend_score)
    print("Status atual:", status)

    if status == "pronto_publicar" and affiliate_url:
        print("\nℹ️ Este registro já possui link afiliado.")
        auditar_link_existente(id_fila, affiliate_url)
        return

    if status != "aguardando_afiliado":
        print("\n❌ Esse registro não está disponível para cadastrar link.")
        if affiliate_url:
            print("Link existente:", affiliate_url)
        return

    print("\n🔎 REVISANDO TODO O PROCESSO ANTES DE GERAR O AFILIADO...")
    resultado = revalidar_para_afiliado(id_fila)

    if not resultado:
        print("\n🚫 NÃO GERE LINK AFILIADO PARA ESTE REGISTRO.")
        return

    origem_ok, motivo = validar_origem_para_gerar_link(resultado)

    if not origem_ok:
        print("\n❌ NÃO FOI POSSÍVEL CONFIRMAR A PÁGINA DE ORIGEM.")
        print("Motivo:", motivo)
        return

    pagina = montar_pagina_produto(
        resultado.get("product_id"),
        resultado.get("item_id"),
    )

    print("\n================================")
    print("✅ ORIGEM CONFIRMADA")
    print("================================")
    print("Produto:", resultado.get("produto"))
    print("Product ID confirmado:", resultado.get("product_id"))
    print("Item ID esperado:", resultado.get("item_id"))
    print("Preço confirmado:", formatar_preco(resultado.get("preco_atual_item")))
    print("\n🔗 PÁGINA EXATA DA OFERTA:")
    print(pagina)
    print("\n🤖 O bot vai gerar o meli.la automaticamente pelo perfil separado do Edge.")
    print("📤 Telegram/WhatsApp continuarão usando o link curto meli.la.")

    salvar_link_afiliado(id_fila)


if __name__ == "__main__":
    executar()

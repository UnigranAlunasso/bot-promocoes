"""Validadores de afiliado reutilizados, sem configuração, rede, banco ou navegador."""
import re
from html import unescape as html_unescape
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse


_PARAMETROS_AUTENTICACAO = {
    "access_token", "refresh_token", "token", "client_secret", "password",
    "senha", "api_key", "apikey", "authorization", "cookie", "cookies",
    "code", "state", "code_verifier", "code_challenge",
}


def url_https_segura(url):
    """Estrutura reconhecida; não resolve DNS, redirects ou prova atribuição."""
    if (not isinstance(url, str) or len(url) > 4096 or "\\" in url
            or any(ord(c) < 33 or ord(c) == 127 for c in url)):
        return False
    try:
        decodificada = unquote(url, errors="strict")
        if (re.search(r"%(?![0-9a-fA-F]{2})", url) or "\\" in decodificada
                or any(ord(c) < 32 or ord(c) == 127 for c in decodificada)):
            return False
        p = urlparse(url)
        if {k.casefold() for k in parse_qs(p.query, keep_blank_values=True)} & _PARAMETROS_AUTENTICACAO:
            return False
        return (p.scheme == "https" and bool(p.hostname) and "%" not in p.hostname
                and p.username is None and p.password is None and p.port in (None, 443))
    except (ValueError, TypeError, UnicodeError):
        return False


def normalizar_ml_id(valor):
    valor = str(valor or "").strip().upper()
    achado = re.fullmatch(r"MLB[-_]?([0-9]+)", valor)
    return f"MLB{achado.group(1)}" if achado else None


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
    """Resumo público; nunca devolve entrada insegura nem prova identidade."""
    if not url_https_segura(url):
        return None

    try:
        parsed = urlparse(url)
        if parsed.hostname == "meli.la":
            return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))
        if not host_mercado_livre(parsed.hostname):
            return None
        if url_social_ml(url):
            return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))
        qs = parse_qs(parsed.query, keep_blank_values=True)

        manter = {}
        for chave in ("item_id", "wid"):
            valores = qs.get(chave, [])
            if len(valores) == 1 and normalizar_ml_id(valores[0]):
                manter[chave] = normalizar_ml_id(valores[0])
        filtros = qs.get("pdp_filters", [])
        if len(filtros) == 1:
            itens = [f for f in unquote(filtros[0]).split("|")
                     if re.fullmatch(r"item_id:MLB[-_]?[0-9]+", f, re.IGNORECASE)]
            if len(itens) == 1:
                manter["pdp_filters"] = "item_id:" + normalizar_ml_id(itens[0].split(":", 1)[1])
        if qs.get("offer_type") == ["BEST_PRICE"]:
            manter["offer_type"] = "BEST_PRICE"

        query = urlencode(manter, doseq=True)

        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            "",
            query,
            "",
        ))
    except Exception:
        return None


def link_afiliado_valido(url, *, dominios=("meli.la",)):
    if not url:
        return False, "Link vazio."

    try:
        parsed = urlparse(url)
    except Exception:
        return False, "Não foi possível interpretar o link."

    if not url_https_segura(url):
        return False, "O link precisa usar HTTPS, sem credenciais ou porta incompatível."

    host = (parsed.hostname or "").lower()

    if host not in dominios:
        return False, "Domínio não permitido."

    if not parsed.path or parsed.path == "/":
        return False, "O link não possui caminho válido."

    return True, "OK"


def classificar_url_ml(url):
    """IDs de rotas e seletores reconhecidos; ambiguidades nunca são ignoradas."""
    url = normalizar_url(url)
    r = dict(url=None, item_ids=set(), product_ids=set(), identidade_ambigua=False)
    if not url or not url_https_segura(url):
        r["identidade_ambigua"] = True
        return r
    parsed = urlparse(url)
    if not host_mercado_livre(parsed.hostname):
        r["identidade_ambigua"] = True
        return r
    r["url"] = url
    if url_social_ml(url):
        return r  # Perfil não seleciona anúncio, mesmo se contiver IDs na query.
    path = unquote(parsed.path or "")
    produto = re.fullmatch(r"(?:/[^/]+)?/p/(MLB[0-9]+)/?", path, flags=re.IGNORECASE)
    item = re.fullmatch(r"/(MLB[-_]?[0-9]+)(?:-[^/]*)?/?", path, flags=re.IGNORECASE)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    seletores = {"wid", "item_id", "pdp_filters"}
    if parsed.params or not (produto or item):
        r["identidade_ambigua"] = bool(parsed.params or "/p/" in path.lower()
            or re.search(r"(?:^|/)MLB", path, re.IGNORECASE) or set(qs) & seletores)
        return r
    if produto:
        r["product_ids"].add(produto.group(1).upper())
    else:
        r["item_ids"].add(normalizar_ml_id(item.group(1)))
    for chave in ("wid", "item_id"):
        valores = qs.get(chave, [])
        if chave in qs and (len(valores) != 1 or not normalizar_ml_id(valores[0])):
            r["identidade_ambigua"] = True
        elif valores:
            r["item_ids"].add(normalizar_ml_id(valores[0]))
    if "pdp_filters" in qs:
        filtros = qs["pdp_filters"]
        if len(filtros) != 1:
            r["identidade_ambigua"] = True
        else:
            itens = [f for f in unquote(filtros[0]).split("|") if f.lower().startswith("item_id")]
            if len(itens) > 1:
                r["identidade_ambigua"] = True
            for filtro in itens:
                m = re.fullmatch(r"item_id:(MLB[-_]?[0-9]+)", filtro, flags=re.IGNORECASE)
                if not m:
                    r["identidade_ambigua"] = True
                else:
                    r["item_ids"].add(normalizar_ml_id(m.group(1)))
    return r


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
    if not origin_url or not url_https_segura(origin_url):
        return False, "origin_url inválido."

    cls = classificar_url_ml(origin_url)

    if cls["identidade_ambigua"]:
        return False, "origin_url tem seletores ou caminho de identidade ambíguos."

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
    caminho = re.fullmatch(r"(?:/[^/]+)?/p/(MLB\d+)/?", unquote(parsed.path), flags=re.IGNORECASE)
    if (not caminho or caminho.group(1).upper() != product_id_esperado
            or parsed.params or parsed.fragment):
        return False, "origin_url tem caminho de produto incompatível ou ambíguo."
    qs = parse_qs(parsed.query, keep_blank_values=True)
    if any(len(qs.get(chave, [])) != 1 for chave in ("wid", "pdp_filters", "offer_type")):
        return False, "origin_url tem parâmetros de identidade ausentes ou ambíguos."

    wid = normalizar_ml_id((qs.get("wid") or [None])[0])
    filtros = unquote((qs.get("pdp_filters") or [""])[0])
    offer_type = str((qs.get("offer_type") or [""])[0]).upper()

    if wid != item_id_esperado:
        return False, "origin_url não preservou wid do Item ID exato."

    seletores = [f.upper() for f in filtros.split("|") if f.lower().startswith("item_id")]
    if seletores != [f"ITEM_ID:{item_id_esperado}"]:
        return False, "origin_url não preservou pdp_filters do Item ID exato."

    if "item_id" in qs and (len(qs["item_id"]) != 1 or normalizar_ml_id(qs["item_id"][0]) != item_id_esperado):
        return False, "origin_url tem item_id adicional incompatível ou ambíguo."

    if offer_type != "BEST_PRICE":
        return False, "origin_url não preservou offer_type=BEST_PRICE."

    return True, "OK"


def validar_destino_afiliado(url, product_id_esperado, item_id_esperado):
    """Confere uma URL observada/informada; nunca a visita ou segue redirects."""
    if not url_https_segura(url) or not host_mercado_livre(urlparse(url).hostname):
        return False, "redirecionamento_incompativel"
    cls = classificar_url_ml(url)
    produto, item = normalizar_ml_id(product_id_esperado), normalizar_ml_id(item_id_esperado)
    if (not produto or not item or cls["identidade_ambigua"] or cls["product_ids"] and cls["product_ids"] != {produto}
            or cls["item_ids"] and cls["item_ids"] != {item}):
        return False, "redirecionamento_incompativel"
    completa = cls["product_ids"] == {produto} and cls["item_ids"] == {item}
    return True, "identidade_explicita" if completa else "identidade_incompleta"


def validar_resposta_gerador_afiliado(dados, product_id_esperado, item_id_esperado, *, tag_esperada, dominios=("meli.la",)):
    """Compara dados do gerador; não autentica sua origem nem garante comissão."""
    if not isinstance(dados, dict):
        return {"valido": False, "codigo": "resposta_gerador_invalida", "motivo": "Resposta do gerador inválida."}
    if not isinstance(tag_esperada, str) or not tag_esperada.strip():
        return {"valido": False, "codigo": "atribuicao_ausente", "motivo": "Etiqueta esperada não informada."}

    short_url = normalizar_url(dados.get("short_url"))
    origin_url = normalizar_url(dados.get("origin_url"))
    long_url = normalizar_url(dados.get("long_url"))
    tag = dados.get("tag")

    if not isinstance(tag, str) or tag.strip() != tag_esperada.strip():
        return {
            "valido": False,
            "codigo": "etiqueta_divergente",
            "motivo": "O gerador retornou outra etiqueta de afiliado.",
        }

    valido, motivo = link_afiliado_valido(short_url, dominios=dominios)
    if not valido:
        return {
            "valido": False,
            "codigo": "link_invalido",
            "motivo": f"O gerador não retornou meli.la válido: {motivo}",
        }

    origem_ok, motivo = validar_origin_url_afiliado(
        origin_url,
        product_id_esperado,
        item_id_esperado,
    )

    if not origem_ok:
        return {"valido": False, "codigo": "origem_incompativel", "motivo": motivo}

    id_resposta = str(dados.get("id") or "").strip()
    id_short = urlparse(short_url).path.strip("/")

    if id_resposta and id_short != id_resposta:
        return {
            "valido": False,
            "codigo": "id_short_divergente",
            "motivo": "O id retornado não corresponde ao short_url.",
        }

    if dados.get("long_url") not in (None, ""):
        compativel, _ = validar_destino_afiliado(long_url, product_id_esperado, item_id_esperado)
        if not compativel:
            return {"valido": False, "codigo": "redirecionamento_incompativel",
                    "motivo": "long_url tem destino externo, inseguro ou identidade divergente."}
    social_destino = None
    if long_url and url_social_ml(long_url):
        social_destino = sanitizar_url(long_url)

    return {
        "valido": True,
        "codigo": "resposta_compativel",
        "affiliate_url": short_url,
        "product_id": normalizar_ml_id(product_id_esperado),
        "item_id": normalizar_ml_id(item_id_esperado),
        "destino": sanitizar_url(origin_url),
        "social_destino": social_destino,
    }

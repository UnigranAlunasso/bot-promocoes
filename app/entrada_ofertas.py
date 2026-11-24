"""Normaliza declarações externas para revisão local, sem rede nem armazenamento."""

import re
from urllib.parse import parse_qsl, unquote, urlencode, urlparse

from links_afiliado import normalizar_ml_id, url_https_segura, validar_destino_afiliado
from ofertas_catalogo import _instante, preco_catalogo_valido
from revisao_manual import PENDENTE


_ORIGENS = {"manual", "telegram", "feed_parceiro"}
_OBRIGATORIOS = {"nome", "preco", "moeda", "url", "observado_em", "origem"}
_IDENTIDADES = {"product_id", "user_product_id", "item_id", "seller_id", "variation_id"}
CAMPOS_PUBLICOS_OFERTA = frozenset((_OBRIGATORIOS - {"origem"}) | _IDENTIDADES)
_HOSTS = {"mercadolivre.com.br", "www.mercadolivre.com.br", "produto.mercadolivre.com.br"}
_TRACKING = {"tracking_id", "matt_tool", "matt_word", "matt_source", "matt_campaign_id",
             "matt_ad_group_id", "matt_match_type", "matt_network", "matt_device",
             "matt_creative", "matt_keyword", "matt_ad_position", "matt_ad_type",
             "matt_merchant_id", "matt_product_id", "matt_product_partition_id",
             "matt_target_id", "gclid", "fbclid", "dclid", "gbraid", "wbraid",
             "polycard_client", "reco_backend", "reco_client", "reco_id", "sid"}
_SELETORES_ADICIONAIS = {"product_id": "product_id", "catalog_product_id": "product_id",
                         "user_product_id": "user_product_id", "seller_id": "seller_id"}
_SEGREDOS = re.compile(r"access_?token|refresh_?token|client_?secret|api_?key|password|"
                       r"authorization|cookie|code_verifier|code_challenge|"
                       r"\bbearer\s+|\bAPP_USR-|\b(?:code|state|token)\s*[:=]", re.I)
_SEGREDO_NO_NOME = re.compile(
    r"\bbearer\s+|\bAPP_USR-|\b(?:access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|"
    r"api[_ -]?key|password|authorization|cookies?|code|state|token)\s*[:=]", re.I)


def _id(valor, tipo):
    if tipo in ("seller_id", "variation_id"):
        if type(valor) is int and 0 < valor < 2**63:
            return valor
        if isinstance(valor, str) and re.fullmatch(r"[1-9][0-9]{0,18}", valor):
            if int(valor) < 2**63:
                return int(valor)
    elif isinstance(valor, str):
        if tipo == "user_product_id" and re.fullmatch(r"MLBU[0-9]{1,29}", valor, re.I | re.ASCII):
            return valor.upper()
        if tipo != "user_product_id" and re.fullmatch(r"MLB[-_]?[0-9]{1,29}", valor, re.I | re.ASCII):
            return normalizar_ml_id(valor)
    raise ValueError("identificador_invalido")


def _registrar(ids, tipo, valor):
    normalizado = _id(valor, tipo)
    if tipo in ids and ids[tipo] != normalizado:
        raise ValueError("identificadores_contraditorios")
    ids[tipo] = normalizado


def _parametros(componente):
    ids, vistos = {}, set()
    filtros_publicos, publicos = {}, {}
    desconhecido = False
    for chave, valor in parse_qsl(componente, strict_parsing=True, errors="strict", max_num_fields=32):
        chave = chave.casefold()
        if not re.fullmatch(r"[a-z0-9_]{1,64}", chave):
            raise ValueError("parametros_url_invalidos")
        if chave in vistos:
            raise ValueError("parametro_url_duplicado")
        vistos.add(chave)
        if chave in {"code", "state", "token", "client_id", "redirect_uri", "oauth", "session"} or _SEGREDOS.search(valor):
            raise ValueError("credenciais_na_entrada")
        if _SEGREDOS.search(chave):
            raise ValueError("credenciais_na_entrada")
        if chave in ("wid", "item_id"):
            _registrar(ids, "item_id", valor)
            publicos[chave] = ids["item_id"]
        elif chave in _SELETORES_ADICIONAIS:
            _registrar(ids, _SELETORES_ADICIONAIS[chave], valor)
            desconhecido = True
        elif chave == "pdp_filters":
            # A camada de query já decodificou a URL. Alguns links codificam
            # também o valor composto dos filtros, uma única camada adicional.
            filtros = unquote(valor, errors="strict")
            seletores = set()
            for filtro in filtros.split("|"):
                tipo, separador, identificador = filtro.partition(":")
                tipo = tipo.casefold()
                if not separador or not identificador:
                    raise ValueError("parametros_url_invalidos")
                if tipo in seletores:
                    raise ValueError("parametro_url_duplicado")
                seletores.add(tipo)
                if tipo in ("item_id", "seller_id"):
                    _registrar(ids, tipo, identificador)
                    filtros_publicos[tipo] = ids[tipo]
                else:
                    if tipo in _SELETORES_ADICIONAIS:
                        identidade = _SELETORES_ADICIONAIS[tipo]
                        _registrar(ids, identidade, identificador)
                        filtros_publicos[identidade] = ids[identidade]
                    desconhecido = True
            if "item_id" in filtros_publicos:
                publicos[chave] = "item_id:" + filtros_publicos["item_id"]
        elif chave == "offer_type" and valor == "BEST_PRICE":
            publicos[chave] = valor
        elif chave not in _TRACKING and not re.fullmatch(r"utm_[a-z0-9_]+", chave):
            desconhecido = True
    return ids, filtros_publicos, desconhecido, publicos


def identificar_url_oferta(url, *, declarados=None, permitir_social=False):
    """Valida a referência pública e devolve seletores declarados e URL sanitizada."""
    if not url_https_segura(url):
        raise ValueError("url_invalida")
    partes = urlparse(url)
    if (partes.hostname not in _HOSTS | {"meli.la"} or partes.params
            or partes.netloc.lower() not in (partes.hostname, partes.hostname + ":443")
            or {"..", "."}.intersection(partes.path.split("/"))):
        raise ValueError("url_invalida")
    rota = re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)?/(p|up)/(MLBU?[0-9]{1,29})/?", partes.path, re.I | re.ASCII)
    anuncio = re.fullmatch(r"/(MLB[-_]?[0-9]{1,29})(?:-[A-Za-z0-9._~-]+)?/?", partes.path, re.I | re.ASCII)
    curto = partes.hostname == "meli.la"
    social = (permitir_social and not curto and
              re.fullmatch(r"/social(?:/[A-Za-z0-9._~-]{1,128})?/?", partes.path))
    if curto:
        if not re.fullmatch(r"/[A-Za-z0-9]{1,32}/?", partes.path):
            raise ValueError("caminho_url_nao_suportado")
        ids_caminho = {}
    elif rota:
        tipo = "product_id" if rota[1].lower() == "p" else "user_product_id"
        ids_caminho = {tipo: _id(rota[2], tipo)}
    elif anuncio:
        ids_caminho = {"item_id": _id(anuncio[1], "item_id")}
    elif social:
        ids_caminho = {}
    else:
        raise ValueError("caminho_url_nao_suportado")
    try:
        query, filtros_query, query_desconhecida, publicos = _parametros(partes.query)
        fragmento, filtros_fragmento, fragmento_desconhecido, _ = _parametros(partes.fragment.removeprefix("?"))
    except UnicodeError:
        raise ValueError("parametros_url_invalidos") from None
    except ValueError as erro:
        if str(erro) in ("parametros_url_invalidos", "parametro_url_duplicado", "credenciais_na_entrada", "identificador_invalido",
                         "identificadores_contraditorios"):
            raise
        raise ValueError("parametros_url_invalidos") from None
    seletores = dict(caminho=ids_caminho, query=query, fragmento=fragmento,
                    filtros_query=filtros_query, filtros_fragmento=filtros_fragmento)
    identidades = dict(declarados or {})
    for local in (ids_caminho, query, fragmento):
        for tipo, valor in local.items():
            _registrar(identidades, tipo, valor)
    produto = ids_caminho.get("product_id")
    if curto:
        url_publica = f"https://meli.la{partes.path.rstrip('/')}"
    elif social:
        url_publica = None  # Um perfil não identifica uma oferta nem precisa expor seu nome.
    elif produto:
        url_publica = f"https://{partes.hostname}/p/{produto}"
        if publicos:
            url_publica += "?" + urlencode(publicos)
    elif "user_product_id" in ids_caminho:
        url_publica = f"https://{partes.hostname}/up/{ids_caminho['user_product_id']}"
    else:
        # Referência do anúncio sem o slug livre da URL fornecida.
        item = ids_caminho["item_id"]
        url_publica = f"https://{partes.hostname}/MLB-{item[3:]}"
    return seletores, identidades, query_desconhecida or fragmento_desconhecido, url_publica, curto


def adaptar_oferta_externa(entrada):
    """Retorna diagnóstico e, quando representável, um lote para adicionar_coleta."""
    resultado = dict(estado="REJEITADA", codigo=None, origem=None, identidades=None,
                     seletores_url=None, lote_revisao=None, comercial_verificado=False,
                     comissao_comprovada=False, publicacao_autorizada=False)
    try:
        if type(entrada) is not dict or not _OBRIGATORIOS <= entrada.keys():
            raise ValueError("dados_obrigatorios_ausentes")
        if entrada.keys() - _OBRIGATORIOS - _IDENTIDADES:
            raise ValueError("campos_nao_permitidos")
        origem = entrada["origem"]
        if not isinstance(origem, str) or origem not in _ORIGENS:
            raise ValueError("origem_invalida")
        nome = entrada["nome"]
        if (not isinstance(nome, str) or not 1 <= len(nome) <= 200 or not nome.strip()
                or not nome.isprintable() or "://" in nome or _SEGREDO_NO_NOME.search(nome)):
            raise ValueError("nome_invalido")
        if entrada["moeda"] != "BRL" or not preco_catalogo_valido(entrada["preco"]):
            raise ValueError("preco_ou_moeda_invalido")
        data = entrada["observado_em"]
        observado = _instante(data) if isinstance(data, str) and len(data) <= 40 else None
        if observado is None:
            raise ValueError("data_observacao_invalida")
        declarados = {tipo: _id(entrada[tipo], tipo) for tipo in _IDENTIDADES if entrada.get(tipo) is not None}
        seletores, ids, parametro_desconhecido, url_publica, curto = identificar_url_oferta(
            entrada["url"], declarados=declarados)
    except ValueError as erro:
        return dict(resultado, codigo=str(erro))

    resultado.update(estado=PENDENTE, origem=dict(tipo="DECLARACAO_EXTERNA", fonte=origem),
        identidades=ids, seletores_url=seletores, dados_publicos=dict(nome=nome.strip(),
            preco=entrada["preco"], moeda="BRL", observado_em=observado.isoformat(), url=url_publica))
    if curto:
        return dict(resultado, codigo="link_curto_nao_resolvido")
    if "user_product_id" in ids:
        return dict(resultado, codigo="user_product_nao_representavel")
    if parametro_desconhecido:
        return dict(resultado, codigo="parametro_url_nao_suportado")
    produto = seletores["caminho"].get("product_id")
    item = seletores["query"].get("item_id")
    if produto is None or item is None:
        return dict(resultado, codigo="identidade_nao_representavel_na_fila")
    # A ficha aceita a identidade pública do anúncio. O seletor do vendedor
    # permanece nos metadados e não preenche o vendedor da ficha.
    if validar_destino_afiliado(url_publica, produto, item) != (True, "identidade_explicita"):
        return dict(resultado, codigo="identidade_nao_representavel_na_fila")
    oferta = dict(nome=nome.strip(), preco=entrada["preco"], moeda="BRL", url=url_publica,
                  observado_em=observado.isoformat(), product_id=produto, item_id=item,
                  vendedor=declarados.get("seller_id"), variacao={"id": declarados.get("variation_id")})
    return dict(resultado, codigo="apta_para_revisao", lote_revisao={"ofertas": [oferta]})

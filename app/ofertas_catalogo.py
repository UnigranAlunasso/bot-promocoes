"""Validação e triagem puras do catálogo, sem configuração, banco ou serviços."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import re
from copy import deepcopy
import unicodedata


def preco_catalogo_valido(valor):
    try:
        return type(valor) in (int, float) and math.isfinite(valor) and valor > 0
    except OverflowError:
        return False


def priorizar_candidatos(termo, ofertas, *, evidencias_por_item=None, lojas_oficiais_por_item=None, agora=None):
    """Ordenação consultiva, não triagem/autorização. Nenhuma aquisição de dados.

    Provas opcionais vêm do chamador confiável (caches do cliente protegido),
    nunca de flags dentro da oferta/JSON importado. Preço baixo de outro
    vendedor não é desconto: referência exige histórico comparável existente.
    """
    if not isinstance(termo, str) or not 1 <= len(termo.strip()) <= 80 or not isinstance(ofertas, list) or len(ofertas) > 1000:
        raise ValueError("priorizacao_entrada_invalida")
    ignoradas = {"de", "da", "do", "das", "dos", "para", "com", "e"}
    def palavras(texto):
        texto = ''.join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))
        return set(re.findall(r"[^\W_]+", texto)) - ignoradas
    procuradas = palavras(termo)
    momento = _instante(agora if agora is not None else datetime.now(timezone.utc))
    provas_por_item = evidencias_por_item if isinstance(evidencias_por_item, dict) else {}
    lojas = lojas_oficiais_por_item if isinstance(lojas_oficiais_por_item, dict) else {}
    ranking = []
    for oferta in ofertas:
        if not isinstance(oferta, dict) or not isinstance(oferta.get("nome"), str):
            continue
        o = deepcopy(oferta)
        encontradas = palavras(o["nome"])
        # Tokens exatos: 5060 não é substring aceitável de 5060Ti/50600.
        pesos = {p: 2 if any(c.isdigit() for c in p) else 1 for p in procuradas}
        relevancia = sum(peso for p, peso in pesos.items() if p in encontradas) / sum(pesos.values()) if pesos else 0
        qualificadores = {"ti", "super", "pro", "max", "mini", "ultra", "plus"}
        relevancia = max(0, relevancia - 0.05 * len((encontradas - procuradas) & qualificadores))
        provas = provas_por_item.get(o.get("item_id"), {})
        provas = provas if isinstance(provas, dict) else {}
        def prova_atual(nome, fonte):
            p = provas.get(nome)
            if not isinstance(p, dict): return None
            t = _instante(p.get("consultado_em"))
            if (p.get("verificado") is True and p.get("fonte") == fonte and isinstance(p.get("dados"), dict)
                    and momento is not None and t is not None and timedelta(0) <= momento-t <= timedelta(minutes=15)):
                return p["dados"]
            return None
        vendedor = prova_atual("vendedor", "users")
        atende, nivel = None, None
        if (vendedor is not None and type(vendedor.get("id")) is int
                and type(o.get("vendedor")) is int and vendedor["id"] == o["vendedor"]):
            reputacao = vendedor.get("seller_reputation")
            if isinstance(reputacao, dict) and reputacao.get("level_id") in ("1_red", "2_orange", "3_yellow", "4_light_green", "5_green"):
                nivel = reputacao["level_id"]
                # A regra pertence à triagem existente; a ordenação não cria
                # uma segunda política de reputação nem dispensa outras provas.
                triagem = avaliar_oferta_coletada(o, evidencias={"vendedor": provas["vendedor"]}, agora=momento)
                impedimentos = {"vendedor_nao_verificado", "vendedor_divergente", "vendedor_risco", "reputacao_fora_da_politica"}
                atende = not any(m["codigo"] in impedimentos for m in triagem["motivos"])
        h = prova_atual("historico", "offers")
        comparacao = _comparar_historico_precos(o, h.get("observacoes"), permitir_legado=True) if h else {}
        competitivo, referencia = None, None
        if comparacao.get("verificado"):
            referencia = comparacao["referencia"]
            competitivo = comparacao["desconto"] is not None
        loja = lojas.get(o.get("item_id"))
        loja = True if type(loja) is int and loja > 0 else None
        o["priorizacao"] = dict(relevancia=round(relevancia, 6), preco_competitivo=competitivo,
            referencia_historica=referencia, reputacao_informada=nivel, vendedor_atende_politica=atende,
            loja_oficial_informada=loja, publicacao_autorizada=False)
        ranking.append(o)
    # Estável nos empates. Preços brutos/original_price não entram no ranking.
    return sorted(ranking, key=lambda o: (o["priorizacao"]["relevancia"],
        o["priorizacao"]["preco_competitivo"] is True, o["priorizacao"]["vendedor_atende_politica"] is True,
        o["priorizacao"]["loja_oficial_informada"] is True), reverse=True)


def motivo_descarte_oferta_catalogo(oferta):
    if not isinstance(oferta, dict):
        return "formato_invalido"
    item, vendedor = oferta.get("item_id"), oferta.get("seller_id")
    if not isinstance(item, str) or not re.fullmatch(r"MLB\d+", item) or type(vendedor) is not int or vendedor <= 0:
        return "identidade_invalida"
    if oferta.get("currency_id") != "BRL":
        return "moeda_incompativel"
    if not preco_catalogo_valido(oferta.get("price")):
        return "preco_invalido"
    if oferta.get("original_price") is not None and not preco_catalogo_valido(oferta["original_price"]):
        return "preco_original_invalido"
    return None


def filtrar_ofertas_catalogo(ofertas, *, descartes=None):
    """Perfil mínimo de /products/{id}/items; não comprova disponibilidade."""
    if not isinstance(ofertas, list):
        return []
    validas = []
    for oferta in ofertas:
        motivo = motivo_descarte_oferta_catalogo(oferta)
        if motivo is None:
            validas.append(oferta)
        elif descartes is not None:
            descartes[motivo] += 1
    return validas


MOTIVO_VARIACAO_AMBIGUA = "Variação ausente ou ambígua: seleção exata não demonstrada; revisão manual necessária."


def validar_detalhes_item_catalogo(product_id, item_id, oferta, item, *, tolerancia_preco=0.01):
    """Regras existentes de revalidar_oferta.validar_item_catalogo, sem seu HTTP."""
    if not isinstance(item, dict) or item.get("id") != item_id or item.get("catalog_product_id") != product_id:
        return False, "Produto ou Item ID dos detalhes diverge da oferta selecionada."
    if item.get("status") != "active" or type(item.get("available_quantity")) is not int or item["available_quantity"] <= 0:
        return False, "Item não está comprovadamente disponível para envio da oferta."
    if type(item.get("seller_id")) is not int or item["seller_id"] != oferta.get("seller_id"):
        return False, "Vendedor dos detalhes diverge da oferta selecionada."
    if item.get("variations") != []:
        return False, MOTIVO_VARIACAO_AMBIGUA
    if (not preco_catalogo_valido(item.get("price")) or not preco_catalogo_valido(oferta.get("price"))
            or item.get("currency_id") != "BRL" or abs(item["price"] - oferta["price"]) >= tolerancia_preco):
        return False, "Preço ou moeda dos detalhes diverge da oferta selecionada."
    return True, "Item, vendedor, preço e ausência de variação confirmados."


_MOTIVOS_TRIAGEM = {
    "preco_invalido": "Preço ausente, não numérico, não finito ou não positivo.",
    "moeda_incompativel": "A moeda informada não é BRL.",
    "moeda_nao_verificada": "A moeda da oferta não foi informada.",
    "identidade_invalida": "Identificador de anúncio ou produto em formato incompatível.",
    "identidade_nao_verificada": "Falta identificação do anúncio ou produto.",
    "vendedor_nao_verificado": "Identidade, situação ou reputação do vendedor não comprovadas no perfil reconhecido.",
    "reputacao_fora_da_politica": "Reputação conhecida não atende à política: exige-se level_id=5_green e nível real compatível.",
    "vendedor_divergente": "O vendedor consultado não corresponde ao vendedor da oferta.",
    "vendedor_risco": "A evidência do vendedor indica reputação de risco ou conta inativa.",
    "item_nao_verificado": "Faltam detalhes atuais e verificáveis do anúncio.",
    "estoque_nao_verificado": "Disponibilidade e quantidade de estoque não comprovadas.",
    "variacao_nao_verificada": "Ausência de variações ou seleção exata não demonstrada; revisão necessária.",
    "variacao_incompativel": "A variação anunciada não corresponde às variações do item consultado.",
    "detalhes_incompativeis": "Detalhes do item divergem em identidade, vendedor, preço, moeda ou disponibilidade.",
    "historico_insuficiente": "Faltam preços históricos comparáveis do mesmo anúncio, vendedor e variação em dois dias distintos.",
    "desconto_nao_comprovado": "O preço observado não é inferior ao menor preço do histórico comparável.",
    "deduplicacao_nao_verificada": "A ausência do anúncio na fila do dia operacional não foi comprovada.",
    "oferta_duplicada": "Anúncio repetido no lote ou já existente na fila do mesmo dia operacional.",
    "contexto_humano_incompleto": "Faltam nome e link de catálogo consistentes para revisão humana.",
    "oferta_desatualizada": "Horário da observação ausente, inválido, futuro ou desatualizado.",
    "evidencias_suficientes": "Evidências suficientes no perfil inicial; ainda exige aprovação humana e demais travas da publicação.",
}


def _instante(valor):
    try:
        instante = datetime.fromisoformat(valor) if isinstance(valor, str) else valor
        if not isinstance(instante, datetime) or instante.tzinfo is None or instante.utcoffset() is None:
            return None
        return instante.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _id_observacao(registro):
    # Identidade natural da captura, não autenticação nem hash do preço.
    # Alterar o preço ou o offset da mesma captura não cria outra observação.
    campos = [registro[k] for k in ("item_id", "product_id", "seller_id", "variation_id", "currency_id")]
    campos.append(_instante(registro["observado_em"]).isoformat())
    return hashlib.sha256(json.dumps(campos, separators=(",", ":")).encode("ascii")).hexdigest()


def _validar_observacao_preco(oferta, registro, *, permitir_legado=False):
    if not isinstance(registro, dict): return "observacao_incompativel"
    variacao = oferta.get("variacao")
    variacao = variacao.get("id") if isinstance(variacao, dict) else None
    if (registro.get("item_id") != oferta.get("item_id") or registro.get("product_id") != oferta.get("product_id")
            or type(registro.get("seller_id")) is not int or type(oferta.get("vendedor")) is not int
            or registro["seller_id"] != oferta["vendedor"]
            or "variation_id" not in registro or registro["variation_id"] != variacao
            or (registro["variation_id"] is not None
                and (type(registro["variation_id"]) is not int or registro["variation_id"] <= 0))
            or registro.get("currency_id") != "BRL" or oferta.get("moeda") != "BRL"):
        return "observacao_incompativel"
    if not preco_catalogo_valido(registro.get("price")): return "preco_invalido"
    instante, atual = _instante(registro.get("observado_em")), _instante(oferta.get("observado_em"))
    if instante is None or atual is None or not timedelta(0) < atual - instante <= timedelta(days=30):
        return "observacao_fora_da_janela"
    metadados = {"observacao_id", "fonte", "verificado", "grau_verificacao", "variacao_verificada"}
    if permitir_legado and not metadados.intersection(registro):
        # Somente o envelope legado offers já atestado pelo chamador confiável.
        # O novo adaptador nunca promove linhas brutas do banco a este perfil.
        return None
    if (not metadados.issubset(registro) or registro["verificado"] is not True
            or registro["variacao_verificada"] is not True or registro["fonte"] != "items"
            or registro["grau_verificacao"] != "COMERCIAL_VERIFICADO"):
        return "observacao_nao_verificada"
    if registro["observacao_id"] != _id_observacao(registro): return "observacao_id_invalido"
    return None


def _comparar_historico_precos(oferta, registros, *, permitir_legado=False):
    def resultado(verificado=False, codigo="historico_insuficiente", referencia=None, desconto=None):
        return dict(verificado=verificado, codigo=codigo, referencia=referencia, desconto=desconto)
    if not isinstance(registros, list) or not 2 <= len(registros) <= 1000:
        return resultado()
    instantes, precos, identificadores = [], [], set()
    for registro in registros:
        codigo = _validar_observacao_preco(oferta, registro, permitir_legado=permitir_legado)
        if codigo: return resultado(codigo=codigo)
        identidade = _id_observacao(registro)
        if identidade in identificadores: return resultado(codigo="observacao_duplicada")
        identificadores.add(identidade)
        instantes.append(_instante(registro["observado_em"]))
        precos.append(registro["price"])
    if len({t.date() for t in instantes}) < 2 or max(instantes) - min(instantes) < timedelta(days=1):
        return resultado()
    referencia = min(precos)
    if not preco_catalogo_valido(oferta.get("preco")):
        return resultado(codigo="preco_invalido")
    desconto = round((referencia - oferta["preco"]) / referencia * 100, 2) if oferta["preco"] < referencia else None
    return resultado(True, "queda_comprovada" if desconto is not None else "desconto_nao_comprovado",
                     referencia, desconto)


def criar_observacao_preco(oferta, *, evidencias=None, agora=None):
    """Projeta uma captura em memória; flags externas não autenticam evidências.

    O chamador confiável fornece os snapshots obtidos legitimamente. Sem prova
    comercial atual, registra somente OBSERVADO, que não comprova desconto.
    """
    agora = _instante(agora if agora is not None else datetime.now(timezone.utc))
    oferta = oferta if isinstance(oferta, dict) else {}
    observado = _instante(oferta.get("observado_em"))
    variacao = oferta.get("variacao")
    variacao = variacao.get("id") if isinstance(variacao, dict) else None
    if (not all(isinstance(oferta.get(k), str) and re.fullmatch(r"MLB[0-9]{1,29}", oferta[k]) for k in ("item_id", "product_id"))
            or type(oferta.get("vendedor")) is not int or not 0 < oferta["vendedor"] < 2**63
            or not preco_catalogo_valido(oferta.get("preco")) or oferta.get("moeda") != "BRL"
            or variacao is not None and (type(variacao) is not int or not 0 < variacao < 2**63)
            or agora is None or observado is None or not timedelta(0) <= agora - observado <= timedelta(minutes=15)):
        raise ValueError("observacao_preco_invalida")
    evidencias = evidencias if isinstance(evidencias, dict) else {}
    provas = {k: evidencias[k] for k in ("item", "vendedor") if k in evidencias}
    triagem = avaliar_oferta_coletada(oferta, evidencias=provas, agora=agora)
    verificado = all(m["codigo"] in {"historico_insuficiente", "deduplicacao_nao_verificada"}
                     for m in triagem["motivos"])
    if verificado:
        # O snapshot registra o instante em que o preço foi efetivamente
        # consultado. Não aplica a tolerância de arredondamento para inventar
        # um valor diferente daquele informado nos detalhes.
        verificado = provas["item"]["dados"]["price"] == oferta["preco"]
        if verificado: observado = _instante(provas["item"]["consultado_em"])
    registro = dict(item_id=oferta["item_id"], product_id=oferta["product_id"], seller_id=oferta["vendedor"],
        variation_id=variacao, price=oferta["preco"], currency_id="BRL", observado_em=observado.isoformat(),
        fonte="items" if verificado else "products/items", verificado=verificado,
        grau_verificacao="COMERCIAL_VERIFICADO" if verificado else "OBSERVADO", variacao_verificada=verificado)
    registro["observacao_id"] = _id_observacao(registro)
    return registro


def construir_evidencia_historica(oferta, observacoes, *, agora=None):
    """Adapta snapshots explícitos ao envelope histórico já usado pela triagem.

    Não consulta banco, autentica JSON externo nem promove registros legados.
    Uma linha incompatível invalida o conjunto, sem escolher só preços altos.
    """
    agora = _instante(agora if agora is not None else datetime.now(timezone.utc))
    comparacao = _comparar_historico_precos(oferta, observacoes)
    valido = comparacao["verificado"] and agora is not None
    campos = ("item_id", "product_id", "seller_id", "variation_id", "price", "currency_id", "observado_em",
              "fonte", "verificado", "grau_verificacao", "variacao_verificada", "observacao_id")
    registros = [{k: r[k] for k in campos} for r in observacoes] if valido else []
    for registro in registros:
        registro["observado_em"] = _instante(registro["observado_em"]).isoformat()
    return dict(verificado=valido, fonte="offers", consultado_em=agora.isoformat() if agora else None,
        dados={"observacoes": registros} if valido else {},
        diagnostico={"codigo": comparacao["codigo"] if agora else "momento_avaliacao_invalido"})


def avaliar_queda_preco_publicado(oferta, publicacao_anterior, observacoes, *, evidencias=None, agora=None,
                                 data_operacional=None):
    """Avaliação consultiva; não libera fila, intervalo, afiliados ou aprovação.

    publicacao_anterior é um registro atestado pelo chamador confiável, com
    confirmada=True, enviado_em e observado (snapshot do preço então publicado).
    Não infere confirmação a partir de preço, status da oferta ou flags livres.
    """
    agora = _instante(agora if agora is not None else datetime.now(timezone.utc))
    provas = dict(evidencias) if isinstance(evidencias, dict) else {}
    historico = provas["historico"] = construir_evidencia_historica(oferta, observacoes, agora=agora)
    triagem = avaliar_oferta_coletada(oferta, evidencias=provas, agora=agora, data_operacional=data_operacional)
    anterior = publicacao_anterior if isinstance(publicacao_anterior, dict) else {}
    registro = anterior.get("observado")
    instante = _instante(anterior.get("enviado_em"))
    atual = _instante(oferta.get("observado_em"))
    codigo = "publicacao_anterior_nao_confirmada"
    queda, reais, percentual = False, None, None
    if (anterior.get("confirmada") is True and not _validar_observacao_preco(oferta, registro)
            and instante is not None and _instante(registro["observado_em"]) <= instante < atual):
        try:
            preco_atual = criar_observacao_preco(oferta, evidencias=provas, agora=agora)
        except ValueError:
            preco_atual = {"verificado": False}
        if not preco_atual["verificado"]:
            codigo = "preco_atual_nao_verificado"
        elif oferta["preco"] < registro["price"]:
            queda, codigo = True, "queda_em_relacao_publicacao"
            reais = round(registro["price"] - oferta["preco"], 2)
            percentual = round((registro["price"] - oferta["preco"]) / registro["price"] * 100, 2)
        else:
            codigo = "preco_sem_queda"
    return dict(queda_preco_identificada=queda, motivo=codigo, queda_reais=reais, queda_percentual=percentual,
        historico_confiavel=historico["verificado"], triagem_comercial=triagem,
        requisitos_republicacao=["revalidacao_comercial_atual", "historico_confiavel", "deduplicacao_e_intervalo",
                                "link_afiliado_validado", "nova_aprovacao_preco_mensagem_destino"],
        aprovacao_humana=False, publicacao_autorizada=False, republicacao_autorizada=False)


def avaliar_oferta_coletada(oferta, *, evidencias=None, agora=None, data_operacional=None, duplicada_no_lote=False):
    """Triagem consultiva de uma oferta normalizada; nunca autoriza envio ou grava.

    Evidências são snapshots separados, fornecidos por um chamador confiável;
    verificado=True não autentica JSON externo. Não aceitar flags da própria
    oferta como prova. Perfil inicial: evidências de até 15 minutos, reputação
    5_green/conta ativa e dois dias de preços comparáveis nos 30 dias anteriores.
    Esses critérios locais não são garantia antifraude nem aprovação humana.
    """
    oferta = oferta if isinstance(oferta, dict) else {}
    evidencias = evidencias if isinstance(evidencias, dict) else {}
    rejeicoes, pendencias = [], []
    agora = _instante(agora if agora is not None else datetime.now(timezone.utc))
    observado = _instante(oferta.get("observado_em"))

    def atual(instante):
        return (agora is not None and instante is not None
                and timedelta(0) <= agora - instante <= timedelta(minutes=15))

    def prova(nome, fonte):
        p = evidencias.get(nome)
        if (isinstance(p, dict) and p.get("verificado") is True and p.get("fonte") == fonte
                and isinstance(p.get("dados"), dict) and atual(_instante(p.get("consultado_em")))):
            return p["dados"]
        return None

    if not atual(observado): pendencias.append("oferta_desatualizada")
    product_id, item_id = oferta.get("product_id"), oferta.get("item_id")
    for identificador in (product_id, item_id):
        if identificador is None: pendencias.append("identidade_nao_verificada")
        elif not isinstance(identificador, str) or not re.fullmatch(r"MLB[0-9]+", identificador):
            rejeicoes.append("identidade_invalida")
    if not preco_catalogo_valido(oferta.get("preco")): rejeicoes.append("preco_invalido")
    if oferta.get("moeda") is None: pendencias.append("moeda_nao_verificada")
    elif oferta["moeda"] != "BRL": rejeicoes.append("moeda_incompativel")
    base = dict(item_id=item_id, seller_id=oferta.get("vendedor"), price=oferta.get("preco"), currency_id=oferta.get("moeda"))
    if type(base["seller_id"]) is not int or base["seller_id"] <= 0:
        pendencias.append("vendedor_nao_verificado")

    variacao = oferta.get("variacao")
    variacao_id = variacao.get("id") if isinstance(variacao, dict) else None
    motivo_detalhes = None
    item = prova("item", "items")
    if (item is not None and "estoque_verificado" in evidencias["item"]
            and evidencias["item"]["estoque_verificado"] is not True):
        # HTTP 200 e quantidade pública/referencial não provam o escopo do
        # estoque. Perfis confiáveis anteriores sem este marcador mantêm seu
        # contrato; campos da própria oferta não podem sobrepor a evidência.
        pendencias.append("estoque_nao_verificado")
    campos = ("id", "catalog_product_id", "seller_id", "price", "currency_id", "status", "available_quantity", "variations")
    if item is None:
        pendencias.extend(("item_nao_verificado", "estoque_nao_verificado", "variacao_nao_verificada"))
    elif any(k not in item or item[k] is None for k in campos):
        pendencias.append("item_nao_verificado")
        if item.get("available_quantity") is None: pendencias.append("estoque_nao_verificado")
        if item.get("variations") is None: pendencias.append("variacao_nao_verificada")
    elif type(item["available_quantity"]) is not int or not isinstance(item["variations"], list):
        pendencias.append("item_nao_verificado")
        if type(item["available_quantity"]) is not int: pendencias.append("estoque_nao_verificado")
        if not isinstance(item["variations"], list): pendencias.append("variacao_nao_verificada")
    else:
        variacoes = item["variations"]
        if filtrar_ofertas_catalogo([base]):
            ok, motivo_detalhes = validar_detalhes_item_catalogo(product_id, item_id, base, item)
            if not ok and motivo_detalhes != MOTIVO_VARIACAO_AMBIGUA:
                rejeicoes.append("detalhes_incompativeis")
        if variacao_id is not None and (type(variacao_id) is not int or variacao_id <= 0
                or not any(isinstance(v, dict) and v.get("id") == variacao_id for v in variacoes)):
            rejeicoes.append("variacao_incompativel")
        elif variacoes:
            pendencias.append("variacao_nao_verificada")

    vendedor = prova("vendedor", "users")
    if vendedor is None:
        pendencias.append("vendedor_nao_verificado")
    else:
        status = vendedor.get("status")
        reputacao = vendedor.get("seller_reputation")
        status = status.get("site_status") if isinstance(status, dict) else None
        nivel = reputacao.get("level_id") if isinstance(reputacao, dict) else None
        real = reputacao.get("real_level") if isinstance(reputacao, dict) else None
        if type(vendedor.get("id")) is not int or type(base["seller_id"]) is not int:
            pendencias.append("vendedor_nao_verificado")
        elif vendedor["id"] != base["seller_id"]:
            rejeicoes.append("vendedor_divergente")
        if nivel in ("1_red", "2_orange") or real in ("red", "orange") or status in ("inactive", "blocked", "suspended"):
            rejeicoes.append("vendedor_risco")
        else:
            # Conhecer um nível não significa que ele atende à política.
            # Os mesmos perfis continuam bloqueados; só o diagnóstico muda.
            if nivel in ("3_yellow", "4_light_green") or real == "yellow":
                pendencias.append("reputacao_fora_da_politica")
            if (nivel not in ("3_yellow", "4_light_green", "5_green") or status != "active"
                    or isinstance(reputacao, dict) and "real_level" in reputacao
                    and real not in ("yellow", "green", "light_green")):
                pendencias.append("vendedor_nao_verificado")

    historico = prova("historico", "offers")
    registros = historico.get("observacoes") if historico is not None else None
    comparacao = _comparar_historico_precos(oferta, registros, permitir_legado=True)
    desconto = None
    if not comparacao["verificado"]:
        pendencias.append("historico_insuficiente")
    elif comparacao["desconto"] is None:
        rejeicoes.append("desconto_nao_comprovado")
    else:
        desconto = comparacao["desconto"]

    dedup = prova("deduplicacao", "fila_publicacao")
    try:
        dia_valido = isinstance(data_operacional, str) and date.fromisoformat(data_operacional).isoformat() == data_operacional
    except ValueError:
        dia_valido = False
    if duplicada_no_lote is True:
        rejeicoes.append("oferta_duplicada")
    if (dedup is None or not dia_valido or dedup.get("item_id") != item_id
            or dedup.get("data_operacional") != data_operacional or type(dedup.get("ja_existe")) is not bool):
        pendencias.append("deduplicacao_nao_verificada")
    elif dedup["ja_existe"]:
        rejeicoes.append("oferta_duplicada")

    nome = oferta.get("nome")
    link = f"https://www.mercadolivre.com.br/p/{product_id}?wid={item_id}"
    if (not isinstance(nome, str) or not 1 <= len(nome.strip()) <= 200
            or any(ord(c) < 32 for c in nome) or oferta.get("url") != link):
        pendencias.append("contexto_humano_incompleto")
    estado = "REJEITADA" if rejeicoes else "PENDENTE_VERIFICACAO" if pendencias else "ELEGIVEL_PARA_APROVACAO"
    codigos = list(dict.fromkeys(rejeicoes + pendencias)) or ["evidencias_suficientes"]
    # O validador puro acima só devolve diagnósticos literais, sem dados remotos.
    return dict(estado=estado, motivos=[dict(codigo=c,
                descricao=motivo_detalhes if c == "detalhes_incompativeis" and motivo_detalhes else _MOTIVOS_TRIAGEM[c]) for c in codigos],
                pode_solicitar_aprovacao=estado == "ELEGIVEL_PARA_APROVACAO", aprovacao_humana=False,
                publicacao_autorizada=False,
                desconto_historico_percentual=desconto if estado == "ELEGIVEL_PARA_APROVACAO" else None)

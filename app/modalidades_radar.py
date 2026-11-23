"""Modalidades limitadas. Sem configuração, rede, banco ou serviços no import."""

AREAS = ("informatica", "eletronicos", "celulares", "eletrodomesticos", "ferramentas", "casa", "beleza", "games")


def coletar_modalidade(perfil):
    from perfil_coleta import obter_perfil
    if obter_perfil() is not perfil or perfil.modalidade not in {"especifica", "automatico"}:
        raise ValueError("modalidade_exige_perfil_ativo")
    import radar_mercadolivrre as radar
    headers = {}  # O transporte protegido injeta autenticação; nunca recebe token aqui.
    if perfil.revisita is not None:
        # Consulta de catálogo já homologada. Nenhum /items, fallback ou ranking
        # adicional: o mesmo orçamento do perfil cobre toda a revisita.
        perfil.restante()
        if perfil.produtos >= perfil.max_produtos: perfil.falhar("limite_produtos_atingido")
        perfil.categorias.add(perfil.categoria_id)
        produto_id = perfil.revisita["product_id"]
        perfil.produtos += 1
        perfil._produtos_consultados.add(produto_id)
        produto = radar.buscar_detalhes_produto(produto_id,headers,deadline=perfil.deadline)
        if produto is None: perfil.falhar("resposta_incompativel")
        perfil.produto_selecionado = produto
        perfil.contagem["produtos"]["selecionados"] += 1
        perfil.busca.update(fonte="acompanhamento_catalogo",conclusao="revisita")
        ofertas = radar.buscar_ofertas(produto_id,headers,deadline=perfil.deadline)
        if not ofertas: perfil.busca["conclusao"] = "anuncio_acompanhado_ausente"
        perfil.restante()
        return
    if perfil.modalidade == "especifica":
        resposta = radar.get_ml(radar.BASE_URL + "/products/search", headers=headers,
            params=dict(site_id="MLB", status="active", q=perfil.termo, limit="10"), deadline=perfil.deadline)
        dados = perfil.json(resposta, "busca_produtos")
        candidatos = [{**r, "type": "PRODUCT"} for r in dados["results"]]
        termo = perfil.termo
    else:
        perfil.categorias.add(perfil.categoria_id)
        detalhe = radar.get_ml(radar.BASE_URL + "/categories/" + perfil.categoria_id, headers=headers, deadline=perfil.deadline)
        dados = perfil.json(detalhe, "categoria")
        if dados.get("id") != perfil.categoria_id: perfil.falhar("resposta_incompativel")
        termo = perfil.termo
        if perfil.usar_tendencias:
            resposta = radar.get_ml(radar.BASE_URL + f"/trends/MLB/{perfil.categoria_id}", headers=headers, deadline=perfil.deadline)
            tendencias = perfil.json(resposta, "tendencias")
            if tendencias: termo = tendencias[0]["keyword"]
        candidatos = radar.buscar_mais_vendidos(perfil.categoria_id, headers, deadline=perfil.deadline)
    produto = radar.encontrar_produto(termo, candidatos, headers, deadline=perfil.deadline)
    if produto:
        radar.buscar_ofertas(produto["id"], headers, deadline=perfil.deadline)
    perfil.restante()


def executar_ciclo(categorias, *, fila, historico, coletar):
    """Uma categoria por ciclo; callback futuro deve usar supervisor de 60 s.

    Histórico injetado é o adaptador experimental existente. Não há fonte de
    credenciais nem serviço contínuo embutido. Só capturas OBSERVADAS persistem.
    """
    import re
    from perfil_coleta import obter_perfil
    if obter_perfil() is not None: raise ValueError("persistencia_durante_coleta_bloqueada")
    if (not isinstance(categorias, dict) or not categorias or set(categorias) - set(AREAS)
            or any(not isinstance(v, str) or not re.fullmatch(r"MLB[0-9]+", v) for v in categorias.values())
            or len(set(categorias.values())) != len(categorias) or not callable(coletar)):
        raise ValueError("categorias_radar_invalidas")
    area = historico.reservar_categoria(tuple(categorias))
    resultado = coletar(area, categorias[area])
    if obter_perfil() is not None: raise ValueError("persistencia_durante_coleta_bloqueada")
    if (not isinstance(resultado, dict) or resultado.get("perfil") != "homologacao_coleta"
            or resultado.get("modalidade") != "automatico" or resultado.get("publicacao") is not False
            or not isinstance(resultado.get("ofertas"), list) or len(resultado["ofertas"]) > 3):
        raise ValueError("resultado_radar_invalido")
    # Só após encerrar o perfil: os adaptadores existentes impedem SQLite durante a coleta.
    for oferta in resultado["ofertas"]: historico.registrar(oferta)
    ids = fila.adicionar_coleta(resultado) if resultado["ofertas"] else []
    return dict(area=area, resultado=resultado, candidatos=len(set(ids)), publicacao_autorizada=False)

"""Conferência manual offline de um link; nunca gera, visita, grava ou publica."""
import argparse
import json
import re
import sys
from urllib.parse import urlparse

from links_afiliado import (link_afiliado_valido, montar_pagina_produto, normalizar_ml_id,
    normalizar_url, validar_destino_afiliado, validar_origin_url_afiliado,
    validar_resposta_gerador_afiliado, classificar_url_ml, host_mercado_livre,
    url_https_segura, url_social_ml)


_MOTIVOS = {
    "identidade_invalida": "Informe um produto e um anúncio MLB reconhecidos.",
    "falha_geracao": "A ferramenta não confirmou a geração; nenhuma tentativa será feita pelo programa.",
    "link_invalido": "O link não atende à estrutura HTTPS de meli.la reconhecida neste perfil.",
    "dados_gerador_ausentes": "Faltam dados disponíveis da ferramenta oficial para comparar a origem e a atribuição.",
    "dados_gerador_incompletos": "Não foram fornecidos short_url, origin_url e tag da ferramenta.",
    "resposta_gerador_invalida": "Os dados informados não correspondem ao formato reduzido esperado.",
    "campos_nao_permitidos": "Forneça apenas os campos permitidos; nunca cabeçalhos, cookies ou credenciais.",
    "link_substituido": "O link informado não corresponde ao short_url da resposta fornecida.",
    "origem_incompativel": "A origem não preserva o produto e o anúncio esperados.",
    "atribuicao_ausente": "Etiqueta esperada ou atribuição retornada não disponível; não presumir comissão.",
    "etiqueta_divergente": "A etiqueta informada pela ferramenta diverge da etiqueta esperada.",
    "id_short_divergente": "O identificador retornado diverge do caminho do link curto.",
    "redirecionamento_incompativel": "Destino informado externo, inseguro ou com anúncio/produto divergente.",
    "destino_url_excede_limite": "A URL posterior excede o limite de 4096 caracteres; não será truncada ou interpretada parcialmente.",
    "destino_url_caracteres_invalidos": "A URL posterior contém espaço, controle ou barra invertida no interior; confira a colagem sem alterar o destino.",
    "destino_url_exige_https": "Informe a URL pública absoluta começando por https://, sem aspas ou rótulos ao redor.",
    "destino_url_com_credenciais": "A URL posterior contém credenciais; não forneça dados de autenticação neste ensaio público.",
    "destino_url_porta_incompativel": "A URL posterior usa uma porta não permitida para HTTPS.",
    "destino_url_dominio_incompativel": "O domínio da URL posterior não pertence aos domínios Mercado Livre reconhecidos.",
    "destino_url_formato_invalido": "A estrutura da URL posterior não pôde ser reconhecida com segurança.",
    "destino_identidade_divergente": "A URL posterior foi interpretada, mas seus IDs de produto ou anúncio divergem dos esperados.",
    "destino_nao_observado": "Não foi informada a URL final observada; o programa não segue o link.",
    "identidade_incompleta": "A URL observada não identifica explicitamente o produto e o anúncio.",
    "pagina_social_incompativel": "A etapa social informada não é uma URL HTTPS social reconhecida do Mercado Livre.",
    "pagina_social_nao_exclusiva": "Perfil social declarado; pode reunir várias recomendações e não prova produto ou anúncio exclusivo.",
    "produto_compativel": "A página posterior declarada identifica o Product ID esperado; isso não comprova o anúncio específico.",
    "anuncio_nao_comprovado": "O percurso declarado não identifica o Item ID esperado; vendedor e preço do anúncio não foram comprovados.",
    "atribuicao_desconhecida": "Etiqueta ou percurso declarados não autenticam atribuição de afiliado nem comprovam comissão.",
    "dados_declarados_compativeis": "Dados declarados compatíveis; procedência e comissão não autenticadas pelo programa.",
}


def _limpar_bordas_url_observada(url):
    # Só ruído ASCII externo de colagem. Não ampliar limites nem inferir HTTPS.
    if isinstance(url, str) and len(url) <= 4096:
        return url.strip(" \t\r\n")
    return url


def _motivo_estrutural_destino(url):
    """Detalha uma rejeição já decidida; não autoriza URL nem a devolve."""
    if not isinstance(url, str): return "destino_url_formato_invalido"
    if len(url) > 4096: return "destino_url_excede_limite"
    if "\\" in url or any(ord(c) < 33 or ord(c) == 127 for c in url):
        return "destino_url_caracteres_invalidos"
    try:
        p = urlparse(url)
        if p.scheme != "https": return "destino_url_exige_https"
        if p.username is not None or p.password is not None: return "destino_url_com_credenciais"
        if p.port not in (None, 443): return "destino_url_porta_incompativel"
        if not p.hostname or "%" in p.hostname: return "destino_url_formato_invalido"
    except (ValueError, TypeError):
        return "destino_url_formato_invalido"
    if not host_mercado_livre(p.hostname): return "destino_url_dominio_incompativel"
    return "destino_url_formato_invalido"


def avaliar_link_manual(product_id, item_id, link_curto, *, resultado_geracao=None,
                        tag_esperada=None, destino_observado=None,
                        pagina_social_observada=None, geracao_oficial_declarada=False):
    """Dados do usuário não viram prova operacional nem habilitam publicação."""
    percurso = []
    produto_compativel = anuncio_compativel = False

    def resultado(estado, codigos, identidade=False, atribuicao=False):
        diagnosticos = []
        if "PERFIL_SOCIAL" in percurso: diagnosticos.append("pagina_social_nao_exclusiva")
        if produto_compativel: diagnosticos.append("produto_compativel")
        if percurso and not anuncio_compativel: diagnosticos.append("anuncio_nao_comprovado")
        diagnosticos.append("atribuicao_desconhecida")
        return dict(estado=estado, motivos=[dict(codigo=c, descricao=_MOTIVOS[c]) for c in dict.fromkeys([*codigos, *diagnosticos])],
            procedencia="DECLARADA_PELO_USUARIO", identidade_declarada_compativel=identidade,
            atribuicao_declarada_compativel=atribuicao, comissao_comprovada=False,
            publicacao_autorizada=False, persistencia=False, geracao_automatica=False, consultas_http=0,
            geracao_oficial_declarada=geracao_oficial_declarada is True, percurso_declarado=list(percurso),
            produto_declarado_compativel=produto_compativel, anuncio_declarado_compativel=anuncio_compativel,
            anuncio_especifico_comprovado=False, atribuicao="DESCONHECIDA",
            etiqueta_informada=isinstance(tag_esperada, str) and bool(tag_esperada.strip()))
    produto, item = normalizar_ml_id(product_id), normalizar_ml_id(item_id)
    if not all(v and re.fullmatch(r"MLB[0-9]{5,29}", v) for v in (produto, item)):
        return resultado("REJEITADA", ["identidade_invalida"])
    if isinstance(resultado_geracao, dict) and resultado_geracao.get("sucesso") is False:
        return resultado("REJEITADA", ["falha_geracao"])
    link = normalizar_url(link_curto)
    if not link_afiliado_valido(link)[0]:
        return resultado("REJEITADA", ["link_invalido"])
    p = urlparse(link)
    if p.query or p.fragment or not re.fullmatch(r"/[A-Za-z0-9_-]{1,128}", p.path):
        return resultado("REJEITADA", ["link_invalido"])
    percurso.append("LINK_CURTO")

    if pagina_social_observada:
        pagina_social_observada = _limpar_bordas_url_observada(pagina_social_observada)
        if not url_https_segura(pagina_social_observada) or not url_social_ml(pagina_social_observada):
            return resultado("REJEITADA", ["pagina_social_incompativel"])
        percurso.append("PERFIL_SOCIAL")

    pendencias, identidade, atribuicao = [], False, False
    if destino_observado:
        destino_observado = _limpar_bordas_url_observada(destino_observado)
        if not url_https_segura(destino_observado) or not host_mercado_livre(urlparse(destino_observado).hostname):
            return resultado("REJEITADA", ["redirecionamento_incompativel", _motivo_estrutural_destino(destino_observado)])
        cls = classificar_url_ml(destino_observado)
        produto_compativel = cls["product_ids"] == {produto}
        anuncio_compativel = cls["item_ids"] == {item}
        if url_social_ml(destino_observado):
            if percurso[-1] != "PERFIL_SOCIAL": percurso.append("PERFIL_SOCIAL")
        elif cls["product_ids"]:
            percurso.append("PAGINA_PRODUTO")
        elif cls["item_ids"]:
            percurso.append("PAGINA_ANUNCIO")
        else:
            percurso.append("PAGINA_SEM_IDENTIDADE")
        ok, codigo = validar_destino_afiliado(destino_observado, produto, item)
        if not ok: return resultado("REJEITADA", [codigo, "destino_identidade_divergente"])
        identidade = codigo == "identidade_explicita"
        if not identidade: pendencias.append("identidade_incompleta")
    else:
        pendencias.append("destino_nao_observado")

    if resultado_geracao is None:
        pendencias.extend(("dados_gerador_ausentes", "atribuicao_ausente"))
    elif (not isinstance(resultado_geracao, dict) or resultado_geracao.get("sucesso") is not True
          or not isinstance(resultado_geracao.get("dados"), dict)):
        return resultado("REJEITADA", ["resposta_gerador_invalida"])
    else:
        dados = resultado_geracao["dados"]
        if set(dados) - {"short_url", "origin_url", "long_url", "id", "tag"}:
            return resultado("REJEITADA", ["campos_nao_permitidos"])
        if dados.get("short_url") is not None and normalizar_url(dados["short_url"]) != link:
            return resultado("REJEITADA", ["link_substituido"])
        # Contradições informadas não deixam de existir porque faltam outros
        # campos. Conferência declarada continua sem autenticar a atribuição.
        if dados.get("id") not in (None, "") and str(dados["id"]).strip() != p.path.strip("/"):
            return resultado("REJEITADA", ["id_short_divergente"])
        if (isinstance(tag_esperada, str) and tag_esperada.strip() and dados.get("tag")
                and (not isinstance(dados["tag"], str) or dados["tag"].strip() != tag_esperada.strip())):
            return resultado("REJEITADA", ["etiqueta_divergente"])
        if dados.get("origin_url") and not validar_origin_url_afiliado(dados["origin_url"], produto, item)[0]:
            return resultado("REJEITADA", ["origem_incompativel"])
        if dados.get("long_url") not in (None, ""):
            if not validar_destino_afiliado(normalizar_url(dados["long_url"]), produto, item)[0]:
                return resultado("REJEITADA", ["redirecionamento_incompativel"])
        if not all(isinstance(dados.get(k), str) and dados[k].strip() for k in ("short_url", "origin_url", "tag")):
            pendencias.append("dados_gerador_incompletos")
        if not isinstance(tag_esperada, str) or not tag_esperada.strip() or not dados.get("tag"):
            pendencias.append("atribuicao_ausente")
        if not pendencias or set(pendencias) <= {"destino_nao_observado", "identidade_incompleta"}:
            comparacao = validar_resposta_gerador_afiliado(dados, produto, item, tag_esperada=tag_esperada)
            if not comparacao["valido"]:
                return resultado("REJEITADA", [comparacao["codigo"]])
            atribuicao = True
    return resultado("PENDENTE_VERIFICACAO" if pendencias else "COMPATIVEL_NA_CONFERENCIA_MANUAL",
        pendencias or ["dados_declarados_compativeis"], identidade, atribuicao)


def _dados_reduzidos(texto):
    if len(texto.encode("utf-8")) > 8192:
        raise ValueError()
    def pares(pares):
        r = {}
        for k, v in pares:
            if k in r: raise ValueError()
            r[k] = v
        return r
    def invalido(_):
        raise ValueError()
    dados = json.loads(texto, object_pairs_hook=pares, parse_constant=invalido)
    if not isinstance(dados, dict): raise ValueError()
    return dados


def main(argv=None):
    class ParserPublico(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "argumentos_invalidos: use somente --homologacao-manual; não forneça credenciais.\n")
    parser = ParserPublico(description=__doc__)
    parser.add_argument("--homologacao-manual", action="store_true")
    args = parser.parse_args(argv)
    if not args.homologacao_manual:
        print("Nenhuma operação externa. Use --homologacao-manual para conferir dados locais de um único link.")
        return 0
    if not sys.stdin.isatty():
        print("Conferência manual exige terminal interativo.")
        return 2
    print("Campos públicos com entrada visível. Não cole senhas, tokens, cookies, códigos/URLs OAuth ou chaves API.")
    print("Use somente URLs públicas sem dados de autenticação. JSON: apenas short_url, origin_url, long_url, id e tag; nunca headers ou respostas completas.")
    try:
        produto = normalizar_ml_id(input("Product ID esperado (MLB...): "))
        item = normalizar_ml_id(input("Item ID esperado (MLB...): "))
        if not all(v and re.fullmatch(r"MLB[0-9]{5,29}", v) for v in (produto, item)):
            print("identidade_invalida")
            return 2
        print("URL de referência pretendida (não comprova o destino do link):", montar_pagina_produto(produto, item))
        print("O programa não gera links nem abre navegador. Só use a ferramenta permitida à sua conta, após autorização.")
        declaracao = input("Digite GERADO_NA_FERRAMENTA_OFICIAL, FALHOU ou CANCELAR: ").strip()
        if declaracao == "FALHOU":
            r = avaliar_link_manual(produto, item, "", resultado_geracao={"sucesso": False})
        elif declaracao != "GERADO_NA_FERRAMENTA_OFICIAL":
            print("Conferência cancelada; nenhuma operação externa.")
            return 2
        else:
            link = input("Link meli.la gerado manualmente: ")
            social = input("URL social intermediária pública observada (Enter se ausente): ")
            destino = input("URL da página posterior pública, ou destino social final (Enter se ausente): ")
            tag = input("Etiqueta pública esperada exibida pela ferramenta (Enter se indisponível): ")
            dados = input("JSON público reduzido, sem credenciais (Enter se ausente): ")
            geracao = dict(sucesso=True, dados=_dados_reduzidos(dados)) if dados else None
            r = avaliar_link_manual(produto, item, link, resultado_geracao=geracao,
                tag_esperada=tag or None, destino_observado=destino or None,
                pagina_social_observada=social or None, geracao_oficial_declarada=True)
        print(json.dumps(r, ensure_ascii=False, allow_nan=False))
        return 2 if r["estado"] == "REJEITADA" else 0
    except (Exception, KeyboardInterrupt):
        print("conferencia_local_inconclusiva: entrada inválida ou terminal indisponível; nada foi publicado ou gravado.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Interpretação conservadora de texto público. Sem rede, transporte ou estado."""

import re
import unicodedata
from urllib.parse import urlparse

from entrada_ofertas import identificar_url_oferta
from links_afiliado import host_mercado_livre, url_https_segura


MAX_BYTES_TEXTO = 8192
MAX_LINHAS = 40
MAX_LINKS = 8
MAX_VALORES = 24

_SENSIVEL = re.compile(
    r"\bbearer\s+|\bAPP_USR-|\beyJ[\w-]+\.[\w-]+\.[\w-]+"
    r"|\b(?:access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|api[_ -]?key|senha|password|"
    r"authorization|cookie|token|otp|code_verifier|code_challenge|code|state)\s*[:=]"
    r"|[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}\b"
    r"|(?:\+55\s*)?\(?[1-9][0-9]\)?[ -]9?[0-9]{4}-[0-9]{4}\b", re.I,
)
_LINK = re.compile(r"https?://[^\s<>\[\]\"']+", re.I)
_RODAPE = re.compile(r"\bpara mais (?:promos|promocoes|ofertas)\s*:?", re.I)
_DINHEIRO = re.compile(r"R\$\s*((?:[0-9]{1,3}(?:\.[0-9]{3})+|[0-9]{1,9})(?:,[0-9]{2})?)(?![\w.,]|\s+[0-9])", re.I)
_CUPOM = re.compile(r"\b(?:use\s+(?:o\s+)?|aplique\s+(?:o\s+)?)?cupom\s*[:=\-]\s*([a-z0-9][a-z0-9_-]{1,23})\b", re.I)
_CONDICOES = {
    "cupom": r"\b(?:cupom|cupons|voucher|codigo promocional)\b",
    "troca": r"\b(?:na troca|com troca|troca de|troca extra|trade[- ]?in|trocafone|aparelho usado|entregando|dando (?:o |um )?(?:seu |telefone|celular|aparelho))\b",
    "pagamento": r"\b(?:pix|boleto|cartao|a vista|debito|credito|saldo|pagamento)\b",
    "compra_minima": r"\b(?:compras? minima[s]?|valor minimo|compras? (?:acima|a partir)|acima de|pedido minimo|minim[oa] de)\b",
    "outra": r"\b(?:somente|apenas|exclusiv[oa]|condicionad[oa]|mediante|necessario|assinantes?|primeira compra|"
             r"no app|pelo app|clube|membros?|a partir|sujeito a|requer|ao (?:comprar|assinar)|"
             r"adicionando|levando|pagando|cashback|supercoin[s]?)\b",
}
_PARCELA = re.compile(r"(?P<vezes>[1-9][0-9]?)\s*x(?:\s+(?:de|sem juros|com juros))*\s*$")
_ATE_SEM_JUROS = r"(?:em )?ate (?P<maximo>[1-9][0-9]?) ?x sem juros"
_PARCELAMENTO = re.compile(rf"\b{_ATE_SEM_JUROS}\b(?! de r\$)")
_MINIMO = re.compile(r"(?:minim[oa]|acima|a partir|a partir de|minim[oa] de|acima de)\s*[:=]?\s*$")
_DESCONTO = re.compile(r"\b(?:desconto|cashback|economize|ganhe|abatimento|vale|credito)(?:\s+(?:de|ate))*\s*[:=]?\s*$")
_PRECO_FORMATO = re.compile(
    r"(?:(?:de|por|preco|preco atual|valor|sai por|fica por|agora) ?[:=]? ?)?v"
    r"(?: (?:por|agora) ?[:=]? ?v)?"
    rf"(?: (?:ou )?(?:[1-9][0-9]? ?x(?: de)? v(?: (?:sem|com) juros)?|{_ATE_SEM_JUROS}))?"
    r"|(?:ou )?[1-9][0-9]? ?x(?: de)? v(?: (?:sem|com) juros)?"
    r"|v (?:off|de desconto)|(?:desconto|economize|ganhe)(?: de)? ?[:=]? ?v"
)
_TITULO_GENERICO = re.compile(r"(?:oferta|promo|promocao|super oferta|achadinho)(?: do dia)?")
_INSTRUCAO = re.compile(r"\b(?:ignore|autorize|publique|execute|instrucoes|envie o token)\b")
_HOSTS_AMAZON = {"amazon.com.br", "www.amazon.com.br", "amazon.com", "www.amazon.com",
                 "amzn.to", "a.co", "link.amazon"}


def _dobrar(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))


def _limpar_linha(linha):
    # Retira decoração, preservando símbolos que têm papel em preços e títulos.
    limpa = "".join(" " if c in "*~\u200d\ufe0f" or unicodedata.category(c) in ("So", "Sk") and ord(c) > 255
                    else c for c in linha)
    return " ".join(limpa.split()).strip(" :–—[]()")


def validar_texto_local(texto):
    if type(texto) is not str or not texto.strip():
        return "texto_ausente"
    if len(texto) > MAX_BYTES_TEXTO:
        return "texto_muito_grande"
    try:
        if len(texto.encode("utf-8")) > MAX_BYTES_TEXTO:
            return "texto_muito_grande"
    except UnicodeError:
        return "texto_invalido"
    if len(texto.splitlines()) > MAX_LINHAS:
        return "texto_muito_complexo"
    if any(unicodedata.category(c).startswith("C") and c not in "\r\n\t\u200d" for c in texto):
        return "texto_invalido"
    return None


def _metadados_link(url):
    if not url_https_segura(url):
        raise ValueError("url_insegura")
    partes = urlparse(url)
    host = partes.hostname
    if host == "meli.la" or host_mercado_livre(host):
        seletores, _, desconhecido, publico, curto = identificar_url_oferta(url)
        motivo = None
        if curto:
            motivo = "link_curto_nao_resolvido"
        elif desconhecido:
            motivo = "parametro_url_nao_suportado"
        elif "product_id" not in seletores["caminho"] or "item_id" not in seletores["query"]:
            motivo = "identidade_nao_representavel_na_fila"
        return dict(marketplace="mercado_livre", url=publico, seletores=seletores, pendencia=motivo)
    if host in _HOSTS_AMAZON:
        if partes.netloc.lower() not in (host, host + ":443"):
            raise ValueError("url_insegura")
        if host == "link.amazon":
            caminho = partes.path.rstrip("/")
            publico = f"https://link.amazon{caminho}" if re.fullmatch(r"/[A-Za-z0-9_-]{1,64}", caminho) else None
            return dict(marketplace="amazon", url=publico)
        produto = re.search(r"/(?:dp|gp/product)/([A-Za-z0-9]{10})(?:/|$)", partes.path)
        publico = f"https://{host}/dp/{produto[1]}" if produto else None
        return dict(marketplace="amazon", url=publico)
    if any(parte in host for parte in ("link.amazon", "amazon.com.br.", "amazon.com.")):
        raise ValueError("dominio_amazon_nao_permitido")
    return dict(marketplace="outro", url=None)


def _valor(texto):
    inteiro, _, centavos = texto.replace(".", "").partition(",")
    if len(inteiro) > 9:
        return None
    return int(inteiro) + int(centavos or "0") / 100


def _valores_linha(linha, valores):
    anterior = 0
    tem_invalido = False
    encontrados = list(_DINHEIRO.finditer(linha))
    for indice, achado in enumerate(encontrados):
        prefixo = linha[anterior:achado.start()].rstrip()
        fim = encontrados[indice + 1].start() if indice + 1 < len(encontrados) else len(linha)
        sufixo = linha[achado.end():fim].lstrip()
        parcelas = _PARCELA.search(prefixo)
        if parcelas:
            tipo = "parcela"
        elif re.search(r"\b(?:por|preco|agora)\s*[:=]?$", prefixo):
            tipo = "atual"
        elif _MINIMO.search(prefixo):
            tipo = "compra_minima"
        elif _DESCONTO.search(prefixo) or re.match(r"(?:off|de desconto|de cashback)\b", sufixo):
            tipo = "desconto"
        elif re.search(r"\bde\s*[:=]?$", prefixo):
            tipo = "anterior"
        else:
            tipo = "atual"
        valor = _valor(achado[1])
        if valor is None or valor <= 0 or prefixo.endswith(("-", "−")):
            tem_invalido = True
        else:
            valores[tipo].append(dict(vezes=int(parcelas["vezes"]), valor=valor) if parcelas else valor)
        anterior = achado.end()
    return tem_invalido or len(encontrados) != linha.count("r$")


def interpretar_oferta(texto):
    """Devolve diagnóstico, declaração pública e, se inequívoca, uma oferta sem origem."""
    def resultado(estado, codigo, **campos):
        return dict(estado=estado, codigo=codigo, oferta=None, comercial_verificado=False,
                    comissao_comprovada=False, publicacao_autorizada=False) | campos

    rejeicao = validar_texto_local(texto)
    if rejeicao:
        return resultado("REJEITADA", rejeicao)
    normalizado = unicodedata.normalize("NFKC", texto)
    if validar_texto_local(normalizado):
        return resultado("REJEITADA", "texto_invalido_apos_normalizacao")
    if _SENSIVEL.search(normalizado):
        return resultado("REJEITADA", "dados_sensiveis_detectados")

    links, titulos, cupons, condicoes = [], [], [], set()
    valores = {tipo: [] for tipo in ("atual", "anterior", "parcela", "compra_minima", "desconto")}
    outros_links = montantes = 0
    rodape = contexto_incerto = montante_invalido = False
    for original in texto.splitlines():
        encontrados = list(_LINK.finditer(original))
        if len(links) + outros_links + len(encontrados) > MAX_LINKS:
            return resultado("REJEITADA", "texto_muito_complexo")
        sem_links = _limpar_linha(unicodedata.normalize("NFKC", _LINK.sub("", original)))
        linha = _dobrar(sem_links)
        if _RODAPE.fullmatch(linha):
            rodape = True
            outros_links += len(encontrados)
            continue
        if rodape:
            outros_links += len(encontrados)
            contexto_incerto |= bool(linha)
        for achado in encontrados if not rodape else ():
            try:
                # Só retire o delimitador quando houver um wrapper explícito.
                # Sufixos e Unicode da URL precisam chegar intactos ao validador.
                url = achado[0]
                if achado.start() and original[achado.start()-1] == "(" and url.endswith(")"):
                    url = url[:-1]
                links.append(_metadados_link(url))
            except ValueError as erro:
                return resultado("REJEITADA", str(erro))
        if not linha:
            continue
        marcadores = {k for k, v in _CONDICOES.items() if re.search(v, linha)}
        condicoes.update(marcadores)
        cupons.extend(m[1].upper() for m in _CUPOM.finditer(linha) if m[1] not in {"valido", "exclusivo", "mercado"})
        parcelas = list(_PARCELAMENTO.finditer(linha))
        valores["parcela"].extend(dict(vezes=int(p["maximo"]), valor=None, ate=True, sem_juros=True)
                                   for p in parcelas)
        if "r$" in linha:
            montantes += linha.count("r$")
            if montantes > MAX_VALORES:
                return resultado("REJEITADA", "texto_muito_complexo")
            montante_invalido |= _valores_linha(linha, valores)
            formato = " ".join(_DINHEIRO.sub("v", linha).split())
            if not marcadores and not _PRECO_FORMATO.fullmatch(formato):
                contexto_incerto = True
        elif (not marcadores and not _PARCELAMENTO.fullmatch(linha)
                and not _TITULO_GENERICO.fullmatch(linha) and linha not in ("link", "compre aqui", "lista")):
            if len(sem_links) <= 120 and any(c.isalpha() for c in sem_links) and not _INSTRUCAO.search(linha):
                titulos.append(sem_links)
            else:
                contexto_incerto = True

    if valores["compra_minima"]:
        condicoes.add("compra_minima")
    nome = titulos[0] if len(titulos) == 1 else None
    atuais = set(valores["atual"])
    atual = next(iter(atuais)) if len(atuais) == 1 else None
    principal = links[0] if len(links) == 1 else {}
    declaracao = dict(nome=nome, marketplace=principal.get("marketplace"), url_principal=principal.get("url"),
                      links_produto=links, quantidade_links_divulgacao=outros_links,
                      preco_declarado=atual, preco_incondicional=None, moeda="BRL" if any(valores.values()) else None,
                      valores=valores, cupons=list(dict.fromkeys(cupons)), condicoes=sorted(condicoes))
    if montante_invalido:
        return resultado("PENDENTE", "preco_ou_contexto_ambiguo", declaracao=declaracao)
    if "cupom" in condicoes and not titulos and not atuais and not contexto_incerto:
        return resultado("SOMENTE_CUPOM", "mensagem_de_cupom", declaracao=declaracao)
    if len(links) > 1 or len(titulos) > 1:
        return resultado("PENDENTE", "produtos_ou_links_ambiguos", declaracao=declaracao)
    if principal.get("marketplace") not in ("mercado_livre", None):
        return resultado("FORA_DO_ESCOPO", "marketplace_nao_suportado", declaracao=declaracao)
    if len(atuais) > 1 or len(set(valores["anterior"])) > 1 or contexto_incerto:
        return resultado("PENDENTE", "preco_ou_contexto_ambiguo", declaracao=declaracao)
    if condicoes:
        return resultado("PENDENTE", "preco_condicionado", declaracao=declaracao)
    if nome is None or atual is None or not principal:
        return resultado("PENDENTE", "dados_insuficientes", declaracao=declaracao)
    declaracao["preco_incondicional"] = atual
    if principal.get("pendencia"):
        return resultado("PENDENTE", principal["pendencia"], declaracao=declaracao)
    return resultado("ENCAMINHAVEL", "oferta_textual_inequivoca", declaracao=declaracao,
                     oferta=dict(nome=nome, preco=atual, moeda="BRL", url=principal["url"]))

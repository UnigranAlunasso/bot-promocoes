"""Resolução isolada por HEAD ou GET explícito, sem fila ou persistência."""

import ipaddress
import re
import socket
import ssl
import threading
from time import monotonic
from urllib.parse import urljoin, urlsplit

from entrada_ofertas import identificar_url_oferta
from links_afiliado import url_https_segura, url_social_ml


MAX_SALTOS = 4
MAX_URL = 4096
MAX_HEADERS = 32
MAX_BYTES_HEADERS = 16 * 1024
MAX_IPS = 16
PRAZO = 10
_REDIRECTS = {301, 302, 303, 307, 308}
_METODOS_ALLOW = (b"GET", b"HEAD", b"POST", b"PUT", b"DELETE", b"CONNECT", b"OPTIONS", b"TRACE", b"PATCH")
_DNS_LIVRE = threading.BoundedSemaphore(1)


class _Falha(Exception):
    """Somente códigos locais podem sair desta fronteira."""


def _url(valor, base=None):
    if (type(valor) is not str or not 1 <= len(valor) <= MAX_URL
            or not re.fullmatch(r"[A-Za-z0-9._~:/?#@!$&'()*+,;=%|-]+", valor)
            or valor.startswith("//")):
        raise _Falha("url_invalida")
    partes = urlsplit(valor)
    if (partes.scheme and (not valor.startswith("https://") or not partes.netloc)
            or "%" in partes.path or {"..", "."}.intersection(partes.path.split("/"))):
        raise _Falha("url_invalida")
    url = urljoin(base, valor) if base else valor
    if not url_https_segura(url):
        raise _Falha("url_invalida")
    partes = urlsplit(url)
    # parse_qsl do adaptador ignora valores vazios. Aqui uma identidade vazia
    # ou repetida não pode desaparecer antes da classificação do Location.
    for componente in (partes.query, partes.fragment.removeprefix("?")):
        if componente and any(not campo.partition("=")[2] for campo in componente.split("&")):
            raise _Falha("parametros_url_invalidos")
    try:
        seletores, _, desconhecido, publica, curto = identificar_url_oferta(url, permitir_social=True)
    except ValueError as erro:
        codigo = str(erro)
        if codigo in {"identificadores_contraditorios", "identificador_invalido",
                      "parametros_url_invalidos", "parametro_url_duplicado"}:
            raise _Falha(codigo) from None
        raise _Falha("destino_nao_permitido") from None
    if curto and ("?" in url or "#" in url):
        raise _Falha("link_curto_com_parametros")
    return partes, curto, seletores, desconhecido, publica


def _ip_publico(texto):
    try:
        if type(texto) is not str or "%" in texto:
            raise ValueError
        ip = ipaddress.ip_address(texto)
    except ValueError:
        raise _Falha("dns_inseguro") from None
    if (not ip.is_global or ip.is_reserved or ip.is_multicast or ip.is_loopback
            or ip.is_link_local or ip.is_unspecified):
        raise _Falha("dns_inseguro")
    if isinstance(ip, ipaddress.IPv6Address):
        if (ip not in ipaddress.IPv6Network("2000::/3") or ip.ipv4_mapped
                or ip.sixtofour or ip.teredo or ip.is_site_local):
            raise _Falha("dns_inseguro")
    return ip


def dns_sistema(host, restante):
    """Opt-in. O chamador pode expirar sem esperar getaddrinfo terminar no SO."""
    if host != "meli.la":
        raise _Falha("destino_nao_permitido")
    restante()
    if not _DNS_LIVRE.acquire(blocking=False):
        raise _Falha("dns_ocupado")
    terminou = threading.Event()
    enderecos = []

    def consultar():
        try:
            respostas = socket.getaddrinfo(host + ".", 443, type=socket.SOCK_STREAM,
                                          proto=socket.IPPROTO_TCP)
            if len(respostas) <= MAX_IPS:
                for familia, _, _, _, par in respostas:
                    if familia not in (socket.AF_INET, socket.AF_INET6) or (
                            familia == socket.AF_INET6 and par[3]):
                        raise ValueError
                    enderecos.append(par[0])
        except (OSError, ValueError):
            enderecos.clear()
        finally:
            _DNS_LIVRE.release()
            terminou.set()

    try:
        threading.Thread(target=consultar, daemon=True).start()
    except RuntimeError:
        _DNS_LIVRE.release()
        raise _Falha("dns_indisponivel") from None
    if not terminou.wait(restante()):
        raise TimeoutError
    return enderecos


def _ler_headers(canal, restante, *, descartar_corpo):
    bloco = bytearray()
    while len(bloco) < MAX_BYTES_HEADERS:
        canal.settimeout(restante())
        trecho = canal.recv(min(1024, MAX_BYTES_HEADERS - len(bloco)))
        if not trecho:
            raise _Falha("resposta_invalida")
        bloco.extend(trecho)
        fim = bloco.find(b"\r\n\r\n")
        if fim >= 0:
            if not descartar_corpo and fim + 4 != len(bloco):
                raise _Falha("corpo_inesperado")
            # Para GET, descarta apenas os bytes já recebidos no último recv.
            # A conexão fecha sem ler o restante do corpo.
            return bytes(bloco[:fim + 4])
    raise _Falha("headers_excessivos")


def head_ip_fixo(host, caminho, ip, restante):
    """Transporte HEAD original, sem fallback."""
    return _requisitar_ip_fixo("HEAD", host, caminho, ip, restante)


def get_ip_fixo(host, caminho, ip, restante):
    """Transporte GET selecionado explicitamente, limitado aos cabeçalhos."""
    return _requisitar_ip_fixo("GET", host, caminho, ip, restante)


def _requisitar_ip_fixo(metodo, host, caminho, ip, restante):
    if host != "meli.la" or not re.fullmatch(r"/[A-Za-z0-9]{1,32}/?", caminho):
        raise _Falha("destino_nao_permitido")
    ip = _ip_publico(str(ip))
    familia = socket.AF_INET if ip.version == 4 else socket.AF_INET6
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    contexto.load_default_certs()
    with socket.socket(familia, socket.SOCK_STREAM) as tcp:
        tcp.settimeout(restante())
        tcp.connect((str(ip), 443))
        if ipaddress.ip_address(tcp.getpeername()[0]) != ip:
            raise _Falha("ip_do_par_divergente")
        tcp.settimeout(restante())
        with contexto.wrap_socket(tcp, server_hostname=host) as canal:
            if ipaddress.ip_address(canal.getpeername()[0]) != ip:
                raise _Falha("ip_do_par_divergente")
            canal.settimeout(restante())
            canal.sendall(f"{metodo} {caminho} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode("ascii"))
            return _ler_headers(canal, restante, descartar_corpo=metodo == "GET")


def _resposta(bloco):
    if type(bloco) is not bytes or len(bloco) > MAX_BYTES_HEADERS:
        raise _Falha("headers_excessivos")
    if not bloco.endswith(b"\r\n\r\n") or bloco.find(b"\r\n\r\n") != len(bloco) - 4:
        raise _Falha("resposta_invalida")
    status, *linhas = bloco[:-4].split(b"\r\n")
    if len(linhas) > MAX_HEADERS:
        raise _Falha("headers_excessivos")
    codigo = re.fullmatch(rb"HTTP/1\.[01] ([1-5][0-9]{2})(?: [\x20-\x7e]*)?", status)
    if not codigo:
        raise _Falha("resposta_invalida")
    destino = None
    permitidos = set()
    for linha in linhas:
        nome, sep, valor = linha.partition(b":")
        if (not sep or not re.fullmatch(rb"[!#$%&'*+.^_\x60|~A-Za-z0-9-]+", nome)
                or not re.fullmatch(rb"[\t\x20-\x7e]*", valor)):
            raise _Falha("resposta_invalida")
        nome = nome.lower()
        if nome == b"location":
            if destino is not None:
                raise _Falha("location_duplicado")
            destino = valor.strip(b" \t").decode("ascii")
        elif nome == b"allow":
            permitidos.update(m.strip(b" \t") for m in valor.split(b","))
    return int(codigo[1]), destino, [m.decode("ascii") for m in _METODOS_ALLOW if m in permitidos]


def resolver_link(url, *, dns=None, transporte=None, relogio=monotonic):
    """Classifica o destino declarado. GET exige escolher get_ip_fixo como transporte."""
    resultado = dict(estado="PENDENTE", codigo=None, requisicoes_tentadas=0,
                     redirecionamentos=0, http=None, metodos_permitidos=[], identidades_url={},
                     url_para_adaptador=None,
                     comercial_verificado=False, comissao_comprovada=False, publicacao_autorizada=False)
    prazo = relogio() + PRAZO

    def restante():
        segundos = prazo - relogio()
        if segundos <= 0:
            raise TimeoutError
        return segundos

    try:
        partes, curto, *_ = _url(url)
        if not curto:
            raise _Falha("origem_nao_permitida")
        if dns is None or transporte is None:
            raise _Falha("transporte_desabilitado")
        vistos = set()
        while True:
            if partes.path in vistos:
                raise _Falha("ciclo_de_redirecionamento")
            vistos.add(partes.path)
            resultado["http"] = None
            resultado["metodos_permitidos"] = []
            restante()
            respostas = dns(partes.hostname, restante)
            restante()
            if type(respostas) not in (tuple, list) or not 1 <= len(respostas) <= MAX_IPS:
                raise _Falha("dns_indisponivel")
            ips = [_ip_publico(ip) for ip in respostas]
            restante()
            resultado["requisicoes_tentadas"] += 1
            bloco = transporte(partes.hostname, partes.path, ips[0], restante)
            restante()
            status, local, metodos_permitidos = _resposta(bloco)
            resultado["http"] = status
            resultado["metodos_permitidos"] = metodos_permitidos
            if status not in _REDIRECTS:
                motivo = {200: "destino_incompleto", 403: "acesso_negado",
                          405: "metodo_nao_permitido", 429: "limite_de_requisicoes"}.get(
                              status, "http_inesperado")
                raise _Falha(motivo)
            if resultado["redirecionamentos"] >= MAX_SALTOS:
                raise _Falha("limite_de_redirecionamentos")
            partes, curto, seletores, desconhecido, publica = _url(local, partes.geturl())
            resultado["redirecionamentos"] += 1
            restante()
            if not curto:
                break

        if url_social_ml(partes.geturl()):
            raise _Falha("pagina_social_nao_exclusiva")
        ids = dict(seletores["caminho"])
        if "item_id" in seletores["query"]:
            ids["item_id"] = seletores["query"]["item_id"]
        resultado["identidades_url"] = ids
        if desconhecido:
            raise _Falha("parametro_url_nao_suportado")
        if any("seller_id" in seletores[local] for local in ("query", "fragmento")):
            raise _Falha("seletor_vendedor_requer_conferencia")
        if "product_id" in ids and "item_id" in ids:
            resultado.update(estado="DESTINO_IDENTIFICADO", codigo="catalogo_com_anuncio_declarado",
                             url_para_adaptador=publica)
        elif "user_product_id" in ids:
            resultado["codigo"] = "user_product_declarado"
        else:
            resultado["codigo"] = "destino_incompleto"
    except _Falha as erro:
        resultado["codigo"] = str(erro)
    except TimeoutError:
        resultado["codigo"] = "prazo_esgotado"
    except ssl.SSLError:
        resultado["codigo"] = "tls_nao_confirmado"
    except (ValueError, UnicodeError):
        resultado["codigo"] = "formato_invalido"
    except Exception:
        resultado["codigo"] = "falha_de_transporte"
    return resultado

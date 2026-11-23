"""Orçamento e barreiras do perfil de coleta. Não inicia serviços no import.

O processo supervisor da CLI impõe o prazo físico; esta camada aplica o mesmo
prazo a cada função auxiliar, requisição e leitura de resposta. Nenhum SQL é
permitido, nem mesmo em memória. Não é um sandbox contra código Python hostil.
"""
import builtins
from copy import deepcopy
from contextvars import ContextVar
from datetime import datetime, timezone
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
import time
import weakref
import zlib
from urllib.parse import parse_qsl, urlsplit

from contagem_coleta import iniciar_contagem, resumir_contagem
from ofertas_catalogo import avaliar_oferta_coletada, preco_catalogo_valido, priorizar_candidatos
from telemetria_http import MAX_DURACAO_MS, MAX_TENTATIVAS, VERSAO

_ATUAL = ContextVar("perfil_coleta", default=None)
_REDE = ContextVar("rede_coleta_aprovada", default=False)
_EM_USO = False
_SERVICOS = frozenset({"llm_router", "gemini_produto_adapter", "groq_adapter", "grok_adapter",
    "afiliado", "publicador_telegram", "enviar_wpp", "orquestrador", "revalidar_oferta",
    "renovar_token", "google", "groq", "telegram", "playwright", "selenium"})


class InterromperColeta(Exception):
    pass


class ConfiguracaoColetaInvalida(ValueError):
    """Código fechado; nunca incorpora o valor rejeitado na exceção."""
    def __init__(self, codigo, etapa):
        self.codigo, self.etapa = codigo, etapa
        super().__init__(codigo)


def carregar_objeto_restrito(dados, limite):
    """JSON UTF-8 limitado, sem duplicatas, constantes especiais ou árvores grandes."""
    def pares_unicos(pares):
        if len(pares) > 16 or len(dict(pares)) != len(pares):
            raise ValueError()
        return dict(pares)
    def rejeitar_numero(_):
        raise ValueError()
    try:
        if isinstance(dados, str): dados = dados.encode("utf-8")
        if not isinstance(dados, bytes) or len(dados) > limite: return None
        texto = dados.decode("utf-8")
        if not texto.lstrip().startswith("{"): return None
        objeto = json.loads(texto, object_pairs_hook=pares_unicos,
                            parse_constant=rejeitar_numero, parse_float=rejeitar_numero)
        if not isinstance(objeto, dict): return None
        pendentes, visitados = [(objeto, 0)], 0
        while pendentes:
            valor, profundidade = pendentes.pop()
            visitados += 1
            if profundidade > 8 or visitados > 128: return None
            filhos = valor.values() if isinstance(valor, dict) else valor if isinstance(valor, list) else ()
            pendentes.extend((filho, profundidade + 1) for filho in filhos)
        return objeto
    except (ValueError, UnicodeError, RecursionError):
        return None


class ViolacaoColeta(BaseException):
    """Uma barreira não pode ser silenciada por fallback operacional."""


def obter_perfil():
    return _ATUAL.get()


class PerfilColeta:
    MAX_REQUISICOES = MAX_TENTATIVAS
    MAX_SEGUNDOS = 60
    MAX_BYTES = 65536
    # Teto conservador de homologação: listas contêm mais dados que um produto.
    # Não é uma garantia sobre o tamanho máximo das respostas do provedor.
    MAX_BYTES_OFERTAS = 256 * 1024
    MAX_ERRO_BYTES = 4096
    # Vocabulário conservador. É o código informado, não uma prova da causa.
    CODIGOS_PROVEDOR = frozenset({"forbidden", "unauthorized", "access_denied",
        "invalid_token", "invalid_access_token", "insufficient_scope", "bad_request",
        "invalid_request", "not_found", "too_many_requests", "rate_limit_exceeded",
        "internal_server_error", "service_unavailable"})

    def __init__(self, termo, token, *, max_produtos=1, max_ofertas=3,
                 transporte=None, relogio=time.monotonic, verificar_evidencias=False, evidencias_publicas=False,
                 modalidade="ranking", categoria_id=None, usar_tendencias=True, produtos_recentes=(), revisita=None):
        if (not isinstance(termo, str) or not 2 <= len(termo.strip()) <= 80
                or any(ord(c) < 32 for c in termo)):
            raise ConfiguracaoColetaInvalida("perfil_configuracao_invalida", "configuracao_perfil")
        if token is None or token == "":
            raise ConfiguracaoColetaInvalida("token_vazio", "entrada_token")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._-]{8,8192}", token):
            raise ConfiguracaoColetaInvalida("token_formato_rejeitado", "entrada_token")
        if type(max_produtos) is not int or max_produtos not in range(1, 4) or type(max_ofertas) is not int or max_ofertas not in range(1, 4):
            raise ConfiguracaoColetaInvalida("perfil_configuracao_invalida", "configuracao_perfil")
        if (type(verificar_evidencias) is not bool or type(evidencias_publicas) is not bool
                or verificar_evidencias and evidencias_publicas):
            raise ConfiguracaoColetaInvalida("perfil_configuracao_invalida", "configuracao_perfil")
        self.termo, self._token = termo.strip(), token
        if (modalidade not in {"ranking", "especifica", "automatico"} or type(usar_tendencias) is not bool
                or modalidade == "automatico" and (not isinstance(categoria_id, str) or not re.fullmatch(r"MLB[0-9]+", categoria_id))
                or modalidade != "automatico" and categoria_id is not None):
            raise ConfiguracaoColetaInvalida("perfil_configuracao_invalida", "configuracao_perfil")
        self.modalidade, self.categoria_id, self.usar_tendencias = modalidade, categoria_id, usar_tendencias
        if (not isinstance(produtos_recentes,(list,tuple)) or len(produtos_recentes)>20
                or any(not isinstance(v,str) or not re.fullmatch(r"MLB[0-9]+",v) for v in produtos_recentes)
                or produtos_recentes and modalidade != "automatico"):
            raise ConfiguracaoColetaInvalida("perfil_configuracao_invalida", "configuracao_perfil")
        self.produtos_ignorados = set(produtos_recentes)
        if revisita is not None:
            from persistencia_observacoes import _identidade
            try:
                if (modalidade != "automatico" or not isinstance(revisita,dict)
                        or set(revisita) != {"item_id","product_id","vendedor","variacao"}
                        or not isinstance(revisita["variacao"],dict) or set(revisita["variacao"]) != {"id"}):
                    raise ValueError()
                _identidade({**revisita,"moeda":"BRL"})
            except (ValueError,TypeError,KeyError):
                raise ConfiguracaoColetaInvalida("revisita_configuracao_invalida","configuracao_perfil") from None
        self.revisita = deepcopy(revisita)
        self.max_produtos, self.max_ofertas = max_produtos, max_ofertas
        self.transporte, self.relogio = transporte, relogio
        self.inicio = relogio()
        self.deadline = self.inicio + self.MAX_SEGUNDOS
        self.requisicoes = self.produtos = self.examinadas = self.rejeitadas = 0
        self.contagem = iniciar_contagem()
        self._eventos_http = []
        self.categorias = set()
        self._produtos_consultados = set()
        self.busca = dict(fonte="ranking_categoria", conclusao="nao_iniciada",
            descartados_metadados=0, duplicados=0, detalhes_incompativeis=0)
        if modalidade == "especifica": self.busca["fonte"] = "products_search"
        self.ofertas = []
        self.motivo = None
        self._interrompida = False
        self.etapa = "inicializacao_perfil"
        self.http_status = self.endpoint = self.erro_provedor = None
        self.ativa = False
        self._patches, self._ips = [], set()
        self.evidencias_habilitadas = verificar_evidencias or evidencias_publicas
        self.evidencias_publicas = evidencias_publicas
        self._rotas_evidencias = set()
        self._cache_itens, self._cache_vendedores = {}, {}
        self._lojas_oficiais = {}

    def falhar(self, motivo):
        self.motivo = self.motivo or motivo
        self._interrompida = True
        raise InterromperColeta(motivo) from None

    def vetar(self, motivo="efeito_externo_bloqueado"):
        self.motivo = self.motivo or motivo
        raise ViolacaoColeta(motivo)

    def restante(self):
        restante = self.deadline - self.relogio()
        if restante <= 0:
            self.falhar("prazo_global_excedido")
        return restante

    def _patch(self, objeto, nome, valor):
        self._patches.append((objeto, nome, getattr(objeto, nome)))
        setattr(objeto, nome, valor)

    def _auditar(self, evento, args):
        if not self.ativa:
            return
        if evento == "sqlite3.connect":
            self.vetar("sqlite_bloqueado")
        if evento in {"subprocess.Popen", "os.system", "os.exec", "os.spawn", "socket.bind"}:
            self.vetar("processo_ou_servico_bloqueado")
        if evento in {"os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.chmod", "os.utime", "os.link", "os.symlink"}:
            self.vetar("gravacao_bloqueada")
        if evento == "open" and isinstance(args[0], int):
            self.vetar("descritor_de_arquivo_bloqueado")
        if evento in {"open", "os.listdir", "os.scandir"} and isinstance(args[0], (str, bytes, os.PathLike)):
            nome = os.fsdecode(args[0]).replace("\\", "/").lower()
            partes = nome.split("/")
            if (any(p.startswith(".env") for p in partes)
                    or re.search(r"\.(db|sqlite|sqlite3)(-wal|-shm|-journal)?$", nome)
                    or "data" in partes or "user data" in partes
                    or any("edge_afiliado" in p or "edge_whatsapp" in p for p in partes)):
                self.vetar("arquivo_operacional_bloqueado")
            if evento == "open":
                modo = args[1] or ""
                flags = args[2] if len(args) > 2 else 0
                if any(c in modo for c in "wax+") or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                    self.vetar("gravacao_bloqueada")
            caminho = Path(os.fsdecode(args[0])).absolute()
            raizes_codigo = (Path(__file__).absolute().parent.parent, Path(sys.prefix).absolute(), Path(sys.base_prefix).absolute())
            codigo = caminho.suffix.lower() in {".py", ".pyc", ".pyd", ".dll", ".so"} and any(caminho.is_relative_to(r) for r in raizes_codigo)
            certificado = caminho.name in {"cacert.pem", "ca-certificates.crt"} and (
                any(caminho.is_relative_to(r) for r in raizes_codigo[1:]) or nome == "/etc/ssl/certs/ca-certificates.crt")
            diretorio_codigo = evento != "open" and any(caminho.is_relative_to(r) for r in raizes_codigo)
            if not (codigo or certificado or diretorio_codigo):
                self.vetar("arquivo_fora_do_perfil")
        if evento == "socket.getaddrinfo":
            host = args[0].decode("ascii") if isinstance(args[0], bytes) else args[0]
            if not _REDE.get() or host != "api.mercadolibre.com":
                self.vetar("rede_fora_do_perfil")
        if evento == "socket.connect":
            endereco = args[1]
            if not _REDE.get() or not isinstance(endereco, tuple) or endereco[1] != 443 or endereco[0] not in self._ips:
                self.vetar("rede_fora_do_perfil")

    def __enter__(self):
        global _EM_USO
        if _EM_USO or _ATUAL.get() is not None:
            raise ValueError("Perfil de homologação concorrente ou aninhado não permitido.")
        if any(n.split('.')[0] in _SERVICOS for n in sys.modules):
            raise ValueError("Inicie um processo limpo, sem módulos de serviços operacionais carregados.")
        _EM_USO, self.ativa = True, True
        self._contexto = _ATUAL.set(self)
        self._ambiente = dict(os.environ)
        self._bytecode = sys.dont_write_bytecode
        seguros = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
        os.environ.clear()
        os.environ.update(seguros)
        os.environ.update(PYTHON_DOTENV_DISABLED="1", PYTHONDONTWRITEBYTECODE="1",
            MODO_SIMULACAO="true", PUBLICACAO_ATIVA="false", WHATSAPP_PUBLICACAO_ATIVA="false",
            WHATSAPP_MODO_SIMULACAO="true", LLM_PRODUCT_PROVIDER="python", LLM_COPY_PROVIDER="python",
            BOT_PROMOCOES_CAMINHO_BANCO=str(Path(os.environ.get("TEMP", os.environ.get("TMP", "."))).absolute() / "homologacao_sem_banco.db"))
        sys.dont_write_bytecode = True
        try:
            referencia = weakref.ref(self)
            prova, instalada = object(), [False]
            def auditar(evento, args):
                perfil = referencia()
                if perfil is not None:
                    if evento == "bot_promocoes.homologacao.prova" and args == (prova,):
                        instalada[0] = True
                    perfil._auditar(evento, args)
            sys.addaudithook(auditar)
            # A API pode retornar sem erro quando um hook anterior impede a
            # instalação. Só continuar após receber um evento exclusivo aqui.
            sys.audit("bot_promocoes.homologacao.prova", prova)
            if not instalada[0]: self.vetar("auditoria_indisponivel")
            importar = builtins.__import__
            def importar_seguro(nome, *a, **kw):
                if nome.split('.')[0] in _SERVICOS:
                    self.vetar("import_de_servico_bloqueado")
                return importar(nome, *a, **kw)
            self._patch(builtins, "__import__", importar_seguro)
            class GuardarImports:
                def find_spec(guarda, nome, path=None, target=None):
                    if nome.split('.')[0] in _SERVICOS:
                        self.vetar("import_de_servico_bloqueado")
                    return None
            self._patch(sys, "meta_path", [GuardarImports(), *sys.meta_path])
            resolver = socket.getaddrinfo
            def resolver_seguro(host, *a, **kw):
                if not _REDE.get() or (host.decode("ascii") if isinstance(host, bytes) else host) != "api.mercadolibre.com":
                    self.vetar("rede_fora_do_perfil")
                self.restante()
                respostas = resolver(host, *a, **kw)
                for r in respostas:
                    if not ipaddress.ip_address(r[4][0]).is_global:
                        self.vetar("endereco_nao_publico")
                    self._ips.add(r[4][0])
                return respostas
            self._patch(socket, "getaddrinfo", resolver_seguro)
            import webbrowser
            self._patch(webbrowser, "open", lambda *a, **kw: self.vetar("navegador_bloqueado"))
            import httpx
            self.httpx = httpx
            self._send_original = httpx.Client.send
            self.cliente = httpx.Client(transport=self.transporte or httpx.HTTPTransport(retries=0, trust_env=False),
                trust_env=False, follow_redirects=False, timeout=8.0)
            def requisitar(cliente, method, url, **kw):
                return self.request(method, url, **kw)
            def enviar(cliente, request, **kw):
                return self.send(request, **kw)
            self._patch(httpx.Client, "request", requisitar)
            self._patch(httpx.Client, "send", enviar)
            self._patch(httpx, "request", self.request)
            self._patch(httpx, "get", lambda url, **kw: self.request("GET", url, **kw))
            for metodo in ("post", "put", "patch", "delete", "head", "options"):
                self._patch(httpx, metodo, lambda *a, **kw: self.vetar("metodo_http_bloqueado"))
            async def negar_async(*a, **kw):
                self.vetar("http_assincrono_bloqueado")
            self._patch(httpx.AsyncClient, "send", negar_async)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        global _EM_USO
        try:
            if hasattr(self, "cliente"):
                self.cliente.close()
        finally:
            for objeto, nome, valor in reversed(self._patches):
                setattr(objeto, nome, valor)
            self.ativa = False
            os.environ.clear()
            os.environ.update(self._ambiente)
            sys.dont_write_bytecode = self._bytecode
            _ATUAL.reset(self._contexto)
            _EM_USO = False

    def _validar_url(self, method, url):
        partes = urlsplit(str(url))
        if method != "GET": self.vetar("metodo_http_bloqueado")
        if (partes.scheme != "https" or partes.netloc != "api.mercadolibre.com" or partes.fragment
                or partes.username or partes.password): self.vetar("host_http_bloqueado")
        rota_coleta = re.fullmatch(r"/(sites/MLB/domain_discovery/search|categories/MLB[0-9]+|highlights/MLB/category/MLB[0-9]+|products/MLB[0-9]+(?:/items)?)", partes.path)
        rota_evidencia = self.evidencias_habilitadas and partes.path in self._rotas_evidencias
        rota_busca = self.modalidade == "especifica" and partes.path == "/products/search"
        rota_tendencia = (self.modalidade == "automatico" and self.usar_tendencias
            and partes.path == f"/trends/MLB/{self.categoria_id}")
        if not (rota_coleta or rota_evidencia or rota_busca or rota_tendencia):
            self.vetar("endpoint_http_bloqueado")
        pares = parse_qsl(partes.query, keep_blank_values=True)
        parametros = dict(pares)
        if len(pares) != len(parametros): self.vetar("parametros_http_bloqueados")
        if rota_busca:
            if parametros != {"site_id": "MLB", "status": "active", "q": self.termo, "limit": "10"}:
                self.vetar("parametros_http_bloqueados")
        elif partes.path.endswith("domain_discovery/search"):
            if parametros != {"q": self.termo, "limit": "1"}: self.vetar("parametros_http_bloqueados")
        elif partes.query:
            self.vetar("parametros_http_bloqueados")

    def request(self, method, url, **kw):
        # Client.get encaminha sentinelas do próprio HTTPX. Não são uma
        # autorização ou opção de redirecionamento fornecida pelo chamador.
        for nome in ("auth", "follow_redirects"):
            if kw.get(nome) is self.httpx._client.USE_CLIENT_DEFAULT:
                kw.pop(nome)
        if any(kw.get(k) is not None for k in ("content", "data", "json", "files", "cookies", "auth", "proxy", "extensions")):
            self.vetar("corpo_ou_credencial_http_bloqueado")
        if kw.get("follow_redirects"):
            self.vetar("redirecionamento_bloqueado")
        headers = kw.get("headers") or {}
        if any(k.lower() != "authorization" or v != "Bearer " + self._token for k, v in headers.items()):
            self.vetar("cabecalho_http_bloqueado")
        pedido = self.cliente.build_request(method, url, params=kw.get("params"), headers={"Authorization": "Bearer " + self._token})
        return self.send(pedido)

    def send(self, pedido, **kw):
        if not self.ativa or _ATUAL.get() is not self:
            self.vetar("perfil_inativo")
        # Uma falha encerra a rede deste perfil, mesmo se o chamador a capturar.
        # Preserva também contagem, etapa e diagnóstico da primeira interrupção.
        if self._interrompida:
            raise InterromperColeta(self.motivo)
        self._validar_url(pedido.method, pedido.url)
        if kw.get("follow_redirects") is True: self.vetar("redirecionamento_bloqueado")
        if pedido.content or pedido.headers.get("cookie"):
            self.vetar("corpo_ou_credencial_http_bloqueado")
        self.restante()
        if self.requisicoes >= self.MAX_REQUISICOES: self.falhar("orcamento_http_excedido")
        self.endpoint = pedido.url.path
        self.etapa = ("consulta_anuncio" if self.endpoint.startswith("/items/") else
                      "consulta_vendedor" if self.endpoint.startswith("/users/") else
                      "busca_especifica" if self.endpoint == "/products/search" else
                      "consulta_tendencias" if self.endpoint.startswith("/trends/") else
                      "descoberta_categoria" if self.endpoint.endswith("domain_discovery/search") else
                      "consulta_categoria" if self.endpoint.startswith("/categories/") else
                      "consulta_mais_vendidos" if self.endpoint.startswith("/highlights/") else
                      "consulta_ofertas" if self.endpoint.endswith("/items") else "consulta_produto")
        pedido.headers.clear()
        pedido.headers["Authorization"] = "Bearer " + self._token
        pedido.headers["Host"] = "api.mercadolibre.com"
        pedido.headers["Accept"] = "application/json"
        pedido.headers["Accept-Encoding"] = "identity"
        inicio = self.relogio()
        pedido.extensions["timeout"] = dict.fromkeys(("connect", "read", "write", "pool"), min(8.0, self.restante()))
        self.http_status = self.erro_provedor = None
        self.requisicoes += 1
        evento = dict(sequencia=self.requisicoes, familia=self.etapa, metodo="GET",
                      http_status=None, duracao_ms=None, resultado="INCONCLUSIVA")
        self._eventos_http.append(evento)
        autorizado = _REDE.set(True)
        resposta = None
        try:
            resposta = self._send_original(self.cliente, pedido, stream=True, auth=None, follow_redirects=False)
            self.http_status = evento["http_status"] = resposta.status_code
            if resposta.status_code != 200:
                evento["resultado"] = "HTTP_STATUS"
            self.restante()
            if 300 <= resposta.status_code < 400: self.falhar("redirecionamento_bloqueado")
            if resposta.status_code != 200:
                self.erro_provedor = "nao_classificado"
                if 400 <= resposta.status_code <= 599:
                    self.erro_provedor = self._codigo_erro_provedor(resposta, evento)
                self.falhar(f"http_{resposta.status_code}")
            limite = self.MAX_BYTES_OFERTAS if self.endpoint.endswith("/items") else self.MAX_BYTES
            resposta._content = self._ler_corpo_limitado(resposta, limite)
            evento["resultado"] = "CORPO_PROCESSADO"
            self.restante()
            return resposta
        except (InterromperColeta, ViolacaoColeta):
            if resposta is not None and evento["resultado"] == "INCONCLUSIVA":
                evento["resultado"] = "FALHA_LEITURA"
            raise
        except self.httpx.TimeoutException:
            evento["resultado"] = "FALHA_LEITURA" if resposta is not None else "TIMEOUT_SEM_STATUS"
            self.falhar("timeout")
        except self.httpx.RequestError as erro:
            if resposta is not None:
                evento["resultado"] = "FALHA_LEITURA"
            elif isinstance(erro, self.httpx.ConnectError):
                evento["resultado"] = "FALHA_CONEXAO"
            elif isinstance(erro, self.httpx.ReadError):
                evento["resultado"] = "FALHA_APOS_ENVIO"
            self.falhar("falha_conexao")
        finally:
            try:
                if resposta is not None:
                    resposta.close()
            except BaseException:
                evento["resultado"] = "INCONCLUSIVA"
                raise
            finally:
                _REDE.reset(autorizado)
                duracao = (self.relogio() - inicio) * 1000
                if math.isfinite(duracao) and 0 <= duracao <= MAX_DURACAO_MS:
                    evento["duracao_ms"] = round(duracao)

    def _ler_corpo_limitado(self, resposta, limite):
        """Streaming bruto: limita a expansão gzip antes de alocar todo o corpo.

        iter_bytes(chunk_size=...) do HTTPX limita trechos após descompactar,
        portanto não protege a alocação interna do decoder. Continuamos pedindo
        identity, mas aceitamos um membro gzip completo dentro do mesmo teto.
        """
        self.restante()
        codificacao = resposta.headers.get("content-encoding", "identity").strip().lower()
        if codificacao not in {"identity", "", "gzip"}:
            self.falhar("codificacao_resposta_nao_suportada")
        limite_recebido = limite + (4096 if codificacao == "gzip" else 0)
        declarado = resposta.headers.get("content-length")
        if declarado is not None:
            if not re.fullmatch(r"[0-9]{1,10}", declarado): self.falhar("resposta_incompativel")
            declarado = int(declarado)
            if declarado > limite_recebido: self.falhar("resposta_muito_grande")
        if resposta.is_stream_consumed:
            # Fixtures HTTPX podem chegar já materializados e decodificados.
            conteudo = resposta.content
            if len(conteudo) > limite: self.falhar("resposta_muito_grande")
            if codificacao != "gzip" and declarado is not None and len(conteudo) != declarado:
                self.falhar("resposta_truncada" if len(conteudo) < declarado else "resposta_incompativel")
            self.restante()
            return conteudo

        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if codificacao == "gzip" else None
        conteudo, recebidos = bytearray(), 0
        try:
            for trecho in resposta.iter_raw(chunk_size=4096):
                self.restante()
                recebidos += len(trecho)
                if recebidos > limite_recebido: self.falhar("resposta_muito_grande")
                if decoder is not None:
                    trecho = decoder.decompress(trecho, limite + 1 - len(conteudo))
                    if decoder.unused_data: self.falhar("resposta_comprimida_invalida")
                if len(conteudo) + len(trecho) > limite: self.falhar("resposta_muito_grande")
                conteudo.extend(trecho)
            if decoder is not None and not decoder.eof: self.falhar("resposta_comprimida_invalida")
        except zlib.error:
            self.falhar("resposta_comprimida_invalida")
        if declarado is not None and recebidos != declarado:
            self.falhar("resposta_truncada" if recebidos < declarado else "resposta_incompativel")
        self.restante()
        return bytes(conteudo)

    def _codigo_erro_provedor(self, resposta, evento):
        # Não descomprimir conteúdo remoto para fins de diagnóstico. Não usar
        # Response.json(): stream de erro pode ser enorme, lento ou ilegível.
        generico = "nao_classificado"
        if resposta.headers.get("content-encoding", "identity").lower() not in {"", "identity"}:
            return generico
        if resposta.headers.get("content-type", "").split(";", 1)[0].strip().lower() not in {
                "application/json", "application/problem+json"}:
            return generico
        try:
            if resposta.is_stream_consumed:
                conteudo = resposta.content
                if len(conteudo) > self.MAX_ERRO_BYTES: return generico
            else:
                conteudo = bytearray()
                for trecho in resposta.iter_raw():
                    self.restante()
                    if len(conteudo) + len(trecho) > self.MAX_ERRO_BYTES: return generico
                    conteudo.extend(trecho)
                conteudo = bytes(conteudo)
            self.restante()
            objeto = carregar_objeto_restrito(conteudo, self.MAX_ERRO_BYTES)
            self.restante()
        except (InterromperColeta, ViolacaoColeta):
            evento["resultado"] = "FALHA_LEITURA"
            raise
        except Exception:
            # Um diagnóstico ilegível nunca transforma HTTP de erro em sucesso.
            # ViolacaoColeta/InterromperColeta continuam interrompendo a coleta.
            evento["resultado"] = "FALHA_LEITURA"
            return generico
        if objeto is None: return generico
        if "status" in objeto and (type(objeto["status"]) is not int or objeto["status"] != resposta.status_code):
            return generico
        codigos = set()
        for chave in ("error", "code"):
            codigo = objeto.get(chave)
            if (isinstance(codigo, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", codigo)
                    and codigo in self.CODIGOS_PROVEDOR and self._token not in codigo):
                codigos.add(codigo)
        return codigos.pop() if len(codigos) == 1 else generico

    def json(self, resposta, formato):
        self.restante()
        try:
            dados = resposta.json()
        except (ValueError, RecursionError): self.falhar("json_invalido")
        if formato == "busca_produtos":
            valido = (isinstance(dados, dict) and isinstance(dados.get("results"), list)
                and all(isinstance(d, dict) and isinstance(d.get("id"), str)
                    and re.fullmatch(r"MLB[0-9]+", d["id"]) and isinstance(d.get("name"), str)
                    and 0 < len(d["name"]) <= 500 and d.get("status") == "active" for d in dados["results"]))
        elif formato == "tendencias":
            valido = (isinstance(dados, list) and all(isinstance(d, dict) and isinstance(d.get("keyword"), str)
                and 1 <= len(d["keyword"]) <= 80 and all(ord(c) >= 32 for c in d["keyword"]) for d in dados))
        elif formato == "categorias":
            valido = isinstance(dados, list) and all(isinstance(d, dict) and re.fullmatch(r"MLB[0-9]+", str(d.get("category_id", ""))) for d in dados)
        elif formato == "categoria":
            valido = isinstance(dados, dict) and isinstance(dados.get("path_from_root"), list) and all(isinstance(d, dict) and isinstance(d.get("id"), str) for d in dados["path_from_root"])
        elif formato == "produtos":
            valido = isinstance(dados, dict) and isinstance(dados.get("content"), list) and all(isinstance(d, dict) and isinstance(d.get("type"), str) and isinstance(d.get("id"), str) for d in dados["content"])
        elif formato == "produto":
            valido = isinstance(dados, dict) and re.fullmatch(r"MLB[0-9]+", str(dados.get("id", ""))) and isinstance(dados.get("name"), str) and 0 < len(dados["name"]) <= 500
        elif formato in {"evidencia_item", "evidencia_vendedor"}:
            # Um objeto incompleto permanece evidência incompleta; não inventar
            # campos nem descartar todo o lote apenas porque faltou reputação.
            valido = isinstance(dados, dict)
        else:
            valido = isinstance(dados, dict) and isinstance(dados.get("results"), list)
            if valido:
                valido = all(not isinstance(o, dict) or o.get("shipping") is None or isinstance(o["shipping"], dict) for o in dados["results"])
        if not valido: self.falhar("resposta_incompativel")
        self.restante()
        return dados

    def _projetar_evidencia(self, tipo, dados):
        """Só campos necessários; não retorna perfil, contato ou conteúdo livre."""
        def inteiro(v):
            return type(v) is int and abs(v) < 2**63
        def numero(v):
            return type(v) in (int, float) and (v == 0 or preco_catalogo_valido(abs(v)))
        def ml_id(v):
            return isinstance(v, str) and re.fullmatch(r"MLB[0-9]{1,29}", v) is not None
        def campos_item(origem, campos):
            destino = {}
            for campo in campos:
                if campo not in origem: continue
                valor = origem[campo]
                if (campo in {"id", "catalog_product_id"} and ml_id(valor)
                        or campo in {"seller_id", "available_quantity"} and inteiro(valor)
                        or campo == "price" and numero(valor)
                        or campo == "currency_id" and valor in ("BRL", "USD", "ARS", "MXN", "CLP", "COP", "UYU", "PEN")
                        or campo == "status" and valor in ("active", "paused", "closed", "inactive", "under_review", "not_yet_active", "payment_required")):
                    destino[campo] = valor
            return destino
        if tipo == "item":
            resultado = campos_item(dados, ("id", "catalog_product_id", "seller_id", "price", "currency_id", "status", "available_quantity"))
            variacoes = dados.get("variations")
            if (isinstance(variacoes, list) and len(variacoes) <= 100
                    and all(isinstance(v, dict) and inteiro(v.get("id")) and v["id"] > 0 for v in variacoes)):
                resultado["variations"] = [dict(id=v["id"], **campos_item(v, ("catalog_product_id", "price", "available_quantity"))) for v in variacoes]
            return resultado
        resultado = {}
        if inteiro(dados.get("id")) and dados["id"] > 0: resultado["id"] = dados["id"]
        status, reputacao = dados.get("status"), dados.get("seller_reputation")
        if isinstance(status, dict) and status.get("site_status") in ("active", "inactive", "blocked", "suspended"):
            resultado["status"] = {"site_status": status["site_status"]}
        if isinstance(reputacao, dict):
            r = {}
            if reputacao.get("level_id") in ("1_red", "2_orange", "3_yellow", "4_light_green", "5_green"):
                r["level_id"] = reputacao["level_id"]
            if "real_level" in reputacao:
                real = reputacao["real_level"]
                r["real_level"] = real if real in ("red", "orange", "yellow", "light_green", "green") else None
            resultado["seller_reputation"] = r
        return resultado

    def coletar_evidencias(self):
        """Completa o lote já coletado, sem novos produtos, histórico ou SQLite."""
        if not self.ativa or _ATUAL.get() is not self or not self.evidencias_habilitadas:
            self.vetar("perfil_evidencias_inativo")
        if self._interrompida:
            raise InterromperColeta(self.motivo)
        if len(self.ofertas) > self.max_ofertas: self.vetar("limite_ofertas_excedido")
        def consultar(tipo, identificador):
            cache = self._cache_itens if tipo == "item" else self._cache_vendedores
            if identificador not in cache:
                rota = f"/items/{identificador}" if tipo == "item" else f"/users/{identificador}"
                self._rotas_evidencias.add(rota)
                resposta = self.request("GET", "https://api.mercadolibre.com" + rota)
                dados = self.json(resposta, "evidencia_item" if tipo == "item" else "evidencia_vendedor")
                cache[identificador] = dict(verificado=True, fonte="items" if tipo == "item" else "users",
                    consultado_em=datetime.now(timezone.utc).isoformat(), dados=self._projetar_evidencia(tipo, dados))
                if tipo == "item":
                    # O perfil não comprova que o token pertence ao vendedor.
                    # Quantidades retornadas podem ser referenciais; não são
                    # evidência independente de estoque, mesmo com HTTP 200.
                    cache[identificador]["estoque_verificado"] = False
            return deepcopy(cache[identificador])
        vistos = set()
        for oferta in self.ofertas:
            self.restante()
            duplicada = oferta["item_id"] in vistos
            vistos.add(oferta["item_id"])
            provas = oferta["evidencias_comerciais"] = {}
            tipo_consultado = "item"
            try:
                inicial = avaliar_oferta_coletada(oferta, duplicada_no_lote=duplicada)
                if inicial["estado"] == "REJEITADA": continue
                item_id, vendedor = oferta.get("item_id"), oferta.get("vendedor")
                # Modo público é escolhido antes da execução; nunca é fallback
                # de um acesso negado. O cache/projetor de usuários é o mesmo.
                if (not self.evidencias_publicas and isinstance(item_id, str)
                        and re.fullmatch(r"MLB[0-9]{1,29}", item_id)):
                    provas["item"] = consultar("item", item_id)
                parcial = avaliar_oferta_coletada(oferta, evidencias=provas)
                if parcial["estado"] != "REJEITADA" and type(vendedor) is int and 0 < vendedor < 2**63:
                    tipo_consultado = "vendedor"
                    provas["vendedor"] = consultar("vendedor", vendedor)
            except InterromperColeta:
                if self.motivo == "http_403" and self.http_status == 403:
                    # Registro negativo em memória, não um snapshot verificado.
                    # A triagem existente ignora provas com verificado=False.
                    provas[tipo_consultado] = dict(verificado=False,
                        fonte="items" if tipo_consultado == "item" else "users",
                        consultado_em=datetime.now(timezone.utc).isoformat(), dados={},
                        diagnostico=dict(motivo="http_403", http_status=403, etapa=self.etapa,
                            endpoint=self.endpoint, erro_provedor=self.erro_provedor))
                raise  # Não consultar alternativas, vendedores ou outras ofertas.
            finally:
                oferta["triagem_comercial"] = avaliar_oferta_coletada(oferta, evidencias=provas,
                    duplicada_no_lote=duplicada)
        self.restante()

    def observar(self, produto, ofertas, validas):
        self.examinadas += len(ofertas)
        self.rejeitadas += len(ofertas) - len(validas)
        instante = datetime.now(timezone.utc).isoformat()
        for oferta in validas:
            loja = oferta.get("official_store_id")
            if type(loja) is int and loja > 0:
                self._lojas_oficiais[oferta["item_id"]] = loja
            nome = ''.join(c for c in produto["name"] if ord(c) >= 32).replace(self._token, "[REMOVIDO]")[:200]
            normalizada = dict(product_id=produto["id"], item_id=oferta["item_id"],
                nome=nome, vendedor=oferta["seller_id"], preco=oferta["price"], moeda=oferta["currency_id"],
                url=f"https://www.mercadolivre.com.br/p/{produto['id']}?wid={oferta['item_id']}",
                fonte="Mercado Livre", observado_em=instante, validacao_comercial="NAO_VERIFICADA",
                disponibilidade={"verificacao": "NAO_VERIFICADA",
                    "status_informado": oferta.get("status") if oferta.get("status") in {"active", "paused", "closed"} else None,
                    "quantidade_informada": oferta.get("available_quantity") if type(oferta.get("available_quantity")) is int and oferta["available_quantity"] >= 0 else None},
                variacao={"id": oferta.get("variation_id") if type(oferta.get("variation_id")) is int and oferta["variation_id"] > 0 else None, "verificacao": "NAO_VERIFICADA"})
            normalizada["triagem_comercial"] = avaliar_oferta_coletada(normalizada,
                duplicada_no_lote=any(o["item_id"] == normalizada["item_id"] for o in self.ofertas))
            self.ofertas.append(normalizada)

    def resumo(self):
        provas = {o["item_id"]: {"vendedor": self._cache_vendedores.get(o["vendedor"])} for o in self.ofertas}
        # Só o lote já obtido; sem novos GETs, SQLite ou classificação de
        # estoque. Reputação vem do cache protegido, nunca da própria oferta.
        entradas = [{**o, "_indice_coleta": i} for i, o in enumerate(self.ofertas)]
        priorizadas = priorizar_candidatos(self.termo, entradas, evidencias_por_item=provas,
            lojas_oficiais_por_item=self._lojas_oficiais) if self.ofertas else []
        # Preservar a API existente: ofertas continua na ordem da coleta.
        # Só a interface de revisão consome a permutação explícita, sem IDs
        # ambíguos quando o mesmo anúncio aparece mais de uma vez no lote.
        ordem = [o.pop("_indice_coleta") for o in priorizadas]
        ofertas = [o for _, o in sorted(zip(ordem, priorizadas))]
        eventos = self._eventos_http
        incompleta = any(e["resultado"] == "INCONCLUSIVA" for e in eventos)
        telemetria = dict(versao=VERSAO, ciclo_id=None, estado="PARCIAL" if incompleta else "COMPLETA",
                          total_tentativas=self.requisicoes, eventos=eventos)
        resultado = dict(perfil="homologacao_coleta", sucesso=self.motivo is None,
            estado="interrompida" if self.motivo else "concluida" if self.ofertas else "vazia",
            motivo=self.motivo, termo=self.termo, ofertas=ofertas, ordem_revisao=ordem, busca=dict(self.busca),
            modalidade=self.modalidade,
            etapa=self.etapa, http_status=self.http_status, endpoint=self.endpoint,
            erro_provedor=self.erro_provedor,
            requisicoes=self.requisicoes, telemetria=telemetria, categorias_examinadas=len(self.categorias),
            produtos_examinados=self.produtos, ofertas_examinadas=self.examinadas,
            ofertas_rejeitadas=self.rejeitadas, duracao_segundos=round(max(0, self.relogio()-self.inicio), 3),
            limites=dict(requisicoes=12, segundos=60, categorias=1, produtos=self.max_produtos, ofertas=self.max_ofertas),
            persistencia=False, publicacao=False, ia=False, carryover=False)
        def limpar(valor):
            if isinstance(valor, str): return valor.replace(self._token, "[REMOVIDO]")
            if isinstance(valor, list): return [limpar(v) for v in valor]
            if isinstance(valor, dict): return {k: limpar(v) for k, v in valor.items()}
            return valor
        resultado = limpar(resultado)
        resultado["contagem_coleta"] = resumir_contagem(self.contagem)
        return resultado

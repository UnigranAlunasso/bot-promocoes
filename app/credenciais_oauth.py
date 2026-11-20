"""Persistência e exclusão mútua do OAuth existente. Import não lê configuração.

O journal reserva a tentativa antes do POST. Atomicidade do arquivo local não
é atomicidade com o provedor. Pendência ou recuperação nunca provoca retry.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import zlib

import httpx

ENV_PATH = Path(__file__).absolute().parent.parent / ".env"
URL_TOKEN = "https://api.mercadolibre.com/oauth/token"
URL_USUARIO = "https://api.mercadolibre.com/users/me"
PREFIXO = "MERCADO_LIVRE_"
CHAVES = tuple(PREFIXO + k for k in ("ACCESS_TOKEN", "REFRESH_TOKEN", "TOKEN_EXPIRA_EM"))
LIMITE_ARQUIVO = 1024 * 1024
LIMITE_RESPOSTA = 16 * 1024
LIMITE_RESPOSTA_COMPRIMIDA = 32 * 1024


class ErroOAuth(Exception):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(codigo)


class ErroPersistenciaIncertaOAuth(ErroOAuth):
    """A alteração local ocorreu; sua durabilidade não foi confirmada.

    Não implica rollback, ausência de gravação ou permissão para repetir POST.
    """
    alteracao_local_realizada = True

    def __init__(self):
        super().__init__("durabilidade_persistencia_oauth_nao_confirmada")


def digest(dados):
    return hashlib.sha256(dados if isinstance(dados, bytes) else dados.encode("utf-8")).hexdigest()


def caminho_absoluto(caminho):
    valor = Path(caminho)
    if not valor.is_absolute() or ".." in valor.parts:
        raise ErroOAuth("caminho_configuracao_invalido")
    return valor  # Não resolve, procura ou abre o .env quando há injeção.


def proteger_arquivo(fd, caminho):
    """Antes de escrever segredos: 0600 POSIX ou DACL privada no Windows."""
    if os.name != "nt":
        os.fchmod(fd, 0o600)
        return
    import ctypes
    from ctypes import wintypes as w
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_info = api.GetNamedSecurityInfoW
    get_info.argtypes = [w.LPWSTR, w.DWORD, w.DWORD, ctypes.POINTER(w.LPVOID),
                        w.LPVOID, w.LPVOID, w.LPVOID, ctypes.POINTER(w.LPVOID)]
    get_info.restype = w.DWORD
    sid_string = api.ConvertSidToStringSidW
    sid_string.argtypes = [w.LPVOID, ctypes.POINTER(w.LPWSTR)]
    sid_string.restype = w.BOOL
    converter = api.ConvertStringSecurityDescriptorToSecurityDescriptorW
    converter.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(w.LPVOID), w.LPVOID]
    converter.restype = w.BOOL
    aplicar = api.SetFileSecurityW
    aplicar.argtypes = [w.LPCWSTR, w.DWORD, w.LPVOID]
    aplicar.restype = w.BOOL
    kernel.LocalFree.argtypes = [w.LPVOID]
    kernel.LocalFree.restype = w.LPVOID
    dono, original, novo, texto_sid = w.LPVOID(), w.LPVOID(), w.LPVOID(), w.LPWSTR()
    try:
        if get_info(str(caminho), 1, 1, ctypes.byref(dono), None, None, None, ctypes.byref(original)):
            raise OSError()
        if not sid_string(dono, ctypes.byref(texto_sid)): raise OSError()
        sddl = f"D:P(A;;FA;;;SY)(A;;FA;;;{texto_sid.value})"
        if not converter(sddl, 1, ctypes.byref(novo), None): raise OSError()
        if not aplicar(str(caminho), 0x80000004, novo): raise OSError()
    finally:
        for ponteiro in (texto_sid, original, novo):
            if ponteiro: kernel.LocalFree(ctypes.cast(ponteiro, w.LPVOID))


def verificar_regular(caminho):
    info = caminho.lstat()
    if not stat.S_ISREG(info.st_mode) or caminho.is_symlink() or info.st_nlink != 1:
        raise ErroOAuth("armazenamento_inseguro")
    if getattr(info, "st_file_attributes", 0) & 0x400:
        raise ErroOAuth("armazenamento_inseguro")


def _sincronizar_diretorio(caminho):
    """POSIX: tornar durável a entrada alterada, além dos bytes do arquivo.

    Windows mantém o mecanismo existente; fsync de diretório via os.open não
    é portável nesse sistema. Nunca ignorar EINVAL/EIO no ramo POSIX.
    """
    if os.name == "nt": return
    fd = os.open(os.path.dirname(os.fspath(caminho)),
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _confirmar_durabilidade(caminho):
    try:
        _sincronizar_diretorio(caminho)
    except (Exception, KeyboardInterrupt):
        raise ErroPersistenciaIncertaOAuth() from None


def substituir_atomico(caminho, dados, *, esperado=None):
    caminho = caminho_absoluto(caminho)
    fd, temporario = tempfile.mkstemp(prefix=".tmp_oauth_", dir=caminho.parent)
    try:
        proteger_arquivo(fd, temporario)
        with os.fdopen(fd, "wb") as arquivo:
            fd = None
            arquivo.write(dados)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        if esperado is not None:
            verificar_regular(caminho)
            if caminho.read_bytes() != esperado: raise ErroOAuth("estado_local_desatualizado")
        elif os.path.lexists(caminho):
            verificar_regular(caminho)
        os.replace(temporario, caminho)
        _confirmar_durabilidade(caminho)
    finally:
        if fd is not None: os.close(fd)
        if os.path.exists(temporario): os.unlink(temporario)


@dataclass(repr=False)
class Snapshot:
    bruto: bytes = field(repr=False)
    valores: dict = field(repr=False)
    partes: list = field(repr=False)
    bom: bytes = field(repr=False)


class ArmazenamentoOAuth:
    def __init__(self, caminho):
        self.caminho = caminho_absoluto(caminho)
        self.journal = Path(str(self.caminho) + ".oauth.estado.json")
        self.recuperacao = Path(str(self.caminho) + ".oauth.recuperacao")
        self.lock = Path(str(self.caminho) + ".oauth.lock")
        self.travado = False

    @contextmanager
    def bloquear(self, espera=5):
        fd, adquirido, aguardou = None, False, False
        try:
            if os.path.lexists(self.lock): verificar_regular(self.lock)
            fd = os.open(self.lock, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
            proteger_arquivo(fd, self.lock)
            if os.fstat(fd).st_size == 0: os.write(fd, b"0")
            fim = time.monotonic() + espera
            while True:
                try:
                    self._lock(fd, True)
                    adquirido = self.travado = True
                    break
                except OSError as erro:
                    if erro.errno not in (11, 13, 35, 36) and getattr(erro, "winerror", None) not in (32, 33):
                        raise ErroOAuth("falha_obter_bloqueio") from None
                    aguardou = True
                    if time.monotonic() >= fim: raise ErroOAuth("bloqueio_timeout") from None
                    time.sleep(min(0.02, max(0, fim - time.monotonic())))
            yield aguardou
        except OSError:
            raise ErroOAuth("falha_armazenamento_oauth" if adquirido else "falha_obter_bloqueio") from None
        finally:
            erro_liberacao = False
            try:
                if adquirido:
                    try: self._lock(fd, False)
                    except OSError: erro_liberacao = True
            finally:
                self.travado = False
                if fd is not None:
                    try: os.close(fd)
                    except OSError: erro_liberacao = True
            # Manter o arquivo: excluir permitiria locks em inodes distintos.
            if erro_liberacao: raise ErroOAuth("falha_liberar_bloqueio") from None

    @staticmethod
    def _lock(fd, obter):
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK if obter else msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, (fcntl.LOCK_EX | fcntl.LOCK_NB) if obter else fcntl.LOCK_UN)

    def ler(self):
        if not self.travado: raise ErroOAuth("bloqueio_necessario")
        from dotenv.parser import parse_stream
        verificar_regular(self.caminho)
        if self.caminho.stat().st_size > LIMITE_ARQUIVO: raise ErroOAuth("estado_local_invalido")
        bruto = self.caminho.read_bytes()
        bom = b"\xef\xbb\xbf" if bruto.startswith(b"\xef\xbb\xbf") else b""
        try:
            partes = list(parse_stream(io.StringIO(bruto[len(bom):].decode("utf-8"))))
            valores = {}
            for parte in partes:
                if parte.error: raise ErroOAuth("estado_local_invalido")
                if parte.key:
                    if parte.key.startswith(PREFIXO) and parte.key in valores:
                        raise ErroOAuth("estado_local_invalido")
                    valores[parte.key] = parte.value
            return Snapshot(bruto, valores, partes, bom)
        except (UnicodeError, ValueError):
            raise ErroOAuth("estado_local_invalido") from None

    def ler_estado(self):
        if not self.travado: raise ErroOAuth("bloqueio_necessario")
        if not os.path.lexists(self.journal):
            return dict(versao=1, estado="pronto", refresh_utilizados=[], codigos_utilizados=[], refresh_atual=None)
        verificar_regular(self.journal)
        if self.journal.stat().st_size > LIMITE_ARQUIVO: raise ErroOAuth("estado_local_invalido")
        estado = json_estrito(self.journal.read_bytes())
        if (not isinstance(estado, dict) or set(estado) != {"versao", "estado", "refresh_utilizados", "codigos_utilizados", "refresh_atual"}
                or type(estado["versao"]) is not int or estado["versao"] != 1
                or not isinstance(estado["estado"], str)
                or estado["estado"] not in {"pronto", "pendente", "incerto", "rejeitado", "codigo_rejeitado", "cliente_rejeitado", "concluido"}):
            raise ErroOAuth("estado_local_invalido")
        for chave in ("refresh_utilizados", "codigos_utilizados"):
            valores = estado[chave]
            if not isinstance(valores, list) or len(valores) > 10000 or any(not hash_valido(v) for v in valores):
                raise ErroOAuth("estado_local_invalido")
        if estado["refresh_atual"] is not None and not hash_valido(estado["refresh_atual"]):
            raise ErroOAuth("estado_local_invalido")
        if estado["estado"] == "concluido" and estado["refresh_atual"] is None:
            raise ErroOAuth("estado_local_invalido")
        return estado

    def salvar_estado(self, estado):
        if not self.travado: raise ErroOAuth("bloqueio_necessario")
        dados = json.dumps(estado, separators=(",", ":")).encode()
        if len(dados) > LIMITE_ARQUIVO: raise ErroOAuth("estado_local_invalido")
        substituir_atomico(self.journal, dados)

    def conferir(self, snapshot):
        verificar_regular(self.caminho)
        if self.caminho.read_bytes() != snapshot.bruto: raise ErroOAuth("estado_local_desatualizado")

    def confirmar(self, snapshot, tokens):
        novas = {CHAVES[0]: tokens[0], CHAVES[1]: tokens[1], CHAVES[2]: str(tokens[2])}
        quebra = "\r\n" if b"\r\n" in snapshot.bruto else "\n"
        texto, vistos = [], set()
        for parte in snapshot.partes:
            if parte.key in novas:
                vistos.add(parte.key)
                texto.append(f"{parte.key}='{novas[parte.key]}'{quebra}")
            else: texto.append(parte.original.string)
        for chave in CHAVES:
            if chave not in vistos:
                if texto and not texto[-1].endswith(("\n", "\r")): texto.append(quebra)
                texto.append(f"{chave}='{novas[chave]}'{quebra}")
        candidato = snapshot.bom + "".join(texto).encode("utf-8")
        if os.path.lexists(self.recuperacao): raise ErroOAuth("reconciliacao_obrigatoria")
        substituir_atomico(self.recuperacao, candidato)
        self.conferir(snapshot)
        substituir_atomico(self.caminho, candidato, esperado=snapshot.bruto)


def hash_valido(valor):
    return isinstance(valor, str) and re.fullmatch(r"[0-9a-f]{64}", valor) is not None


def json_estrito(dados, *, permitir_decimais=False):
    def pares(p):
        if len(dict(p)) != len(p): raise ValueError()
        return dict(p)
    def constante(_): raise ValueError()
    try:
        return json.loads(dados.decode("utf-8"), object_pairs_hook=pares,
                          parse_constant=constante,
                          parse_float=Decimal if permitir_decimais else constante)
    except (ValueError, UnicodeError, RecursionError, InvalidOperation): return None


def token_valido(valor):
    return (isinstance(valor, str) and 8 <= len(valor) <= 8192
            and re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", valor) is not None)


def validar_resposta(resposta, anterior, agora, usados):
    if not isinstance(resposta, dict): raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
    acesso, refresh, validade = (resposta.get(k) for k in ("access_token", "refresh_token", "expires_in"))
    if (not token_valido(acesso) or not token_valido(refresh) or refresh == anterior
            or digest(refresh) in usados or type(validade) is not int or not 1 <= validade <= 31536000):
        raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
    if "token_type" in resposta and resposta["token_type"] != "Bearer" and resposta["token_type"] != "bearer":
        raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
    return acesso, refresh, int(agora()) + validade


def _ler_resposta_limitada(resposta, fim):
    """Limita também a alocação do descompressor, antes de formar o JSON.

    iter_bytes(chunk_size=...) do HTTPX fragmenta APÓS descompactar; não limita
    a memória alocada pelo decoder. No transporte real lemos bytes brutos e
    aceitamos somente identity ou um membro gzip completo, sem dados extras.
    """
    def prazo():
        if time.monotonic() >= fim: raise httpx.ReadTimeout("prazo_oauth")

    prazo()
    codificacao = resposta.headers.get("content-encoding", "identity").strip().lower()
    if codificacao not in {"identity", "", "gzip"}:
        raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
    if resposta.is_stream_consumed:
        # Respostas já materializadas por transportes injetados estão decodificadas.
        dados = resposta.content
        if len(dados) > LIMITE_RESPOSTA:
            raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
        prazo()
        return dados

    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if codificacao == "gzip" else None
    dados, recebidos = bytearray(), 0
    try:
        for trecho in resposta.iter_raw(chunk_size=1024):
            prazo()
            recebidos += len(trecho)
            if recebidos > LIMITE_RESPOSTA_COMPRIMIDA:
                raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
            if decoder is not None:
                # O byte adicional detecta excesso sem alocar toda a expansão.
                trecho = decoder.decompress(trecho, LIMITE_RESPOSTA + 1 - len(dados))
                if decoder.unused_data:
                    raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
            if len(dados) + len(trecho) > LIMITE_RESPOSTA:
                raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
            dados.extend(trecho)
        if decoder is not None and not decoder.eof:
            raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria")
    except zlib.error:
        raise ErroOAuth("resposta_invalida_reconciliacao_obrigatoria") from None
    prazo()
    return bytes(dados)


def requisicao(method, url, *, transporte, fim, **kw):
    if (method, url) not in {("POST", URL_TOKEN), ("GET", URL_USUARIO)}:
        raise ErroOAuth("endpoint_oauth_bloqueado")
    restante = fim - time.monotonic()
    if restante <= 0: raise ErroOAuth("timeout_antes_http")
    headers = httpx.Headers(kw.pop("headers", None))
    # Não negociar decoders sem um limite demonstrável de descompactação.
    headers["Accept-Encoding"] = "gzip, identity"
    with httpx.Client(transport=transporte, trust_env=False, follow_redirects=False,
                      timeout=min(20, restante)) as cliente:
        with cliente.stream(method, url, headers=headers, **kw) as resposta:
            dados = _ler_resposta_limitada(resposta, fim)
            return resposta.status_code, json_estrito(dados, permitir_decimais=True)


def sincronizar_ambiente(valores):
    # Só após confirmação, ou ao reler uma geração já confirmada sob lock.
    os.environ.update({k: valores[k] for k in CHAVES if valores.get(k) is not None})


def trocar_bloqueado(arquivo, snapshot, estado, dados, *, tipo, transporte, agora, fim,
                    sincronizar=True):
    referencia = digest(dados["refresh_token"] if tipo == "refresh" else dados["code"])
    lista = "refresh_utilizados" if tipo == "refresh" else "codigos_utilizados"
    if referencia in estado[lista]:
        raise ErroOAuth("refresh_token_rejeitado" if tipo == "refresh" else "codigo_oauth_ja_utilizado")
    if len(estado[lista]) >= 10000: raise ErroOAuth("reconciliacao_obrigatoria")
    if time.monotonic() >= fim: raise ErroOAuth("timeout_antes_http")
    estado[lista].append(referencia)
    estado["estado"] = "pendente"
    try:
        arquivo.salvar_estado(estado)  # Sem segredos; anterior continua intacto.
    except ErroPersistenciaIncertaOAuth:
        # A reserva pode estar visível/durável; só a ausência de POST é certa.
        raise ErroOAuth("durabilidade_pre_http_nao_confirmada") from None
    except Exception:
        raise ErroOAuth("falha_persistencia_antes_http") from None
    try:
        status, resposta = requisicao("POST", URL_TOKEN, transporte=transporte, fim=fim, data=dados)
        if status != 200:
            erro = resposta.get("error") if isinstance(resposta, dict) else None
            if status in (400, 401) and erro in ("invalid_grant", "invalid_client"):
                estado["estado"] = (("rejeitado" if tipo == "refresh" else "codigo_rejeitado")
                                    if erro == "invalid_grant" else "cliente_rejeitado")
                arquivo.salvar_estado(estado)
                raise ErroOAuth(("refresh_token_rejeitado" if tipo == "refresh" else "codigo_oauth_rejeitado")
                                if erro == "invalid_grant" else "cliente_oauth_rejeitado")
            # O status é conhecido; não prova recusa do Refresh Token nem rotação.
            # Somente os erros OAuth reconhecidos acima encerram essa incerteza.
            raise ErroOAuth(f"http_{status}_reconciliacao_obrigatoria")
        tokens = validar_resposta(resposta, snapshot.valores.get(CHAVES[1]), agora, estado["refresh_utilizados"])
        try:
            arquivo.confirmar(snapshot, tokens)
            estado["refresh_atual"], estado["estado"] = digest(tokens[1]), "concluido"
            arquivo.salvar_estado(estado)
            arquivo.recuperacao.unlink()
            _confirmar_durabilidade(arquivo.recuperacao)
        except ErroOAuth:
            raise
        except Exception:
            raise ErroOAuth("falha_persistencia_reconciliacao_obrigatoria") from None
        if sincronizar:
            sincronizar_ambiente(dict(zip(CHAVES, (tokens[0], tokens[1], str(tokens[2])))))
        return True, "renovacao_confirmada" if tipo == "refresh" else "autorizacao_confirmada"
    except ErroOAuth as erro:
        if erro.codigo == "timeout_antes_http":
            estado[lista].remove(referencia)
            estado["estado"] = "pronto"
        elif estado["estado"] not in {"rejeitado", "codigo_rejeitado", "cliente_rejeitado"}: estado["estado"] = "incerto"
        try: arquivo.salvar_estado(estado)
        except Exception: pass  # O registro pendente já durável também bloqueia.
        raise
    except (Exception, KeyboardInterrupt):
        estado["estado"] = "incerto"
        try: arquivo.salvar_estado(estado)
        except Exception: pass
        raise ErroOAuth("resultado_incerto_reconciliacao_obrigatoria") from None


def validar_cliente(snapshot):
    for chave in (PREFIXO + "CLIENT_ID", PREFIXO + "CLIENT_SECRET"):
        valor = snapshot.valores.get(chave)
        if not isinstance(valor, str) or not 1 <= len(valor) <= 8192 or any(ord(c) < 33 or ord(c) > 126 for c in valor):
            raise ErroOAuth("configuracao_oauth_invalida")


def conferir_estado(arquivo, snapshot, estado, *, autorizacao=False):
    if os.path.lexists(arquivo.recuperacao): raise ErroOAuth("reconciliacao_obrigatoria")
    if autorizacao: return  # Novo consentimento pode substituir uma tentativa incerta.
    if estado["estado"] in ("pendente", "incerto"): raise ErroOAuth("reconciliacao_obrigatoria")
    if estado["estado"] == "rejeitado": raise ErroOAuth("refresh_token_rejeitado")
    if estado["estado"] == "cliente_rejeitado": raise ErroOAuth("cliente_oauth_rejeitado")
    if estado["refresh_atual"] and digest(snapshot.valores.get(CHAVES[1]) or "") != estado["refresh_atual"]:
        raise ErroOAuth("estado_local_desatualizado")


def executar_renovacao(caminho, *, transporte=None, agora=time.time,
                       espera_bloqueio=5, limite_segundos=30, verificar=False, apenas_verificar=False):
    try:
        arquivo = ArmazenamentoOAuth(caminho)
        fim = time.monotonic() + limite_segundos
        if time.monotonic() >= fim: raise ErroOAuth("timeout_antes_http")
        with arquivo.bloquear(espera_bloqueio) as aguardou:
            snapshot, estado = arquivo.ler(), arquivo.ler_estado()
            conferir_estado(arquivo, snapshot, estado)
            acesso = snapshot.valores.get(CHAVES[0])
            if verificar or apenas_verificar:
                if not token_valido(acesso): status, usuario = 401, None
                else:
                    try:
                        status, usuario = requisicao("GET", URL_USUARIO, transporte=transporte, fim=fim,
                                                     headers={"Authorization": "Bearer " + acesso})
                    except Exception:
                        return False, "validacao_access_inconclusiva"
                if status == 200 and isinstance(usuario, dict) and type(usuario.get("id")) is int and usuario["id"] > 0:
                    sincronizar_ambiente(snapshot.valores)
                    return True, "access_token_ainda_valido"
                if status != 401: return False, "validacao_access_inconclusiva"
                if apenas_verificar: return False, "access_token_rejeitado"
            else:
                validade = snapshot.valores.get(CHAVES[2])
                if not isinstance(validade, str) or not re.fullmatch(r"[0-9]{1,13}", validade):
                    raise ErroOAuth("estado_local_desatualizado")
                if token_valido(acesso) and int(validade) > agora() + 30:
                    sincronizar_ambiente(snapshot.valores)
                    return True, "tokens_ja_atualizados" if aguardou else "access_token_ainda_valido"
            validar_cliente(snapshot)
            refresh = snapshot.valores.get(CHAVES[1])
            if not token_valido(refresh): raise ErroOAuth("configuracao_oauth_invalida")
            dados = dict(grant_type="refresh_token", client_id=snapshot.valores[PREFIXO + "CLIENT_ID"],
                         client_secret=snapshot.valores[PREFIXO + "CLIENT_SECRET"], refresh_token=refresh)
            resultado = trocar_bloqueado(arquivo, snapshot, estado, dados, tipo="refresh",
                                         transporte=transporte, agora=agora, fim=fim)
            if verificar and resultado[0]:
                atual = arquivo.ler().valores[CHAVES[0]]
                try:
                    status, usuario = requisicao("GET", URL_USUARIO, transporte=transporte, fim=fim,
                                                 headers={"Authorization": "Bearer " + atual})
                except Exception:
                    return False, "token_renovado_validacao_inconclusiva"
                if not (status == 200 and isinstance(usuario, dict) and type(usuario.get("id")) is int and usuario["id"] > 0):
                    return False, "token_renovado_validacao_inconclusiva"
            return resultado
    except ErroOAuth as erro: return False, erro.codigo
    except KeyboardInterrupt: return False, "interrompida_antes_http"
    except Exception: return False, "falha_interna_oauth"

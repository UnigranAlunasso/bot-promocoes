"""Política ASSISTIDA_V1, isolada da autorização comercial automatizada.

Sem configuração, rede ou banco no import. Declarações humanas não são provas
independentes. Somente o banco dedicado de revisão é usado pelo serviço.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re
import threading
import weakref
from functools import wraps
from urllib.parse import parse_qs, urlparse

from homologar_afiliado import avaliar_link_manual
from links_afiliado import classificar_url_ml
from mensagens_publicacao import montar_mensagem_observada
from ofertas_catalogo import _instante
from persistencia_revisao import carregar_json_publico, MAX_BYTES
from identidade_telegram import validar_identidade_oficial, validar_recibo_oficial, ReciboTelegramInvalido


DECLARACOES = ("anuncio_conferido", "vendedor_conferido", "reputacao_conferida", "preco_conferido", "estoque_conferido", "variacao_conferida",
    "destino_afiliado", "geracao_oficial", "canal_publico", "canal_proprio", "canal_cadastrado_programa")
_ATIVOS = {"ENVIANDO", "CONFIRMADA", "INCERTA"}
_MUTAVEIS = {"hash", "estado", "codigo", "confirmado_em", "recibo", "historico"}
_PERMISSOES = weakref.WeakKeyDictionary()
_MUTEX = threading.Lock()
_LOG_MUTEX = threading.RLock()


def _logs_serializados(funcao):
    @wraps(funcao)
    def executar(*args, **kwargs):
        with _LOG_MUTEX:
            return funcao(*args, **kwargs)
    return executar


class _Permissao:
    pass


def _emitir(p, api, vigente):
    permissao = _Permissao()
    with _MUTEX:
        _PERMISSOES[permissao] = (os.getpid(), p["hash"], api, vigente)
    return permissao


def _consumir(permissao, p, api):
    with _MUTEX:
        try: registro = _PERMISSOES.pop(permissao, None)
        except TypeError: registro = None
    if (registro is None or registro[:3] != (os.getpid(), p.get("hash"), api)
            or p.get("hash") != _hash(p) or registro[3]() is not True):
        raise FalhaTelegramAssistido()


def _hash(r):
    return hashlib.sha256(json.dumps({k: v for k, v in r.items() if k not in _MUTAVEIS},
        sort_keys=True, ensure_ascii=True, allow_nan=False).encode("ascii")).hexdigest()


def _canal(destino):
    return (isinstance(destino, str) and re.fullmatch(r"-100[0-9]{1,16}", destino) is not None
            and -(2**63) < int(destino) < 0)


def _username(valor):
    return isinstance(valor, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", valor) is not None


def validar_configuracao_publica(config):
    if (not isinstance(config, dict) or set(config) != {"destino", "bot_id", "bot_username", "canal_username"}
            or not _canal(config["destino"]) or type(config["bot_id"]) is not int or config["bot_id"] <= 0
            or not _username(config["bot_username"]) or not _username(config["canal_username"])):
        raise ValueError("configuracao_publica_assistida_invalida")
    return deepcopy(config)


def validar_selecao(oferta, selecao):
    """Somente a escolha declarada. UP, catálogo e variation_id não são aliases."""
    if not isinstance(selecao, dict): raise ValueError("selecao_assistida_invalida")
    tipo = selecao.get("tipo")
    if tipo in ("SEM_VARIACOES", "VARIACAO_TRADICIONAL"):
        if (set(selecao) != {"tipo"} or (tipo == "SEM_VARIACOES") != (oferta["variation_id"] is None)):
            raise ValueError("tipo_de_variacao_divergente")
        return dict(tipo=tipo)
    if (tipo != "OPCAO_CATALOGO" or set(selecao) != {"tipo", "cor", "product_id", "cor_conferida", "identidade_apos_selecao_conferida"}
            or oferta["variation_id"] is not None or selecao["product_id"] != oferta["product_id"]
            or selecao["cor_conferida"] is not True or selecao["identidade_apos_selecao_conferida"] is not True
            or not isinstance(selecao["cor"], str) or not re.fullmatch(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ -]{0,39}", selecao["cor"])):
        raise ValueError("opcao_catalogo_nao_conferida_ou_divergente")
    return {**selecao, "cor": normalizar_cor_catalogo(oferta, selecao["cor"])}


def normalizar_cor_catalogo(oferta, valor):
    """Sintaxe/cor literal; não cria declarações nem identificadores."""
    if (not isinstance(valor, str) or not re.fullmatch(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ -]{0,39}", valor)
            or any(not c.isalpha() and c not in " -" for c in valor)):
        raise ValueError("cor_catalogo_invalida")
    cor = " ".join(valor.casefold().split())
    if not cor.strip(" -"): raise ValueError("cor_catalogo_invalida")
    aliases = {"preta": "preto", "branca": "branco", "vermelha": "vermelho", "amarela": "amarelo"}
    cor_comparacao = aliases.get(cor, cor).replace(" ", "-")
    encontradas = {aliases.get(c, c).replace(" ", "-") for c in re.findall(
        r"\b(?:azul[ -]claro|azul[ -]escuro|preto|preta|branco|branca|azul|rosa|vermelho|vermelha|amarelo|amarela|verde)\b",
        oferta["nome"].casefold())}
    if encontradas and cor_comparacao not in encontradas:
        raise ValueError("cor_catalogo_diverge_do_nome_da_oferta")
    return cor


def frase_confirmacao(p):
    return f'PUBLICAR_ASSISTIDO {p["id"]} {p["destino"]} {p["hash"][:12]}'


def _resultado(estado, codigo):
    return dict(estado=estado, codigo=codigo, modo="ASSISTIDA_V1", publicacao_autorizada=False,
                comercial_verificado=False, comissao_comprovada=False)


class PublicacaoAssistida:
    def __init__(self, fila, *, relogio=lambda: datetime.now(timezone.utc)):
        self.fila, self.repo, self.relogio = fila, fila._repositorio, relogio
        self.repo.habilitar_assistida()

    def configuracao_publica(self):
        with self.repo.transacao() as con:
            linha = con.execute("SELECT registro FROM configuracao_assistida WHERE id=1").fetchone()
            if linha:
                return validar_configuracao_publica(carregar_json_publico(linha[0]))
            # Compatibilidade: só a projeção pública de conferências anteriores,
            # nunca .env, logs, tokens ou flags de conferência humana.
            ultima = None
            for (texto,) in con.execute("SELECT registro FROM envios_assistidos"):
                r = carregar_json_publico(texto)
                if r.get("politica") != "ASSISTIDA_V1" or r.get("hash") != _hash(r):
                    raise ValueError("registro_assistido_invalido")
                config = validar_configuracao_publica({k: r.get(k) for k in ("destino", "bot_id", "bot_username", "canal_username")})
                t = _instante(r.get("conferido_em"))
                if t is None: raise ValueError("registro_assistido_invalido")
                if ultima is None or t > ultima[0]: ultima = (t, config)
            return ultima[1] if ultima else None

    def salvar_configuracao_publica(self, config):
        config = validar_configuracao_publica(config)  # Recusar segredos/campos desconhecidos antes de gravar.
        validar_identidade_oficial(config)
        with self.repo.transacao(escrever=True) as con:
            con.execute("""INSERT INTO configuracao_assistida(id,registro) VALUES(1,?)
                ON CONFLICT(id) DO UPDATE SET registro=excluded.registro""",
                (json.dumps(config, sort_keys=True, ensure_ascii=True),))

    def _ler(self, con, item_id):
        linha = con.execute("SELECT candidato_id,estado,registro FROM envios_assistidos WHERE item_id=? AND canal='telegram'",
                            (item_id,)).fetchone()
        if linha is None: return None
        r = carregar_json_publico(linha[2])
        if (r.get("id") != linha[0] or r.get("estado") != linha[1] or r.get("item_id") != item_id
                or r.get("politica") != "ASSISTIDA_V1" or r.get("origem") != "DECLARACAO_HUMANA"
                or r.get("comercial_verificado") is not False or r.get("comissao_comprovada") is not False
                or r.get("estado") not in {"CONFERIDA", "BLOQUEADA", *_ATIVOS}
                or not isinstance(r.get("historico"), list) or r.get("hash") != _hash(r)):
            raise ValueError("registro_assistido_invalido")
        return r

    def _salvar(self, con, r):
        texto = json.dumps(r, sort_keys=True, ensure_ascii=True, allow_nan=False)
        if len(texto.encode("utf-8")) > MAX_BYTES: raise ValueError("limite_auditoria_assistida")
        con.execute("""INSERT INTO envios_assistidos(item_id,canal,candidato_id,estado,registro)
            VALUES(?,'telegram',?,?,?) ON CONFLICT(item_id,canal) DO UPDATE SET
            candidato_id=excluded.candidato_id,estado=excluded.estado,registro=excluded.registro""",
            (r["item_id"], r["id"], r["estado"], texto))

    def _sem_automatico(self, con, item_id):
        # Só espelhos na revisão; não abre o banco operacional.
        from fluxo_semiautomatico import _hash as hash_automatico
        for texto_ficha, texto_previa in con.execute("""SELECT c.registro,p.registro FROM candidatos c
            JOIN preparacoes p ON p.candidato_id=c.id WHERE p.canal='telegram'"""):
            f, p = carregar_json_publico(texto_ficha), carregar_json_publico(texto_previa)
            if p.get("estado") not in {"PREVIA", "BLOQUEADA", "SOLICITADA", "INCERTA", "CONFIRMADA"} or p.get("hash_previa") != hash_automatico(p):
                raise ValueError("registro_automatizado_invalido")
            if f["oferta"]["item_id"] == item_id and p.get("estado") in {"SOLICITADA", "INCERTA", "CONFIRMADA"}:
                raise ValueError("publicacao_automatizada_pendente_ou_confirmada")

    def conferir(self, id, *, destino, bot_id, bot_username, canal_username, conferencia, destino_observado, inicio_conferencia=None):
        if (not _canal(destino) or type(bot_id) is not int or bot_id <= 0
                or not _username(bot_username) or not _username(canal_username)):
            raise ValueError("identidade_telegram_assistida_invalida")
        validar_identidade_oficial(dict(destino=destino, bot_id=bot_id, bot_username=bot_username, canal_username=canal_username))
        inicio = _instante(inicio_conferencia) if inicio_conferencia is not None else self.relogio()
        if inicio is None or not 0 <= (self.relogio()-inicio).total_seconds() <= 900:
            raise ValueError("conferencia_assistida_expirada")
        with self.repo.transacao(escrever=True) as con:
            f = self.fila.ficha(id)
            o, a = f["oferta"], f["afiliado"]
            if f["estado"] == "REJEITADO_MANUALMENTE" or a is None:
                raise ValueError("revisao_rejeitada_ou_sem_link")
            anterior = self._ler(con, o["item_id"])
            if anterior and anterior["estado"] in _ATIVOS:
                raise ValueError("anuncio_assistido_ja_consumido_ou_incerto")
            self._sem_automatico(con, o["item_id"])
            campos = {*DECLARACOES, "item_id", "seller_id", "preco", "variation_id", "reputacao"}
            if (not isinstance(conferencia, dict) or set(conferencia) not in (campos, campos | {"selecao"})
                    or any(conferencia.get(k) is not True for k in DECLARACOES)
                    or not all(o[k] is not None for k in ("item_id", "product_id", "vendedor"))
                    or conferencia["item_id"] != o["item_id"]
                    or type(conferencia["seller_id"]) is not int or conferencia["seller_id"] != o["vendedor"]
                    or type(conferencia["preco"]) not in (int, float) or conferencia["preco"] != o["preco"]
                    or conferencia["variation_id"] != o["variation_id"]
                    or conferencia["variation_id"] is not None and type(conferencia["variation_id"]) is not int
                    or conferencia["reputacao"] != "5_green"):
                raise ValueError("conferencia_humana_assistida_incompleta_ou_divergente")
            selecao = validar_selecao(o, conferencia.get("selecao", {"tipo": "SEM_VARIACOES" if o["variation_id"] is None else "VARIACAO_TRADICIONAL"}))
            avaliacao = avaliar_link_manual(o["product_id"], o["item_id"], a["link_curto"],
                destino_observado=destino_observado, geracao_oficial_declarada=True)
            cls = classificar_url_ml(destino_observado)
            if (avaliacao["estado"] == "REJEITADA" or not (cls["product_ids"] == {o["product_id"]}
                    or cls["item_ids"] == {o["item_id"]})):
                raise ValueError("destino_afiliado_assistido_incompativel")
            # Esta política não comprova desconto histórico. Bloquear também
            # alegações trazidas no nome, sem simplesmente copiá-las ao canal.
            if re.search(r"%|\bdescontos?\b|\beconomiz\w*|\bcupom\b|\bmenor\s+pre[cç]o\b|\bde\s+R\$", o["nome"], re.I):
                raise ValueError("alegacao_de_desconto_nao_permitida_no_assistido")
            historico = anterior["historico"] + [{k: v for k, v in anterior.items() if k != "historico"}] if anterior else []
            if len(historico) >= 100: raise ValueError("limite_auditoria_assistida")
            p = dict(politica="ASSISTIDA_V1", id=id, item_id=o["item_id"], contexto=f["contexto"],
                oferta=o, link=a["link_curto"], destino=destino, bot_id=bot_id, bot_username=bot_username,
                canal_username=canal_username, conferencia=deepcopy(conferencia), origem="DECLARACAO_HUMANA",
                destino_declarado=dict(product_ids=sorted(cls["product_ids"]), item_ids=sorted(cls["item_ids"])),
                mensagem=montar_mensagem_observada(o["nome"], o["preco"], a["link_curto"], repetir_nome_completo=False),
                conferido_em=inicio.isoformat(), estado="CONFERIDA", codigo="conferencia_humana_registrada",
                comercial_verificado=False, comissao_comprovada=False, confirmado_em=None, recibo=None, historico=historico)
            if "selecao" in conferencia:
                p["selecao"] = {**selecao, "origem": "DECLARACAO_HUMANA"}
                if selecao["tipo"] == "OPCAO_CATALOGO":
                    p["mensagem"] += "\n\nCor conferida: " + selecao["cor"] + ". Confira a opção antes de comprar."
                    p["selecao"]["identificador_opcao"] = None
                    # Presença informativa, sem guardar tracking ou atribuir
                    # semântica de variação/produto/user_product ao parâmetro.
                    p["selecao"]["parametro_opaco_presente"] = "product_trigger_id" in parse_qs(urlparse(destino_observado).query)
            p["hash"] = _hash(p)
            self._salvar(con, p)
            return deepcopy(p)

    def consultar(self, id):
        with self.repo.transacao() as con:
            f = self.fila.ficha(id)
            p = self._ler(con, f["oferta"]["item_id"])
            if p is None or p["id"] != id: raise ValueError("conferencia_assistida_ausente")
            return p

    def _vigente(self, con, id, hash_esperado, confirmacao):
        f = self.fila.ficha(id)
        p = self._ler(con, f["oferta"]["item_id"])
        if (p is None or p["id"] != id or p["estado"] not in {"CONFERIDA", "BLOQUEADA"}
                or p["hash"] != hash_esperado or confirmacao != frase_confirmacao(p)
                or p["contexto"] != f["contexto"] or f["estado"] == "REJEITADO_MANUALMENTE"):
            raise ValueError("aprovacao_assistida_invalida_ou_consumida")
        # Também invalida conferências produzidas por versões que aceitavam
        # qualquer canal/bot. Não altera recibos nem libera anúncios consumidos.
        validar_identidade_oficial(p)
        t = _instante(p["conferido_em"])
        if t is None or not 0 <= (self.relogio()-t).total_seconds() <= 900:
            raise ValueError("conferencia_assistida_expirada")
        self._sem_automatico(con, p["item_id"])
        return p

    def enviar(self, id, hash_esperado, confirmacao, *, api, autorizado=False):
        if autorizado is not True: return _resultado("BLOQUEADA", "modo_assistido_desabilitado")
        with self.repo.transacao() as con:
            p = self._vigente(con, id, hash_esperado, confirmacao)
        try:
            api.verificar(p)
        except Exception:
            # Nenhum sendMessage ocorreu. Não sobrescrever uma tentativa que
            # outro processo já tenha consumido durante a pré-verificação.
            with self.repo.transacao(escrever=True) as con:
                atual = self._ler(con, p["item_id"])
                if atual["hash"] == hash_esperado and atual["estado"] in {"CONFERIDA", "BLOQUEADA"}:
                    atual.update(estado="BLOQUEADA", codigo="identidade_canal_ou_permissao_nao_confirmada")
                    self._salvar(con, atual)
            return _resultado("BLOQUEADA", "identidade_canal_ou_permissao_nao_confirmada")
        with self.repo.transacao(escrever=True) as con:
            p = self._vigente(con, id, hash_esperado, confirmacao)
            p.update(estado="ENVIANDO", codigo="tentativa_assistida_reservada", confirmado_em=self.relogio().isoformat())
            self._salvar(con, p)
        # A confirmação do commit acima é pré-condição do único POST de envio.
        def vigente():
            try:
                with self.repo.transacao() as con:
                    atual = self._ler(con, p["item_id"])
                    f = self.fila.ficha(id)
                    return (atual["hash"] == hash_esperado and atual["estado"] == "ENVIANDO"
                        and f["contexto"] == p["contexto"]
                        and 0 <= (self.relogio()-_instante(p["conferido_em"])).total_seconds() <= 900)
            except Exception:
                return False
        permissao = _emitir(p, api, vigente)
        try:
            recibo = validar_recibo_oficial(api.enviar(p, autorizacao=permissao), mensagem=p["mensagem"])
            r = _resultado("CONFIRMADA", "envio_assistido_confirmado")
        except ReciboTelegramInvalido as erro:
            # O POST pode ter sido bem-sucedido. Preservar referência e consumo
            # único mesmo quando destino/remetente do recibo não correspondem.
            recibo = erro.referencia
            r = _resultado("INCERTA", erro.codigo)
        except BaseException:
            recibo = None
            r = _resultado("INCERTA", "envio_assistido_inconclusivo")
        try:
            with self.repo.transacao(escrever=True) as con:
                atual = self._ler(con, p["item_id"])
                if atual["hash"] != hash_esperado or atual["estado"] != "ENVIANDO":
                    raise ValueError("registro_assistido_alterado")
                atual.update(estado=r["estado"], codigo=r["codigo"], recibo=recibo)
                self._salvar(con, atual)
        except BaseException:
            return _resultado("INCERTA", "confirmacao_local_assistida_inconclusiva")
        return r


class FalhaTelegramAssistido(RuntimeError):
    def __init__(self): super().__init__("telegram_assistido_nao_confirmado")


class TelegramAssistido:
    """Bot API independente da política comercial; sem configuração implícita.

    Só quatro métodos, sem retry/redirect/proxy de ambiente. Token nunca é
    persistido, recebido por argumento CLI ou incluído em diagnósticos.
    """
    def __init__(self, token, *, transporte=None):
        if not isinstance(token, str) or not re.fullmatch(r"[1-9][0-9]{0,19}:[A-Za-z0-9_-]{20,128}", token):
            raise ValueError("token_assistido_formato_invalido")
        self._token, self._transporte, self._cliente = token, transporte, None

    def __enter__(self):
        import httpx
        self._cliente = httpx.Client(transport=self._transporte, timeout=15, trust_env=False, follow_redirects=False)
        return self

    def __exit__(self, *args):
        try:
            if self._cliente is not None: self._cliente.close()
        finally:
            self._token, self._cliente = "", None

    @_logs_serializados
    def _chamar(self, metodo, dados, *, autorizacao=None, previa=None):
        if metodo not in {"getMe", "getChat", "getChatMember", "sendMessage"} or self._cliente is None:
            raise FalhaTelegramAssistido()
        if metodo == "sendMessage":
            _consumir(autorizacao, previa or {}, self)
            if dados != {"chat_id": previa["destino"], "text": previa["mensagem"]}:
                raise FalhaTelegramAssistido()
        nivel = logging.root.manager.disable
        logging.disable(max(nivel, logging.CRITICAL))
        try:
            with self._cliente.stream("POST", f"https://api.telegram.org/bot{self._token}/{metodo}",
                    data=dados, headers={"Accept-Encoding": "identity"}) as resposta:
                if resposta.status_code != 200 or resposta.headers.get("content-encoding", "identity") != "identity":
                    raise FalhaTelegramAssistido()
                corpo = bytearray()
                for trecho in resposta.iter_bytes(chunk_size=4096):
                    if len(corpo)+len(trecho) > 65536: raise FalhaTelegramAssistido()
                    corpo.extend(trecho)
                d = carregar_json_publico(bytes(corpo))
            if d.get("ok") is not True or not isinstance(d.get("result"), dict): raise FalhaTelegramAssistido()
            return d["result"]
        except Exception:
            raise FalhaTelegramAssistido() from None
        finally:
            logging.disable(nivel)

    def verificar(self, p):
        validar_identidade_oficial(p)
        bot = self._chamar("getMe", {})
        if (type(bot.get("id")) is not int or bot["id"] != p["bot_id"] or bot.get("is_bot") is not True
                or str(bot.get("username", "")).casefold() != p["bot_username"].casefold()):
            raise FalhaTelegramAssistido()
        canal = self._chamar("getChat", {"chat_id": p["destino"]})
        if (type(canal.get("id")) is not int or canal["id"] != int(p["destino"]) or canal.get("type") != "channel"
                or not _username(canal.get("username")) or canal["username"].casefold() != p["canal_username"].casefold()):
            raise FalhaTelegramAssistido()
        membro = self._chamar("getChatMember", {"chat_id": p["destino"], "user_id": p["bot_id"]})
        usuario = membro.get("user")
        if (membro.get("status") != "administrator" or membro.get("can_post_messages") is not True
                or not isinstance(usuario, dict) or type(usuario.get("id")) is not int
                or usuario["id"] != p["bot_id"] or usuario.get("is_bot") is not True):
            raise FalhaTelegramAssistido()

    def enviar(self, p, *, autorizacao=None):
        validar_identidade_oficial(p)
        r = self._chamar("sendMessage", {"chat_id": p["destino"], "text": p["mensagem"]},
                         autorizacao=autorizacao, previa=p)
        validar_recibo_oficial(r, mensagem=p["mensagem"])
        return r  # O serviço valida e persiste somente a projeção pública do recibo.

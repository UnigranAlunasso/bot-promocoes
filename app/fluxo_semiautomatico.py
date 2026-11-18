"""Revisão e prévia persistentes; transporte delegado, nunca uma nova publicação.

Importar este módulo não carrega configuração, IA, coletor ou publicador.
A revisão declarada e a exportação de texto não são autoridade operacional.
"""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from mensagens_publicacao import montar_mensagem_observada


_TRAVADOS = {"SOLICITADA", "INCERTA", "CONFIRMADA"}
_CAMPOS_HASH = ("id", "canal", "destino", "contexto", "mensagem", "criada_em")


def _hash(p):
    bruto = json.dumps({k: p[k] for k in _CAMPOS_HASH}, ensure_ascii=True, sort_keys=True)
    return hashlib.sha256(bruto.encode("ascii")).hexdigest()


def _destino(valor):
    if not isinstance(valor, str) or not re.fullmatch(r"[-A-Za-z0-9_]{1,100}", valor):
        raise ValueError("destino_invalido")
    return valor


def _mensagem(ficha):
    o, a = ficha["oferta"], ficha["afiliado"]
    if a is None:
        raise ValueError("link_declarado_ausente")
    return montar_mensagem_observada(o["nome"], o["preco"], a["link_curto"])


def _fonte_corresponde(ficha):
    """Presença/identidade independentes; elegibilidade fica no validador existente."""
    from validacao_comercial import obter_evidencias_confiaveis
    o = ficha["oferta"]
    try:
        pacote = obter_evidencias_confiaveis(o["product_id"], o["item_id"])
        if pacote is None:
            return False, "evidencias_comerciais_ausentes"
        fonte = pacote.get("oferta") if isinstance(pacote, dict) else None
        if (not isinstance(fonte, dict) or not isinstance(pacote.get("evidencias"), dict)
                or any(fonte.get(k) != o[k] for k in ("product_id", "item_id", "vendedor", "preco", "moeda", "nome"))
                or (fonte.get("variacao") or {}).get("id") != o["variation_id"]):
            return False, "contexto_comercial_divergente"
        return True, "fonte_independente_presente"
    except Exception:
        return False, "fonte_comercial_inconclusiva"


def _resultado(estado, codigo):
    return dict(estado=estado, codigo=codigo, publicacao_autorizada=False)


class FluxoSemiautomatico:
    """Prévia por canal; a estratégia de autorização atual continua humana.

    O gateway pode ser substituído futuramente por outro canal homologado.
    Nenhum gateway nem fornecedor de provas é escolhido por JSON ou ambiente.
    """
    def __init__(self, fila, *, criar_gateway=None):
        self.fila, self.criar_gateway = fila, criar_gateway
        self.repo = fila._repositorio
        self.repo.habilitar_preparacoes()

    def _ler(self, con, id, destino):
        p = self.repo.ler_preparacao(con, id, "telegram", _destino(destino))
        try:
            hash_correto = p is not None and p.get("hash_previa") == _hash(p)
        except (KeyError, TypeError, ValueError):
            hash_correto = False
        if (p is None or set(p) != {*_CAMPOS_HASH, "hash_previa", "estado", "codigo", "publicacao_autorizada", "historico"}
                or p.get("id") != id or p.get("canal") != "telegram" or p.get("destino") != destino
                or p.get("estado") not in {"PREVIA", "BLOQUEADA", *_TRAVADOS}
                or p.get("publicacao_autorizada") is not False or not isinstance(p.get("historico"), list)
                or not hash_correto):
            raise ValueError("previa_ausente_ou_invalida")
        return p

    def _sem_envio_anterior(self, con, id):
        self.repo.exigir_sem_envio_assistido(con, self.fila.ficha(id)["oferta"]["item_id"])
        for canal, destino in con.execute("SELECT canal,destino FROM preparacoes WHERE candidato_id=?", (id,)):
            if canal != "telegram" or self._ler(con, id, destino)["estado"] in _TRAVADOS:
                raise ValueError("publicacao_ja_solicitada_ou_confirmada")

    def _vigente(self, p, *, aprovada=False):
        f = self.fila.ficha(p["id"])
        try:
            idade = (datetime.now(timezone.utc) - datetime.fromisoformat(p["criada_em"])).total_seconds()
        except (ValueError, TypeError):
            raise ValueError("previa_invalida") from None
        if (f["contexto"] != p["contexto"] or p["mensagem"] != _mensagem(f) or not 0 <= idade <= 900
                or aprovada and f["estado"] != "APROVADO_MANUALMENTE"):
            raise ValueError("previa_vencida_alterada_ou_sem_revisao")
        return f

    def preparar(self, id, destino):
        _destino(destino)
        with self.repo.transacao(escrever=True) as con:
            # Bloqueio por candidato, inclusive em outro destino. Não oferecer
            # uma segunda tentativa enquanto houver envio não reconciliado.
            self._sem_envio_anterior(con, id)
            f = self.fila.ficha(id)
            anterior = self.repo.ler_preparacao(con, id, "telegram", destino)
            historico = anterior["historico"] if anterior else []
            if len(historico) >= 100:
                raise ValueError("limite_tentativas_revisao")
            p = dict(id=id, canal="telegram", destino=destino, contexto=f["contexto"], mensagem=_mensagem(f),
                criada_em=datetime.now(timezone.utc).isoformat(), estado="PREVIA", codigo="previa_nao_autoriza_envio",
                publicacao_autorizada=False, historico=historico)
            p["hash_previa"] = _hash(p)
            self.repo.salvar_preparacao(con, p)
            return deepcopy(p)

    def previa(self, id, destino):
        with self.repo.transacao() as con:
            return self._ler(con, id, destino)

    def exportar_manual(self, id):
        return dict(mensagem=_mensagem(self.fila.ficha(id)), codigo="EXPORTACAO_MANUAL_NAO_AUTORIZA_BOT",
                    aviso="Rascunho de preço observado; não comprova promoção, anúncio ou comissão.",
                    publicacao_autorizada=False)

    def bloqueios(self, id):
        """Diagnóstico local, sem importar publicador/configuração ou abrir operação.

        A fonte interna continua independente da revisão. Não usar JSON da
        ficha ou declarações humanas como evidências comerciais.
        """
        from validacao_comercial import obter_evidencias_confiaveis
        from ofertas_catalogo import avaliar_oferta_coletada
        f = self.fila.ficha(id)
        o = f["oferta"]
        oferta = {**o, "variacao": {"id": o["variation_id"]}}
        pacote, estado_fonte = None, "AUSENTE"
        try:
            pacote = obter_evidencias_confiaveis(o["product_id"], o["item_id"])
            if pacote is not None:
                estado_fonte = "DIVERGENTE_OU_INVALIDA"
                origem = pacote.get("oferta") if isinstance(pacote, dict) else None
                if (isinstance(origem, dict) and isinstance(pacote.get("evidencias"), dict)
                        and all(origem.get(k) == o[k] for k in ("product_id", "item_id", "vendedor", "nome", "moeda", "preco"))
                        and (origem.get("variacao") or {}).get("id") == o["variation_id"]):
                    estado_fonte = "PRESENTE_NAO_AUTORIZA_ENVIO"
        except Exception:
            estado_fonte = "INCONCLUSIVA"
        provas = deepcopy(pacote["evidencias"]) if estado_fonte == "PRESENTE_NAO_AUTORIZA_ENVIO" else {}
        # Deduplicação precisa ser medida na conexão operacional pelo fluxo
        # existente. Este diagnóstico não abre essa base nem aceita sua flag.
        provas.pop("deduplicacao", None)
        r = avaliar_oferta_coletada(oferta, evidencias=provas)
        codigos = [m["codigo"] for m in r["motivos"]]
        if estado_fonte == "AUSENTE": codigos.insert(0, "evidencias_comerciais_ausentes")
        elif estado_fonte != "PRESENTE_NAO_AUTORIZA_ENVIO": codigos.insert(0, "fonte_comercial_nao_utilizavel")
        if f["estado"] != "APROVADO_MANUALMENTE": codigos.append("revisao_individual_pendente")
        codigos.extend(("prova_operacional_afiliado_nao_consultada", "revalidacao_operacional_obrigatoria",
                        "confirmacao_da_mensagem_e_destino_obrigatoria"))
        return dict(fonte_operacional=estado_fonte, bloqueios=list(dict.fromkeys(codigos)),
            aprovacao_humana="DECLARACAO_HUMANA", publicacao_autorizada=False,
            aviso="Diagnóstico parcial: não consulta a base operacional nem libera envio.")

    def aprovar_e_enviar(self, id, destino, hash_previa):
        with self.repo.transacao(escrever=True) as con:
            p = self._ler(con, id, destino)
            if p["hash_previa"] != hash_previa or p["estado"] != "PREVIA":
                raise ValueError("previa_ja_consumida_ou_diferente")
            self._sem_envio_anterior(con, id)
            f = self._vigente(p, aprovada=True)
            ok, codigo = _fonte_corresponde(f)
            if not ok:
                return _resultado("BLOQUEADA", codigo)
            if self.criar_gateway is None:
                return _resultado("BLOQUEADA", "gateway_operacional_nao_habilitado")
            p.update(estado="SOLICITADA", codigo="confirmacao_operacional_ainda_obrigatoria")
            p["historico"].append(dict(hash_previa=hash_previa, estado="SOLICITADA", codigo=p["codigo"]))
            self.repo.salvar_preparacao(con, p)
        # Não manter transação de revisão durante o prompt ou transporte.
        def contexto_vigente():
            try:
                with self.repo.transacao() as con:
                    atual = self._ler(con, id, destino)
                    if atual["estado"] != "SOLICITADA" or atual["hash_previa"] != hash_previa:
                        return False
                    ficha = self._vigente(atual, aprovada=True)
                    return _fonte_corresponde(ficha)[0]
            except Exception:
                return False
        try:
            gateway = self.criar_gateway()
            r = gateway.enviar(f, p, verificar_contexto=contexto_vigente)
            if (not isinstance(r, dict) or r.get("estado") not in {"BLOQUEADA", "CONFIRMADA", "INCERTA"}
                    or not re.fullmatch(r"[a-z_]{1,100}", r.get("codigo", ""))):
                r = _resultado("INCERTA", "resultado_gateway_desconhecido")
        except BaseException:
            # Inclusive interrupção entre envio e recibo: nunca oferecer retry.
            r = _resultado("INCERTA", "resultado_operacional_inconclusivo")
        with self.repo.transacao(escrever=True) as con:
            atual = self._ler(con, id, destino)
            if atual["hash_previa"] != hash_previa or atual["estado"] != "SOLICITADA":
                raise ValueError("registro_envio_inconclusivo_reconciliar")
            atual.update(r)
            atual["historico"][-1].update(r)
            self.repo.salvar_preparacao(con, atual)
        return r


class TelegramExistente:
    """Adaptador estreito: nenhuma nova confirmação, reserva ou transporte."""
    def __init__(self, publicador, seguranca, fila_operacional):
        self.publicador, self.seguranca, self.fila = publicador, seguranca, fila_operacional

    def enviar(self, ficha, previa, *, verificar_contexto):
        from validacao_comercial import validar_fila
        from mensagens_publicacao import salvar_mensagem_validada
        p, s = self.publicador, self.seguranca
        if previa["destino"] != p.TELEGRAM_CHAT_ID or not verificar_contexto():
            return _resultado("BLOQUEADA", "destino_ou_contexto_incompativel")
        o = ficha["oferta"]
        caminho = p.CAMINHO_BANCO
        def buscar():
            with closing(sqlite3.connect(Path(caminho).as_uri() + "?mode=ro", uri=True)) as con:
                return con.execute("""SELECT id,categoria,termo,produto,preco,product_id,item_id,
                    affiliate_url,opportunity_score,status FROM fila_publicacao
                    WHERE item_id=? AND data_operacional=?""", (o["item_id"], self.fila.data_operacional_atual())).fetchone()
        linha = buscar()
        if linha is None:
            if not verificar_contexto():
                return _resultado("BLOQUEADA", "contexto_revisao_alterado")
            self.fila.salvar_candidato_fila("revisao_individual", o["nome"], o["product_id"], o["item_id"],
                o["nome"], o["preco"], None, None, None, None)
            linha = buscar()
        if linha is None or (linha[3], linha[4], linha[5], linha[6]) != (o["nome"], o["preco"], o["product_id"], o["item_id"]):
            return _resultado("BLOQUEADA", "fila_operacional_divergente")
        id_fila = linha[0]
        ok, _, contexto = validar_fila(caminho, id_fila)
        if not ok:
            return _resultado("BLOQUEADA", "triagem_comercial_nao_elegivel")
        if not s.validar_prova_afiliado_fila(id_fila, affiliate_url=ficha["afiliado"]["link_curto"], mensagem=previa["mensagem"])[0]:
            return _resultado("BLOQUEADA", "prova_operacional_afiliado_ausente")
        if not verificar_contexto() or not salvar_mensagem_validada(caminho, id_fila, previa["mensagem"],
                contexto_esperado=contexto, promocao_esperada=linha):
            return _resultado("BLOQUEADA", "preparacao_operacional_bloqueada")
        promocao = p.buscar_promocao(id_fila)
        if promocao is None or promocao[6] != previa["mensagem"]:
            return _resultado("BLOQUEADA", "mensagem_operacional_divergente")
        # PUBLICAR continua sendo pedido dentro da reserva existente. O
        # callback só acrescenta um veto; nunca fornece autoridade de envio.
        confirmado = p.publicar(promocao, verificar_contexto=verificar_contexto)
        with closing(sqlite3.connect(Path(caminho).as_uri() + "?mode=ro", uri=True)) as con:
            controle = con.execute("SELECT estado FROM controle_publicacao WHERE fila_id=? AND canal=? AND destino=?",
                                   (id_fila, "telegram", previa["destino"])).fetchone()
        estado = controle[0] if controle else None
        if estado == "confirmada":
            return _resultado("CONFIRMADA", "publicacao_confirmada" if confirmado else "publicacao_anterior_confirmada")
        if estado in {"enviando", "incerta", "reservada"} or confirmado:
            return _resultado("INCERTA", "reconciliacao_operacional_obrigatoria")
        return _resultado("BLOQUEADA", "publicador_nao_autorizou_envio")


def criar_telegram_operacional():
    """Somente após opt-in explícito e pré-verificação da fonte independente."""
    import publicador_telegram
    import seguranca_publicacao
    import fila_publicacao
    return TelegramExistente(publicador_telegram, seguranca_publicacao, fila_publicacao)

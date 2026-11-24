"""Recepção simulada de eventos públicos, com revisão e deduplicação em memória."""

from copy import deepcopy
from hashlib import sha256
import json
import math
import re
from threading import Lock

from entrada_ofertas import CAMPOS_PUBLICOS_OFERTA, adaptar_oferta_externa
from interpretar_ofertas import interpretar_oferta, validar_texto_local
from ofertas_catalogo import _instante
from revisao_manual import FilaRevisao, PENDENTE


MAX_EVENTOS = 1000
MAX_BYTES_EVENTO = 8192
_PLATAFORMAS = {"telegram", "feed_parceiro"}
_CONTEXTO_EVENTO = {"plataforma", "fonte_id", "mensagem_id", "instante"}
_CAMPOS_OFERTA = CAMPOS_PUBLICOS_OFERTA | {"origem"}
_ID_FEED = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")


def _id_externo(plataforma, valor, *, mensagem=False):
    if plataforma == "telegram":
        return type(valor) is int and (-2**63 < valor < 2**63) and (valor > 0 if mensagem else valor != 0)
    return type(valor) is str and _ID_FEED.fullmatch(valor) is not None


def _data_evento(valor):
    return _instante(valor) if type(valor) is str and len(valor) <= 40 else None


def _hash_evento(chave, instante, oferta):
    if type(oferta) is not dict or oferta.keys() - _CAMPOS_OFERTA:
        raise ValueError("campos_oferta_nao_permitidos")
    for valor in oferta.values():
        if type(valor) is str and len(valor) <= MAX_BYTES_EVENTO:
            continue
        if (valor is None or type(valor) is int and valor.bit_length() <= 64
                or type(valor) is float and math.isfinite(valor)):
            continue
        raise ValueError("valores_oferta_invalidos")
    try:
        dados = json.dumps([chave, instante, oferta], sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, UnicodeError):
        raise ValueError("valores_oferta_invalidos") from None
    if len(dados) > MAX_BYTES_EVENTO:
        raise ValueError("evento_muito_grande")
    return sha256(dados).digest()


def _resultado(estado, codigo, **campos):
    return dict(estado=estado, codigo=codigo, identidade_autenticada=False, comercial_verificado=False,
                comissao_comprovada=False, publicacao_autorizada=False, **campos)


class ReceptorOfertas:
    """Configuração explícita e capacidade fixa para o tempo de vida da sessão."""

    def __init__(self, fontes_permitidas=(), *, limite_eventos=MAX_EVENTOS):
        if (type(limite_eventos) is not int or not 1 <= limite_eventos <= MAX_EVENTOS
                or type(fontes_permitidas) not in (list, tuple, set, frozenset)
                or len(fontes_permitidas) > MAX_EVENTOS):
            raise ValueError("configuracao_receptor_invalida")
        fontes = set()
        for fonte in fontes_permitidas:
            if (type(fonte) is not tuple or len(fonte) != 2 or type(fonte[0]) is not str
                    or fonte[0] not in _PLATAFORMAS or not _id_externo(*fonte)):
                raise ValueError("fonte_permitida_invalida")
            fontes.add(fonte)
        self._fontes = frozenset(fontes)
        self._eventos = {}
        self._fila = FilaRevisao()
        self._limite = limite_eventos
        self._lock = Lock()

    def receber(self, evento):
        """Recebe um evento estruturado de um transporte fictício ou declarado."""
        return self._receber(evento, "oferta")

    def receber_texto(self, evento):
        """Recebe texto ou legenda local com a mesma autorização e deduplicação."""
        return self._receber(evento, "texto")

    def _receber(self, evento, campo):
        if type(evento) is not dict or evento.keys() != _CONTEXTO_EVENTO | {campo}:
            return _resultado("REJEITADA", "evento_invalido")
        plataforma, fonte, mensagem = (evento[k] for k in ("plataforma", "fonte_id", "mensagem_id"))
        if (type(plataforma) is not str or plataforma not in _PLATAFORMAS
                or not _id_externo(plataforma, fonte) or not _id_externo(plataforma, mensagem, mensagem=True)):
            return _resultado("REJEITADA", "identidade_evento_invalida")
        if (plataforma, fonte) not in self._fontes:
            return _resultado("REJEITADA", "fonte_nao_permitida")
        instante = _data_evento(evento["instante"])
        if instante is None:
            return _resultado("REJEITADA", "instante_evento_invalido")
        instante = instante.isoformat()
        conteudo = evento[campo]
        chave = plataforma, fonte, mensagem
        if campo == "texto":
            erro = validar_texto_local(conteudo)
            if erro:
                return _resultado("REJEITADA", erro)
            # Assinatura inclui texto para identificar edições mesmo quando os
            # campos extraídos forem iguais. Nenhuma cópia do texto fica na sessão.
            assinatura = sha256(("texto\0" + instante + "\0" + conteudo).encode("utf-8")).digest()
        else:
            try:
                assinatura = _hash_evento(chave, instante, conteudo)
            except ValueError as erro:
                return _resultado("REJEITADA", str(erro))
        return self._registrar(chave, assinatura, instante,
                               lambda importar: self._processar(chave, instante, campo, conteudo, importar))

    def _registrar(self, chave, assinatura, instante, processar):
        with self._lock:
            if chave in self._eventos:
                anterior, resultado = self._eventos[chave]
                if anterior != assinatura:
                    return _resultado("REJEITADA", "mensagem_conflitante")
                return dict(deepcopy(resultado), repetida=True)
            if len(self._eventos) >= self._limite:
                return _resultado("REJEITADA", "limite_eventos_atingido")
            self._eventos[chave] = assinatura, _resultado("FALHA", "adaptacao_nao_confirmada")
            def importar(lote, falha):
                self._eventos[chave] = assinatura, falha
                return self._fila.adicionar_coleta(lote, com_contagem=True)

            resultado = processar(importar)
            self._eventos[chave] = assinatura, resultado
            return deepcopy(resultado)

    def _processar(self, chave, instante, campo, conteudo, importar):
        extras = {}
        if campo == "texto":
            try:
                interpretada = interpretar_oferta(conteudo)
            except Exception:
                return _resultado("FALHA", "interpretacao_nao_confirmada")
            extras = dict(interpretacao=interpretada.get("declaracao"))
            if interpretada["estado"] != "ENCAMINHAVEL":
                return _resultado(interpretada["estado"], interpretada["codigo"], instante=instante, **extras)
            conteudo = interpretada["oferta"]
        return self._encaminhar(chave, conteudo, instante, extras, importar)

    def _encaminhar(self, chave, oferta, instante, extras, importar):
        dados = {k: v for k, v in oferta.items() if k in CAMPOS_PUBLICOS_OFERTA}
        dados.setdefault("observado_em", instante)
        dados["origem"] = chave[0]
        try:
            adaptada = adaptar_oferta_externa(dados)
        except Exception:
            return _resultado("FALHA", "adaptacao_nao_confirmada", **extras)
        if adaptada["estado"] != PENDENTE:
            return _resultado("REJEITADA", adaptada["codigo"], **extras)
        declaracao = {k: adaptada[k] for k in ("origem", "identidades", "seletores_url", "dados_publicos")}
        campos = dict(declaracao=declaracao, instante=instante, **extras)
        lote = adaptada["lote_revisao"]
        if lote is None:
            return _resultado("PENDENTE", adaptada["codigo"], **campos)
        if importar is None:
            return _resultado("PENDENTE", "importacao_persistente_pendente", **campos)
        resultado = _resultado("FALHA", "importacao_nao_confirmada", **campos)
        try:
            importacao = importar(lote, resultado)
        except Exception:
            return resultado
        return _resultado("IMPORTADA_PARA_REVISAO", "lote_encaminhado", revisao=importacao, **campos)

    def pendencias(self):
        """Cópia dos casos que exigem avaliação de identidade, sem payload bruto."""
        with self._lock:
            return [dict(plataforma=p, fonte_id=f, mensagem_id=m, **deepcopy(r))
                    for (p, f, m), (_, r) in self._eventos.items() if r["estado"] == "PENDENTE"]

    def fichas(self):
        with self._lock:
            return self._fila.listar()

"""Fila de revisão em memória. Sem rede, configuração, banco ou publicação.

Recebe as ofertas normalizadas já produzidas pelo coletor. Decisões não são
evidências comerciais nem aprovações para os publicadores operacionais.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re

from links_afiliado import montar_pagina_produto, normalizar_url
from ofertas_catalogo import preco_catalogo_valido

CONFERENCIAS = ("anuncio", "preco", "vendedor", "disponibilidade", "reputacao", "variacao")
PENDENTE = "CANDIDATO_PENDENTE_REVISAO"
ESTADOS = {"APROVAR MANUALMENTE": "APROVADO_MANUALMENTE",
           "REJEITAR": "REJEITADO_MANUALMENTE", "AGUARDAR": PENDENTE}


def _texto(valor, limite):
    return ''.join(c for c in valor if c.isprintable())[:limite] if isinstance(valor, str) else ""


def _oferta(entrada):
    if not isinstance(entrada, dict) or not preco_catalogo_valido(entrada.get("preco")) or entrada.get("moeda") != "BRL":
        raise ValueError("candidato_preco_ou_moeda_invalido")
    def id_ml(valor):
        if valor is None: return None
        if not isinstance(valor, str) or not re.fullmatch(r"MLB[0-9]+", valor):
            raise ValueError("candidato_identidade_invalida")
        return valor
    produto, item = id_ml(entrada.get("product_id")), id_ml(entrada.get("item_id"))
    vendedor = entrada.get("vendedor")
    if vendedor is not None and (type(vendedor) is not int or vendedor <= 0):
        raise ValueError("candidato_vendedor_invalido")
    variacao = entrada.get("variacao", {})
    variacao_id = variacao.get("id") if isinstance(variacao, dict) else None
    if variacao_id is not None and (type(variacao_id) is not int or variacao_id <= 0):
        raise ValueError("candidato_variacao_invalida")
    return dict(nome=_texto(entrada.get("nome"), 200), preco=entrada["preco"], moeda="BRL",
        product_id=produto, item_id=item, vendedor=vendedor, variation_id=variacao_id,
        observado_em=_texto(entrada.get("observado_em"), 64),
        # Mesmo link de catálogo do coletor, sem parâmetros fornecidos pelo candidato.
        # A identidade do anúncio continua declarada, nunca comprovada pelo link.
        url=montar_pagina_produto(produto, item) if produto and item else None)


class FilaRevisao:
    """Sessão local descartável; não é a fila de publicação e não grava histórico."""
    def __init__(self):
        self._registros = {}

    def adicionar(self, oferta):
        dados = _oferta(oferta)
        # Uma recaptura idêntica não cria outra ficha nem apaga decisões.
        for id, registro in self._registros.items():
            if registro["oferta"] == dados: return id
        id = len(self._registros) + 1
        self._registros[id] = dict(oferta=dados, estado=PENDENTE, versao=1, decisoes=[], afiliado=None)
        return id

    def adicionar_coleta(self, resultado):
        """Adaptador do resultado existente; não executa o coletor nem verifica dados."""
        if not isinstance(resultado, dict) or not isinstance(resultado.get("ofertas"), list):
            raise ValueError("resultado_coleta_invalido")
        return [self.adicionar(oferta) for oferta in resultado["ofertas"]]

    def _registro(self, id):
        if type(id) is not int or id not in self._registros:
            raise ValueError("candidato_inexistente")
        return self._registros[id]

    def ficha(self, id):
        registro = self._registro(id)
        contexto = hashlib.sha256(json.dumps([id, registro["versao"], registro["oferta"], registro["afiliado"]],
            sort_keys=True, ensure_ascii=True, allow_nan=False).encode()).hexdigest()
        return deepcopy(dict(id=id, contexto=contexto, **registro,
            nao_verificado=[*CONFERENCIAS, "historico", "atribuicao_afiliado"],
            grau_verificacao="OBSERVADO", comercial_verificado=False, publicacao_autorizada=False,
            aviso="Preço observado. Sem comprovação de desconto, economia ou menor preço. "
                  "Conferência humana não é garantia contra golpes. Nenhum envio é permitido."))

    def atualizar(self, id, oferta):
        registro, dados = self._registro(id), _oferta(oferta)
        if dados != registro["oferta"]:
            registro.update(oferta=dados, estado=PENDENTE, versao=registro["versao"] + 1, afiliado=None)
        return self.ficha(id)

    def anexar_link_declarado(self, id, link_curto, *, contexto, **conferencia_manual):
        """Reaproveita homologação pura; não gera links nem importa o gerador operacional."""
        from homologar_afiliado import avaliar_link_manual
        registro = self._registro(id)
        if contexto != self.ficha(id)["contexto"]:
            raise ValueError("contexto_da_revisao_alterado")
        oferta = registro["oferta"]
        avaliacao = avaliar_link_manual(oferta["product_id"], oferta["item_id"], link_curto,
                                        **conferencia_manual)
        if avaliacao["estado"] == "REJEITADA":
            raise ValueError("link_declarado_incompativel")
        # Não guardar URLs longas nem JSON do gerador como prova independente.
        afiliado = dict(link_curto=normalizar_url(link_curto), origem="DECLARACAO_HUMANA",
            estado=avaliacao["estado"], motivos=[m["codigo"] for m in avaliacao["motivos"]],
            comissao_comprovada=False, anuncio_especifico_comprovado=False, publicacao_autorizada=False)
        if afiliado != registro["afiliado"]:
            registro.update(afiliado=afiliado, estado=PENDENTE, versao=registro["versao"] + 1)
        return self.ficha(id)

    def decidir(self, id, acao, *, contexto, confirmacao, conferencias=None, observacoes=""):
        registro = self._registro(id)
        if not isinstance(acao, str) or acao not in ESTADOS:
            raise ValueError("decisao_individual_invalida")
        ficha = self.ficha(id)
        if contexto != ficha["contexto"] or confirmacao != f"{acao} {id}":
            raise ValueError("confirmacao_individual_ou_contexto_invalido")
        declaracoes = conferencias if isinstance(conferencias, dict) else {}
        if (set(declaracoes) - set(CONFERENCIAS)
                or any(type(v) is not bool for v in declaracoes.values())):
            raise ValueError("declaracao_invalida")
        if acao == "APROVAR MANUALMENTE" and (any(declaracoes.get(k) is not True for k in CONFERENCIAS)
                or any(ficha["oferta"][k] is None for k in ("item_id", "product_id", "vendedor"))):
            raise ValueError("conferencia_individual_incompleta")
        registro["decisoes"].append(dict(acao=acao, contexto=contexto, origem="DECLARACAO_HUMANA",
            conferencias=deepcopy(declaracoes), observacoes=_texto(observacoes, 1000),
            decidido_em=datetime.now(timezone.utc).isoformat()))
        registro["estado"] = ESTADOS[acao]
        # Cada decisão consome a revisão exibida: uma ficha antiga não pode ser reutilizada.
        registro["versao"] += 1
        return self.ficha(id)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ensaio", action="store_true", help="Uma ficha fictícia; sem coleta, gravação ou envio")
    if not parser.parse_args(argv).ensaio: return 0
    fila = FilaRevisao()
    id = fila.adicionar(dict(nome="Fone EXCLUSIVAMENTE FICTÍCIO", preco=100, moeda="BRL",
        product_id="MLB100", item_id="MLB500", vendedor=100))
    ficha = fila.ficha(id)
    print("ENSAIO SINTÉTICO — sessão em memória, descartada ao sair. Não informe segredos.")
    print(json.dumps(ficha, ensure_ascii=False, indent=2))
    try:
        acao = input("Decisão (APROVAR MANUALMENTE / REJEITAR / AGUARDAR): ")
        conferencias = {}
        if acao == "APROVAR MANUALMENTE":
            for campo in CONFERENCIAS:
                conferencias[campo] = input(f"Conferiu {campo} neste candidato fictício? Digite SIM: ") == "SIM"
        observacoes = input("Observações públicas, sem credenciais: ")
        confirmacao = input(f"Confirme individualmente digitando {acao} {id}: ")
        resultado = fila.decidir(id, acao, contexto=ficha["contexto"], confirmacao=confirmacao,
            conferencias=conferencias, observacoes=observacoes)
        # Não ecoar texto livre do usuário em relatórios.
        print(json.dumps(dict(estado=resultado["estado"], publicacao_autorizada=False,
                              comercial_verificado=False), ensure_ascii=False))
    except (EOFError, KeyboardInterrupt):
        print("Ensaio interrompido; nenhum envio ou gravação.")
        return 2
    except ValueError:
        print("Decisão não registrada: confira a decisão, as conferências e a confirmação individual.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

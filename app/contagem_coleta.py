"""Contabilidade por entrada do lote, sem identificadores comerciais."""

MOTIVOS = {
    "produtos": ("identidade_invalida", "repetido_ou_recente", "termo_incompativel",
                 "identidade_divergente", "detalhes_ausentes"),
    "ofertas": ("formato_invalido", "identidade_invalida", "identidade_divergente",
                "moeda_incompativel", "preco_invalido", "preco_original_invalido"),
}


def iniciar_contagem():
    return {tipo: dict(recebidos=0, selecionados=0, fora_da_amostra=0,
                       motivos={motivo: 0 for motivo in motivos})
            for tipo, motivos in MOTIVOS.items()}


def resumir_contagem(contagem):
    resumo = {}
    for tipo, lote in contagem.items():
        descartados = sum(lote["motivos"].values())
        examinados = lote["selecionados"] + descartados
        resumo[tipo] = dict(lote, descartados=descartados, examinados=examinados,
            sem_decisao=lote["recebidos"] - examinados - lote["fora_da_amostra"])
    return resumo


def validar_contagem(resumo):
    if type(resumo) is not dict or resumo.keys() != MOTIVOS.keys():
        return False
    for tipo, motivos in MOTIVOS.items():
        lote = resumo[tipo]
        campos = {"recebidos", "examinados", "selecionados", "descartados", "fora_da_amostra", "sem_decisao"}
        if type(lote) is not dict or lote.keys() != campos | {"motivos"}:
            return False
        por_motivo = lote["motivos"]
        if type(por_motivo) is not dict or por_motivo.keys() != set(motivos):
            return False
        if any(type(n) is not int or n < 0 for n in [*(lote[k] for k in campos), *por_motivo.values()]):
            return False
        if (lote["descartados"] != sum(por_motivo.values())
                or lote["examinados"] != lote["selecionados"] + lote["descartados"]
                or lote["recebidos"] != lote["examinados"] + lote["fora_da_amostra"] + lote["sem_decisao"]):
            return False
    return True

"""Contrato em memória entre o perfil HTTP e seu supervisor."""

VERSAO = 1
MAX_TENTATIVAS = 12
MAX_DURACAO_MS = 2**31 - 1
FAMILIAS = frozenset({
    "consulta_anuncio", "consulta_vendedor", "busca_especifica", "consulta_tendencias",
    "descoberta_categoria", "consulta_categoria", "consulta_mais_vendidos",
    "consulta_ofertas", "consulta_produto",
})
_SEM_STATUS = frozenset({"TIMEOUT_SEM_STATUS", "FALHA_CONEXAO", "FALHA_APOS_ENVIO"})


def ciclo_valido(valor):
    return type(valor) is int and 1 <= valor <= 2**63 - 1


def telemetria_indisponivel(ciclo_id=None):
    return dict(versao=VERSAO, ciclo_id=ciclo_id, estado="INDISPONIVEL", total_tentativas=None, eventos=[])


def validar_telemetria(envelope, requisicoes, *, ciclo_id=None):
    if (type(envelope) is not dict or set(envelope) != {
            "versao", "ciclo_id", "estado", "total_tentativas", "eventos"}
            or type(envelope["versao"]) is not int or envelope["versao"] != VERSAO
            or type(envelope["ciclo_id"]) is not type(ciclo_id) or envelope["ciclo_id"] != ciclo_id
            or (ciclo_id is not None and not ciclo_valido(ciclo_id))):
        return False
    estado, total, eventos = envelope["estado"], envelope["total_tentativas"], envelope["eventos"]
    if type(eventos) is not list or len(eventos) > MAX_TENTATIVAS:
        return False
    if estado == "INDISPONIVEL":
        return total is None and requisicoes is None and not eventos
    if (estado not in ("COMPLETA", "PARCIAL") or type(total) is not int
            or type(requisicoes) is not int or total != requisicoes or total != len(eventos)):
        return False

    tem_inconclusiva = False
    for sequencia, evento in enumerate(eventos, 1):
        if (type(evento) is not dict or set(evento) != {
                "sequencia", "familia", "metodo", "http_status", "duracao_ms", "resultado"}
                or type(evento["sequencia"]) is not int or evento["sequencia"] != sequencia
                or type(evento["familia"]) is not str or evento["familia"] not in FAMILIAS
                or evento["metodo"] != "GET"):
            return False
        status, duracao, resultado = evento["http_status"], evento["duracao_ms"], evento["resultado"]
        if status is not None and (type(status) is not int or not 100 <= status <= 599):
            return False
        if duracao is not None and (type(duracao) is not int or not 0 <= duracao <= MAX_DURACAO_MS):
            return False
        if type(resultado) is not str:
            return False
        if resultado == "INCONCLUSIVA":
            tem_inconclusiva = True
        elif not (resultado == "CORPO_PROCESSADO" and status == 200
                  or resultado == "HTTP_STATUS" and status is not None and status != 200
                  or resultado == "FALHA_LEITURA" and status is not None
                  or resultado in _SEM_STATUS and status is None):
            return False
    return (estado == "PARCIAL") == tem_inconclusiva

"""DDL da versão 4 do radar, correspondente ao contrato v1 da telemetria."""

CICLO_ATUAL = "ciclo_atual_id INTEGER REFERENCES ciclos_http(id)"

CICLOS = """CREATE TABLE ciclos_http (
 id INTEGER PRIMARY KEY CHECK(id > 0),
 estado TEXT NOT NULL CHECK(estado IN ('COMPLETA','PARCIAL','INDISPONIVEL')),
 total_tentativas INTEGER,
 CHECK((estado='INDISPONIVEL' AND total_tentativas IS NULL) OR
       (estado IN ('COMPLETA','PARCIAL') AND typeof(total_tentativas)='integer'
        AND total_tentativas BETWEEN 0 AND 12)),
 CHECK(estado!='PARCIAL' OR total_tentativas > 0)
)"""

EVENTOS = """CREATE TABLE eventos_http (
 ciclo_id INTEGER NOT NULL REFERENCES ciclos_http(id),
 sequencia INTEGER NOT NULL CHECK(typeof(sequencia)='integer' AND sequencia BETWEEN 1 AND 12),
 familia TEXT NOT NULL CHECK(familia IN ('consulta_anuncio','consulta_vendedor','busca_especifica',
    'consulta_tendencias','descoberta_categoria','consulta_categoria','consulta_mais_vendidos',
    'consulta_ofertas','consulta_produto')),
 metodo TEXT NOT NULL CHECK(metodo='GET'),
 http_status INTEGER CHECK(http_status IS NULL OR
    (typeof(http_status)='integer' AND http_status BETWEEN 100 AND 599)),
 duracao_ms INTEGER CHECK(duracao_ms IS NULL OR
    (typeof(duracao_ms)='integer' AND duracao_ms BETWEEN 0 AND 2147483647)),
 resultado TEXT NOT NULL CHECK(
    resultado='INCONCLUSIVA' OR
    (resultado='CORPO_PROCESSADO' AND http_status IS 200) OR
    (resultado='HTTP_STATUS' AND http_status IS NOT NULL AND http_status!=200) OR
    (resultado='FALHA_LEITURA' AND http_status IS NOT NULL) OR
    (resultado IN ('TIMEOUT_SEM_STATUS','FALHA_CONEXAO','FALHA_APOS_ENVIO') AND http_status IS NULL)),
 PRIMARY KEY(ciclo_id,sequencia)
) WITHOUT ROWID"""

VINCULOS = """CREATE TABLE ciclos_observacoes (
 ciclo_id INTEGER NOT NULL REFERENCES ciclos_http(id),
 observacao_id TEXT NOT NULL REFERENCES observacoes_preco(observacao_id),
 PRIMARY KEY(ciclo_id,observacao_id)
) WITHOUT ROWID"""

TABELAS = (("ciclos_http", CICLOS), ("eventos_http", EVENTOS), ("ciclos_observacoes", VINCULOS))


def gravar_telemetria(con, ciclo_id, envelope):
    """Parte da transação do pai. Só a intenção ainda aberta recebe eventos."""
    from telemetria_http import ciclo_valido, validar_telemetria
    if (not con.in_transaction or not ciclo_valido(ciclo_id) or not isinstance(envelope, dict)
            or not validar_telemetria(envelope, envelope.get("total_tentativas"), ciclo_id=ciclo_id)):
        raise ValueError("reserva_v4_incompativel")
    alterada = con.execute("""UPDATE ciclos_http SET estado=?,total_tentativas=?
        WHERE id=? AND estado='INDISPONIVEL' AND total_tentativas IS NULL
          AND id=(SELECT ciclo_atual_id FROM agenda WHERE id=1 AND fase='EM_COLETA'
                  AND bloqueio='' AND pendente IS NULL)""",
        (envelope["estado"], envelope["total_tentativas"], ciclo_id))
    if alterada.rowcount != 1:
        raise ValueError("reserva_v4_incompativel")
    for evento in envelope["eventos"]:
        con.execute("""INSERT INTO eventos_http(ciclo_id,sequencia,familia,metodo,http_status,duracao_ms,resultado)
            VALUES(?,?,?,?,?,?,?)""", (ciclo_id, evento["sequencia"], evento["familia"], evento["metodo"],
                                       evento["http_status"], evento["duracao_ms"], evento["resultado"]))


def validar_integridade(con):
    if con.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        raise ValueError("integridade_radar_invalida")
    if con.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("referencia_radar_invalida")


def validar_totais(con):
    # A igualdade entre linhas é verificada no snapshot da transação.
    conflito = con.execute("""SELECT 1 FROM ciclos_http c
        LEFT JOIN eventos_http e ON e.ciclo_id=c.id GROUP BY c.id
        HAVING count(e.sequencia)!=coalesce(c.total_tentativas,0)
            OR coalesce(max(e.sequencia),0)!=count(e.sequencia)
            OR (c.estado='PARCIAL')!=(count(CASE WHEN e.resultado='INCONCLUSIVA' THEN 1 END)>0)
        LIMIT 1""").fetchone()
    if conflito:
        raise ValueError("telemetria_persistida_incoerente")

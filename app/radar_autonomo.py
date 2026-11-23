"""Agenda e histórico dedicado. Import puro; execução desabilitada por padrão."""
from contextlib import contextmanager, closing, nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import time

import esquema_radar_v4
from contagem_coleta import validar_contagem
from telemetria_http import telemetria_indisponivel, validar_telemetria
from modalidades_radar import AREAS
from persistencia_observacoes import _HistoricoIsolado, _CAMPOS_OFERTA, _CAMPOS, _identidade
from persistencia_revisao import _arquivo_regular, _sem_coleta_ativa, carregar_json_publico
from ofertas_catalogo import _instante, preco_catalogo_valido

_APP = 0x42505241
_MARCA = b"BOT_RADAR_OBSERVADO_V1\n"
_ESTADO = """CREATE TABLE agenda (id INTEGER PRIMARY KEY CHECK(id=1), configuracao TEXT NOT NULL,
 cursor INTEGER NOT NULL, proxima REAL NOT NULL, fase TEXT NOT NULL,
 bloqueio TEXT NOT NULL, falhas INTEGER NOT NULL, pendente TEXT)"""
_RECENTES = "CREATE TABLE recentes (product_id TEXT PRIMARY KEY, observado REAL NOT NULL)"
_ACOMPANHAMENTOS = """CREATE TABLE acompanhamentos (chave TEXT PRIMARY KEY,
 item_id TEXT NOT NULL, seller_id INTEGER NOT NULL, variation_id INTEGER,
 product_id TEXT NOT NULL, area TEXT, proxima REAL NOT NULL, ultima_tentativa REAL NOT NULL,
 observado_em TEXT NOT NULL)"""
_RECONCILIACOES = """CREATE TABLE reconciliacoes (id INTEGER PRIMARY KEY,
 decidido_em TEXT NOT NULL, fase_anterior TEXT NOT NULL, bloqueio_anterior TEXT NOT NULL,
 decisao TEXT NOT NULL CHECK(decisao = 'CONCLUSAO_E_PERMISSOES_CONFERIDAS'))"""
_INTERVALO_REVISITA = 21600


class TokenNaoConfirmado(RuntimeError):
    pass


class PersistenciaCicloIncerta(RuntimeError):
    def __init__(self, estado_persistido):
        super().__init__("persistencia_local_nao_confirmada")
        self.estado_persistido = estado_persistido


def _bloqueio_do_resultado(resultado):
    if not isinstance(resultado, dict):
        return ""
    motivo, status = resultado.get("motivo"), resultado.get("http_status")
    negativas = ("http_401", "http_403", "http_429")
    if type(status) is int and 400 <= status < 500:
        return f"http_{status}" if status in (401, 403, 429) else "acesso_negado"
    if motivo in negativas:
        return motivo if status is None else "acesso_negado"
    if motivo == "worker_encerramento_nao_confirmado":
        return "worker_nao_encerrado"
    if motivo in ("worker_nao_confirmou_resultado", "worker_comunicacao_falhou"):
        return "worker_inconclusivo"
    if motivo in ("timeout", "falha_conexao", "prazo_global_excedido", "interrompida_pelo_operador"):
        return "interrupcao_incerta"
    return ""


def _validar_resultado_coleta(resultado, revisita):
    if (not isinstance(resultado, dict) or resultado.get("publicacao") is not False
            or resultado.get("modalidade") != "automatico" or resultado.get("perfil") != "homologacao_coleta"
            or not isinstance(resultado.get("ofertas"), list) or len(resultado["ofertas"]) > 3):
        raise ValueError("resultado_radar_invalido")
    if revisita is not None and any(_identidade(o) != _identidade({**revisita, "moeda":"BRL"})
            for o in resultado["ofertas"]):
        raise ValueError("revisita_identidade_divergente")


def _relatar_contagem(decisao, resultado):
    if isinstance(resultado, dict) and validar_contagem(resultado.get("contagem_coleta")):
        decisao["contagem_coleta"] = resultado["contagem_coleta"]
    return decisao


def validar_categorias(categorias):
    if (not isinstance(categorias, dict) or set(categorias) != set(AREAS)
            or any(not isinstance(v, str) or not re.fullmatch(r"MLB[0-9]{1,29}", v) for v in categorias.values())
            or len(set(categorias.values())) != 8):
        raise ValueError("configure_os_oito_ids_oficiais")
    return {a: categorias[a] for a in AREAS}


def _validar_metadados_persistidos(con):
    """Validação pura do conteúdo, depois de reconhecer o esquema da conexão.

    Não grava, não exige frescor de capturas antigas e não abre a fila persistente.
    Os envelopes históricos reconhecidos são ofertas, com ordem_revisao opcional.
    """
    linha = con.execute("SELECT configuracao,pendente,fase FROM agenda WHERE id=1").fetchone()
    if linha is None: raise ValueError("estado_radar_invalido")
    try:
        config = validar_categorias(carregar_json_publico(linha[0]))
    except (ValueError,TypeError):
        raise ValueError("configuracao_persistida_radar_invalida") from None
    if linha[1] is None:
        if linha[2] == "PENDENTE_IMPORTACAO": raise ValueError("pacote_pendente_radar_ausente")
        return config
    try:
        from revisao_manual import FilaRevisao
        pacote = carregar_json_publico(linha[1])
        if set(pacote) not in ({"ofertas"},{"ofertas","ordem_revisao"}): raise ValueError()
        if not isinstance(pacote["ofertas"],list) or len(pacote["ofertas"]) > 3: raise ValueError()
        for oferta in pacote["ofertas"]:
            _identidade(oferta)
            if (not set(oferta).issubset(_CAMPOS_OFERTA)
                    or not preco_catalogo_valido(oferta.get("preco")) or _instante(oferta.get("observado_em")) is None
                    or not isinstance(oferta.get("variacao"),dict) or "id" not in oferta["variacao"]):
                raise ValueError()
        # Modelo em memória: reutiliza regras de ordem, conflitos e normalização
        # da revisão. Não instala fonte de evidências ou aprovação comercial.
        FilaRevisao().adicionar_coleta(pacote)
    except (ValueError,TypeError,KeyError,OverflowError):
        raise ValueError("pacote_pendente_radar_invalido") from None
    return config


def _json(objeto):
    texto = json.dumps(objeto, ensure_ascii=True, allow_nan=False)
    carregar_json_publico(texto)
    return texto


def _objetos_esperados(versao):
    agenda = _ESTADO
    if versao == 4:
        agenda = _ESTADO[:-1] + ", " + esquema_radar_v4.CICLO_ATUAL + ")"
    objetos = [("agenda", "table", agenda),
        ("observacoes_preco", "table", _HistoricoIsolado.SQL.strip().replace("IF NOT EXISTS ", "")),
        ("recentes", "table", _RECENTES)]
    if versao >= 2: objetos.append(("acompanhamentos", "table", _ACOMPANHAMENTOS))
    if versao >= 3: objetos.append(("reconciliacoes", "table", _RECONCILIACOES))
    if versao == 4: objetos.extend((nome, "table", sql) for nome, sql in esquema_radar_v4.TABELAS)
    return sorted(objetos)


def _chave_acompanhamento(oferta):
    item, produto, vendedor, variacao, moeda = _identidade(oferta)
    return hashlib.sha256(_json(dict(item_id=item,vendedor=vendedor,variation_id=variacao)).encode()).hexdigest()


@contextmanager
def _exclusivo(raiz):
    caminho = raiz / "agenda.lock"
    _arquivo_regular(caminho, ausente=True)
    fd = os.open(caminho, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "r+b") as arq:
        _arquivo_regular(caminho)
        info = caminho.stat()
        if (info.st_dev, info.st_ino) != (os.fstat(arq.fileno()).st_dev, os.fstat(arq.fileno()).st_ino):
            raise ValueError("lock_radar_substituido")
        if info.st_size == 0: arq.write(b"0"); arq.flush()
        arq.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(arq.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(arq, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("radar_ja_em_execucao") from None
        try: yield
        finally:
            arq.seek(0)
            if os.name == "nt": msvcrt.locking(arq.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(arq, fcntl.LOCK_UN)


class HistoricoRadar(_HistoricoIsolado):
    """Reutiliza snapshots; este armazenamento aceita exclusivamente OBSERVADO."""
    def __init__(self, con, raiz):
        self._conexao, self.raiz = con, raiz
        self._versao = 3  # Fixada ao abrir. Um handle antigo recusa um banco que mudou de versão.
        info = (raiz / "radar.sqlite3").stat()
        self._identidade = (info.st_dev, info.st_ino)

    def registrar(self, oferta, *, evidencias=None, agora=None):
        if self._versao == 4: raise ValueError("reserva_v4_obrigatoria")
        if evidencias is not None: raise ValueError("radar_nao_promove_evidencia_comercial")
        from ofertas_catalogo import criar_observacao_preco
        registro=criar_observacao_preco(oferta,agora=agora)
        with self._conexao:
            self._conexao.execute("BEGIN IMMEDIATE")
            self._validar()
            inserida = self._registrar_registro(registro)
            self._acompanhar(oferta, _instante(registro["observado_em"]).timestamp())
            return inserida

    def _registrar_registro(self, registro):
        self._validar()
        if (registro["grau_verificacao"] != "OBSERVADO" or registro["verificado"] is not False
                or registro["variacao_verificada"] is not False):
            raise ValueError("radar_nao_promove_evidencia_comercial")
        return super()._registrar_registro(registro)

    def preparar_pacote_comercial(self, *a, **k):
        raise ValueError("radar_nao_promove_evidencia_comercial")

    def construir_evidencia(self, *a, **k):
        raise ValueError("radar_nao_promove_evidencia_comercial")

    def reservar_categoria(self, *a, **k):
        # O cursor experimental criaria outra tabela. Na base permanente, só
        # a agenda autenticada pelo opt-in pode reservar um ciclo.
        raise ValueError("use_executar_se_devido_na_base_permanente")

    def _consultar(self, oferta, grau, *, janela=None):
        self._validar()
        return super()._consultar(oferta, grau, janela=janela)

    def status(self):
        self._validar()
        r = self._conexao.execute("SELECT cursor,proxima,fase,bloqueio,falhas FROM agenda WHERE id=1").fetchone()
        if (r is None or type(r[0]) is not int or not 0 <= r[0] < 8 or type(r[1]) not in (float,int)
                or not 0 <= r[1] < 10**12 or r[2] not in {"PRONTO", "EM_COLETA", "PENDENTE_IMPORTACAO"}
                or r[3] not in {"", "acesso_negado", "http_401", "http_403", "http_429", "oauth_nao_confirmado", "worker_nao_encerrado", "worker_inconclusivo", "interrupcao_incerta"}
                or type(r[4]) is not int or not 0 <= r[4] <= 100):
            raise ValueError("estado_radar_invalido")
        requer = bool(r[3]) or r[2] == "EM_COLETA"
        ultima = self._conexao.execute("SELECT COALESCE(MAX(id),0) FROM reconciliacoes").fetchone()[0]
        contexto = hashlib.sha256(_json(dict(cursor=r[0],proxima=r[1],fase=r[2],bloqueio=r[3],
            falhas=r[4],ultima_reconciliacao=ultima)).encode()).hexdigest() if requer else None
        estado = dict(cursor=r[0], proxima=r[1], fase=r[2], bloqueio=r[3], falhas=r[4],
            http_status={"http_401":401,"http_403":403,"http_429":429}.get(r[3]),
            intencao_pendente=r[2] == "EM_COLETA", requer_reconciliacao=requer, contexto_reconciliacao=contexto)
        if self._versao == 4:
            ciclo, pendente = self._conexao.execute(
                "SELECT ciclo_atual_id,pendente IS NOT NULL FROM agenda WHERE id=1").fetchone()
            estado.update(ciclo_atual_id=ciclo, pacote_pendente=bool(pendente))
        return estado

    def _validar(self):
        _sem_coleta_ativa()
        _arquivo_regular(self.raiz / "radar.sqlite3")
        _arquivo_regular(self.raiz / ".radar-v1")
        info = (self.raiz / "radar.sqlite3").stat()
        if (info.st_dev,info.st_ino) != self._identidade: raise ValueError("arquivo_radar_substituido")
        if (self.raiz / ".radar-v1").stat().st_size != len(_MARCA) or (self.raiz / ".radar-v1").read_bytes() != _MARCA:
            raise ValueError("marca_radar_invalida")
        for sufixo in ("-wal", "-shm", "-journal"):
            _arquivo_regular(self.raiz / ("radar.sqlite3"+sufixo), ausente=True)
        con = self._conexao
        if (con.execute("PRAGMA application_id").fetchone()[0], con.execute("PRAGMA user_version").fetchone()[0]) != (_APP,self._versao):
            raise ValueError("banco_nao_e_historico_radar")
        objetos = con.execute("SELECT name,type,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name").fetchall()
        if objetos != _objetos_esperados(self._versao):
            raise ValueError("esquema_radar_incompativel")

    @contextmanager
    def _snapshot_leitura(self):
        # Não encerrar trabalho de um chamador que já tem transação. Sem uma
        # transação, SELECTs separados observariam commits diferentes em WAL.
        propria = not self._conexao.in_transaction
        if propria: self._conexao.execute("BEGIN DEFERRED")
        try:
            yield
        finally:
            if propria: self._conexao.rollback()  # Só leitura; nunca commit.

    def comparar_observado(self, oferta):
        return self.diagnosticar_observado(oferta)["comparacao"]

    def ultima_observacao(self, oferta):
        """Última captura da identidade exata; nunca modifica a revisão aprovada.

        Se a associação ao catálogo mudou, a comparação posterior usa o novo
        Product ID, sem juntar as duas séries comerciais.
        """
        self._validar()
        item, produto, vendedor, variacao, moeda = _identidade(oferta)
        linha = self._conexao.execute(
            f"SELECT {', '.join(_CAMPOS)} FROM observacoes_preco "
            "WHERE item_id=? AND seller_id=? AND variation_id IS ? AND currency_id=? "
            "AND grau_verificacao='OBSERVADO' ORDER BY observado_em DESC,observacao_id DESC LIMIT 1",
            (item, vendedor, variacao, moeda)).fetchone()
        return dict(zip(_CAMPOS, linha)) if linha else None

    def diagnosticar_observado(self, oferta):
        """Agregados limitados na memória; contagem total e janela anterior explícitas."""
        with self._snapshot_leitura():
            return self._diagnosticar_no_snapshot(oferta)

    def _diagnosticar_no_snapshot(self, oferta):
        self._validar()
        atual = _instante(oferta.get("observado_em"))
        if atual is None: raise ValueError("momento_observacao_invalido")
        identidade = _identidade(oferta)
        sql = ("SELECT COUNT(*),MIN(observado_em),MAX(observado_em),"
            "COUNT(DISTINCT substr(observado_em,1,10)),MIN(price) FROM observacoes_preco "
            "WHERE item_id=? AND product_id=? AND seller_id=? AND variation_id IS ? "
            "AND currency_id=? AND grau_verificacao='OBSERVADO'")
        total = self._conexao.execute(sql, identidade).fetchone()
        anteriores = self._conexao.execute(sql+" AND observado_em>=? AND observado_em<?",
            (*identidade, (atual-timedelta(days=30)).isoformat(), atual.isoformat())).fetchone()
        def intervalo(r):
            return (_instante(r[2])-_instante(r[1])).total_seconds()/3600 if r[0] else 0
        amplitude = intervalo(anteriores)
        motivo = ("sem_observacoes_persistidas" if not total[0] else
            "excesso_observacoes_na_janela" if anteriores[0] > 1000 else
            "menos_de_duas_observacoes_anteriores" if anteriores[0] < 2 else
            "dias_anteriores_insuficientes" if anteriores[3] < 2 else
            "intervalo_anterior_menor_24h" if amplitude < 24 else None)
        suficiente = motivo is None
        menor = anteriores[4] if suficiente else None
        comparacao = dict(historico_observado_suficiente=suficiente, menor_preco_observado=menor,
            queda_observada=menor is not None and oferta["preco"] < menor,
            desconto_comercial_comprovado=False)
        return dict(comparacao=comparacao, diagnostico=dict(
            quantidade_observacoes=total[0], primeira_observacao=total[1], ultima_observacao=total[2],
            dias_distintos=total[3], menor_preco_observado=total[4],
            preco_atual_observado=oferta["preco"] if total[0] else None,
            intervalo_observacoes_horas=intervalo(total),
            quantidade_anteriores_comparaveis=anteriores[0], dias_anteriores_distintos=anteriores[3],
            primeira_anterior=anteriores[1], ultima_anterior=anteriores[2],
            intervalo_anteriores_horas=amplitude, menor_preco_anterior=anteriores[4],
            motivo_insuficiencia=motivo))

    def _acompanhar(self, oferta, agora, *, area=None):
        if area is not None and area not in AREAS: raise ValueError("area_acompanhamento_invalida")
        item, produto, vendedor, variacao, moeda = _identidade(oferta)
        self._conexao.execute("INSERT INTO acompanhamentos VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(chave) DO UPDATE SET product_id=excluded.product_id,"
            "area=COALESCE(acompanhamentos.area,excluded.area),proxima=excluded.proxima,"
            "observado_em=excluded.observado_em WHERE excluded.observado_em>acompanhamentos.observado_em",
            (_chave_acompanhamento(oferta), item, vendedor, variacao, produto, area,
             agora+_INTERVALO_REVISITA, 0, _instante(oferta["observado_em"]).isoformat()))

    def _selecionar_revisita(self, area, agora):
        """Uma identidade vencida por ciclo; as demais aguardam, sem GET duplicado."""
        linhas = self._conexao.execute("SELECT item_id,seller_id,variation_id,product_id,proxima,ultima_tentativa "
            "FROM acompanhamentos WHERE proxima<=? AND (area=? OR area IS NULL) "
            "ORDER BY proxima,ultima_tentativa,chave LIMIT 32", (agora, area)).fetchall()
        candidatas = []
        for item, vendedor, variacao, produto, proxima, tentativa in linhas:
            oferta = dict(item_id=item, vendedor=vendedor, variacao=dict(id=variacao), product_id=produto, moeda="BRL")
            ultima = self.ultima_observacao(oferta)
            if ultima is None: raise ValueError("acompanhamento_sem_observacao")
            oferta.update(preco=ultima["price"], observado_em=ultima["observado_em"], product_id=ultima["product_id"])
            suficiente = self.comparar_observado(oferta)["historico_observado_suficiente"]
            candidatas.append((suficiente, proxima, tentativa, oferta))
        if not candidatas: return None
        alvo = min(candidatas, key=lambda c:c[:3])[3]
        return {k:alvo[k] for k in ("item_id", "product_id", "vendedor", "variacao")}

    def _salvar_pendente(self, resultado, agora, *, area=None, ciclo_id=None):
        from ofertas_catalogo import criar_observacao_preco
        if self._versao == 4 and (ciclo_id is None or not self._conexao.in_transaction):
            raise ValueError("reserva_v4_obrigatoria")
        ofertas = [{k: o[k] for k in _CAMPOS_OFERTA if k in o} for o in resultado["ofertas"]]
        # Projeção só pública; nenhuma mensagem livre de erro, header ou token.
        pacote = dict(ofertas=ofertas)
        ordem = resultado.get("ordem_revisao", list(range(len(ofertas))))
        if sorted(ordem) != list(range(len(ofertas))) or any(type(i) is not int for i in ordem):
            raise ValueError("ordem_radar_invalida")
        classificacoes = []
        produtos = set()
        for indice in ordem:
            o = ofertas[indice]
            # Preservar a preferência de vendedor recebida do perfil protegido
            # antes de diversificar produtos e ordenar quedas observadas.
            if o["product_id"] in produtos: continue
            produtos.add(o["product_id"])
            comparacao = self.comparar_observado(o)
            nominal = gift_card_nominal(o)
            classificacoes.append((indice, comparacao["queda_observada"], nominal))
        classificacoes.sort(key=lambda r: (not r[2], r[1]), reverse=True)
        # Diversificação por produto no lote; todos os preços ainda são guardados.
        vistos, selecionadas = set(), []
        for i, queda, nominal in classificacoes:
            if ofertas[i]["product_id"] in vistos: continue
            vistos.add(ofertas[i]["product_id"])
            selecionadas.append(ofertas[i])
        pacote["ofertas"] = selecionadas
        texto = _json(pacote)
        with (self._conexao if ciclo_id is None else nullcontext()):
            if ciclo_id is None:
                self._conexao.execute("BEGIN IMMEDIATE")
            if self._conexao.execute("SELECT pendente FROM agenda WHERE id=1").fetchone()[0] is not None:
                raise ValueError("importacao_pendente_nao_pode_ser_sobrescrita")
            for oferta in ofertas:
                registro = criar_observacao_preco(oferta)
                self._registrar_registro(registro)
                if ciclo_id is not None:
                    self._conexao.execute("INSERT INTO ciclos_observacoes VALUES(?,?) "
                        "ON CONFLICT(ciclo_id,observacao_id) DO NOTHING", (ciclo_id, registro["observacao_id"]))
                self._conexao.execute("INSERT INTO recentes VALUES(?,?) ON CONFLICT(product_id) DO UPDATE SET observado=excluded.observado",
                    (oferta["product_id"], agora))
                self._acompanhar(oferta, agora, area=area)
            self._conexao.execute("UPDATE agenda SET fase='PENDENTE_IMPORTACAO',pendente=?,falhas=0 WHERE id=1", (texto,))

    def _importar_pendente(self, fila):
        if self.status()["intencao_pendente"]:
            raise ValueError("intencao_nao_reconciliada")
        linha = self._conexao.execute("SELECT pendente FROM agenda WHERE id=1").fetchone()
        pacote = carregar_json_publico(linha[0])
        importacao = fila.adicionar_coleta(pacote, com_contagem=True)
        with self._transacao_agenda():
            self._validar()
            liberar = ",ciclo_atual_id=CASE WHEN bloqueio='' THEN NULL ELSE ciclo_atual_id END" if self._versao == 4 else ""
            cursor = self._conexao.execute("UPDATE agenda SET fase='PRONTO',pendente=NULL" + liberar +
                " WHERE id=1 AND pendente=?", (linha[0],))
            if cursor.rowcount != 1: raise ValueError("importacao_pendente_alterada")
        return importacao["fichas"]

    def _bloquear_execucao(self, codigo):
        """O bloqueio explicativo é adicional à intenção EM_COLETA já confirmada.

        Se este UPDATE/commit falhar, não tentar limpar a fase: a intenção
        anterior basta para impedir outra chamada, inclusive em outro processo.
        """
        try:
            with self._conexao:
                self._conexao.execute("BEGIN IMMEDIATE")
                self._validar()
                cursor = self._conexao.execute("UPDATE agenda SET bloqueio=? WHERE id=1", (codigo,))
                if cursor.rowcount != 1: raise ValueError("estado_radar_invalido")
        except sqlite3.Error:
            return dict(estado="BLOQUEADO", codigo=codigo,
                persistencia_bloqueio_confirmada=False, publicacao_autorizada=False)
        return dict(estado="BLOQUEADO", codigo=codigo,
            persistencia_bloqueio_confirmada=True, publicacao_autorizada=False)

    @contextmanager
    def _transacao_agenda(self):
        try:
            with self._conexao:
                self._conexao.execute("BEGIN IMMEDIATE")
                yield
        except (sqlite3.Error, KeyboardInterrupt):
            if self._versao != 4:
                raise
            # A conexão que falhou não atesta o resultado de seu próprio commit.
            # Uma leitura independente, sob o lock do supervisor, nunca autoriza retry.
            estado = None
            try:
                uri = (self.raiz / "radar.sqlite3").as_uri() + "?mode=ro"
                with closing(sqlite3.connect(uri, uri=True)) as leitura:
                    leitura.execute("PRAGMA query_only=ON")
                    leitura.execute("BEGIN")
                    consulta = HistoricoRadar(leitura, self.raiz)
                    consulta._versao = 4
                    if consulta._identidade != self._identidade:
                        raise ValueError("arquivo_radar_substituido")
                    agenda = consulta.status()
                    esquema_radar_v4.validar_totais(leitura)
                    estado = dict(fase=agenda["fase"], bloqueio=agenda["bloqueio"],
                                  pacote_pendente=agenda["pacote_pendente"], ciclo_id=agenda["ciclo_atual_id"])
                    ultimo = leitura.execute("SELECT id,estado,total_tentativas FROM ciclos_http ORDER BY id DESC LIMIT 1").fetchone()
                    estado["ultimo_ciclo"] = dict(zip(("id","estado","total_tentativas"), ultimo)) if ultimo else None
            except (OSError, ValueError, sqlite3.Error):
                estado = None
            raise PersistenciaCicloIncerta(estado) from None

    def _finalizar_ciclo_v4(self, ciclo_id, resultado, *, area, instante, intervalo, falhas, revisita,
                            erro_coletor=None):
        telemetria = telemetria_indisponivel(ciclo_id)
        bloqueio = _bloqueio_do_resultado(resultado)
        ofertas = []
        sucesso = transitoria = False
        if isinstance(erro_coletor, TokenNaoConfirmado):
            # O provedor falhou antes de o supervisor criar o worker.
            telemetria.update(estado="COMPLETA", total_tentativas=0)
            bloqueio = "oauth_nao_confirmado"
        elif not isinstance(resultado, dict):
            bloqueio = "interrupcao_incerta"
        else:
            envelope = resultado.get("telemetria")
            status = resultado.get("http_status")
            if ("requisicoes" in resultado and "http_status" in resultado
                    and (status is None or type(status) is int)
                    and validar_telemetria(envelope, resultado["requisicoes"], ciclo_id=ciclo_id)):
                eventos = envelope["eventos"]
                if status == (eventos[-1]["http_status"] if eventos else None):
                    telemetria = envelope
            try:
                _validar_resultado_coleta(resultado, revisita)
                if telemetria["estado"] != "INDISPONIVEL" and telemetria["eventos"]:
                    ofertas = resultado["ofertas"]
            except (KeyError, ValueError, TypeError):
                bloqueio = bloqueio or "worker_inconclusivo"
            if telemetria["estado"] != "COMPLETA":
                bloqueio = bloqueio or "worker_inconclusivo"
            sucesso = (resultado.get("sucesso") is True and all(
                e["resultado"] == "CORPO_PROCESSADO" for e in telemetria["eventos"]))
            if resultado.get("ofertas") and not ofertas:
                bloqueio = bloqueio or "worker_inconclusivo"
            transitoria = type(status) is int and 500 <= status < 600
            parcial = status == 200 and resultado.get("motivo") in ("limite_produtos_atingido", "orcamento_http_excedido")
            if not (sucesso or transitoria or parcial):
                bloqueio = bloqueio or "worker_inconclusivo"
        with self._transacao_agenda():
            self._validar()
            esquema_radar_v4.gravar_telemetria(self._conexao, ciclo_id, telemetria)
            if bloqueio:
                self._conexao.execute("UPDATE agenda SET bloqueio=? WHERE id=1", (bloqueio,))
            if ofertas:
                self._salvar_pendente(resultado, instante, area=area, ciclo_id=ciclo_id)
                _validar_metadados_persistidos(self._conexao)
            elif not bloqueio:
                self._conexao.execute("UPDATE agenda SET fase='PRONTO',ciclo_atual_id=NULL,falhas=0 WHERE id=1")
            if transitoria and not bloqueio:
                proxima = instante + min(21600, intervalo * 2**min(falhas+1, 6))
                self._conexao.execute("UPDATE agenda SET falhas=?,proxima=? WHERE id=1", (min(falhas+1, 100), proxima))
        if bloqueio:
            return dict(estado="BLOQUEADO", codigo=bloqueio, persistencia_bloqueio_confirmada=True, publicacao_autorizada=False)
        if transitoria and not ofertas:
            return dict(estado="ADIADO", codigo="coleta_ou_persistencia_nao_confirmada", publicacao_autorizada=False)
        return dict(estado="COLETADO" if sucesso and not transitoria else "COLETADO_PARCIAL",
                    area=area, publicacao_autorizada=False)

    def executar_se_devido(self, *, fila, coletar, habilitado=False, intervalo=900, agora=None):
        if habilitado is not True: return dict(estado="DESABILITADO", publicacao_autorizada=False)
        if self._versao == 4 and self._conexao.execute("PRAGMA query_only").fetchone() == (1,):
            raise ValueError("radar_v4_aberto_para_consulta")
        if type(intervalo) is not int or not 300 <= intervalo <= 86400: raise ValueError("intervalo_radar_invalido")
        instante = time.time() if agora is None else agora
        if type(instante) not in (int,float) or not 0 <= instante < 10**12: raise ValueError("relogio_radar_invalido")
        with _exclusivo(self.raiz):
            s = self.status()
            # A intenção não resolvida tem precedência até sobre recuperação
            # local: importar um pacote não comprova a conclusão do worker.
            if s["intencao_pendente"]:
                return dict(estado="BLOQUEADO",codigo=s["bloqueio"] or "interrupcao_incerta",publicacao_autorizada=False)
            # Também recupera checkpoints antigos que ficaram com fase PRONTO
            # após um erro posterior ao commit. O pacote é a fonte durável.
            if self._conexao.execute("SELECT pendente FROM agenda WHERE id=1").fetchone()[0] is not None:
                fichas = self._importar_pendente(fila)
                if s["bloqueio"]:
                    return dict(estado="BLOQUEADO", codigo=s["bloqueio"], fichas_revisao=fichas, publicacao_autorizada=False)
                return dict(estado="IMPORTACAO_RECUPERADA", fichas_revisao=fichas, publicacao_autorizada=False)
            if s["fase"] == "PENDENTE_IMPORTACAO": raise ValueError("importacao_pendente_ausente")
            if s["bloqueio"]: return dict(estado="BLOQUEADO", codigo=s["bloqueio"], publicacao_autorizada=False)
            if s["proxima"] > instante: return dict(estado="AGUARDANDO", proxima=s["proxima"], publicacao_autorizada=False)
            config = carregar_json_publico(self._conexao.execute("SELECT configuracao FROM agenda WHERE id=1").fetchone()[0])
            config = validar_categorias(config)
            area = AREAS[s["cursor"]]
            revisita = self._selecionar_revisita(area, instante)
            recentes = tuple(r[0] for r in self._conexao.execute("SELECT product_id FROM recentes WHERE observado>? ORDER BY observado DESC LIMIT 20", (instante-21600,)))
            ciclo_id = None
            with self._transacao_agenda():
                self._validar()
                if self._versao == 4:
                    ciclo_id = self._conexao.execute(
                        "INSERT INTO ciclos_http(estado) VALUES('INDISPONIVEL')").lastrowid
                    vinculada = self._conexao.execute(
                        "UPDATE agenda SET ciclo_atual_id=? WHERE id=1 AND ciclo_atual_id IS NULL", (ciclo_id,))
                    if vinculada.rowcount != 1:
                        raise ValueError("ciclo_anterior_nao_resolvido")
                cursor = self._conexao.execute("UPDATE agenda SET cursor=?,proxima=?,fase='EM_COLETA' "
                    "WHERE id=1 AND fase='PRONTO' AND bloqueio='' AND pendente IS NULL",
                    ((s["cursor"]+1)%8, instante+intervalo))
                if cursor.rowcount != 1: raise ValueError("intencao_radar_nao_reservada")
                if revisita is not None:
                    self._conexao.execute("UPDATE acompanhamentos SET ultima_tentativa=?,proxima=? WHERE chave=?",
                        (instante, instante+_INTERVALO_REVISITA, _chave_acompanhamento({**revisita,"moeda":"BRL"})))
            # O worker/provedor só pode ser iniciado depois do commit acima.
            # Exceção no commit (inclusive resultado incerto) sai sem chamá-lo.
            conclusao_confirmada = False
            bloqueio = ""
            diagnostico_bloqueio = None
            opcoes = dict(produtos_recentes=recentes)
            if revisita is not None: opcoes["revisita"] = revisita
            if ciclo_id is not None:
                erro = None
                try:
                    resultado = coletar(area, config[area], ciclo_id=ciclo_id, **opcoes)
                except Exception as exc:
                    erro, resultado = exc, None
                decisao = self._finalizar_ciclo_v4(ciclo_id, resultado, area=area, instante=instante,
                    intervalo=intervalo, falhas=s["falhas"], revisita=revisita, erro_coletor=erro)
                if self.status()["fase"] == "PENDENTE_IMPORTACAO":
                    fichas = self._importar_pendente(fila)
                    decisao.update(fichas_revisao=fichas,
                        fora_da_revisao_por_diversificacao=len(resultado["ofertas"]) - sum(fichas.values()))
                return _relatar_contagem(decisao, resultado)
            try:
                resultado = coletar(area, config[area], **opcoes)
                if isinstance(resultado,dict):
                    bloqueio = _bloqueio_do_resultado(resultado)
                    if bloqueio:
                        diagnostico_bloqueio = self._bloquear_execucao(bloqueio)
                        if (not diagnostico_bloqueio["persistencia_bloqueio_confirmada"]
                                or bloqueio in {"worker_nao_encerrado","worker_inconclusivo"}):
                            return _relatar_contagem(diagnostico_bloqueio, resultado)
                _validar_resultado_coleta(resultado, revisita)
                if diagnostico_bloqueio and not resultado["ofertas"]:
                    return _relatar_contagem(diagnostico_bloqueio, resultado)
                conclusao_confirmada = (not bloqueio and (resultado.get("sucesso") is True
                    or resultado.get("http_status") in range(500,600)
                    or resultado.get("http_status") == 200 and resultado.get("motivo") in
                        {"limite_produtos_atingido","orcamento_http_excedido"}))
                if not conclusao_confirmada and not bloqueio:
                    return _relatar_contagem(self._bloquear_execucao("worker_inconclusivo"), resultado)
                transitoria = resultado.get("http_status") in range(500,600)
                if transitoria and not resultado["ofertas"]:
                    raise ConnectionError()
                self._salvar_pendente(resultado, instante, area=area)
                if transitoria:
                    with self._conexao:
                        self._conexao.execute("UPDATE agenda SET falhas=?,proxima=? WHERE id=1",
                            (min(s["falhas"]+1,100),instante+min(21600,intervalo*2**min(s["falhas"]+1,6))))
            except Exception as erro:
                if bloqueio:
                    # Nunca limpar um bloqueio, nem resolver a intenção após
                    # falha na sua gravação. Sem uma segunda escrita salvadora.
                    return diagnostico_bloqueio or dict(estado="BLOQUEADO",codigo=bloqueio,publicacao_autorizada=False)
                if not conclusao_confirmada:
                    return self._bloquear_execucao("oauth_nao_confirmado" if isinstance(erro,TokenNaoConfirmado)
                        else "interrupcao_incerta")
                falhas = min(s["falhas"]+1, 100)
                try:
                    with self._conexao:
                        self._conexao.execute("BEGIN IMMEDIATE")
                        self._conexao.execute("UPDATE agenda SET fase=CASE WHEN pendente IS NOT NULL "
                            "THEN 'PENDENTE_IMPORTACAO' ELSE 'PRONTO' END,falhas=?,proxima=? "
                            "WHERE id=1 AND bloqueio=''",
                            (falhas, instante+min(21600, intervalo*2**min(falhas,6))))
                except sqlite3.Error:
                    return dict(estado="BLOQUEADO",codigo="persistencia_local_nao_confirmada",publicacao_autorizada=False)
                bloqueio=self.status()["bloqueio"]
                if bloqueio:
                    return _relatar_contagem(dict(estado="BLOQUEADO",codigo=bloqueio,publicacao_autorizada=False), resultado)
                return _relatar_contagem(dict(estado="ADIADO", codigo="coleta_ou_persistencia_nao_confirmada",
                    publicacao_autorizada=False), resultado)
            fichas = self._importar_pendente(fila)
            revisao = dict(fichas_revisao=fichas,
                fora_da_revisao_por_diversificacao=len(resultado["ofertas"]) - sum(fichas.values()))
            bloqueio=self.status()["bloqueio"]
            if bloqueio:
                return _relatar_contagem(dict(estado="BLOQUEADO", codigo=bloqueio,
                    publicacao_autorizada=False, **revisao), resultado)
            estado = "COLETADO" if resultado.get("sucesso") is True and not transitoria else "COLETADO_PARCIAL"
            return _relatar_contagem(dict(estado=estado, area=area, publicacao_autorizada=False, **revisao), resultado)

    def desbloquear(self, confirmacao, *, decisao=None, contexto=None):
        if confirmacao != "REVALIDAR_RADAR": raise ValueError("confirmacao_radar_invalida")
        if decisao != "CONCLUSAO_E_PERMISSOES_CONFERIDAS": raise ValueError("reconciliacao_explicita_obrigatoria")
        with _exclusivo(self.raiz), self._conexao:
            self._conexao.execute("BEGIN IMMEDIATE")
            s = self.status()
            if not s["requer_reconciliacao"]: raise ValueError("radar_sem_pendencia_de_reconciliacao")
            if contexto != s["contexto_reconciliacao"]: raise ValueError("contexto_reconciliacao_alterado")
            self._conexao.execute("INSERT INTO reconciliacoes(decidido_em,fase_anterior,bloqueio_anterior,decisao) VALUES(?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(),s["fase"],s["bloqueio"],decisao))
            liberar = ",ciclo_atual_id=CASE WHEN pendente IS NULL THEN NULL ELSE ciclo_atual_id END" if self._versao == 4 else ""
            self._conexao.execute("UPDATE agenda SET bloqueio='',fase=CASE WHEN fase='EM_COLETA' THEN 'PRONTO' ELSE fase END" + liberar + " WHERE id=1")

    def oportunidades(self, fila):
        """Ranking consultivo local; nunca elegibilidade comercial ou envio."""
        with self._snapshot_leitura():
            return self._oportunidades_no_snapshot(fila)

    def _oportunidades_no_snapshot(self, fila):
        resultado=[]
        for f in fila.listar():
            if f["estado"] == "REJEITADO_MANUALMENTE": continue
            o={**f["oferta"],"variacao":{"id":f["oferta"]["variation_id"]}}
            if any(o[k] is None for k in ("product_id","item_id","vendedor")): continue
            ultima=self.ultima_observacao(o)
            if ultima:
                o.update(preco=ultima["price"], observado_em=ultima["observado_em"], product_id=ultima["product_id"])
            avaliacao=self.diagnosticar_observado(o)
            c=avaliacao["comparacao"]
            nominal=gift_card_nominal(o)
            resultado.append(dict(id=f["id"],product_id=o["product_id"],item_id=o["item_id"],preco=o["preco"],
                vendedor=o["vendedor"], variation_id=o["variation_id"],
                comparacao=c, diagnostico=avaliacao["diagnostico"], gift_card_nominal=nominal,
                snapshot_revisao=dict(preco=f["oferta"]["preco"], observado_em=f["oferta"]["observado_em"],
                    contexto=f["contexto"], estado=f["estado"]),
                revisao_desatualizada=any(o[k] != f["oferta"][k] for k in ("preco","observado_em","product_id")),
                motivo="gift_card_valor_nominal" if nominal else "historico_observado_insuficiente" if not c["historico_observado_suficiente"]
                    else "queda_apenas_observada" if c["queda_observada"] else "sem_queda_observada",
                publicacao_autorizada=False))
        resultado.sort(key=lambda r:(not r["gift_card_nominal"],r["comparacao"]["queda_observada"],
            r["comparacao"]["historico_observado_suficiente"],r["diagnostico"]["ultima_observacao"] or ""),reverse=True)
        vistos, diversos=set(),[]
        for r in resultado:
            if r["product_id"] not in vistos:
                vistos.add(r["product_id"]); diversos.append(r)
        return diversos


def gift_card_nominal(oferta):
    nome = oferta.get("nome", "").casefold()
    if not re.search(r"\bgift\s*card\b|\bcart[aã]o\s+presente\b", nome): return False
    numero=r"((?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{1,2})?)(?![\d.,])"
    textos=re.findall(r"r\$\s*"+numero,nome)+re.findall(numero+r"\s*(?:reais|brl)\b",nome)
    valores = {Decimal(v.replace(".","").replace(",", ".")) for v in textos}
    return preco_catalogo_valido(oferta.get("preco")) and valores == {Decimal(str(oferta["preco"]))}


@contextmanager
def abrir_radar(diretorio, *, categorias=None, migrar_v4=False, operar_v4=False):
    _sem_coleta_ativa()
    raiz = Path(diretorio).absolute()
    if raiz.name != "radar_autonomo" or any(p.casefold() in {"data", ".git", ".env", "backups", "logs"} for p in raiz.parts):
        raise ValueError("diretorio_exclusivo_radar_obrigatorio")
    for p in (raiz,*raiz.parents):
        if p.is_symlink() or p.is_junction(): raise ValueError("diretorio_radar_inseguro")
    if type(migrar_v4) is not bool or type(operar_v4) is not bool or (migrar_v4 and operar_v4):
        raise ValueError("opcao_migracao_invalida")
    if not migrar_v4: raiz.mkdir(mode=0o700, parents=True, exist_ok=True)
    banco, marca = raiz/"radar.sqlite3", raiz/".radar-v1"
    for p in (banco,marca,*(Path(str(banco)+s) for s in ("-wal","-shm","-journal"))): _arquivo_regular(p, ausente=True)
    if migrar_v4 and not (banco.is_file() and marca.is_file()):
        raise ValueError("migracao_exige_radar_existente")
    with _exclusivo(raiz):
        if not migrar_v4 and not banco.exists() and not marca.exists():
            config = validar_categorias(categorias)
            with os.fdopen(os.open(banco, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600),"wb"): pass
            with closing(sqlite3.connect(banco)) as con, con:
                con.execute("BEGIN IMMEDIATE")
                _HistoricoIsolado(con)
                con.execute(_ESTADO); con.execute(_RECENTES); con.execute(_ACOMPANHAMENTOS); con.execute(_RECONCILIACOES)
                con.execute("INSERT INTO agenda VALUES(1,?,0,0,'PRONTO','',0,NULL)", (_json(config),))
                con.execute(f"PRAGMA application_id={_APP}"); con.execute("PRAGMA user_version=3")
            with os.fdopen(os.open(marca,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as arq:
                arq.write(_MARCA); arq.flush(); os.fsync(arq.fileno())
        if not banco.exists() or not marca.exists() or marca.stat().st_size != len(_MARCA) or marca.read_bytes() != _MARCA:
            raise ValueError("armazenamento_radar_nao_reconhecido")
    con = sqlite3.connect(banco.as_uri()+"?mode=rw", uri=True, timeout=5)
    try:
        con.execute("PRAGMA foreign_keys=ON")
        if con.execute("PRAGMA foreign_keys").fetchone() != (1,):
            raise ValueError("chaves_estrangeiras_radar_inativas")
        historico = HistoricoRadar(con, raiz)
        with _exclusivo(raiz), con:
            con.execute("BEGIN IMMEDIATE")
            versao = con.execute("PRAGMA user_version").fetchone()[0]
            if migrar_v4 and versao not in (3, 4):
                raise ValueError("migracao_v4_exige_v3_reconhecido")
            if versao in (1,2):
                # Atualização aditiva somente da base dedicada reconhecida.
                # Conferir o contrato inteiro antes de executar qualquer DDL.
                objetos = con.execute("SELECT name,type,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name").fetchall()
                if con.execute("PRAGMA application_id").fetchone()[0] != _APP or objetos != _objetos_esperados(versao):
                    raise ValueError("esquema_radar_incompativel")
                _validar_metadados_persistidos(con)  # Antes de qualquer DDL/preenchimento.
                if versao == 1:
                    con.execute(_ACOMPANHAMENTOS)
                    for linha in con.execute("SELECT item_id,product_id,seller_id,variation_id,observado_em "
                            "FROM observacoes_preco WHERE grau_verificacao='OBSERVADO' ORDER BY observado_em"):
                        item, produto, vendedor, variacao, observado = linha
                        oferta = dict(item_id=item, product_id=produto, vendedor=vendedor,
                            variacao=dict(id=variacao), moeda="BRL", observado_em=observado)
                        historico._acompanhar(oferta, _instante(observado).timestamp())
                con.execute(_RECONCILIACOES)
                con.execute("PRAGMA user_version=3")
            if versao == 4:
                historico._versao = 4
            historico.status()
            guardada = _validar_metadados_persistidos(con)  # Também v3, antes do commit.
            if categorias is not None:
                if guardada != validar_categorias(categorias): raise ValueError("configuracao_radar_divergente")
            if migrar_v4 and versao == 3:
                esquema_radar_v4.validar_integridade(con)
                for _, ddl in esquema_radar_v4.TABELAS:
                    con.execute(ddl)
                con.execute("ALTER TABLE agenda ADD COLUMN " + esquema_radar_v4.CICLO_ATUAL)
                con.execute("PRAGMA user_version=4")
                historico._versao = 4
                historico.status()
                _validar_metadados_persistidos(con)
            if historico._versao == 4:
                esquema_radar_v4.validar_integridade(con)
                esquema_radar_v4.validar_totais(con)
        if historico._versao == 4 and not operar_v4:
            con.execute("PRAGMA query_only=ON")
        yield historico
    finally: con.close()


def criar_coletor(provedor_token, *, renovacao_autorizada=False):
    """Provedor chamado só depois da intenção durável e sem bloqueio anterior."""
    if not callable(provedor_token) or type(renovacao_autorizada) is not bool:
        raise ValueError("provedor_token_invalido")
    def coletar(area, categoria, *, produtos_recentes, revisita=None, ciclo_id=None):
        from types import SimpleNamespace
        from homologar_coleta import _supervisionar
        token = ""
        try:
            try: token = provedor_token(permitir_renovacao=renovacao_autorizada)
            except Exception: raise TokenNaoConfirmado("oauth_nao_confirmado") from None
            if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9._-]{8,8192}",token):
                raise TokenNaoConfirmado("oauth_nao_confirmado")
            args = SimpleNamespace(termo=area, modalidade="automatico", categoria=categoria,
                sem_tendencias=False, max_produtos=3, max_ofertas=3, evidencias_publicas=True,
                verificar_evidencias=False, ignorar_produto=produtos_recentes)
            args.revisita = revisita
            args.ciclo_id = ciclo_id
            return _supervisionar(args, token)
        finally: token = ""
    return coletar


def main(argv=None):
    import argparse
    import sys
    class Parser(argparse.ArgumentParser):
        def error(self,message): self.exit(2,"argumentos_radar_invalidos; nao forneca credenciais.\n")
    p = Parser(description=__doc__)
    p.add_argument("acao", choices=("inicializar","status","executar","desbloquear","oportunidades","migrar-v4"))
    p.add_argument("--diretorio", required=True)
    p.add_argument("--diretorio-revisao")
    p.add_argument("--habilitar-agendamento", action="store_true")
    p.add_argument("--continuo", action="store_true")
    p.add_argument("--intervalo", type=int, default=900)
    p.add_argument("--oauth-config", help="Caminho absoluto privado explicitamente autorizado; sem busca de .env.")
    p.add_argument("--autorizar-renovacao-oauth", action="store_true")
    p.add_argument("--autorizar-radar-sem-publicacao", action="store_true")
    args = p.parse_args(argv)
    if args.acao == "executar" and not args.habilitar_agendamento:
        print('{"estado":"DESABILITADO"}'); return 0
    try:
        if not 300 <= args.intervalo <= 86400: raise ValueError("intervalo_radar_invalido")
        if (args.autorizar_renovacao_oauth or args.autorizar_radar_sem_publicacao) and not args.oauth_config:
            raise ValueError("provedor_privado_explicito_obrigatorio")
        config = carregar_json_publico(sys.stdin.buffer.read(1048577)) if args.acao == "inicializar" else None
        with abrir_radar(args.diretorio, categorias=config, migrar_v4=args.acao == "migrar-v4",
                         operar_v4=args.acao in ("executar", "desbloquear")) as h:
            if args.acao == "migrar-v4":
                print(_json(dict(estado="ESQUEMA_V4_VALIDADO", user_version=4)))
                return 0
            if args.acao in {"inicializar","status"}:
                estado = h.status()
                if h._versao == 4:
                    estado["user_version"] = 4
                print(_json(estado))
                return 0
            if args.acao == "oportunidades":
                from revisao_manual import FilaRevisaoPersistente
                if not args.diretorio_revisao: raise ValueError("revisao_obrigatoria")
                print(_json(dict(oportunidades=h.oportunidades(FilaRevisaoPersistente(args.diretorio_revisao)))))
                return 0
            if args.acao == "desbloquear":
                contexto = h.status()["contexto_reconciliacao"]
                decisao=input("Somente após conferir conclusão do worker, resposta e permissões, digite CONCLUSAO_E_PERMISSOES_CONFERIDAS: ")
                h.desbloquear(input("Para registrar a decisão e liberar a agenda, digite REVALIDAR_RADAR: "),
                    decisao=decisao,contexto=contexto)
                return 0
            estado = h.status()
            importar_local = h._versao == 4 and estado["pacote_pendente"] and not estado["intencao_pendente"]
            if estado["requer_reconciliacao"] and not importar_local:
                print(_json(dict(estado="BLOQUEADO",codigo=estado["bloqueio"] or "interrupcao_incerta",
                    http_status=estado["http_status"], publicacao_autorizada=False)))
                return 2
            if not args.diretorio_revisao: raise ValueError("revisao_obrigatoria")
            if not args.autorizar_radar_sem_publicacao:
                if not sys.stdin.isatty(): raise ValueError("terminal_ou_autorizacao_explicita_obrigatorios")
                if input("Autorize AUTORIZAR_RADAR_SEM_PUBLICACAO: ") != "AUTORIZAR_RADAR_SEM_PUBLICACAO": return 2
            token = ""
            def provedor(*, permitir_renovacao):
                nonlocal token
                if args.oauth_config:
                    from tokens_radar import ProvedorTokenRadar
                    return ProvedorTokenRadar(args.oauth_config,
                        renovacao_automatica_autorizada=args.autorizar_renovacao_oauth)(
                            permitir_renovacao=permitir_renovacao)
                import getpass
                import warnings
                if not token:
                    with warnings.catch_warnings():
                        warnings.simplefilter("error", getpass.GetPassWarning)
                        token = getpass.getpass("Access Token temporário (mascarado; sem renovação): ")
                return token
            try:
                from revisao_manual import FilaRevisaoPersistente
                fila = FilaRevisaoPersistente(args.diretorio_revisao)
                coletar = criar_coletor(provedor,renovacao_autorizada=args.autorizar_renovacao_oauth)
                codigos_saida = {"COLETADO": 0, "AGUARDANDO": 0, "IMPORTACAO_RECUPERADA": 0,
                    "BLOQUEADO": 2, "ADIADO": 2, "COLETADO_PARCIAL": 2}
                while True:
                    r = h.executar_se_devido(fila=fila, coletar=coletar, habilitado=True, intervalo=args.intervalo)
                    codigo_saida = codigos_saida[r["estado"]]
                    print(_json(r), flush=True)
                    if codigo_saida or not args.continuo:
                        return codigo_saida
                    time.sleep(30)
            finally: token = ""
    except PersistenciaCicloIncerta as erro:
        print(_json(dict(estado="BLOQUEADO", codigo="persistencia_local_nao_confirmada",
            estado_persistido=erro.estado_persistido, publicacao_autorizada=False)))
        return 2
    except (Exception,KeyboardInterrupt):
        print("radar_nao_confirmado; consulte status antes de retomar", file=sys.stderr)
        return 2


if __name__ == "__main__": raise SystemExit(main())

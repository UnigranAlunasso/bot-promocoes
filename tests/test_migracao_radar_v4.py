"""Somente bases construídas pela fixture isolada, sem fila ou processos operacionais."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from datetime import timedelta
import io
import json
import sqlite3
import threading
import unittest
from unittest.mock import Mock, patch

import test_migracao_radar_v3 as fixtures


class MigracaoRadarV4Test(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.MigracaoRadarV3Test()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.m = self.f.m

    def migrar(self, raiz):
        with self.m.abrir_radar(raiz, migrar_v4=True) as h:
            self.assertEqual(h._conexao.execute("PRAGMA user_version").fetchone(), (4,))

    def test_preserva_35_capturas_e_todo_estado_anterior(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                raiz = self.f.criar(3, modo=modo, fase="EM_COLETA", bloqueio="http_403",
                                    pendente=True, nome=modo)
                with self.m.abrir_radar(raiz) as h:
                    for i in range(28):
                        instante = self.f.t0 + timedelta(days=2, hours=i)
                        oferta = dict(self.f.ofertas()[0], observado_em=instante.isoformat(), preco=151+i)
                        h.registrar(oferta, agora=instante)
                antes = self.f.estado(raiz)
                self.assertEqual(len(antes["dados"]["observacoes_preco"]), 35)
                self.migrar(raiz)
                depois = self.f.estado(raiz)
                self.assertEqual(depois["dados"]["agenda"], [(*antes["dados"]["agenda"][0], None)])
                for tabela in ("observacoes_preco", "recentes", "reconciliacoes", "acompanhamentos"):
                    self.assertEqual(antes["dados"][tabela], depois["dados"][tabela])
                self.assertEqual((antes["marca"], antes["app"]), (depois["marca"], depois["app"]))
                with self.m.abrir_radar(raiz) as h:
                    self.assertTrue(h.status()["intencao_pendente"])
                    self.assertEqual(h.status()["bloqueio"], "http_403")
                    for tabela, _ in self.m.esquema_radar_v4.TABELAS:
                        self.assertEqual(h._conexao.execute("SELECT count(*) FROM "+tabela).fetchone(), (0,))
                    self.assertEqual(h._conexao.execute("PRAGMA journal_mode").fetchone()[0].upper(), modo)
                    self.assertEqual(h._conexao.execute("PRAGMA foreign_key_check").fetchall(), [])
                    self.assertEqual(h._conexao.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.migrar(raiz)
                self.assertEqual(depois, self.f.estado(raiz))

    def test_versoes_legadas_e_ausencia_de_promocao_implicita(self):
        for v in (1, 2, 3):
            with self.subTest(versao=v):
                raiz = self.f.criar(v, nome=str(v))
                if v < 3:
                    antes = self.f.estado(raiz)
                    with self.assertRaisesRegex(ValueError, "exige_v3"):
                        self.migrar(raiz)
                    self.assertEqual(self.f.estado(raiz), antes)
                with self.m.abrir_radar(raiz) as h:
                    self.assertEqual(h._conexao.execute("PRAGMA user_version").fetchone(), (3,))
                self.migrar(raiz)
        ausente = self.f.raiz/"inexistente"/"radar_autonomo"
        with self.assertRaisesRegex(ValueError, "exige_radar_existente"):
            self.migrar(ausente)
        self.assertFalse(ausente.parent.exists())

    def test_origem_invalida_ou_parcial_e_recusada(self):
        for i, sql in enumerate(("PRAGMA application_id=123", "PRAGMA user_version=27",
                                 "PRAGMA user_version=4", "CREATE TABLE ciclos_http(id)",
                                 "CREATE INDEX inesperado ON recentes(observado)")):
            with self.subTest(sql=sql):
                raiz = self.f.criar(3, nome=str(i))
                with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con, con:
                    con.execute(sql)
                antes = self.f.estado(raiz)
                with self.assertRaises(ValueError):
                    self.migrar(raiz)
                self.assertEqual(antes, self.f.estado(raiz))
        raiz = self.f.criar(3, nome="marca")
        (raiz/".radar-v1").write_bytes(b"ficticia")
        with self.assertRaisesRegex(ValueError, "nao_reconhecido"):
            self.migrar(raiz)

    def test_falha_em_cada_instrucao_reverte_sem_migrar_ao_reabrir(self):
        conectar = sqlite3.connect
        etapas = ["BEGIN IMMEDIATE", *[sql for _, sql in self.m.esquema_radar_v4.TABELAS],
                  "ALTER TABLE agenda", "PRAGMA user_version=4", "SELECT 1 FROM ciclos_http c"]
        for modo in ("DELETE", "WAL"):
            for i, etapa in enumerate(etapas):
                with self.subTest(modo=modo, etapa=i):
                    raiz = self.f.criar(3, modo=modo, nome=f"{modo}{i}", fase="PENDENTE_IMPORTACAO", pendente=True)
                    antes = self.f.estado(raiz)
                    class Falha(sqlite3.Connection):
                        def execute(self, sql, parameters=()):
                            if sql.startswith(etapa):
                                raise sqlite3.OperationalError("falha injetada")
                            return super().execute(sql, parameters)
                    with patch("sqlite3.connect", side_effect=lambda *a, **kw: conectar(*a, factory=Falha, **kw)):
                        with self.assertRaisesRegex(sqlite3.OperationalError, "injetada"):
                            self.migrar(raiz)
                    with self.m.abrir_radar(raiz):
                        pass
                    self.assertEqual(self.f.estado(raiz), antes)

    def test_commit_incerto_reabre_somente_v3_ou_v4_completos(self):
        conectar = sqlite3.connect
        for modo in ("DELETE", "WAL"):
            for confirmado in (False, True):
                with self.subTest(modo=modo, confirmado=confirmado):
                    raiz = self.f.criar(3, modo=modo, nome=f"{modo}{confirmado}", fase="EM_COLETA")
                    antes = self.f.estado(raiz)
                    class CommitIncerto(sqlite3.Connection):
                        def __exit__(self, tipo, valor, tb):
                            if tipo is None:
                                if confirmado:
                                    self.commit()
                                else:
                                    self.rollback()
                                raise sqlite3.OperationalError("commit sem confirmacao")
                            return super().__exit__(tipo, valor, tb)
                    with patch("sqlite3.connect", side_effect=lambda *a, **kw: conectar(*a, factory=CommitIncerto, **kw)):
                        with self.assertRaisesRegex(sqlite3.OperationalError, "sem confirmacao"):
                            self.migrar(raiz)
                    with self.m.abrir_radar(raiz) as h:
                        self.assertTrue(h.status()["intencao_pendente"])
                    atual = self.f.estado(raiz)
                    if confirmado:
                        self.assertEqual(atual["versao"], 4)
                        self.assertEqual(atual["objetos"], self.m._objetos_esperados(4))
                    else:
                        self.assertEqual(atual, antes)

    def test_duas_migracoes_sao_exclusivas(self):
        for modo in ("DELETE", "WAL"):
            raiz = self.f.criar(3, modo=modo, nome=modo)
            chegou, continuar = threading.Event(), threading.Event()
            validar = self.m.esquema_radar_v4.validar_totais
            def pausar(con):
                chegou.set()
                if not continuar.wait(10):
                    raise AssertionError("espera excedida na fixture")
                validar(con)
            with patch.object(self.m.esquema_radar_v4, "validar_totais", side_effect=pausar):
                with ThreadPoolExecutor(max_workers=1) as executor:
                    primeira = executor.submit(self.migrar, raiz)
                    try:
                        self.assertTrue(chegou.wait(10))
                        with self.assertRaisesRegex(ValueError, "ja_em_execucao"):
                            self.migrar(raiz)
                    finally:
                        continuar.set()
                    primeira.result(timeout=10)
            self.assertEqual(self.f.estado(raiz)["versao"], 4)

    def test_interrupcao_do_processo_durante_ddl_nao_deixa_v4_parcial(self):
        codigo = """import os, sqlite3
from radar_autonomo import abrir_radar
conectar = sqlite3.connect
class Interromper(sqlite3.Connection):
    def execute(self, sql, parameters=()):
        cursor = super().execute(sql, parameters)
        if sql.startswith('ALTER TABLE agenda'):
            os._exit(86)
        return cursor
sqlite3.connect = lambda *a, **kw: conectar(*a, factory=Interromper, **kw)
with abrir_radar(sys.argv[1], migrar_v4=True): pass
"""
        for modo in ("DELETE", "WAL"):
            raiz = self.f.criar(3, modo=modo, nome=modo, fase="EM_COLETA", bloqueio="http_403")
            antes = self.f.estado(raiz)
            filho = self.f.filho(raiz, codigo)
            self.assertEqual(filho.returncode, 86, filho.stderr)
            self.assertEqual(self.f.estado(raiz, recuperar=True), antes)
            with self.m.abrir_radar(raiz) as h:
                self.assertTrue(h.status()["requer_reconciliacao"])
            self.assertEqual(self.f.estado(raiz), antes)

    def test_cli_v4_consulta_mas_bloqueia_handle_de_consulta_e_handle_v3_antigo(self):
        raiz = self.f.criar(3)
        args = ["--diretorio", str(raiz)]
        coleta = Mock(side_effect=AssertionError("coleta proibida"))
        with self.m.abrir_radar(raiz) as antigo:
            saida = io.StringIO()
            with redirect_stdout(saida):
                self.assertEqual(self.m.main(["migrar-v4", *args]), 0)
            self.assertEqual(json.loads(saida.getvalue())["user_version"], 4)
            with self.assertRaises(ValueError):
                antigo.executar_se_devido(fila=None, coletar=coleta, habilitado=True)
        antes = self.f.estado(raiz)
        with redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.m.main(["status", *args]), 0)
        self.assertEqual(json.loads(saida.getvalue())["user_version"], 4)
        with patch.object(self.m, "criar_coletor") as criar:
            self.assertEqual(self.m.main(["executar", *args, "--habilitar-agendamento"]), 2)
        criar.assert_not_called()
        with self.m.abrir_radar(raiz) as h:
            self.assertEqual(h._conexao.execute("PRAGMA query_only").fetchone(), (1,))
            self.assertEqual(h._conexao.execute("PRAGMA foreign_keys").fetchone(), (1,))
            self.assertTrue(h.listar(self.f.ofertas()[0], grau_verificacao="OBSERVADO"))
            with self.assertRaisesRegex(ValueError, "aberto_para_consulta"):
                h.executar_se_devido(fila=None, coletar=coleta, habilitado=True)
        coleta.assert_not_called()
        self.assertEqual(antes, self.f.estado(raiz))

    def test_constraints_eventos_ciclos_e_vinculos(self):
        raiz = self.f.criar(3)
        self.migrar(raiz)
        with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con, con:
            con.execute("PRAGMA foreign_keys=ON")
            obs = con.execute("SELECT observacao_id FROM observacoes_preco LIMIT 1").fetchone()[0]
            ciclo = "INSERT INTO ciclos_http VALUES(?,?,?)"
            for estado, total in (("x", 1), ("INDISPONIVEL", 0), ("COMPLETA", None),
                                  ("PARCIAL", 0), ("PARCIAL", 13), ("COMPLETA", 1.5)):
                with self.subTest(estado=estado, total=total), self.assertRaises(sqlite3.IntegrityError):
                    con.execute(ciclo, (1, estado, total))
            con.executemany(ciclo, [(1, "COMPLETA", 12), (2, "INDISPONIVEL", None),
                                    (3, "COMPLETA", 0), (4, "PARCIAL", 1)])
            evento = "INSERT INTO eventos_http VALUES(?,?,?,?,?,?,?)"
            campos = [1, 1, "consulta_produto", "GET", 200, 123, "CORPO_PROCESSADO"]
            for coluna, valor in ((0, 9), (1, 0), (1, 13), (1, 2.5), (2, "URL_FICTICIA"),
                                  (3, "POST"), (4, 600), (4, None), (5, -1), (5, 1.5),
                                  (5, 2147483648), (6, "TIMEOUT_SEM_STATUS"), (6, "livre")):
                alterados = campos.copy()
                alterados[coluna] = valor
                with self.subTest(coluna=coluna, valor=valor), self.assertRaises(sqlite3.IntegrityError):
                    con.execute(evento, alterados)
            for seq in range(1, 13):
                con.execute(evento, (1, seq, *campos[2:]))
            for seq in (1, 13):
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute(evento, (1, seq, *campos[2:]))
            con.execute(evento, (4, 1, "consulta_ofertas", "GET", None, None, "INCONCLUSIVA"))
            con.execute("UPDATE agenda SET ciclo_atual_id=1")
            vinculo = "INSERT INTO ciclos_observacoes VALUES(?,?)"
            con.executemany(vinculo, [(1, obs), (4, obs)])
            for par in ((1, obs), (1, "inexistente"), (99, obs)):
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute(vinculo, par)
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("UPDATE agenda SET ciclo_atual_id=99")
        with self.m.abrir_radar(raiz) as h:
            self.assertEqual(h._conexao.execute("SELECT count(*) FROM ciclos_observacoes").fetchone(), (2,))

    def test_reabertura_recusa_orfao_adulteracao_e_resumo_incoerente(self):
        casos = [
            ["UPDATE agenda SET ciclo_atual_id=99"],
            ["DROP TABLE ciclos_observacoes"],
            ["CREATE INDEX indevido ON eventos_http(familia)"],
            ["INSERT INTO ciclos_http VALUES(1,'COMPLETA',1)"],
            ["INSERT INTO ciclos_http VALUES(1,'PARCIAL',1)",
             "INSERT INTO eventos_http VALUES(1,1,'consulta_produto','GET',200,NULL,'CORPO_PROCESSADO')"],
            ["INSERT INTO ciclos_http VALUES(1,'COMPLETA',1)",
             "INSERT INTO eventos_http VALUES(1,2,'consulta_produto','GET',200,NULL,'CORPO_PROCESSADO')"],
            ["PRAGMA ignore_check_constraints=ON", "INSERT INTO ciclos_http VALUES(1,'livre',0)"],
        ]
        for i, comandos in enumerate(casos):
            with self.subTest(caso=i):
                raiz = self.f.criar(3, nome=str(i))
                self.migrar(raiz)
                with closing(sqlite3.connect(raiz/"radar.sqlite3")) as con, con:
                    con.execute("PRAGMA foreign_keys=OFF")
                    for comando in comandos:
                        con.execute(comando)
                with self.assertRaises(ValueError):
                    with self.m.abrir_radar(raiz):
                        self.fail("aceitou banco inválido")

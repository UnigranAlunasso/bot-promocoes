import contextlib
import importlib
import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import test_migracao_indice_fila as fixtures


class MigracaoIsolamentoTest(unittest.TestCase):
    def setUp(self):
        # Reutiliza somente o isolamento/fixtures; não herda nem repete testes.
        self.f = fixtures.MigracaoIndiceFilaTest(methodName="runTest")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_migracao_a_concorrente_com_leitura_b_nao_redireciona(self):
        a = self.f.criar_legado(historico=True)
        b = self.f.criar_legado(self.f.pasta / "b.db")
        b_antes = b.read_bytes()
        registros = self.f.registros(a)
        pronto, continuar = threading.Event(), threading.Event()
        original = self.f.migrar.criar_backup_sqlite

        def backup_pausado(*args, **kwargs):
            resultado = original(*args, **kwargs)
            pronto.set()
            if not continuar.wait(10):
                raise AssertionError("Sincronização não concluída")
            return resultado

        with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=backup_pausado):
            with ThreadPoolExecutor(max_workers=1) as executor:
                futuro = executor.submit(self.f.migrar.aplicar_migracao, a, self.f.pasta / "a-backup.db")
                try:
                    self.assertTrue(pronto.wait(10))
                    self.assertEqual(self.f.migrar.executar_pre_verificacao(b)["erros"], [])
                    # Nem uma alteração externa do global pode afetar a operação iniciada.
                    self.f.seguranca.CAMINHO_BANCO = b
                finally:
                    continuar.set()
                backup, diagnostico = futuro.result(timeout=15)
        self.assertEqual(diagnostico["estado_indice_fila"], "valido")
        self.assertEqual(self.f.migrar.executar_pre_verificacao(a)["estado_indice_fila"], "valido")
        self.assertEqual(b.read_bytes(), b_antes)
        self.f.exigir_preservacao(registros, a)
        self.assertEqual(self.f.registros(backup), registros)

    def test_pre_verificacao_nao_modifica_global_operacional(self):
        a = self.f.criar_legado()
        b = self.f.criar_legado(self.f.pasta / "b.db")
        self.f.seguranca.CAMINHO_BANCO = b
        self.f.migrar.executar_pre_verificacao(a)
        self.assertEqual(self.f.seguranca.CAMINHO_BANCO, b)

    def test_duas_migracoes_paralelas_em_bancos_diferentes(self):
        caminhos = [self.f.criar_legado(self.f.pasta / f"origem-{i}.db", historico=True,
                                       linhas=[(7, f"MLB{i}", "2026-11-10")]) for i in range(2)]
        anteriores = [self.f.registros(c) for c in caminhos]
        barreira = threading.Barrier(2)
        original = self.f.migrar.criar_backup_sqlite

        def backup_sincronizado(*args, **kwargs):
            resultado = original(*args, **kwargs)
            barreira.wait(timeout=10)
            return resultado

        with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=backup_sincronizado):
            with ThreadPoolExecutor(max_workers=2) as executor:
                futuros = [executor.submit(self.f.migrar.aplicar_migracao, c, self.f.pasta / f"backup-{i}.db")
                           for i, c in enumerate(caminhos)]
                resultados = [f.result(timeout=15) for f in futuros]
        for caminho, antes, (backup, diagnostico) in zip(caminhos, anteriores, resultados):
            self.assertEqual(diagnostico["estado_indice_fila"], "valido")
            self.assertEqual(self.f.registros(backup), antes)
            self.f.exigir_preservacao(antes, caminho)

    def test_duas_migracoes_no_mesmo_banco_delete_e_wal(self):
        for modo in ("DELETE", "WAL"):
            with self.subTest(modo=modo):
                caminho = self.f.criar_legado(self.f.pasta / f"mesmo-{modo}.db", historico=True)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertEqual(conexao.execute(f"PRAGMA journal_mode={modo}").fetchone()[0].upper(), modo)
                antes = self.f.registros(caminho)
                barreira = threading.Barrier(2)
                original = self.f.migrar.criar_backup_sqlite

                def backup_sincronizado(*args, **kwargs):
                    resultado = original(*args, **kwargs)
                    barreira.wait(timeout=10)
                    return resultado

                with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=backup_sincronizado):
                    with ThreadPoolExecutor(max_workers=2) as executor:
                        futuros = [executor.submit(self.f.migrar.aplicar_migracao, caminho,
                                                   self.f.pasta / f"mesmo-{modo}-backup-{i}.db") for i in range(2)]
                        resultados = [f.result(timeout=15) for f in futuros]
                self.assertTrue(all(d["estado_indice_fila"] == "valido" for _, d in resultados))
                self.f.exigir_preservacao(antes, caminho)

    def test_conexao_de_outro_banco_e_rejeitada_sem_alterar_origens(self):
        a = self.f.criar_legado()
        b = self.f.criar_legado(self.f.pasta / "b.db")
        anteriores = (a.read_bytes(), b.read_bytes())
        with patch.object(self.f.seguranca, "_abrir_conexao_publicacao",
                          side_effect=lambda *args, **kwargs: sqlite3.connect(b)):
            with self.assertRaisesRegex(RuntimeError, "[Ii]dentidade|[Cc]onexão|conexão"):
                self.f.migrar.aplicar_migracao(a, self.f.pasta / "backup.db")
        self.assertEqual((a.read_bytes(), b.read_bytes()), anteriores)
        self.assertFalse((self.f.pasta / "backup.db").exists())

    def test_troca_de_arquivo_apos_backup_bloqueia_aplicacao(self):
        a = self.f.criar_legado(historico=True)
        b = self.f.criar_legado(self.f.pasta / "substituto.db", linhas=[(99, "OUTRO", "2026-11-10")])
        substituto_antes = b.read_bytes()
        registros_antes = self.f.registros(a)
        preservado = self.f.pasta / "original-preservado.db"
        original = self.f.migrar.criar_backup_sqlite

        def backup_e_troca(*args, **kwargs):
            resultado = original(*args, **kwargs)
            # Simula desconexão e substituição externa; ambos os arquivos são sintéticos.
            if kwargs.get("conexao_origem") is not None:
                kwargs["conexao_origem"].close()
            a.rename(preservado)
            b.rename(a)
            return resultado

        with patch.object(self.f.migrar, "criar_backup_sqlite", side_effect=backup_e_troca):
            with self.assertRaisesRegex(RuntimeError, "[Ii]dentidade"):
                self.f.migrar.aplicar_migracao(a, self.f.pasta / "backup.db")
        self.assertEqual(a.read_bytes(), substituto_antes)
        self.assertEqual(self.f.registros(preservado), registros_antes)
        self.assertEqual(self.f.registros(self.f.pasta / "backup.db"), registros_antes)

    def test_ausencia_e_caminho_vazio_nao_criam_banco(self):
        ausente = self.f.pasta / "ausente.db"
        for caminho in (ausente, "", " ", None):
            with self.subTest(caminho=caminho):
                with self.assertRaises((ValueError, FileNotFoundError)):
                    self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
        self.assertFalse(ausente.exists())
        self.assertFalse((self.f.pasta / "backup.db").exists())

    def test_posterior_nao_aceita_indice_ausente_mesmo_sem_erros_no_pre(self):
        caminho = self.f.criar_legado()
        with patch.object(self.f.seguranca, "aplicar_migracao_publicacao"), \
             patch.object(self.f.seguranca, "garantir_tabelas_seguranca"):
            with self.assertRaisesRegex(RuntimeError, "posterior|completo|índice"):
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")

    def test_collation_unicode_registrada_nao_e_equivalente_a_nativa(self):
        esquema = importlib.import_module("esquema_fila")
        with contextlib.closing(sqlite3.connect(self.f.banco)) as conexao:
            conexao.create_collation("NOCA\u017fE", lambda a, b: (a > b) - (a < b))
            conexao.executescript('''
                CREATE TABLE fila_publicacao(id INTEGER PRIMARY KEY,item_id TEXT COLLATE NOCASE,data_operacional TEXT);
                CREATE UNIQUE INDEX ux_fila_item_data ON fila_publicacao(item_id COLLATE "NOCAſE",data_operacional);
                INSERT INTO fila_publicacao VALUES(7,'MLB123','2026-11-10');
                INSERT INTO fila_publicacao VALUES(18,'mlb123','2026-11-10');
            ''')
            self.assertEqual(conexao.execute("SELECT count(*) FROM (SELECT item_id,data_operacional FROM fila_publicacao NOT INDEXED GROUP BY item_id,data_operacional HAVING count(*)>1)").fetchone()[0], 1)
            self.assertFalse(esquema.indice_fila_item_data_valido(conexao.cursor()))
        with contextlib.closing(sqlite3.connect(self.f.pasta / "coluna-unicode.db")) as conexao:
            conexao.create_collation("NOCA\u017fE", lambda a, b: (a > b) - (a < b))
            conexao.execute('CREATE TABLE fila_publicacao(id INTEGER PRIMARY KEY,item_id TEXT COLLATE "NOCAſE",data_operacional TEXT)')
            with self.assertRaisesRegex(ValueError, "Collation"):
                esquema.validar_contrato_fila(conexao.cursor())

    def test_unique_adicional_conflitante_bloqueia_sem_remocao(self):
        indices = [
            "CREATE UNIQUE INDEX legado ON fila_publicacao(item_id COLLATE NOCASE,data_operacional)",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(item_id,data_operacional COLLATE RTRIM)",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(item_id)",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(produto)",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(lower(item_id),data_operacional)",
        ]
        for i, indice in enumerate(indices):
            with self.subTest(indice=indice):
                caminho = self.f.criar_legado(self.f.pasta / f"unique-incompativel-{i}.db", linhas=[(7, "MLB123", "2026-11-10")], indice=indice)
                antes = caminho.read_bytes()
                diagnostico = self.f.migrar.executar_pre_verificacao(caminho)
                self.assertTrue(any("legado" in erro for erro in diagnostico["erros"]))
                self.assertEqual(self.f.executar_cli(caminho), 2)
                self.assertEqual(caminho.read_bytes(), antes)
                self.assertFalse((self.f.pasta / "backup.db").exists())

    def test_indices_adicionais_legitimos_sao_preservados(self):
        indices = [
            "CREATE INDEX legado ON fila_publicacao(produto)",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(id)",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(id,produto) WHERE produto IS NOT NULL",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(data_operacional,item_id)",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(item_id,data_operacional,produto)",
            "CREATE UNIQUE INDEX legado ON fila_publicacao(item_id,data_operacional) WHERE status='mensagem_pronta'",
        ]
        for i, indice in enumerate(indices):
            with self.subTest(indice=indice):
                caminho = self.f.criar_legado(self.f.pasta / f"unique-ok-{i}.db", indice=indice, historico=True)
                antes = self.f.registros(caminho)
                self.assertEqual(self.f.executar_cli(caminho, backup=f"antes-{i}.db"), 0)
                self.f.exigir_preservacao(antes, caminho)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    self.assertTrue(any(r[1] == "legado" for r in conexao.execute("PRAGMA index_list(fila_publicacao)")))
        caminho = self.f.criar_legado(self.f.pasta / "nocase-com-binary.db", collation_item="NOCASE",
                                    indice="CREATE UNIQUE INDEX legado ON fila_publicacao(item_id COLLATE BINARY,data_operacional)")
        self.assertEqual(self.f.executar_cli(caminho, backup="nocase-antes.db"), 0)

    def test_identificadores_ascii_equivalentes_preservam_contrato(self):
        caminho = self.f.criar_legado(historico=True)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            for antigo, novo in (("id", "ID"), ("item_id", "ITEM_ID"), ("data_operacional", "DATA_OPERACIONAL")):
                conexao.execute(f"ALTER TABLE fila_publicacao RENAME COLUMN {antigo} TO {novo}")
            conexao.execute("CREATE UNIQUE INDEX UX_FILA_ITEM_DATA ON fila_publicacao(ITEM_ID,DATA_OPERACIONAL)")
        antes = self.f.registros(caminho)
        self.assertEqual(self.f.executar_cli(caminho), 0)
        self.f.exigir_preservacao(antes, caminho)
        self.f.fila.CAMINHO_BANCO = caminho
        self.f.fila.criar_tabela_fila()
        self.f.seguranca.garantir_tabelas_seguranca(caminho)

    def test_todas_as_etapas_recebem_mesmo_caminho_e_conexao(self):
        caminho = self.f.criar_legado(historico=True)
        with patch.object(self.f.migrar, "executar_pre_verificacao", wraps=self.f.migrar.executar_pre_verificacao) as pre, \
             patch.object(self.f.migrar, "criar_backup_sqlite", wraps=self.f.migrar.criar_backup_sqlite) as backup, \
             patch.object(self.f.seguranca, "aplicar_migracao_publicacao", wraps=self.f.seguranca.aplicar_migracao_publicacao) as aplicar, \
             patch.object(self.f.seguranca, "garantir_tabelas_seguranca", wraps=self.f.seguranca.garantir_tabelas_seguranca) as garantir:
            _, diagnostico = self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
        conexao = aplicar.call_args.kwargs["conexao"]
        self.assertEqual(pre.call_count, 2)
        for chamada in [*pre.call_args_list, aplicar.call_args, garantir.call_args]:
            self.assertEqual(chamada.args[0], caminho)
            self.assertIs(chamada.kwargs["conexao"], conexao)
        self.assertEqual(backup.call_args.args[0], caminho)
        self.assertIs(backup.call_args.kwargs["conexao_origem"], conexao)
        self.assertEqual(diagnostico["caminho_banco"], str(caminho))
        self.assertEqual(diagnostico["estado_indice_fila"], "valido")

    def test_divergencia_de_identidade_antes_do_commit_faz_rollback(self):
        caminho = self.f.criar_legado(historico=True)
        antes = (self.f.esquema(caminho), self.f.registros(caminho))
        abrir = self.f.seguranca._abrir_conexao_publicacao
        identidade = self.f.migrar._identidade_banco
        conexoes, divergencias = [], []

        def abrir_registrando(*args, **kwargs):
            conexao = abrir(*args, **kwargs)
            conexoes.append(conexao)
            return conexao

        def identidade_alterada(origem):
            real = identidade(origem)
            if conexoes and conexoes[0].in_transaction:
                indice = conexoes[0].execute("SELECT 1 FROM sqlite_master WHERE name='ux_fila_item_data'").fetchone()
                if indice:
                    divergencias.append(True)
                    return real[0], real[1] + 1
            return real

        with patch.object(self.f.seguranca, "_abrir_conexao_publicacao", side_effect=abrir_registrando), \
             patch.object(self.f.migrar, "_identidade_banco", side_effect=identidade_alterada):
            with self.assertRaisesRegex(RuntimeError, "Identidade"):
                self.f.migrar.aplicar_migracao(caminho, self.f.pasta / "backup.db")
        self.assertEqual(divergencias, [True])
        self.assertEqual((self.f.esquema(caminho), self.f.registros(caminho)), antes)

    def test_transacao_pendente_do_chamador_nao_e_descartada(self):
        caminho = self.f.criar_legado()
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute("INSERT INTO fila_publicacao(item_id,data_operacional) VALUES('PENDENTE','2026-11-10')")
            with self.assertRaisesRegex(RuntimeError, "transação pendente"):
                self.f.seguranca.aplicar_migracao_publicacao(caminho, conexao=conexao)
            self.assertTrue(conexao.in_transaction)
            self.assertEqual(conexao.execute("SELECT count(*) FROM fila_publicacao WHERE item_id='PENDENTE'").fetchone()[0], 1)
            conexao.rollback()

    def test_insercao_real_respeita_indices_adicionais_compativeis(self):
        for collation, indice, existe in (
            ("BINARY", "CREATE UNIQUE INDEX legado ON fila_publicacao(id)", False),
            ("NOCASE", "CREATE UNIQUE INDEX legado ON fila_publicacao(item_id COLLATE BINARY,data_operacional)", True),
        ):
            with self.subTest(collation=collation):
                caminho = self.f.criar_legado(self.f.pasta / f"insercao-{collation}.db", indice=indice, collation_item=collation)
                with contextlib.closing(sqlite3.connect(caminho)) as conexao:
                    for nome, tipo in {"fonte": "TEXT", "categoria": "TEXT", "termo": "TEXT", "product_id": "TEXT",
                                       "preco": "REAL", "trend_score": "REAL", "deal_score": "REAL", "confianca": "REAL",
                                       "opportunity_score": "REAL", "origem_oportunidade": "TEXT", "carryover_de_id": "INTEGER"}.items():
                        conexao.execute(f"ALTER TABLE fila_publicacao ADD COLUMN {nome} {tipo}")
                self.assertEqual(self.f.executar_cli(caminho, backup=f"insercao-antes-{collation}.db"), 0)
                self.f.fila.CAMINHO_BANCO = caminho
                self.assertEqual(self.f.fila.candidato_ja_existe("mlb123", data_operacional="2026-11-10"), existe)
                inseriu = self.f.fila.salvar_candidato_fila(categoria="teste", termo="teste", product_id="PROD1", item_id="mlb123",
                                                         produto="Sintético", preco=100, trend_score=1, deal_score=1, confianca=1,
                                                         opportunity_score=1, data_operacional="2026-11-10")
                self.assertEqual(inseriu, not existe)

    def test_unique_incompativel_adicionado_apos_migracao_bloqueia_consumidores(self):
        caminho = self.f.criar_legado()
        self.assertEqual(self.f.executar_cli(caminho), 0)
        with contextlib.closing(sqlite3.connect(caminho)) as conexao:
            conexao.execute("CREATE UNIQUE INDEX legado ON fila_publicacao(item_id COLLATE NOCASE,data_operacional)")
        antes = caminho.read_bytes()
        self.f.fila.CAMINHO_BANCO = caminho
        with self.assertRaisesRegex(RuntimeError, "legado"):
            self.f.fila.criar_tabela_fila()
        with self.assertRaisesRegex(RuntimeError, "legado"):
            self.f.seguranca.garantir_tabelas_seguranca(caminho)
        self.assertEqual(self.f.executar_cli(caminho, backup="outro.db"), 2)
        self.assertEqual(caminho.read_bytes(), antes)

    def test_conexao_com_anexos_ou_objetos_temp_nao_pode_redirecionar_sql(self):
        a = self.f.criar_legado()
        b = self.f.criar_legado(self.f.pasta / "b.db")
        for modo in ("anexo", "temp"):
            with self.subTest(modo=modo), contextlib.closing(sqlite3.connect(a)) as conexao:
                if modo == "anexo":
                    conexao.execute("ATTACH DATABASE ? AS outro", (str(b),))
                else:
                    conexao.execute("CREATE TEMP TABLE fila_publicacao(id INTEGER)")
                with self.assertRaisesRegex(RuntimeError, "anexado|TEMP"):
                    self.f.seguranca.aplicar_migracao_publicacao(a, conexao=conexao)

    def test_backup_sem_origem_explicita_ou_com_conexao_divergente_nao_cria_destino(self):
        a = self.f.criar_legado()
        b = self.f.criar_legado(self.f.pasta / "b.db")
        destino = self.f.pasta / "backup.db"
        for caminho in (None, "", " "):
            with self.subTest(caminho=caminho), self.assertRaises(ValueError):
                self.f.migrar.criar_backup_sqlite(caminho, destino)
        with contextlib.closing(sqlite3.connect(b)) as conexao:
            with self.assertRaisesRegex(RuntimeError, "Identidade"):
                self.f.migrar.criar_backup_sqlite(a, destino, conexao_origem=conexao)
        self.assertFalse(destino.exists())


if __name__ == "__main__":
    unittest.main()

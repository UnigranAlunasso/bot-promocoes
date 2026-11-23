"""Revisão persistente: somente candidatos fictícios e SQLite temporário."""
import contextlib
import copy
import importlib
import io
import json
from pathlib import Path
import sqlite3
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import test_homologacao_coleta as fixtures
from suporte_publicacao_isolada import instalar_barreira


class RevisaoPersistenteTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HomologacaoColetaTest()
        self.f.setUp()  # Instala a barreira antes de importar a aplicação.
        self.addCleanup(self.f.doCleanups)
        self.m = importlib.import_module("revisao_manual")
        self.diretorio = self.f.raiz / "revisao_manual"
        self.oferta = dict(nome="Fone EXCLUSIVAMENTE FICTÍCIO", preco=100.0, moeda="BRL",
            product_id="MLB900001", item_id="MLB900002", vendedor=100,
            variacao={"id": None}, observado_em="2026-11-17T12:00:00+00:00",
            url="https://www.mercadolivre.com.br/p/MLB900001?wid=MLB900002")

    def abrir(self):
        return self.m.FilaRevisaoPersistente(self.diretorio)

    def test_contagem_transacional_de_fichas_apos_reabertura(self):
        primeira = self.abrir().adicionar_coleta(dict(ofertas=[self.oferta]), com_contagem=True)
        self.assertEqual(primeira["fichas"], dict(criadas=1, atualizadas=0, deduplicadas=0))
        mais_fresca = {**self.oferta, "observado_em": "2026-11-18T13:00:00+00:00"}
        segunda = self.abrir().adicionar_coleta(dict(ofertas=[self.oferta, mais_fresca, self.oferta]),
                                              com_contagem=True)
        self.assertEqual(segunda["ids"], primeira["ids"] * 3)
        self.assertEqual(segunda["fichas"], dict(criadas=0, atualizadas=1, deduplicadas=2))
        self.assertEqual(len(self.abrir().listar()), 1)

    def aprovar(self, fila, id):
        return fila.decidir(id, "APROVAR MANUALMENTE", contexto=fila.ficha(id)["contexto"],
            confirmacao=f"APROVAR MANUALMENTE {id}", conferencias={k: True for k in self.m.CONFERENCIAS},
            observacoes="Preço e vendedor conferidos apenas no exemplo fictício.")

    def test_fluxo_completo_reabre_link_e_decisao_sem_autorizar_publicacao(self):
        fila = self.abrir()
        id = fila.adicionar_coleta(dict(ofertas=[self.oferta]))[0]
        ficha = fila.ficha(id)
        fila.anexar_link_declarado(id, "https://meli.la/FICTICIO", contexto=ficha["contexto"],
                                 geracao_oficial_declarada=True)
        aprovada = self.aprovar(fila, id)
        del fila
        ficha = self.abrir().ficha(id)
        self.assertEqual(ficha, aprovada)
        self.assertEqual(ficha["afiliado"]["link_curto"], "https://meli.la/FICTICIO")
        self.assertEqual(ficha["oferta"]["url_original"], self.oferta["url"])
        self.assertFalse(ficha["publicacao_autorizada"])
        self.assertFalse(ficha["comercial_verificado"])
        self.assertFalse(ficha["afiliado"]["comissao_comprovada"])
        self.assertEqual(ficha["decisoes"][0]["oferta_revisada"]["preco"], 100)

    def test_saida_do_coletor_existente_e_importavel_sem_chamadas_adicionais(self):
        resultado = self.f.executar()  # Radar existente com MockTransport e token fictício.
        chamadas = len(self.f.chamadas)
        fila = self.abrir()
        ids = fila.adicionar_coleta(resultado)
        self.assertEqual(len(ids), 3)
        self.assertEqual(len(self.f.chamadas), chamadas)
        self.assertEqual(len(self.abrir().listar()), 3)

    def test_lista_estados_pendentes_aprovados_e_rejeitados(self):
        fila = self.abrir()
        ids = [fila.adicionar({**self.oferta, "item_id": f"MLB90000{n}"}) for n in range(3)]
        self.aprovar(fila, ids[0])
        fila.decidir(ids[1], "REJEITAR", contexto=fila.ficha(ids[1])["contexto"], confirmacao=f"REJEITAR {ids[1]}")
        for estado, id in (("APROVADO_MANUALMENTE", ids[0]), ("REJEITADO_MANUALMENTE", ids[1]),
                           (self.m.PENDENTE, ids[2])):
            self.assertEqual([f["id"] for f in self.abrir().listar(estado)], [id])

    def test_reimportacao_identica_nao_duplica_nem_apaga_decisao(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        ficha = self.aprovar(fila, id)
        self.assertEqual(self.abrir().adicionar(self.oferta), id)
        self.assertEqual(self.abrir().ficha(id), ficha)
        self.assertEqual(len(fila.listar()), 1)

    def test_nova_observacao_do_mesmo_anuncio_atualiza_sem_duplicar(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        self.aprovar(fila, id)
        nova = {**self.oferta, "preco": 90, "observado_em": "2026-11-18T13:00:00+00:00"}
        self.assertEqual(self.abrir().adicionar(nova), id)
        ficha = fila.ficha(id)
        self.assertEqual(ficha["estado"], self.m.PENDENTE)
        self.assertEqual(ficha["oferta"]["preco"], 90)
        self.assertEqual(len(ficha["decisoes"]), 1)
        self.assertEqual(len(fila.listar()), 1)

    def test_importacao_antiga_nao_reverte_preco_mais_recente(self):
        fila = self.abrir()
        id = fila.adicionar({**self.oferta, "preco": 90, "observado_em": "2026-11-18T13:00:00+00:00"})
        self.assertEqual(fila.adicionar(self.oferta), id)
        self.assertEqual(fila.ficha(id)["oferta"]["preco"], 90)

    def test_mesmo_anuncio_em_vendedores_ou_variacoes_diferentes_nao_se_mistura(self):
        fila = self.abrir()
        for oferta in (self.oferta, {**self.oferta, "vendedor": 101}, {**self.oferta, "variacao": {"id": 10}}):
            fila.adicionar(oferta)
        self.assertEqual(len(self.abrir().listar()), 3)

    def test_duas_telas_nao_aprovam_o_mesmo_contexto_duas_vezes(self):
        a, b = self.abrir(), self.abrir()
        id = a.adicionar(self.oferta)
        antiga = b.ficha(id)
        self.aprovar(a, id)
        with self.assertRaises(ValueError):
            b.decidir(id, "REJEITAR", contexto=antiga["contexto"], confirmacao=f"REJEITAR {id}")
        self.assertEqual(len(b.ficha(id)["decisoes"]), 1)

    def test_link_alterado_invalida_aprovacao_persistida(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        aprovada = self.aprovar(fila, id)
        fila.anexar_link_declarado(id, "https://meli.la/FICTICIO", contexto=aprovada["contexto"])
        ficha = self.abrir().ficha(id)
        self.assertEqual(ficha["estado"], self.m.PENDENTE)
        self.assertNotEqual(ficha["contexto"], aprovada["contexto"])
        self.assertEqual(ficha["decisoes"][0]["afiliado_revisado"], None)

    def test_link_de_outro_anuncio_nao_altera_registro(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        antes = fila.ficha(id)
        with self.assertRaises(ValueError):
            fila.anexar_link_declarado(id, "https://meli.la/FICTICIO", contexto=antes["contexto"],
                destino_observado="https://www.mercadolivre.com.br/p/MLB900001?wid=MLB900099")
        self.assertEqual(self.abrir().ficha(id), antes)

    def test_lote_invalido_faz_rollback_integral(self):
        fila = self.abrir()
        with self.assertRaises(ValueError):
            fila.adicionar_coleta(dict(ofertas=[self.oferta, {**self.oferta, "preco": -1}]))
        self.assertEqual(self.abrir().listar(), [])

    def test_gravacao_falha_preserva_decisao_anterior(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        antes = fila.ficha(id)
        with patch.object(fila._repositorio, "salvar", side_effect=sqlite3.OperationalError("falha fictícia")):
            with self.assertRaises(sqlite3.Error):
                self.aprovar(fila, id)
        self.assertEqual(self.abrir().ficha(id), antes)

    def test_concorrencia_na_importacao_nao_duplica(self):
        self.abrir()
        barreira = threading.Barrier(2)
        def importar():
            fila = self.abrir()
            barreira.wait(timeout=10)
            return fila.adicionar(self.oferta)
        with ThreadPoolExecutor(max_workers=2) as pool:
            tarefas = [pool.submit(importar) for _ in range(2)]
            ids = [t.result(timeout=15) for t in tarefas]
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(len(self.abrir().listar()), 1)

    def test_arquivo_existente_sem_marcador_nao_e_aberto(self):
        self.diretorio.mkdir()
        banco = self.diretorio / "revisao_manual.sqlite3"
        banco.write_bytes(b"conteudo-ficticio-nao-abrir")
        with patch("sqlite3.connect", side_effect=AssertionError("Banco desconhecido não deve abrir")):
            with self.assertRaises(ValueError):
                self.abrir()
        self.assertEqual(banco.read_bytes(), b"conteudo-ficticio-nao-abrir")

    def test_diretorio_operacional_ou_nome_ambiguo_rejeitado_antes_de_sqlite(self):
        for caminho in (self.f.raiz / "data", self.f.raiz / "outra-pasta", self.f.raiz / "data" / "revisao_manual"):
            with self.subTest(nome=caminho.name), patch("sqlite3.connect", side_effect=AssertionError("SQLite proibido")):
                with self.assertRaises(ValueError):
                    self.m.FilaRevisaoPersistente(caminho)

    def test_objeto_sqlite_inesperado_bloqueia_sem_gravar(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        with contextlib.closing(sqlite3.connect(self.diretorio / "revisao_manual.sqlite3")) as con:
            con.execute("CREATE TRIGGER inesperado AFTER UPDATE ON candidatos BEGIN SELECT 1; END")
            con.commit()
        with self.assertRaises(ValueError):
            self.aprovar(fila, id)

    def test_flags_externas_nao_viram_prova_apos_reabrir(self):
        fila = self.abrir()
        id = fila.adicionar({**self.oferta, "publicacao_autorizada": True, "grau_verificacao": "COMERCIAL_VERIFICADO",
                             "access_token": "credencial-apenas-ficticia", "evidencias": {"verificado": True}})
        ficha = self.aprovar(fila, id)
        self.assertEqual(self.abrir().ficha(id)["grau_verificacao"], "OBSERVADO")
        self.assertFalse(ficha["publicacao_autorizada"])
        self.assertNotIn("credencial-apenas-ficticia", json.dumps(ficha))

    def test_cli_importa_revisa_e_reabre_sem_publicacao(self):
        arquivo = self.f.raiz / "candidatos-ficticios.json"
        arquivo.write_text(json.dumps(dict(ofertas=[self.oferta])), encoding="utf-8")
        argumentos = ["--diretorio-revisao", str(self.diretorio), "--importar", str(arquivo)]
        entradas = ["ver 1", "link 1", "https://meli.la/FICTICIO", "GERADO_NA_FERRAMENTA_OFICIAL",
                    "", "APROVAR MANUALMENTE 1", *(["SIM"] * len(self.m.CONFERENCIAS)),
                    "Observação pública fictícia", "APROVAR MANUALMENTE 1", "sair"]
        with patch("builtins.input", side_effect=entradas), contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.m.main(argumentos), 0)
        self.assertIn("APROVADO_MANUALMENTE", saida.getvalue())
        with patch("builtins.input", side_effect=["listar aprovados", "ver 1", "sair"]), \
                contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.m.main(["--diretorio-revisao", str(self.diretorio)]), 0)
        self.assertIn("APROVADO_MANUALMENTE", saida.getvalue())
        self.assertEqual(self.abrir().ficha(1)["afiliado"]["link_curto"], "https://meli.la/FICTICIO")
        self.assertIn('"publicacao_autorizada": false', saida.getvalue())

    def test_cli_entrada_sensivel_e_erro_nao_sao_reimpressos(self):
        with patch("builtins.input", side_effect=["segredo-ficticio", "sair"]), \
                contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.m.main(["--diretorio-revisao", str(self.diretorio)]), 0)
        self.assertNotIn("segredo-ficticio", saida.getvalue())

    def test_duas_decisoes_concorrentes_consumem_uma_ficha(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        contexto = fila.ficha(id)["contexto"]
        barreira = threading.Barrier(2)
        def decidir():
            outra = self.abrir()
            barreira.wait(timeout=10)
            try:
                outra.decidir(id, "REJEITAR", contexto=contexto, confirmacao=f"REJEITAR {id}")
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            tarefas = [pool.submit(decidir) for _ in range(2)]
            self.assertEqual(sorted(t.result(timeout=15) for t in tarefas), [False, True])
        self.assertEqual(len(fila.ficha(id)["decisoes"]), 1)

    def test_recaptura_sem_mudanca_relevante_preserva_decisao_e_link(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        fila.anexar_link_declarado(id, "https://meli.la/FICTICIO", contexto=fila.ficha(id)["contexto"])
        self.aprovar(fila, id)
        fila.adicionar({**self.oferta, "observado_em": "2026-11-18T13:00:00+00:00"})
        ficha = self.abrir().ficha(id)
        self.assertEqual(ficha["estado"], "APROVADO_MANUALMENTE")
        self.assertEqual(ficha["afiliado"]["link_curto"], "https://meli.la/FICTICIO")

    def test_observacao_conflitante_no_mesmo_instante_nao_sobrescreve(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        with self.assertRaisesRegex(ValueError, "observacao_conflitante"):
            fila.adicionar({**self.oferta, "preco": 90})
        self.assertEqual(fila.ficha(id)["oferta"]["preco"], 100)

    def test_persistencia_funciona_em_wal(self):
        fila = self.abrir()
        with contextlib.closing(sqlite3.connect(self.diretorio / "revisao_manual.sqlite3")) as con:
            self.assertEqual(con.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        id = fila.adicionar(self.oferta)
        self.aprovar(fila, id)
        self.assertEqual(self.abrir().ficha(id)["estado"], "APROVADO_MANUALMENTE")

    def test_marcador_sem_banco_nao_recria_estado(self):
        self.diretorio.mkdir()
        (self.diretorio / ".revisao-manual-v1").write_bytes(b"BOT_PROMOCOES_REVISAO_MANUAL_V1\n")
        with patch("sqlite3.connect", side_effect=AssertionError("Não recriar banco perdido")):
            with self.assertRaises(ValueError):
                self.abrir()

    def test_bloqueia_persistencia_dentro_do_perfil_de_coleta(self):
        import types
        with patch.dict("sys.modules", {"perfil_coleta": types.SimpleNamespace(obter_perfil=lambda: object())}):
            with self.assertRaisesRegex(ValueError, "revisao_durante_coleta_bloqueada"):
                self.abrir()
        self.assertFalse(self.diretorio.exists())

    def test_importador_nao_abre_arquivos_operacionais_ou_journal(self):
        fila = self.abrir()
        for nome in (".env", ".env.oauth.estado.json", "coleta-token.json", "dados.sqlite3"):
            caminho = self.f.raiz / nome
            with self.subTest(nome=nome), patch.object(Path, "open", side_effect=AssertionError("Arquivo não deve abrir")):
                with self.assertRaises(ValueError):
                    self.m._importar_arquivo_publico(fila, str(caminho))

    def test_json_duplicado_nao_finito_ou_grande_nao_e_importado(self):
        fila = self.abrir()
        arquivo = self.f.raiz / "candidatos-invalidos.json"
        for conteudo in ('{"ofertas":[],"ofertas":[]}', '{"ofertas":[],"x":NaN}',
                         '{"ofertas":[],"x":1e999}', "x" * (1024 * 1024 + 1)):
            arquivo.write_text(conteudo, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.m._importar_arquivo_publico(fila, str(arquivo))
            self.assertEqual(fila.listar(), [])

    def test_mutacao_de_ficha_retornada_nao_muda_banco(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        ficha = self.aprovar(fila, id)
        ficha["oferta"]["preco"] = 1
        ficha["decisoes"].clear()
        self.assertEqual(fila.ficha(id)["oferta"]["preco"], 100)
        self.assertEqual(len(fila.ficha(id)["decisoes"]), 1)

    def test_cli_interrompida_antes_da_confirmacao_nao_aprova(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        entradas = ["APROVAR MANUALMENTE 1", *(["SIM"] * len(self.m.CONFERENCIAS)), "nota pública"]
        with patch("builtins.input", side_effect=[*entradas, KeyboardInterrupt()]), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.main(["--diretorio-revisao", str(self.diretorio)]), 2)
        self.assertEqual(fila.ficha(id)["estado"], self.m.PENDENTE)
        self.assertEqual(fila.ficha(id)["decisoes"], [])

    def test_json_utf8_com_bom_do_powershell_e_importado(self):
        arquivo = self.f.raiz / "candidatos-bom.json"
        arquivo.write_text(json.dumps(dict(ofertas=[self.oferta])), encoding="utf-8-sig")
        fila = self.abrir()
        self.assertEqual(self.m._importar_arquivo_publico(fila, str(arquivo)), [1])

    def test_link_alterado_exige_nova_decisao_apos_reabertura(self):
        fila = self.abrir()
        id = fila.adicionar(self.oferta)
        fila.anexar_link_declarado(id, "https://meli.la/FICTICIO", contexto=fila.ficha(id)["contexto"])
        aprovada = self.aprovar(fila, id)
        self.abrir().anexar_link_declarado(id, "https://meli.la/OUTRO_FICTICIO", contexto=aprovada["contexto"])
        self.assertEqual(fila.ficha(id)["estado"], self.m.PENDENTE)
        with self.assertRaises(ValueError):
            fila.decidir(id, "REJEITAR", contexto=aprovada["contexto"], confirmacao=f"REJEITAR {id}")

    def test_cli_rejeita_e_aguarda_com_confirmacao_individual(self):
        fila = self.abrir()
        fila.adicionar(self.oferta)
        for acao, estado in (("REJEITAR", "REJEITADO_MANUALMENTE"), ("AGUARDAR", self.m.PENDENTE)):
            with patch("builtins.input", side_effect=[f"{acao} 1", "nota pública", f"{acao} 1", "sair"]), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(self.m.main(["--diretorio-revisao", str(self.diretorio)]), 0)
            self.assertEqual(fila.ficha(1)["estado"], estado)

    def test_hardlink_para_banco_nao_e_aberto(self):
        self.diretorio.mkdir()
        origem = self.f.raiz / "arquivo-sintetico-nao-abrir.sqlite3"
        origem.write_bytes(b"somente-ficticio")
        os.link(origem, self.diretorio / "revisao_manual.sqlite3")
        with patch("sqlite3.connect", side_effect=AssertionError("Não abrir hardlink")):
            with self.assertRaises(ValueError):
                self.abrir()


class ReinicioProcessoRevisaoTest(unittest.TestCase):
    def test_duas_execucoes_cli_recuperam_ficha_link_e_decisao(self):
        # Barreira já existente para filhos controlados: sem rede, bancos
        # externos ou ambiente herdado. Não inicia processos operacionais.
        with tempfile.TemporaryDirectory(prefix="bot-revisao-processo-") as pasta:
            raiz = Path(pasta)
            ambiente = {"BOT_PROMOCOES_CAMINHO_BANCO": str(raiz / "nunca-operacional.sqlite3"),
                        "PYTHON_DOTENV_DISABLED": "1"}
            with patch.dict(os.environ, ambiente, clear=True), instalar_barreira(raiz, permitir_filhos=True):
                arquivo = raiz / "candidatos-processo.json"
                arquivo.write_text(json.dumps(dict(ofertas=[dict(nome="FICTÍCIO", preco=100, moeda="BRL",
                    product_id="MLB900001", item_id="MLB900002", vendedor=100,
                    observado_em="2026-11-17T12:00:00+00:00")])), encoding="utf-8")
                codigo = (f"import sys; sys.path.insert(0, {str(Path(__file__).resolve().parents[1] / 'app')!r}); "
                          "import revisao_manual; sys.exit(revisao_manual.main(sys.argv[1:]))")
                comando = [sys.executable, "-B", "-c", codigo, "--diretorio-revisao", str(raiz / "revisao_manual")]
                entradas = "\n".join(["link 1", "https://meli.la/FICTICIO", "GERADO_NA_FERRAMENTA_OFICIAL", "",
                    "APROVAR MANUALMENTE 1", *("SIM" for _ in range(6)), "nota pública fictícia",
                    "APROVAR MANUALMENTE 1", "sair", ""])
                primeiro = subprocess.run([*comando, "--importar", str(arquivo)], input=entradas,
                    text=True, encoding="utf-8", errors="strict", capture_output=True, env=ambiente, timeout=30)
                self.assertEqual(primeiro.returncode, 0, primeiro.stdout + primeiro.stderr)
                segundo = subprocess.run(comando, input="listar aprovados\nver 1\nsair\n", text=True,
                    encoding="utf-8", errors="strict", capture_output=True, env=ambiente, timeout=30)
                self.assertEqual(segundo.returncode, 0, segundo.stdout + segundo.stderr)
                self.assertIn("APROVADO_MANUALMENTE", segundo.stdout)
                self.assertIn("https://meli.la/FICTICIO", segundo.stdout)
                self.assertIn('"publicacao_autorizada": false', segundo.stdout)


if __name__ == "__main__":
    unittest.main()

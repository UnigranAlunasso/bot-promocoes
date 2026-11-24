"""Recepção persistente usando somente SQLite temporário e eventos fictícios."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import importlib
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from suporte_publicacao_isolada import instalar_barreira


class PersistenciaEventosTest(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(instalar_barreira(self.raiz).close)
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "app"), *sys.path]))
        self.modulo = importlib.import_module("persistencia_eventos")
        self.diretorio = self.raiz / "plano_b_eventos"
        self.banco = self.diretorio / "eventos.sqlite3"
        self.fontes = [("telegram", -100001), ("feed_parceiro", "fonte-1")]
        self.chave = ("telegram", -100001, 10)
        self.evento = dict(plataforma=self.chave[0], fonte_id=self.chave[1], mensagem_id=self.chave[2],
                          instante="2026-11-18T10:00:00-04:00",
                          oferta=dict(nome="Fone fictício", preco=100, moeda="BRL",
                                      url="https://www.mercadolivre.com.br/p/MLB100?wid=MLB200&utm_source=REMOVER"))

    def abrir(self, **opcoes):
        return self.modulo.ReceptorOfertasPersistente(self.diretorio, self.fontes, **opcoes)

    def test_reinicio_deduplicacao_hash_e_pendencia_sem_ficha(self):
        receptor = self.abrir()
        with patch.object(receptor._fila, "adicionar_coleta", side_effect=AssertionError) as importar:
            primeiro = receptor.receber(self.evento)
        importar.assert_not_called()
        self.assertEqual((primeiro["estado"], primeiro["codigo"]), ("PENDENTE", "importacao_persistente_pendente"))
        self.assertEqual(primeiro["instante"], "2026-11-18T14:00:00+00:00")
        self.assertNotIn("REMOVER", repr(primeiro))
        reaberto = self.abrir()
        self.assertEqual(reaberto.receber(self.evento), dict(primeiro, repetida=True))
        self.assertEqual(reaberto.consultar(*self.chave), primeiro)
        self.assertEqual(reaberto.fichas(), [])
        for campo in ("publicacao_autorizada", "comissao_comprovada", "comercial_verificado"):
            self.assertIs(primeiro[campo], False)
        pendente, = reaberto.pendencias()
        self.assertEqual((pendente["fonte_id"], pendente["mensagem_id"]), self.chave[1:])
        with closing(sqlite3.connect(self.banco)) as con:
            self.assertEqual(con.execute("SELECT length(assinatura) FROM eventos").fetchone(), (32,))
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("INSERT INTO eventos SELECT * FROM eventos")

    def test_texto_sem_payload_bruto_e_alteracao_preserva_original(self):
        evento = {k: v for k, v in self.evento.items() if k != "oferta"}
        texto = "Fone fictício\nR$ 100\nhttps://meli.la/Ficticio?utm_source=REMOVER"
        evento["texto"] = texto
        original = self.abrir().receber_texto(evento)
        self.assertEqual(original["codigo"], "link_curto_nao_resolvido")
        self.assertEqual(original["interpretacao"]["url_principal"], "https://meli.la/Ficticio")
        self.assertNotIn("REMOVER", repr(original))
        receptor = self.abrir()
        editado = dict(evento, texto=texto.replace("100", "101"))
        self.assertEqual(receptor.receber_texto(editado)["codigo"], "mensagem_conflitante")
        self.assertEqual(receptor.consultar(*self.chave), original)
        self.assertNotIn(b"REMOVER", self.banco.read_bytes())

    def test_concorrencia_na_abertura_e_na_gravacao(self):
        partida = Barrier(4)

        def gravar():
            partida.wait(timeout=10)
            return self.abrir().receber(self.evento)

        with ThreadPoolExecutor(max_workers=4) as executor:
            resultados = [f.result() for f in [executor.submit(gravar) for _ in range(4)]]
        self.assertTrue(all(r["codigo"] == "importacao_persistente_pendente" for r in resultados))
        self.assertEqual(sum(r.get("repetida", False) for r in resultados), 3)
        self.assertEqual(len(self.abrir().pendencias()), 1)

    def test_rollback_apos_insert_e_recuperacao(self):
        receptor = self.abrir()
        transacao = receptor._transacao

        @contextmanager
        def falhar(**opcoes):
            with transacao(**opcoes) as con:
                yield con
                raise sqlite3.OperationalError("DETALHE_PRIVADO")

        with patch.object(receptor, "_transacao", falhar):
            resultado = receptor.receber(self.evento)
        self.assertEqual(resultado["codigo"], "persistencia_nao_confirmada")
        self.assertNotIn("DETALHE_PRIVADO", repr(resultado))
        novo = self.abrir()
        self.assertIsNone(novo.consultar(*self.chave))
        self.assertEqual(novo.receber(self.evento)["codigo"], "importacao_persistente_pendente")

    def test_confirmacao_perdida_depois_do_commit(self):
        receptor = self.abrir()
        transacao = receptor._transacao

        @contextmanager
        def falhar(**opcoes):
            with transacao(**opcoes) as con:
                yield con
            raise sqlite3.OperationalError("DETALHE_PRIVADO")

        with patch.object(receptor, "_transacao", falhar):
            self.assertEqual(receptor.receber(self.evento)["codigo"], "persistencia_nao_confirmada")
        novo = self.abrir()
        self.assertTrue(novo.receber(self.evento)["repetida"])
        self.assertEqual(len(novo.pendencias()), 1)

    def test_falha_de_processamento_persiste_sem_importar_no_replay(self):
        base = importlib.import_module("receptor_ofertas")
        with patch.object(base, "adaptar_oferta_externa", side_effect=RuntimeError("DETALHE_PRIVADO")) as adaptar:
            primeiro = self.abrir().receber(self.evento)
            replay = self.abrir().receber(self.evento)
            adaptar.assert_called_once()
        self.assertEqual(primeiro["codigo"], "adaptacao_nao_confirmada")
        self.assertEqual(replay, dict(primeiro, repetida=True))
        self.assertNotIn(b"DETALHE_PRIVADO", self.banco.read_bytes())

    def test_limite_identidades_distintas_e_filtro_de_fonte(self):
        parceiro = dict(self.evento, plataforma="feed_parceiro", fonte_id="fonte-1", mensagem_id="10")
        self.abrir(limite_eventos=1).receber(self.evento)
        self.assertEqual(self.abrir(limite_eventos=1).receber(parceiro)["codigo"], "limite_eventos_atingido")
        self.assertTrue(self.abrir(limite_eventos=1).receber(self.evento)["repetida"])
        self.assertEqual(self.abrir(limite_eventos=2).receber(parceiro)["codigo"], "importacao_persistente_pendente")
        limitado = self.modulo.ReceptorOfertasPersistente(self.diretorio, [self.fontes[1]])
        self.assertIsNone(limitado.consultar(*self.chave))
        pendente, = limitado.pendencias()
        self.assertEqual(pendente["mensagem_id"], "10")

    def test_evitar_bancos_existentes_e_recuperar_criacao_interrompida(self):
        classe = self.modulo.ReceptorOfertasPersistente
        for pasta in ("data", "radar_autonomo", "revisao_manual"):
            with self.assertRaisesRegex(ValueError, "diretorio_deve_ser_exclusivo"):
                classe(self.raiz / pasta / "plano_b_eventos", self.fontes)
            self.assertFalse((self.raiz / pasta).exists())
        self.diretorio.mkdir()
        with closing(sqlite3.connect(self.banco)) as con, con:
            con.execute("CREATE TABLE outro (dado TEXT)")
        original = self.banco.read_bytes()
        with patch.object(self.modulo.sqlite3, "connect", side_effect=AssertionError) as conectar:
            with self.assertRaisesRegex(ValueError, "banco_eventos_incompativel"):
                self.abrir()
            conectar.assert_not_called()
        self.assertEqual(self.banco.read_bytes(), original)
        self.banco.write_bytes(b"")
        self.assertEqual(self.abrir().pendencias(), [])

    def test_nao_persiste_segredo_em_titulo_estruturado(self):
        alterado = dict(self.evento, oferta=dict(self.evento["oferta"], nome="Senha: SEGREDO_FICTICIO"))
        resultado = self.abrir().receber(alterado)
        self.assertEqual(resultado["codigo"], "dados_sensiveis_detectados")
        self.assertNotIn("SEGREDO_FICTICIO", repr(self.abrir().consultar(*self.chave)))
        self.assertNotIn(b"SEGREDO_FICTICIO", self.banco.read_bytes())

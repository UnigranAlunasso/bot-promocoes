import contextlib
import io
import importlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import types
import unittest

from pathlib import Path
from unittest.mock import patch
from suporte_publicacao_isolada import instalar_barreira, resposta_ml_publicacao_legada, preparar_oauth_isolado


ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"

if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))


MENSAGEM = (
    "Oferta validada para teste controlado. "
    "https://meli.la/oferta-segura"
)

URL_AFILIADO = "https://meli.la/oferta-segura"

AMBIENTE_TESTE = {
    "MERCADO_LIVRE_ACCESS_TOKEN": "token-ml-unitario",
    "MODO_SIMULACAO": "false",
    "PUBLICACAO_ATIVA": "true",
    "ML_TELEGRAM_AUTORIZADO": "true",
    "TELEGRAM_CHAT_ID_AUTORIZADO": "chat-teste",
    "WHATSAPP_GRUPO_AUTORIZADO": "grupo-teste",
    "WHATSAPP_PUBLICACAO_ATIVA": "true",
    "WHATSAPP_MODO_SIMULACAO": "false",
    "DOMINIOS_AFILIADOS_PERMITIDOS": "meli.la",
    "MAX_PUBLICACOES_HORA": "8",
}


def _dotenv_falso():
    modulo = types.ModuleType("dotenv")
    modulo.load_dotenv = lambda *args, **kwargs: False
    modulo.set_key = lambda *args, **kwargs: None
    return modulo


def _httpx_falso():
    modulo = types.ModuleType("httpx")
    modulo.TimeoutException = type("TimeoutException", (Exception,), {})
    modulo.RequestError = type("RequestError", (Exception,), {})
    def bloquear(*args, **kwargs):
        raise AssertionError("HTTP deve ser simulado explicitamente no teste")
    modulo.post = bloquear
    modulo.get = resposta_ml_publicacao_legada
    return modulo


def _criar_fila(caminho, quantidade=3):
    conexao = sqlite3.connect(caminho)

    try:
        conexao.execute("""
            CREATE TABLE fila_publicacao (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fonte TEXT,
                categoria TEXT,
                termo TEXT,
                item_id TEXT NOT NULL,
                product_id TEXT,
                produto TEXT NOT NULL,
                preco REAL NOT NULL,
                status TEXT NOT NULL,
                affiliate_url TEXT,
                mensagem_final TEXT,
                affiliate_url_verificada INTEGER DEFAULT 0,
                affiliate_url_verificada_em DATETIME,
                affiliate_product_id TEXT,
                affiliate_item_id TEXT,
                affiliate_url_destino TEXT,
                affiliate_verificacao_modo TEXT,
                data_operacional TEXT,
                trend_score REAL,
                deal_score REAL,
                confianca REAL,
                opportunity_score REAL,
                origem_oportunidade TEXT,
                carryover_de_id INTEGER,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                copy_gerada_em DATETIME, copy_editada_em DATETIME,
                affiliate_social_destino TEXT,
                oferta_valida INTEGER DEFAULT 0, oferta_revalidada_em DATETIME,
                titulo_ia TEXT, titulo_ia_provedor TEXT, titulo_manual TEXT,
                titulo_final TEXT, titulo_origem TEXT, titulo_gerado_em DATETIME,
                titulo_editado_em DATETIME
            )
        """)

        for numero in range(1, quantidade + 1):
            item_id = f"MLB{455 + numero}"
            origem = (
                "https://www.mercadolivre.com.br/p/MLB123?"
                f"wid={item_id}&pdp_filters=item_id%3A{item_id}&"
                "offer_type=BEST_PRICE"
            )
            conexao.execute("""
                INSERT INTO fila_publicacao (
                    item_id,
                    product_id,
                    produto,
                    preco,
                    status,
                    affiliate_url,
                    mensagem_final,
                    affiliate_url_verificada,
                    affiliate_url_verificada_em,
                    affiliate_product_id,
                    affiliate_item_id,
                    affiliate_url_destino,
                    affiliate_verificacao_modo,
                    data_operacional
                )
                VALUES (?, 'MLB123', ?, 100.0, 'mensagem_pronta', ?, ?, 1,
                        CURRENT_TIMESTAMP, 'MLB123', ?, ?,
                        'gerador_edge+origin_item_exato+best_price',
                        '2026-11-10')
            """, (
                item_id,
                f"Produto teste {numero}",
                URL_AFILIADO,
                MENSAGEM,
                item_id,
                origem,
            ))

        conexao.commit()

    finally:
        conexao.close()


class PublicacaoAtomicaTest(unittest.TestCase):
    def setUp(self):
        self.ambiente = patch.dict(
            os.environ,
            AMBIENTE_TESTE,
            clear=True,
        )
        self.ambiente.start()
        self.addCleanup(self.ambiente.stop)

        self.temporario = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporario.cleanup)
        self.banco = str(Path(self.temporario.name) / "publicacao.db")
        os.environ["BOT_PROMOCOES_CAMINHO_BANCO"] = self.banco
        self.addCleanup(instalar_barreira(self.temporario.name, permitir_filhos=True).close)
        _criar_fila(self.banco)

        for nome in (
            "seguranca_publicacao",
            "publicador_telegram",
            "enviar_wpp",
            "afiliado",
            "desempenho",
            "fila_publicacao",
            "revalidar_oferta",
            "renovar_token",
        ):
            sys.modules.pop(nome, None)

        self.modulos_falsos = patch.dict(
            sys.modules,
            {"dotenv": _dotenv_falso(), "httpx": _httpx_falso()},
        )
        self.modulos_falsos.start()
        self.addCleanup(self.modulos_falsos.stop)
        self.addCleanup(preparar_oauth_isolado(self.temporario.name).close)

        self.seguranca = importlib.import_module("seguranca_publicacao")
        self.seguranca.CAMINHO_BANCO = self.banco
        self.seguranca.aplicar_migracao_publicacao()
        self.seguranca.garantir_tabelas_seguranca()
        self.terminal_interativo = patch.object(
            self.seguranca,
            "_terminal_interativo",
            return_value=True,
        )
        self.entrada_humana = patch(
            "builtins.input",
            return_value="PUBLICAR",
        )
        self.terminal_interativo.start()
        self.entrada_humana.start()
        self.addCleanup(self.entrada_humana.stop)
        self.addCleanup(self.terminal_interativo.stop)

    def _controle(self, fila_id=1, canal="telegram", destino="chat-teste"):
        conexao = sqlite3.connect(self.banco)

        try:
            return conexao.execute("""
                SELECT estado, token_hash, tentativas
                FROM controle_publicacao
                WHERE fila_id = ?
                  AND canal = ?
                  AND destino = ?
            """, (fila_id, canal, destino)).fetchone()

        finally:
            conexao.close()

    def _reservar(self, fila_id=1, canal="telegram", destino="chat-teste"):
        return self.seguranca.reservar_publicacao(
            fila_id=fila_id,
            canal=canal,
            destino=destino,
            mensagem=MENSAGEM,
        )

    def test_reserva_exige_confirmacao_interativa_sem_bypass(self):
        with patch.object(
            self.seguranca,
            "_terminal_interativo",
            return_value=False,
        ):
            reservado, motivo, token = self._reservar()

        self.assertFalse(reservado)
        self.assertIsNone(token)
        self.assertIn("interativo", motivo.lower())
        self.assertIsNone(self._controle())

        with self.assertRaises(TypeError):
            self.seguranca.reservar_publicacao(
                1,
                "telegram",
                "chat-teste",
                MENSAGEM,
                confirmado=True,
            )

    def test_confirmacao_e_persistida_com_a_reserva_e_vinculada_a_mensagem(self):
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            reservado, _, token = self._reservar()

        self.assertTrue(reservado)
        texto = saida.getvalue()
        self.assertIn("Produto teste 1", texto)
        self.assertIn(MENSAGEM, texto)
        self.assertNotIn(token, texto)

        conexao = sqlite3.connect(self.banco)
        try:
            confirmacao = conexao.execute("""
                SELECT confirmacao_hash, confirmado_humanamente_em
                FROM controle_publicacao
                WHERE fila_id = 1 AND canal = 'telegram'
                  AND destino = 'chat-teste'
            """).fetchone()
        finally:
            conexao.close()

        self.assertIsNotNone(confirmacao[0])
        self.assertIsNotNone(confirmacao[1])
        self.assertEqual(
            confirmacao[0],
            self.seguranca._hash_confirmacao_humana(
                1,
                "telegram",
                "chat-teste",
                self.seguranca.gerar_hash_mensagem(MENSAGEM),
            ),
        )

        conexao = sqlite3.connect(self.banco)
        try:
            colunas = {
                linha[1]
                for linha in conexao.execute(
                    "PRAGMA table_info(controle_publicacao)"
                )
            }
        finally:
            conexao.close()
        self.assertNotIn("frase_confirmacao", colunas)
        self.assertNotIn("operador", colunas)

    def test_confirmacao_invalida_ou_eof_nao_cria_reserva(self):
        for resposta in ("PUBLICAR AGORA", EOFError()):
            with patch("builtins.input", side_effect=resposta):
                reservado, motivo, token = self._reservar()
            self.assertFalse(reservado)
            self.assertIsNone(token)
            self.assertIn("confirmação humana", motivo.lower())
            self.assertIsNone(self._controle())

    @contextlib.contextmanager
    def _bloqueio(self, fila_id=1, canal="telegram", destino="chat-teste"):
        bloqueio = self.seguranca.adquirir_bloqueio_publicacao(
            fila_id,
            canal,
            destino,
        )
        try:
            yield bloqueio
        finally:
            bloqueio.liberar()

    def test_migracao_preserva_envio_historico_como_confirmado(self):
        conexao = sqlite3.connect(self.banco)

        try:
            conexao.execute("DROP TABLE controle_publicacao")
            conexao.execute("""
                INSERT INTO publicacoes_enviadas (
                    fila_id, canal, destino, hash_mensagem, mensagem_id
                )
                VALUES (1, 'telegram', 'historico', 'hash-historico', '42')
            """)
            conexao.commit()

        finally:
            conexao.close()

        self.seguranca.aplicar_migracao_publicacao()

        self.assertEqual(
            self._controle(1, "telegram", "historico")[0],
            "confirmada",
        )

    def test_reserva_duplicada_usa_token_hash_e_bloqueia_segunda(self):
        primeira, _, token = self._reservar()
        segunda, motivo, segundo_token = self._reservar()

        self.assertTrue(primeira)
        self.assertFalse(segunda)
        self.assertIsNone(segundo_token)
        self.assertIn("reserva", motivo.lower())

        estado, token_hash, tentativas = self._controle()
        self.assertEqual(estado, "reservada")
        self.assertNotEqual(token_hash, token)
        self.assertEqual(tentativas, 1)

    def test_limite_horario_inclui_reserva(self):
        with patch.dict(os.environ, {"MAX_PUBLICACOES_HORA": "1"}):
            primeira, _, _ = self._reservar(1)
            segunda, motivo, _ = self._reservar(2)

        self.assertTrue(primeira)
        self.assertFalse(segunda)
        self.assertIn("Limite", motivo)

    def test_cancelamento_invalida_token_e_exige_nova_reserva(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)

        cancelado, _ = self.seguranca.cancelar_reserva_publicacao(
            fila_id=1,
            canal="telegram",
            destino="chat-teste",
            token_reserva=token,
            motivo="Falha comprovada antes do envio.",
            mensagem=MENSAGEM,
        )

        self.assertTrue(cancelado)
        self.assertEqual(self._controle()[0], "cancelada_sem_envio")
        self.assertIsNone(self._controle()[1])

        iniciou, _ = self.seguranca.iniciar_envio_publicacao(
            1,
            "telegram",
            "chat-teste",
            token,
            MENSAGEM,
        )
        self.assertFalse(iniciou)

        reservado_novamente, _, novo_token = self._reservar()
        self.assertTrue(reservado_novamente)
        self.assertNotEqual(novo_token, token)
        self.assertEqual(self._controle()[2], 2)

    def test_falha_durante_envio_fica_incerta_e_nao_reenvia(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)

        with self._bloqueio() as bloqueio:
            iniciou, _ = self.seguranca.iniciar_envio_publicacao(
                1, "telegram", "chat-teste", token, MENSAGEM, bloqueio
            )
            self.assertTrue(iniciou)

            incerta, _ = self.seguranca.marcar_publicacao_incerta(
                1,
                "telegram",
                "chat-teste",
                token,
                "Timeout depois do início do envio.",
                MENSAGEM,
                bloqueio,
            )
            self.assertTrue(incerta)
        self.assertEqual(self._controle()[0], "incerta")

        reservado_novamente, motivo, _ = self._reservar()
        self.assertFalse(reservado_novamente)
        self.assertIn("incerto", motivo.lower())

    def test_reconciliacao_pos_aceitacao_externa_sem_gravacao_bloqueia(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)
        with self._bloqueio() as bloqueio:
            iniciou, _ = self.seguranca.iniciar_envio_publicacao(
                1, "telegram", "chat-teste", token, MENSAGEM, bloqueio
            )
            self.assertTrue(iniciou)

        # Simula serviço externo aceitando a mensagem seguido de queda antes
        # de qualquer confirmação local: não há chamada externa neste teste.
        ok, _, resumo = self.seguranca.reconciliar_publicacoes_interrompidas(0)
        self.assertTrue(ok)
        self.assertEqual(resumo["envios_incerto"], 1)
        self.assertEqual(self._controle()[0], "incerta")

        conexao = sqlite3.connect(self.banco)
        try:
            self.assertEqual(
                conexao.execute("SELECT COUNT(*) FROM publicacoes_enviadas").fetchone()[0],
                0,
            )
        finally:
            conexao.close()

    def test_incerteza_so_e_liberada_por_reconciliacao_humana_explicita(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)
        with self._bloqueio() as bloqueio:
            iniciou, _ = self.seguranca.iniciar_envio_publicacao(
                1, "telegram", "chat-teste", token, MENSAGEM, bloqueio
            )
            self.assertTrue(iniciou)
            incerta, _ = self.seguranca.marcar_publicacao_incerta(
                1,
                "telegram",
                "chat-teste",
                token,
                "Resultado não confirmado.",
                MENSAGEM,
                bloqueio,
            )
            self.assertTrue(incerta)

        liberada, _ = self.seguranca.reconciliar_publicacao_incerta(
            1,
            "telegram",
            "chat-teste",
            "liberar_nova_tentativa",
            "INCORRETA",
            "Operador verificou que não houve envio.",
            MENSAGEM,
        )
        self.assertFalse(liberada)
        self.assertEqual(self._controle()[0], "incerta")

        liberada, _ = self.seguranca.reconciliar_publicacao_incerta(
            1,
            "telegram",
            "chat-teste",
            "liberar_nova_tentativa",
            "LIBERAR_INCERTA",
            "Operador verificou que não houve envio.",
            MENSAGEM,
        )
        self.assertTrue(liberada)
        self.assertEqual(self._controle()[0], "cancelada_sem_envio")

    def test_recuperacao_cancela_reserva_antiga_sem_iniciar_envio(self):
        reservado, _, _ = self._reservar()
        self.assertTrue(reservado)

        ok, _, resumo = self.seguranca.reconciliar_publicacoes_interrompidas(0)
        self.assertTrue(ok)
        self.assertEqual(resumo["reservadas_canceladas"], 1)
        self.assertEqual(self._controle()[0], "cancelada_sem_envio")

    def test_confirmacao_atomica_atualiza_envio_e_fila(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)
        with self._bloqueio() as bloqueio:
            iniciou, _ = self.seguranca.iniciar_envio_publicacao(
                1, "telegram", "chat-teste", token, MENSAGEM, bloqueio
            )
            self.assertTrue(iniciou)

            confirmado, _ = self.seguranca.confirmar_publicacao(
                1,
                "telegram",
                "chat-teste",
                token,
                MENSAGEM,
                "123",
                bloqueio,
            )
            self.assertTrue(confirmado)
        self.assertEqual(self._controle()[0], "confirmada")

        conexao = sqlite3.connect(self.banco)
        try:
            status = conexao.execute(
                "SELECT status FROM fila_publicacao WHERE id = 1"
            ).fetchone()[0]
            enviados = conexao.execute(
                "SELECT COUNT(*) FROM publicacoes_enviadas"
            ).fetchone()[0]
        finally:
            conexao.close()

        self.assertEqual(status, "publicado")
        self.assertEqual(enviados, 1)
        self.assertTrue(self.seguranca.ja_foi_publicado(1, "telegram", "chat-teste"))

    def test_validacao_de_afiliado_e_preservada_na_reserva(self):
        conexao = sqlite3.connect(self.banco)
        try:
            conexao.execute("""
                UPDATE fila_publicacao
                SET affiliate_url_verificada = 0
                WHERE id = 1
            """)
            conexao.commit()
        finally:
            conexao.close()

        reservado, motivo, token = self._reservar()
        self.assertFalse(reservado)
        self.assertIsNone(token)
        self.assertIn("affiliate_url_verificada", motivo)
        self.assertIsNone(self._controle())

    def test_fila_usa_indice_unico_para_mesmo_item_no_dia(self):
        fila = importlib.import_module("fila_publicacao")

        with tempfile.TemporaryDirectory(dir=self.temporario.name) as diretorio:
            fila.CAMINHO_BANCO = str(Path(diretorio) / "fila.db")
            _criar_fila(fila.CAMINHO_BANCO, quantidade=0)
            caminho_original = self.seguranca.CAMINHO_BANCO
            self.seguranca.CAMINHO_BANCO = fila.CAMINHO_BANCO
            self.seguranca.aplicar_migracao_publicacao()
            self.seguranca.CAMINHO_BANCO = caminho_original

            parametros = dict(
                categoria="teste",
                termo="teste",
                product_id="MLB123",
                item_id="MLB456",
                produto="Produto teste",
                preco=100.0,
                trend_score=1.0,
                deal_score=1.0,
                confianca=1.0,
                opportunity_score=1.0,
                data_operacional="2026-11-10",
            )

            self.assertTrue(
                fila.salvar_candidato_fila(**parametros)
            )
            self.assertFalse(
                fila.salvar_candidato_fila(**parametros)
            )

            conexao = sqlite3.connect(fila.CAMINHO_BANCO)
            try:
                quantidade = conexao.execute(
                    "SELECT COUNT(*) FROM fila_publicacao"
                ).fetchone()[0]
            finally:
                conexao.close()

            self.assertEqual(quantidade, 1)

    def test_concorrencia_entre_processos_cria_apenas_uma_reserva(self):
        inicio = Path(self.temporario.name) / "iniciar-concorrencia"
        codigo = """
import importlib
import os
import sys
import time
import types

app, banco, inicio = sys.argv[1:]
sys.path.insert(0, app)
dotenv = types.ModuleType('dotenv')
dotenv.load_dotenv = lambda *args, **kwargs: False
sys.modules['dotenv'] = dotenv
os.environ.update({
    'MODO_SIMULACAO': 'false',
    'PUBLICACAO_ATIVA': 'true',
    'ML_TELEGRAM_AUTORIZADO': 'true',
    'TELEGRAM_CHAT_ID_AUTORIZADO': 'chat-teste',
    'DOMINIOS_AFILIADOS_PERMITIDOS': 'meli.la',
    'MAX_PUBLICACOES_HORA': '8',
})
limite = time.monotonic() + 5
while not os.path.exists(inicio) and time.monotonic() < limite:
    time.sleep(0.01)
seguranca = importlib.import_module('seguranca_publicacao')
seguranca.CAMINHO_BANCO = banco
seguranca._terminal_interativo = lambda: True
import builtins
builtins.input = lambda *_: 'PUBLICAR'
ok, _, _ = seguranca.reservar_publicacao(
    1, 'telegram', 'chat-teste',
    'Oferta validada para teste controlado. https://meli.la/oferta-segura'
)
raise SystemExit(0 if ok else 2)
"""
        ambiente = dict(os.environ)
        processos = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    codigo,
                    str(APP),
                    self.banco,
                    str(inicio),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=ambiente,
            )
            for _ in range(2)
        ]

        time.sleep(0.1)
        inicio.touch()
        resultados = [processo.wait(timeout=10) for processo in processos]

        self.assertEqual(sorted(resultados), [0, 2])
        self.assertEqual(self._controle()[0], "reservada")

    def test_publicador_telegram_simulado_preserva_confirmacao_humana(self):
        telegram = importlib.import_module("publicador_telegram")
        telegram.CAMINHO_BANCO = self.banco

        promocao = (
            1,
            "categoria",
            "Produto teste",
            100.0,
            1.0,
            URL_AFILIADO,
            MENSAGEM,
            "mensagem_pronta",
        )

        with contextlib.redirect_stdout(io.StringIO()), patch.object(
            telegram, "enviar_para_telegram"
        ) as enviar, patch("builtins.input", return_value="CANCELAR"):
            self.assertFalse(telegram.publicar(promocao))

        enviar.assert_not_called()
        self.assertIsNone(self._controle())

        with contextlib.redirect_stdout(io.StringIO()), patch.object(
            telegram,
            "enviar_para_telegram",
            return_value={"message_id": 99},
        ) as enviar, patch.object(
            telegram,
            "registrar_publicacao",
            return_value=(True, "OK"),
        ), patch("builtins.input", return_value="PUBLICAR"):
            self.assertTrue(telegram.publicar(promocao))

        enviar.assert_called_once()
        self.assertEqual(enviar.call_args.args, (MENSAGEM,))
        self.assertEqual(enviar.call_args.kwargs["fila_id"], 1)
        self.assertEqual(self._controle()[0], "confirmada")

    def test_whatsapp_bloqueado_nao_abre_edge_em_simulacao_ou_oferta_invalida(self):
        whatsapp = importlib.import_module("enviar_wpp")
        whatsapp.DB_PATH = self.banco
        whatsapp.GRUPO_AUTORIZADO = "grupo-teste"

        promocao = (1, "Produto teste", URL_AFILIADO, MENSAGEM, "mensagem_pronta")

        with contextlib.redirect_stdout(io.StringIO()), patch.object(
            whatsapp, "abrir_whatsapp"
        ) as abrir:
            with patch.object(whatsapp, "whatsapp_modo_simulacao", return_value=True):
                self.assertTrue(whatsapp.processar_whatsapp(promocao))

            promocao_invalida = (1, "Produto teste", "", MENSAGEM, "mensagem_pronta")
            with patch.object(whatsapp, "whatsapp_modo_simulacao", return_value=False), patch.object(
                whatsapp, "whatsapp_publicacao_ativa", return_value=True
            ):
                self.assertFalse(whatsapp.processar_whatsapp(promocao_invalida))

        abrir.assert_not_called()

    def test_whatsapp_simulado_confirma_com_reserva_antes_do_enter(self):
        whatsapp = importlib.import_module("enviar_wpp")
        whatsapp.DB_PATH = self.banco
        whatsapp.GRUPO_AUTORIZADO = "grupo-teste"
        promocao = (1, "Produto teste", URL_AFILIADO, MENSAGEM, "mensagem_pronta")

        with contextlib.redirect_stdout(io.StringIO()), patch.object(
            whatsapp, "abrir_whatsapp", return_value=(object(), object(), 1, None)
        ), patch.object(
            whatsapp, "esperar_interface", return_value=(True, "OK")
        ), patch.object(whatsapp, "buscar_grupo", return_value=(True, "OK")), patch.object(
            whatsapp, "preparar_mensagem", return_value=(True, "OK")
        ), patch.object(whatsapp, "validar_mensagem_preparada", return_value=(True, "OK")), patch.object(
            whatsapp, "enviar_mensagem_preparada", return_value=(True, "OK")
        ), patch.object(whatsapp, "buscar_promocao", return_value=promocao), patch.object(
            whatsapp, "limpar_compositor"
        ), patch("builtins.input", return_value="PUBLICAR"):
            self.assertTrue(whatsapp.processar_whatsapp(promocao))

        self.assertEqual(self._controle(1, "whatsapp", "grupo-teste")[0], "confirmada")


if __name__ == "__main__":
    unittest.main()

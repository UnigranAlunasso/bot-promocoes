import contextlib
import importlib
import io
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


MENSAGEM = "Oferta controlada para teste. https://meli.la/oferta-segura"
URL_AFILIADO = "https://meli.la/oferta-segura"
AMBIENTE = {
    "MERCADO_LIVRE_ACCESS_TOKEN": "token-ml-unitario",
    "MODO_SIMULACAO": "false",
    "PUBLICACAO_ATIVA": "true",
    "ML_TELEGRAM_AUTORIZADO": "true",
    "TELEGRAM_CHAT_ID_AUTORIZADO": "canal-producao",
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


def criar_fila(caminho, duplicada=False):
    conexao = sqlite3.connect(caminho)
    try:
        conexao.execute("""
            CREATE TABLE fila_publicacao (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fonte TEXT,
                categoria TEXT,
                termo TEXT,
                item_id TEXT,
                product_id TEXT,
                produto TEXT,
                preco REAL,
                trend_score REAL,
                deal_score REAL,
                confianca REAL,
                opportunity_score REAL,
                affiliate_url TEXT,
                status TEXT,
                mensagem_final TEXT,
                affiliate_url_verificada INTEGER DEFAULT 0,
                affiliate_url_verificada_em DATETIME,
                affiliate_product_id TEXT,
                affiliate_item_id TEXT,
                affiliate_url_destino TEXT,
                affiliate_verificacao_modo TEXT,
                data_operacional TEXT,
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
        quantidade = 2 if duplicada else 1
        for numero in range(quantidade):
            item_id = "MLB456" if duplicada else "MLB456"
            origem = (
                "https://www.mercadolivre.com.br/p/MLB123?"
                f"wid={item_id}&pdp_filters=item_id%3A{item_id}&"
                "offer_type=BEST_PRICE"
            )
            conexao.execute("""
                INSERT INTO fila_publicacao (
                    fonte, categoria, termo, item_id, product_id, produto,
                    preco, trend_score, deal_score, confianca,
                    opportunity_score, affiliate_url, status, mensagem_final,
                    affiliate_url_verificada, affiliate_url_verificada_em,
                    affiliate_product_id, affiliate_item_id,
                    affiliate_url_destino, affiliate_verificacao_modo,
                    data_operacional, origem_oportunidade
                ) VALUES (
                    'mercado_livre', 'teste', 'teste', ?, 'MLB123',
                    'Produto teste', 100, 1, 1, 1, 1, ?, 'mensagem_pronta',
                    ?, 1, CURRENT_TIMESTAMP, 'MLB123', ?, ?,
                    'gerador_edge+origin_item_exato+best_price',
                    '2026-11-10', 'hoje'
                )
            """, (item_id, URL_AFILIADO, MENSAGEM, item_id, origem))
        conexao.commit()
    finally:
        conexao.close()


class PublicacaoOperacionalTest(unittest.TestCase):
    def setUp(self):
        self.ambiente = patch.dict(os.environ, AMBIENTE, clear=True)
        self.ambiente.start()
        self.addCleanup(self.ambiente.stop)
        self.temporario = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporario.cleanup)
        self.banco = Path(self.temporario.name) / "publicacao.db"
        os.environ["BOT_PROMOCOES_CAMINHO_BANCO"] = str(self.banco)
        self.addCleanup(instalar_barreira(self.temporario.name, permitir_filhos=True).close)
        criar_fila(self.banco)

        for nome in ("seguranca_publicacao", "migrar_publicacao", "desempenho", "publicador_telegram", "enviar_wpp", "afiliado", "fila_publicacao", "revalidar_oferta", "renovar_token"):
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

    def _reservar(self):
        return self.seguranca.reservar_publicacao(
            1,
            "telegram",
            "canal-producao",
            MENSAGEM,
        )

    def _estado(self):
        conexao = sqlite3.connect(self.banco)
        try:
            return conexao.execute("""
                SELECT estado, token_hash FROM controle_publicacao
                WHERE fila_id = 1 AND canal = 'telegram'
                  AND destino = 'canal-producao'
            """).fetchone()
        finally:
            conexao.close()

    def test_migracao_explicita_e_idempotente_com_backup_consistente(self):
        migrar = importlib.import_module("migrar_publicacao")
        backup = Path(self.temporario.name) / "backup.db"
        criado = migrar.criar_backup_sqlite(self.banco, backup)
        self.assertEqual(criado, backup)

        conexao = sqlite3.connect(self.banco)
        try:
            conexao.execute("UPDATE fila_publicacao SET produto = 'Alterado'")
            conexao.commit()
        finally:
            conexao.close()

        copia = sqlite3.connect(backup)
        try:
            self.assertEqual(
                copia.execute("SELECT produto FROM fila_publicacao").fetchone()[0],
                "Produto teste",
            )
        finally:
            copia.close()

        restaurado = Path(self.temporario.name) / "restaurado.db"
        origem = sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)
        destino = sqlite3.connect(restaurado)
        try:
            origem.backup(destino)
        finally:
            destino.close()
            origem.close()

        copia_restaurada = sqlite3.connect(restaurado)
        try:
            self.assertEqual(
                copia_restaurada.execute(
                    "SELECT produto FROM fila_publicacao"
                ).fetchone()[0],
                "Produto teste",
            )
        finally:
            copia_restaurada.close()

        self.seguranca.aplicar_migracao_publicacao()
        self.seguranca.garantir_tabelas_seguranca()

    def test_esquema_ausente_nao_e_migrado_por_validacao(self):
        caminho = Path(self.temporario.name) / "sem-migracao.db"
        criar_fila(caminho)
        anterior = self.seguranca.CAMINHO_BANCO
        self.seguranca.CAMINHO_BANCO = caminho
        try:
            with self.assertRaisesRegex(RuntimeError, "migrada"):
                self.seguranca.garantir_tabelas_seguranca()
        finally:
            self.seguranca.CAMINHO_BANCO = anterior

        conexao = sqlite3.connect(caminho)
        try:
            self.assertIsNone(conexao.execute("""
                SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'controle_publicacao'
            """).fetchone())
        finally:
            conexao.close()

    def test_pre_verificacao_bloqueia_duplicidade_sem_alterar_banco(self):
        caminho = Path(self.temporario.name) / "duplicado.db"
        criar_fila(caminho, duplicada=True)
        diagnostico = self.seguranca.pre_verificar_migracao_publicacao(caminho)
        self.assertGreater(diagnostico["duplicidades_fila"], 0)
        self.assertTrue(diagnostico["erros"])

        conexao = sqlite3.connect(caminho)
        try:
            self.assertIsNone(conexao.execute("""
                SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'controle_publicacao'
            """).fetchone())
        finally:
            conexao.close()

    def test_pre_verificacao_bloqueia_dados_nulos_sem_alterar_banco(self):
        caminho = Path(self.temporario.name) / "nulo.db"
        conexao = sqlite3.connect(caminho)
        try:
            conexao.execute("""
                CREATE TABLE fila_publicacao (
                    id INTEGER PRIMARY KEY,
                    item_id TEXT,
                    data_operacional TEXT
                )
            """)
            conexao.execute("INSERT INTO fila_publicacao VALUES (1, NULL, NULL)")
            conexao.commit()
        finally:
            conexao.close()

        diagnostico = self.seguranca.pre_verificar_migracao_publicacao(caminho)
        self.assertEqual(diagnostico["nulos_fila"], 1)
        self.assertTrue(diagnostico["erros"])

    def test_pre_verificacao_rejeita_indice_com_nome_correto_mas_definicao_errada(self):
        caminho = Path(self.temporario.name) / "indice-invalido.db"
        criar_fila(caminho)
        conexao = sqlite3.connect(caminho)
        try:
            conexao.execute(
                "CREATE INDEX ux_fila_item_data ON fila_publicacao(item_id)"
            )
            conexao.commit()
        finally:
            conexao.close()

        diagnostico = self.seguranca.pre_verificar_migracao_publicacao(caminho)
        self.assertTrue(diagnostico["indice_fila_invalido"])
        self.assertTrue(diagnostico["erros"])

    def test_pre_verificacao_rejeita_indice_unico_parcial_da_fila(self):
        caminho = Path(self.temporario.name) / "indice-parcial.db"
        criar_fila(caminho)
        conexao = sqlite3.connect(caminho)
        try:
            conexao.execute("""
                CREATE UNIQUE INDEX ux_fila_item_data
                ON fila_publicacao(item_id, data_operacional)
                WHERE item_id IS NOT NULL
            """)
            conexao.commit()
        finally:
            conexao.close()

        diagnostico = self.seguranca.pre_verificar_migracao_publicacao(caminho)
        self.assertTrue(diagnostico["indice_fila_invalido"])

    def test_pre_verificacao_rejeita_controle_sem_check_de_confirmacao(self):
        caminho = Path(self.temporario.name) / "controle-invalido.db"
        criar_fila(caminho)
        conexao = sqlite3.connect(caminho)
        try:
            conexao.execute("""
                CREATE UNIQUE INDEX ux_fila_item_data
                ON fila_publicacao(item_id, data_operacional)
            """)
            conexao.execute("""
                CREATE TABLE controle_publicacao (
                    fila_id INTEGER NOT NULL,
                    canal TEXT NOT NULL,
                    destino TEXT NOT NULL,
                    estado TEXT NOT NULL CHECK (estado IN ('reservada')),
                    token_hash TEXT,
                    hash_mensagem TEXT NOT NULL,
                    UNIQUE(fila_id, canal, destino)
                )
            """)
            conexao.commit()
        finally:
            conexao.close()

        diagnostico = self.seguranca.pre_verificar_migracao_publicacao(caminho)
        self.assertTrue(diagnostico["esquema_controle_incompativel"])
        self.assertTrue(diagnostico["erros"])

    def test_confirmacao_local_com_falha_sqlite_vira_incerta_sem_reenvio(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)

        with self.seguranca.adquirir_bloqueio_publicacao(
            1, "telegram", "canal-producao"
        ) as bloqueio:
            iniciou, _ = self.seguranca.iniciar_envio_publicacao(
                1,
                "telegram",
                "canal-producao",
                token,
                MENSAGEM,
                bloqueio,
            )
            self.assertTrue(iniciou)

            # Simula falha local após a aceitação externa: a transação de
            # confirmação precisa fazer rollback e manter o token utilizável
            # apenas para registrar a incerteza, nunca para reenviar.
            with patch.object(
                self.seguranca,
                "_registrar_auditoria_cursor",
                side_effect=sqlite3.OperationalError("falha simulada"),
            ):
                confirmado, _ = self.seguranca.confirmar_publicacao(
                    1,
                    "telegram",
                    "canal-producao",
                    token,
                    MENSAGEM,
                    "externo-aceito",
                    bloqueio,
                )
            self.assertFalse(confirmado)
            self.assertEqual(self._estado()[0], "enviando")

            incerta, _ = self.seguranca.marcar_publicacao_incerta(
                1,
                "telegram",
                "canal-producao",
                token,
                "Aceitação externa confirmada, persistência local falhou.",
                MENSAGEM,
                bloqueio,
            )
            self.assertTrue(incerta)

        self.assertEqual(self._estado(), ("incerta", None))
        reservado_novamente, motivo, _ = self._reservar()
        self.assertFalse(reservado_novamente)
        self.assertIn("incerto", motivo.lower())

    def test_reconciliacao_ignora_lock_ativo_e_token_antigo_nao_reinicia(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)
        bloqueio = self.seguranca.adquirir_bloqueio_publicacao(
            1, "telegram", "canal-producao"
        )
        try:
            ok, _, resumo = self.seguranca.reconciliar_publicacoes_interrompidas(0)
            self.assertTrue(ok)
            self.assertEqual(resumo["bloqueios_ativos"], 1)
            self.assertEqual(self._estado()[0], "reservada")
        finally:
            bloqueio.liberar()

        ok, _, resumo = self.seguranca.reconciliar_publicacoes_interrompidas(0)
        self.assertTrue(ok)
        self.assertEqual(resumo["reservadas_canceladas"], 1)
        self.assertEqual(self._estado(), ("cancelada_sem_envio", None))

        with self.seguranca.adquirir_bloqueio_publicacao(
            1, "telegram", "canal-producao"
        ) as bloqueio_antigo:
            iniciou, _ = self.seguranca.iniciar_envio_publicacao(
                1,
                "telegram",
                "canal-producao",
                token,
                MENSAGEM,
                bloqueio_antigo,
            )
        self.assertFalse(iniciou)

    def test_recuperacao_de_enviando_sem_lock_vira_incerta(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)
        with self.seguranca.adquirir_bloqueio_publicacao(
            1, "telegram", "canal-producao"
        ) as bloqueio:
            iniciou, _ = self.seguranca.iniciar_envio_publicacao(
                1,
                "telegram",
                "canal-producao",
                token,
                MENSAGEM,
                bloqueio,
            )
            self.assertTrue(iniciou)

        ok, _, resumo = self.seguranca.reconciliar_publicacoes_interrompidas(0)
        self.assertTrue(ok)
        self.assertEqual(resumo["envios_incerto"], 1)
        self.assertEqual(self._estado(), ("incerta", None))

    def test_transicoes_exigem_lock_da_mesma_publicacao(self):
        reservado, _, token = self._reservar()
        self.assertTrue(reservado)
        with self.seguranca.adquirir_bloqueio_publicacao(
            999, "telegram", "canal-producao"
        ) as outro_bloqueio:
            iniciou, _ = self.seguranca.iniciar_envio_publicacao(
                1,
                "telegram",
                "canal-producao",
                token,
                MENSAGEM,
                outro_bloqueio,
            )
        self.assertFalse(iniciou)
        self.assertEqual(self._estado()[0], "reservada")

    def test_helpers_de_envio_nao_alcancam_servico_sem_reserva_em_envio(self):
        for nome in ("publicador_telegram", "enviar_wpp", "afiliado"):
            sys.modules.pop(nome, None)

        telegram = importlib.import_module("publicador_telegram")
        with patch.object(telegram.httpx, "post") as post:
            with self.assertRaises(RuntimeError):
                telegram.enviar_para_telegram(MENSAGEM)
        post.assert_not_called()

        whatsapp = importlib.import_module("enviar_wpp")
        with patch.object(whatsapp, "cdp") as cdp:
            enviado, _ = whatsapp.enviar_mensagem_preparada(
                object(),
                MENSAGEM,
            )
        self.assertFalse(enviado)
        cdp.assert_not_called()

    def test_lock_do_sistema_operacional_bloqueia_outro_processo_e_morre_com_o_processo(self):
        inicio = Path(self.temporario.name) / "inicio.lock"
        codigo = """
import os, sys, time, types
app, banco, inicio, modo = sys.argv[1:]
sys.path.insert(0, app)
dotenv = types.ModuleType('dotenv')
dotenv.load_dotenv = lambda *args, **kwargs: False
dotenv.set_key = lambda *args, **kwargs: None
sys.modules['dotenv'] = dotenv
os.environ['BOT_PROMOCOES_CAMINHO_BANCO'] = banco
import seguranca_publicacao as s
s.CAMINHO_BANCO = banco
try:
    bloqueio = s.adquirir_bloqueio_publicacao(1, 'telegram', 'canal-producao')
except s.BloqueioPublicacaoOcupado:
    raise SystemExit(2)
if modo == 'segurar':
    open(inicio, 'w').close()
    time.sleep(30)
bloqueio.liberar()
raise SystemExit(0)
"""
        ambiente = dict(os.environ)
        primeiro = subprocess.Popen(
            [sys.executable, "-B", "-c", codigo, str(APP), str(self.banco), str(inicio), "segurar"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=ambiente,
        )
        limite = time.monotonic() + 10
        while not inicio.exists() and time.monotonic() < limite:
            time.sleep(0.05)
        self.assertTrue(inicio.exists())

        segundo = subprocess.run(
            [sys.executable, "-B", "-c", codigo, str(APP), str(self.banco), str(inicio), "tentar"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=ambiente,
            timeout=10,
            check=False,
        )
        self.assertEqual(segundo.returncode, 2)

        primeiro.terminate()
        primeiro.wait(timeout=10)
        terceiro = subprocess.run(
            [sys.executable, "-B", "-c", codigo, str(APP), str(self.banco), str(inicio), "tentar"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=ambiente,
            timeout=10,
            check=False,
        )
        self.assertEqual(terceiro.returncode, 0)

    def test_publicadores_resolvem_o_mesmo_banco_em_diretorios_distintos(self):
        diretorio_a = Path(self.temporario.name) / "cwd-a"
        diretorio_b = Path(self.temporario.name) / "cwd-b"
        diretorio_a.mkdir()
        diretorio_b.mkdir()
        codigo = """
import os, sys, types
sys.path.insert(0, sys.argv[1])
dotenv = types.ModuleType('dotenv')
dotenv.load_dotenv = lambda *args, **kwargs: False
dotenv.set_key = lambda *args, **kwargs: None
httpx = types.ModuleType('httpx')
httpx.TimeoutException = type('TimeoutException', (Exception,), {})
httpx.RequestError = type('RequestError', (Exception,), {})
httpx.post = lambda *args, **kwargs: None
httpx.get = lambda *args, **kwargs: None
sys.modules['dotenv'] = dotenv
sys.modules['httpx'] = httpx
llm_router = types.ModuleType('llm_router')
llm_router.gerar_copy = lambda *args, **kwargs: ''
llm_router.separar_copy = lambda *args, **kwargs: ('', '')
llm_router.PROVEDOR_COPY_PADRAO = 'mock'
llm_router.obter_ultimo_provedor_copy = lambda: 'mock'
llm_router.analisar_produto_llm = lambda *args, **kwargs: {}
sys.modules['llm_router'] = llm_router
from caminhos import resolver_caminho_banco
import banco, gerar_promocao, fila_publicacao, afiliado, processar_prontos
import radar_mercadolivrre, seguranca_publicacao, publicador_telegram, enviar_wpp
print('|'.join([
    str(banco.CAMINHO_BANCO),
    str(gerar_promocao.CAMINHO_BANCO),
    str(fila_publicacao.CAMINHO_BANCO),
    str(afiliado.CAMINHO_BANCO),
    str(processar_prontos.DB_PATH),
    str(radar_mercadolivrre.CAMINHO_BANCO),
    str(seguranca_publicacao.CAMINHO_BANCO),
    str(publicador_telegram.CAMINHO_BANCO),
    str(enviar_wpp.DB_PATH),
    str(resolver_caminho_banco()),
]))
"""
        ambiente = dict(os.environ)
        ambiente["BOT_PROMOCOES_CAMINHO_BANCO"] = str(self.banco.resolve())
        saidas = []
        for diretorio in (diretorio_a, diretorio_b):
            processo = subprocess.run(
                [sys.executable, "-B", "-c", codigo, str(APP)],
                cwd=diretorio,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                env=ambiente,
            )
            self.assertEqual(processo.returncode, 0, processo.stderr)
            saidas.append(processo.stdout.strip())

        esperado = "|".join([str(self.banco.resolve())] * 10)
        self.assertEqual(saidas, [esperado, esperado])

    def test_rota_legada_nao_altera_status_fora_da_confirmacao_central(self):
        for nome in ("publicador_telegram",):
            sys.modules.pop(nome, None)
        telegram = importlib.import_module("publicador_telegram")
        self.assertFalse(hasattr(telegram, "marcar_publicado"))

    def test_importacoes_operacionais_nao_criam_ou_migram_banco(self):
        banco_vazio = Path(self.temporario.name) / "importacao-vazia.db"
        sqlite3.connect(banco_vazio).close()
        codigo = """
import os, sys, types
sys.path.insert(0, sys.argv[1])
dotenv = types.ModuleType('dotenv')
dotenv.load_dotenv = lambda *args, **kwargs: False
dotenv.set_key = lambda *args, **kwargs: None
httpx = types.ModuleType('httpx')
httpx.TimeoutException = type('TimeoutException', (Exception,), {})
httpx.RequestError = type('RequestError', (Exception,), {})
httpx.post = lambda *args, **kwargs: None
httpx.get = lambda *args, **kwargs: None
llm_router = types.ModuleType('llm_router')
llm_router.gerar_copy = lambda *args, **kwargs: ''
llm_router.separar_copy = lambda *args, **kwargs: ('', '')
llm_router.PROVEDOR_COPY_PADRAO = 'mock'
llm_router.obter_ultimo_provedor_copy = lambda: 'mock'
llm_router.analisar_produto_llm = lambda *args, **kwargs: {}
sys.modules.update({'dotenv': dotenv, 'httpx': httpx, 'llm_router': llm_router})
import banco, gerar_promocao, fila_publicacao, afiliado, desempenho
import processar_prontos, radar_mercadolivrre, seguranca_publicacao
import publicador_telegram, enviar_wpp, orquestrador
"""
        ambiente = dict(os.environ)
        ambiente["BOT_PROMOCOES_CAMINHO_BANCO"] = str(banco_vazio.resolve())
        processo = subprocess.run(
            [sys.executable, "-B", "-c", codigo, str(APP)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=ambiente,
        )
        self.assertEqual(processo.returncode, 0, processo.stderr)

        conexao = sqlite3.connect(banco_vazio)
        try:
            tabelas = conexao.execute("""
                SELECT name FROM sqlite_master
                WHERE type = 'table'
            """).fetchall()
        finally:
            conexao.close()
        self.assertEqual(tabelas, [])


class TesteTecnicoTelegramTest(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory(prefix="bot-tecnico-isolado-")
        self.addCleanup(pasta.cleanup)
        self.banco = str(Path(pasta.name) / "tecnico.db")
        self.addCleanup(instalar_barreira(pasta.name).close)

    def _modulo(self, ambiente):
        with patch.dict(os.environ, {**ambiente, "BOT_PROMOCOES_CAMINHO_BANCO": self.banco}, clear=True):
            with patch.dict(sys.modules, {
                "dotenv": _dotenv_falso(),
                "httpx": _httpx_falso(),
            }):
                sys.modules.pop("testar_envio_telegram", None)
                return importlib.import_module("testar_envio_telegram")

    def test_padrao_nao_faz_chamada_externa(self):
        modulo = self._modulo({})
        with patch.object(modulo.httpx, "post") as post, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(modulo.main([]), 0)
        post.assert_not_called()

    def test_destino_de_teste_igual_ao_de_producao_e_bloqueado_sem_chamada(self):
        modulo = self._modulo({
            "TELEGRAM_TESTE_BOT_TOKEN": "segredo-sintetico",
            "TELEGRAM_TESTE_CHAT_ID_AUTORIZADO": "mesmo-destino",
            "TELEGRAM_CHAT_ID_AUTORIZADO": "mesmo-destino",
            "TELEGRAM_TESTE_ATIVO": "true",
            "MODO_SIMULACAO": "true",
            "PUBLICACAO_ATIVA": "false",
        })
        with patch.object(modulo.httpx, "post") as post, contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(modulo.enviar_teste("ENVIAR_TESTE"))
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()

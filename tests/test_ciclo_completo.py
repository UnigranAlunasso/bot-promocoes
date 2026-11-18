"""Ponta a ponta sintético. Só HTTP, SDK e gerador Edge são substituídos.

Não executar entradas operacionais. Toda autorização e todo estado persistido
pertencem à pasta temporária; os dados abaixo não são provas de produção.
"""
import contextlib
import copy
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
import os
import sqlite3
import sys
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import test_migracao_indice_fila as fixtures
from suporte_publicacao_isolada import instalar_barreira, preparar_oauth_isolado, preparar_comercial_isolado

PRODUTO = "Fone de ouvido Bluetooth Sintetico"
PRODUCT_ID = "MLB900000001"
ITEM_ID = "MLB900000002"
DESTINO = "-1004428293625"  # Identidade pública; SQLite e HTTP continuam sintéticos.
CHAMADA = "🎧 FONE DE OUVIDO NO RADAR!"


class Resposta:
    def __init__(self, dados, status=200):
        self.dados, self.status_code = dados, status
        self.text = json.dumps(dados)

    def json(self):
        return copy.deepcopy(self.dados)


class CicloCompletoTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.MigracaoIndiceFilaTest(methodName="runTest")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()  # conecta só dentro da pasta, antes dos imports da aplicação
        self.addCleanup(instalar_barreira(self.f.pasta).close)
        self.banco, self.s = self.f.banco, self.f.seguranca
        self.saida = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.saida))
        self.enterContext(patch.dict(os.environ, {
            "MODO_SIMULACAO": "false", "PUBLICACAO_ATIVA": "true",
            "ML_TELEGRAM_AUTORIZADO": "true", "TELEGRAM_CHAT_ID_AUTORIZADO": DESTINO,
            "TELEGRAM_BOT_TOKEN": "8986443550:TOKEN_EXCLUSIVAMENTE_FICTICIO",
            "MERCADO_LIVRE_ACCESS_TOKEN": "token-ml-sintetico",
            "MERCADO_LIVRE_AFILIADO_TAG": "etiqueta-exclusivamente-sintetica",
            "GEMINI_API_KEY": "chave-gemini-sintetica", "GROQ_API_KEY": "chave-groq-sintetica",
            "LLM_COPY_PROVIDER": "gemini", "DOMINIOS_AFILIADOS_PERMITIDOS": "meli.la",
        }))
        self.ofertas = [dict(item_id=ITEM_ID if n == 0 else f"MLB{900000003+n}",
            seller_id=100+n, price=100.0+20*n, original_price=200.0,
            currency_id="BRL", official_store_id=100+n,
            shipping={"free_shipping": True}) for n in range(6)]
        self.detalhe = dict(id=ITEM_ID, catalog_product_id=PRODUCT_ID, seller_id=100,
                            price=100.0, currency_id="BRL", status="active",
                            available_quantity=5, variations=[])
        self.tentativas, self.aceitas, self.aprovacoes = [], [], []
        self.modo_transporte, self.falha_ia = "ok", False
        self.trigger_durante_ia = False
        self.tag_gerador = "etiqueta-exclusivamente-sintetica"
        self.mudar_apos_aprovar = None
        self.aprovar = True
        self.ia_chamadas = []
        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = lambda *a, **kw: False
        dotenv.set_key = Mock(side_effect=AssertionError("Gravação dotenv proibida"))
        self.http = types.ModuleType("httpx")
        for nome in ("TimeoutException", "RequestError", "ConnectError", "ConnectTimeout", "PoolTimeout"):
            setattr(self.http, nome, type(nome, (Exception,), {}))
        self.http.get, self.http.post = Mock(side_effect=self.get), Mock(side_effect=self.post)
        caso = self
        class ClienteHTTP:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def post(self, *args, **kw): return caso.http.post(*args, **kw)
        self.http.Client = ClienteHTTP
        google = types.ModuleType("google")
        google.__path__ = []
        genai = types.ModuleType("google.genai")
        genai.__path__ = []
        sdk_types = types.ModuleType("google.genai.types")
        sdk_types.GenerateContentConfig = lambda **kw: types.SimpleNamespace(**kw)
        sdk_types.AutomaticFunctionCallingConfig = lambda **kw: types.SimpleNamespace(**kw)
        genai.types = sdk_types
        genai.Client = lambda **kw: types.SimpleNamespace(models=types.SimpleNamespace(generate_content=self.gemini))
        google.genai = genai
        self.enterContext(patch.dict(sys.modules, {"dotenv": dotenv, "httpx": self.http,
            "google": google, "google.genai": genai, "google.genai.types": sdk_types}))
        self.modulos = {}
        for nome in ("llm_router", "gemini_produto_adapter", "groq_adapter", "grok_adapter",
                     "banco", "radar_mercadolivrre", "afiliado", "revalidar_oferta", "renovar_token",
                     "gerar_promocao", "processar_prontos", "cupom_hunter", "desempenho", "publicador_telegram",
                     "filtro_tendencias", "filtro_comercial", "classificar_categorias"):
            sys.modules.pop(nome, None)
        for nome in ("banco", "filtro_tendencias", "filtro_comercial", "classificar_categorias",
                     "radar_mercadolivrre", "afiliado", "revalidar_oferta", "llm_router",
                     "processar_prontos", "publicador_telegram"):
            self.modulos[nome] = importlib.import_module(nome)
        self.addCleanup(preparar_oauth_isolado(self.f.pasta).close)
        self.enterContext(patch.object(self.s, "_terminal_interativo", return_value=True))
        self.enterContext(patch("builtins.input", side_effect=self.entrada))
        self.edge = self.enterContext(patch.object(self.modulos["afiliado"], "requisitar_link_afiliado_no_edge", side_effect=self.gerador_edge))
        self.f.criar_legado(linhas=[(7, "MLB999999999", "2000-01-01")], historico=True)
        self.f.migrar.aplicar_migracao(self.banco, self.f.pasta / "antes.db")
        desempenho = importlib.import_module("desempenho")
        self.assertTrue(desempenho.registrar_publicacao(7, "telegram", "historico-7")[0])
        self.assertTrue(desempenho.atualizar_metricas(7, "telegram", visualizacoes=188, cliques=11, vendas=4, comissao=9.5)[0])
        self.modulos["banco"].criar_banco()
        self.modulos["banco"].criar_tabela_ofertas()
        with contextlib.closing(sqlite3.connect(self.banco)) as con:
            for coluna in ("tipo TEXT", "posicao INTEGER"):
                con.execute("ALTER TABLE trends ADD COLUMN " + coluna)
            con.execute("INSERT INTO trends(keyword,fonte,tipo,posicao) VALUES('fone de ouvido','teste','crescimento',1)")
            con.commit()
        for nome, funcao in (("filtro_tendencias", "filtrar_tendencias"),
                             ("filtro_comercial", "filtrar_comercial"),
                             ("classificar_categorias", "classificar_categorias")):
            getattr(self.modulos[nome], funcao)()
        self.anteriores = self.historicos()
        self.comercial = preparar_comercial_isolado(self.banco, [dict(product_id=PRODUCT_ID,
            item_id=o["item_id"], produto=PRODUTO, preco=o["price"], vendedor=o["seller_id"]) for o in self.ofertas])
        self.addCleanup(self.comercial.close)

    def get(self, url, **kw):
        caminho = urlsplit(url).path
        self.assertEqual(urlsplit(url).hostname, "api.mercadolibre.com")
        self.assertEqual(kw["headers"]["Authorization"], "Bearer token-ml-sintetico")
        if caminho == "/users/me": return Resposta({"id": 100, "nickname": "conta-sintetica"})
        if caminho.endswith("domain_discovery/search"):
            return Resposta([{"category_id": "MLB900", "category_name": "Fones"}])
        if caminho == "/categories/MLB900": return Resposta({"path_from_root": [{"id": "MLB900"}]})
        if caminho == "/highlights/MLB/category/MLB900": return Resposta({"content": [{"type": "PRODUCT", "id": PRODUCT_ID}]})
        if caminho == f"/products/{PRODUCT_ID}": return Resposta({"id": PRODUCT_ID, "name": PRODUTO})
        if caminho == f"/products/{PRODUCT_ID}/items": return Resposta({"results": self.ofertas})
        if caminho == f"/items/{ITEM_ID}": return Resposta(self.detalhe)
        raise AssertionError("Endpoint não previsto no teste: " + url)

    def gemini(self, **kw):
        self.ia_chamadas.append(kw["contents"])
        if self.falha_ia: raise RuntimeError("Falha sintética do provedor")
        if "Retorne SOMENTE JSON" in kw["contents"]:
            return types.SimpleNamespace(text=json.dumps({"nome_normalizado": PRODUTO}))
        if self.trigger_durante_ia:
            with contextlib.closing(sqlite3.connect(self.banco)) as con:
                con.execute("CREATE TRIGGER risco_copy AFTER UPDATE ON fila_publicacao BEGIN DELETE FROM publicacoes_enviadas; END")
                con.commit()
        return types.SimpleNamespace(text="CHAMADA: " + CHAMADA)

    def post(self, url, **kw):
        if url == "https://api.groq.com/openai/v1/chat/completions":
            if self.falha_ia: raise RuntimeError("Falha sintética Groq")
            return Resposta({"choices": [{"message": {"content": "CHAMADA: " + CHAMADA}}]})
        self.assertEqual(url, "https://api.telegram.org/bot8986443550:TOKEN_EXCLUSIVAMENTE_FICTICIO/sendMessage")
        self.assertEqual(kw["data"]["chat_id"], DESTINO)
        controle = self.linha("SELECT estado,token_hash,confirmacao_hash FROM controle_publicacao WHERE fila_id=?", (self.fila_id,))
        self.assertEqual(controle[0], "enviando")
        self.assertTrue(controle[1] and controle[2])
        self.tentativas.append(copy.deepcopy(kw["data"]))
        if self.modo_transporte == "conexao": raise self.http.ConnectError("Conexão não estabelecida")
        self.aceitas.append(copy.deepcopy(kw["data"]))
        if self.modo_transporte == "timeout": raise self.http.TimeoutException("Aceitação desconhecida pelo chamador")
        if self.modo_transporte == "interromper": raise SystemExit("interrupção sintética")
        if self.modo_transporte == "recibo_invalido": return Resposta({"ok": True, "result": {}})
        return Resposta({"ok": True, "result": {"message_id": 4242,
            "chat": {"id": int(DESTINO), "type": "channel", "username": "achadinhosclubr"},
            "sender_chat": {"id": int(DESTINO), "type": "channel"}, "text": kw["data"]["text"]}})

    def gerador_edge(self, origem):
        self.assertIn(PRODUCT_ID, origem)
        self.assertIn(ITEM_ID, origem)
        return {"sucesso": True, "dados": {"short_url": "https://meli.la/TESTE_NAO_USAR",
            "id": "TESTE_NAO_USAR", "origin_url": origem,
            "tag": self.tag_gerador}}

    def entrada(self, pergunta):
        if "SALVAR" in pergunta: return "SALVAR"
        self.assertIn("PUBLICAR", pergunta)
        linha = self.linha("SELECT produto,mensagem_final,status FROM fila_publicacao WHERE id=?", (self.fila_id,))
        self.assertEqual(linha[2], "mensagem_pronta")
        self.assertEqual(linha[1], self.mensagem_aprovada)
        # Identidade só do operador de teste em memória. A CLI atual não
        # autentica contas; o hash real vincula item/canal/destino/mensagem.
        self.aprovacoes.append(("operador-sintetico-PC1", self.fila_id, DESTINO, self.s.gerar_hash_mensagem(linha[1])))
        if self.mudar_apos_aprovar: self.mudar_apos_aprovar()
        return "PUBLICAR" if self.aprovar else "CANCELAR"

    def linha(self, sql, args=()):
        with contextlib.closing(sqlite3.connect(self.banco)) as con:
            return con.execute(sql, args).fetchone()

    def historicos(self):
        with contextlib.closing(sqlite3.connect(self.banco)) as con:
            return {t: con.execute(f"SELECT * FROM {t} WHERE fila_id=7 ORDER BY id").fetchall()
                    for t in ("publicacoes_enviadas", "auditoria_publicacao", "desempenho_publicacao")}

    def coletar(self):
        self.modulos["radar_mercadolivrre"].executar_radar()
        fila = self.linha("SELECT id,status FROM fila_publicacao WHERE item_id=?", (ITEM_ID,))
        self.assertIsNotNone(fila, self.saida.getvalue())
        self.fila_id = fila[0]
        self.assertEqual(fila[1], "aguardando_afiliado")

    def preparar(self):
        self.coletar()
        self.assertTrue(self.modulos["afiliado"].salvar_link_afiliado(self.fila_id), self.saida.getvalue())
        self.assertEqual(self.linha("SELECT status FROM fila_publicacao WHERE id=?", (self.fila_id,)), ("pronto_publicar",))
        ok, resultado = self.modulos["processar_prontos"].processar_item(self.fila_id)
        self.assertTrue(ok, resultado)
        self.mensagem_aprovada = resultado["texto"]
        return resultado

    def publicar(self):
        telegram = self.modulos["publicador_telegram"]
        return telegram.publicar(telegram.buscar_promocao(self.fila_id))

    def exigir_ciclo_completo(self):
        resultado = self.preparar()
        self.assertTrue(resultado["llm"], self.saida.getvalue())
        self.assertTrue(self.publicar(), self.saida.getvalue())
        self.assertEqual(self.linha("SELECT status FROM fila_publicacao WHERE id=?", (self.fila_id,)), ("publicado",))
        self.assertEqual(self.linha("SELECT estado,token_hash FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)), ("confirmada", None))
        self.assertEqual(self.linha("SELECT mensagem_id,hash_mensagem FROM publicacoes_enviadas WHERE fila_id=?", (self.fila_id,)), ("4242", self.s.gerar_hash_mensagem(self.mensagem_aprovada)))
        self.assertEqual(self.linha("SELECT mensagem_id,visualizacoes,cliques FROM desempenho_publicacao WHERE fila_id=?", (self.fila_id,)), ("4242", 0, 0))
        self.assertEqual(self.linha("SELECT COUNT(*) FROM auditoria_publicacao WHERE fila_id=? AND acao='publicacao_confirmada'", (self.fila_id,)), (1,))
        self.assertEqual(self.linha("SELECT confirmacao_hash FROM controle_publicacao WHERE fila_id=?", (self.fila_id,))[0], self.s._hash_confirmacao_humana(self.fila_id, "telegram", DESTINO, self.s.gerar_hash_mensagem(self.mensagem_aprovada)))
        self.modulos["radar_mercadolivrre"].executar_radar()
        self.assertFalse(self.publicar())
        self.assertEqual(len(self.tentativas), 1)
        self.assertEqual(len(self.aprovacoes), 1)
        self.assertEqual(self.historicos(), self.anteriores)

    def triagem_sintetica(self, *, evidencias_completas):
        """Costura só do ensaio; não é uma ponte operacional ou outro radar."""
        radar = self.modulos["radar_mercadolivrre"]
        headers = {"Authorization": "Bearer token-ml-sintetico"}
        produto = radar.buscar_detalhes_produto(PRODUCT_ID, headers)
        ofertas = radar.buscar_ofertas(PRODUCT_ID, headers)
        # Reutiliza a normalização da homologação, sem ativar outro cliente,
        # consultar provedores ou liberar SQLite dentro do perfil de coleta.
        perfil = importlib.import_module("perfil_coleta").PerfilColeta("fone de ouvido", "token-ml-sintetico")
        perfil.observar(produto, ofertas[:3], ofertas[:3])
        oferta = perfil.ofertas[0]
        self.assertEqual((oferta["item_id"], oferta["preco"]), (ITEM_ID, 100.0))
        agora = datetime.fromisoformat(oferta["observado_em"]).astimezone(timezone.utc)
        provas = {}
        comercial = importlib.import_module("ofertas_catalogo")
        if evidencias_completas:
            def prova(fonte, dados):
                return dict(verificado=True, fonte=fonte, consultado_em=agora.isoformat(), dados=dados)
            # Evidências integralmente fictícias. O item é o mesmo fixture
            # retornado pelo HTTP falso nas revalidações do fluxo existente.
            provas["item"] = prova("items", copy.deepcopy(self.detalhe))
            provas["vendedor"] = prova("users", dict(id=100, status={"site_status": "active"},
                                                    seller_reputation={"level_id": "5_green"}))
            armazenamento = importlib.import_module("persistencia_observacoes")
            with armazenamento.abrir_historico_isolado(self.f.pasta) as repositorio:
                for dias, preco in ((7, 220.0), (2, 200.0)):
                    instante = agora - timedelta(days=dias)
                    antiga, evidencias = copy.deepcopy((oferta, provas))
                    antiga.update(preco=preco, observado_em=instante.isoformat())
                    evidencias["item"]["dados"]["price"] = preco
                    for evidencia in evidencias.values():
                        evidencia["consultado_em"] = instante.isoformat()
                    self.assertTrue(repositorio.registrar(antiga, evidencias=evidencias, agora=instante))
                pacote = repositorio.preparar_pacote_comercial(oferta, evidencias=provas, agora=agora)
                oferta, provas = pacote["oferta"], pacote["evidencias"]
                self.pacote_comercial = copy.deepcopy(pacote)
            self.assertTrue(provas["historico"]["verificado"])
            self.assertEqual(len(provas["historico"]["dados"]["observacoes"]), 2)
            dia = self.f.fila.data_operacional_atual()
            provas["deduplicacao"] = prova("fila_publicacao", dict(item_id=ITEM_ID, data_operacional=dia,
                ja_existe=self.f.fila.candidato_ja_existe(ITEM_ID, data_operacional=dia)))
        else:
            dia = self.f.fila.data_operacional_atual()
        resultado = comercial.avaliar_oferta_coletada(oferta, evidencias=provas, agora=agora, data_operacional=dia)
        self.assertFalse(resultado["aprovacao_humana"])
        self.assertFalse(resultado["publicacao_autorizada"])
        return oferta, resultado

    def test_triagem_pendente_nao_obtem_autorizacao_de_publicacao(self):
        _, triagem = self.triagem_sintetica(evidencias_completas=False)
        self.assertEqual(triagem["estado"], "PENDENTE_VERIFICACAO")
        self.assertIn("historico_insuficiente", [m["codigo"] for m in triagem["motivos"]])
        self.assertFalse(triagem["pode_solicitar_aprovacao"])
        autorizado, motivo = self.s.validar_publicacao_real(1, triagem["estado"],
            "Mensagem exclusivamente sintética. https://meli.la/TESTE_NAO_USAR",
            "https://meli.la/TESTE_NAO_USAR", "telegram", DESTINO)
        self.assertFalse(autorizado)
        self.assertIn("status", motivo.lower())
        self.edge.assert_not_called()
        self.assertEqual((self.tentativas, self.aprovacoes), ([], []))
        self.assertIsNone(self.linha("SELECT id FROM fila_publicacao WHERE item_id=?", (ITEM_ID,)))
        self.assertEqual(self.historicos(), self.anteriores)

    def test_pacote_do_historico_alimenta_trava_operacional_sem_dispensa_de_aprovacao(self):
        _, triagem = self.triagem_sintetica(evidencias_completas=True)
        self.assertEqual(triagem["estado"], "ELEGIVEL_PARA_APROVACAO")
        fonte = importlib.import_module("validacao_comercial")
        # Só o fixture instala o pacote produzido pelo adaptador; a aplicação
        # continua sem fornecedor operacional habilitado por padrão.
        with patch.object(fonte, "obter_evidencias_confiaveis", return_value=self.pacote_comercial):
            self.preparar()
            elegivel, motivo, contexto = fonte.validar_fila(self.banco, self.fila_id)
            self.assertTrue(elegivel, motivo)
            self.assertIsInstance(contexto, str)
            self.aprovar = False
            self.assertFalse(self.publicar())
        self.assertEqual(len(self.aprovacoes), 1)
        self.assertEqual(self.tentativas, [])
        self.assertEqual(self.historicos(), self.anteriores)

    def test_triagem_elegivel_chega_a_aprovacao_sem_enviar_quando_rejeitada(self):
        _, triagem = self.triagem_sintetica(evidencias_completas=True)
        self.assertEqual(triagem["estado"], "ELEGIVEL_PARA_APROVACAO", triagem)
        self.assertEqual(triagem["desconto_historico_percentual"], 50.0)
        self.preparar()
        self.aprovar = False
        self.assertFalse(self.publicar())
        self.assertEqual(len(self.aprovacoes), 1)
        self.assertEqual(self.tentativas, [])
        self.assertIsNone(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)))
        self.assertIsNone(self.linha("SELECT id FROM publicacoes_enviadas WHERE fila_id=?", (self.fila_id,)))
        self.assertEqual(self.historicos(), self.anteriores)

    def test_triagem_elegivel_ate_telegram_falso_com_aprovacao_especifica(self):
        oferta, triagem = self.triagem_sintetica(evidencias_completas=True)
        self.assertEqual(triagem["estado"], "ELEGIVEL_PARA_APROVACAO", triagem)
        self.exigir_ciclo_completo()  # Mesmo fluxo, aprovação e transporte falso já testados.
        self.assertEqual(self.linha("SELECT item_id,product_id,preco FROM fila_publicacao WHERE id=?", (self.fila_id,)),
                         (oferta["item_id"], oferta["product_id"], oferta["preco"]))

    def test_ciclo_completo_e_repeticao_sem_novo_envio(self):
        self.exigir_ciclo_completo()

    def test_ciclo_completo_e_repeticao_em_wal(self):
        with contextlib.closing(sqlite3.connect(self.banco)) as con:
            self.assertEqual(con.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
        self.exigir_ciclo_completo()

    def test_preco_mudou_durante_aprovacao_bloqueia_sem_envio(self):
        self.preparar()
        def mudar():
            self.ofertas[0]["price"] = 110.0
            self.detalhe["price"] = 110.0
        self.mudar_apos_aprovar = mudar
        self.assertFalse(self.publicar(), "O preço aprovado ficou obsoleto antes do envio")
        self.assertEqual(self.tentativas, [])
        self.assertEqual(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)), ("cancelada_sem_envio",))
        self.assertIn("preço", self.saida.getvalue().lower())
        self.assertEqual(self.historicos(), self.anteriores)

    def exigir_afiliado_bloqueado(self, motivo):
        self.coletar()
        self.assertFalse(self.modulos["afiliado"].salvar_link_afiliado(self.fila_id))
        self.assertIn(motivo, self.saida.getvalue().lower())
        self.edge.assert_not_called()
        self.assertEqual(self.tentativas, [])
        self.assertEqual(self.linha("SELECT status,affiliate_url FROM fila_publicacao WHERE id=?", (self.fila_id,)), ("aguardando_afiliado", None))
        self.assertEqual(self.historicos(), self.anteriores)

    def test_vendedor_incompativel_bloqueia_antes_do_gerador(self):
        self.detalhe["seller_id"] = 999
        self.exigir_afiliado_bloqueado("vendedor")

    def test_variacao_ambigua_bloqueia_antes_do_gerador(self):
        self.detalhe["variations"] = [{"id": 1}, {"id": 2}]
        self.exigir_afiliado_bloqueado("variação")

    def test_item_pausado_bloqueia_antes_do_gerador(self):
        self.detalhe["status"] = "paused"
        self.exigir_afiliado_bloqueado("disponível")

    def test_produto_divergente_bloqueia_antes_do_gerador(self):
        self.detalhe["catalog_product_id"] = "MLB999999991"
        self.exigir_afiliado_bloqueado("produto ou item id")

    def test_ausencia_de_terminal_nao_cria_autorizacao(self):
        self.preparar()
        with patch.object(self.s, "_terminal_interativo", return_value=False):
            self.assertFalse(self.publicar())
        self.assertEqual(self.aprovacoes, [])
        self.assertEqual(self.tentativas, [])
        self.assertIsNone(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)))
        self.assertIn("terminal interativo", self.saida.getvalue())
        self.assertEqual(self.historicos(), self.anteriores)

    def test_aprovacao_rejeitada_nao_cria_reserva(self):
        self.preparar()
        self.aprovar = False
        self.assertFalse(self.publicar())
        self.assertEqual(len(self.aprovacoes), 1)
        self.assertEqual(self.tentativas, [])
        self.assertIsNone(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)))
        self.assertIn("Confirmação humana não realizada", self.saida.getvalue())
        self.assertEqual(self.historicos(), self.anteriores)

    def test_mensagem_modificada_apos_aprovacao_nao_usa_hash_antigo(self):
        self.preparar()
        def modificar():
            with contextlib.closing(sqlite3.connect(self.banco)) as con:
                con.execute("UPDATE fila_publicacao SET mensagem_final=mensagem_final || ' texto não autorizado' WHERE id=?", (self.fila_id,))
                con.commit()
        self.mudar_apos_aprovar = modificar
        self.assertFalse(self.publicar())
        self.assertEqual(self.tentativas, [])
        self.assertIsNone(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)))
        self.assertIn("alterada depois da confirmação humana", self.saida.getvalue())
        self.assertEqual(self.historicos(), self.anteriores)

    def test_item_indisponivel_durante_aprovacao_nao_inicia_envio(self):
        self.preparar()
        self.mudar_apos_aprovar = lambda: self.detalhe.update(status="closed", available_quantity=0)
        self.assertFalse(self.publicar())
        self.assertEqual(self.tentativas, [])
        self.assertEqual(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)), ("cancelada_sem_envio",))
        self.assertIn("disponível", self.saida.getvalue())
        self.assertEqual(self.historicos(), self.anteriores)

    def test_falha_gemini_usa_fallback_python_e_confirma_fatos(self):
        self.falha_ia = True
        resultado = self.preparar()
        self.assertFalse(resultado["llm"])
        self.assertEqual(resultado["provedor"], "python_fallback")
        self.assertGreaterEqual(len(self.ia_chamadas), 2)
        self.assertEqual(self.linha("SELECT titulo_origem,titulo_ia,titulo_ia_provedor FROM fila_publicacao WHERE id=?", (self.fila_id,)), ("python_fallback", None, None))
        self.assertIn("R$ 100,00", resultado["texto"])
        self.assertIn(PRODUTO, resultado["texto"])
        self.assertTrue(self.publicar())
        self.assertEqual(len(self.tentativas), 1)
        self.assertEqual(self.historicos(), self.anteriores)

    def test_roteador_groq_com_adaptador_real_e_http_falso(self):
        with patch.object(self.modulos["llm_router"], "PROVEDOR_COPY_PADRAO", "groq"):
            resultado = self.preparar()
        self.assertTrue(resultado["llm"], self.saida.getvalue())
        self.assertEqual(resultado["provedor"], "groq")
        self.assertEqual(self.linha("SELECT titulo_ia_provedor FROM fila_publicacao WHERE id=?", (self.fila_id,)), ("groq",))
        self.assertTrue(any("api.groq.com" in c.args[0] for c in self.http.post.call_args_list))
        self.assertTrue(self.publicar())
        self.assertEqual(len(self.tentativas), 1)

    def exigir_resultado_incerto(self, modo):
        self.preparar()
        self.modo_transporte = modo
        self.assertFalse(self.publicar())
        self.assertEqual(len(self.tentativas), 1)
        self.assertEqual(self.linha("SELECT estado,token_hash FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)), ("incerta", None))
        self.assertIsNone(self.linha("SELECT id FROM publicacoes_enviadas WHERE fila_id=?", (self.fila_id,)))
        self.assertIsNone(self.linha("SELECT id FROM desempenho_publicacao WHERE fila_id=?", (self.fila_id,)))
        self.assertFalse(self.publicar())
        self.assertEqual(len(self.tentativas), 1)
        self.assertEqual(self.historicos(), self.anteriores)

    def test_falha_de_transporte_sem_aceitacao_nao_declara_sucesso(self):
        # Mesmo sabendo no mock que nada foi aceito, o fluxo atual conserva
        # incerta após qualquer tentativa HTTP. Não libera reenvio por inferência.
        self.exigir_resultado_incerto("conexao")
        self.assertEqual(self.aceitas, [])

    def test_timeout_apos_possivel_aceitacao_nao_reenvia(self):
        self.exigir_resultado_incerto("timeout")
        self.assertEqual(len(self.aceitas), 1)

    def test_resposta_sem_message_id_nao_e_confirmacao_de_sucesso(self):
        self.exigir_resultado_incerto("recibo_invalido")
        self.assertEqual(len(self.aceitas), 1)

    def test_falha_local_apos_aceitacao_reverte_historico_e_preserva_incerteza(self):
        self.exigir_falha_local()

    def exigir_falha_local(self):
        self.preparar()
        original = self.s._registrar_auditoria_cursor
        falhou = []
        def auditar(cursor, **kw):
            if kw["acao"] == "publicacao_confirmada":
                self.assertEqual(cursor.execute("SELECT COUNT(*) FROM publicacoes_enviadas WHERE fila_id=?", (self.fila_id,)).fetchone(), (1,))
                falhou.append(True)
                raise sqlite3.OperationalError("Falha local sintética depois do INSERT")
            return original(cursor, **kw)
        with patch.object(self.s, "_registrar_auditoria_cursor", side_effect=auditar):
            self.assertFalse(self.publicar())
        self.assertEqual(falhou, [True])
        self.assertEqual(len(self.aceitas), 1)
        self.assertEqual(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)), ("incerta",))
        self.assertEqual(self.linha("SELECT status FROM fila_publicacao WHERE id=?", (self.fila_id,)), ("mensagem_pronta",))
        self.assertIsNone(self.linha("SELECT id FROM publicacoes_enviadas WHERE fila_id=?", (self.fila_id,)))
        self.assertFalse(self.publicar())
        self.assertEqual(len(self.tentativas), 1)
        self.assertEqual(self.historicos(), self.anteriores)

    def test_falha_local_em_wal_preserva_registros(self):
        with contextlib.closing(sqlite3.connect(self.banco)) as con:
            self.assertEqual(con.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
        self.exigir_falha_local()

    def test_duas_tentativas_simultaneas_tem_um_unico_envio(self):
        self.preparar()
        inicio = threading.Barrier(2)
        entrou, liberar = threading.Event(), threading.Event()
        original = self.post
        def transporte(*args, **kw):
            entrou.set()
            self.assertTrue(liberar.wait(10))
            return original(*args, **kw)
        def publicar():
            inicio.wait(timeout=10)
            return self.publicar()
        with patch.object(self.http, "post", side_effect=transporte), ThreadPoolExecutor(max_workers=2) as pool:
            tarefas = [pool.submit(publicar) for _ in range(2)]
            try:
                self.assertTrue(entrou.wait(10))
            finally:
                liberar.set()
            resultados = [t.result(timeout=15) for t in tarefas]
        self.assertEqual(sorted(resultados), [False, True])
        self.assertEqual(len(self.tentativas), 1)
        self.assertEqual(self.linha("SELECT COUNT(*) FROM publicacoes_enviadas WHERE fila_id=?", (self.fila_id,)), (1,))
        self.assertEqual(self.historicos(), self.anteriores)

    def reiniciar_importacoes(self):
        for nome in ("seguranca_publicacao", "publicador_telegram", "desempenho"):
            sys.modules.pop(nome, None)
        self.s = importlib.import_module("seguranca_publicacao")
        self.enterContext(patch.object(self.s, "_terminal_interativo", return_value=True))
        self.modulos["publicador_telegram"] = importlib.import_module("publicador_telegram")

    def test_reinicio_preserva_confirmada_e_nao_reenvia(self):
        self.preparar()
        self.assertTrue(self.publicar())
        antes = self.f.registros(self.banco)
        self.reiniciar_importacoes()
        self.assertFalse(self.publicar())
        self.assertEqual(len(self.tentativas), 1)
        depois = self.f.registros(self.banco)
        # Só a nova tentativa bloqueada pode acrescentar auditoria.
        antes.pop("auditoria_publicacao")
        depois.pop("auditoria_publicacao")
        self.assertEqual(depois, antes)

    def test_reinicio_de_enviando_vira_incerta_sem_novo_envio(self):
        self.preparar()
        # Simula morte do processo imediatamente após a fronteira externa.
        self.modo_transporte = "interromper"
        with self.assertRaisesRegex(SystemExit, "interrupção sintética"):
            self.publicar()
        self.assertEqual(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)), ("enviando",))
        self.reiniciar_importacoes()
        ok, motivo, contagens = self.s.reconciliar_publicacoes_interrompidas(0)
        self.assertTrue(ok, motivo)
        self.assertEqual(contagens["envios_incerto"], 1)
        self.assertFalse(self.publicar())
        self.assertEqual(len(self.tentativas), 1)
        self.assertEqual(self.linha("SELECT estado FROM controle_publicacao WHERE fila_id=?", (self.fila_id,)), ("incerta",))
        self.assertEqual(self.historicos(), self.anteriores)

    def test_preco_invalido_na_coleta_nao_cria_fila(self):
        for preco in (0, -1, float("nan"), float("inf"), "100"):
            with self.subTest(preco=preco):
                for oferta in self.ofertas:
                    oferta["price"] = preco
                self.modulos["radar_mercadolivrre"].executar_radar()
                self.assertIsNone(self.linha("SELECT id FROM fila_publicacao WHERE item_id=?", (ITEM_ID,)))
        self.assertEqual(self.tentativas, [])
        self.assertEqual(self.historicos(), self.anteriores)

    def test_filtro_impede_coleta_de_termo_bloqueado(self):
        with contextlib.closing(sqlite3.connect(self.banco)) as con:
            con.execute("INSERT INTO trends(keyword,fonte,tipo,posicao) VALUES('vape','teste','crescimento',1)")
            con.commit()
        self.modulos["filtro_tendencias"].filtrar_tendencias()
        self.modulos["filtro_comercial"].filtrar_comercial()
        self.modulos["classificar_categorias"].classificar_categorias()
        self.coletar()
        self.assertEqual(self.linha("SELECT elegivel,motivo_bloqueio FROM trends WHERE keyword='vape'"), (0, "nicotina"))
        self.assertFalse(any((c.kwargs.get("params") or {}).get("q") == "vape" for c in self.http.get.call_args_list))
        self.assertEqual(self.tentativas, [])

    def test_trigger_adicionado_durante_revalidacao_nao_apaga_historico(self):
        self.preparar()
        original = self.get
        instalado = []
        def get_com_ddl(url, **kw):
            resposta = original(url, **kw)
            if url.endswith("/items/" + ITEM_ID):
                with contextlib.closing(sqlite3.connect(self.banco)) as con:
                    con.execute("CREATE TRIGGER risco_revalidacao AFTER UPDATE ON fila_publicacao BEGIN DELETE FROM publicacoes_enviadas; END")
                    con.commit()
                instalado.append(True)
            return resposta
        with patch.object(self.http, "get", side_effect=get_com_ddl):
            try:
                self.assertFalse(self.publicar())
            except RuntimeError as erro:
                self.assertIn("risco_revalidacao", str(erro))
        self.assertEqual(instalado, [True])
        self.assertEqual(self.tentativas, [])
        self.assertEqual(self.historicos(), self.anteriores)

    def test_trigger_adicionado_durante_ia_nao_apaga_historico(self):
        self.coletar()
        self.assertTrue(self.modulos["afiliado"].salvar_link_afiliado(self.fila_id))
        self.trigger_durante_ia = True
        with self.assertRaisesRegex(RuntimeError, "risco_copy"):
            self.modulos["processar_prontos"].processar_item(self.fila_id)
        self.assertEqual(self.tentativas, [])
        self.assertEqual(self.historicos(), self.anteriores)
        self.assertEqual(self.linha("SELECT status,mensagem_final FROM fila_publicacao WHERE id=?", (self.fila_id,)), ("pronto_publicar", None))

    def test_resposta_afiliado_de_outra_etiqueta_nao_vira_prova(self):
        self.coletar()
        self.tag_gerador = "outra-etiqueta-sintetica"
        self.assertFalse(self.modulos["afiliado"].salvar_link_afiliado(self.fila_id))
        self.edge.assert_called_once()
        self.assertIn("outra etiqueta", self.saida.getvalue())
        self.assertEqual(self.linha("SELECT affiliate_url,affiliate_url_verificada,status FROM fila_publicacao WHERE id=?", (self.fila_id,)), (None, 0, "aguardando_afiliado"))
        self.assertEqual(self.tentativas, [])


if __name__ == "__main__":
    unittest.main()

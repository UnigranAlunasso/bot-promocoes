"""OAuth exclusivamente sintético: arquivos descartáveis e rede real proibida."""
import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import httpx
from suporte_publicacao_isolada import instalar_barreira

APP = Path(__file__).resolve().parent.parent / "app"
ACCESS = "access-novo-exclusivamente-ficticio"
REFRESH = "refresh-novo-exclusivamente-ficticio"
SEGREDO = "segredo-cliente-exclusivamente-ficticio"


class OAuthSegurancaTest(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory(prefix="bot-oauth-offline-")
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name).resolve()
        self.config = self.raiz / "credenciais.fixture"
        self.enterContext(patch.dict(os.environ, {
            "BOT_PROMOCOES_CAMINHO_BANCO": str(self.raiz / "nunca-usar.db"),
        }, clear=True))
        self.addCleanup(instalar_barreira(self.raiz, permitir_filhos=True).close)
        self.enterContext(patch.object(sys, "path", [str(APP), *sys.path]))
        self.enterContext(patch.dict(sys.modules))
        for nome in ("credenciais_oauth", "renovar_token", "trocar_token", "oauth_mercadolivre"):
            sys.modules.pop(nome, None)
        self.cofre = importlib.import_module("credenciais_oauth")
        self.renovar = importlib.import_module("renovar_token")
        self.trocar = importlib.import_module("trocar_token")
        self.oauth = importlib.import_module("oauth_mercadolivre")
        self.agora = 2_000_000_000
        self.chamadas = []
        self.dados = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600}
        self.status = 200
        self.falha = None
        self.config.write_bytes(self.conteudo())
        self.anterior = self.config.read_bytes()
        self.transporte = httpx.MockTransport(self.responder)

    def conteudo(self, expira=1, access="access-antigo-ficticio", refresh="refresh-antigo-ficticio"):
        return ("# preservar comentario\r\nOUTRA='literal ${NAO_INTERPOLAR}' # intacto\r\n"
                "MERCADO_LIVRE_CLIENT_ID='cliente-ficticio'\r\n"
                f"MERCADO_LIVRE_CLIENT_SECRET='{SEGREDO}'\r\n"
                "MERCADO_LIVRE_REDIRECT_URI='https://mock.invalid/callback'\r\n"
                f"MERCADO_LIVRE_ACCESS_TOKEN='{access}'\r\n"
                f"MERCADO_LIVRE_REFRESH_TOKEN='{refresh}'\r\n"
                f"MERCADO_LIVRE_TOKEN_EXPIRA_EM={expira}\r\n").encode()

    def responder(self, pedido):
        self.chamadas.append(pedido)
        self.assertEqual(pedido.url.host, "api.mercadolibre.com")
        if self.falha: raise self.falha
        return httpx.Response(self.status, json=self.dados, request=pedido)

    def renovar_token(self, **kwargs):
        return self.renovar.renovar_token(self.config, transporte=self.transporte,
            agora=lambda: self.agora, **kwargs)

    def estado(self):
        return json.loads(Path(str(self.config) + ".oauth.estado.json").read_text(encoding="utf-8"))

    def test_atualiza_conjunto_em_uma_substituicao_preservando_outros_bytes(self):
        substituir = os.replace
        destinos = []
        def registrar(origem, destino):
            destinos.append(Path(destino))
            return substituir(origem, destino)
        with patch("credenciais_oauth.os.replace", side_effect=registrar):
            sucesso, codigo = self.renovar_token()
        self.assertTrue(sucesso, codigo)
        self.assertEqual(codigo, "renovacao_confirmada")
        self.assertEqual(destinos.count(self.config), 1)
        novo = self.config.read_bytes()
        self.assertIn(b"OUTRA='literal ${NAO_INTERPOLAR}' # intacto\r\n", novo)
        self.assertIn(ACCESS.encode(), novo)
        self.assertIn(REFRESH.encode(), novo)
        self.assertIn(str(self.agora + 3600).encode(), novo)
        self.assertEqual(len(self.chamadas), 1)
        self.assertEqual(self.estado()["estado"], "concluido")
        self.assertFalse(Path(str(self.config) + ".oauth.recuperacao").exists())
        self.assertEqual(list(self.raiz.glob(".tmp_oauth_*")), [])

    def test_respostas_invalidas_nao_alteram_credenciais_nem_repetem(self):
        casos = [[], None, {}, {"access_token": ACCESS, "expires_in": 3600},
                 dict(self.dados, expires_in=True), dict(self.dados, expires_in="3600"),
                 dict(self.dados, expires_in=0), dict(self.dados, expires_in=-1),
                 dict(self.dados, expires_in=10**30), dict(self.dados, access_token=[ACCESS]),
                 dict(self.dados, refresh_token="refresh-antigo-ficticio")]
        for indice, dados in enumerate(casos):
            with self.subTest(indice=indice):
                self.config = self.raiz / f"invalido-{indice}.fixture"
                self.config.write_bytes(self.anterior)
                self.chamadas.clear()
                self.dados = dados
                sucesso, codigo = self.renovar_token()
                self.assertFalse(sucesso)
                self.assertEqual(codigo, "resposta_invalida_reconciliacao_obrigatoria")
                self.assertEqual(self.config.read_bytes(), self.anterior)
                self.assertFalse(self.renovar_token()[0])
                self.assertEqual(len(self.chamadas), 1)

    def test_falha_na_preparacao_preserva_arquivo_e_bloqueia_repeticao(self):
        original = self.cofre.substituir_atomico
        def falhar(caminho, dados, **kw):
            if str(caminho).endswith(".oauth.recuperacao"): raise OSError(REFRESH)
            return original(caminho, dados, **kw)
        with patch.object(self.cofre, "substituir_atomico", side_effect=falhar):
            resultado = self.renovar_token()
        self.assertEqual(resultado, (False, "falha_persistencia_reconciliacao_obrigatoria"))
        self.assertEqual(self.config.read_bytes(), self.anterior)
        self.assertFalse(self.renovar_token()[0])
        self.assertEqual(len(self.chamadas), 1)

    def test_falha_replace_preserva_antigo_e_recuperacao_protegida(self):
        substituir = os.replace
        def falhar(origem, destino):
            if Path(destino) == self.config: raise OSError(REFRESH)
            return substituir(origem, destino)
        with patch("credenciais_oauth.os.replace", side_effect=falhar):
            sucesso, codigo = self.renovar_token()
        self.assertFalse(sucesso)
        self.assertEqual(codigo, "falha_persistencia_reconciliacao_obrigatoria")
        self.assertEqual(self.config.read_bytes(), self.anterior)
        recuperacao = Path(str(self.config) + ".oauth.recuperacao")
        self.assertIn(REFRESH.encode(), recuperacao.read_bytes())
        self.assertEqual(list(self.raiz.glob(".tmp_oauth_*")), [])
        self.assertFalse(self.renovar_token()[0])
        self.assertEqual(len(self.chamadas), 1)

    def test_access_ainda_valido_nao_consume_refresh(self):
        self.config.write_bytes(self.conteudo(expira=self.agora + 3600))
        self.assertEqual(self.renovar_token(), (True, "access_token_ainda_valido"))
        self.assertEqual(self.chamadas, [])

    def test_segunda_chamada_rele_arquivo_em_vez_de_ambiente_antigo(self):
        self.assertTrue(self.renovar_token()[0])
        with patch.dict(os.environ, {"MERCADO_LIVRE_REFRESH_TOKEN": "refresh-obsoleto-ficticio"}):
            self.assertTrue(self.renovar_token()[0])
        self.assertEqual(len(self.chamadas), 1)

    def test_timeout_apos_envio_exige_reconciliacao_persistente(self):
        self.falha = httpx.ReadTimeout("segredo " + REFRESH)
        self.assertEqual(self.renovar_token(), (False, "resultado_incerto_reconciliacao_obrigatoria"))
        self.assertEqual(self.config.read_bytes(), self.anterior)
        # Outra instância/processo lê a pendência; não há retry automático.
        self.assertEqual(self.renovar_token(), (False, "reconciliacao_obrigatoria"))
        self.assertEqual(len(self.chamadas), 1)

    def test_refresh_rejeitado_nao_e_reenviado(self):
        self.status, self.dados = 400, {"error": "invalid_grant", "error_description": REFRESH}
        self.assertEqual(self.renovar_token(), (False, "refresh_token_rejeitado"))
        self.assertEqual(self.renovar_token(), (False, "refresh_token_rejeitado"))
        self.assertEqual(len(self.chamadas), 1)
        self.assertEqual(self.config.read_bytes(), self.anterior)

    def test_estado_restaurado_antigo_nao_sobrescreve_geracao_atual(self):
        self.assertTrue(self.renovar_token()[0])
        self.config.write_bytes(self.anterior)
        self.assertEqual(self.renovar_token(), (False, "estado_local_desatualizado"))
        self.assertEqual(len(self.chamadas), 1)

    def test_editor_durante_http_nao_tem_dados_sobrescritos(self):
        alterado = self.anterior + b"OUTRA_NOVA=preservar\r\n"
        def responder(pedido):
            self.chamadas.append(pedido)
            self.config.write_bytes(alterado)
            return httpx.Response(200, json=self.dados, request=pedido)
        self.transporte = httpx.MockTransport(responder)
        self.assertEqual(self.renovar_token(), (False, "estado_local_desatualizado"))
        self.assertEqual(self.config.read_bytes(), alterado)
        self.assertFalse(self.renovar_token()[0])
        self.assertEqual(len(self.chamadas), 1)

    def test_caminho_relativo_rejeitado_sem_io_operacional(self):
        self.assertEqual(self.renovar.renovar_token("relativo.fixture", transporte=self.transporte),
                         (False, "caminho_configuracao_invalido"))
        self.assertEqual(self.chamadas, [])

    def test_lock_e_liberado_apos_excecao(self):
        armazenamento = self.cofre.ArmazenamentoOAuth(self.config)
        with self.assertRaisesRegex(RuntimeError, "ficticio"):
            with armazenamento.bloquear(0.5): raise RuntimeError("ficticio")
        self.assertTrue(self.renovar_token()[0])

    def test_lock_timeout_nao_inicia_http(self):
        armazenamento = self.cofre.ArmazenamentoOAuth(self.config)
        with armazenamento.bloquear(0.5):
            resultado = self.renovar_token(espera_bloqueio=0.05)
        self.assertEqual(resultado, (False, "bloqueio_timeout"))
        self.assertEqual(self.chamadas, [])

    def test_timeout_antes_http_nao_reserva_refresh(self):
        self.assertEqual(self.renovar_token(limite_segundos=0), (False, "timeout_antes_http"))
        self.assertEqual(self.chamadas, [])
        self.assertTrue(self.renovar_token()[0])

    def test_reautorizacao_usa_caminho_injetado_fora_do_cwd(self):
        anterior_cwd = Path.cwd()
        os.chdir(self.raiz)
        try:
            resultado = self.trocar.trocar_token(
                "https://mock.invalid/callback?code=codigo-ficticio&state=state-ficticio",
                "v" * 64, "state-ficticio", caminho_config=self.config,
                transporte=self.transporte, agora=lambda: self.agora)
        finally:
            os.chdir(anterior_cwd)
        self.assertTrue(resultado[0], resultado)
        self.assertIn(REFRESH.encode(), self.config.read_bytes())
        self.assertIn(str(self.agora + 3600).encode(), self.config.read_bytes())

    def test_diagnosticos_e_jornal_nao_expoem_credenciais(self):
        self.status = 403
        self.dados = {"error": REFRESH, "message": ACCESS, "error_description": SEGREDO}
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            resultado = self.renovar_token()
        texto = saida.getvalue() + str(resultado) + json.dumps(self.estado())
        for segredo in (ACCESS, REFRESH, SEGREDO): self.assertNotIn(segredo, texto)

    def test_prompt_sem_terminal_nao_abre_navegador(self):
        with patch.object(sys.stdin, "isatty", return_value=False), \
             patch("webbrowser.open", side_effect=AssertionError("Não abrir")), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.oauth.executar(caminho_config=self.config), 1)

    def test_state_errado_nao_inicia_troca(self):
        resultado = self.trocar.trocar_token(
            "https://mock.invalid/callback?code=codigo-ficticio&state=outro",
            "v" * 64, "state-ficticio", caminho_config=self.config, transporte=self.transporte)
        self.assertFalse(resultado[0])
        self.assertEqual(self.chamadas, [])

    def filho(self, *, morrer=False):
        # O helper injeta a barreira também no filho ANTES dos imports OAuth.
        codigo = f'''
import sys, os, json, time
from pathlib import Path
sys.path.insert(0, {str(APP)!r})
import httpx, renovar_token
raiz = Path({str(self.raiz)!r})
def responder(pedido):
    with (raiz / "requests.fixture").open("a", encoding="utf-8") as log: log.write("POST\\n")
    (raiz / "post-iniciado.fixture").write_text("sim", encoding="utf-8")
    if {morrer!r}: os._exit(9)
    time.sleep(0.4)
    return httpx.Response(200, json={{"access_token":{ACCESS!r},"refresh_token":{REFRESH!r},"expires_in":3600}}, request=pedido)
resultado = renovar_token.renovar_token({str(self.config)!r}, transporte=httpx.MockTransport(responder), agora=lambda:{self.agora})
print(json.dumps(resultado))
'''
        return subprocess.Popen([sys.executable, "-B", "-c", codigo],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def aguardar_inicio(self):
        fim = time.monotonic() + 5
        while not (self.raiz / "post-iniciado.fixture").exists():
            self.assertLess(time.monotonic(), fim, "Filho não iniciou o mock HTTP")
            time.sleep(0.01)

    def test_dois_processos_renovam_uma_vez_e_segundo_reconhece_atualizacao(self):
        primeiro = self.filho()
        segundo = None
        try:
            self.aguardar_inicio()
            segundo = self.filho()
            saida1, erros1 = primeiro.communicate(timeout=10)
            saida2, erros2 = segundo.communicate(timeout=10)
            self.assertEqual(primeiro.returncode, 0, erros1)
            self.assertEqual(segundo.returncode, 0, erros2)
            self.assertEqual(json.loads(saida1), [True, "renovacao_confirmada"])
            self.assertIn(json.loads(saida2)[1], ("tokens_ja_atualizados", "access_token_ainda_valido"))
            self.assertTrue(json.loads(saida2)[0])
            self.assertEqual((self.raiz / "requests.fixture").read_text().count("POST"), 1)
            for segredo in (ACCESS, REFRESH, SEGREDO): self.assertNotIn(segredo, saida1 + saida2 + erros1 + erros2)
        finally:
            for filho in (primeiro, segundo):
                if filho is not None and filho.poll() is None:
                    filho.kill()
                    filho.communicate(timeout=5)

    def test_processo_morto_libera_lock_e_pendencia_impede_novo_post(self):
        primeiro = self.filho(morrer=True)
        try:
            primeiro.communicate(timeout=10)
            self.assertEqual(primeiro.returncode, 9)
            segundo = self.filho()
            try:
                saida, erros = segundo.communicate(timeout=10)
                self.assertEqual(segundo.returncode, 0, erros)
                self.assertEqual(json.loads(saida), [False, "reconciliacao_obrigatoria"])
            finally:
                if segundo.poll() is None: segundo.kill(); segundo.communicate(timeout=5)
            self.assertEqual((self.raiz / "requests.fixture").read_text().count("POST"), 1)
        finally:
            if primeiro.poll() is None: primeiro.kill(); primeiro.communicate(timeout=5)

    def test_getpass_falha_sem_trocar_codigo_ou_expor_segredo(self):
        import getpass
        for erro in (getpass.GetPassWarning(SEGREDO), EOFError(SEGREDO), OSError(SEGREDO)):
            with self.subTest(tipo=type(erro).__name__), patch.object(sys.stdin, "isatty", return_value=True), \
                 patch("getpass.getpass", side_effect=erro), contextlib.redirect_stdout(io.StringIO()) as saida:
                self.assertEqual(self.oauth.executar(caminho_config=self.config, abrir_navegador=lambda _: True), 1)
                self.assertNotIn(SEGREDO, saida.getvalue())
                self.assertIn("terminal_protegido_falhou", saida.getvalue())
                self.assertEqual(self.chamadas, [])

    def test_imports_oauth_nao_carregam_dotenv_nem_iniciam_http(self):
        import dotenv
        with patch.object(dotenv, "load_dotenv", side_effect=AssertionError("Não carregar")), \
             patch("httpx.Client", side_effect=AssertionError("Não iniciar cliente")):
            for nome in ("renovar_token", "trocar_token", "oauth_mercadolivre"):
                importlib.reload(sys.modules[nome])
        self.assertEqual(self.chamadas, [])

    def test_jornal_desconhecido_bloqueia_sem_http(self):
        for estado in ({"versao": 99}, {"versao": True, "estado": "pronto", "refresh_utilizados": [],
                       "codigos_utilizados": [], "refresh_atual": None}):
            with self.subTest(estado=estado["versao"]):
                Path(str(self.config) + ".oauth.estado.json").write_text(json.dumps(estado))
                self.assertEqual(self.renovar_token(), (False, "estado_local_invalido"))
        self.assertEqual(self.chamadas, [])

    def test_falha_ao_liberar_lock_e_sinalizada_sem_repetir(self):
        original = self.cofre.ArmazenamentoOAuth._lock
        def falhar(fd, obter):
            if not obter: raise OSError("ficticio")
            return original(fd, obter)
        with patch.object(self.cofre.ArmazenamentoOAuth, "_lock", side_effect=falhar):
            self.assertEqual(self.renovar_token(), (False, "falha_liberar_bloqueio"))
        self.assertTrue(self.renovar_token()[0])
        self.assertEqual(len(self.chamadas), 1)

    def test_pkce_novo_reautoriza_refresh_rejeitado_e_atualiza_expiracao(self):
        self.status, self.dados = 400, {"error": "invalid_grant"}
        self.assertFalse(self.renovar_token()[0])
        self.status, self.dados = 200, {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600}
        urls = []
        def entrada(_):
            from urllib.parse import parse_qs, urlparse
            estado = parse_qs(urlparse(urls[0]).query)["state"][0]
            return f"https://mock.invalid/callback?code=codigo-novo-ficticio&state={estado}"
        def troca(*args, **kw):
            return self.trocar.trocar_token(*args, **kw, transporte=self.transporte, agora=lambda: self.agora)
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            resultado = self.oauth.executar(entrada_segura=entrada, abrir_navegador=lambda url: urls.append(url) or True,
                trocar_token_fn=troca, caminho_config=self.config)
        self.assertEqual(resultado, 0, saida.getvalue())
        self.assertEqual(self.estado()["estado"], "concluido")
        for segredo in (ACCESS, REFRESH, SEGREDO): self.assertNotIn(segredo, saida.getvalue())

    def test_fsync_falho_na_preparacao_nao_envia_http_e_limpa_temporario(self):
        with patch("credenciais_oauth.os.fsync", side_effect=OSError(SEGREDO)):
            resultado = self.renovar_token()
        self.assertEqual(resultado, (False, "falha_persistencia_antes_http"))
        self.assertEqual(self.chamadas, [])
        self.assertEqual(self.config.read_bytes(), self.anterior)
        self.assertEqual(list(self.raiz.glob(".tmp_oauth_*")), [])

    def test_permissoes_restritas_windows_ou_posix(self):
        self.assertTrue(self.renovar_token()[0])
        for caminho in (self.config, Path(str(self.config) + ".oauth.estado.json"), Path(str(self.config) + ".oauth.lock")):
            with self.subTest(tipo=caminho.suffix):
                if os.name != "nt":
                    self.assertEqual(caminho.stat().st_mode & 0o777, 0o600)
                    continue
                import ctypes
                from ctypes import wintypes as w
                api = ctypes.WinDLL("advapi32")
                kernel = ctypes.WinDLL("kernel32")
                obter = api.GetNamedSecurityInfoW
                obter.argtypes = [w.LPWSTR, w.DWORD, w.DWORD, w.LPVOID, w.LPVOID, w.LPVOID, w.LPVOID, ctypes.POINTER(w.LPVOID)]
                obter.restype = w.DWORD
                converter = api.ConvertSecurityDescriptorToStringSecurityDescriptorW
                converter.argtypes = [w.LPVOID, w.DWORD, w.DWORD, ctypes.POINTER(w.LPWSTR), w.LPVOID]
                converter.restype = w.BOOL
                kernel.LocalFree.argtypes = [w.LPVOID]
                descriptor, texto = w.LPVOID(), w.LPWSTR()
                try:
                    self.assertEqual(obter(str(caminho), 1, 4, None, None, None, None, ctypes.byref(descriptor)), 0)
                    self.assertTrue(converter(descriptor, 1, 4, ctypes.byref(texto), None))
                    self.assertTrue(texto.value.startswith("D:P"), texto.value)
                    self.assertEqual(texto.value.count("(A;"), 2)
                    for publico in (";;;WD)", ";;;AU)", ";;;BU)"):
                        self.assertNotIn(publico, texto.value)
                finally:
                    for ponteiro in (texto, descriptor):
                        if ponteiro: kernel.LocalFree(ctypes.cast(ponteiro, w.LPVOID))

    def test_falha_aplicar_permissoes_bloqueia_sem_http(self):
        with patch.object(self.cofre, "proteger_arquivo", side_effect=OSError(SEGREDO)):
            self.assertEqual(self.renovar_token(), (False, "falha_obter_bloqueio"))
        self.assertEqual(self.chamadas, [])
        self.assertEqual(self.config.read_bytes(), self.anterior)

    def test_403_na_verificacao_nao_consume_refresh(self):
        self.status, self.dados = 403, {"error": "forbidden"}
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertFalse(self.renovar.garantir_token_valido(self.config, transporte=self.transporte))
        self.assertEqual([p.method for p in self.chamadas], ["GET"])
        self.assertIn("validacao_access_inconclusiva", saida.getvalue())
        self.assertEqual(self.config.read_bytes(), self.anterior)

    def test_garantir_token_valido_preserva_get_post_get(self):
        def responder(pedido):
            self.chamadas.append(pedido)
            if pedido.method == "POST": return httpx.Response(200, json=self.dados, request=pedido)
            if len(self.chamadas) == 1: return httpx.Response(401, json={"error": "invalid_token"}, request=pedido)
            self.assertEqual(pedido.headers["Authorization"], "Bearer " + ACCESS)
            return httpx.Response(200, json={"id": 42}, request=pedido)
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertTrue(self.renovar.garantir_token_valido(self.config, transporte=httpx.MockTransport(responder),
                            agora=lambda: self.agora), saida.getvalue())
        self.assertEqual([p.method for p in self.chamadas], ["GET", "POST", "GET"])

    def test_verificar_access_retorna_booleano_ou_none_sem_post(self):
        for status, dados, esperado in ((200, {"id": 42}, True), (401, {}, False), (403, {}, None)):
            self.status, self.dados = status, dados
            self.assertIs(self.renovar.verificar_access_token(self.config, transporte=self.transporte), esperado)
        self.assertTrue(all(p.method == "GET" for p in self.chamadas))

    def test_configuracao_duplicada_nao_inicia_http(self):
        self.config.write_bytes(self.anterior + b"MERCADO_LIVRE_REFRESH_TOKEN=outro-ficticio\n")
        self.assertEqual(self.renovar_token(), (False, "estado_local_invalido"))
        self.assertEqual(self.chamadas, [])

    def test_interrupcao_apos_envio_fica_incerta_sem_retry(self):
        self.falha = KeyboardInterrupt()
        self.assertEqual(self.renovar_token(), (False, "resultado_incerto_reconciliacao_obrigatoria"))
        self.assertFalse(self.renovar_token()[0])
        self.assertEqual(len(self.chamadas), 1)

    def test_cliente_rejeitado_nao_e_diagnosticado_como_refresh_expirado(self):
        self.status, self.dados = 400, {"error": "invalid_client", "error_description": SEGREDO}
        self.assertEqual(self.renovar_token(), (False, "cliente_oauth_rejeitado"))
        self.assertEqual(self.renovar_token(), (False, "cliente_oauth_rejeitado"))
        self.assertEqual(len(self.chamadas), 1)

    def test_requisicao_oauth_nao_aceita_outro_endpoint(self):
        with self.assertRaises(self.cofre.ErroOAuth) as erro:
            self.cofre.requisicao("GET", "https://api.telegram.org/", transporte=self.transporte,
                                 fim=time.monotonic() + 5)
        self.assertEqual(erro.exception.codigo, "endpoint_oauth_bloqueado")
        self.assertEqual(self.chamadas, [])

    def test_falha_jornal_apos_replace_nao_restaura_refresh_antigo(self):
        salvar = self.cofre.ArmazenamentoOAuth.salvar_estado
        def falhar(armazenamento, estado):
            if estado["estado"] == "concluido": raise OSError(SEGREDO)
            return salvar(armazenamento, estado)
        with patch.object(self.cofre.ArmazenamentoOAuth, "salvar_estado", falhar):
            resultado = self.renovar_token()
        self.assertEqual(resultado, (False, "falha_persistencia_reconciliacao_obrigatoria"))
        self.assertIn(REFRESH.encode(), self.config.read_bytes())
        self.assertTrue(Path(str(self.config) + ".oauth.recuperacao").exists())
        self.assertEqual(self.renovar_token(), (False, "reconciliacao_obrigatoria"))
        self.assertEqual(len(self.chamadas), 1)

    def test_barreira_impede_artefatos_oauth_fora_do_temporario(self):
        for nome in ("credenciais-falsas.oauth.lock", "credenciais-falsas.oauth.recuperacao", ".tmp_oauth_falso"):
            with self.subTest(tipo=nome), self.assertRaisesRegex(AssertionError, "Artefato OAuth"):
                sys.audit("open", str(self.raiz.parent / nome), "w", os.O_WRONLY | os.O_CREAT)

    def test_codigo_pkce_rejeitado_nao_invalida_tokens_anteriores_validos(self):
        self.config.write_bytes(self.conteudo(expira=self.agora + 3600))
        self.status, self.dados = 400, {"error": "invalid_grant"}
        resultado = self.trocar.trocar_token(
            "https://mock.invalid/callback?code=recusado-ficticio&state=state-ficticio",
            "v" * 64, "state-ficticio", caminho_config=self.config, transporte=self.transporte)
        self.assertEqual(resultado, (False, "codigo_oauth_rejeitado"))
        self.assertEqual(self.renovar_token(), (True, "access_token_ainda_valido"))
        self.assertEqual(len(self.chamadas), 1)


if __name__ == "__main__":
    unittest.main()

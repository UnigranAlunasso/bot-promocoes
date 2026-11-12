"""Respostas OAuth fictícias, com a barreira operacional instalada pelo fixture."""
import contextlib
import gzip
import io
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import httpx
import test_oauth_seguranca as fixtures


class OAuthRespostasTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.OAuthSegurancaTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.falha_leitura = None
        self.ao_ler = None

    def preparar(self, status=200, dados=None, *, bruto=None, gzip_=False,
                 codificacao=None, tamanho_trecho=37):
        if bruto is None:
            bruto = json.dumps(self.f.dados if dados is None else dados).encode()
        if gzip_:
            bruto = gzip.compress(bruto)
            codificacao = "gzip"
        self.bruto = bruto
        teste = self

        class Fluxo(httpx.SyncByteStream):
            def __iter__(self):
                for inicio in range(0, len(bruto), tamanho_trecho):
                    if teste.ao_ler:
                        teste.ao_ler()
                    if teste.falha_leitura:
                        raise teste.falha_leitura
                    yield bruto[inicio:inicio + tamanho_trecho]

        def responder(pedido):
            self.f.chamadas.append(pedido)
            self.assertEqual(pedido.method, "POST")
            self.assertEqual(str(pedido.url), self.f.cofre.URL_TOKEN)
            headers = {"Content-Encoding": codificacao} if codificacao else {}
            # stream= evita pré-descompactação pelo construtor do MockTransport.
            return httpx.Response(status, headers=headers, stream=Fluxo(), request=pedido)

        self.f.transporte = httpx.MockTransport(responder)

    def executar(self):
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            resultado = self.f.renovar_token()
        for segredo in (fixtures.ACCESS, fixtures.REFRESH, fixtures.SEGREDO):
            self.assertNotIn(segredo, saida.getvalue() + repr(resultado))
        return resultado

    def rejeitado(self, codigo, *, estado="incerto"):
        self.assertEqual(self.executar(), (False, codigo))
        self.assertEqual(self.f.config.read_bytes(), self.f.anterior)
        self.assertEqual(self.f.estado()["estado"], estado)
        self.assertFalse(Path(str(self.f.config) + ".oauth.recuperacao").exists())
        self.assertEqual(len(self.f.chamadas), 1)
        self.assertFalse(self.executar()[0])
        self.assertEqual(len(self.f.chamadas), 1, "Não repetir o POST reservado")

    def test_200_json_oauth_valido_confirma_uma_vez(self):
        self.preparar()
        self.assertEqual(self.executar(), (True, "renovacao_confirmada"))
        self.assertEqual(len(self.f.chamadas), 1)
        self.assertEqual(self.f.estado()["estado"], "concluido")

    def test_200_gzip_valido_confirma_tokens(self):
        self.preparar(gzip_=True)
        self.assertEqual(self.executar(), (True, "renovacao_confirmada"))
        self.assertIn(fixtures.REFRESH.encode(), self.f.config.read_bytes())
        self.assertEqual(len(self.f.chamadas), 1)
        self.assertEqual(self.f.chamadas[0].headers["Accept-Encoding"], "gzip, identity")

    def test_400_invalid_grant_comprimido_confirma_recusa(self):
        self.preparar(400, {"error": "invalid_grant", "error_description": fixtures.REFRESH}, gzip_=True)
        self.rejeitado("refresh_token_rejeitado", estado="rejeitado")

    def test_401_invalid_client_json_confirma_recusa(self):
        self.preparar(401, {"error": "invalid_client", "error_description": fixtures.SEGREDO})
        self.rejeitado("cliente_oauth_rejeitado", estado="cliente_rejeitado")

    def test_400_json_desconhecido_preserva_status_e_incerteza(self):
        self.preparar(400, {"error": fixtures.SEGREDO})
        self.rejeitado("http_400_reconciliacao_obrigatoria")

    def test_401_json_sem_recusa_oauth_reconhecida_preserva_incerteza(self):
        self.preparar(401, {"error": "unauthorized"})
        self.rejeitado("http_401_reconciliacao_obrigatoria")

    def test_403_gzip_nao_e_sucesso_nem_recusa_de_refresh(self):
        self.preparar(403, {"error": "forbidden", "message": fixtures.SEGREDO}, gzip_=True)
        self.rejeitado("http_403_reconciliacao_obrigatoria")

    def test_403_gzip_nao_confirma_mesmo_contendo_tokens(self):
        self.preparar(403, gzip_=True)
        self.rejeitado("http_403_reconciliacao_obrigatoria")

    def test_json_malformado_nao_persiste_nem_repete(self):
        self.preparar(bruto=b'{"access_token":')
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_json_com_chaves_duplicadas_continua_bloqueado(self):
        bruto = json.dumps(self.f.dados).encode()[:-1] + b',"expires_in":3600}'
        self.preparar(bruto=bruto)
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_resposta_sem_refresh_obrigatorio_continua_bloqueada(self):
        self.preparar(dados={"access_token": fixtures.ACCESS, "expires_in": 3600})
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_campos_adicionais_decimais_validos_nao_invalidam_oauth(self):
        self.preparar(dados=dict(self.f.dados, extra={"decimal": 1.25, "lista": [0.5]}))
        self.assertEqual(self.executar(), (True, "renovacao_confirmada"))
        self.assertEqual(len(self.f.chamadas), 1)

    def test_expiracao_decimal_nao_enfraquece_contrato(self):
        self.preparar(dados=dict(self.f.dados, expires_in=3600.0))
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_numero_nao_finito_continua_bloqueado(self):
        self.preparar(bruto=json.dumps(dict(self.f.dados, extra=float("nan"))).encode())
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_corpo_identity_maior_que_limite_nao_persiste(self):
        self.preparar(dados=dict(self.f.dados, extra="x" * 17000))
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_gzip_expansivo_rejeitado_antes_de_alocar_corpo_inteiro(self):
        self.preparar(dados=dict(self.f.dados, extra="x" * 2_000_000), gzip_=True,
                      tamanho_trecho=100000)
        self.assertLess(len(self.bruto), 16384)
        criar = self.f.cofre.zlib.decompressobj
        limites = []
        teste = self

        class DecoderLimitado:
            def __init__(self, *args):
                self.decoder = criar(*args)

            def decompress(self, dados, max_length=0):
                limites.append(max_length)
                teste.assertGreater(max_length, 0, "Descompactação sem limite de alocação")
                teste.assertLessEqual(max_length, 16385)
                return self.decoder.decompress(dados, max_length)

            def __getattr__(self, nome):
                return getattr(self.decoder, nome)

        with patch.object(self.f.cofre.zlib, "decompressobj", side_effect=DecoderLimitado):
            self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")
        self.assertTrue(limites, "A rejeição precisa exercitar o decoder gzip limitado")

    def test_gzip_no_limite_descompactado_e_aceito(self):
        base = dict(self.f.dados, extra="")
        base["extra"] = "x" * (16384 - len(json.dumps(base).encode()))
        self.assertEqual(len(json.dumps(base).encode()), 16384)
        self.preparar(dados=base, gzip_=True, tamanho_trecho=1)
        self.assertEqual(self.executar(), (True, "renovacao_confirmada"))

    def test_limite_comprimido_tambem_interrompe_gzip_com_metadados_excessivos(self):
        comprimido = bytearray(gzip.compress(json.dumps(self.f.dados).encode()))
        comprimido[3] |= 8  # FNAME: metadados que não geram bytes no JSON.
        comprimido[10:10] = b"f" * 33000 + b"\x00"
        self.preparar(bruto=bytes(comprimido), codificacao="gzip")
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_gzip_truncado_nao_confirma_tokens(self):
        self.preparar(bruto=gzip.compress(json.dumps(self.f.dados).encode())[:-8], codificacao="gzip")
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_gzip_concatenado_nao_ignora_segundo_membro(self):
        self.preparar(bruto=gzip.compress(json.dumps(self.f.dados).encode()) + gzip.compress(b"extra"),
                      codificacao="gzip")
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_gzip_corrompido_nao_confirma_nem_expoe_excecao(self):
        comprimido = bytearray(gzip.compress(json.dumps(self.f.dados).encode()))
        comprimido[-8] ^= 1  # CRC inválido, apesar de JSON descompactável.
        self.preparar(bruto=bytes(comprimido), codificacao="gzip")
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_codificacao_desconhecida_nao_executa_decoder(self):
        self.preparar(codificacao="desconhecida")
        self.rejeitado("resposta_invalida_reconciliacao_obrigatoria")

    def test_timeout_durante_corpo_apos_envio_continua_incerto(self):
        self.preparar()
        self.falha_leitura = httpx.ReadTimeout(fixtures.SEGREDO)
        self.rejeitado("resultado_incerto_reconciliacao_obrigatoria")

    def test_prazo_vencido_durante_corpo_nao_confirma(self):
        self.preparar()
        relogio = [time.monotonic()]
        self.ao_ler = lambda: relogio.__setitem__(0, relogio[0] + 100)
        with patch.object(self.f.cofre.time, "monotonic", side_effect=lambda: relogio[0]):
            self.assertEqual(self.executar(), (False, "resultado_incerto_reconciliacao_obrigatoria"))
        self.assertEqual(len(self.f.chamadas), 1)
        self.assertEqual(self.f.config.read_bytes(), self.f.anterior)
        self.assertEqual(self.f.estado()["estado"], "incerto")

    def test_journal_incerto_anterior_permanece_byte_a_byte_sem_post(self):
        self.preparar(gzip_=True)
        estado = dict(versao=1, estado="incerto", refresh_utilizados=[self.f.cofre.digest("refresh-antigo-ficticio")],
                      codigos_utilizados=[], refresh_atual=None)
        journal = Path(str(self.f.config) + ".oauth.estado.json")
        journal.write_text(json.dumps(estado), encoding="utf-8")
        anterior = journal.read_bytes()
        self.assertEqual(self.executar(), (False, "reconciliacao_obrigatoria"))
        self.assertEqual(journal.read_bytes(), anterior)
        self.assertEqual(self.f.config.read_bytes(), self.f.anterior)
        self.assertEqual(self.f.chamadas, [])

    def test_parser_journal_continua_rejeitando_decimais(self):
        self.assertIsNone(self.f.cofre.json_estrito(b'{"versao":1.0}'))

    def test_pkce_futuro_preserva_historico_da_tentativa_incerta(self):
        journal = Path(str(self.f.config) + ".oauth.estado.json")
        referencia = self.f.cofre.digest("refresh-antigo-ficticio")
        journal.write_text(json.dumps(dict(versao=1, estado="incerto", refresh_utilizados=[referencia],
                                          codigos_utilizados=[], refresh_atual=None)), encoding="utf-8")
        resultado = self.f.trocar.trocar_token(
            "https://mock.invalid/callback?code=codigo-novo-ficticio&state=state-ficticio",
            "v" * 64, "state-ficticio", caminho_config=self.f.config,
            transporte=self.f.transporte, agora=lambda: self.f.agora)
        self.assertEqual(resultado, (True, "autorizacao_confirmada"))
        estado = self.f.estado()
        self.assertEqual(estado["refresh_utilizados"], [referencia])
        self.assertEqual(estado["codigos_utilizados"], [self.f.cofre.digest("codigo-novo-ficticio")])
        self.assertEqual(estado["estado"], "concluido")
        self.assertEqual(len(self.f.chamadas), 1)

    def test_cli_exibe_somente_codigo_sanitizado_e_retorna_falha(self):
        self.preparar(403, {"error": fixtures.SEGREDO}, gzip_=True)
        renovar = self.f.renovar.renovar_token
        def executar_isolado(caminho):
            return renovar(caminho, transporte=self.f.transporte, agora=lambda: self.f.agora)
        with patch.object(self.f.renovar, "renovar_token", side_effect=executar_isolado), \
                contextlib.redirect_stdout(io.StringIO()) as saida:
            resultado = self.f.renovar.executar(["--renovar-supervisionado", "--config", str(self.f.config)])
        self.assertEqual(resultado, 2)
        self.assertEqual(saida.getvalue(), "http_403_reconciliacao_obrigatoria\n")
        self.assertEqual(len(self.f.chamadas), 1)
        self.assertEqual(self.f.config.read_bytes(), self.f.anterior)


if __name__ == "__main__":
    unittest.main()

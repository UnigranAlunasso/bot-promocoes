"""CLI e durabilidade OAuth: fixtures privadas temporárias, sem rede real."""
import contextlib
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_oauth_seguranca as fixtures


class PreparacaoOAuthTest(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.OAuthSegurancaTest()
        self.f.setUp()  # Barreiras de arquivos, rede, browser e subprocessos.
        self.addCleanup(self.f.doCleanups)
        self.m=self.f.cofre

    def test_cli_config_explicita_encaminhada_sem_ler_default(self):
        with patch.object(self.f.oauth,'executar',return_value=0) as executar:
            self.assertEqual(self.f.oauth.main(['--config',str(self.f.config)]),0)
        executar.assert_called_once_with(caminho_config=str(self.f.config))

    def test_cli_sem_config_preserva_padrao(self):
        with patch.object(self.f.oauth,'executar',return_value=1) as executar:
            self.assertEqual(self.f.oauth.main([]),1)
        executar.assert_called_once_with(caminho_config=None)

    def test_cli_erro_nao_repete_argumentos_ou_segredos(self):
        for args in (['--token','SEGREDO_FICTICIO'],['--config'],['--config','relativo.fixture']):
            saida=io.StringIO()
            with patch.object(self.f.oauth,'executar',side_effect=AssertionError('NAO INICIAR')), \
                    contextlib.redirect_stderr(saida),contextlib.redirect_stdout(saida):
                try: retorno=self.f.oauth.main(args)
                except SystemExit as erro: retorno=erro.code
            self.assertEqual(retorno,2)
            self.assertNotIn('SEGREDO_FICTICIO',saida.getvalue())
            self.assertNotIn('relativo.fixture',saida.getvalue())

    def test_cli_config_real_dos_modulos_com_transporte_falso(self):
        urls=[]
        def entrada(_):
            from urllib.parse import parse_qs,urlsplit
            state=parse_qs(urlsplit(urls[0]).query)['state'][0]
            return f'https://mock.invalid/callback?code=codigo-novo-ficticio&state={state}'
        executar=self.f.oauth.executar
        def executar_injetado(**kw):
            def trocar(*args,**opcoes):
                return self.f.trocar.trocar_token(*args,**opcoes,transporte=self.f.transporte,agora=lambda:self.f.agora)
            return executar(**kw,entrada_segura=entrada,abrir_navegador=lambda u:urls.append(u) or True,trocar_token_fn=trocar)
        saida=io.StringIO()
        with patch.object(self.f.oauth,'executar',side_effect=executar_injetado),contextlib.redirect_stdout(saida):
            self.assertEqual(self.f.oauth.main(['--config',str(self.f.config)]),0)
        self.assertEqual(len(self.f.chamadas),1)
        self.assertIn(fixtures.REFRESH.encode(),self.f.config.read_bytes())
        for valor in (fixtures.ACCESS,fixtures.REFRESH,fixtures.SEGREDO,'codigo-novo-ficticio'):
            self.assertNotIn(valor,saida.getvalue())

    def test_substituicao_sincroniza_pai_depois_da_troca(self):
        arquivo=self.f.raiz/'atomico.fixture'
        arquivo.write_bytes(b'antigo-ficticio')
        vistos=[]
        def sincronizar(caminho):
            self.assertEqual(arquivo.read_bytes(),b'novo-ficticio')
            vistos.append(caminho)
        with patch.object(self.m,'_sincronizar_diretorio',side_effect=sincronizar):
            self.m.substituir_atomico(arquivo,b'novo-ficticio',esperado=b'antigo-ficticio')
        self.assertEqual(vistos,[arquivo])

    def test_falha_diretorio_apos_troca_nao_afirma_rollback(self):
        arquivo=self.f.raiz/'incerto.fixture'
        arquivo.write_bytes(b'antigo-ficticio')
        with patch.object(self.m,'_sincronizar_diretorio',side_effect=OSError(fixtures.SEGREDO)):
            with self.assertRaises(self.m.ErroPersistenciaIncertaOAuth) as erro:
                self.m.substituir_atomico(arquivo,b'novo-ficticio')
        self.assertTrue(erro.exception.alteracao_local_realizada)
        self.assertEqual(str(erro.exception),'durabilidade_persistencia_oauth_nao_confirmada')
        self.assertEqual(arquivo.read_bytes(),b'novo-ficticio')

    def test_posix_abre_sincroniza_e_fecha_diretorio(self):
        # Simula apenas syscalls do ramo POSIX: não muda a plataforma dos fixtures.
        arquivo=self.f.raiz/'posix.fixture'
        eventos=[]
        with patch.object(self.m.os,'name','posix'), \
                patch.object(self.m.os,'open',side_effect=lambda p,f:eventos.append(('open',p,f)) or 987), \
                patch.object(self.m.os,'fsync',side_effect=lambda fd:eventos.append(('fsync',fd))), \
                patch.object(self.m.os,'close',side_effect=lambda fd:eventos.append(('close',fd))):
            self.m._sincronizar_diretorio(arquivo)
        self.assertEqual(eventos[0][1],str(self.f.raiz))
        self.assertEqual(eventos[1:],[('fsync',987),('close',987)])

    def test_posix_fecha_diretorio_se_fsync_falhar(self):
        arquivo=self.f.raiz/'posix.fixture'
        with patch.object(self.m.os,'name','posix'),patch.object(self.m.os,'open',return_value=987), \
                patch.object(self.m.os,'fsync',side_effect=OSError('FICTICIO')),patch.object(self.m.os,'close') as fechar:
            with self.assertRaises(OSError): self.m._sincronizar_diretorio(arquivo)
        fechar.assert_called_once_with(987)

    def test_windows_nao_tenta_fsync_em_diretorio(self):
        arquivo=self.f.raiz/'windows.fixture'
        with patch.object(self.m.os,'name','nt'),patch.object(self.m.os,'open',side_effect=AssertionError('NAO ABRIR')):
            self.m._sincronizar_diretorio(arquivo)

    def falhar_sincronizacao(self,alvo):
        def sincronizar(caminho):
            a=self.m.ArmazenamentoOAuth(self.f.config)
            if (alvo=='config' and caminho==self.f.config
                    or alvo=='candidato' and caminho==a.recuperacao and caminho.exists()
                    or alvo=='remocao' and caminho==a.recuperacao and not caminho.exists()
                    or alvo=='journal_final' and caminho==a.journal
                        and json.loads(caminho.read_bytes())['estado']=='concluido'):
                raise OSError(fixtures.SEGREDO)
        return sincronizar

    def test_falha_durabilidade_reserva_nao_faz_post_e_pendencia_bloqueia(self):
        with patch.object(self.m,'_sincronizar_diretorio',side_effect=OSError(fixtures.SEGREDO)):
            self.assertEqual(self.f.renovar_token(),(False,'durabilidade_pre_http_nao_confirmada'))
        self.assertEqual(self.f.estado()['estado'],'pendente')
        self.assertEqual(self.f.config.read_bytes(),self.f.anterior)
        self.assertEqual(self.f.renovar_token(),(False,'reconciliacao_obrigatoria'))
        self.assertFalse(self.f.chamadas)

    def test_falha_durabilidade_config_preserva_novos_tokens_e_candidato(self):
        with patch.object(self.m,'_sincronizar_diretorio',side_effect=self.falhar_sincronizacao('config')):
            self.assertEqual(self.f.renovar_token(),(False,'durabilidade_persistencia_oauth_nao_confirmada'))
        self.assertIn(fixtures.REFRESH.encode(),self.f.config.read_bytes())
        self.assertTrue(Path(str(self.f.config)+'.oauth.recuperacao').exists())
        self.assertEqual(self.f.estado()['estado'],'incerto')
        self.assertEqual(self.f.renovar_token(),(False,'reconciliacao_obrigatoria'))
        self.assertEqual(len(self.f.chamadas),1)

    def test_falha_durabilidade_candidato_preserva_antigo_e_nao_repete(self):
        with patch.object(self.m,'_sincronizar_diretorio',side_effect=self.falhar_sincronizacao('candidato')):
            self.assertEqual(self.f.renovar_token(),(False,'durabilidade_persistencia_oauth_nao_confirmada'))
        self.assertEqual(self.f.config.read_bytes(),self.f.anterior)
        self.assertTrue(Path(str(self.f.config)+'.oauth.recuperacao').exists())
        self.assertEqual(self.f.renovar_token(),(False,'reconciliacao_obrigatoria'))
        self.assertEqual(len(self.f.chamadas),1)

    def test_falha_durabilidade_journal_final_preserva_candidato(self):
        with patch.object(self.m,'_sincronizar_diretorio',side_effect=self.falhar_sincronizacao('journal_final')):
            self.assertEqual(self.f.renovar_token(),(False,'durabilidade_persistencia_oauth_nao_confirmada'))
        self.assertIn(fixtures.REFRESH.encode(),self.f.config.read_bytes())
        self.assertTrue(Path(str(self.f.config)+'.oauth.recuperacao').exists())
        self.assertEqual(self.f.estado()['estado'],'incerto')
        self.assertEqual(self.f.renovar_token(),(False,'reconciliacao_obrigatoria'))
        self.assertEqual(len(self.f.chamadas),1)

    def test_falha_durabilidade_remocao_nao_confirma_e_bloqueia_reinicio(self):
        with patch.object(self.m,'_sincronizar_diretorio',side_effect=self.falhar_sincronizacao('remocao')):
            self.assertEqual(self.f.renovar_token(),(False,'durabilidade_persistencia_oauth_nao_confirmada'))
        self.assertIn(fixtures.REFRESH.encode(),self.f.config.read_bytes())
        self.assertEqual(self.f.estado()['estado'],'incerto')
        self.assertEqual(self.f.renovar_token(),(False,'reconciliacao_obrigatoria'))
        self.assertEqual(len(self.f.chamadas),1)

    def test_config_alterada_entre_autorizacao_e_retorno_bloqueia_antes_post(self):
        urls=[]
        editado=self.f.anterior+b"OUTRA_CONFERENCIA=ficticia\n"
        def entrada(_):
            from urllib.parse import parse_qs,urlsplit
            state=parse_qs(urlsplit(urls[0]).query)['state'][0]
            self.f.config.write_bytes(editado)
            return f'https://mock.invalid/callback?code=codigo-novo-ficticio&state={state}'
        def trocar(*args,**kw):
            return self.f.trocar.trocar_token(*args,**kw,transporte=self.f.transporte)
        with contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.f.oauth.executar(caminho_config=self.f.config,
                entrada_segura=entrada,abrir_navegador=lambda u:urls.append(u) or True,trocar_token_fn=trocar),1)
        self.assertIn('estado_local_desatualizado',saida.getvalue())
        self.assertEqual(self.f.config.read_bytes(),editado)
        self.assertFalse(self.f.chamadas)

    def test_ordem_duravel_reserva_antes_post_e_credenciais_antes_remocao(self):
        vistos=[]
        a=self.m.ArmazenamentoOAuth(self.f.config)
        def sincronizar(caminho):
            vistos.append(caminho)
            if caminho==a.recuperacao and not caminho.exists():
                self.assertEqual(self.f.estado()['estado'],'concluido')
                self.assertIn(fixtures.REFRESH.encode(),self.f.config.read_bytes())
        def responder(pedido):
            self.assertEqual(vistos,[a.journal])
            self.assertEqual(self.f.estado()['estado'],'pendente')
            return self.f.responder(pedido)
        import httpx
        self.f.transporte=httpx.MockTransport(responder)
        with patch.object(self.m,'_sincronizar_diretorio',side_effect=sincronizar):
            self.assertEqual(self.f.renovar_token(),(True,'renovacao_confirmada'))
        self.assertEqual(vistos,[a.journal,a.recuperacao,self.f.config,a.journal,a.recuperacao])
        self.assertEqual(len(self.f.chamadas),1)


if __name__=='__main__': unittest.main()

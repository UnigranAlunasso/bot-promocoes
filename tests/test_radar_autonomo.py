"""Somente SQLite temporário, relógio e transportes fictícios."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import contextlib
import importlib
import io
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch
import test_revisao_persistente as fixtures


class RadarAutonomoTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.RevisaoPersistenteTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.m = importlib.import_module("radar_autonomo")
        self.dir = self.f.f.raiz/"radar_autonomo"
        self.config = {a:"MLB"+str(8000+i) for i,a in enumerate(self.m.AREAS)}  # FICTÍCIOS.
        self.fila = self.f.abrir()
        self.instante = datetime.now(timezone.utc)
        self.oferta = {**self.f.oferta,"observado_em":self.instante.isoformat()}
        self.resultado = dict(perfil="homologacao_coleta", modalidade="automatico", publicacao=False,
            ofertas=[self.oferta], ordem_revisao=[0], sucesso=True, http_status=200, motivo=None)
        self.chamadas = []

    def coletar(self, area, categoria, *, produtos_recentes, revisita=None):
        self.chamadas.append((area,categoria,produtos_recentes))
        return deepcopy(self.resultado)

    def abrir(self): return self.m.abrir_radar(self.dir, categorias=self.config)

    def executar(self,h,**kw):
        return h.executar_se_devido(fila=self.fila, coletar=self.coletar, habilitado=True, agora=kw.pop("agora",10000), **kw)

    def test_desabilitado_nao_chama_coletor(self):
        with self.abrir() as h:
            r = h.executar_se_devido(fila=None, coletar=Mock(side_effect=AssertionError("NAO")))
            self.assertEqual(r["estado"],"DESABILITADO")

    def test_historico_dedicado_reabre_sem_duplicar_ou_promover(self):
        with self.abrir() as h: self.assertEqual(self.executar(h)["estado"],"COLETADO")
        with self.abrir() as h:
            self.assertEqual(self.executar(h,agora=10900)["estado"],"COLETADO")
            self.assertEqual(len(h.listar(self.oferta,grau_verificacao="OBSERVADO")),1)
            self.assertFalse(h.listar(self.oferta,grau_verificacao="COMERCIAL_VERIFICADO"))
        self.assertEqual(len(self.fila.listar()),1)
        self.assertEqual(self.chamadas[0][0],"informatica")
        self.assertEqual(self.chamadas[1][0],"eletronicos")
        self.assertIn(self.oferta["product_id"],self.chamadas[1][2])

    def test_oito_categorias_rotacionam_e_intervalo_sobrevive_reinicio(self):
        for i in range(9):
            with self.abrir() as h:
                self.executar(h,agora=10000+i*900)
                self.assertEqual(self.executar(h,agora=10001+i*900)["estado"],"AGUARDANDO")
        self.assertEqual([c[0] for c in self.chamadas],[*self.m.AREAS,"informatica"])

    def test_403_bloqueia_novas_coletas_mesmo_apos_reinicio(self):
        self.resultado.update(sucesso=False,http_status=403,motivo="http_403",ofertas=[],ordem_revisao=[])
        with self.abrir() as h: self.executar(h)
        with self.abrir() as h:
            self.assertEqual(self.executar(h,agora=100000)["estado"],"BLOQUEADO")
        self.assertEqual(len(self.chamadas),1)

    def test_negativa_nao_e_perdida_quando_o_payload_for_invalido(self):
        self.resultado.update(http_status=401,ofertas="INVALIDO")
        with self.abrir() as h:
            self.executar(h)
            self.assertEqual(self.executar(h,agora=100000)["estado"],"BLOQUEADO")

    def test_falha_rede_sem_conclusao_confirmada_bloqueia_sem_retry(self):
        self.resultado.update(sucesso=False,motivo="falha_conexao",ofertas=[],ordem_revisao=[],http_status=None)
        with self.abrir() as h:
            self.assertEqual(self.executar(h)["estado"],"BLOQUEADO")
            self.assertEqual(self.executar(h,agora=10900)["estado"],"BLOQUEADO")
            self.resultado.update(sucesso=True,motivo=None,http_status=200)
            self.assertEqual(self.executar(h,agora=11800)["estado"],"BLOQUEADO")
        self.assertEqual(len(self.chamadas),1)

    def test_crash_durante_coleta_exige_reconciliacao_sem_repetir(self):
        with self.abrir() as h:
            with patch.object(self,"coletar",side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.executar(h)
        with self.abrir() as h:
            self.assertEqual(self.executar(h,agora=100000)["codigo"],"interrupcao_incerta")
        self.assertFalse(self.chamadas)

    def test_importacao_pendente_retomada_sem_rede_nem_duplicata(self):
        with self.abrir() as h:
            with patch.object(self.fila,"adicionar_coleta",side_effect=RuntimeError("FICTICIO")), self.assertRaises(RuntimeError):
                self.executar(h)
        with self.abrir() as h:
            self.assertEqual(self.executar(h,agora=100000)["estado"],"IMPORTACAO_RECUPERADA")
        self.assertEqual(len(self.chamadas),1)
        self.assertEqual(len(self.fila.listar()),1)

    def test_lock_impede_execucoes_concorrentes(self):
        with self.abrir() as h:
            with self.m._exclusivo(self.dir), self.assertRaisesRegex(ValueError,"ja_em_execucao"):
                self.executar(h)
        self.assertFalse(self.chamadas)

    def test_comparacao_observada_nao_e_desconto_comercial(self):
        with self.abrir() as h:
            for dias,preco in ((5,150),(2,140)):
                momento=self.instante-timedelta(days=dias)
                h.registrar({**self.oferta,"preco":preco,"observado_em":momento.isoformat()},agora=momento)
            c = h.comparar_observado(self.oferta)
            self.assertTrue(c["queda_observada"])
            self.assertEqual(c["menor_preco_observado"],140)
            self.assertFalse(c["desconto_comercial_comprovado"])
            with self.assertRaisesRegex(ValueError,"nao_promove"): h.preparar_pacote_comercial(self.oferta)

    def test_outro_vendedor_nao_compoe_historico(self):
        with self.abrir() as h:
            for dias in (5,2):
                momento=self.instante-timedelta(days=dias)
                h.registrar({**self.oferta,"vendedor":200,"preco":200,"observado_em":momento.isoformat()},agora=momento)
            self.assertFalse(h.comparar_observado(self.oferta)["historico_observado_suficiente"])

    def test_gift_card_so_e_nominal_com_valor_brl_explicito(self):
        for nome,esperado in (("Gift Card R$ 100,00",True),("Cartão presente R$ 100",True),
                ("Gift card modelo 100",False),("Gift Card USD 100",False),("Produto R$ 100",False),
                ("Gift Card 100 reais",True),("Gift Card R$100,0011",False)):
            self.assertEqual(self.m.gift_card_nominal({**self.oferta,"nome":nome}),esperado)

    def test_gift_nominal_perde_prioridade_e_produtos_diversificam(self):
        gift={**self.oferta,"nome":"Gift card R$ 100", "item_id":"MLB910002","product_id":"MLB910001"}
        self.resultado.update(ofertas=[gift,self.oferta],ordem_revisao=[0,1])
        with self.abrir() as h: self.executar(h)
        fichas=self.fila.listar()
        self.assertEqual(fichas[0]["oferta"]["product_id"],self.oferta["product_id"])

    def test_trigger_homonimo_e_banco_sem_marca_rejeitados(self):
        with self.abrir() as h:
            h._conexao.execute("CREATE TRIGGER nocivo AFTER INSERT ON recentes BEGIN DELETE FROM recentes; END")
            h._conexao.commit()
            with self.assertRaisesRegex(ValueError,"esquema_radar"): h.status()
            with self.assertRaisesRegex(ValueError,"esquema_radar"): h.registrar(self.oferta)

    def test_tokens_futuros_so_no_provedor_e_sem_renovacao_por_padrao(self):
        provedor=Mock(return_value="token-exclusivamente-ficticio")
        coletar=self.m.criar_coletor(provedor)
        modulo=importlib.import_module("homologar_coleta")
        with patch.object(modulo,"_supervisionar",return_value=deepcopy(self.resultado)) as supervisor:
            coletar("informatica","MLB8000",produtos_recentes=("MLB900001",))
        provedor.assert_called_once_with(permitir_renovacao=False)
        self.assertEqual(supervisor.call_args.args[0].ignorar_produto,("MLB900001",))

    def test_journal_oauth_incerto_sinalizado_pelo_provedor_bloqueia(self):
        provedor=Mock(side_effect=RuntimeError("SEGREDO_FICTICIO_NAO_EXIBIR"))
        with self.abrir() as h:
            r=h.executar_se_devido(fila=self.fila,coletar=self.m.criar_coletor(provedor),habilitado=True,agora=10000)
            self.assertEqual(r["estado"],"BLOQUEADO")
            self.assertEqual(self.executar(h,agora=100000)["codigo"],"oauth_nao_confirmado")
            self.assertNotIn("SEGREDO_FICTICIO",json.dumps(h.status()))

    def test_desbloqueio_exige_confirmacao_individual(self):
        with self.abrir() as h:
            with self.assertRaises(ValueError): h.desbloquear("SIM")

    def test_cli_desabilitado_nao_abre_armazenamento_ou_pede_token(self):
        with patch.object(self.m,"abrir_radar",side_effect=AssertionError("NAO ABRIR")), \
                patch("getpass.getpass",side_effect=AssertionError("NAO PEDIR")), contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.m.main(["executar","--diretorio",str(self.dir)]),0)
        self.assertIn("DESABILITADO",saida.getvalue())

    def test_banco_sem_marca_nao_e_adotado(self):
        self.dir.mkdir()
        banco=self.dir/"radar.sqlite3"
        with sqlite3.connect(banco) as con: con.execute("CREATE TABLE historico_alheio(id)")
        antes=banco.read_bytes()
        with self.assertRaisesRegex(ValueError,"nao_reconhecido"):
            with self.abrir(): pass
        self.assertEqual(banco.read_bytes(),antes)

    def test_falha_local_depois_de_importar_replay_nao_duplica(self):
        with self.abrir() as h:
            original=self.fila.adicionar_coleta
            def importar(pacote):
                original(pacote)
                raise RuntimeError("confirmação local perdida FICTICIA")
            with patch.object(self.fila,"adicionar_coleta",side_effect=importar),self.assertRaises(RuntimeError): self.executar(h)
        with self.abrir() as h: self.executar(h,agora=100000)
        self.assertEqual(len(self.fila.listar()),1)
        self.assertEqual(len(self.chamadas),1)

    def test_oportunidades_despriorizam_nominal_e_nao_inventam_vantagem(self):
        self.fila.adicionar(self.oferta)
        self.fila.adicionar({**self.oferta,"item_id":"MLB910002","product_id":"MLB910001","nome":"Gift Card R$ 100"})
        with self.abrir() as h:
            lista=h.oportunidades(self.fila)
        self.assertEqual(lista[0]["motivo"],"historico_observado_insuficiente")
        self.assertEqual(lista[-1]["motivo"],"gift_card_valor_nominal")
        self.assertTrue(all(not r["publicacao_autorizada"] for r in lista))

    def test_trabalho_critico_rollback_delete_wal_preserva_capturas(self):
        for modo in ("DELETE","WAL"):
            with self.abrir() as h:
                h._conexao.execute("PRAGMA journal_mode="+modo)
                self.resultado["ofertas"]=[self.oferta,{**self.oferta,"item_id":"MLB910002","preco":-1}]
                self.resultado["ordem_revisao"]=[0,1]
                self.assertEqual(self.executar(h,agora=10000 if modo=="DELETE" else 100000)["estado"],"ADIADO")
                self.assertFalse(h.listar(self.oferta,grau_verificacao="OBSERVADO"))

    def test_timeout_posterior_preserva_resultados_validos_mas_exige_reconciliacao(self):
        self.resultado.update(sucesso=False,motivo="timeout")
        with self.abrir() as h:
            self.assertEqual(self.executar(h)["estado"],"BLOQUEADO")
            self.assertEqual(self.executar(h,agora=10900)["estado"],"BLOQUEADO")
            self.assertEqual(len(h.listar(self.oferta,grau_verificacao="OBSERVADO")),1)
        self.assertEqual(len(self.fila.listar()),1)

    def test_relogio_persistido_infinito_e_rejeitado(self):
        with self.abrir() as h:
            h._conexao.execute("UPDATE agenda SET proxima=?",(float("inf"),)); h._conexao.commit()
            with self.assertRaisesRegex(ValueError,"estado_radar_invalido"): h.status()

    def test_api_experimental_nao_altera_esquema_permanente(self):
        with self.abrir() as h:
            with self.assertRaisesRegex(ValueError,"executar_se_devido"):
                h.reservar_categoria(tuple(self.config))
            with self.assertRaisesRegex(ValueError,"nao_promove"):
                h.construir_evidencia(self.oferta)
            self.assertEqual(h.status()["fase"],"PRONTO")


if __name__ == "__main__": unittest.main()

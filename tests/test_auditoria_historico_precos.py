"""Regressões dos defeitos reproduzidos na auditoria do commit 8c2985c.

SQLite só em temporários, HTTP bloqueado e relógio fictício na fronteira de
captura, delegando sempre ao validador real de observações.
"""
import contextlib
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_radar_autonomo as fixtures
from suporte_publicacao_isolada import instalar_barreira


class AuditoriaHistoricoPrecosTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.RadarAutonomoTest()
        self.f.setUp()  # Barreiras antes de importar a aplicação.
        self.addCleanup(self.f.doCleanups)
        self.m, self.fila = self.f.m, self.f.fila
        self.t0 = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
        self.agora = self.t0
        ofertas = importlib.import_module("ofertas_catalogo")
        criar = ofertas.criar_observacao_preco
        def capturar(*a, **kw):
            if kw.get("agora") is None: kw["agora"] = self.agora
            return criar(*a, **kw)
        self.enterContext(patch.object(ofertas, "criar_observacao_preco", side_effect=capturar))

    def oferta(self, horas=0, preco=100, **dados):
        return {**self.f.oferta, "observado_em": (self.t0+timedelta(hours=horas)).isoformat(),
                "preco": preco, **dados}

    def gravar(self, h, horas, preco=100, **dados):
        o = self.oferta(horas, preco, **dados)
        h.registrar(o, agora=self.t0+timedelta(hours=horas))
        return o

    def pacote(self, ofertas):
        return dict(perfil="homologacao_coleta", modalidade="automatico", publicacao=False,
            ofertas=ofertas, ordem_revisao=list(range(len(ofertas))), sucesso=True, http_status=200, motivo=None)

    def ciclo(self, h, horas, ofertas):
        self.agora = self.t0+timedelta(hours=horas)
        return h.executar_se_devido(fila=self.fila, coletar=lambda *a,**kw:self.pacote(ofertas),
            habilitado=True, agora=self.agora.timestamp())

    def test_duas_capturas_totais_em_dias_distintos_ainda_nao_bastam(self):
        with self.f.abrir() as h:
            self.gravar(h,0,150)
            atual=self.gravar(h,24,100)
            self.assertEqual(len(h.listar(atual,grau_verificacao="OBSERVADO")),2)
            self.assertEqual(h.comparar_observado(atual),dict(historico_observado_suficiente=False,
                menor_preco_observado=None,queda_observada=False,desconto_comercial_comprovado=False))

    def test_duas_anteriores_mais_atual_identificam_queda_observada(self):
        with self.f.abrir() as h:
            self.gravar(h,0,150)
            self.gravar(h,24,130)
            atual=self.gravar(h,30,100)
            c=h.comparar_observado(atual)
            self.assertTrue(c["historico_observado_suficiente"])
            self.assertEqual(c["menor_preco_observado"],130)
            self.assertTrue(c["queda_observada"])
            self.assertFalse(c["desconto_comercial_comprovado"])

    def test_suficiente_com_preco_igual_ou_maior_sem_queda(self):
        with self.f.abrir() as h:
            self.gravar(h,0,100)
            self.gravar(h,24,120)
            for preco in (100,150):
                c=h.comparar_observado(self.oferta(30,preco))
                self.assertTrue(c["historico_observado_suficiente"])
                self.assertEqual(c["menor_preco_observado"],100)
                self.assertFalse(c["queda_observada"])

    def test_vendedores_diferentes_nao_compartilham_referencia(self):
        with self.f.abrir() as h:
            self.gravar(h,0,150,vendedor=200)
            self.gravar(h,24,140,vendedor=200)
            self.assertFalse(h.comparar_observado(self.oferta(30,100))["historico_observado_suficiente"])

    def test_variacao_nula_e_ids_diferentes_nao_compartilham_referencia(self):
        with self.f.abrir() as h:
            self.gravar(h,0,150,variacao={"id":7})
            self.gravar(h,24,140,variacao={"id":7})
            for id in (None,8):
                c=h.comparar_observado(self.oferta(30,100,variacao={"id":id}))
                self.assertFalse(c["historico_observado_suficiente"])
            self.assertTrue(h.comparar_observado(self.oferta(30,100,variacao={"id":7}))["queda_observada"])

    def test_product_id_tambem_participa_da_identidade(self):
        with self.f.abrir() as h:
            self.gravar(h,0,150)
            self.gravar(h,24,140)
            self.assertFalse(h.comparar_observado(self.oferta(30,100,product_id="MLB999999"))["historico_observado_suficiente"])

    def test_replay_identico_nao_duplica_e_preco_conflitante_e_rejeitado(self):
        with self.f.abrir() as h:
            self.gravar(h,0,100)
            self.assertFalse(h.registrar(self.oferta(),agora=self.t0))
            with self.assertRaisesRegex(ValueError,"observacao_conflitante"):
                h.registrar(self.oferta(preco=90),agora=self.t0)
            linhas=h.listar(self.oferta(),grau_verificacao="OBSERVADO")
            self.assertEqual(len(linhas),1)
            self.assertEqual(linhas[0]["price"],100)

    def test_offsets_do_mesmo_instante_nao_criam_captura_extra(self):
        with self.f.abrir() as h:
            self.gravar(h,0)
            local=self.t0.astimezone(timezone(timedelta(hours=-4)))
            self.assertFalse(h.registrar(self.oferta(observado_em=local.isoformat()),agora=local))
            self.assertEqual(h.listar(self.oferta(),grau_verificacao="OBSERVADO")[0]["observado_em"],self.t0.isoformat())

    def test_data_sem_timezone_e_futura_sao_rejeitadas_na_captura(self):
        with self.f.abrir() as h:
            for data in (self.t0.replace(tzinfo=None).isoformat(),self.oferta(1)["observado_em"]):
                with self.assertRaisesRegex(ValueError,"observacao_preco_invalida"):
                    h.registrar(self.oferta(observado_em=data),agora=self.t0)

    def test_dias_civis_diferentes_mas_menos_de_24h_nao_bastam(self):
        with self.f.abrir() as h:
            self.gravar(h,11,150)  # 23h UTC de 01/11
            self.gravar(h,12,140)  # 00h UTC de 02/11
            self.assertFalse(h.comparar_observado(self.oferta(13,100))["historico_observado_suficiente"])

    def test_janela_exclui_futuro_e_mais_de_30_dias(self):
        with self.f.abrir() as h:
            self.gravar(h,-24*31,200)
            self.gravar(h,-24,150)
            self.gravar(h,24,160)
            self.assertFalse(h.comparar_observado(self.oferta(0,100))["historico_observado_suficiente"])

    def test_fronteira_30_dias_e_microsegundos(self):
        with self.f.abrir() as h:
            self.gravar(h,-24*30,200)
            self.gravar(h,-24,150)
            self.assertTrue(h.comparar_observado(self.oferta(0,100))["queda_observada"])
            # Captura imediatamente anterior é lida; a atual e futura não.
            self.gravar(h,0,100)
            instante=(self.t0+timedelta(microseconds=1)).isoformat()
            self.assertEqual(h.comparar_observado(self.oferta(preco=90,observado_em=instante))["menor_preco_observado"],100)

    def test_reabertura_preserva_capturas_e_comparacao(self):
        for horas,preco in ((0,150),(24,140),(30,100)):
            with self.f.abrir() as h: self.gravar(h,horas,preco)
        with self.f.abrir() as h:
            self.assertEqual(len(h.listar(self.oferta(30),grau_verificacao="OBSERVADO")),3)
            self.assertTrue(h.comparar_observado(self.oferta(30))["queda_observada"])

    def test_fluxo_agenda_grava_todas_ofertas_mas_revisa_uma_por_produto(self):
        ofertas=[self.oferta(),self.oferta(item_id="MLB900003",vendedor=200,preco=110)]
        with self.f.abrir() as h:
            self.ciclo(h,0,ofertas)
            self.assertEqual(len(h.listar(ofertas[0],grau_verificacao="OBSERVADO")),1)
            self.assertEqual(len(h.listar(ofertas[1],grau_verificacao="OBSERVADO")),1)
        self.assertEqual(len(self.fila.listar()),1)

    def test_cli_de_homologacao_importa_revisao_sem_alimentar_historico(self):
        entrada=importlib.import_module("homologar_coleta")
        with self.f.abrir() as h:
            with patch.object(entrada,"_supervisionar",return_value=self.pacote([self.oferta()])), \
                    patch("getpass.getpass",return_value="token-exclusivamente-ficticio"), \
                    patch.object(sys.stdin,"isatty",return_value=True), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(entrada.main(["--homologacao","--termo","fone ficticio", "--diretorio-revisao",
                    str(self.fila._repositorio.raiz)]),0)
            self.assertEqual(len(self.fila.listar()),1)
            self.assertEqual(h.listar(self.oferta(),grau_verificacao="OBSERVADO"),[])

    def test_mesma_captura_em_categorias_diferentes_nao_duplica(self):
        with self.f.abrir() as h:
            self.ciclo(h,0,[self.oferta()])
            self.ciclo(h,0.25,[self.oferta()])  # Replay de captura, ainda dentro dos 15 minutos.
            self.assertEqual(h.status()["cursor"],2)
            self.assertEqual(len(h.listar(self.oferta(),grau_verificacao="OBSERVADO")),1)

    def test_oportunidades_usa_captura_recente_sem_alterar_ficha_antiga(self):
        self.fila.adicionar(self.oferta(0,150))
        antes=self.fila.ficha(1)
        with self.f.abrir() as h:
            for horas,preco in ((0,150),(24,140),(30,100)): self.gravar(h,horas,preco)
            self.assertTrue(h.comparar_observado(self.oferta(30,100))["queda_observada"])
            r=h.oportunidades(self.fila)[0]
            self.assertEqual(r["preco"],100)
            self.assertTrue(r["comparacao"]["historico_observado_suficiente"])
            self.assertTrue(r["comparacao"]["queda_observada"])
        self.assertEqual(self.fila.ficha(1),antes)

    def test_dedup_por_produto_prioriza_anuncio_com_historico_suficiente(self):
        self.fila.adicionar(self.oferta(0,150))
        outro=dict(item_id="MLB900003",vendedor=200)
        self.fila.adicionar(self.oferta(30,130,**outro))
        with self.f.abrir() as h:
            self.gravar(h,0,150)
            self.gravar(h,0,100,**outro)
            self.gravar(h,24,120,**outro)
            self.gravar(h,30,130,**outro)
            self.assertTrue(h.comparar_observado(self.oferta(30,130,**outro))["historico_observado_suficiente"])
            r=h.oportunidades(self.fila)
            self.assertEqual(len(r),1)
            self.assertEqual(r[0]["item_id"],outro["item_id"])
            self.assertTrue(r[0]["comparacao"]["historico_observado_suficiente"])

    def test_commit_concluido_com_excecao_preserva_importacao_pendente(self):
        with self.f.abrir() as h:
            salvar=h._salvar_pendente
            def falhar_depois(*a,**kw):
                salvar(*a,**kw)
                raise RuntimeError("FICTICIO: erro depois do commit")
            with patch.object(h,"_salvar_pendente",side_effect=falhar_depois):
                self.assertEqual(self.ciclo(h,0,[self.oferta()])["estado"],"ADIADO")
            self.assertEqual(len(h.listar(self.oferta(),grau_verificacao="OBSERVADO")),1)
            self.assertEqual(h.status()["fase"],"PENDENTE_IMPORTACAO")
            self.assertIsNotNone(h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0])
            self.assertEqual(self.fila.listar(),[])
            # A retomada importa localmente antes de considerar outra coleta.
            self.assertEqual(self.ciclo(h,1,[])["estado"],"IMPORTACAO_RECUPERADA")
            self.assertEqual(len(self.fila.listar()),1)
            self.assertIsNone(h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0])

    def test_recuperacao_local_pendente_sem_repetir_coleta(self):
        with self.f.abrir() as h:
            with patch.object(self.fila,"adicionar_coleta",side_effect=RuntimeError("FICTICIO")),self.assertRaises(RuntimeError):
                self.ciclo(h,0,[self.oferta()])
        with self.f.abrir() as h:
            coletar=lambda *a,**kw:self.fail("recuperação local não deve consultar rede")
            r=h.executar_se_devido(fila=self.fila,coletar=coletar,habilitado=True,agora=(self.t0+timedelta(hours=1)).timestamp())
            self.assertEqual(r["estado"],"IMPORTACAO_RECUPERADA")
        self.assertEqual(len(self.fila.listar()),1)

    def test_falha_sql_no_backoff_apos_commit_preserva_importacao(self):
        conectar=sqlite3.connect  # Mantém o conector protegido da barreira existente.
        falhou=[False]
        class Conexao(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if sql == "UPDATE agenda SET falhas=?,proxima=? WHERE id=1" and not falhou[0]:
                    falhou[0]=True
                    raise sqlite3.OperationalError("FICTICIO: falha no backoff após commit")
                return super().execute(sql,parameters)
        def abrir(*a,**kw):
            kw["factory"]=Conexao
            return conectar(*a,**kw)
        with patch("sqlite3.connect",side_effect=abrir),self.f.abrir() as h:
            resultado=self.pacote([self.oferta()])
            resultado.update(sucesso=False,motivo="http_500",http_status=500)
            r=h.executar_se_devido(fila=self.fila,coletar=lambda *a,**kw:resultado,
                habilitado=True,agora=self.t0.timestamp())
            self.assertTrue(falhou[0])
            self.assertEqual(r["estado"],"ADIADO")
            self.assertEqual(h.status()["fase"],"PENDENTE_IMPORTACAO")
            self.assertIsNotNone(h._conexao.execute("SELECT pendente FROM agenda").fetchone()[0])
            self.assertEqual(len(h.listar(self.oferta(),grau_verificacao="OBSERVADO")),1)
            self.assertFalse(self.fila.listar())

    def test_rotacao_2h_exclusao_6h_e_suficiencia_apenas_aos_30h_no_caso_estavel(self):
        revisitas=[]
        verificacoes={}
        def coletar(area,categoria,*,produtos_recentes,revisita=None):
            n=self.m.AREAS.index(area)
            o=self.oferta(observado_em=self.agora.isoformat(),item_id=f"MLB{920000+n}",product_id=f"MLB{930000+n}")
            if revisita is None and o["product_id"] in produtos_recentes: return self.pacote([])
            if n == 0: revisitas.append((self.agora-self.t0).total_seconds()/3600)
            return self.pacote([o])
        with self.f.abrir() as h:
            for i in range(121):
                self.agora=self.t0+timedelta(seconds=900*i)
                h.executar_se_devido(fila=self.fila,coletar=coletar,habilitado=True,agora=self.agora.timestamp())
                if i in (0,96,120):
                    verificacoes[i]=h.oportunidades(self.fila)[0]["comparacao"]["historico_observado_suficiente"]
            self.assertEqual(revisitas,[0,6,12,18,24,30])
            self.assertEqual(verificacoes,{0:False,96:False,120:True})
            self.assertEqual(len(self.fila.listar()),8)


class ReinicioProcessoHistoricoAuditoriaTest(unittest.TestCase):
    def test_tres_processos_reabrem_mesmo_historico_e_identificam_queda(self):
        with tempfile.TemporaryDirectory(prefix="bot-auditoria-historico-") as pasta:
            raiz=Path(pasta)
            ambiente={"BOT_PROMOCOES_CAMINHO_BANCO":str(raiz/"nunca-operacional.sqlite3"),"PYTHON_DOTENV_DISABLED":"1"}
            with patch.dict(os.environ,ambiente,clear=True),instalar_barreira(raiz,permitir_filhos=True):
                app=str(Path(__file__).resolve().parents[1]/"app")
                codigo=(f"import sys;sys.path.insert(0,{app!r});\n"
                    "import json\nfrom datetime import datetime,timezone\n"
                    "from radar_autonomo import abrir_radar\nfrom modalidades_radar import AREAS\n"
                    "t=datetime.fromisoformat(sys.argv[2])\n"
                    "o=dict(nome='FICTICIO',product_id='MLB900001',item_id='MLB900002',vendedor=100,"
                    "variacao={'id':None},moeda='BRL',preco=float(sys.argv[3]),observado_em=t.isoformat())\n"
                    "config={a:'MLB'+str(8000+i) for i,a in enumerate(AREAS)}\n"
                    "with abrir_radar(sys.argv[1],categorias=config) as h:\n"
                    " h.registrar(o,agora=t)\n"
                    " print(json.dumps(dict(quantidade=len(h.listar(o,grau_verificacao='OBSERVADO')),comparacao=h.comparar_observado(o))))\n")
                for data,preco,quantidade in (("2026-11-01T12:00:00+00:00",150,1),
                        ("2026-11-02T12:00:00+00:00",140,2),("2026-11-02T18:00:00+00:00",100,3)):
                    r=subprocess.run([sys.executable,"-B","-c",codigo,str(raiz/"radar_autonomo"),data,str(preco)],
                        capture_output=True,text=True,encoding="utf-8",env=ambiente,timeout=30)
                    self.assertEqual(r.returncode,0,r.stderr)
                    resultado=json.loads(r.stdout)
                    self.assertEqual(resultado["quantidade"],quantidade)
                self.assertTrue(resultado["comparacao"]["queda_observada"])
                self.assertFalse(resultado["comparacao"]["desconto_comercial_comprovado"])


if __name__ == "__main__": unittest.main()

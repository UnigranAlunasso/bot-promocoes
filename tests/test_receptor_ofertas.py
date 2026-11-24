"""Eventos locais fictícios com rede, processos e armazenamento operacional bloqueados."""
import importlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from suporte_publicacao_isolada import instalar_barreira


class ReceptorOfertasTest(unittest.TestCase):
    def setUp(self):
        pasta = self.enterContext(tempfile.TemporaryDirectory())
        self.addCleanup(instalar_barreira(Path(pasta)).close)
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "app"), *sys.path]))
        self.m = importlib.import_module("receptor_ofertas")
        self.evento = dict(plataforma="telegram", fonte_id=-100001, mensagem_id=10,
                          instante="2026-11-18T10:00:00-04:00",
                          oferta=dict(nome="Mouse fictício", preco=100, moeda="BRL",
                                      url="https://www.mercadolivre.com.br/p/MLB100?wid=MLB200"))
        self.r = self.m.ReceptorOfertas([("telegram", -100001), ("telegram", -100002),
                                       ("feed_parceiro", "parceiro-01")])

    def test_permissao_exige_par_plataforma_e_id_estavel(self):
        self.assertEqual(self.m.ReceptorOfertas().receber(self.evento)["codigo"], "fonte_nao_permitida")
        for tentativa in (dict(fonte_id=-100003), dict(plataforma="feed_parceiro", fonte_id="100001", mensagem_id="10")):
            self.assertEqual(self.r.receber(dict(self.evento, **tentativa))["codigo"], "fonte_nao_permitida")
        self.assertEqual(self.r.receber(dict(self.evento, fonte_id="@canal-semchip"))["codigo"],
                         "identidade_evento_invalida")
        self.assertEqual(self.r.receber(dict(self.evento, nome_fonte="Canal parecido"))["codigo"], "evento_invalido")
        evento = dict(self.evento, oferta=dict(self.evento["oferta"], origem="feed_parceiro"))
        self.assertEqual(self.r.receber(dict(evento, fonte_id=-100003))["codigo"], "fonte_nao_permitida")
        resultado = self.r.receber(evento)
        self.assertEqual(resultado["estado"], "IMPORTADA_PARA_REVISAO")
        self.assertEqual(resultado["declaracao"]["origem"]["fonte"], "telegram")
        self.assertIs(resultado["identidade_autenticada"], False)

    def test_configuracao_copiada_sem_confiar_em_nome_ou_flags_da_mensagem(self):
        fontes = [("telegram", -100001)]
        receptor = self.m.ReceptorOfertas(fontes)
        fontes.append(("telegram", -100003))
        self.assertEqual(receptor.receber(dict(self.evento, fonte_id=-100003))["codigo"], "fonte_nao_permitida")
        with self.assertRaisesRegex(ValueError, "fonte_permitida_invalida"):
            self.m.ReceptorOfertas([("telegram", "Canal Fictício")])
        self.assertEqual(receptor.receber(dict(self.evento, autorizada=True))["codigo"], "evento_invalido")

    def test_repeticao_conflito_fontes_distintas_e_deduplicacao_da_fila(self):
        original = self.r.receber(self.evento)
        editada = dict(self.evento, oferta=dict(self.evento["oferta"], preco=101))
        with patch.object(self.r._fila, "adicionar_coleta", wraps=self.r._fila.adicionar_coleta) as importar:
            replay = self.r.receber(self.evento)
            self.assertIs(replay["repetida"], True)
            self.assertEqual(replay["revisao"], original["revisao"])
            self.assertEqual(self.r.receber(editada)["codigo"], "mensagem_conflitante")
            importar.assert_not_called()
        for outra in (dict(self.evento, fonte_id=-100002),
                      dict(self.evento, plataforma="feed_parceiro", fonte_id="parceiro-01", mensagem_id="10")):
            resultado = self.r.receber(outra)
            self.assertEqual(resultado["estado"], "IMPORTADA_PARA_REVISAO")
            self.assertNotIn("repetida", resultado)
            self.assertEqual(resultado["revisao"]["fichas"]["deduplicadas"], 1)
        ficha, = self.r.fichas()
        self.assertEqual(ficha["grau_verificacao"], "OBSERVADO")
        self.assertEqual(ficha["oferta"]["preco"], 100)
        self.assertFalse(ficha["publicacao_autorizada"])
        self.assertFalse(ficha["comercial_verificado"])

    def test_falhas_sao_terminals_sem_reimportacao_ou_excecao_bruta(self):
        for codigo, alvo in (("adaptacao_nao_confirmada", "adaptar_oferta_externa"),
                             ("importacao_nao_confirmada", None)):
            receptor = self.m.ReceptorOfertas([("telegram", -100001)])
            pai, atributo = (self.m, alvo) if alvo else (receptor._fila, "adicionar_coleta")
            with patch.object(pai, atributo, side_effect=RuntimeError("SEGREDO_FICTICIO")) as operacao:
                resultado = receptor.receber(self.evento)
                repetido = receptor.receber(self.evento)
            operacao.assert_called_once()
            self.assertEqual((resultado["estado"], resultado["codigo"]), ("FALHA", codigo))
            self.assertTrue(repetido["repetida"])
            self.assertNotIn("SEGREDO_FICTICIO", repr(repetido))
            self.assertEqual(receptor.fichas(), [])

    def test_conserva_os_pendentes_sem_payload_rastreamento_ou_ficha(self):
        casos = (
            ("https://www.mercadolivre.com.br/p/MLB101#tracking_id=REMOVER&wid=MLB200", "identidade_nao_representavel_na_fila"),
            ("https://www.mercadolivre.com.br/up/MLBU301?wid=MLB200", "user_product_nao_representavel"),
            ("https://produto.mercadolivre.com.br/MLB-400-produto", "identidade_nao_representavel_na_fila"),
            ("https://meli.la/Sintetico?utm_source=REMOVER", "link_curto_nao_resolvido"),
        )
        for i, (url, codigo) in enumerate(casos, 30):
            evento = dict(self.evento, mensagem_id=i, oferta=dict(self.evento["oferta"], url=url))
            resultado = self.r.receber(evento)
            self.assertEqual((resultado["estado"], resultado["codigo"]), ("PENDENTE", codigo))
            self.assertEqual(resultado["declaracao"]["dados_publicos"]["preco"], 100)
            self.assertFalse(resultado["comissao_comprovada"])
            self.assertNotIn("REMOVER", repr(resultado))
        pendentes = self.r.pendencias()
        self.assertEqual(len(pendentes), 4)
        self.assertEqual(pendentes[0]["declaracao"]["seletores_url"]["fragmento"], {"item_id": "MLB200"})
        self.assertEqual(pendentes[1]["declaracao"]["identidades"]["user_product_id"], "MLBU301")
        self.assertEqual(pendentes[3]["declaracao"]["dados_publicos"]["url"], "https://meli.la/Sintetico")
        self.assertEqual(self.r.fichas(), [])

    def test_capacidade_sem_eviccao_e_tamanho_limite_em_bytes(self):
        r = self.m.ReceptorOfertas([("telegram", -100001)], limite_eventos=1)
        longo = dict(self.evento, oferta=dict(self.evento["oferta"], nome="á" * 4500))
        self.assertEqual(r.receber(longo)["codigo"], "evento_muito_grande")
        self.assertEqual(r.receber(self.evento)["estado"], "IMPORTADA_PARA_REVISAO")
        self.assertEqual(r.receber(dict(self.evento, mensagem_id=11))["codigo"], "limite_eventos_atingido")
        self.assertTrue(r.receber(self.evento)["repetida"])
        self.assertEqual(len(r.fichas()), 1)

    def test_rejeita_entradas_hostis_sem_reter_credenciais(self):
        for i, alteracao in enumerate((
            dict(oferta=dict(self.evento["oferta"], cookies="CREDENCIAL_FICTICIA")),
            dict(oferta=dict(self.evento["oferta"], url="https://meli.la/A?access_token=CREDENCIAL_FICTICIA")),
            dict(oferta=dict(self.evento["oferta"], url="https://meli.la/A#code=CREDENCIAL_FICTICIA")),
            dict(oferta=dict(self.evento["oferta"], nome=dict(token="CREDENCIAL_FICTICIA"))),
            dict(oferta=dict(self.evento["oferta"], preco=float("nan"))),
            dict(instante="2026-11-18T10:00:00"),
            dict(fonte_id=True),
        ), 50):
            resultado = self.r.receber(dict(self.evento, mensagem_id=i, **alteracao))
            self.assertEqual(resultado["estado"], "REJEITADA")
            self.assertNotIn("CREDENCIAL_FICTICIA", repr(resultado))
        self.assertNotIn("CREDENCIAL_FICTICIA", repr(vars(self.r)))
        self.assertEqual(self.r.pendencias(), [])
        self.assertEqual(self.r.fichas(), [])

    def test_vendedor_desconhecido_mantem_deduplicacao_de_oferta_conservadora(self):
        self.r.receber(self.evento)
        posterior = dict(self.evento, mensagem_id=11, instante="2026-11-18T10:01:00-04:00")
        self.assertEqual(self.r.receber(posterior)["revisao"]["fichas"]["criadas"], 1)
        self.assertTrue(self.r.receber(posterior)["repetida"])
        self.assertEqual(len(self.r.fichas()), 2)

"""Opções de catálogo e formulário: somente dados públicos sintéticos em temporários."""
from copy import deepcopy
from datetime import timedelta
import contextlib
import importlib
import io
import unittest
from unittest.mock import patch

import test_publicacao_assistida as assistida


class ConferenciaCatalogoTest(unittest.TestCase):
    def setUp(self):
        self.f = assistida.PublicacaoAssistidaTest()
        self.f.setUp()  # Barreira de rede/arquivos/SQLite antes dos imports.
        self.addCleanup(self.f.doCleanups)
        self.m, self.fila, self.s = self.f.m, self.f.fila, self.f.servico
        self.cli = importlib.import_module("publicar_assistido")
        # Identificadores públicos do caso relatado; demais fatos são fixtures,
        # não representam confirmação de dados atuais da oferta real.
        self.oferta = {**self.f.oferta, "nome": "Fone Soundcore Anker P20i", "preco": 129.,
            "product_id": "MLB24028629", "item_id": "MLB5410852112", "vendedor": 2440134845}
        self.fila.atualizar(self.f.id, self.oferta)
        self.fila.anexar_link_declarado(self.f.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.f.id)["contexto"])
        self.url = "https://www.mercadolivre.com.br/p/MLB24028629?product_trigger_id=MLB41678099&picker=true"
        self.cfg = dict(destino=assistida.DESTINO, bot_id=8986443550, bot_username="DrizvBot", canal_username="achadinhosclubr")
        self.c = deepcopy(self.f.conferencia)
        self.c.update(item_id=self.oferta["item_id"], seller_id=self.oferta["vendedor"], preco=129,
            selecao=dict(tipo="OPCAO_CATALOGO", cor="preto", product_id=self.oferta["product_id"],
                         cor_conferida=True, identidade_apos_selecao_conferida=True))

    def preparar(self):
        return self.s.conferir(self.f.id, **self.cfg, conferencia=self.c, destino_observado=self.url)

    def respostas(self):
        return [assistida.DESTINO, "achadinhosclubr", "8986443550", "DrizvBot", "SIM", self.url,
            "3", "preto", self.oferta["product_id"], self.oferta["item_id"], "2440134845", "129,00", "5_green",
            "SIM", "SIM", *(["SIM"] * len(self.m.DECLARACOES))]

    def test_opcao_catalogo_preta_com_variation_null_aceita_sem_inventar_id(self):
        p = self.preparar()
        self.assertIsNone(p["conferencia"]["variation_id"])
        self.assertEqual(p["selecao"]["tipo"], "OPCAO_CATALOGO")
        self.assertEqual(p["selecao"]["cor"], "preto")
        self.assertIn("Cor conferida: preto", p["mensagem"])
        self.assertNotIn("MLB41678099", str(p))
        self.assertFalse(p["comercial_verificado"])
        self.assertFalse(p["comissao_comprovada"])

    def test_product_trigger_nao_define_identidade_nem_variacao(self):
        self.url = self.url.replace("MLB41678099", "MLB99999999")
        p = self.preparar()
        self.assertIsNone(p["conferencia"]["variation_id"])
        self.assertEqual(p["oferta"]["product_id"], self.oferta["product_id"])
        self.assertNotIn("MLB99999999", str(p))

    def test_produto_ou_item_divergentes_na_url_nao_sao_salvos_pelo_trigger(self):
        for url in (self.url.replace("/p/MLB24028629", "/p/MLB99999999"), self.url + "&wid=MLB99999999"):
            self.url = url
            with self.assertRaises(ValueError): self.preparar()

    def test_cor_produto_ou_conferencias_ausentes_bloqueiam(self):
        for campo, valor in (("cor", ""), ("product_id", "MLB99999999"), ("cor_conferida", False),
                             ("identidade_apos_selecao_conferida", False)):
            anterior = self.c["selecao"][campo]
            self.c["selecao"][campo] = valor
            with self.subTest(campo=campo), self.assertRaises(ValueError): self.preparar()
            self.c["selecao"][campo] = anterior
        for campo, valor in (("item_id", "MLB99999999"), ("seller_id", 999), ("preco", 130)):
            anterior = self.c[campo]
            self.c[campo] = valor
            with self.subTest(campo=campo), self.assertRaises(ValueError): self.preparar()
            self.c[campo] = anterior

    def test_catalogo_nao_aceita_id_tradicional_ou_nome_de_outro_cor(self):
        self.c["variation_id"] = 41678099
        with self.assertRaises(ValueError): self.preparar()
        self.c["variation_id"] = None
        self.fila.atualizar(self.f.id, {**self.oferta, "nome": "Fone P20i Azul"})
        self.fila.anexar_link_declarado(self.f.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.f.id)["contexto"])
        with self.assertRaises(ValueError): self.preparar()

    def test_alterar_cor_invalida_confirmacao_anterior(self):
        p = self.preparar()
        self.c["selecao"]["cor"] = "branco"
        nova = self.preparar()
        self.assertNotEqual(p["hash"], nova["hash"])
        with self.assertRaises(ValueError):
            self.s.enviar(self.f.id, p["hash"], self.m.frase_confirmacao(p), api=None, autorizado=True)

    def test_variacao_tradicional_continua_exigindo_id_inteiro_exato(self):
        self.fila.atualizar(self.f.id, {**self.oferta, "variacao": {"id": 123}})
        self.fila.anexar_link_declarado(self.f.id, "https://meli.la/FICTICIO", contexto=self.fila.ficha(self.f.id)["contexto"])
        self.c.update(variation_id=123, selecao={"tipo": "VARIACAO_TRADICIONAL"})
        p = self.preparar()
        self.assertEqual(p["selecao"]["tipo"], "VARIACAO_TRADICIONAL")
        self.c["variation_id"] = 124
        with self.assertRaises(ValueError): self.preparar()

    def test_config_publica_reabre_sem_declaracoes_ou_credenciais(self):
        self.s.salvar_configuracao_publica(self.cfg)
        revisao = importlib.import_module("revisao_manual")
        outro = self.m.PublicacaoAssistida(revisao.FilaRevisaoPersistente(self.f.f.raiz / "revisao_manual"))
        self.assertEqual(outro.configuracao_publica(), self.cfg)
        with self.assertRaises(ValueError): self.s.salvar_configuracao_publica({**self.cfg, "token": "FICTICIO_PROIBIDO"})
        self.assertEqual(self.s.configuracao_publica(), self.cfg)

    def test_config_anterior_e_reaproveitada_apenas_como_dado_publico(self):
        self.preparar()
        self.assertEqual(self.s.configuracao_publica(), self.cfg)
        self.assertNotIn("conferencia", self.s.configuracao_publica())

    def test_formulario_corrige_campos_sem_reiniciar_ou_renovar_prazo(self):
        r = self.respostas()
        i = r.index("2440134845")
        r[i:i] = ["nao-e-numero", "111"]
        i = r.index("129,00")
        r[i:i] = ["texto", "-1", "130,00"]
        perguntas = []
        def entrada(prompt):
            perguntas.append(prompt)
            return r.pop(0)
        with patch("builtins.input", side_effect=entrada), contextlib.redirect_stdout(io.StringIO()):
            p = self.cli.formulario_conferencia(self.fila.ficha(self.f.id), self.s, self.f.agora)
        self.assertEqual(p["conferencia"]["preco"], 129.)
        self.assertEqual(p["conferido_em"], self.f.agora.isoformat())
        self.assertEqual(sum("ID numérico do bot" in q for q in perguntas), 1)
        self.assertEqual(sum("seller_id" in q for q in perguntas), 3)
        self.assertEqual(sum("Preço conferido" in q for q in perguntas), 4)

    def test_config_reutilizada_exige_confirmacao_individual_e_novos_SIM(self):
        self.s.salvar_configuracao_publica(self.cfg)
        r = self.respostas()[4:]  # SIM para dados já cadastrados; nunca quatro campos novamente.
        with patch("builtins.input", side_effect=r) as entrada, contextlib.redirect_stdout(io.StringIO()):
            p = self.cli.formulario_conferencia(self.fila.ficha(self.f.id), self.s, self.f.agora)
        self.assertEqual(p["destino"], self.cfg["destino"])
        self.assertEqual(sum("Confirma " in c.args[0] for c in entrada.call_args_list), len(self.m.DECLARACOES))

    def test_enter_vazio_nao_confirma_declaracoes_humanas(self):
        r = self.respostas()
        r.insert(13, "")  # A primeira conferência adicional de catálogo precisa de resposta explícita.
        with patch("builtins.input", side_effect=r), contextlib.redirect_stdout(io.StringIO()) as s:
            self.cli.formulario_conferencia(self.fila.ficha(self.f.id), self.s, self.f.agora)
        self.assertIn("Resposta explícita", s.getvalue())

    def test_correcao_demora_mais_de_15_minutos_expira(self):
        r = self.respostas()
        def entrada(prompt):
            if "Preço conferido" in prompt: self.f.agora += timedelta(minutes=16)
            return r.pop(0)
        with patch("builtins.input", side_effect=entrada), contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "expirada"):
            self.cli.formulario_conferencia(self.fila.ficha(self.f.id), self.s, self.f.agora)

    def test_cancelamento_nao_aprova_nem_perde_config_publica(self):
        self.s.salvar_configuracao_publica(self.cfg)
        with patch("builtins.input", return_value="CANCELAR"), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(self.cli.ConferenciaCancelada):
            self.cli.formulario_conferencia(self.fila.ficha(self.f.id), self.s, self.f.agora)
        self.assertEqual(self.s.configuracao_publica(), self.cfg)
        with self.assertRaises(ValueError): self.s.consultar(self.f.id)

    def test_cores_legitimas_e_aliases_nao_sao_identificadores(self):
        for cor in ("preto", "azul", "azul-claro", "branco", "rosa"):
            self.c["selecao"]["cor"] = cor
            with self.subTest(cor=cor):
                p = self.preparar()
                self.assertEqual(p["selecao"]["cor"], cor)
                self.assertIsNone(p["selecao"]["identificador_opcao"])
        o = {**self.fila.ficha(self.f.id)["oferta"], "nome": "Fone Azul Claro"}
        self.assertEqual(self.m.normalizar_cor_catalogo(o, "azul-claro"), "azul-claro")

    def test_cor_e_opcao_persistem_sem_reabrir_autorizacao_de_envio(self):
        p = self.preparar()
        revisao = importlib.import_module("revisao_manual")
        outro = self.m.PublicacaoAssistida(revisao.FilaRevisaoPersistente(self.f.f.raiz / "revisao_manual"))
        self.assertEqual(outro.consultar(self.f.id), p)
        self.assertEqual(outro.consultar(self.f.id)["estado"], "CONFERIDA")
        self.assertEqual(self.f.chamadas, [])

    def test_editar_somente_canal_reutiliza_campos_publicos_e_exige_confirmar(self):
        self.s.salvar_configuracao_publica(self.cfg)
        r = ["EDITAR", "canal_username", "OutroCanal", "achadinhosclubr", "PRONTO", "SIM", *self.respostas()[5:]]
        with patch("builtins.input", side_effect=r) as entrada, contextlib.redirect_stdout(io.StringIO()):
            p = self.cli.formulario_conferencia(self.fila.ficha(self.f.id), self.s, self.f.agora)
        self.assertEqual(p["canal_username"], "achadinhosclubr")
        self.assertEqual(p["bot_id"], self.cfg["bot_id"])
        self.assertEqual(sum("ID numérico do bot" in c.args[0] for c in entrada.call_args_list), 0)

    def test_NAO_nao_e_convertido_em_SIM_automaticamente(self):
        r = self.respostas()
        r[-1] = "NAO"
        with patch("builtins.input", side_effect=r), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(self.cli.ConferenciaCancelada):
            self.cli.formulario_conferencia(self.fila.ficha(self.f.id), self.s, self.f.agora)
        with self.assertRaises(ValueError): self.s.consultar(self.f.id)

    def test_catalogo_envia_so_simulado_com_cor_exata_e_bloqueia_repeticao(self):
        p = self.preparar()
        r = self.f.enviar(p)
        self.assertEqual(r["estado"], "CONFIRMADA")
        self.assertEqual(self.f.chamadas.count("sendMessage"), 1)
        self.assertEqual(self.s.consultar(self.f.id)["mensagem"], p["mensagem"])
        self.assertFalse(self.fila.ficha(self.f.id)["comercial_verificado"])
        with self.assertRaises(ValueError): self.preparar()
        fluxo = importlib.import_module("fluxo_semiautomatico").FluxoSemiautomatico(self.fila)
        with self.assertRaises(ValueError): fluxo.preparar(self.f.id, assistida.DESTINO)


if __name__ == "__main__": unittest.main()

"""Terminal separado ASSISTIDA_V1; nenhum serviço/configuração no import."""
import argparse
import getpass
import json
import os
import sys
import warnings
import re
from datetime import datetime, timezone


class ConferenciaCancelada(ValueError):
    pass


def formulario_conferencia(ficha, servico, inicio_conferencia):
    """Corrige apenas o campo atual; não renova o início nem confirma por padrão."""
    from publicacao_assistida import DECLARACOES, normalizar_cor_catalogo
    from identidade_telegram import CANAL_ID, CANAL_USERNAME, BOT_ID, BOT_USERNAME
    from links_afiliado import validar_destino_afiliado, classificar_url_ml
    from ofertas_catalogo import _instante
    inicio = _instante(inicio_conferencia)
    def prazo():
        if inicio is None or not 0 <= (servico.relogio()-inicio).total_seconds() <= 900:
            raise ValueError("conferencia_assistida_expirada")
    def pedir(prompt, validar, erro):
        while True:
            prazo()
            texto = input(prompt).strip()
            prazo()
            if texto.casefold() == "cancelar": raise ConferenciaCancelada()
            try: return validar(texto)
            except (ValueError, TypeError, OverflowError): print(erro + " Corrija este campo ou digite CANCELAR.")
    def exigir(valor, condicao):
        if not condicao: raise ValueError()
        return valor
    def confirmar(prompt):
        resposta = pedir(prompt, lambda v: exigir(v.upper(), v.upper() in {"SIM", "NAO", "NÃO"}),
                         "Resposta explícita obrigatória: SIM, NAO ou CANCELAR.")
        if resposta != "SIM": raise ConferenciaCancelada()
        return True
    def inteiro(texto):
        if not re.fullmatch(r"[0-9]+", texto): raise ValueError()
        return exigir(int(texto), int(texto) > 0)
    def preco(texto):
        texto = texto.removeprefix("R$").strip()
        if "," in texto:
            if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]{1,2}", texto): raise ValueError()
            texto = texto.replace(".", "").replace(",", ".")
        elif not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", texto): raise ValueError()
        return exigir(float(texto), float(texto) == ficha["oferta"]["preco"])
    validadores = dict(destino=lambda v: exigir(v, v == CANAL_ID),
        canal_username=lambda v: exigir(v.removeprefix("@"), v.removeprefix("@").casefold() == CANAL_USERNAME.casefold()),
        bot_id=lambda v: exigir(inteiro(v), inteiro(v) == BOT_ID),
        bot_username=lambda v: exigir(v.removeprefix("@"), v.removeprefix("@").casefold() == BOT_USERNAME.casefold()))
    prompts = dict(destino="ID numérico do canal público próprio e cadastrado: ",
        canal_username="Username público do canal (sem @): ", bot_id="ID numérico do bot esperado: ",
        bot_username="Username do bot esperado (sem @): ")
    config = servico.configuracao_publica()
    print(f"Identidades oficiais obrigatórias: canal @{CANAL_USERNAME} ({CANAL_ID}); bot @{BOT_USERNAME} ({BOT_ID}).")
    if config is None:
        config = {k: pedir(prompts[k], validadores[k], "Configuração pública inválida.")
                  for k in ("destino", "canal_username", "bot_id", "bot_username")}
    while True:
        print("Configuração pública cadastrada para esta oferta: " + json.dumps(config, ensure_ascii=False))
        acao = pedir("Confirme estes dados públicos com SIM, ou EDITAR/CANCELAR: ",
                     lambda v: exigir(v.upper(), v.upper() in {"SIM", "EDITAR"}), "Resposta explícita obrigatória.")
        if acao == "SIM":
            try:
                servico.salvar_configuracao_publica(config)
            except ValueError:
                print("Identidade oficial divergente. Use EDITAR para corrigir os dados públicos; nenhuma aprovação foi registrada.")
                continue
            break
        print("Edite somente: destino, canal_username, bot_id ou bot_username; PRONTO para confirmar.")
        while True:
            campo = pedir("Campo público a corrigir: ", lambda v: exigir(v, v in {*validadores, "PRONTO"}), "Campo inválido.")
            if campo == "PRONTO": break
            config[campo] = pedir(prompts[campo], validadores[campo], "Configuração pública inválida.")
    oferta = ficha["oferta"]
    def validar_url(v):
        cls = classificar_url_ml(v)
        ok = validar_destino_afiliado(v, oferta["product_id"], oferta["item_id"])[0]
        return exigir(v, ok and (cls["product_ids"] == {oferta["product_id"]} or cls["item_ids"] == {oferta["item_id"]}))
    url = pedir("URL pública do destino após selecionar a opção pelo link afiliado: ", validar_url,
                "URL insegura ou produto/anúncio divergente; parâmetros de tracking não comprovam identidade.")
    print("Seleção: 1 SEM_VARIACOES, 2 VARIACAO_TRADICIONAL, 3 OPCAO_CATALOGO.")
    print("variation_id=null não comprova ausência de opções. product_trigger_id não é variation_id.")
    def tipo(v):
        tipos = {"1": "SEM_VARIACOES", "2": "VARIACAO_TRADICIONAL", "3": "OPCAO_CATALOGO"}
        valor = tipos.get(v, v.upper())
        exigir(valor, valor in tipos.values())
        if (valor == "VARIACAO_TRADICIONAL") != (oferta["variation_id"] is not None): raise ValueError()
        return valor
    selecao = {"tipo": pedir("Tipo da seleção conferida (1/2/3): ", tipo,
                             "Tipo incompatível com o variation_id coletado; escolha corretamente ou atualize o candidato.")}
    variacao = None
    if selecao["tipo"] == "VARIACAO_TRADICIONAL":
        variacao = pedir("ID inteiro da variação tradicional conferida: ",
            lambda v: exigir(inteiro(v), inteiro(v) == oferta["variation_id"]), "ID tradicional divergente; não use Product ID ou product_trigger_id.")
    elif selecao["tipo"] == "OPCAO_CATALOGO":
        def cor(v):
            return normalizar_cor_catalogo(oferta, v)
        selecao["cor"] = pedir("Cor específica de catálogo conferida: ", cor, "Cor inválida ou divergente do nome coletado.")
        selecao["product_id"] = pedir("Product ID conferido após a seleção: ",
            lambda v: exigir(v, v == oferta["product_id"]), "Product ID divergente. Não use product_trigger_id como Product ID comprovado.")
    c = dict(selecao=selecao, variation_id=variacao)
    c["item_id"] = pedir("Item ID conferido após selecionar a opção: ",
        lambda v: exigir(v, v == oferta["item_id"]), "Item ID divergente; atualize o candidato se o anúncio mudou.")
    c["seller_id"] = pedir("seller_id (ID do vendedor) conferido após a seleção: ",
        lambda v: exigir(inteiro(v), inteiro(v) == oferta["vendedor"]), "Vendedor inválido ou divergente.")
    c["preco"] = pedir("Preço conferido em BRL (ex.: 129,00): ", preco, "Preço inválido ou divergente; confirme a oferta atual.")
    c["reputacao"] = pedir("Nível de reputação conferido (5_green): ",
        lambda v: exigir(v, v == "5_green"), "A política assistida exige 5_green.")
    if selecao["tipo"] == "OPCAO_CATALOGO":
        selecao["cor_conferida"] = confirmar("Conferiu especificamente a cor selecionada? SIM/NAO: ")
        selecao["identidade_apos_selecao_conferida"] = confirmar("Conferiu produto, anúncio, vendedor e preço DEPOIS de selecionar a cor? SIM/NAO: ")
    for k in DECLARACOES:
        c[k] = confirmar(f"Confirma {k} individualmente agora? SIM/NAO: ")
    prazo()
    return servico.conferir(ficha["id"], **config, conferencia=c, destino_observado=url, inicio_conferencia=inicio)


def main(argv=None):
    class Parser(argparse.ArgumentParser):
        def error(self, message): self.exit(2, "argumentos_assistidos_invalidos; não forneça credenciais.\n")
    parser = Parser(description=__doc__)
    parser.add_argument("--diretorio-revisao", required=True)
    parser.add_argument("--autorizar-envio-assistido", action="store_true",
                        help="Somente após autorização operacional específica; confirmação individual continua obrigatória")
    args = parser.parse_args(argv)
    # Não carregar .env nem ler credenciais herdadas. O modo automático deve
    # permanecer desabilitado; o opt-in do assistido não altera suas flags.
    if args.autorizar_envio_assistido and (os.getenv("PUBLICACAO_ATIVA", "false").casefold() not in {"false", "0"}
            or os.getenv("MODO_SIMULACAO", "true").casefold() not in {"true", "1"}):
        print("automatizado_deve_permanecer_desabilitado")
        return 2
    from revisao_manual import FilaRevisaoPersistente, _mostrar_ficha
    from publicacao_assistida import PublicacaoAssistida, TelegramAssistido, DECLARACOES, frase_confirmacao
    try:
        fila = FilaRevisaoPersistente(args.diretorio_revisao)
        servico = PublicacaoAssistida(fila)
    except Exception:
        print("armazenamento_assistido_nao_confirmado")
        return 2
    print("ASSISTIDA_V1 — declarações humanas, sem prova comercial independente ou comissão garantida.")
    print("Somente dados públicos nos campos visíveis; não cole credenciais ou URLs OAuth.")
    print("Envio: " + ("opt-in autorizado nesta sessão" if args.autorizar_envio_assistido else "desabilitado"))
    print("Comandos: coletar TERMO, listar, buscar TERMO, ver ID, link ID, conferir ID, previa ID, publicar ID, sair.")
    while True:
        try:
            comando = input("assistido> ").strip()
            if comando.casefold() == "sair": return 0
            partes = comando.split(maxsplit=1)
            if not partes: continue
            verbo, argumento = partes[0].casefold(), partes[1] if len(partes) > 1 else ""
            if verbo == "coletar":
                if input("Confirme uma coleta limitada digitando COLETAR_MERCADOLIVRE: ") != "COLETAR_MERCADOLIVRE":
                    print("coleta_nao_autorizada")
                    continue
                from homologar_coleta import main as coletar
                coletar(["--homologacao", "--termo", argumento, "--max-produtos", "1", "--max-ofertas", "3",
                         "--evidencias-publicas", "--diretorio-revisao", args.diretorio_revisao])
            elif verbo in {"listar", "buscar"}:
                for f in (fila.buscar(argumento) if verbo == "buscar" else fila.listar()):
                    print(f'{f["id"]} | {f["estado"]} | {f["oferta"]["nome"]} | BRL {f["oferta"]["preco"]:.2f}')
            elif verbo in {"ver", "link", "conferir"}:
                inicio_conferencia = datetime.now(timezone.utc)
                id = int(argumento)
                ficha = fila.ficha(id)
                _mostrar_ficha(ficha)
                if verbo == "link":
                    link = input("Link meli.la público da ferramenta oficial: ")
                    url = input("URL pública do produto/anúncio após navegar pelo link: ")
                    if input("Confirme GERADO_NA_FERRAMENTA_OFICIAL: ") == "GERADO_NA_FERRAMENTA_OFICIAL":
                        fila.anexar_link_declarado(id, link, contexto=ficha["contexto"],
                                                 geracao_oficial_declarada=True, destino_observado=url)
                elif verbo == "conferir":
                    p = formulario_conferencia(ficha, servico, inicio_conferencia)
                    print("--- mensagem assistida ---\n" + p["mensagem"] + "\n--- fim ---")
                    print("Conferência humana válida por 15 minutos. Nenhum envio autorizado por esta etapa.")
            elif verbo in {"previa", "publicar"}:
                if verbo == "publicar" and not args.autorizar_envio_assistido:
                    print("modo_assistido_desabilitado")
                    continue
                id = int(argumento)
                p = servico.consultar(id)
                print(f'Canal @{p["canal_username"]}, ID {p["destino"]}; bot @{p["bot_username"]}, ID {p["bot_id"]}')
                print("--- mensagem assistida ---\n" + p["mensagem"] + "\n--- fim ---")
                print("Estado: " + p["estado"])
                if isinstance(p.get("recibo"), dict):
                    # Só a projeção permitida, inclusive para registros antigos.
                    # Nunca imprimir assinaturas, usuários, corpos ou texto livre.
                    recibo = {k: v for k, v in p["recibo"].items()
                        if (k in {"message_id", "chat_id", "sender_chat_id", "from_bot_id"} and type(v) is int)
                        or (k == "author_signature_presente" and type(v) is bool)}
                    print("Recibo Telegram (IDs e presença de assinatura): " + json.dumps(recibo))
                    print("Nome/foto e perfis de autores dependem das configurações do canal; não reenvie para corrigir aparência.")
                if verbo == "publicar":
                    confirmacao = input("Autorize apenas esta mensagem/canal digitando " + frase_confirmacao(p) + ": ")
                    if confirmacao != frase_confirmacao(p):
                        print("confirmacao_assistida_recusada")
                        continue
                    if not sys.stdin.isatty(): raise ValueError("terminal_protegido_obrigatorio")
                    with warnings.catch_warnings():
                        warnings.simplefilter("error", getpass.GetPassWarning)
                        token = getpass.getpass("Token do bot (mascarado; não será salvo): ")
                    try:
                        with TelegramAssistido(token) as api:
                            r = servico.enviar(id, p["hash"], confirmacao, api=api, autorizado=True)
                        print(json.dumps(r, ensure_ascii=False))
                    finally:
                        token = ""
            else:
                print("comando_assistido_invalido")
        except ConferenciaCancelada:
            print("conferencia_cancelada; nenhuma declaração foi aprovada; configuração pública preservada")
        except (EOFError, KeyboardInterrupt):
            print("sessao_encerrada; consulte o estado antes de qualquer nova tentativa")
            return 2
        except Exception:
            print("operacao_assistida_nao_confirmada; reabra a ficha; não repita envio incerto")


if __name__ == "__main__": raise SystemExit(main())

"""Revisão individual em memória ou SQLite dedicado. Sem rede ou publicação.

Recebe as ofertas normalizadas já produzidas pelo coletor. Decisões não são
evidências comerciais nem aprovações para os publicadores operacionais.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re

from links_afiliado import montar_pagina_produto, normalizar_url, validar_destino_afiliado, sanitizar_url
from ofertas_catalogo import preco_catalogo_valido, _instante

CONFERENCIAS = ("anuncio", "preco", "vendedor", "disponibilidade", "reputacao", "variacao")
PENDENTE = "CANDIDATO_PENDENTE_REVISAO"
ESTADOS = {"APROVAR MANUALMENTE": "APROVADO_MANUALMENTE",
           "REJEITAR": "REJEITADO_MANUALMENTE", "AGUARDAR": PENDENTE}


def _texto(valor, limite):
    return ''.join(c for c in valor if c.isprintable())[:limite] if isinstance(valor, str) else ""


def _oferta(entrada):
    if not isinstance(entrada, dict) or not preco_catalogo_valido(entrada.get("preco")) or entrada.get("moeda") != "BRL":
        raise ValueError("candidato_preco_ou_moeda_invalido")
    def id_ml(valor):
        if valor is None: return None
        if not isinstance(valor, str) or not re.fullmatch(r"MLB[0-9]{1,29}", valor):
            raise ValueError("candidato_identidade_invalida")
        return valor
    produto, item = id_ml(entrada.get("product_id")), id_ml(entrada.get("item_id"))
    vendedor = entrada.get("vendedor")
    if vendedor is not None and (type(vendedor) is not int or vendedor <= 0):
        raise ValueError("candidato_vendedor_invalido")
    variacao = entrada.get("variacao", {})
    variacao_id = variacao.get("id") if isinstance(variacao, dict) else None
    if variacao_id is not None and (type(variacao_id) is not int or variacao_id <= 0):
        raise ValueError("candidato_variacao_invalida")
    observado = entrada.get("observado_em")
    if observado and _instante(observado) is None:
        raise ValueError("data_observacao_invalida")
    original = entrada.get("url")
    url_original = None
    if original and validar_destino_afiliado(original, produto, item) == (True, "identidade_explicita"):
        url_original = sanitizar_url(original)
    return dict(nome=_texto(entrada.get("nome"), 200), preco=entrada["preco"], moeda="BRL",
        product_id=produto, item_id=item, vendedor=vendedor, variation_id=variacao_id,
        observado_em=_instante(observado).isoformat() if observado else "", url_original=url_original,
        # Mesmo link de catálogo do coletor, sem parâmetros fornecidos pelo candidato.
        # A identidade do anúncio continua declarada, nunca comprovada pelo link.
        url=montar_pagina_produto(produto, item) if produto and item else None)


def _chave(oferta):
    # Produto e preço podem mudar na mesma identidade; vendedor/variação não se misturam.
    identidade = (oferta["item_id"], oferta["vendedor"], oferta["variation_id"])
    dados = identidade if oferta["item_id"] and oferta["vendedor"] is not None else oferta
    return hashlib.sha256(json.dumps(dados, sort_keys=True, ensure_ascii=True, allow_nan=False).encode()).hexdigest()


class FilaRevisao:
    """Sessão local descartável; não é a fila de publicação e não grava histórico."""
    def __init__(self):
        self._registros = {}

    def adicionar(self, oferta):
        id, _ = self._adicionar(oferta)
        return id

    def _adicionar(self, oferta):
        dados = _oferta(oferta)
        for id, registro in self._registros.items():
            if _chave(registro["oferta"]) != _chave(dados):
                continue
            anterior, atual = _instante(registro["oferta"]["observado_em"]), _instante(dados["observado_em"])
            if anterior and (not atual or atual < anterior):
                return id, "deduplicadas"  # Replay antigo não substitui captura recente.
            if anterior and anterior == atual and registro["oferta"] != dados:
                raise ValueError("observacao_conflitante")
            versao = registro["versao"]
            self.atualizar(id, oferta)
            return id, "atualizadas" if registro["versao"] != versao else "deduplicadas"
        id = max(self._registros, default=0) + 1
        self._registros[id] = dict(oferta=dados, estado=PENDENTE, versao=1, decisoes=[], afiliado=None)
        return id, "criadas"

    def adicionar_coleta(self, resultado, *, com_contagem=False):
        """Adaptador do resultado existente; não executa o coletor nem verifica dados."""
        if (not isinstance(resultado, dict) or not isinstance(resultado.get("ofertas"), list)
                or len(resultado["ofertas"]) > 1000):
            raise ValueError("resultado_coleta_invalido")
        ofertas = resultado["ofertas"]
        ordem = resultado.get("ordem_revisao", list(range(len(ofertas))))
        if (not isinstance(ordem, list) or len(ordem) != len(ofertas)
                or any(type(i) is not int for i in ordem) or sorted(ordem) != list(range(len(ofertas)))):
            raise ValueError("ordem_revisao_invalida")
        if not com_contagem:
            return [self.adicionar(ofertas[i]) for i in ordem]
        fichas = dict(criadas=0, atualizadas=0, deduplicadas=0)
        ids = []
        for indice in ordem:
            id, operacao = self._adicionar(ofertas[indice])
            fichas[operacao] += 1
            ids.append(id)
        return dict(ids=ids, fichas=fichas)

    def listar(self, estado=None):
        if estado is not None and estado not in set(ESTADOS.values()):
            raise ValueError("estado_revisao_invalido")
        return [self.ficha(id) for id in sorted(self._registros)
                if estado is None or self._registros[id]["estado"] == estado]

    def buscar(self, termo):
        """Reordena a revisão por relevância sem promover metadados a provas."""
        from ofertas_catalogo import priorizar_candidatos
        fichas = self.listar()
        por_id = {f["id"]: f for f in fichas}
        entradas = [{**f["oferta"], "_id_revisao": f["id"]} for f in fichas]
        resultado = []
        for o in priorizar_candidatos(termo, entradas):
            f = por_id[o["_id_revisao"]]
            f["priorizacao"] = o["priorizacao"]
            resultado.append(f)
        return resultado

    def _registro(self, id):
        if type(id) is not int or id not in self._registros:
            raise ValueError("candidato_inexistente")
        return self._registros[id]

    def ficha(self, id):
        registro = self._registro(id)
        contexto = hashlib.sha256(json.dumps([id, registro["versao"], registro["oferta"], registro["afiliado"]],
            sort_keys=True, ensure_ascii=True, allow_nan=False).encode()).hexdigest()
        return deepcopy(dict(id=id, contexto=contexto, **registro,
            nao_verificado=[*CONFERENCIAS, "historico", "atribuicao_afiliado"],
            grau_verificacao="OBSERVADO", comercial_verificado=False, publicacao_autorizada=False,
            aviso="Preço observado. Sem comprovação de desconto, economia ou menor preço. "
                  "Conferência humana não é garantia contra golpes. Nenhum envio é permitido."))

    def atualizar(self, id, oferta):
        registro, dados = self._registro(id), _oferta(oferta)
        if any(outro != id and _chave(r["oferta"]) == _chave(dados) for outro, r in self._registros.items()):
            raise ValueError("candidato_duplicado")
        if dados != registro["oferta"]:
            relevantes = lambda o: {k: v for k, v in o.items() if k != "observado_em"}
            mudou = relevantes(dados) != relevantes(registro["oferta"])
            registro.update(oferta=dados, versao=registro["versao"] + 1)
            if mudou:
                registro.update(estado=PENDENTE, afiliado=None)
        return self.ficha(id)

    def anexar_link_declarado(self, id, link_curto, *, contexto, **conferencia_manual):
        """Reaproveita homologação pura; não gera links nem importa o gerador operacional."""
        from homologar_afiliado import avaliar_link_manual
        registro = self._registro(id)
        if contexto != self.ficha(id)["contexto"]:
            raise ValueError("contexto_da_revisao_alterado")
        oferta = registro["oferta"]
        avaliacao = avaliar_link_manual(oferta["product_id"], oferta["item_id"], link_curto,
                                        **conferencia_manual)
        if avaliacao["estado"] == "REJEITADA":
            raise ValueError("link_declarado_incompativel")
        # Não guardar URLs longas nem JSON do gerador como prova independente.
        afiliado = dict(link_curto=normalizar_url(link_curto), origem="DECLARACAO_HUMANA",
            estado=avaliacao["estado"], motivos=[m["codigo"] for m in avaliacao["motivos"]],
            comissao_comprovada=False, anuncio_especifico_comprovado=False, publicacao_autorizada=False)
        if afiliado != registro["afiliado"]:
            registro.update(afiliado=afiliado, estado=PENDENTE, versao=registro["versao"] + 1)
        return self.ficha(id)

    def decidir(self, id, acao, *, contexto, confirmacao, conferencias=None, observacoes=""):
        registro = self._registro(id)
        if not isinstance(acao, str) or acao not in ESTADOS:
            raise ValueError("decisao_individual_invalida")
        ficha = self.ficha(id)
        if contexto != ficha["contexto"] or confirmacao != f"{acao} {id}":
            raise ValueError("confirmacao_individual_ou_contexto_invalido")
        declaracoes = conferencias if isinstance(conferencias, dict) else {}
        if (set(declaracoes) - set(CONFERENCIAS)
                or any(type(v) is not bool for v in declaracoes.values())):
            raise ValueError("declaracao_invalida")
        if acao == "APROVAR MANUALMENTE" and (any(declaracoes.get(k) is not True for k in CONFERENCIAS)
                or any(ficha["oferta"][k] is None for k in ("item_id", "product_id", "vendedor"))):
            raise ValueError("conferencia_individual_incompleta")
        registro["decisoes"].append(dict(acao=acao, contexto=contexto, origem="DECLARACAO_HUMANA",
            conferencias=deepcopy(declaracoes), observacoes=_texto(observacoes, 1000),
            oferta_revisada=deepcopy(registro["oferta"]), afiliado_revisado=deepcopy(registro["afiliado"]),
            decidido_em=datetime.now(timezone.utc).isoformat()))
        registro["estado"] = ESTADOS[acao]
        # Cada decisão consome a revisão exibida: uma ficha antiga não pode ser reutilizada.
        registro["versao"] += 1
        return self.ficha(id)

    def importar_links_lote(self, lote):
        from afiliados_lote import aplicar_lote
        return aplicar_lote(self, lote)


class FilaRevisaoPersistente(FilaRevisao):
    """Mesmas decisões da FilaRevisao, com leitura atual e escrita transacional."""
    def __init__(self, diretorio):
        from persistencia_revisao import RepositorioRevisao
        self._repositorio = RepositorioRevisao(diretorio)

    def _operar(self, metodo, *args, escrever=False, **kwargs):
        def oferta_guardada(oferta):
            if not isinstance(oferta, dict):
                raise ValueError("registro_revisao_invalido")
            entrada = {**oferta, "variacao": {"id": oferta.get("variation_id")}, "url": oferta.get("url_original")}
            if _oferta(entrada) != oferta:
                raise ValueError("registro_revisao_invalido")
        def afiliado_guardado(afiliado, oferta):
            if afiliado is None:
                return
            from homologar_afiliado import avaliar_link_manual, _MOTIVOS
            if (not isinstance(afiliado, dict) or set(afiliado) != {"link_curto", "origem", "estado", "motivos",
                    "comissao_comprovada", "anuncio_especifico_comprovado", "publicacao_autorizada"}
                    or afiliado["origem"] != "DECLARACAO_HUMANA"
                    or afiliado["estado"] not in ("PENDENTE_VERIFICACAO", "COMPATIVEL_NA_CONFERENCIA_MANUAL")
                    or not isinstance(afiliado["motivos"], list)
                    or any(not isinstance(m, str) or m not in _MOTIVOS for m in afiliado["motivos"])
                    or any(afiliado[k] is not False for k in
                           ("comissao_comprovada", "anuncio_especifico_comprovado", "publicacao_autorizada"))
                    or avaliar_link_manual(oferta["product_id"], oferta["item_id"], afiliado["link_curto"])["estado"] == "REJEITADA"):
                raise ValueError("registro_revisao_invalido")
        with self._repositorio.transacao(escrever=escrever) as con:
            anteriores = self._repositorio.carregar(con)
            modelo = FilaRevisao()
            for id, (chave, registro) in anteriores.items():
                if (type(id) is not int or id <= 0 or set(registro) != {"oferta", "estado", "versao", "decisoes", "afiliado"}
                        or type(registro["versao"]) is not int or registro["versao"] < 1
                        or not isinstance(registro["estado"], str) or registro["estado"] not in set(ESTADOS.values())
                        or not isinstance(registro["decisoes"], list)):
                    raise ValueError("registro_revisao_invalido")
                oferta = registro["oferta"]
                oferta_guardada(oferta)
                if _chave(oferta) != chave:
                    raise ValueError("registro_revisao_invalido")
                afiliado_guardado(registro["afiliado"], oferta)
                for d in registro["decisoes"]:
                    if (not isinstance(d, dict) or set(d) != {"acao", "contexto", "origem", "conferencias", "observacoes",
                            "oferta_revisada", "afiliado_revisado", "decidido_em"}
                            or not isinstance(d["acao"], str) or d["acao"] not in ESTADOS or d["origem"] != "DECLARACAO_HUMANA"
                            or not isinstance(d["contexto"], str) or not re.fullmatch(r"[0-9a-f]{64}", d["contexto"])
                            or not isinstance(d["conferencias"], dict) or set(d["conferencias"]) - set(CONFERENCIAS)
                            or any(type(v) is not bool for v in d["conferencias"].values())
                            or not isinstance(d["observacoes"], str) or _texto(d["observacoes"], 1000) != d["observacoes"]
                            or _instante(d["decidido_em"]) is None):
                        raise ValueError("registro_revisao_invalido")
                    oferta_guardada(d["oferta_revisada"])
                    afiliado_guardado(d["afiliado_revisado"], d["oferta_revisada"])
                if registro["estado"] != PENDENTE:
                    if not registro["decisoes"] or ESTADOS[registro["decisoes"][-1]["acao"]] != registro["estado"]:
                        raise ValueError("registro_revisao_invalido")
                modelo._registros[id] = deepcopy(registro)
            resultado = getattr(modelo, metodo)(*args, **kwargs)
            if escrever:
                self._repositorio.salvar(con, anteriores, modelo._registros, _chave)
            return resultado

    def adicionar(self, oferta):
        return self._operar("adicionar", oferta, escrever=True)

    def adicionar_coleta(self, resultado, *, com_contagem=False):
        return self._operar("adicionar_coleta", resultado, com_contagem=com_contagem, escrever=True)

    def ficha(self, id):
        return self._operar("ficha", id)

    def listar(self, estado=None):
        return self._operar("listar", estado)

    def buscar(self, termo):
        return self._operar("buscar", termo)

    def atualizar(self, id, oferta):
        return self._operar("atualizar", id, oferta, escrever=True)

    def anexar_link_declarado(self, id, link_curto, *, contexto, **kwargs):
        return self._operar("anexar_link_declarado", id, link_curto, contexto=contexto, escrever=True, **kwargs)

    def decidir(self, id, acao, **kwargs):
        return self._operar("decidir", id, acao, escrever=True, **kwargs)

    def importar_links_lote(self, lote):
        return self._operar("importar_links_lote", lote, escrever=True)


def _importar_arquivo_publico(fila, caminho):
    from pathlib import Path
    from persistencia_revisao import carregar_json_publico, _arquivo_regular, MAX_BYTES
    arquivo = Path(caminho.strip('"')).absolute()
    nome = arquivo.name.casefold()
    if (arquivo.suffix.casefold() != ".json" or not nome.startswith(("candidatos", "coleta"))
            or any(p.casefold() in {"data", ".env", ".git", "backups", "logs"} for p in arquivo.parts)
            or any(t in nome for t in ("oauth", "secret", "token", "cookie", "credencial"))):
        raise ValueError("somente_json_publico_de_candidatos")
    for parte in (arquivo.parent, *arquivo.parent.parents):
        if parte.is_symlink() or parte.is_junction():
            raise ValueError("arquivo_importacao_inseguro")
    _arquivo_regular(arquivo)
    if arquivo.stat().st_size > MAX_BYTES:
        raise ValueError("importacao_muito_grande")
    with arquivo.open("rb") as arq:
        dados = carregar_json_publico(arq.read(MAX_BYTES + 1))
    return fila.adicionar_coleta(dados)


def _mostrar_ficha(ficha):
    # Somente a projeção pública; não reecoar observações livres nem contexto/hash.
    decisoes = [dict(acao=d["acao"], decidido_em=d["decidido_em"],
                     observacoes_registradas=bool(d.get("observacoes"))) for d in ficha["decisoes"]]
    print(json.dumps(dict(id=ficha["id"], estado=ficha["estado"], oferta=ficha["oferta"],
        afiliado=ficha["afiliado"], decisoes=decisoes, nao_verificado=ficha["nao_verificado"],
        grau_verificacao="OBSERVADO", comercial_verificado=False, publicacao_autorizada=False,
        aviso=ficha["aviso"]), ensure_ascii=False, indent=2))


def _terminal_persistente(diretorio, arquivo=None, *, telegram_operacional=False):
    import sqlite3
    print("REVISÃO LOCAL — somente dados públicos. Não informe credenciais, tokens ou URLs OAuth.")
    print("Aprovação da ficha é declaração humana; não substitui provas comerciais nem PUBLICAR.")
    print("Telegram operacional: " + ("solicitação explícita habilitada; travas obrigatórias" if telegram_operacional else "desabilitado"))
    try:
        fila = FilaRevisaoPersistente(diretorio)
        from fluxo_semiautomatico import FluxoSemiautomatico, criar_telegram_operacional
        fluxo = FluxoSemiautomatico(fila, criar_gateway=criar_telegram_operacional if telegram_operacional else None)
        if arquivo:
            ids = _importar_arquivo_publico(fila, arquivo)
            print(f"Importação confirmada: {len(set(ids))} candidatos distintos no lote.")
    except (ValueError, OSError, sqlite3.Error):
        print("Não foi possível abrir/importar a revisão dedicada. Nenhum banco desconhecido será adotado.")
        return 2
    print("Comandos: listar [pendentes/aprovados/rejeitados/todos], ver ID, link ID, importar CAMINHO,")
    print("APROVAR MANUALMENTE ID, REJEITAR ID, AGUARDAR ID, sair.")
    print("previa ID DESTINO, exportar ID, publicar ID DESTINO (uma oferta; exige prévia e PUBLICAR).")
    print("buscar TERMO (ordena por relevância), bloqueios ID (diagnóstico sem acessar operação).")
    estados = dict(pendentes=PENDENTE, aprovados="APROVADO_MANUALMENTE", rejeitados="REJEITADO_MANUALMENTE", todos=None)
    while True:
        try:
            comando = input("revisao> ").strip()
            if comando.casefold() == "sair":
                return 0
            partes = comando.split(maxsplit=1)
            if not partes:
                continue
            verbo = partes[0].casefold()
            argumento = partes[1] if len(partes) == 2 else ""
            if verbo == "listar":
                if argumento.casefold() not in estados and argumento:
                    raise ValueError("estado_invalido")
                fichas = fila.listar(estados.get(argumento.casefold()))
                for f in fichas:
                    o = f["oferta"]
                    print(f'{f["id"]} | {f["estado"]} | {o["nome"]} | BRL {o["preco"]:.2f} | vendedor {o["vendedor"]}')
                print(f"Total: {len(fichas)}. Publicação desativada.")
            elif verbo == "importar":
                ids = _importar_arquivo_publico(fila, argumento)
                print(f"Importação confirmada: {len(set(ids))} candidatos distintos no lote.")
            elif verbo == "buscar":
                for f in fila.buscar(argumento):
                    print(json.dumps(dict(id=f["id"], estado=f["estado"], nome=f["oferta"]["nome"],
                        preco=f["oferta"]["preco"], priorizacao=f["priorizacao"]), ensure_ascii=False))
            elif verbo == "bloqueios":
                print(json.dumps(fluxo.bloqueios(int(argumento)), ensure_ascii=False, indent=2))
            elif verbo in {"previa", "publicar", "exportar"}:
                if verbo == "exportar":
                    resultado = fluxo.exportar_manual(int(argumento))
                    print(resultado["codigo"])
                    print(resultado["aviso"])
                    print("--- início da mensagem para cópia ---")
                    print(resultado["mensagem"])
                    print("--- fim da mensagem; não autoriza o bot ---")
                else:
                    id_texto, destino = argumento.split()
                    id = int(id_texto)
                    if verbo == "previa":
                        resultado = fluxo.preparar(id, destino)
                        print(f"Prévia individual {id}; Telegram; destino {destino}. Não autoriza envio.")
                        print("--- início da mensagem ---")
                        print(resultado["mensagem"])
                        print("--- fim da mensagem ---")
                    else:
                        p = fluxo.previa(id, destino)
                        # A confirmação decisiva e a exibição da mensagem
                        # exata pertencem ao publicador operacional existente.
                        resultado = fluxo.aprovar_e_enviar(id, destino, p["hash_previa"])
                    if verbo == "publicar":
                        print(json.dumps(resultado, ensure_ascii=False, indent=2))
            elif verbo in {"ver", "link"}:
                id = int(argumento)
                ficha = fila.ficha(id)
                _mostrar_ficha(ficha)
                if verbo == "link":
                    link = input("Link meli.la gerado manualmente (público, sem credenciais): ")
                    if input("Confirme GERADO_NA_FERRAMENTA_OFICIAL: ") != "GERADO_NA_FERRAMENTA_OFICIAL":
                        print("Link não anexado.")
                        continue
                    destino = input("URL posterior pública observada (Enter se ausente): ")
                    ficha = fila.anexar_link_declarado(id, link, contexto=ficha["contexto"],
                        geracao_oficial_declarada=True, destino_observado=destino or None)
                    _mostrar_ficha(ficha)
            else:
                acao, id_texto = comando.rsplit(" ", 1)
                if acao not in ESTADOS:
                    raise ValueError("comando_invalido")
                id = int(id_texto)
                ficha = fila.ficha(id)
                _mostrar_ficha(ficha)
                conferencias = {}
                if acao == "APROVAR MANUALMENTE":
                    conferencias = {k: input(f"Conferiu {k} individualmente? Digite SIM: ") == "SIM" for k in CONFERENCIAS}
                observacoes = input("Observações públicas, sem segredos: ")
                confirmacao = input(f"Confirme digitando {acao} {id}: ")
                ficha = fila.decidir(id, acao, contexto=ficha["contexto"], confirmacao=confirmacao,
                                     conferencias=conferencias, observacoes=observacoes)
                _mostrar_ficha(ficha)
        except EOFError:
            print("Sessão encerrada. Dados confirmados permanecem na revisão dedicada.")
            return 0
        except KeyboardInterrupt:
            print("Sessão interrompida. Reabra a ficha antes de repetir uma decisão.")
            return 2
        except (ValueError, OSError, sqlite3.Error):
            print("Operação não concluída: confira os dados públicos e reabra a ficha antes de repetir.")


def main(argv=None):
    import argparse
    class ParserPublico(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "argumentos_revisao_invalidos; use --help e não forneça credenciais.\n")
    parser = ParserPublico(description=__doc__)
    parser.add_argument("--ensaio", action="store_true", help="Uma ficha fictícia; sem coleta, gravação ou envio")
    parser.add_argument("--diretorio-revisao", help="Diretório dedicado chamado revisao_manual; nunca o banco operacional")
    parser.add_argument("--importar", help="JSON público candidatos*.json ou coleta*.json, no formato do coletor")
    parser.add_argument("--telegram-operacional", action="store_true", help="Habilita somente a solicitação individual ao publicador; não remove travas")
    args = parser.parse_args(argv)
    if args.diretorio_revisao and not args.ensaio:
        return _terminal_persistente(args.diretorio_revisao, args.importar, telegram_operacional=args.telegram_operacional)
    if args.importar or args.telegram_operacional or args.ensaio and args.diretorio_revisao:
        parser.error("")
    if not args.ensaio:
        return 0
    fila = FilaRevisao()
    id = fila.adicionar(dict(nome="Fone EXCLUSIVAMENTE FICTÍCIO", preco=100, moeda="BRL",
        product_id="MLB100", item_id="MLB500", vendedor=100))
    ficha = fila.ficha(id)
    print("ENSAIO SINTÉTICO — sessão em memória, descartada ao sair. Não informe segredos.")
    print(json.dumps(ficha, ensure_ascii=False, indent=2))
    try:
        acao = input("Decisão (APROVAR MANUALMENTE / REJEITAR / AGUARDAR): ")
        conferencias = {}
        if acao == "APROVAR MANUALMENTE":
            for campo in CONFERENCIAS:
                conferencias[campo] = input(f"Conferiu {campo} neste candidato fictício? Digite SIM: ") == "SIM"
        observacoes = input("Observações públicas, sem credenciais: ")
        confirmacao = input(f"Confirme individualmente digitando {acao} {id}: ")
        resultado = fila.decidir(id, acao, contexto=ficha["contexto"], confirmacao=confirmacao,
            conferencias=conferencias, observacoes=observacoes)
        # Não ecoar texto livre do usuário em relatórios.
        print(json.dumps(dict(estado=resultado["estado"], publicacao_autorizada=False,
                              comercial_verificado=False), ensure_ascii=False))
    except (EOFError, KeyboardInterrupt):
        print("Ensaio interrompido; nenhum envio ou gravação.")
        return 2
    except ValueError:
        print("Decisão não registrada: confira a decisão, as conferências e a confirmação individual.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

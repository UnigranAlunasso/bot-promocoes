"""Preparação/importação local de links oficiais declarados; nenhuma rede ou sessão."""
from copy import deepcopy
import argparse
import json
import sys

FORMATO = "AFILIADOS_MANUAL_V1"
MAX_LINKS = 100


def preparar_lote(fila):
    """Somente candidatos sem link; não resolve links nem cria atribuição."""
    linhas = []
    for f in fila.listar():
        o = f["oferta"]
        if (f["afiliado"] is not None or f["estado"] == "REJEITADO_MANUALMENTE"
                or any(o[k] is None for k in ("item_id", "product_id", "vendedor"))):
            continue
        linhas.append(dict(id=f["id"], contexto=f["contexto"], oferta=o,
            link_curto="", destino_observado="", geracao_oficial_declarada=False))
        if len(linhas) == MAX_LINKS: break
    return dict(formato=FORMATO, links=linhas)


def aplicar_lote(fila, lote):
    """Usado no modelo existente sob a transação única de FilaRevisaoPersistente."""
    from links_afiliado import normalizar_url, classificar_url_ml, validar_destino_afiliado
    if (not isinstance(lote, dict) or set(lote) != {"formato", "links"} or lote["formato"] != FORMATO
            or not isinstance(lote["links"], list) or not 1 <= len(lote["links"]) <= MAX_LINKS):
        raise ValueError("lote_afiliado_invalido")
    anteriores = deepcopy(fila._registros)
    ids = set()
    try:
        for linha in lote["links"]:
            if (not isinstance(linha, dict) or set(linha) != {"id", "contexto", "oferta", "link_curto",
                    "destino_observado", "geracao_oficial_declarada"} or type(linha["id"]) is not int
                    or linha["id"] in ids or linha["geracao_oficial_declarada"] is not True):
                raise ValueError("linha_afiliado_invalida_ou_duplicada")
            ids.add(linha["id"])
            f = fila.ficha(linha["id"])
            if (linha["contexto"] != f["contexto"] or linha["oferta"] != f["oferta"]
                    or f["estado"] == "REJEITADO_MANUALMENTE"):
                raise ValueError("lote_afiliado_desatualizado")
            o = f["oferta"]
            if any(o[k] is None for k in ("item_id", "product_id", "vendedor")):
                raise ValueError("identidade_afiliado_incompleta")
            url = linha["destino_observado"]
            ok, _ = validar_destino_afiliado(url, o["product_id"], o["item_id"])
            cls = classificar_url_ml(url) if ok else None
            if not ok or not (cls["product_ids"] or cls["item_ids"]):
                raise ValueError("destino_afiliado_incompativel_ou_sem_identidade")
            link = normalizar_url(linha["link_curto"])
            identidade = lambda oferta: tuple(oferta[k] for k in ("product_id", "item_id", "vendedor", "variation_id"))
            for outro in fila.listar():
                if (outro["id"] != f["id"] and outro["afiliado"] is not None
                        and outro["afiliado"]["link_curto"] == link
                        and identidade(outro["oferta"]) != identidade(o)):
                    raise ValueError("link_afiliado_reutilizado_em_identidade_diferente")
            fila.anexar_link_declarado(f["id"], linha["link_curto"], contexto=f["contexto"],
                destino_observado=url, geracao_oficial_declarada=True)
    except BaseException:
        fila._registros = anteriores
        raise
    return dict(importados=len(ids), publicacao_autorizada=False, comissao_comprovada=False)


def main(argv=None):
    class Parser(argparse.ArgumentParser):
        def error(self, message): self.exit(2, "argumentos_lote_invalidos; somente dados públicos.\n")
    p = Parser(description=__doc__)
    p.add_argument("acao", choices=("preparar", "importar"))
    p.add_argument("--diretorio-revisao", required=True)
    args = p.parse_args(argv)
    try:
        from revisao_manual import FilaRevisaoPersistente
        from persistencia_revisao import carregar_json_publico, MAX_BYTES
        # Validar a entrada antes de abrir/criar armazenamento.
        lote = carregar_json_publico(sys.stdin.buffer.read(MAX_BYTES + 1)) if args.acao == "importar" else None
        fila = FilaRevisaoPersistente(args.diretorio_revisao)
        resultado = preparar_lote(fila) if args.acao == "preparar" else fila.importar_links_lote(lote)
        print(json.dumps(resultado, ensure_ascii=True, allow_nan=False))
        return 0
    except (Exception, KeyboardInterrupt):
        print("lote_afiliado_nao_confirmado; revise os dados públicos; nenhum envio realizado.", file=sys.stderr)
        return 2


if __name__ == "__main__": raise SystemExit(main())

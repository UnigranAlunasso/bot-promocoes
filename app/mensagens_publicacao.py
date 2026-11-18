"""Formatação e gravação compartilhadas, sem IA, configuração ou I/O no import."""
from contextlib import closing
from pathlib import Path
import sqlite3
import re


def formatar_preco(valor):
    if valor is None:
        return "-"
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def montar_mensagem_observada(nome, preco, link, *, repetir_nome_completo=True):
    """Texto factual para prévia/exportação; não cria provas ou autorização.

    Características são trechos literais do nome recebido, nunca inferências
    de IA. Alegações promocionais no próprio título exigem revisão da origem.
    Telegram atual envia texto simples: preço fica em linha própria, sem
    introduzir parse_mode/HTML que alterariam a mensagem aprovada.
    """
    from ofertas_catalogo import preco_catalogo_valido
    from links_afiliado import link_afiliado_valido, sanitizar_url
    if (not isinstance(nome, str) or not nome.strip() or len(nome) > 200
            or any(not c.isprintable() for c in nome) or not preco_catalogo_valido(preco)
            or not link_afiliado_valido(link)[0] or sanitizar_url(link) != link):
        raise ValueError("dados_publicos_da_mensagem_invalidos")
    if re.search(r"https?://|www\.|\bmenor\s+preço\b|\bfrete\s+grátis\b|\b\d+[,.]?\d*\s*%\s*(?:off|de desconto)", nome, re.I):
        raise ValueError("titulo_com_alegacao_nao_comprovada")
    nome = re.sub(r"\bMLB[0-9]+\b", "", nome).strip()
    if not nome:
        raise ValueError("nome_do_produto_ausente")
    titulo = nome if len(nome) <= 68 else nome[:65].rsplit(" ", 1)[0] + "…"
    especificacoes = re.findall(r"\b(?:Bluetooth(?:\s+[0-9]+(?:\.[0-9]+)?)?|Wi-Fi(?:\s+[0-9]+[Ee]?)?|"
        r"[0-9]+(?:[.,][0-9]+)?\s*(?:GB|TB|MB|GHz|MHz|mAh|Hz)|GDDR[0-9]+|preto|preta|branco|branca|azul)\b", nome, re.I)
    especificacoes = list(dict.fromkeys(especificacoes))[:4]
    partes = ["🛍️ " + titulo]
    if titulo != nome:
        partes.append(nome if repetir_nome_completo else nome[len(titulo.rstrip("…")):].lstrip())
    partes.append("💰 Preço observado: " + formatar_preco(preco))
    if especificacoes:
        partes.append("Características: " + " • ".join(especificacoes))
    partes.extend(("Ver no Mercado Livre:\n" + link, "Publicidade | Link de afiliado.",
                   "Preço e disponibilidade podem mudar. Confira as condições no anúncio."))
    return "\n\n".join(partes)


def persistir_mensagem(conexao, caminho, id_fila, texto, titulo_ia, titulo_ia_provedor,
                       titulo_final, titulo_origem, *, contexto_esperado=None, promocao_esperada=None):
    from seguranca_publicacao import garantir_seguranca_operacional, validar_prova_afiliado_fila
    from validacao_comercial import validar_fila
    from caminhos import validar_conexao_banco
    validar_conexao_banco(conexao, caminho)
    cursor = conexao.cursor()
    cursor.execute("BEGIN IMMEDIATE")
    garantir_seguranca_operacional(conexao=conexao)
    elegivel, _, contexto_atual = validar_fila(caminho, id_fila, conexao=conexao)
    if not elegivel or contexto_esperado is not None and contexto_atual != contexto_esperado:
        conexao.rollback()
        return False
    atual = cursor.execute("""SELECT id,categoria,termo,produto,preco,product_id,item_id,
        affiliate_url,opportunity_score,status FROM main.fila_publicacao WHERE id=?""", (id_fila,)).fetchone()
    if promocao_esperada is not None and atual != tuple(promocao_esperada):
        conexao.rollback()
        return False
    if cursor.execute("""SELECT 1 FROM main.controle_publicacao WHERE fila_id=?
        AND estado IN ('reservada','enviando','incerta','confirmada') LIMIT 1""", (id_fila,)).fetchone():
        conexao.rollback()
        return False
    if not validar_prova_afiliado_fila(id_fila, mensagem=texto, conexao=conexao)[0]:
        conexao.rollback()
        return False
    cursor.execute("""UPDATE main.fila_publicacao SET mensagem_final=?, copy_gerada_em=CURRENT_TIMESTAMP,
        titulo_ia=?,titulo_ia_provedor=?,titulo_final=?,titulo_origem=?,titulo_gerado_em=CURRENT_TIMESTAMP,
        status='mensagem_pronta' WHERE id=?""",
        (texto,titulo_ia,titulo_ia_provedor,titulo_final,titulo_origem,id_fila))
    alterados = cursor.rowcount
    conexao.commit()
    return alterados > 0


def salvar_mensagem_validada(caminho, id_fila, texto, *, contexto_esperado, promocao_esperada):
    """Mesmo DML do gerador existente; não gera provas, links ou autorização."""
    from caminhos import exigir_banco_existente
    caminho = exigir_banco_existente(caminho)
    with closing(sqlite3.connect(Path(caminho).as_uri() + "?mode=rw", uri=True, timeout=10)) as con:
        try:
            return persistir_mensagem(con, caminho, id_fila, texto, None, None,
                texto.splitlines()[0], "python_fallback", contexto_esperado=contexto_esperado,
                promocao_esperada=promocao_esperada)
        except BaseException:
            con.rollback()
            raise

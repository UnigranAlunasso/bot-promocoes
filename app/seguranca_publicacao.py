import hashlib
import os
import re
import sqlite3

from urllib.parse import (
    parse_qs,
    unquote,
    urlparse,
)

from dotenv import load_dotenv


load_dotenv()


CAMINHO_BANCO = "data/promocoes.db"


# ============================================================
# CONFIGURAÇÕES
# ============================================================

def ler_booleano(nome, padrao=False):
    valor = os.getenv(nome)

    if valor is None:
        return padrao

    return valor.strip().lower() in {
        "1",
        "true",
        "sim",
        "yes",
        "on"
    }


def modo_simulacao():
    return ler_booleano(
        "MODO_SIMULACAO",
        True
    )


def publicacao_ativa():
    return ler_booleano(
        "PUBLICACAO_ATIVA",
        False
    )


def ml_telegram_autorizado():
    return ler_booleano(
        "ML_TELEGRAM_AUTORIZADO",
        False
    )


def chat_id_autorizado():
    return os.getenv(
        "TELEGRAM_CHAT_ID_AUTORIZADO",
        ""
    ).strip()


def max_publicacoes_hora():
    valor = os.getenv(
        "MAX_PUBLICACOES_HORA",
        "8"
    )

    try:
        limite = int(valor)

        if limite < 1:
            return 1

        return limite

    except ValueError:
        return 8


def dominios_permitidos():
    valor = os.getenv(
        "DOMINIOS_AFILIADOS_PERMITIDOS",
        "meli.la"
    )

    return {
        dominio.strip().lower()
        for dominio in valor.split(",")
        if dominio.strip()
    }


# ============================================================
# BANCO DE SEGURANÇA
# ============================================================

def garantir_tabelas_seguranca():
    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    # Guarda tentativas, bloqueios e eventos importantes
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS auditoria_publicacao (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fila_id INTEGER,
            canal TEXT NOT NULL,
            destino TEXT,
            acao TEXT NOT NULL,
            motivo TEXT,
            hash_mensagem TEXT,
            criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Guarda somente envios realmente confirmados
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS publicacoes_enviadas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fila_id INTEGER NOT NULL,
            canal TEXT NOT NULL,
            destino TEXT NOT NULL,
            hash_mensagem TEXT NOT NULL,
            mensagem_id TEXT,
            enviado_em DATETIME DEFAULT CURRENT_TIMESTAMP,

            UNIQUE (
                fila_id,
                canal,
                destino
            )
        )
    """)

    conexao.commit()
    conexao.close()


# ============================================================
# HASH DA MENSAGEM
# ============================================================

def gerar_hash_mensagem(mensagem):
    if not mensagem:
        return None

    return hashlib.sha256(
        mensagem.encode("utf-8")
    ).hexdigest()


# ============================================================
# LOG DE AUDITORIA
# ============================================================

def registrar_auditoria(
    fila_id,
    canal,
    destino,
    acao,
    motivo=None,
    mensagem=None
):
    garantir_tabelas_seguranca()

    hash_mensagem = gerar_hash_mensagem(
        mensagem
    )

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        INSERT INTO auditoria_publicacao (
            fila_id,
            canal,
            destino,
            acao,
            motivo,
            hash_mensagem
        )
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        fila_id,
        canal,
        str(destino) if destino else None,
        acao,
        motivo,
        hash_mensagem
    ))

    conexao.commit()
    conexao.close()


# ============================================================
# VALIDAR STATUS
# ============================================================

def validar_status(status):
    if status != "mensagem_pronta":
        return (
            False,
            (
                "Status não permitido para publicação: "
                f"{status}"
            )
        )

    return (
        True,
        "OK"
    )


# ============================================================
# VALIDAR MENSAGEM
# ============================================================

def validar_mensagem(mensagem):
    if not mensagem:
        return (
            False,
            "Mensagem vazia."
        )

    mensagem = mensagem.strip()

    if len(mensagem) < 20:
        return (
            False,
            "Mensagem curta demais."
        )

    # Limite de texto comum do Telegram
    if len(mensagem) > 4096:
        return (
            False,
            "Mensagem excede 4096 caracteres."
        )

    return (
        True,
        "OK"
    )


# ============================================================
# VALIDAR LINK AFILIADO
# ============================================================

def validar_link_afiliado(url):
    if not url:
        return (
            False,
            "Link afiliado ausente."
        )

    try:
        endereco = urlparse(
            url.strip()
        )

    except Exception:
        return (
            False,
            "Link afiliado inválido."
        )

    if endereco.scheme.lower() != "https":
        return (
            False,
            "Link afiliado precisa usar HTTPS."
        )

    dominio = (
        endereco.hostname
        or ""
    ).lower()

    if dominio not in dominios_permitidos():
        return (
            False,
            (
                "Domínio afiliado não autorizado: "
                f"{dominio}"
            )
        )

    if not endereco.path:
        return (
            False,
            "Link afiliado sem caminho válido."
        )

    return (
        True,
        "OK"
    )



# ============================================================
# PROVA FORTE DO AFILIADO
# ============================================================

MODO_PROVA_AFILIADO = (
    "gerador_edge"
    "+origin_item_exato"
    "+best_price"
)


def normalizar_ml_id(valor):
    if valor is None:
        return None

    valor = str(
        valor
    ).strip().upper()

    if not re.fullmatch(
        r"MLB\d+",
        valor,
    ):
        return None

    return valor


def host_mercado_livre(host):
    if not host:
        return False

    host = str(
        host
    ).strip().lower()

    return (
        host == "mercadolivre.com.br"
        or host.endswith(
            ".mercadolivre.com.br"
        )
    )


def validar_prova_afiliado_fila(
    fila_id,
    affiliate_url=None,
    mensagem=None,
):
    """
    Valida a prova persistida pelo afiliado.py.

    Exige:
    - affiliate_url_verificada = 1
    - data de verificação
    - Product ID e Item ID da prova
    - IDs iguais aos IDs atuais da promoção
    - origin_url do Mercado Livre
    - Product ID exato no /p/
    - wid com Item ID exato
    - pdp_filters com Item ID exato
    - offer_type=BEST_PRICE
    - modo de prova aprovado
    - affiliate_url igual ao meli.la salvo na fila
    - mensagem contendo exatamente o link afiliado validado
      quando a mensagem for fornecida
    """

    try:
        conexao = sqlite3.connect(
            CAMINHO_BANCO
        )

        cursor = conexao.cursor()

        cursor.execute(
            """
            SELECT
                affiliate_url,
                affiliate_url_verificada,
                affiliate_url_verificada_em,
                affiliate_product_id,
                affiliate_item_id,
                affiliate_url_destino,
                affiliate_verificacao_modo,
                product_id,
                item_id
            FROM fila_publicacao
            WHERE id = ?
            LIMIT 1
            """,
            (
                fila_id,
            ),
        )

        linha = cursor.fetchone()
        conexao.close()

    except sqlite3.Error as erro:
        return (
            False,
            (
                "Não foi possível consultar "
                "a prova do afiliado: "
                f"{erro}"
            ),
        )

    if not linha:
        return (
            False,
            "Fila não encontrada para validar o afiliado.",
        )

    (
        url_salva,
        verificada,
        verificada_em,
        affiliate_product_id,
        affiliate_item_id,
        origin_url,
        modo,
        product_id_fila,
        item_id_fila,
    ) = linha

    # Link curto salvo.
    valido, motivo = validar_link_afiliado(
        url_salva
    )

    if not valido:
        return (
            False,
            (
                "Link afiliado salvo inválido: "
                f"{motivo}"
            ),
        )

    # O link que o publicador pretende enviar precisa ser
    # exatamente o link que foi validado e salvo.
    if affiliate_url is not None:
        if str(
            affiliate_url
        ).strip() != str(
            url_salva
        ).strip():
            return (
                False,
                (
                    "O link que seria publicado não "
                    "é o mesmo link afiliado validado."
                ),
            )

    if verificada != 1:
        return (
            False,
            "affiliate_url_verificada não está marcada como 1.",
        )

    if not verificada_em:
        return (
            False,
            (
                "A prova do afiliado não possui "
                "data de verificação."
            ),
        )

    product_id_prova = normalizar_ml_id(
        affiliate_product_id
    )

    item_id_prova = normalizar_ml_id(
        affiliate_item_id
    )

    product_id_atual = normalizar_ml_id(
        product_id_fila
    )

    item_id_atual = normalizar_ml_id(
        item_id_fila
    )

    if not product_id_prova:
        return (
            False,
            "Product ID da prova do afiliado é inválido.",
        )

    if not item_id_prova:
        return (
            False,
            "Item ID da prova do afiliado é inválido.",
        )

    if not product_id_atual:
        return (
            False,
            "Product ID atual da fila é inválido.",
        )

    if not item_id_atual:
        return (
            False,
            "Item ID atual da fila é inválido.",
        )

    # Impede usar uma prova antiga/de outro produto depois de
    # alguém alterar a fila manualmente.
    if product_id_prova != product_id_atual:
        return (
            False,
            (
                "Product ID da prova não corresponde "
                "ao Product ID atual da fila."
            ),
        )

    if item_id_prova != item_id_atual:
        return (
            False,
            (
                "Item ID da prova não corresponde "
                "ao Item ID atual da fila."
            ),
        )

    if modo != MODO_PROVA_AFILIADO:
        return (
            False,
            (
                "Modo de verificação do afiliado "
                "não autorizado: "
                f"{modo}"
            ),
        )

    if not origin_url:
        return (
            False,
            "Origin URL da prova do afiliado está ausente.",
        )

    try:
        origem = urlparse(
            str(
                origin_url
            ).strip()
        )

    except Exception:
        return (
            False,
            "Origin URL da prova do afiliado é inválida.",
        )

    if origem.scheme.lower() != "https":
        return (
            False,
            "Origin URL da prova não usa HTTPS.",
        )

    if not host_mercado_livre(
        origem.hostname
    ):
        return (
            False,
            (
                "Origin URL da prova não pertence "
                "ao Mercado Livre."
            ),
        )

    caminho = unquote(
        origem.path
        or ""
    ).upper()

    encontrado = re.search(
        r"/P/(MLB\d+)",
        caminho,
    )

    if not encontrado:
        return (
            False,
            (
                "Product ID não foi encontrado "
                "na Origin URL da prova."
            ),
        )

    product_id_origem = normalizar_ml_id(
        encontrado.group(1)
    )

    if product_id_origem != product_id_prova:
        return (
            False,
            (
                "Product ID da Origin URL não "
                "corresponde à prova."
            ),
        )

    query = parse_qs(
        origem.query,
        keep_blank_values=True,
    )

    wid = normalizar_ml_id(
        (
            query.get(
                "wid"
            )
            or [
                None
            ]
        )[0]
    )

    if wid != item_id_prova:
        return (
            False,
            (
                "wid da Origin URL não corresponde "
                "ao Item ID da prova."
            ),
        )

    pdp_filters = unquote(
        (
            query.get(
                "pdp_filters"
            )
            or [
                ""
            ]
        )[0]
    ).upper()

    # Exigimos o formato item_id:MLB...
    if (
        f"ITEM_ID:{item_id_prova}"
        not in pdp_filters
    ):
        return (
            False,
            (
                "pdp_filters da Origin URL não "
                "confirma o Item ID exato."
            ),
        )

    offer_type = str(
        (
            query.get(
                "offer_type"
            )
            or [
                ""
            ]
        )[0]
    ).strip().upper()

    if offer_type != "BEST_PRICE":
        return (
            False,
            (
                "Origin URL da prova não possui "
                "offer_type=BEST_PRICE."
            ),
        )

    # A mensagem final precisa publicar justamente o link
    # que passou por toda a validação acima.
    if mensagem is not None:
        mensagem_texto = str(
            mensagem
        )

        if str(
            url_salva
        ).strip() not in mensagem_texto:
            return (
                False,
                (
                    "A mensagem final não contém "
                    "o link afiliado validado."
                ),
            )

    return (
        True,
        "Prova forte do afiliado confirmada.",
    )


# ============================================================
# TRAVA DE CONFORMIDADE MERCADO LIVRE
# ============================================================

def validar_conformidade_ml(
    affiliate_url,
    canal
):
    if not affiliate_url:
        return (
            False,
            "Link afiliado ausente."
        )

    try:
        endereco = urlparse(
            affiliate_url.strip()
        )

    except Exception:
        return (
            False,
            "Não foi possível validar o link afiliado."
        )

    dominio = (
        endereco.hostname
        or ""
    ).lower()

    dominios_ml = {
        "meli.la",
        "mercadolivre.com.br",
        "www.mercadolivre.com.br"
    }

    # A trava só bloqueia links do Mercado Livre
    # quando o destino é Telegram.
    if (
        canal.lower() == "telegram"
        and dominio in dominios_ml
    ):
        if not ml_telegram_autorizado():
            return (
                False,
                (
                    "Mercado Livre no Telegram ainda "
                    "não foi autorizado pela trava "
                    "de conformidade."
                )
            )

    return (
        True,
        "OK"
    )


# ============================================================
# TRAVA DE DESTINO
# ============================================================

def validar_destino(destino):
    autorizado = chat_id_autorizado()

    if not autorizado:
        return (
            False,
            (
                "TELEGRAM_CHAT_ID_AUTORIZADO "
                "ainda não foi configurado."
            )
        )

    if str(destino).strip() != autorizado:
        return (
            False,
            "Destino do Telegram não autorizado."
        )

    return (
        True,
        "OK"
    )


# ============================================================
# ANTI-DUPLICAÇÃO
# ============================================================

def ja_foi_publicado(
    fila_id,
    canal,
    destino
):
    garantir_tabelas_seguranca()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT id
        FROM publicacoes_enviadas
        WHERE fila_id = ?
          AND canal = ?
          AND destino = ?
        LIMIT 1
    """, (
        fila_id,
        canal,
        str(destino)
    ))

    resultado = cursor.fetchone()

    conexao.close()

    return resultado is not None


# ============================================================
# LIMITADOR DE PUBLICAÇÕES
# ============================================================

def quantidade_publicada_ultima_hora(
    canal,
    destino
):
    garantir_tabelas_seguranca()

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        SELECT COUNT(*)
        FROM publicacoes_enviadas
        WHERE canal = ?
          AND destino = ?
          AND enviado_em >= datetime(
              'now',
              '-1 hour'
          )
    """, (
        canal,
        str(destino)
    ))

    quantidade = cursor.fetchone()[0]

    conexao.close()

    return quantidade


def validar_limite_horario(
    canal,
    destino
):
    quantidade = quantidade_publicada_ultima_hora(
        canal,
        destino
    )

    limite = max_publicacoes_hora()

    if quantidade >= limite:
        return (
            False,
            (
                "Limite de publicações por hora "
                f"atingido: {quantidade}/{limite}"
            )
        )

    return (
        True,
        "OK"
    )


# ============================================================
# REGISTRAR ENVIO REAL CONFIRMADO
# ============================================================

def registrar_envio_confirmado(
    fila_id,
    canal,
    destino,
    mensagem,
    mensagem_id=None
):
    garantir_tabelas_seguranca()

    hash_mensagem = gerar_hash_mensagem(
        mensagem
    )

    conexao = sqlite3.connect(
        CAMINHO_BANCO
    )

    cursor = conexao.cursor()

    cursor.execute("""
        INSERT INTO publicacoes_enviadas (
            fila_id,
            canal,
            destino,
            hash_mensagem,
            mensagem_id
        )
        VALUES (?, ?, ?, ?, ?)
    """, (
        fila_id,
        canal,
        str(destino),
        hash_mensagem,
        mensagem_id
    ))

    conexao.commit()
    conexao.close()


# ============================================================
# VALIDAÇÃO COMPLETA
# ============================================================

def validar_publicacao_real(
    fila_id,
    status,
    mensagem,
    affiliate_url,
    canal,
    destino
):
    # --------------------------------------------------------
    # TRAVA 1 - PUBLICAÇÃO GERAL
    # --------------------------------------------------------

    if not publicacao_ativa():
        return (
            False,
            "PUBLICACAO_ATIVA está desligada."
        )

    # --------------------------------------------------------
    # TRAVA 2 - SIMULAÇÃO
    # --------------------------------------------------------

    if modo_simulacao():
        return (
            False,
            "MODO_SIMULACAO está ligado."
        )

    # --------------------------------------------------------
    # TRAVA 3 - STATUS
    # --------------------------------------------------------

    valido, motivo = validar_status(
        status
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 4 - MENSAGEM
    # --------------------------------------------------------

    valido, motivo = validar_mensagem(
        mensagem
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 5 - LINK AFILIADO
    # --------------------------------------------------------

    valido, motivo = validar_link_afiliado(
        affiliate_url
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 6 - PROVA FORTE DO AFILIADO
    # --------------------------------------------------------

    valido, motivo = validar_prova_afiliado_fila(
        fila_id=fila_id,
        affiliate_url=affiliate_url,
        mensagem=mensagem,
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 7 - CONFORMIDADE MERCADO LIVRE
    # --------------------------------------------------------

    valido, motivo = validar_conformidade_ml(
        affiliate_url,
        canal
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 8 - DESTINO AUTORIZADO
    # --------------------------------------------------------

    valido, motivo = validar_destino(
        destino
    )

    if not valido:
        return (
            False,
            motivo
        )

    # --------------------------------------------------------
    # TRAVA 9 - ANTI-DUPLICAÇÃO
    # --------------------------------------------------------

    if ja_foi_publicado(
        fila_id,
        canal,
        destino
    ):
        return (
            False,
            "Essa promoção já foi publicada."
        )

    # --------------------------------------------------------
    # TRAVA 10 - LIMITE POR HORA
    # --------------------------------------------------------

    valido, motivo = validar_limite_horario(
        canal,
        destino
    )

    if not valido:
        return (
            False,
            motivo
        )

    return (
        True,
        "Publicação autorizada."
    )


# ============================================================
# TESTE LOCAL
# ============================================================

def executar_teste():
    garantir_tabelas_seguranca()

    print(
        "\nCAMADA DE SEGURANÇA\n"
    )

    print(
        "Modo simulação:",
        modo_simulacao()
    )

    print(
        "Publicação real ativa:",
        publicacao_ativa()
    )

    print(
        "ML Telegram autorizado:",
        ml_telegram_autorizado()
    )

    print(
        "Limite por hora:",
        max_publicacoes_hora()
    )

    print(
        "Domínios permitidos:",
        ", ".join(
            sorted(
                dominios_permitidos()
            )
        )
    )

    if chat_id_autorizado():
        print(
            "Destino autorizado: configurado"
        )

    else:
        print(
            "Destino autorizado: ainda não configurado"
        )

    print()

    # O estado seguro por padrão
    if (
        modo_simulacao()
        and not publicacao_ativa()
        and not ml_telegram_autorizado()
    ):
        print(
            "✅ ENVIO REAL BLOQUEADO."
        )

        print(
            "🔒 MODO_SIMULACAO está ligado."
        )

        print(
            "🔒 PUBLICACAO_ATIVA está desligada."
        )

        print(
            "🔒 ML_TELEGRAM_AUTORIZADO está desligado."
        )

    else:
        print(
            "⚠️ As configurações não estão "
            "no modo mais seguro."
        )


if __name__ == "__main__":
    executar_teste()
from seguranca_publicacao import (
    validar_conformidade_ml,
    ml_telegram_autorizado
)


def executar():
    print(
        "\nTESTE DA TRAVA DE CONFORMIDADE\n"
    )

    print(
        "ML Telegram autorizado:",
        ml_telegram_autorizado()
    )

    link_teste = (
        "https://meli.la/13AkqRp"
    )

    valido, motivo = validar_conformidade_ml(
        affiliate_url=link_teste,
        canal="telegram"
    )

    print()

    print(
        "Link testado:",
        link_teste
    )

    print(
        "Canal:",
        "telegram"
    )

    print()

    if valido:
        print(
            "⚠️ Link foi autorizado."
        )

        print(
            "Motivo:",
            motivo
        )

    else:
        print(
            "✅ LINK BLOQUEADO."
        )

        print(
            "Motivo:",
            motivo
        )

        print()

        print(
            "🔒 A terceira trava está funcionando."
        )


if __name__ == "__main__":
    executar()
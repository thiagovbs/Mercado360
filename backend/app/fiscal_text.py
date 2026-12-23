"""Leitura de texto de NFC-e da SEFAZ-RJ, adaptada da PoC Mercado360."""

import re
import unicodedata

from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone

from .access_key import parse


class NFCeError(ValueError):
    pass


def decimal_br(value):
    return Decimal(value.strip().replace(".", "").replace(",", "."))


def moeda(value):
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


SCHEMA_VERSION = "2.0"

NUMERO = r"\d+(?:\.\d{3})*(?:,\d+)?"


def normalizar_texto(texto):
    return (
        texto.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\xa0", " ")
        .replace("\u200b", "")
        .replace("\ufeff", "")
        .strip()
    )


def capturar(padrao, texto, obrigatorio=True):

    resultado = re.search(
        padrao, texto, re.IGNORECASE | re.MULTILINE
    )

    if resultado:
        return resultado.group(1).strip()

    if obrigatorio:
        raise NFCeError(
            f"Campo obrigatorio nao encontrado: {padrao}"
        )

    return None


def extrair_produtos(texto):

    padrao = (
        r"^[ \t]*(?P<descricao>[^\n]+?)"
        r"\s*\(C[oó]digo:\s*(?P<codigo>[^)\s]+)\s*\)"
        r"\s*Qtde\.:\s*(?P<quantidade>" + NUMERO + r")"
        r"\s*UN:\s*(?P<unidade>\S+)"
        r"\s*Vl\.\s*Unit\.:\s*"
        r"(?P<unitario>" + NUMERO + r")"
        r"\s*Vl\.\s*Total\s*"
        r"(?P<total>" + NUMERO + r")"
    )

    produtos = []

    for item in re.finditer(
        padrao, texto, re.IGNORECASE | re.MULTILINE
    ):

        produtos.append({
            "sequencia": len(produtos) + 1,
            "codigo": item["codigo"],
            "descricao": item["descricao"].strip(),
            "quantidade": str(decimal_br(
                item["quantidade"]
            )),
            "unidade": item["unidade"],
            "valor_unitario": str(decimal_br(
                item["unitario"]
            )),
            "valor_total": moeda(decimal_br(
                item["total"]
            )),
            "desconto": None
        })

    if not produtos:
        raise NFCeError("Nenhum produto identificado")

    return produtos


def extrair_pagamentos(texto):

    pagamentos = []

    bloco = capturar(
        r"Forma de pagamento:[\s\S]*?"
        r"Valor pago R\$:\s*([\s\S]*?)"
        r"(?=Troco|Informa[cç][aã]o dos Tributos|EMISS[AÃ]O|\Z)",
        texto,
        obrigatorio=False
    )

    if not bloco:
        return pagamentos

    padrao = (
        r"^[ \t]*(?:(\d{2})[ \t]*[-–][ \t]*)?"
        r"(.+?)[ \t]+(" + NUMERO + r")[ \t]*$"
    )

    codigos = {"dinheiro": "01", "cheque": "02", "cartao de credito": "03",
               "cartao de debito": "04", "credito loja": "05",
               "vale alimentacao": "10", "vale refeicao": "11",
               "vale presente": "12", "vale combustivel": "13",
               "pix dinamico": "17", "transferencia bancaria, carteira digital": "18",
               "pix estatico": "20", "sem pagamento": "90", "outros": "99"}
    for item in re.finditer(
        padrao, bloco, re.MULTILINE
    ):
        descricao = item[2].strip()
        chave = "".join(c for c in unicodedata.normalize("NFD", descricao.lower())
                        if not unicodedata.combining(c))
        chave = " ".join(chave.replace("-", " ").split())
        pagamentos.append({
            "codigo": item[1] or codigos.get(chave, ""),
            "descricao": item[2].strip(),
            "valor": moeda(decimal_br(item[3]))
        })

    return pagamentos


def parse_nfce_texto(conteudo):

    texto = normalizar_texto(conteudo)

    estabelecimento = capturar(
        r"^([^\n]+)\n\s*CNPJ:",
        texto
    )

    cnpj = re.sub(
        r"\D", "",
        capturar(r"CNPJ:\s*([\d./-]+)", texto)
    )

    chave = re.sub(
        r"\D", "",
        capturar(
            r"Chave de acesso:\s*([\d \t\n]+)",
            texto
        )
    )

    chave_validada = parse(chave)
    if not chave_validada.valid:
        raise NFCeError("Chave de acesso invalida")

    if not chave_validada.key.is_nfce:
        raise NFCeError("Documento nao e uma NFC-e")

    if cnpj != chave[6:20]:
        raise NFCeError("CNPJ divergente da chave de acesso")

    produtos = extrair_produtos(texto)

    quantidade_declarada = int(capturar(
        r"Qtd\.\s*total de itens:\s*(\d+)",
        texto
    ))

    bruto = decimal_br(capturar(
        r"Valor total R\$:\s*(" + NUMERO + r")",
        texto
    ))

    descontos = decimal_br(
        capturar(
            r"Descontos R\$:\s*(" + NUMERO + r")",
            texto,
            obrigatorio=False
        ) or "0,00"
    )

    liquido = decimal_br(capturar(
        r"Valor a pagar R\$:\s*(" + NUMERO + r")",
        texto
    ))

    troco_texto = capturar(
        r"Troco\s*(" + NUMERO + r")",
        texto,
        obrigatorio=False
    )

    troco = (
        decimal_br(troco_texto)
        if troco_texto is not None else None
    )

    tributos_texto = capturar(
        r"Tributos Totais Incidentes[^\n]*?"
        r"R\$\s*(" + NUMERO + r")",
        texto,
        obrigatorio=False
    )

    tributos = (
        decimal_br(tributos_texto)
        if tributos_texto is not None else None
    )

    emissao = capturar(
        r"Emiss[aã]o:\s*"
        r"(\d{2}/\d{2}/\d{4}\s+"
        r"\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2})",
        texto
    )

    data_emissao = datetime.strptime(
        emissao,
        "%d/%m/%Y %H:%M:%S%z"
    ).isoformat()

    protocolo = capturar(
        r"Protocolo de Autoriza[cç][aã]o:\s*(\d{15})",
        texto,
        obrigatorio=False
    )

    pagamentos = extrair_pagamentos(texto)

    soma_produtos = sum(
        Decimal(p["valor_total"]) for p in produtos
    )

    soma_pagamentos = sum(
        Decimal(p["valor"]) for p in pagamentos
    )

    validacao = {
        "chave_44_digitos": len(chave) == 44,
        "digito_verificador": chave_validada.valid,
        "modelo_nfce": chave[20:22] == "65",
        "quantidade_itens": (
            len(produtos) == quantidade_declarada
        ),
        "soma_produtos": soma_produtos == bruto,
        "total_liquido": bruto - descontos == liquido,
        "data_emissao": data_emissao is not None,
        "protocolo_autorizacao": protocolo is not None,
        "pagamentos_identificados": bool(pagamentos),
        "total_pagamentos": (
            soma_pagamentos - (troco or Decimal("0"))
            == liquido
        ) if pagamentos else None
    }

    return {
        "versao_schema": SCHEMA_VERSION,
        "origem_importacao": "texto_sefaz_rj",
        "data_importacao": datetime.now(
            timezone.utc
        ).isoformat(),
        "chave_acesso": chave,
        "codigo_uf": chave[:2],
        "modelo_documento": chave[20:22],
        "estabelecimento": estabelecimento,
        "cnpj": cnpj,
        "numero": int(chave[25:34]),
        "serie": int(chave[22:25]),
        "data_emissao": data_emissao,
        "protocolo_autorizacao": protocolo,
        "quantidade_itens": len(produtos),
        "valor_bruto": moeda(bruto),
        "descontos": moeda(descontos),
        "valor_liquido": moeda(liquido),
        "troco": moeda(troco) if troco is not None else None,
        "tributos_totais": (
            moeda(tributos) if tributos is not None else None
        ),
        "pagamentos": pagamentos,
        "validacao": validacao,
        "produtos": produtos
    }

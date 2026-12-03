"""Testes da associação de linha fiscal a item genérico.

As descrições usadas aqui têm o formato real de cupom de supermercado
brasileiro: tudo em caixa alta, sem acento, marca no meio, embalagem no fim e
abreviação onde não coube.

Nenhuma nota fiscal real passou por aqui. Os limiares de `matching.py` ainda
não foram calibrados -- estes testes fixam o COMPORTAMENTO esperado, não a
precisão do motor contra dados de verdade.
"""

from decimal import Decimal

from app.matching import (
    AMBIGUOUS,
    HIGH,
    NONE,
    Alias,
    FiscalLine,
    match,
    normalize,
)

LISTA = ["Arroz", "Leite", "Café", "Detergente", "Banana", "Feijão", "Iogurte"]


def alias(generic: str, descricao: str, **kwargs) -> Alias:
    """Alias como a família teria confirmado: guarda a descrição normalizada."""
    return Alias(generic, normalize(descricao).text, **kwargs)


# ---------------------------------------------------------------- normalização


def test_tira_acento_e_caixa():
    assert normalize("Café Torrado").text == "cafe torrado"


def test_expande_abreviacao_conhecida():
    assert normalize("DET LIQ YPE NEUTRO").text == "detergente liquido ype neutro"


def test_nao_expande_abreviacao_ambigua():
    # LT e lata ou litro; SAB e sabao ou sabonete; COND e condensado ou
    # condicionador. Expandir errado apaga o texto original para sempre.
    assert "lt" in normalize("ATUM LT 170G").tokens
    assert "sab" in normalize("SAB YPE 90G").tokens
    assert "cond" in normalize("LEITE COND MOCA").tokens


def test_separa_a_medida_do_nome():
    n = normalize("ARROZ TIO JOAO TP1 5KG")
    assert n.text == "arroz tio joao tp1"
    assert n.measure.quantity == Decimal("5")
    assert n.measure.unit == "kg"


def test_aceita_virgula_decimal():
    n = normalize("LEITE ITALAC 1,5L")
    assert n.measure.quantity == Decimal("1.5")
    assert n.measure.unit == "l"


def test_unidade_sem_numero_nao_vira_medida():
    # "BANANA PRATA KG" e vendida a granel: o KG e o modo de venda, nao a
    # quantidade comprada -- essa vem da linha fiscal.
    n = normalize("BANANA PRATA KG")
    assert n.measure is None
    assert n.text == "banana prata"


def test_converte_para_base_quando_confiavel():
    assert normalize("CAFE PILAO 500G").measure.to_base() == (Decimal("0.500"), "kg")
    assert normalize("DET YPE 500ML").measure.to_base() == (Decimal("0.500"), "l")


def test_nao_converte_o_que_nao_da():
    # Um pacote de quanto? Nao da para saber, e inventar estragaria a
    # comparacao de preco por quilo.
    assert normalize("BISC MARILAN 2PCT").measure.to_base() is None


def test_descricao_vazia_nao_quebra():
    assert normalize("").text == ""
    assert match(FiscalLine("")).confidence == NONE


# ------------------------------------------------- a regra central do módulo


def test_sem_alias_nada_e_automatico():
    """A primeira nota da família não associa nada sozinha."""
    for descricao in [
        "ARROZ TIO JOAO TP1 5KG",
        "LEITE UHT ITALAC INT 1L",
        "CAFE PILAO TRAD 500G",
        "DET LIQ YPE NEUTRO 500ML",
    ]:
        resultado = match(FiscalLine(descricao), (), LISTA)
        assert resultado.confidence == AMBIGUOUS, descricao
        assert resultado.generic_name is None
        assert resultado.suggestions


def test_leite_condensado_nao_vira_leite_sozinho():
    """A armadilha que define o desenho do módulo.

    "LEITE CONDENSADO" contém "Leite" inteiro e marca 100 em qualquer medida
    de semelhança por tokens. Associar automaticamente jogaria leite condensado
    na conta do leite para sempre, sem ninguém ver.
    """
    resultado = match(FiscalLine("LEITE CONDENSADO MOCA 395G"), (), LISTA)
    assert resultado.confidence == AMBIGUOUS
    assert resultado.generic_name is None
    assert resultado.suggestions[0].generic_name == "Leite"


def test_o_que_nao_esta_na_lista_nao_e_sugerido():
    resultado = match(FiscalLine("SACOLA PLASTICA"), (), LISTA)
    assert resultado.confidence == NONE
    assert resultado.suggestions == ()


# ------------------------------------------------------ evidência aprendida


def test_descricao_ja_confirmada_associa_sozinha():
    aliases = [alias("Arroz", "ARROZ TIO JOAO TP1 5KG")]
    resultado = match(FiscalLine("ARROZ TIO JOAO TP1 5KG"), aliases, LISTA)
    assert resultado.confidence == HIGH
    assert resultado.generic_name == "Arroz"
    assert resultado.reason == "alias_exact"


def test_mesma_marca_embalagem_diferente_associa_sozinha():
    """Comprar o pacote de 2 kg em vez do de 5 kg é a mesma compra."""
    aliases = [alias("Arroz", "ARROZ TIO JOAO TP1 5KG")]
    resultado = match(FiscalLine("ARROZ TIO JOAO TP1 2KG"), aliases, LISTA)
    assert resultado.confidence == HIGH
    assert resultado.generic_name == "Arroz"


def test_marca_diferente_ainda_pergunta():
    aliases = [alias("Arroz", "ARROZ TIO JOAO TP1 5KG")]
    resultado = match(FiscalLine("ARROZ CAMIL TP1 5KG"), aliases, LISTA)
    assert resultado.confidence == AMBIGUOUS


def test_gtin_vence_e_ignora_formatacao():
    aliases = [alias("Café", "CAFE PILAO TRAD 500G", gtin="7896089011258")]
    resultado = match(
        FiscalLine("CAFE EM PO PILAO TRADICIONAL", gtin="789 6089 011258"),
        aliases,
        LISTA,
    )
    assert resultado.confidence == HIGH
    assert resultado.generic_name == "Café"
    assert resultado.reason == "gtin"


def test_codigo_interno_vale_so_na_mesma_loja():
    """O código 7 de um mercado não tem relação com o código 7 de outro."""
    aliases = [
        alias("Café", "CAFE PILAO", store_cnpj="11.111.111/0001-11", internal_code="7")
    ]

    mesma_loja = match(
        FiscalLine("CAF PIL 500", store_cnpj="11111111000111", internal_code="7"),
        aliases,
        LISTA,
    )
    assert mesma_loja.confidence == HIGH
    assert mesma_loja.reason == "store_code"

    outra_loja = match(
        FiscalLine("CAF PIL 500", store_cnpj="22.222.222/0001-22", internal_code="7"),
        aliases,
        LISTA,
    )
    assert outra_loja.confidence != HIGH


def test_gtin_desconhecido_nao_atrapalha():
    aliases = [alias("Arroz", "ARROZ TIO JOAO TP1 5KG")]
    resultado = match(
        FiscalLine("ARROZ TIO JOAO TP1 5KG", gtin="0000000000000"), aliases, LISTA
    )
    assert resultado.confidence == HIGH
    assert resultado.reason == "alias_exact"


# ----------------------------------------------------------------- empates


def test_um_token_a_mais_ja_distingue_variantes():
    """"COM GAS" muda o produto, e o texto preserva essa diferença.

    A garrafa de 510 ml contra a de 500 ml é a mesma água: a medida sai do
    texto antes da comparação. Já o "GAS" fica, e é o que separa as duas.
    """
    aliases = [
        alias("Água", "AGUA MINERAL CRYSTAL 500ML"),
        alias("Água com gás", "AGUA MINERAL CRYSTAL GAS 500ML"),
    ]
    resultado = match(FiscalLine("AGUA MINERAL CRYSTAL 510ML"), aliases, LISTA)
    assert resultado.confidence == HIGH
    assert resultado.generic_name == "Água"


def test_evidencia_que_aponta_para_dois_genericos_pergunta():
    """Dois aliases contraditórios não escolhem por ordem de leitura do banco.

    As restrições de unicidade deveriam impedir isto. Se falharem, devolver o
    primeiro da lista seria escolher em silêncio, por acaso.
    """
    aliases = [
        alias("Leite", "LEITE ITALAC INTEGRAL 1L"),
        alias("Creme de leite", "LEITE ITALAC INTEGRAL 1L"),
    ]
    resultado = match(FiscalLine("LEITE ITALAC INTEGRAL 1L"), aliases, LISTA)
    assert resultado.confidence == AMBIGUOUS
    assert resultado.reason == "alias_exact_conflict"
    assert {s.generic_name for s in resultado.suggestions} == {"Leite", "Creme de leite"}


def test_mesmo_gtin_para_dois_genericos_pergunta():
    aliases = [
        alias("Café", "CAFE PILAO 500G", gtin="7896089011258"),
        alias("Café solúvel", "CAFE PILAO SOLUVEL 200G", gtin="7896089011258"),
    ]
    resultado = match(FiscalLine("CAFE QUALQUER", gtin="7896089011258"), aliases, LISTA)
    assert resultado.confidence == AMBIGUOUS
    assert resultado.reason == "gtin_conflict"


def test_varios_aliases_do_mesmo_generico_nao_sao_empate():
    """Duas marcas de arroz já confirmadas continuam sendo 'Arroz'."""
    aliases = [
        alias("Arroz", "ARROZ TIO JOAO TP1 5KG"),
        alias("Arroz", "ARROZ TIO JOAO TP1 1KG"),
    ]
    resultado = match(FiscalLine("ARROZ TIO JOAO TP1 2KG"), aliases, LISTA)
    assert resultado.confidence == HIGH
    assert resultado.generic_name == "Arroz"


def test_sugestao_nao_repete_o_mesmo_nome():
    """O mesmo genérico chega por dois caminhos; a tela mostra um só."""
    aliases = [alias("Arroz", "ARROZ CAMIL TP1 1KG")]
    resultado = match(FiscalLine("ARROZ PRATO FINO TP1 5KG"), aliases, LISTA)
    nomes = [s.generic_name for s in resultado.suggestions]
    assert len(nomes) == len(set(nomes))


# ------------------------------------------------------------- aprendizado


def test_uma_confirmacao_cala_a_pergunta_seguinte():
    """O ciclo que o documento pede: corrigir uma vez ensina para sempre."""
    linha = FiscalLine("IOG DANONE MORANGO 170G")

    antes = match(linha, (), LISTA)
    assert antes.confidence == AMBIGUOUS

    # A pessoa confirma "Iogurte" na tela de revisão; vira alias.
    aprendido = [alias("Iogurte", linha.description)]

    depois = match(linha, aprendido, LISTA)
    assert depois.confidence == HIGH
    assert depois.generic_name == "Iogurte"

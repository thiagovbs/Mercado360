"""Testes da chave de acesso.

O teste que ancora todos os outros é ``test_digito_confere_com_as_referencias``:
sem uma chave sabidamente boa vinda de fora, um validador de dígito verificador
só prova que concorda consigo mesmo. Os dois casos vêm da suíte da ``nfelib``
(biblioteca Dart de NF-e), e o mesmo algoritmo está no crate ``dfe``.
"""

from app.access_key import (
    BAD_MONTH,
    CHECK_DIGIT,
    EMPTY,
    LENGTH_PROBLEM,
    NOT_NUMERIC,
    UNKNOWN_MODEL,
    UNKNOWN_UF,
    check_digit_for,
    parse,
)

# Corpos de 43 dígitos com o dígito verificador esperado, da suíte da nfelib.
# O primeiro cai no caso geral (resto > 1) e o segundo no caso especial
# (resto 0 ou 1, que gera dígito 0) -- os dois ramos do cálculo.
REFERENCIAS = [
    ("4321040556386800216755001000046006168753835", "2"),
    ("4321040933247600010255003000006223120026887", "0"),
]

VALIDA = REFERENCIAS[0][0] + REFERENCIAS[0][1]


# ------------------------------------------------------------ o verificador


def test_digito_confere_com_as_referencias():
    for corpo, esperado in REFERENCIAS:
        assert check_digit_for(corpo) == esperado


def test_chave_boa_passa_inteira():
    conferida = parse(VALIDA)
    assert conferida.valid
    assert conferida.problems == ()
    assert conferida.key is not None
    assert conferida.key.digits == VALIDA


def test_digito_trocado_e_recusado():
    """O erro que isto existe para pegar: um dígito digitado errado."""
    trocado = VALIDA[:10] + ("8" if VALIDA[10] != "8" else "3") + VALIDA[11:]
    conferida = parse(trocado)
    assert not conferida.valid
    assert CHECK_DIGIT in conferida.problems


def test_dois_digitos_invertidos_sao_recusados():
    """Inverter dois vizinhos é o erro de digitação mais comum depois da troca."""
    a, b = VALIDA[12], VALIDA[13]
    assert a != b, "o teste precisa de dois dígitos diferentes para inverter"
    invertida = VALIDA[:12] + b + a + VALIDA[14:]
    assert CHECK_DIGIT in parse(invertida).problems


# ------------------------------------------------------------- os campos


def test_campos_saem_separados():
    key = parse(VALIDA).key
    assert key is not None
    assert key.uf == "RS"
    assert key.year == 2021
    assert key.month == 4
    assert key.model == "55"
    assert key.model_name == "NF-e"
    assert key.is_nfce is False
    assert key.cnpj == "05563868002167"
    assert key.series == "001"
    assert key.number == "000046006"


def test_separadores_do_danfe_nao_atrapalham():
    """O DANFE imprime em grupos de quatro, e é assim que a pessoa copia."""
    em_grupos = " ".join(VALIDA[i : i + 4] for i in range(0, 44, 4))
    assert parse(em_grupos).valid
    assert parse(em_grupos).key.digits == VALIDA
    assert parse(VALIDA).key.formatted() == em_grupos


# -------------------------------------------------------- o que é recusado


def test_chave_vazia():
    for entrada in (None, "", "   ", "-- --"):
        assert parse(entrada).problems == (EMPTY,)


def test_tamanho_errado():
    assert parse(VALIDA[:-1]).problems == (LENGTH_PROBLEM,)
    assert parse(VALIDA + "0").problems == (LENGTH_PROBLEM,)


def test_letra_na_chave_e_recusada_por_conteudo_nao_por_tamanho():
    """CNPJ alfanumérico muda o cálculo; até lá, recusar é mais honesto."""
    com_letra = "A" + VALIDA[1:]
    assert parse(com_letra).problems == (NOT_NUMERIC,)


def test_estado_inexistente():
    problemas = parse("99" + VALIDA[2:]).problems
    assert UNKNOWN_UF in problemas


def test_modelo_que_nao_e_nota():
    problemas = parse(VALIDA[:20] + "99" + VALIDA[22:]).problems
    assert UNKNOWN_MODEL in problemas


def test_mes_inexistente():
    problemas = parse(VALIDA[:4] + "13" + VALIDA[6:]).problems
    assert BAD_MONTH in problemas


def test_problemas_vem_todos_de_uma_vez():
    """A tela explica tudo numa vez em vez de a pessoa corrigir em etapas."""
    problemas = parse("99" + VALIDA[2:20] + "99" + VALIDA[22:]).problems
    assert UNKNOWN_UF in problemas
    assert UNKNOWN_MODEL in problemas


# ------------------------------------------------------------ a nota real


def test_a_nota_que_o_usuario_trouxe_nao_fecha():
    """A NFC-e do Mundial que motivou este módulo.

    Os campos batem com o que está impresso na nota, mas o verificador não
    fecha. Fica registrado aqui para não se perder: foi o que mostrou que o
    documento era ilustrativo, e é exatamente o caso que este módulo pega.
    """
    conferida = parse("3326 1233 3049 8100 0977 6507 4000 9923 2010 0000 0019")

    assert conferida.problems == (CHECK_DIGIT,)
    key = conferida.key
    assert key is not None
    # Tudo o mais bate com a cara da nota, que é o que torna o erro discreto.
    assert key.uf == "RJ"
    assert key.is_nfce is True
    assert key.cnpj == "33304981000977"
    assert key.series == "074"
    assert key.number == "000992320"
    assert key.check_digit == "9"
    assert check_digit_for(key.digits[:43]) == "8"


def test_mensagens_saem_em_portugues():
    mensagens = parse(VALIDA[:-1] + ("0" if VALIDA[-1] != "0" else "1")).messages()
    assert mensagens and all(isinstance(m, str) and m for m in mensagens)

"""Testes dos endpoints de sugestão e aprendizado.

A regra de decisão tem testes próprios, sem banco, em ``test_matching.py``.
Aqui o que importa é o que só aparece com banco e sessão: o ciclo
perguntar → confirmar → não perguntar mais, a correção de uma resposta errada,
e o isolamento entre famílias.
"""

import uuid

from tests.conftest import register


def _match(device, lines, **extra):
    response = device.client.post(
        f"/api/v1/households/{device.household_id}/match",
        json={"lines": lines, **extra},
        headers=device.headers,
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()["results"]


def _confirm(device, description, generic_name, **extra):
    response = device.client.post(
        f"/api/v1/households/{device.household_id}/aliases",
        json={"description": description, "generic_name": generic_name, **extra},
        headers=device.headers,
    )
    assert response.status_code in (200, 201), response.get_json()
    return response.get_json()


def _add_item(device, name):
    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": name}, "2026-12-03T10:00:00.000Z")])
    return item_id


# ------------------------------------------------------------------ o ciclo


def test_primeira_nota_pergunta_tudo(device):
    _add_item(device, "Arroz")
    _add_item(device, "Café")

    results = _match(
        device,
        [
            {"description": "ARROZ TIO JOAO TP1 5KG"},
            {"description": "CAFE PILAO TRAD 500G"},
        ],
    )

    assert [r["confidence"] for r in results] == ["ambiguous", "ambiguous"]
    assert results[0]["suggestions"][0]["generic_name"] == "Arroz"
    assert results[1]["suggestions"][0]["generic_name"] == "Café"


def test_confirmar_cala_a_pergunta_seguinte(device):
    _add_item(device, "Arroz")
    descricao = "ARROZ TIO JOAO TP1 5KG"

    assert _match(device, [{"description": descricao}])[0]["confidence"] == "ambiguous"

    _confirm(device, descricao, "Arroz")

    depois = _match(device, [{"description": descricao}])[0]
    assert depois["confidence"] == "high"
    assert depois["generic_name"] == "Arroz"


def test_confirmar_de_novo_corrige_em_vez_de_duplicar(device):
    """A correção é o mesmo gesto da confirmação."""
    descricao = "LEITE COND MOCA 395G"

    primeiro = _confirm(device, descricao, "Leite")
    assert primeiro["generic_name"] == "Leite"

    segundo = _confirm(device, descricao, "Leite condensado")
    assert segundo["id"] == primeiro["id"]
    assert segundo["generic_name"] == "Leite condensado"

    listagem = device.client.get(
        f"/api/v1/households/{device.household_id}/aliases", headers=device.headers
    ).get_json()["aliases"]
    assert len(listagem) == 1

    resultado = _match(device, [{"description": descricao}])[0]
    assert resultado["generic_name"] == "Leite condensado"


def test_esquecer_desfaz_o_aprendizado(device):
    alias = _confirm(device, "IOG DANONE MORANGO 170G", "Iogurte")

    apagado = device.client.delete(
        f"/api/v1/households/{device.household_id}/aliases/{alias['id']}",
        headers=device.headers,
    )
    assert apagado.status_code == 200

    resultado = _match(device, [{"description": "IOG DANONE MORANGO 170G"}])[0]
    assert resultado["confidence"] != "high"


def test_confirmacao_sem_gtin_nao_apaga_o_gtin_aprendido(device):
    _confirm(device, "CAFE PILAO TRAD 500G", "Café", gtin="7896089011258")
    atualizado = _confirm(device, "CAFE PILAO TRAD 500G", "Café torrado")
    assert atualizado["gtin"] == "7896089011258"


def test_identidade_forte_absorve_mudanca_de_descricao(device):
    original = _confirm(device, "Café Pilão", "Café", gtin="7896089011258")
    updated = _confirm(device, "CAF PIL TRAD", "Café torrado", gtin="7896089011258")
    assert updated["id"] == original["id"]
    assert updated["hits"] == 2


def test_identidades_de_aliases_distintos_geram_conflito(device):
    _confirm(device, "Café Pilão", "Café", gtin="7896089011258")
    _confirm(device, "Arroz Tipo 1", "Arroz", store_cnpj="12345678000199", internal_code="0007")
    response = device.client.post(
        f"/api/v1/households/{device.household_id}/aliases", headers=device.headers,
        json={"description": "Café Pilão", "generic_name": "Café",
              "store_cnpj": "12345678000199", "internal_code": "0007"},
    )
    assert response.status_code == 409
    assert response.json["error"]["code"] == "alias_conflict"


# ------------------------------------------------------------- lista e nota


def test_sugestao_sai_dos_itens_da_lista(device):
    """O que não está na lista nem na memória não é sugerido."""
    _add_item(device, "Detergente")

    results = _match(
        device,
        [{"description": "DET LIQ YPE NEUTRO 500ML"}, {"description": "SACOLA PLASTICA"}],
    )
    assert results[0]["suggestions"][0]["generic_name"] == "Detergente"
    assert results[1]["confidence"] == "none"
    assert results[1]["suggestions"] == []


def test_item_removido_da_lista_nao_sugere(device):
    item_id = _add_item(device, "Detergente")
    device.sync([device.delete(item_id, "2026-12-03T11:00:00.000Z")])

    resultado = _match(device, [{"description": "DET LIQ YPE NEUTRO 500ML"}])[0]
    assert resultado["confidence"] == "none"


def test_cnpj_da_nota_vale_para_as_linhas(device):
    """O CNPJ costuma vir uma vez por nota, não em cada item."""
    _confirm(
        device,
        "CAFE PILAO",
        "Café",
        store_cnpj="11111111000111",
        internal_code="7",
    )

    resultado = _match(
        device,
        [{"description": "CAF PIL 500", "internal_code": "7"}],
        store_cnpj="11.111.111/0001-11",
    )[0]
    assert resultado["confidence"] == "high"
    assert resultado["reason"] == "store_code"


def test_medida_volta_convertida(device):
    resultado = _match(device, [{"description": "CAFE PILAO TRAD 500G"}])[0]
    assert resultado["measure"]["quantity"] == "500"
    assert resultado["measure"]["unit"] == "g"
    assert resultado["measure"]["base_quantity"] == "0.500"
    assert resultado["measure"]["base_unit"] == "kg"


def test_medida_sem_conversao_confiavel_vem_nula(device):
    resultado = _match(device, [{"description": "BISC MARILAN 2PCT"}])[0]
    assert resultado["measure"]["unit"] == "pct"
    assert resultado["measure"]["base_quantity"] is None


# ----------------------------------------------------------------- limites


def test_corpo_sem_linhas_e_recusado(device):
    response = device.client.post(
        f"/api/v1/households/{device.household_id}/match",
        json={"lines": []},
        headers=device.headers,
    )
    assert response.status_code == 400


def test_confirmacao_sem_texto_aproveitavel_e_recusada(device):
    response = device.client.post(
        f"/api/v1/households/{device.household_id}/aliases",
        json={"description": "---", "generic_name": "Arroz"},
        headers=device.headers,
    )
    assert response.status_code == 400


# -------------------------------------------------------------- isolamento


def test_familia_nao_enxerga_o_aprendizado_da_outra(client, device):
    """O que uma família ensinou não vale para outra, nem vaza na listagem."""
    _confirm(device, "ARROZ TIO JOAO TP1 5KG", "Arroz")

    outra = register(client, email="outra@example.com", name="Outra")
    outro_token = {"Authorization": f"Bearer {outra['token']}"}
    outra_casa = outra["households"][0]["id"]

    # A outra família continua sem memória nenhuma.
    sugestao = client.post(
        f"/api/v1/households/{outra_casa}/match",
        json={"lines": [{"description": "ARROZ TIO JOAO TP1 5KG"}]},
        headers=outro_token,
    ).get_json()["results"][0]
    assert sugestao["confidence"] != "high"

    # E não alcança a família alheia nem pedindo pelo id dela.
    for rota, metodo in [
        (f"/api/v1/households/{device.household_id}/aliases", client.get),
        (f"/api/v1/households/{device.household_id}/match", client.post),
    ]:
        resposta = metodo(
            rota,
            headers=outro_token,
            **({"json": {"lines": [{"description": "X"}]}} if metodo is client.post else {}),
        )
        assert resposta.status_code == 403, rota


def test_sem_token_nao_passa(client, device):
    resposta = client.get(f"/api/v1/households/{device.household_id}/aliases")
    assert resposta.status_code == 401

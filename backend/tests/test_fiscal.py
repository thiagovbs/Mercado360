import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from app.access_key import check_digit_for
from app.extensions import db
from conftest import register


def fiscal_text():
    body = "33" "2612" "12345678000199" "65" "001" "000000001" "1" "98765432"
    return f"""Mercado de teste
CNPJ: 12.345.678/0001-99
ARROZ TIPO 1 (Código: 0007) Qtde.: 1 UN: UN Vl. Unit.: 10,50 Vl. Total 10,50
Qtd. total de itens: 1
Valor total R$: 10,50
Descontos R$: 0,50
Valor a pagar R$: 10,00
Forma de pagamento:
Valor pago R$:
01 - Dinheiro 20,00
Troco 10,00
EMISSÃO
Emissão: 07/12/2026 12:30:00-03:00
Protocolo de Autorização: 123456789012345
Chave de acesso: {body}{check_digit_for(body)}
"""


def test_preview_and_import_are_isolated_and_idempotent(client, device, second_device):
    url = f"/api/v1/households/{device.household_id}/fiscal/receipts"
    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": "Arroz", "checked": True},
                               "2026-12-07T14:00:00Z")])
    payload = {"text": fiscal_text(), "list_id": device.list_id}
    preview = client.post(url + "/preview", headers=device.headers, json=payload)
    assert preview.status_code == 200, preview.get_json()
    assert preview.json["cart"] == [{"id": item_id, "name": "Arroz"}]
    assert preview.json["items"][0]["product_code"] == "0007"
    assert client.get(url, headers=device.headers).json["receipts"] == []

    created = client.post(url, headers=device.headers, json=payload)
    assert created.status_code == 201, created.get_json()
    receipt_id = created.json["receipt"]["id"]
    detail_url = f"{url}/{receipt_id}"
    detail = client.get(detail_url, headers=second_device.headers)
    assert detail.json["receipt"]["net"] == "10.00"
    assert detail.json["receipt"]["issued_at"] == "2026-12-07T15:30:00+00:00"
    assert detail.json["items"][0]["discount"] is None
    assert detail.json["payments"][0]["amount"] == "20.00"
    assert device.sync()["changes"]["items"] == []

    repeat = client.post(url, headers=second_device.headers, json=payload)
    assert repeat.status_code == 200
    assert repeat.json["duplicate"] is True
    assert repeat.json["receipt"]["id"] == receipt_id
    divergence = {"text": fiscal_text().replace("ARROZ TIPO 1", "FEIJÃO")}
    assert client.post(url, headers=device.headers, json=divergence).status_code == 409

    outsider = register(client, email="outra-familia@example.com")
    headers = {"Authorization": f"Bearer {outsider['token']}"}
    assert client.get(detail_url, headers=headers).status_code == 403
    assert client.post(url, headers=headers, json=payload).status_code == 403
    other_url = f"/api/v1/households/{outsider['households'][0]['id']}/fiscal/receipts"
    assert client.get(f"{other_url}/{receipt_id}", headers=headers).status_code == 404
    assert client.post(other_url, headers=headers, json=payload).status_code == 201


def test_invalid_totals_cannot_be_stored(client, device):
    url = f"/api/v1/households/{device.household_id}/fiscal/receipts"
    payload = {"text": fiscal_text().replace("Troco 10,00", "Troco 9,00")}
    response = client.post(url, headers=device.headers, json=payload)
    assert response.status_code == 400
    assert "total_pagamentos" in response.json["error"]["details"]
    assert client.get(url, headers=device.headers).json["receipts"] == []


def _base_operation(kind, base_id, name=None):
    return {"type": kind, "op_id": str(uuid.uuid4()), "entity_id": base_id, "fields": {"name": name}}


def test_confirmed_links_and_alias_follow_base_rename(client, device):
    root = f"/api/v1/households/{device.household_id}"
    url = root + "/fiscal/receipts"
    base_id = str(uuid.uuid4())
    cart_id = str(uuid.uuid4())
    device.sync([
        _base_operation("base.add", base_id, "Arroz"),
        device.upsert(cart_id, {"name": "Arroz", "checked": True}, "2026-12-07T14:00:00Z"),
    ])
    payload = {
        "text": fiscal_text(), "list_id": device.list_id,
        "reconciliations": [{
            "line_number": 1, "base_list_item_id": base_id, "shopping_item_id": cart_id, "learn": True,
        }],
    }
    response = client.post(url, headers=device.headers, json=payload)
    assert response.status_code == 201, response.json
    receipt_id = response.json["receipt"]["id"]
    assert client.post(url, headers=device.headers, json=payload).json["duplicate"]
    assert device.sync()["changes"]["items"] == []
    device.sync([_base_operation("base.rename", base_id, "Arroz branco")])
    evidence = {"store_cnpj": "12345678000199", "lines": [{"description": "ARROZ", "internal_code": "0007"}]}
    match = client.post(root + "/match", headers=device.headers, json=evidence).json["results"][0]
    assert match["generic_name"] == "Arroz branco"
    assert match["reason"] == "store_code"
    alias = client.get(root + "/aliases", headers=device.headers).json["aliases"][0]
    assert alias["hits"] == 1
    assert alias["base_list_item_id"] == base_id

    device.sync([
        device.delete(cart_id, "2026-12-07T15:00:00Z"),
        _base_operation("base.delete", base_id),
    ])
    match = client.post(root + "/match", headers=device.headers, json=evidence).json["results"][0]
    assert match["generic_name"] is None
    detail = client.get(f"{url}/{receipt_id}", headers=device.headers).json
    assert detail["items"][0]["reconciliation"] == {
        "generic_name": "Arroz", "base_list_item_id": base_id, "shopping_item_id": cart_id,
    }


def test_stale_link_rolls_back_import(client, device):
    url = f"/api/v1/households/{device.household_id}/fiscal/receipts"
    base_id = str(uuid.uuid4())
    device.sync([_base_operation("base.add", base_id, "Arroz"), _base_operation("base.delete", base_id)])
    payload = {"text": fiscal_text(), "reconciliations": [{"line_number": 1, "base_list_item_id": base_id}]}
    response = client.post(url, headers=device.headers, json=payload)
    assert response.status_code == 409
    assert response.json["error"]["code"] == "reconciliation_stale"
    assert client.get(url, headers=device.headers).json["receipts"] == []
    assert client.post(url, headers=device.headers, json={"text": fiscal_text()}).status_code == 201


def test_concurrent_confirmation_only_learns_once(app, device, second_device):
    if db.session.get_bind().dialect.name != "postgresql":
        pytest.skip("concorrência exige PostgreSQL")
    base_id = str(uuid.uuid4())
    device.sync([_base_operation("base.add", base_id, "Arroz")])
    root = f"/api/v1/households/{device.household_id}"
    payload = {
        "text": fiscal_text(),
        "reconciliations": [{"line_number": 1, "base_list_item_id": base_id, "learn": True}],
    }
    barrier = Barrier(2)

    def submit(reference):
        barrier.wait(timeout=5)
        return app.test_client().post(root + "/fiscal/receipts", headers=reference.headers, json=payload)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(submit, (device, second_device)))
    assert sorted(response.status_code for response in responses) == [200, 201]
    receipts = [response.json["receipt"]["id"] for response in responses]
    assert receipts[0] == receipts[1]
    aliases = device.client.get(root + "/aliases", headers=device.headers).json["aliases"]
    assert len(aliases) == 1 and aliases[0]["hits"] == 1


def test_dashboard_uses_local_month_and_keeps_note_and_product_totals_separate(client, device):
    root = f"/api/v1/households/{device.household_id}/fiscal"
    base_id = str(uuid.uuid4())
    device.sync([_base_operation("base.add", base_id, "Arroz")])
    note = fiscal_text().replace("07/12/2026 12:30:00", "31/12/2026 23:30:00")
    created = client.post(root + "/receipts", headers=device.headers, json={
        "text": note,
        "reconciliations": [{"line_number": 1, "base_list_item_id": base_id}],
    })
    assert created.status_code == 201, created.json
    device.sync([_base_operation("base.rename", base_id, "Arroz branco")])
    response = client.get(root + "/dashboard?from=2026-11&to=2026-12", headers=device.headers)
    assert response.status_code == 200, response.json
    assert response.json["receipt_count"] == 1
    assert response.json["total"] == response.json["average"] == "10.00"
    assert response.json["discounts"] == "0.50"
    assert response.json["months"] == [
        {"name": "2026-11", "amount": "0.00"}, {"name": "2026-12", "amount": "10.00"},
    ]
    assert response.json["products"] == [{"name": "Arroz branco", "amount": "10.50"}]
    assert response.json["stores"][0]["amount"] == "10.00"
    assert response.json["unlinked"] == "0.00"
    empty = client.get(root + "/dashboard?from=2027-01&to=2027-01", headers=device.headers)
    assert empty.json["receipt_count"] == 0
    assert client.get(root + "/dashboard?from=2026-12&to=2026-01", headers=device.headers).status_code == 400
    outsider = register(client, email="dashboard-privado@example.com")
    headers = {"Authorization": f"Bearer {outsider['token']}"}
    assert client.get(root + "/dashboard", headers=headers).status_code == 403


def test_price_history_weights_quantities_and_leaves_missing_months_blank(client, device):
    root = f"/api/v1/households/{device.household_id}/fiscal"
    base_id = str(uuid.uuid4())
    beans_id = str(uuid.uuid4())
    device.sync([_base_operation("base.add", base_id, "Arroz"),
                 _base_operation("base.add", beans_id, "Feijão")])
    first = fiscal_text()
    key = first.split("Chave de acesso: ")[1].strip()
    second_key = key[:34] + "198765433"
    second = first.replace(key, second_key + check_digit_for(second_key))
    second = (second.replace("Qtde.: 1 ", "Qtde.: 3 ")
              .replace("Unit.: 10,50", "Unit.: 3,50"))
    third_key = key[:34] + "198765434"
    third = first.replace(key, third_key + check_digit_for(third_key)).replace("ARROZ TIPO 1", "FEIJÃO")
    for text, target in ((first, base_id), (second, base_id), (third, beans_id)):
        response = client.post(root + "/receipts", headers=device.headers, json={
            "text": text,
            "reconciliations": [{"line_number": 1, "base_list_item_id": target}],
        })
        assert response.status_code == 201, response.json
    response = client.get(root + "/dashboard/prices", headers=device.headers, query_string={
        "from": "2026-11", "to": "2027-01", "product": ["base:" + base_id, "base:" + beans_id],
    })
    assert response.status_code == 200, response.json
    assert response.json["months"] == ["2026-11", "2026-12", "2027-01"]
    assert response.json["series"] == [{
        "name": "Arroz", "product": "base:" + base_id, "unit": "UN",
        "prices": [None, "5.25", None],
    }, {
        "name": "Feijão", "product": "base:" + beans_id, "unit": "UN",
        "prices": [None, "10.50", None],
    }]


@pytest.mark.parametrize("payment,code", [("Cartão de Débito 10,00", "04"),
    ("04 - Cartão de Débito 10,00", "04"), ("Pagamento não identificado 10,00", "")])
def test_payment_without_numeric_prefix(client, device, payment, code):
    url = f"/api/v1/households/{device.household_id}/fiscal/receipts"
    note = fiscal_text().replace("01 - Dinheiro 20,00", payment).replace("Troco 10,00", "Troco 0,00")
    response = client.post(url + "/preview", headers=device.headers, json={"text": note})
    assert response.status_code == 200, response.json
    assert response.json["payments"][0]["code"] == code
    assert response.json["payments"][0]["amount"] == "10.00"
    created = client.post(url, headers=device.headers, json={"text": note})
    assert created.status_code == 201, created.json


@pytest.mark.parametrize("payment_lines,change,expected", [
    ("Cartão de Débito 6,50\nCartão de Débito 2,00\nCartão de Débito 1,50",
     "0,00", [("04", "6.50"), ("04", "2.00"), ("04", "1.50")]),
    ("04 - Cartão de Débito 4,00\n03 - Cartão de Crédito 6,00",
     "0,00", [("04", "4.00"), ("03", "6.00")]),
    ("01 - Dinheiro 10,00\nCartão de Débito 5,00",
     "5,00", [("01", "10.00"), ("04", "5.00")]),
])
def test_multiple_payments_preview_and_import(client, device, payment_lines, change, expected):
    url = f"/api/v1/households/{device.household_id}/fiscal/receipts"
    note = fiscal_text().replace("01 - Dinheiro 20,00", payment_lines).replace(
        "Troco 10,00", "Troco " + change)
    preview = client.post(url + "/preview", headers=device.headers, json={"text": note})
    assert preview.status_code == 200, preview.json
    assert [(p["code"], p["amount"]) for p in preview.json["payments"]] == expected
    created = client.post(url, headers=device.headers, json={"text": note})
    assert created.status_code == 201, created.json
    detail = client.get(url + "/" + created.json["receipt"]["id"], headers=device.headers)
    assert detail.status_code == 200
    assert sorted((p["code"], p["amount"]) for p in detail.json["payments"]) == sorted(expected)


def test_multiple_payments_with_invalid_total_are_rejected(client, device):
    url = f"/api/v1/households/{device.household_id}/fiscal/receipts"
    note = fiscal_text().replace("01 - Dinheiro 20,00",
        "Cartão de Débito 6,00\nCartão de Débito 3,00").replace("Troco 10,00", "Troco 0,00")
    response = client.post(url, headers=device.headers, json={"text": note})
    assert response.status_code == 400
    assert "total_pagamentos" in response.json["error"]["details"]
    assert client.get(url, headers=device.headers).json["receipts"] == []

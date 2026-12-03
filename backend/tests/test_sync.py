"""Testes do motor de sincronização -- os critérios de aceite da fase 2."""

from __future__ import annotations

import uuid


def _items(body):
    return {item["id"]: item for item in body["changes"]["items"]}


def test_item_criado_offline_chega_ao_servidor(device):
    item_id = str(uuid.uuid4())
    body = device.sync([device.upsert(item_id, {"name": "Arroz", "quantity": "2"}, "2026-12-03T10:00:00.000Z")])

    assert body["results"][0]["status"] == "applied"
    item = _items(body)[item_id]
    assert item["name"] == "Arroz"
    assert item["quantity"] == "2.000"
    assert item["checked"] is False


def test_reenviar_a_mesma_operacao_nao_duplica(device):
    item_id = str(uuid.uuid4())
    op = device.upsert(item_id, {"name": "Feijao"}, "2026-12-03T10:00:00.000Z")

    device.sync([op])
    # O cliente não recebeu a resposta e tenta de novo: mesmo op_id.
    body = device.sync([op])

    assert body["results"][0]["status"] == "duplicate"

    device.cursor = 0
    tudo = device.sync()
    assert len([i for i in tudo["changes"]["items"] if i["id"] == item_id]) == 1


def test_cursor_entrega_apenas_o_que_mudou(device):
    device.sync([device.upsert(str(uuid.uuid4()), {"name": "Leite"}, "2026-12-03T10:00:00.000Z")])
    primeiro_cursor = device.cursor

    vazio = device.sync()
    assert vazio["changes"]["items"] == []
    assert vazio["cursor"] == primeiro_cursor

    device.sync([device.upsert(str(uuid.uuid4()), {"name": "Cafe"}, "2026-12-03T10:05:00.000Z")])
    assert device.cursor > primeiro_cursor


def test_alteracoes_simultaneas_em_itens_distintos_sao_preservadas(device, second_device):
    """O caso do documento: iPod marca arroz e feijao enquanto o Android adiciona cafe."""
    arroz, feijao = str(uuid.uuid4()), str(uuid.uuid4())
    device.sync(
        [
            device.upsert(arroz, {"name": "Arroz"}, "2026-12-03T09:00:00.000Z"),
            device.upsert(feijao, {"name": "Feijao"}, "2026-12-03T09:00:01.000Z"),
        ]
    )
    second_device.sync()  # o Android já conhece os dois itens

    # iPod offline marca os dois.
    ipod_ops = [
        device.upsert(arroz, {"checked": True}, "2026-12-03T10:00:00.000Z"),
        device.upsert(feijao, {"checked": True}, "2026-12-03T10:00:01.000Z"),
    ]
    # Android offline adiciona cafe.
    cafe = str(uuid.uuid4())
    android_ops = [second_device.upsert(cafe, {"name": "Cafe"}, "2026-12-03T10:00:02.000Z")]

    # Android reconecta primeiro, iPod depois.
    second_device.sync(android_ops)
    body = device.sync(ipod_ops)

    final = _items(body)
    assert final[arroz]["checked"] is True
    assert final[feijao]["checked"] is True
    assert final[cafe]["name"] == "Cafe"


def test_edicoes_em_campos_diferentes_do_mesmo_item_coexistem(device, second_device):
    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": "Leite", "quantity": "1"}, "2026-12-03T09:00:00.000Z")])
    second_device.sync()

    # Android muda a quantidade; iPod marca como comprado. Nada se perde.
    second_device.sync([second_device.upsert(item_id, {"quantity": "3"}, "2026-12-03T10:00:00.000Z")])
    body = device.sync([device.upsert(item_id, {"checked": True}, "2026-12-03T10:00:05.000Z")])

    item = _items(body)[item_id]
    assert item["quantity"] == "3.000"
    assert item["checked"] is True
    assert item["name"] == "Leite"


def test_edicao_mais_antiga_nao_sobrescreve_a_mais_nova(device, second_device):
    """A ordem de chegada ao servidor não e a ordem de edição."""
    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": "Detergente"}, "2026-12-03T09:00:00.000Z")])
    second_device.sync()

    # Editado as 11h no Android, mas só sincroniza depois.
    novo = second_device.upsert(item_id, {"name": "Detergente neutro"}, "2026-12-03T11:00:00.000Z")
    # Editado as 10h no iPod, chega primeiro.
    antigo = device.upsert(item_id, {"name": "Detergente limao"}, "2026-12-03T10:00:00.000Z")

    second_device.sync([novo])
    body = device.sync([antigo])

    assert _items(body)[item_id]["name"] == "Detergente neutro"


def test_exclusao_vence_edicao_concorrente(device, second_device):
    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": "Banana"}, "2026-12-03T09:00:00.000Z")])
    second_device.sync()

    second_device.sync([second_device.delete(item_id, "2026-12-03T10:00:00.000Z")])
    # Edição posterior, feita por quem ainda não sabia da exclusão.
    body = device.sync([device.upsert(item_id, {"quantity": "5"}, "2026-12-03T10:30:00.000Z")])

    assert body["results"][0]["status"] == "ignored"
    assert _items(body)[item_id]["deleted"] is True


def test_exclusao_vence_mesmo_chegando_depois(device, second_device):
    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": "Pao"}, "2026-12-03T09:00:00.000Z")])
    second_device.sync()

    device.sync([device.upsert(item_id, {"quantity": "2"}, "2026-12-03T10:30:00.000Z")])
    body = second_device.sync([second_device.delete(item_id, "2026-12-03T10:00:00.000Z")])

    assert body["results"][0]["status"] == "applied"
    assert _items(body)[item_id]["deleted"] is True


def test_excluir_duas_vezes_e_inofensivo(device):
    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": "Sal"}, "2026-12-03T09:00:00.000Z")])
    device.sync([device.delete(item_id, "2026-12-03T10:00:00.000Z")])
    body = device.sync([device.delete(item_id, "2026-12-03T10:05:00.000Z")])

    assert body["results"][0]["status"] == "ignored"


def test_item_em_lista_desconhecida_e_rejeitado(device):
    op = device.upsert(str(uuid.uuid4()), {"name": "X"}, "2026-12-03T10:00:00.000Z", list_id=str(uuid.uuid4()))
    body = device.sync([op])

    assert body["results"][0]["status"] == "rejected"
    assert body["changes"]["items"] == []


def test_dispositivo_novo_recebe_a_lista_inteira(device, second_device):
    for nome in ("Arroz", "Feijao", "Leite"):
        device.sync([device.upsert(str(uuid.uuid4()), {"name": nome}, f"2026-12-03T09:00:0{len(nome)}.000Z")])

    body = second_device.sync()  # cursor 0
    nomes = {item["name"] for item in body["changes"]["items"]}
    assert nomes == {"Arroz", "Feijao", "Leite"}


def test_empate_de_relogio_e_resolvido_de_forma_deterministica(device, second_device):
    """Mesmo milissegundo nos dois aparelhos: desempate pelo device_id."""
    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": "Acucar"}, "2026-12-03T09:00:00.000Z")])
    second_device.sync()

    instante = "2026-12-03T10:00:00.000Z"
    device.sync([device.upsert(item_id, {"name": "do ipod"}, instante)])
    body = second_device.sync([second_device.upsert(item_id, {"name": "do android"}, instante)])

    # "ipod-touch" > "android" na comparacao de strings: o iPod vence.
    assert _items(body)[item_id]["name"] == "do ipod"


def test_operacoes_de_outra_familia_sao_bloqueadas(client, device):
    from tests.conftest import register

    vizinho = register(client, email="vizinho@example.com", name="Vizinho")
    household = vizinho["households"][0]

    item_id = str(uuid.uuid4())
    device.sync([device.upsert(item_id, {"name": "Arroz"}, "2026-12-03T09:00:00.000Z")])

    # O vizinho tenta editar um item que não e da família dele.
    response = client.post(
        "/api/v1/sync",
        json={
            "household_id": household["id"],
            "device_id": "vizinho",
            "cursor": 0,
            "operations": [
                {
                    "op_id": str(uuid.uuid4()),
                    "type": "item.upsert",
                    "entity_id": item_id,
                    "list_id": household["lists"][0]["id"],
                    "fields": {"name": "invadido"},
                    "clocks": {"name": {"t": "2026-12-03T11:00:00.000Z", "d": "vizinho"}},
                }
            ],
        },
        headers={"Authorization": "Bearer " + vizinho["token"]},
    )

    assert response.status_code == 200
    assert response.get_json()["results"][0]["status"] == "rejected"

    body = device.sync()
    device.cursor = 0
    tudo = device.sync()
    assert _items(tudo)[item_id]["name"] == "Arroz"

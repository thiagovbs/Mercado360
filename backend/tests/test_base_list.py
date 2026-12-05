from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import BaseListItem, ShoppingItem
from conftest import Device, register


def operation(kind, name=None, entity_id=None, list_id=None):
    return {
        "type": kind,
        "op_id": str(uuid4()),
        "entity_id": entity_id or str(uuid4()),
        "fields": {"name": name},
        "list_id": list_id,
        "client_ts": "2026-12-05T15:00:00.000Z",
    }


def test_incremental_import_sharing_and_retry(device, second_device):
    add = operation("base.add", "  Café   moído ")
    equivalent = operation("base.add", "CAFE\u0301 MOIDO")
    more = operation("base.add", "Arroz")
    body = device.sync([add, equivalent, more, add])
    assert [row["status"] for row in body["results"]] == [
        "applied", "ignored", "applied", "duplicate",
    ]
    items = second_device.sync()["changes"]["base_items"]
    assert {item["name"] for item in items} == {"Café moído", "Arroz"}
    assert second_device.sync()["changes"]["base_items"] == []


def test_rename_remove_and_reimport(device, second_device):
    add = operation("base.add", "Leite")
    entity_id = add["entity_id"]
    device.sync([add, operation("base.add", "Café")])
    second_device.sync()
    duplicate = operation("base.rename", "cafe", entity_id)
    assert device.sync([duplicate])["results"][0]["status"] == "ignored"

    rename = operation("base.rename", "Leite integral", entity_id)
    device.sync([rename])
    assert second_device.sync()["changes"]["base_items"][0]["name"] == "Leite integral"

    delete = operation("base.delete", entity_id=entity_id)
    device.sync([delete, rename, operation("base.rename", "Leite", entity_id)])
    assert second_device.sync()["changes"]["base_items"][0]["deleted"]
    fresh = operation("base.add", "Leite integral")
    assert device.sync([fresh])["results"][0]["status"] == "applied"


def test_deduplicate_selection_and_keep_base_after_shopping(device, second_device):
    device.sync([operation("base.add", "Café"), operation("base.add", "Arroz")])
    pick = operation("item.add_from_base", "Café", list_id=device.list_id)
    arroz = operation("item.add_from_base", "Arroz", list_id=device.list_id)
    selected = device.sync([pick, arroz, pick])["changes"]["items"]
    assert {item["name"] for item in selected} == {"Café", "Arroz"}
    assert all(float(item["quantity"]) == 1 and not item["checked"] for item in selected)

    timestamp = "2026-12-05T16:00:00.000Z"
    device.sync([device.upsert(pick["entity_id"], {"checked": True}, timestamp)])
    duplicate = operation("item.add_from_base", "CAFE", list_id=device.list_id)
    edit = second_device.upsert(duplicate["entity_id"], {"quantity": 3}, timestamp)
    reply = second_device.sync([duplicate, edit])
    assert reply["results"][0]["discard_item"] == duplicate["entity_id"]
    assert reply["results"][1]["status"] == "ignored"
    assert [item["id"] for item in reply["changes"]["items"] if not item["deleted"]] == [
        arroz["entity_id"], pick["entity_id"]
    ]

    device.sync([device.delete(pick["entity_id"], timestamp)])
    second_device.cursor = 0
    assert {row["name"] for row in second_device.sync()["changes"]["base_items"]} == {"Café", "Arroz"}
    again = operation("item.add_from_base", "Café", list_id=device.list_id)
    assert device.sync([again])["results"][0]["status"] == "applied"


def test_family_isolation(client, device):
    original = operation("base.add", "Arroz")
    device.sync([original])
    session = register(client, "vizinho@example.com")
    other_household = session["households"][0]
    other = Device(client, session["token"], other_household["id"], other_household["lists"][0]["id"], "other")
    forged = operation("base.delete", entity_id=original["entity_id"])
    result = other.sync([original, forged, operation("base.add", "Arroz")])
    assert [row["status"] for row in result["results"]] == ["rejected", "rejected", "applied"]
    assert len(result["changes"]["base_items"]) == 1
    assert result["changes"]["base_items"][0]["id"] != original["entity_id"]


def test_sync_pages_keep_interleaved_changes(app, device, second_device):
    app.config["SYNC_PAGE_SIZE"] = 1
    names = ["Arroz", "Batata", "Café"]
    operations = []
    for name in names:
        operations.extend([
            operation("base.add", name),
            operation("item.add_from_base", name, list_id=device.list_id),
        ])
    device.sync(operations)
    observed = {"lists": [], "items": [], "base_items": []}
    for _ in range(10):
        result = second_device.sync()
        for group, rows in observed.items():
            rows.extend(result["changes"][group])
        if not result["has_more"]:
            break
    else:
        pytest.fail("cursor não chegou à última página")

    assert len(observed["lists"]) == 1
    assert [item["name"] for item in observed["items"]] == names
    assert [item["name"] for item in observed["base_items"]] == names


def test_simultaneous_postgresql_requests(app, device, second_device):
    if db.session.get_bind().dialect.name != "postgresql":
        pytest.skip("concorrência exige PostgreSQL")

    def submit(reference, name):
        independent = Device(
            app.test_client(), reference.token, reference.household_id,
            reference.list_id, reference.device_id,
        )
        ops = [operation("base.add", name), operation("item.add_from_base", name, list_id=reference.list_id)]
        barrier.wait(timeout=5)
        return independent.sync(ops)

    barrier = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(submit, device, "Café")
        two = pool.submit(submit, second_device, "CAFE")
        statuses = sorted(result["status"] for request in (one, two) for result in request.result()["results"])
    assert statuses == ["applied", "applied", "ignored", "ignored"]
    assert db.session.query(BaseListItem).filter_by(deleted_at=None).count() == 1
    assert db.session.query(ShoppingItem).filter_by(deleted_at=None).count() == 1

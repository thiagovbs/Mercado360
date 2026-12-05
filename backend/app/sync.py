"""Endpoint único de sincronização: envia operações pendentes e recebe mudancas.

Um ciclo completo cabe em uma requisição:

    POST /api/v1/sync
    { household_id, device_id, cursor, operations: [...] }
    -> { results: [...], changes: {...}, cursor, server_time }

O cliente só remove uma operação da fila local depois de ver o ``op_id`` dela
em ``results``. Como o servidor guarda cada ``op_id`` aplicado, reenviar o
mesmo lote (timeout, queda de rede, aba fechada no meio) não duplica nada.
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from .base_list import apply_base_operation, clean_name, name_key
from .changes import lock_household, next_change_seq
from .errors import BadRequest
from .extensions import db
from .merge import delete_item, iso_now, merge_item
from .models import BaseListItem, ShoppingItem, ShoppingList, SyncOperation, utcnow
from .security import current_user, login_required, require_membership

bp = Blueprint("sync", __name__, url_prefix="/api/v1")

BASE_OPS = {"base.add", "base.rename", "base.delete"}
SUPPORTED_OPS = BASE_OPS | {"item.upsert", "item.delete", "item.add_from_base"}


@bp.post("/sync")
@login_required
def sync():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Corpo da requisição deve ser um objeto JSON.")

    household_id = str(data.get("household_id") or "")
    require_membership(household_id)

    device_id = str(data.get("device_id") or "").strip()[:64]
    if not device_id:
        raise BadRequest("device_id e obrigatorio.")

    try:
        cursor = int(data.get("cursor") or 0)
    except (TypeError, ValueError):
        raise BadRequest("cursor inválido.")

    operations = data.get("operations") or []
    if not isinstance(operations, list):
        raise BadRequest("operations deve ser uma lista.")
    max_ops = current_app.config["SYNC_MAX_OPERATIONS"]
    if len(operations) > max_ops:
        raise BadRequest(f"Envie no máximo {max_ops} operações por vez.")

    # Serializa as sincronizações concorrentes desta família e nos da o
    # contador de onde sairao os novos change_seq.
    household = lock_household(household_id)

    user = current_user()
    lists = {
        row.id: row
        for row in db.session.query(ShoppingList).filter_by(household_id=household_id).all()
    }

    results = [
        _apply_operation(op, household, lists, device_id, user.id) for op in operations
    ]

    changes, next_cursor, has_more = _collect_changes(household, cursor)
    db.session.commit()

    return jsonify(
        {
            "server_time": iso_now(),
            "cursor": next_cursor,
            "has_more": has_more,
            "results": results,
            "changes": changes,
        }
    )


def _apply_operation(op, household, lists, device_id, user_id) -> dict:
    if not isinstance(op, dict):
        return {"op_id": None, "status": "rejected", "reason": "operação inválida"}

    op_id = str(op.get("op_id") or "")
    op_type = str(op.get("type") or "")
    entity_id = str(op.get("entity_id") or "")

    if not op_id or not entity_id:
        return {"op_id": op_id or None, "status": "rejected", "reason": "op_id e entity_id são obrigatorios"}
    if len(op_id) > 36 or len(entity_id) > 36 or "\x00" in op_id + entity_id:
        return {"op_id": op_id, "status": "rejected", "reason": "identificador inválido"}
    if op_type not in SUPPORTED_OPS:
        return {"op_id": op_id, "status": "rejected", "reason": f"tipo não suportado: {op_type}"}

    # Idempotência: já vimos esta operação, devolve o mesmo resultado.
    existing = db.session.get(SyncOperation, op_id)
    if existing is not None:
        if existing.household_id != household.id:
            return {"op_id": op_id, "status": "rejected", "reason": "operação de outra família"}
        stored = dict(existing.result or {})
        stored.update({"op_id": op_id, "status": "duplicate"})
        return stored

    if op_type == "item.upsert":
        outcome = _apply_upsert(op, household, lists, device_id, user_id, entity_id)
    elif op_type == "item.delete":
        outcome = _apply_delete(op, household, device_id, entity_id)
    elif op_type == "item.add_from_base":
        outcome = _add_from_base(op, household, lists, device_id, user_id, entity_id)
    else:
        outcome = apply_base_operation(op, household, entity_id)

    db.session.add(
        SyncOperation(
            op_id=op_id,
            household_id=household.id,
            user_id=user_id,
            device_id=device_id,
            entity_type="base_list_item" if op_type in BASE_OPS else "shopping_item",
            entity_id=entity_id,
            op_type=op_type,
            payload=_payload_of(op),
            client_ts=str(op.get("client_ts") or "")[:40] or None,
            received_at=utcnow(),
            result=outcome,
        )
    )
    return {"op_id": op_id, **outcome}


def _payload_of(op: dict) -> dict:
    """Guarda a operação recebida, sem campos de controle, para auditoria."""
    return {
        key: op.get(key)
        for key in ("list_id", "fields", "clocks", "clock")
        if op.get(key) is not None
    }


def _add_from_base(op, household, lists, device_id, user_id, entity_id):
    fields = op.get("fields")
    name = clean_name(fields.get("name")) if isinstance(fields, dict) else ""
    key = name_key(name)
    list_id = str(op.get("list_id") or "")
    target = lists.get(list_id)
    if not key or target is None or target.deleted_at is not None:
        return {"status": "rejected", "reason": "produto ou lista inválidos", "discard_item": entity_id}
    if db.session.get(ShoppingItem, entity_id) is not None:
        return {"status": "rejected", "reason": "identificador já utilizado"}

    items = db.session.query(ShoppingItem).filter_by(
        household_id=household.id, list_id=list_id, deleted_at=None
    )
    if any(name_key(item.name) == key for item in items):
        # A exclusão terminal impede que uma edição enfileirada depois da
        # seleção recrie o item provisório. Também chega aos demais aparelhos.
        now = utcnow()
        db.session.add(ShoppingItem(
            id=entity_id, list_id=list_id, household_id=household.id, name=name,
            created_by=user_id, deleted_at=now, change_seq=next_change_seq(household),
        ))
        return {"status": "ignored", "reason": "produto já está na lista atual", "discard_item": entity_id}

    # Nome capturado no momento da seleção, inclusive se a base mudar
    # enquanto este aparelho estiver offline.
    clock = {"t": str(op.get("client_ts") or iso_now())[:40], "d": device_id}
    payload = {"name": name, "quantity": 1, "checked": False}
    return _apply_upsert(
        {**op, "fields": payload, "clocks": dict.fromkeys(payload, clock)},
        household, lists, device_id, user_id, entity_id,
    )


def _apply_upsert(op, household, lists, device_id, user_id, entity_id) -> dict:
    fields = op.get("fields") or {}
    clocks = op.get("clocks") or {}
    if not isinstance(fields, dict) or not isinstance(clocks, dict):
        return {"status": "rejected", "entity_id": entity_id, "reason": "fields/clocks inválidos"}

    item = db.session.get(ShoppingItem, entity_id)

    if item is None:
        list_id = str(op.get("list_id") or "")
        target = lists.get(list_id)
        if target is None or target.deleted_at is not None:
            return {"status": "rejected", "entity_id": entity_id, "reason": "lista desconhecida"}

        item = ShoppingItem(
            id=entity_id,
            list_id=list_id,
            household_id=household.id,
            name="",
            checked=False,
            clocks={},
            created_by=user_id,
            created_at=utcnow(),
        )
        db.session.add(item)
    elif item.household_id != household.id:
        # Nunca deixa um item atravessar a fronteira da família.
        return {"status": "rejected", "entity_id": entity_id, "reason": "item de outra família"}

    if item.deleted_at is not None:
        # Exclusão e terminal: a edição e descartada e o cliente e avisado para
        # poder remover o item da tela.
        return {"status": "ignored", "entity_id": entity_id, "reason": "item removido"}

    changed = merge_item(item, fields, clocks, device_id)
    if "checked" in changed and item.checked:
        item.checked_by = user_id

    if changed or item.change_seq == 0:
        item.updated_at = utcnow()
        item.last_device = device_id
        item.change_seq = next_change_seq(household)

    return {
        "status": "applied",
        "entity_id": entity_id,
        "changed": changed,
        "change_seq": item.change_seq,
    }


def _apply_delete(op, household, device_id, entity_id) -> dict:
    clock = op.get("clock") or {}
    if not isinstance(clock, dict) or not clock.get("t"):
        return {"status": "rejected", "entity_id": entity_id, "reason": "clock ausente"}

    item = db.session.get(ShoppingItem, entity_id)
    if item is None:
        # Excluir algo que o servidor nunca viu: nada a fazer, mas a operação
        # fica registrada para não ser reaplicada.
        return {"status": "ignored", "entity_id": entity_id, "reason": "item inexistente"}
    if item.household_id != household.id:
        return {"status": "rejected", "entity_id": entity_id, "reason": "item de outra família"}

    if not delete_item(item, clock):
        return {"status": "ignored", "entity_id": entity_id, "reason": "já removido"}

    item.updated_at = utcnow()
    item.last_device = device_id
    item.change_seq = next_change_seq(household)
    return {"status": "applied", "entity_id": entity_id, "change_seq": item.change_seq}


def _collect_changes(household, cursor: int):
    """Devolve tudo que mudou depois de ``cursor``, em ordem de change_seq.

    Listas e itens compartilham o mesmo contador, então um único cursor cobre
    os dois. Quando a pagina enche, o cursor avanca só ate o último registro
    realmente entregue e ``has_more`` manda o cliente pedir de novo.
    """
    page_size = current_app.config["SYNC_PAGE_SIZE"]

    lists = (
        db.session.query(ShoppingList)
        .filter(ShoppingList.household_id == household.id, ShoppingList.change_seq > cursor)
        .order_by(ShoppingList.change_seq.asc())
        .limit(page_size + 1)
        .all()
    )
    items = (
        db.session.query(ShoppingItem)
        .filter(ShoppingItem.household_id == household.id, ShoppingItem.change_seq > cursor)
        .order_by(ShoppingItem.change_seq.asc())
        .limit(page_size + 1)
        .all()
    )

    base_items = (
        db.session.query(BaseListItem)
        .filter(BaseListItem.household_id == household.id, BaseListItem.change_seq > cursor)
        .order_by(BaseListItem.change_seq.asc())
        .limit(page_size + 1)
        .all()
    )

    # O primeiro registro omitido em qualquer coleção limita o cursor.
    collections = (lists, items, base_items)
    bounds = [rows[page_size].change_seq - 1 for rows in collections if len(rows) > page_size]
    has_more = bool(bounds)
    next_cursor = min(bounds) if has_more else max(cursor, household.change_seq or 0)
    return (
        {
            "lists": [row.public() for row in lists if row.change_seq <= next_cursor],
            "items": [row.public() for row in items if row.change_seq <= next_cursor],
            "base_items": [row.public() for row in base_items if row.change_seq <= next_cursor],
        },
        next_cursor,
        has_more,
    )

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

from .changes import lock_household, next_change_seq
from .errors import BadRequest
from .extensions import db
from .merge import delete_item, iso_now, merge_item
from .models import ShoppingItem, ShoppingList, SyncOperation, utcnow
from .security import current_user, login_required, require_membership

bp = Blueprint("sync", __name__, url_prefix="/api/v1")

SUPPORTED_OPS = {"item.upsert", "item.delete"}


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

    db.session.commit()

    changes, next_cursor, has_more = _collect_changes(household, cursor)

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
    if op_type not in SUPPORTED_OPS:
        return {"op_id": op_id, "status": "rejected", "reason": f"tipo não suportado: {op_type}"}

    # Idempotência: já vimos esta operação, devolve o mesmo resultado.
    existing = db.session.get(SyncOperation, op_id)
    if existing is not None:
        stored = dict(existing.result or {})
        stored.update({"op_id": op_id, "status": "duplicate"})
        return stored

    if op_type == "item.upsert":
        outcome = _apply_upsert(op, household, lists, device_id, user_id, entity_id)
    else:
        outcome = _apply_delete(op, household, device_id, entity_id)

    db.session.add(
        SyncOperation(
            op_id=op_id,
            household_id=household.id,
            user_id=user_id,
            device_id=device_id,
            entity_type="shopping_item",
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

    has_more = len(lists) > page_size or len(items) > page_size
    lists = lists[:page_size]
    items = items[:page_size]

    if has_more:
        seqs = [row.change_seq for row in lists] + [row.change_seq for row in items]
        # Para o cursor no menor "último entregue" entre as duas colecoes, para
        # não pular registros da colecao que foi truncada.
        bounds = []
        if lists:
            bounds.append(lists[-1].change_seq)
        if items:
            bounds.append(items[-1].change_seq)
        next_cursor = min(bounds) if bounds else max([cursor] + seqs)
    else:
        next_cursor = max(cursor, household.change_seq or 0)

    return (
        {
            "lists": [row.public() for row in lists],
            "items": [row.public() for row in items],
        },
        next_cursor,
        has_more,
    )

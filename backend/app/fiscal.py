"""Prévia, importação e consulta de NFC-e por família."""

import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError

from .aliases import _load_aliases, learn_alias
from .changes import lock_household
from .errors import ApiError, BadRequest, Conflict, NotFound
from .extensions import db
from .fiscal_models import FiscalReceipt, FiscalReceiptItem, FiscalReceiptPayment, FiscalReconciliation
from .fiscal_text import parse_nfce_texto
from .matching import FiscalLine, match, normalize
from .models import BaseListItem, ShoppingItem, ShoppingList, new_id
from .security import current_user, login_required, require_membership

bp = Blueprint("fiscal", __name__, url_prefix="/api/v1/households/<household_id>/fiscal")
MAX_TEXT_BYTES = 256_000
PAGE_SIZE = 30
REPORT_ZONE = ZoneInfo("America/Sao_Paulo")


def _decimal(value, precision=14, scale=2):
    if value is None:
        return None
    number = Decimal(value)
    rounded = number.quantize(Decimal(1).scaleb(-scale))
    if rounded != number or not 0 <= number < 10 ** (precision - scale):
        raise ValueError("Valor fora da precisão suportada")
    return rounded


def _parse_request():
    # A PWA envia JSON de tamanho conhecido. Limite também o corpo bruto,
    # pois um campo desconhecido ou JSON inválido pode ser maior que o texto.
    request.max_content_length = MAX_TEXT_BYTES * 6
    if request.content_length is not None and request.content_length > request.max_content_length:
        raise BadRequest("O corpo da importação é grande demais.")
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("text"), str):
        raise BadRequest("Cole o texto da NFC-e no campo 'text'.")
    text = data["text"]
    if not text.strip() or len(text.encode("utf-8", errors="replace")) > MAX_TEXT_BYTES:
        raise BadRequest("O texto da NFC-e está vazio ou é grande demais.")
    if "\x00" in text or any(0xD800 <= ord(char) <= 0xDFFF for char in text):
        raise BadRequest("O texto da NFC-e contém caracteres inválidos.")
    if any(len(line) > 2000 for line in text.splitlines()):
        raise BadRequest("O texto da NFC-e contém uma linha longa demais.")
    try:
        note = parse_nfce_texto(text)
        failures = [field for field, valid in note["validacao"].items() if valid is not True]
        if failures:
            raise BadRequest("A nota falhou nas validações fiscais.", details=failures)
        if len(note["produtos"]) > 400:
            raise BadRequest("A nota ultrapassa o limite de 400 linhas.")
        issued_at = datetime.fromisoformat(note["data_emissao"])
        if issued_at.strftime("%y%m") != note["chave_acesso"][2:6]:
            raise BadRequest("O mês de emissão diverge da chave de acesso.")
        header = {
            "access_key": note["chave_acesso"],
            "store_cnpj": note["cnpj"],
            "store_name": note["estabelecimento"],
            "uf_code": note["codigo_uf"],
            "model": note["modelo_documento"],
            "series": note["serie"],
            "number": note["numero"],
            "protocol": note["protocolo_autorizacao"],
            "issued_at": issued_at.astimezone(timezone.utc),
            "gross": _decimal(note["valor_bruto"]),
            "discount": _decimal(note["descontos"]),
            "net": _decimal(note["valor_liquido"]),
            "change": _decimal(note["troco"]),
            "taxes": _decimal(note["tributos_totais"]),
        }
        items = [
            {
                "line_number": item["sequencia"],
                "description": item["descricao"],
                "product_code": item["codigo"],
                "unit": item["unidade"],
                "quantity": _decimal(item["quantidade"], 18, 8),
                "unit_price": _decimal(item["valor_unitario"], 18, 8),
                "total": _decimal(item["valor_total"]),
                "discount": _decimal(item["desconto"]),
            }
            for item in note["produtos"]
        ]
        payments = [
            {
                "payment_number": index,
                "code": payment["codigo"],
                "description": payment["descricao"],
                "amount": _decimal(payment["valor"]),
            }
            for index, payment in enumerate(note["pagamentos"], 1)
        ]
        if any(len(item["product_code"]) > 40 or len(item["unit"]) > 20 for item in items):
            raise BadRequest("Uma linha tem código de produto ou unidade acima do limite.")
        if any(len(payment["code"]) > 20 for payment in payments):
            raise BadRequest("Um código de pagamento está acima do limite.")
    except (ValueError, InvalidOperation, OverflowError) as exc:
        raise BadRequest(f"Não foi possível interpretar a NFC-e. {exc}") from exc
    digest = hashlib.sha256(
        json.dumps([header, items, payments], default=str, sort_keys=True).encode("utf-8")
    ).hexdigest()
    header.update(source=note["origem_importacao"], parser_version=note["versao_schema"])
    return data, header, items, payments, digest


def _summary(row):
    return {
        "id": row.id,
        "access_key": row.access_key,
        "store_name": row.store_name,
        "store_cnpj": row.store_cnpj,
        "issued_at": _date(row.issued_at),
        "number": row.number,
        "net": str(row.net),
    }


def _date(value):
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _public(values):
    return {
        field: _date(value) if isinstance(value, datetime)
        else str(value) if isinstance(value, Decimal)
        else value
        for field, value in values.items()
    }


def _existing(household_id, access_key):
    return db.session.scalar(select(FiscalReceipt).filter_by(
        household_id=household_id, access_key=access_key
    ))


def _duplicate(existing, digest):
    if existing.content_hash != digest:
        raise Conflict("A chave já está cadastrada com dados fiscais diferentes.")
    return jsonify({"receipt": _summary(existing), "duplicate": True})


def _id(value):
    if not isinstance(value, str) or not value or len(value) > 36 or "\x00" in value:
        raise BadRequest("Identificador inválido na conciliação.")
    return value


def _cart_query(household_id, list_id):
    active_list = db.session.scalar(select(ShoppingList).filter_by(
        household_id=household_id, id=_id(list_id), deleted_at=None
    ))
    if active_list is None:
        raise NotFound("Lista não encontrada.")
    return select(ShoppingItem).filter_by(
        household_id=household_id, list_id=list_id, deleted_at=None, checked=True
    )


def _reconcile(data, household_id, receipt_id, store_cnpj, items):
    incoming = data.get("reconciliations", [])
    if not isinstance(incoming, list) or len(incoming) > len(items):
        raise BadRequest("Conciliações inválidas.")
    if not incoming:
        return

    lines = {item["line_number"]: item for item in items}
    requested = {}
    for choice in incoming:
        if not isinstance(choice, dict):
            raise BadRequest("Conciliação inválida.")
        line = choice.get("line_number")
        if type(line) is not int or line not in lines or line in requested:
            raise BadRequest("Linha da nota inválida ou repetida.")
        cart_id = choice.get("shopping_item_id")
        base_id = choice.get("base_list_item_id")
        learn = choice.get("learn", False)
        if (cart_id is None and base_id is None) or type(learn) is not bool:
            raise BadRequest("Escolha um item e informe se quer memorizar a associação.")
        requested[line] = (
            _id(cart_id) if cart_id is not None else None,
            _id(base_id) if base_id is not None else None,
            learn,
        )

    cart_ids = {cart_id for cart_id, _, _ in requested.values() if cart_id is not None}
    base_ids = {base_id for _, base_id, _ in requested.values() if base_id is not None}
    cart = {}
    base = {}
    if cart_ids:
        cart = {item.id: item for item in db.session.scalars(
            _cart_query(household_id, data.get("list_id")).where(ShoppingItem.id.in_(cart_ids))
        )}
    if base_ids:
        base = {item.id: item for item in db.session.scalars(
            select(BaseListItem).filter_by(household_id=household_id, deleted_at=None)
            .where(BaseListItem.id.in_(base_ids))
        )}
    if cart.keys() != cart_ids or base.keys() != base_ids:
        raise Conflict("Alguns itens já não estão disponíveis. Confira a nota novamente.", code="reconciliation_stale")

    learned = {}
    for line, (cart_id, base_id, learn) in requested.items():
        chosen = base[base_id] if base_id else cart[cart_id]
        db.session.add(FiscalReconciliation(
            receipt_id=receipt_id, household_id=household_id, line_number=line,
            shopping_item_id=cart_id, base_list_item_id=base_id, generic_name=chosen.name,
        ))
        if learn:
            item = lines[line]
            target = (base_id, chosen.name)
            identities = (
                ("description", normalize(item["description"]).text),
                ("code", item["product_code"]),
            )
            if any(key in learned and learned[key] != target for key in identities):
                raise Conflict("O mesmo produto foi marcado para aprender associações diferentes.", code="alias_conflict")
            if not all(key in learned for key in identities):
                learn_alias(
                    household_id, chosen.name, item["description"], store_cnpj=store_cnpj,
                    internal_code=item["product_code"], base_list_item_id=base_id,
                )
            learned.update(dict.fromkeys(identities, target))


@bp.post("/receipts/preview")
@login_required
def preview(household_id):
    require_membership(household_id)
    data, header, items, payments, digest = _parse_request()
    existing = _existing(household_id, header["access_key"])
    if existing is not None:
        return _duplicate(existing, digest)

    cart = []
    list_id = data.get("list_id")
    if list_id is not None:
        cart = db.session.scalars(_cart_query(household_id, list_id).order_by(
            ShoppingItem.name, ShoppingItem.id
        )).all()
    base = db.session.scalars(select(BaseListItem).filter_by(
        household_id=household_id, deleted_at=None
    ).order_by(BaseListItem.name, BaseListItem.id)).all()
    _, aliases = _load_aliases(household_id)
    names = list(dict.fromkeys(row.name for row in [*cart, *base]))
    results = []
    for item in items:
        result = match(FiscalLine(
            description=item["description"], store_cnpj=header["store_cnpj"],
            internal_code=item["product_code"],
        ), aliases, names)
        results.append({
            **_public(item),
            "generic_name": result.generic_name,
            "confidence": result.confidence,
            "reason": result.reason,
            "suggestions": [suggestion.generic_name for suggestion in result.suggestions],
        })
    return jsonify({
        "receipt": _public(header),
        "items": results,
        "payments": [_public(payment) for payment in payments],
        "cart": [{"id": row.id, "name": row.name} for row in cart],
        "base_items": [{"id": row.id, "name": row.name} for row in base],
        "duplicate": False,
    })


@bp.post("/receipts")
@login_required
def create(household_id):
    require_membership(household_id)
    data, header, items, payments, digest = _parse_request()
    lock_household(household_id)
    existing = _existing(household_id, header["access_key"])
    if existing is not None:
        return _duplicate(existing, digest)
    receipt = FiscalReceipt(
        id=new_id(), household_id=household_id, imported_by=current_user().id,
        content_hash=digest, **header,
    )
    try:
        db.session.add(receipt)
        db.session.flush()
        db.session.add_all(FiscalReceiptItem(receipt_id=receipt.id, **item) for item in items)
        db.session.add_all(
            FiscalReceiptPayment(receipt_id=receipt.id, **payment) for payment in payments
        )
        db.session.flush()
        _reconcile(data, household_id, receipt.id, header["store_cnpj"], items)
        db.session.commit()
    except ApiError:
        db.session.rollback()
        raise
    except IntegrityError:
        db.session.rollback()
        existing = _existing(household_id, header["access_key"])
        if existing is None:
            raise
        return _duplicate(existing, digest)
    return jsonify({"receipt": _summary(receipt), "duplicate": False}), 201


def _report_month(value):
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
        raise BadRequest("Informe o período no formato AAAA-MM.")
    year, month = map(int, value.split("-"))
    if not 1900 <= year <= 9998:
        raise BadRequest("Ano fora do intervalo suportado.")
    return year * 12 + month - 1


def _month_start(index):
    year, month = divmod(index, 12)
    return datetime(year, month + 1, 1, tzinfo=REPORT_ZONE)


def _money(value):
    return format(value, ".2f")


def _report_period(household_id):
    today = datetime.now(REPORT_ZONE)
    this_month = today.year * 12 + today.month - 1
    start = request.args.get("from")
    end = request.args.get("to")
    last = this_month if end is None else _report_month(end)
    first = last - 11 if start is None else _report_month(start)
    if last < first or last - first >= 36:
        raise BadRequest("Selecione um período de até 36 meses em ordem crescente.")

    bounds = (
        FiscalReceipt.household_id == household_id,
        FiscalReceipt.issued_at >= _month_start(first).astimezone(timezone.utc),
        FiscalReceipt.issued_at < _month_start(last + 1).astimezone(timezone.utc),
    )
    return [_month_start(index).strftime("%Y-%m") for index in range(first, last + 1)], bounds


def _local_month(issued_at):
    issued_at = issued_at if issued_at.tzinfo else issued_at.replace(tzinfo=timezone.utc)
    return issued_at.astimezone(REPORT_ZONE).strftime("%Y-%m")


@bp.get("/dashboard")
@login_required
def dashboard(household_id):
    require_membership(household_id)
    period, bounds = _report_period(household_id)
    months = dict.fromkeys(period, Decimal(0))
    stores = {}
    total = discounts = Decimal(0)
    count = 0
    receipts = db.session.execute(select(
        FiscalReceipt.issued_at, FiscalReceipt.store_cnpj, FiscalReceipt.store_name,
        FiscalReceipt.net, FiscalReceipt.discount,
    ).where(*bounds).order_by(FiscalReceipt.issued_at, FiscalReceipt.id))
    for issued_at, cnpj, name, net, discount in receipts:
        months[_local_month(issued_at)] += net
        stores[cnpj] = (name, stores.get(cnpj, (None, Decimal(0)))[1] + net)
        total += net
        discounts += discount
        count += 1

    # Produtos usam o valor da linha, abatendo apenas descontos discriminados.
    # O desconto global entra nos totais da nota e fica fora do ranking.
    line = FiscalReceiptItem
    link = FiscalReconciliation
    name = func.coalesce(BaseListItem.name, func.max(link.generic_name)).label("name")
    free_name = func.lower(link.generic_name)
    amount = func.sum(line.total - func.coalesce(line.discount, 0)).label("amount")
    reconciled = (
        select(name, amount)
        .select_from(FiscalReceipt)
        .join(line, line.receipt_id == FiscalReceipt.id)
        .join(link, and_(link.receipt_id == line.receipt_id, link.line_number == line.line_number))
        .outerjoin(BaseListItem, and_(
            BaseListItem.id == link.base_list_item_id, BaseListItem.household_id == link.household_id
        ))
        .where(*bounds)
        .group_by(link.base_list_item_id, BaseListItem.name,
                  case((link.base_list_item_id.is_(None), free_name)))
        .order_by(amount.desc(), name, link.base_list_item_id)
        .limit(20)
    )
    products = [{"name": name, "amount": _money(amount)}
                for name, amount in db.session.execute(reconciled)]
    unlinked = db.session.scalar(
        select(func.sum(line.total - func.coalesce(line.discount, 0)))
        .select_from(FiscalReceipt)
        .join(line, line.receipt_id == FiscalReceipt.id)
        .outerjoin(link, and_(link.receipt_id == line.receipt_id, link.line_number == line.line_number))
        .where(*bounds, link.receipt_id.is_(None))
    )
    ranked_stores = sorted(stores.items(), key=lambda entry: (-entry[1][1], entry[1][0], entry[0]))
    return jsonify({
        "from": next(iter(months)),
        "to": next(reversed(months)),
        "total": _money(total),
        "discounts": _money(discounts),
        "receipt_count": count,
        "average": _money(total / count if count else Decimal(0)),
        "months": [{"name": key, "amount": _money(value)} for key, value in months.items()],
        "stores": [{"cnpj": cnpj, "name": name, "amount": _money(value)}
                   for cnpj, (name, value) in ranked_stores],
        "products": products,
        "unlinked": _money(unlinked or Decimal(0)),
    })


@bp.get("/dashboard/prices")
@login_required
def price_history(household_id):
    require_membership(household_id)
    months, bounds = _report_period(household_id)
    selected = set(request.args.getlist("product"))
    if len(selected) > 8 or any(len(key) > 210 or "\x00" in key for key in selected):
        raise BadRequest("Escolha até oito produtos válidos.")

    link = FiscalReconciliation
    line = FiscalReceiptItem
    free_name = func.lower(link.generic_name)
    base_join = and_(BaseListItem.id == link.base_list_item_id, BaseListItem.household_id == link.household_id)
    catalog = {}
    matches = []
    choices = db.session.execute(
        select(link.base_list_item_id, link.generic_name, free_name, BaseListItem.name)
        .select_from(link).outerjoin(BaseListItem, base_join)
        .where(link.household_id == household_id).distinct()
        .order_by(link.generic_name)
    )
    for base_id, label, free_key, base_name in choices:
        key = "base:" + base_id if base_id else "name:" + free_key
        if key not in catalog:
            catalog[key] = base_name or label
            if key in selected:
                matches.append(link.base_list_item_id == base_id if base_id else
                               and_(link.base_list_item_id.is_(None), free_name == free_key))
    if selected.difference(catalog):
        raise BadRequest("Um produto selecionado não está no histórico da família.")

    totals = {}
    if matches:
        rows = db.session.execute(
            select(FiscalReceipt.issued_at, link.base_list_item_id, free_name,
                   line.unit, line.quantity, line.total, line.discount)
            .select_from(FiscalReceipt)
            .join(link, link.receipt_id == FiscalReceipt.id)
            .join(line, and_(line.receipt_id == link.receipt_id, line.line_number == link.line_number))
            .where(*bounds, or_(*matches), line.quantity > 0)
        )
        for issued_at, base_id, free_key, unit, quantity, total, discount in rows:
            key = "base:" + base_id if base_id else "name:" + free_key
            by_month = totals.setdefault((key, unit.strip().upper()), {})
            month = _local_month(issued_at)
            previous_cost, previous_quantity = by_month.get(month, (Decimal(0), Decimal(0)))
            by_month[month] = (previous_cost + total - (discount or 0), previous_quantity + quantity)

    def series_order(entry):
        key, unit = entry[0]
        return catalog[key].casefold(), unit, key

    series = []
    for (key, unit), values in sorted(totals.items(), key=series_order):
        points = [
            _money((values[month][0] / values[month][1]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            if month in values else None for month in months
        ]
        series.append({"product": key, "name": catalog[key], "unit": unit, "prices": points})
    return jsonify({
        "months": months,
        "products": [{"id": key, "name": label}
                     for key, label in sorted(catalog.items(), key=lambda item: (item[1].casefold(), item[0]))],
        "series": series,
    })


@bp.get("/receipts")
@login_required
def listing(household_id):
    require_membership(household_id)
    after = request.args.get("after")
    query = select(FiscalReceipt).filter_by(household_id=household_id)
    if after:
        if len(after) > 36 or "\x00" in after:
            raise BadRequest("Página do histórico inválida.")
        cursor = db.session.scalar(query.filter_by(id=after))
        if cursor is None:
            raise NotFound("Página do histórico não encontrada.")
        query = query.where(or_(
            FiscalReceipt.issued_at < cursor.issued_at,
            (FiscalReceipt.issued_at == cursor.issued_at) & (FiscalReceipt.id < cursor.id),
        ))
    rows = db.session.scalars(query.order_by(
        FiscalReceipt.issued_at.desc(), FiscalReceipt.id.desc()
    ).limit(PAGE_SIZE + 1)).all()
    return jsonify({
        "receipts": [_summary(row) for row in rows[:PAGE_SIZE]],
        "next": rows[PAGE_SIZE - 1].id if len(rows) > PAGE_SIZE else None,
    })


@bp.get("/receipts/<receipt_id>")
@login_required
def detail(household_id, receipt_id):
    require_membership(household_id)
    receipt = db.session.scalar(select(FiscalReceipt).filter_by(
        id=receipt_id, household_id=household_id
    ))
    if receipt is None:
        raise NotFound("Nota fiscal não encontrada.")
    items = db.session.scalars(select(FiscalReceiptItem).filter_by(
        receipt_id=receipt.id
    ).order_by(FiscalReceiptItem.line_number)).all()
    payments = db.session.scalars(select(FiscalReceiptPayment).filter_by(
        receipt_id=receipt.id
    ).order_by(FiscalReceiptPayment.payment_number)).all()
    reconciliations = {
        row.line_number: {
            "shopping_item_id": row.shopping_item_id,
            "base_list_item_id": row.base_list_item_id,
            "generic_name": row.generic_name,
        }
        for row in db.session.scalars(select(FiscalReconciliation).filter_by(
            receipt_id=receipt.id, household_id=household_id
        ))
    }
    header = {
        column.name: getattr(receipt, column.name)
        for column in FiscalReceipt.__table__.columns
        if column.name not in {"content_hash", "household_id", "imported_by"}
    }
    return jsonify({
        "receipt": _public(header),
        "items": [{**_public({
            column.name: getattr(row, column.name)
            for column in FiscalReceiptItem.__table__.columns if column.name != "receipt_id"
        }), "reconciliation": reconciliations.get(row.line_number)} for row in items],
        "payments": [_public({
            column.name: getattr(row, column.name)
            for column in FiscalReceiptPayment.__table__.columns if column.name != "receipt_id"
        }) for row in payments],
    })

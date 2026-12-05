"""Operações da Lista Base, executadas com o lock da família no sync."""

import re
import unicodedata

from .changes import next_change_seq
from .extensions import db
from .models import BaseListItem, utcnow

WHITESPACE = re.compile(r"[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+")
ACCENTS = re.compile(r"[\u0300-\u036f]+")


def clean_name(value):
    if not isinstance(value, str):
        return ""
    name = WHITESPACE.sub(" ", value).strip(" ")
    if len(name) > 200 or "\x00" in name or re.search(r"[\ud800-\udfff]", name):
        return ""
    return name


def name_key(name):
    text = WHITESPACE.sub(" ", name).strip(" ")
    return ACCENTS.sub("", unicodedata.normalize("NFD", text.lower()))


def apply_base_operation(op, household, entity_id):
    item = db.session.get(BaseListItem, entity_id)
    result = {"entity_id": entity_id}
    if item and item.household_id != household.id:
        return {**result, "status": "rejected", "reason": "produto de outra família"}

    kind = op["type"]
    if kind == "base.delete":
        if not item or item.deleted_at:
            return {**result, "status": "ignored"}
        item.deleted_at = utcnow()
        item.name_key = None
    else:
        if (item and item.deleted_at) or (not item and kind == "base.rename"):
            return {**result, "status": "ignored"}
        if item and kind == "base.add":
            return {**result, "status": "ignored"}

        fields = op.get("fields")
        name = clean_name(fields.get("name")) if isinstance(fields, dict) else ""
        key = name_key(name)
        if not key:
            return {**result, "status": "rejected", "reason": "nome de produto inválido"}

        duplicate = db.session.query(BaseListItem).filter_by(
            household_id=household.id, name_key=key
        ).first()
        if duplicate and duplicate.id != entity_id:
            return {**result, "status": "ignored", "reason": "produto já está na Lista Base"}

        if not item:
            item = BaseListItem(id=entity_id, household_id=household.id)
            db.session.add(item)
        item.name = name
        item.name_key = key

    item.change_seq = next_change_seq(household)
    return {**result, "status": "applied", "change_seq": item.change_seq}

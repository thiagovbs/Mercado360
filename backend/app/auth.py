"""Cadastro, login e dados da sessão."""

from __future__ import annotations

import re

from flask import Blueprint, current_app, jsonify, request

from .changes import lock_household, next_change_seq
from .errors import BadRequest, Conflict, Forbidden, NotFound, Unauthorized
from .extensions import db
from .models import Household, HouseholdMember, ShoppingList, User, new_id
from .security import (
    current_user,
    generate_invite_code,
    hash_password,
    issue_token,
    login_required,
    validate_password,
    verify_password,
)

bp = Blueprint("auth", __name__, url_prefix="/api/v1/auth")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _json() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Corpo da requisição deve ser um objeto JSON.")
    return data


def _normalize_email(raw) -> str:
    email = str(raw or "").strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 255:
        raise BadRequest("E-mail inválido.")
    return email


def _create_household(name: str, owner: User) -> Household:
    code = generate_invite_code()
    while db.session.query(Household).filter_by(invite_code=code).first() is not None:
        code = generate_invite_code()

    household = Household(id=new_id(), name=name[:120], invite_code=code, change_seq=0)
    db.session.add(household)
    db.session.add(
        HouseholdMember(id=new_id(), household_id=household.id, user_id=owner.id, role="owner")
    )

    # Toda família nasce com uma lista. Múltiplas listas são suportadas pelo
    # modelo, mas a experiência inicial não obriga ninguem a escolher uma.
    household.change_seq = 1
    db.session.add(
        ShoppingList(
            id=new_id(),
            household_id=household.id,
            name="Lista de compras",
            is_default=True,
            change_seq=1,
        )
    )
    return household


def _session_payload(user: User) -> dict:
    token, expires_at = issue_token(user)
    return {
        "token": token,
        "expires_at": expires_at,
        "user": user.public(),
        "households": _households_of(user),
    }


def _households_of(user: User) -> list[dict]:
    rows = (
        db.session.query(Household, HouseholdMember)
        .join(HouseholdMember, HouseholdMember.household_id == Household.id)
        .filter(HouseholdMember.user_id == user.id)
        .order_by(HouseholdMember.joined_at.asc())
        .all()
    )
    result = []
    for household, member in rows:
        lists = (
            db.session.query(ShoppingList)
            .filter(ShoppingList.household_id == household.id, ShoppingList.deleted_at.is_(None))
            .order_by(ShoppingList.is_default.desc(), ShoppingList.created_at.asc())
            .all()
        )
        data = household.public()
        data["role"] = member.role
        data["lists"] = [item.public() for item in lists]
        result.append(data)
    return result


@bp.post("/register")
def register():
    if not current_app.config["ALLOW_REGISTRATION"]:
        raise Forbidden("Cadastro fechado. Peça um código de convite a família.")

    data = _json()
    email = _normalize_email(data.get("email"))
    password = data.get("password")
    validate_password(password)

    display_name = str(data.get("display_name") or "").strip()[:80]
    if not display_name:
        raise BadRequest("Informe seu nome.")

    if db.session.query(User).filter_by(email=email).first() is not None:
        raise Conflict("Já existe uma conta com este e-mail.", code="email_taken")

    user = User(
        id=new_id(),
        email=email,
        password_hash=hash_password(password),
        display_name=display_name,
    )
    db.session.add(user)
    db.session.flush()

    invite_code = str(data.get("invite_code") or "").strip().upper()
    if invite_code:
        household = db.session.query(Household).filter_by(invite_code=invite_code).first()
        if household is None:
            raise NotFound("Código de convite não encontrado.")
        db.session.add(
            HouseholdMember(id=new_id(), household_id=household.id, user_id=user.id, role="member")
        )
    else:
        household_name = str(data.get("household_name") or "").strip() or f"Casa de {display_name}"
        _create_household(household_name, user)

    db.session.commit()
    return jsonify(_session_payload(user)), 201


@bp.post("/login")
def login():
    data = _json()
    email = str(data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    user = db.session.query(User).filter_by(email=email).first()
    # Mensagem única para e-mail inexistente e senha errada.
    if user is None or not verify_password(user.password_hash, password):
        raise Unauthorized("E-mail ou senha incorretos.")

    return jsonify(_session_payload(user))


@bp.get("/me")
@login_required
def me():
    user = current_user()
    return jsonify({"user": user.public(), "households": _households_of(user)})


@bp.post("/password")
@login_required
def change_password():
    data = _json()
    user = current_user()
    if not verify_password(user.password_hash, data.get("current_password") or ""):
        raise Unauthorized("Senha atual incorreta.")

    new_password = data.get("new_password")
    validate_password(new_password)

    user.password_hash = hash_password(new_password)
    # Derruba as sessões dos outros aparelhos.
    user.token_version += 1
    db.session.commit()

    token, expires_at = issue_token(user)
    return jsonify({"token": token, "expires_at": expires_at})


@bp.post("/join")
@login_required
def join_household():
    """Entra numa família existente usando o código de convite."""
    data = _json()
    code = str(data.get("invite_code") or "").strip().upper()
    if not code:
        raise BadRequest("Informe o código de convite.")

    household = db.session.query(Household).filter_by(invite_code=code).first()
    if household is None:
        raise NotFound("Código de convite não encontrado.")

    user = current_user()
    existing = db.session.query(HouseholdMember).filter_by(
        household_id=household.id, user_id=user.id
    ).first()
    if existing is None:
        db.session.add(
            HouseholdMember(id=new_id(), household_id=household.id, user_id=user.id, role="member")
        )
        db.session.commit()

    return jsonify({"households": _households_of(user)})


@bp.post("/households/<household_id>/invite")
@login_required
def rotate_invite(household_id: str):
    """Gera um código novo -- o anterior deixa de valer."""
    from .security import require_membership

    member = require_membership(household_id)
    if member.role != "owner":
        raise Forbidden("Apenas quem criou a família pode trocar o código.")

    household = lock_household(household_id)
    code = generate_invite_code()
    while db.session.query(Household).filter_by(invite_code=code).first() is not None:
        code = generate_invite_code()
    household.invite_code = code
    db.session.commit()
    return jsonify(household.public())


@bp.get("/households/<household_id>/members")
@login_required
def members(household_id: str):
    from .security import require_membership

    require_membership(household_id)
    rows = (
        db.session.query(User, HouseholdMember)
        .join(HouseholdMember, HouseholdMember.user_id == User.id)
        .filter(HouseholdMember.household_id == household_id)
        .order_by(HouseholdMember.joined_at.asc())
        .all()
    )
    return jsonify(
        {
            "members": [
                {**user.public(), "role": member.role} for user, member in rows
            ]
        }
    )


@bp.post("/households/<household_id>/lists")
@login_required
def create_list(household_id: str):
    from .security import require_membership

    require_membership(household_id)
    data = _json()
    name = str(data.get("name") or "").strip()[:120]
    if not name:
        raise BadRequest("Informe o nome da lista.")

    household = lock_household(household_id)
    seq = next_change_seq(household)
    shopping_list = ShoppingList(
        id=str(data.get("id") or new_id()),
        household_id=household_id,
        name=name,
        is_default=False,
        change_seq=seq,
    )
    db.session.add(shopping_list)
    db.session.commit()
    return jsonify(shopping_list.public()), 201

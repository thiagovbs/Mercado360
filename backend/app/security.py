"""Autenticação: hash de senha, emissao/validação de token e escopo por família."""

from __future__ import annotations

import functools
import secrets
import string
from datetime import datetime, timedelta, timezone

import jwt
from flask import current_app, g, request
from werkzeug.security import check_password_hash, generate_password_hash

from .errors import Forbidden, Unauthorized
from .extensions import db
from .models import HouseholdMember, User

# Alfabeto sem caracteres ambíguos (0/O, 1/I/l): o código e digitado a mao,
# muitas vezes num teclado de 4 polegadas.
INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="scrypt")


def verify_password(password_hash: str, password: str) -> bool:
    return check_password_hash(password_hash, password)


def generate_invite_code(length: int = 6) -> str:
    return "".join(secrets.choice(INVITE_ALPHABET) for _ in range(length))


def issue_token(user: User) -> tuple[str, str]:
    """Devolve (token, expiracao ISO)."""
    ttl_days = current_app.config["TOKEN_TTL_DAYS"]
    expires = datetime.now(timezone.utc) + timedelta(days=ttl_days)
    payload = {
        "sub": user.id,
        "tv": user.token_version,
        "exp": int(expires.timestamp()),
        "iat": int(datetime.now(timezone.utc).timestamp()),
    }
    token = jwt.encode(payload, current_app.config["SECRET_KEY"], algorithm="HS256")
    return token, expires.isoformat().replace("+00:00", "Z")


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, current_app.config["SECRET_KEY"], algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise Unauthorized("Sessão expirada. Entre novamente.", code="token_expired")
    except jwt.PyJWTError:
        raise Unauthorized("Credenciais inválidas.")


def current_user() -> User:
    user = getattr(g, "user", None)
    if user is None:
        raise Unauthorized("Autenticação necessária.")
    return user


def login_required(view):
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise Unauthorized("Autenticação necessária.")
        payload = decode_token(header[7:].strip())

        user = db.session.get(User, payload.get("sub"))
        if user is None:
            raise Unauthorized("Credenciais inválidas.")
        # Troca de senha inválida tokens antigos.
        if int(payload.get("tv", 0)) != user.token_version:
            raise Unauthorized("Sessão revogada. Entre novamente.", code="token_revoked")

        g.user = user
        return view(*args, **kwargs)

    return wrapper


def require_membership(household_id: str) -> HouseholdMember:
    """Garante que o usuário autenticado pertence a família informada.

    Toda leitura e escrita passa por aqui: e o único ponto de isolamento
    entre famílias.
    """
    member = db.session.query(HouseholdMember).filter_by(
        household_id=household_id, user_id=current_user().id
    ).first()
    if member is None:
        raise Forbidden("Você não tem acesso a esta família.")
    return member


def validate_password(password: str) -> None:
    from .errors import BadRequest

    if not isinstance(password, str) or len(password) < 8:
        raise BadRequest("A senha precisa ter pelo menos 8 caracteres.")
    if len(password) > 200:
        raise BadRequest("Senha longa demais.")
    if password.strip(string.whitespace) == "":
        raise BadRequest("Senha inválida.")

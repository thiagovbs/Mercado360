"""Modelo de dados do Mercado360 (fases 1 e 2).

Decisões deliberadas:

* IDs são UUID gerados pelo **cliente** e guardados como texto. Isso permite
  criar um item offline já com a identidade definitiva, sem precisar de um
  número do servidor, e torna o reenvio da mesma operação idempotente.
* Valores monetarios e quantidades usam ``Numeric``, nunca float.
* Exclusão e lógica (``deleted_at``); linhas nunca somem, senao um dispositivo
  offline não teria como descobrir que o item foi removido.
* ``change_seq`` e um contador monotonico **por família**, usado como cursor de
  sincronização. Cada escrita que precisa ser propagada consome um número novo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .extensions import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


class User(db.Model):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    # Incrementado ao trocar a senha: inválida todos os tokens já emitidos.
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    memberships: Mapped[list["HouseholdMember"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    def public(self) -> dict:
        return {
            "id": self.id,
            "email": self.email,
            "display_name": self.display_name,
        }


class Household(db.Model):
    """Grupo familiar. E a fronteira de isolamento de todos os dados."""

    __tablename__ = "households"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    invite_code: Mapped[str] = mapped_column(String(12), unique=True, nullable=False)
    # Cursor de sincronização: último número entregue a algum registro.
    change_seq: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    members: Mapped[list["HouseholdMember"]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "invite_code": self.invite_code}


class HouseholdMember(db.Model):
    __tablename__ = "household_members"
    __table_args__ = (UniqueConstraint("household_id", "user_id", name="uq_member"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    household_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="member")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    household: Mapped[Household] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


class ShoppingList(db.Model):
    __tablename__ = "shopping_lists"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    household_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    change_seq: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    def public(self) -> dict:
        return {
            "id": self.id,
            "household_id": self.household_id,
            "name": self.name,
            "is_default": self.is_default,
            "deleted": self.deleted_at is not None,
            "change_seq": self.change_seq,
        }


class ShoppingItem(db.Model):
    """Item de lista com nome livre -- sem catalogo de produtos.

    ``clocks`` guarda, por campo, o relógio lógico do dispositivo que escreveu
    aquele campo pela última vez. E o que permite o merge campo a campo descrito
    em ``app/merge.py``.
    """

    __tablename__ = "shopping_items"
    __table_args__ = (
        UniqueConstraint("household_id", "id", name="uq_shopping_item_household_id"),
        Index("ix_items_household_seq", "household_id", "change_seq"),
        Index("ix_items_list", "list_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    list_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("shopping_lists.id", ondelete="CASCADE"), nullable=False
    )
    # Desnormalizado para que toda consulta de sync filtre por família sem join.
    household_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    quantity: Mapped[object | None] = mapped_column(Numeric(12, 3))
    unit: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    checked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_by: Mapped[str | None] = mapped_column(String(36))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(36))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    clocks: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    change_seq: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_device: Mapped[str | None] = mapped_column(String(64))

    def public(self) -> dict:
        return {
            "id": self.id,
            "list_id": self.list_id,
            "name": self.name,
            "quantity": None if self.quantity is None else str(self.quantity),
            "unit": self.unit,
            "note": self.note,
            "checked": self.checked,
            "checked_by": self.checked_by,
            "created_by": self.created_by,
            "deleted": self.deleted_at is not None,
            "clocks": self.clocks or {},
            "change_seq": self.change_seq,
            "updated_at": _iso(self.updated_at),
        }


class BaseListItem(db.Model):
    """Catálogo permanente por família. A exclusão é propagada pelo cursor."""

    __tablename__ = "base_list_items"
    __table_args__ = (
        UniqueConstraint("household_id", "id", name="uq_base_item_household_id"),
        UniqueConstraint("household_id", "name_key", name="uq_base_list_name"),
        Index("ix_base_list_household_seq", "household_id", "change_seq"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    household_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("households.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # NULL libera o nome para um novo cadastro ao remover o produto.
    name_key: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    change_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)

    def public(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "deleted": self.deleted_at is not None,
            "change_seq": self.change_seq,
        }


class SyncOperation(db.Model):
    """Registro de idempotência: uma operação enviada pelo cliente.

    Reenviar a mesma ``op_id`` devolve o resultado guardado em vez de aplicar
    duas vezes -- que e o que permite ao cliente só limpar a fila local depois
    da confirmacao, sem risco de duplicar item.
    """

    __tablename__ = "sync_operations"
    __table_args__ = (
        Index("ix_ops_household_received", "household_id", "received_at"),
    )

    op_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    household_id: Mapped[str] = mapped_column(String(36), nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False)
    op_type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    client_ts: Mapped[str | None] = mapped_column(String(40))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    result: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class ItemAlias(db.Model):
    """Associação aprendida: uma descrição fiscal já confirmada como um genérico.

    É a memória da família. A primeira nota pergunta quase tudo; cada resposta
    vira uma linha aqui, e a nota seguinte pergunta menos. Não é catálogo de
    produto -- o documento é explícito em não exigir cadastro antes de comprar;
    é só o que esta família já disse sobre as compras desta família.

    ``original_desc`` guarda a descrição como veio na nota. A comparação usa a
    normalizada, mas jogar fora o texto original impediria recalcular tudo no
    dia em que as regras de normalização mudarem.

    As restrições de unicidade existem para que uma mesma evidência não aponte
    para dois genéricos. Em Postgres e SQLite, NULL é sempre distinto de NULL,
    então as linhas sem GTIN -- a maioria -- não brigam entre si.
    """

    __tablename__ = "item_aliases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "base_list_item_id"], ["base_list_items.household_id", "base_list_items.id"],
            name="fk_alias_base_item",
        ),
        UniqueConstraint("household_id", "normalized_desc", name="uq_alias_desc"),
        UniqueConstraint("household_id", "gtin", name="uq_alias_gtin"),
        UniqueConstraint(
            "household_id", "store_cnpj", "internal_code", name="uq_alias_store_code"
        ),
        Index("ix_alias_household", "household_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    household_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("households.id"), nullable=False
    )

    generic_name: Mapped[str] = mapped_column(String(200), nullable=False)
    base_list_item_id: Mapped[str | None] = mapped_column(String(36))
    normalized_desc: Mapped[str] = mapped_column(String(255), nullable=False)
    original_desc: Mapped[str] = mapped_column(Text, nullable=False, default="")

    gtin: Mapped[str | None] = mapped_column(String(14))
    store_cnpj: Mapped[str | None] = mapped_column(String(14))
    internal_code: Mapped[str | None] = mapped_column(String(40))

    # "confirmed" (a pessoa disse) ou "auto" (o motor decidiu sozinho com
    # evidência aprendida). Guardar a origem permite, depois, revisar só o que
    # a máquina escolheu.
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="confirmed")
    hits: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    def payload(self) -> dict:
        return {
            "id": self.id,
            "generic_name": self.generic_name,
            "base_list_item_id": self.base_list_item_id,
            "original_desc": self.original_desc,
            "normalized_desc": self.normalized_desc,
            "gtin": self.gtin,
            "store_cnpj": self.store_cnpj,
            "internal_code": self.internal_code,
            "source": self.source,
            "hits": self.hits,
            "updated_at": _iso(self.updated_at),
        }


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

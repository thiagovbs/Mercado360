"""Histórico fiscal compartilhado por família."""

from datetime import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from .extensions import db
from .models import new_id, utcnow


class FiscalReceipt(db.Model):
    __tablename__ = "fiscal_receipts"
    __table_args__ = (
        sa.UniqueConstraint("household_id", "id", name="uq_fiscal_receipt_household_id"),
        sa.UniqueConstraint("household_id", "access_key", name="uq_fiscal_receipt_key"),
        sa.Index("ix_fiscal_receipt_history", "household_id", "issued_at", "id"),
    )

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=new_id)
    household_id: Mapped[str] = mapped_column(sa.String(36), sa.ForeignKey("households.id"))
    imported_by: Mapped[str | None] = mapped_column(
        sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")
    )
    access_key: Mapped[str] = mapped_column(sa.String(44))
    store_cnpj: Mapped[str] = mapped_column(sa.String(14))
    store_name: Mapped[str] = mapped_column(sa.Text())
    uf_code: Mapped[str] = mapped_column(sa.String(2))
    model: Mapped[str] = mapped_column(sa.String(2))
    series: Mapped[int]
    number: Mapped[int]
    protocol: Mapped[str] = mapped_column(sa.String(15))
    issued_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    imported_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow)
    gross: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    discount: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    net: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    change: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2))
    taxes: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2))
    source: Mapped[str] = mapped_column(sa.String(40))
    parser_version: Mapped[str] = mapped_column(sa.String(16))
    content_hash: Mapped[str] = mapped_column(sa.String(64))


class FiscalReceiptItem(db.Model):
    __tablename__ = "fiscal_receipt_items"

    receipt_id: Mapped[str] = mapped_column(
        sa.String(36), sa.ForeignKey("fiscal_receipts.id", ondelete="CASCADE"), primary_key=True
    )
    line_number: Mapped[int] = mapped_column(primary_key=True)
    description: Mapped[str] = mapped_column(sa.Text())
    product_code: Mapped[str] = mapped_column(sa.String(40))
    gtin: Mapped[str | None] = mapped_column(sa.String(14))
    unit: Mapped[str] = mapped_column(sa.String(20))
    quantity: Mapped[Decimal] = mapped_column(sa.Numeric(18, 8))
    unit_price: Mapped[Decimal] = mapped_column(sa.Numeric(18, 8))
    total: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    discount: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2))


class FiscalReceiptPayment(db.Model):
    __tablename__ = "fiscal_receipt_payments"

    receipt_id: Mapped[str] = mapped_column(
        sa.String(36), sa.ForeignKey("fiscal_receipts.id", ondelete="CASCADE"), primary_key=True
    )
    payment_number: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(sa.String(20))
    description: Mapped[str] = mapped_column(sa.Text())
    amount: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))


class FiscalReconciliation(db.Model):
    __tablename__ = "fiscal_reconciliations"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["household_id", "receipt_id"], ["fiscal_receipts.household_id", "fiscal_receipts.id"],
            ondelete="CASCADE", name="fk_fiscal_reconciliation_receipt",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id", "line_number"],
            ["fiscal_receipt_items.receipt_id", "fiscal_receipt_items.line_number"],
            ondelete="CASCADE", name="fk_fiscal_reconciliation_line",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "shopping_item_id"], ["shopping_items.household_id", "shopping_items.id"],
            name="fk_fiscal_reconciliation_cart",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "base_list_item_id"], ["base_list_items.household_id", "base_list_items.id"],
            name="fk_fiscal_reconciliation_base",
        ),
        sa.CheckConstraint(
            "shopping_item_id IS NOT NULL OR base_list_item_id IS NOT NULL",
            name="ck_fiscal_reconciliation_target",
        ),
    )

    receipt_id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    line_number: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[str] = mapped_column(sa.String(36))
    shopping_item_id: Mapped[str | None] = mapped_column(sa.String(36))
    base_list_item_id: Mapped[str | None] = mapped_column(sa.String(36))
    generic_name: Mapped[str] = mapped_column(sa.String(200))

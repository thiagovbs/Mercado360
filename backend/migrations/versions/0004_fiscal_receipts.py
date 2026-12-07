"""Cria o histórico fiscal sem alterar as tabelas existentes.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07 16:30:14.043538
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('fiscal_receipts',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('household_id', sa.String(length=36), nullable=False),
        sa.Column('imported_by', sa.String(length=36), nullable=True),
        sa.Column('access_key', sa.String(length=44), nullable=False),
        sa.Column('store_cnpj', sa.String(length=14), nullable=False),
        sa.Column('store_name', sa.Text(), nullable=False),
        sa.Column('uf_code', sa.String(length=2), nullable=False),
        sa.Column('model', sa.String(length=2), nullable=False),
        sa.Column('series', sa.Integer(), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('protocol', sa.String(length=15), nullable=False),
        sa.Column('issued_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('imported_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('gross', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('discount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('net', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('change', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('taxes', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column('source', sa.String(length=40), nullable=False),
        sa.Column('parser_version', sa.String(length=16), nullable=False),
        sa.Column('content_hash', sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(['household_id'], ['households.id'], ),
        sa.ForeignKeyConstraint(['imported_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('household_id', 'access_key', name='uq_fiscal_receipt_key')
    )
    op.create_index(
        "ix_fiscal_receipt_history", "fiscal_receipts",
        ["household_id", "issued_at", "id"],
    )
    op.create_table('fiscal_receipt_items',
        sa.Column('receipt_id', sa.String(length=36), nullable=False),
        sa.Column('line_number', sa.Integer(), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('product_code', sa.String(length=40), nullable=False),
        sa.Column('gtin', sa.String(length=14), nullable=True),
        sa.Column('unit', sa.String(length=20), nullable=False),
        sa.Column('quantity', sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column('unit_price', sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column('total', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column('discount', sa.Numeric(precision=14, scale=2), nullable=True),
        sa.ForeignKeyConstraint(['receipt_id'], ['fiscal_receipts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('receipt_id', 'line_number')
    )
    op.create_table('fiscal_receipt_payments',
        sa.Column('receipt_id', sa.String(length=36), nullable=False),
        sa.Column('payment_number', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
        sa.ForeignKeyConstraint(['receipt_id'], ['fiscal_receipts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('receipt_id', 'payment_number')
    )


def downgrade() -> None:
    op.drop_table('fiscal_receipt_payments')
    op.drop_table('fiscal_receipt_items')
    op.drop_table('fiscal_receipts')

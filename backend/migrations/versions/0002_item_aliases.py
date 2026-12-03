"""Associações aprendidas entre descrição fiscal e item genérico.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03
"""

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "item_aliases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "household_id",
            sa.String(36),
            sa.ForeignKey("households.id"),
            nullable=False,
        ),
        sa.Column("generic_name", sa.String(200), nullable=False),
        sa.Column("normalized_desc", sa.String(255), nullable=False),
        sa.Column("original_desc", sa.Text(), nullable=False, server_default=""),
        sa.Column("gtin", sa.String(14), nullable=True),
        sa.Column("store_cnpj", sa.String(14), nullable=True),
        sa.Column("internal_code", sa.String(40), nullable=True),
        sa.Column("source", sa.String(16), nullable=False, server_default="confirmed"),
        sa.Column("hits", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        # Uma mesma evidência não pode apontar para dois genéricos dentro da
        # mesma família. NULL é distinto de NULL nos dois bancos usados aqui,
        # então as linhas sem GTIN -- a maioria -- não conflitam entre si.
        sa.UniqueConstraint("household_id", "normalized_desc", name="uq_alias_desc"),
        sa.UniqueConstraint("household_id", "gtin", name="uq_alias_gtin"),
        sa.UniqueConstraint(
            "household_id", "store_cnpj", "internal_code", name="uq_alias_store_code"
        ),
    )
    op.create_index("ix_alias_household", "item_aliases", ["household_id"])


def downgrade() -> None:
    op.drop_index("ix_alias_household", table_name="item_aliases")
    op.drop_table("item_aliases")

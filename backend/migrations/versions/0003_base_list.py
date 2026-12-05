"""Cria a Lista Base sem modificar os dados existentes."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "base_list_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "household_id", sa.String(36),
            sa.ForeignKey("households.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("name_key", sa.Text()),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("change_seq", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("household_id", "name_key", name="uq_base_list_name"),
    )
    op.create_index("ix_base_list_household_seq", "base_list_items", ["household_id", "change_seq"])


def downgrade() -> None:
    op.drop_table("base_list_items")

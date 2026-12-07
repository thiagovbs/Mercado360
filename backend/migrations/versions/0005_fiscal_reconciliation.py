"""Adiciona vínculos fiscais opcionais de carrinho e Lista Base."""

from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("base_list_items") as batch:
        batch.create_unique_constraint("uq_base_item_household_id", ["household_id", "id"])
    with op.batch_alter_table("shopping_items") as batch:
        batch.create_unique_constraint("uq_shopping_item_household_id", ["household_id", "id"])
    with op.batch_alter_table("fiscal_receipts") as batch:
        batch.create_unique_constraint("uq_fiscal_receipt_household_id", ["household_id", "id"])
    with op.batch_alter_table("item_aliases") as batch:
        batch.add_column(sa.Column("base_list_item_id", sa.String(36), nullable=True))
        batch.create_foreign_key(
            "fk_alias_base_item", "base_list_items",
            ["household_id", "base_list_item_id"], ["household_id", "id"],
        )
    op.create_table(
        "fiscal_reconciliations",
        sa.Column("receipt_id", sa.String(36), primary_key=True),
        sa.Column("line_number", sa.Integer, primary_key=True),
        sa.Column("household_id", sa.String(36), nullable=False),
        sa.Column("shopping_item_id", sa.String(36)),
        sa.Column("base_list_item_id", sa.String(36)),
        sa.Column("generic_name", sa.String(200), nullable=False),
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


def downgrade() -> None:
    op.drop_table("fiscal_reconciliations")
    with op.batch_alter_table("item_aliases") as batch:
        batch.drop_constraint("fk_alias_base_item", type_="foreignkey")
        batch.drop_column("base_list_item_id")
    with op.batch_alter_table("fiscal_receipts") as batch:
        batch.drop_constraint("uq_fiscal_receipt_household_id", type_="unique")
    with op.batch_alter_table("shopping_items") as batch:
        batch.drop_constraint("uq_shopping_item_household_id", type_="unique")
    with op.batch_alter_table("base_list_items") as batch:
        batch.drop_constraint("uq_base_item_household_id", type_="unique")

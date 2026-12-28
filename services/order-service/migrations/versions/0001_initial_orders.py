"""Initial order-service schema (orders table with idempotency key uniqueness).

Revision ID: 0001_initial_orders
Revises:
Create Date: 2026-12-28
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_orders"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "orders",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("buyer_id", sa.Uuid(), nullable=False),
        sa.Column("seller_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_amount_units", sa.Integer(), nullable=False),
        sa.Column("total_amount_nanos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False, unique=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column("tracking_number", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("escrow_locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        if_not_exists=True,
    )
    op.create_index("ix_orders_id", "orders", ["id"], if_not_exists=True)
    op.create_index("ix_orders_buyer_id", "orders", ["buyer_id"], if_not_exists=True)
    op.create_index("ix_orders_seller_id", "orders", ["seller_id"], if_not_exists=True)
    op.create_index("ix_orders_item_id", "orders", ["item_id"], if_not_exists=True)
    op.create_index("ix_orders_status", "orders", ["status"], if_not_exists=True)
    op.create_index("ix_orders_idempotency_key", "orders", ["idempotency_key"], unique=True, if_not_exists=True)


def downgrade() -> None:
    op.drop_table("orders")

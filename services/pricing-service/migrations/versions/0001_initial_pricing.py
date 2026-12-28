"""Initial pricing-service schema (market_curves and price_observations).

Revision ID: 0001_initial_pricing
Revises:
Create Date: 2026-12-28
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_pricing"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "market_curves",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("brand", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=60), nullable=False),
        sa.Column("condition_grade", sa.String(length=32), nullable=False),
        sa.Column("resale_retention_percentage", sa.Float(), nullable=False),
        sa.Column("sales_velocity_score", sa.Float(), nullable=False, server_default="10.0"),
        sa.Column("sample_size", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("brand", "category", "condition_grade", name="uq_market_curve_key"),
        if_not_exists=True,
    )
    op.create_index("ix_market_curves_brand", "market_curves", ["brand"], if_not_exists=True)
    op.create_index("ix_market_curves_category", "market_curves", ["category"], if_not_exists=True)
    op.create_index("ix_market_curves_condition_grade", "market_curves", ["condition_grade"], if_not_exists=True)

    op.create_table(
        "price_observations",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("item_id", sa.String(length=64), nullable=False),
        sa.Column("price_units", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_price_observations_item_id", "price_observations", ["item_id"], if_not_exists=True)
    op.create_index("ix_price_observations_observed_at", "price_observations", ["observed_at"], if_not_exists=True)


def downgrade() -> None:
    op.drop_table("price_observations")
    op.drop_table("market_curves")

"""Initial catalog-service schema (users, items with 512-dim pgvector embedding & HNSW index).

Revision ID: 0001_initial_catalog
Revises:
Create Date: 2026-12-28
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0001_initial_catalog"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind is not None and bind.dialect.name == "postgresql"

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_users_id", "users", ["id"], if_not_exists=True)
    op.create_index("ix_users_email", "users", ["email"], unique=True, if_not_exists=True)

    embedding_col = sa.Column("embedding", Vector(512), nullable=True) if is_pg else sa.Column("embedding", sa.JSON(), nullable=True)

    op.create_table(
        "items",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("seller_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("brand", sa.String(length=100), nullable=False),
        sa.Column("size", sa.String(length=50), nullable=False),
        sa.Column("color", sa.String(length=50), nullable=True),
        sa.Column("material", sa.String(length=100), nullable=True),
        sa.Column("condition_grade", sa.String(length=32), nullable=False),
        sa.Column("price_currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("price_units", sa.Integer(), nullable=False),
        sa.Column("price_nanos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("image_urls", sa.JSON(), nullable=True),
        embedding_col,
        sa.Column("reserved_by_order_id", sa.Uuid(), nullable=True),
        sa.Column("reserved_until_timestamp", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_items_id", "items", ["id"], if_not_exists=True)
    op.create_index("ix_items_seller_id", "items", ["seller_id"], if_not_exists=True)
    op.create_index("ix_items_category", "items", ["category"], if_not_exists=True)
    op.create_index("ix_items_brand", "items", ["brand"], if_not_exists=True)
    op.create_index("ix_items_condition_grade", "items", ["condition_grade"], if_not_exists=True)
    op.create_index("ix_items_status", "items", ["status"], if_not_exists=True)
    op.create_index("ix_items_reserved_by_order_id", "items", ["reserved_by_order_id"], if_not_exists=True)
    op.create_index("ix_items_created_at", "items", ["created_at"], if_not_exists=True)

    if is_pg:
        op.create_index(
            "ix_items_embedding_hnsw",
            "items",
            ["embedding"],
            if_not_exists=True,
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_pg = bind is not None and bind.dialect.name == "postgresql"
    if is_pg:
        op.drop_index("ix_items_embedding_hnsw", table_name="items")
    op.drop_table("items")
    op.drop_table("users")

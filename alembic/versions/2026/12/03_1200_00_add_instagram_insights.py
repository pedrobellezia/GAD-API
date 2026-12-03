"""add instagram insights

Métricas dos posts publicados (em instagram_medias) e da conta por dia.

Revision ID: 6d4f2b8a1e93
Revises: 3a8c6e1f9d52
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "6d4f2b8a1e93"
down_revision: str | Sequence[str] | None = "3a8c6e1f9d52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "instagram_medias",
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "instagram_medias",
        sa.Column("metrics_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "instagram_medias",
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "instagram_accounts",
        sa.Column("rate_limited_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "instagram_account_days",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("ig_user_id", sa.String(length=64), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ig_user_id", "day"),
    )
    op.create_index(
        op.f("ix_instagram_account_days_ig_user_id"),
        "instagram_account_days",
        ["ig_user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_instagram_account_days_ig_user_id"),
        table_name="instagram_account_days",
    )
    op.drop_table("instagram_account_days")
    op.drop_column("instagram_accounts", "rate_limited_until")
    op.drop_column("instagram_medias", "removed_at")
    op.drop_column("instagram_medias", "metrics_synced_at")
    op.drop_column("instagram_medias", "metrics")

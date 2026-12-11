"""add instagram meta callbacks

IDs da conta para os avisos da Meta e pedidos de exclusão de dados.

Revision ID: 8b1e5c7d2f40
Revises: 6d4f2b8a1e93
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "8b1e5c7d2f40"
down_revision: str | Sequence[str] | None = "6d4f2b8a1e93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            name,
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        )
        for name in ("created_at", "updated_at")
    ]


def upgrade() -> None:
    op.create_table(
        "instagram_identities",
        sa.Column("ig_scoped_id", sa.String(length=64), nullable=False),
        sa.Column("ig_user_id", sa.String(length=64), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("ig_scoped_id"),
    )
    op.create_index(
        op.f("ix_instagram_identities_ig_user_id"),
        "instagram_identities",
        ["ig_user_id"],
    )
    op.create_table(
        "instagram_deletion_requests",
        sa.Column("confirmation_code", sa.String(length=32), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("confirmation_code"),
    )


def downgrade() -> None:
    op.drop_table("instagram_deletion_requests")
    op.drop_index(
        op.f("ix_instagram_identities_ig_user_id"),
        table_name="instagram_identities",
    )
    op.drop_table("instagram_identities")

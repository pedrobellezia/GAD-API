"""add client premium

Plano premium do cliente, ligado pela agência. Libera conectar e publicar no
Instagram. Clientes que já têm o Instagram conectado viram premium.

Revision ID: 2e6a9c4d7f15
Revises: 7d1b4e9a2c58
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "2e6a9c4d7f15"
down_revision: str | Sequence[str] | None = "7d1b4e9a2c58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "clients",
        sa.Column(
            "is_premium", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.add_column(
        "clients",
        sa.Column("premium_changed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("""
        UPDATE clients
        SET is_premium = true, premium_changed_at = NOW()
        WHERE id IN (SELECT client_id FROM instagram_accounts);
    """)


def downgrade() -> None:
    op.drop_column("clients", "premium_changed_at")
    op.drop_column("clients", "is_premium")

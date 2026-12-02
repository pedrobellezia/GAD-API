"""add changes requested status

Status "Alteração solicitada": o cliente pede ajustes com um comentário, e o
redator corrige e reenvia para revisão.

Revision ID: 9b2d5f8e1c47
Revises: 4c7e2a9b5d31
"""

from collections.abc import Sequence

from alembic import op

revision: str = "9b2d5f8e1c47"
down_revision: str | Sequence[str] | None = "4c7e2a9b5d31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE poststatus ADD VALUE IF NOT EXISTS 'changes_requested'")


def downgrade() -> None:
    # Valores de enum não saem no PostgreSQL; esses posts voltam para revisão
    op.execute(
        "UPDATE posts SET status = 'review' WHERE status = 'changes_requested'"
    )

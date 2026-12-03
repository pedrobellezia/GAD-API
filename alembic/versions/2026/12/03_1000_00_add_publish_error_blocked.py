"""add blocked publish error

Novo motivo de falha: a Meta bloqueou a atividade da conta (erro 4/2207051).

Revision ID: 3a8c6e1f9d52
Revises: 9b2d5f8e1c47
"""

from collections.abc import Sequence

from alembic import op

revision: str = "3a8c6e1f9d52"
down_revision: str | Sequence[str] | None = "9b2d5f8e1c47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE publisherror ADD VALUE IF NOT EXISTS 'blocked'")


def downgrade() -> None:
    # Valores de enum não saem no PostgreSQL; esses posts ficam com o motivo genérico
    op.execute(
        "UPDATE posts SET publish_error = 'rate_limit' WHERE publish_error = 'blocked'"
    )

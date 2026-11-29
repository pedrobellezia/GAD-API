"""add instagram accounts

Conta profissional do Instagram conectada pelo cliente (login do Instagram).
O token de acesso fica cifrado; uma conta por cliente e um cliente por conta.

Revision ID: 9a3f6c2e8d41
Revises: 4b7d1e9c2a60
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9a3f6c2e8d41"
down_revision: str | Sequence[str] | None = "4b7d1e9c2a60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "instagram_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("ig_user_id", sa.String(length=64), nullable=False),
        sa.Column("username", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("account_type", sa.String(length=32), nullable=True),
        sa.Column("profile_picture_url", sa.Text(), nullable=True),
        sa.Column("followers_count", sa.Integer(), nullable=True),
        sa.Column("follows_count", sa.Integer(), nullable=True),
        sa.Column("media_count", sa.Integer(), nullable=True),
        sa.Column("access_token_encrypted", sa.Text(), nullable=False),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("token_refreshed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("token_invalid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("profile_synced_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id"),
        sa.UniqueConstraint("ig_user_id"),
    )
    op.create_index(
        "ix_instagram_accounts_token_expires_at",
        "instagram_accounts",
        ["token_expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_instagram_accounts_token_expires_at", table_name="instagram_accounts"
    )
    op.drop_table("instagram_accounts")

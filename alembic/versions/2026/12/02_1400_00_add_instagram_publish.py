"""add instagram publish

Publicação no Instagram pelo GAD: status Agendado e Publicando, colunas de
andamento e de falha em posts e a tabela instagram_medias (post do GAD ->
mídia no Instagram). Falha não é status: o post volta para Aprovado com
publish_error preenchido.

Revision ID: 4c7e2a9b5d31
Revises: 8f3b1d6e9a27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "4c7e2a9b5d31"
down_revision: str | Sequence[str] | None = "8f3b1d6e9a27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

publish_error = postgresql.ENUM(
    "token",
    "not_connected",
    "media",
    "rate_limit",
    "uncertain",
    "unknown",
    name="publisherror",
    create_type=False,
)


def upgrade() -> None:
    # ADD VALUE pode rodar na transação (PostgreSQL 12+); os valores novos só não
    # podem ser usados nela, e esta migration não usa
    op.execute("ALTER TYPE poststatus ADD VALUE IF NOT EXISTS 'scheduled'")
    op.execute("ALTER TYPE poststatus ADD VALUE IF NOT EXISTS 'publishing'")
    publish_error.create(op.get_bind(), checkfirst=True)

    op.add_column(
        "posts", sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "posts",
        sa.Column(
            "publish_requested_by_id",
            sa.Uuid(),
            sa.ForeignKey(
                "users.id",
                ondelete="SET NULL",
                name="posts_publish_requested_by_id_fkey",
            ),
            nullable=True,
        ),
    )
    op.add_column("posts", sa.Column("publish_step", sa.String(32), nullable=True))
    op.add_column(
        "posts",
        sa.Column("publish_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "posts",
        sa.Column("publish_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "posts",
        sa.Column(
            "publish_attempts", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column("posts", sa.Column("ig_container_id", sa.String(64), nullable=True))
    op.add_column(
        "posts",
        sa.Column("ig_children_ids", postgresql.JSONB(), nullable=True),
    )
    op.add_column("posts", sa.Column("publish_error", publish_error, nullable=True))
    op.add_column(
        "posts",
        sa.Column("publish_failed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("posts", sa.Column("publish_warning", sa.String(64), nullable=True))

    op.create_table(
        "instagram_medias",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "post_id",
            sa.Uuid(),
            sa.ForeignKey("posts.id", ondelete="SET NULL"),
            nullable=True,
            unique=True,
        ),
        sa.Column("ig_user_id", sa.String(64), nullable=False),
        sa.Column(
            "instagram_account_id",
            sa.Uuid(),
            sa.ForeignKey("instagram_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("ig_media_id", sa.String(64), nullable=False, unique=True),
        sa.Column("product_type", sa.String(16), nullable=False),
        sa.Column("permalink", sa.Text(), nullable=True),
        sa.Column("ig_published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_instagram_medias_ig_user_id", "instagram_medias", ["ig_user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_instagram_medias_ig_user_id", table_name="instagram_medias")
    op.drop_table("instagram_medias")
    for column in (
        "publish_warning",
        "publish_failed_at",
        "publish_error",
        "ig_children_ids",
        "ig_container_id",
        "publish_attempts",
        "publish_checked_at",
        "publish_started_at",
        "publish_step",
        "publish_requested_by_id",
        "scheduled_for",
    ):
        op.drop_column("posts", column)
    publish_error.drop(op.get_bind(), checkfirst=True)
    # Valores de enum não saem no PostgreSQL; posts nesses status voltam a Aprovado
    op.execute(
        "UPDATE posts SET status = 'approved' "
        "WHERE status IN ('scheduled', 'publishing')"
    )

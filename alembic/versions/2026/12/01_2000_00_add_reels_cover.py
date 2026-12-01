"""add reels cover

Capa opcional do Reels: uma imagem da biblioteca da agência. Se a mídia for
excluída, o post fica sem capa.

Revision ID: 7d1b4e9a2c58
Revises: 5c8e2a7f1d93
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "7d1b4e9a2c58"
down_revision: str | Sequence[str] | None = "5c8e2a7f1d93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("posts", sa.Column("cover_media_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "posts_cover_media_id_fkey",
        "posts",
        "medias",
        ["cover_media_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("posts_cover_media_id_fkey", "posts", type_="foreignkey")
    op.drop_column("posts", "cover_media_id")

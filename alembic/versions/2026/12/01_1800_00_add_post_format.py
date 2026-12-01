"""add post format

Formato de publicação do post: Post (feed) ou Reels. Posts existentes com exatamente
um vídeo viram Reels, já que um vídeo sozinho só pode ser publicado como Reels.

Revision ID: 5c8e2a7f1d93
Revises: 9a3f6c2e8d41
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "5c8e2a7f1d93"
down_revision: str | Sequence[str] | None = "9a3f6c2e8d41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

post_format = postgresql.ENUM("feed", "reels", name="postformat", create_type=False)


def upgrade() -> None:
    post_format.create(op.get_bind(), checkfirst=True)
    op.add_column(
        "posts",
        sa.Column("format", post_format, nullable=False, server_default="feed"),
    )
    op.execute("""
        UPDATE posts p
        SET format = 'reels'
        WHERE p.id IN (
            SELECT pm.post_id
            FROM post_medias pm
            JOIN medias m ON m.id = pm.media_id
            GROUP BY pm.post_id
            HAVING COUNT(*) = 1 AND BOOL_AND(m.media_type = 'video')
        );
    """)


def downgrade() -> None:
    op.drop_column("posts", "format")
    post_format.drop(op.get_bind(), checkfirst=True)

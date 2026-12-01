"""add media probe

Medidas da mídia lidas no upload (dimensões, duração, fps, codecs), usadas para
saber em quais usos do Instagram ela serve. As mídias existentes são lidas pelo
scripts/backfill_media_probe.py.

Revision ID: 8f3b1d6e9a27
Revises: 2e6a9c4d7f15
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "8f3b1d6e9a27"
down_revision: str | Sequence[str] | None = "2e6a9c4d7f15"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (
    ("width", sa.Integer()),
    ("height", sa.Integer()),
    ("duration_ms", sa.Integer()),
    ("fps", sa.Float()),
    ("video_codec", sa.String(32)),
    ("audio_codec", sa.String(32)),
    ("audio_sample_rate", sa.Integer()),
    ("bitrate", sa.BigInteger()),
    ("probed_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for name, type_ in COLUMNS:
        op.add_column("medias", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(COLUMNS):
        op.drop_column("medias", name)

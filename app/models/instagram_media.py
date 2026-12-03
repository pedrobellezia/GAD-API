from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core import Base


class InstagramMedia(Base):
    """Mídia publicada no Instagram e o post do GAD que a originou.

    Ligada ao `ig_user_id` (estável): desconectar a conta não apaga o vínculo, e o
    histórico de métricas (plano de insights) fica aqui.
    """

    __tablename__ = "instagram_medias"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    post_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("posts.id", ondelete="SET NULL"), unique=True, nullable=True
    )
    ig_user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    instagram_account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instagram_accounts.id", ondelete="SET NULL"), nullable=True
    )
    ig_media_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    # FEED ou REELS: gravado por nós (a Meta só devolve no login do Facebook)
    product_type: Mapped[str] = mapped_column(String(16), nullable=False)
    permalink: Mapped[str | None] = mapped_column(Text, nullable=True)
    ig_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Últimos números lidos da Meta (alcance, visualizações, curtidas...)
    metrics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    metrics_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # A Meta disse que a mídia não existe mais (apagada no Instagram)
    removed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    post: Mapped[Post | None] = relationship(back_populates="instagram_media")

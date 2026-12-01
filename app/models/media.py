from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Integer, String, Uuid
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core import Base


class MediaType(StrEnum):
    video = "video"
    image = "image"


class Media(Base):
    __tablename__ = "medias"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    designer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("designers.id", ondelete="SET NULL"), nullable=True
    )

    agency_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("agencies.id", ondelete="SET NULL"), nullable=True
    )

    alias: Mapped[str] = mapped_column(String(255), nullable=False)

    filename: Mapped[str] = mapped_column(String(255), nullable=False)

    media_type: Mapped[MediaType] = mapped_column(
        SQLEnum(MediaType, name="mediatype"),
        nullable=False,
    )

    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)

    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

    # Medidas lidas no upload (app/services/media_probe.py); nulas até a leitura
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(32), nullable=True)
    audio_codec: Mapped[str | None] = mapped_column(String(32), nullable=True)
    audio_sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bitrate: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    probed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    post_medias: Mapped[list[PostMedia]] = relationship(
        "PostMedia", back_populates="media"
    )

    designer: Mapped[Designer] = relationship("Designer", back_populates="medias")
    agency: Mapped[Agency] = relationship("Agency", back_populates="medias")

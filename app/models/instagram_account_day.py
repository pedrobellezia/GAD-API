from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import Date, String, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core import Base


class InstagramAccountDay(Base):
    """Métricas de um dia da conta do Instagram. A Meta só guarda 90 dias; aqui o
    histórico fica. Ligado ao `ig_user_id`, para sobreviver a desconectar."""

    __tablename__ = "instagram_account_days"
    __table_args__ = (UniqueConstraint("ig_user_id", "day"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ig_user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, nullable=False)

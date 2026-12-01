from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Uuid, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core import Base


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    agency_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("agencies.id", ondelete="SET NULL"), nullable=True
    )
    # Plano premium, ligado pela agência: libera conectar e publicar no Instagram
    is_premium: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    premium_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    user: Mapped[User] = relationship(back_populates="client")
    agency: Mapped[Agency] = relationship(back_populates="clients")
    posts: Mapped[list[Post]] = relationship(back_populates="client")
    instagram_account: Mapped[InstagramAccount | None] = relationship(
        back_populates="client", uselist=False, passive_deletes=True
    )

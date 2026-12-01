from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core import Base


class PostStatus(StrEnum):
    draft = "draft"
    review = "review"
    approved = "approved"
    denied = "denied"
    published = "published"

    @property
    def label(self) -> str:
        """Nome do status em português, usado nas mensagens de auditoria."""
        return POST_STATUS_LABELS[self]


POST_STATUS_LABELS = {
    PostStatus.draft: "Rascunho",
    PostStatus.review: "Em revisão",
    PostStatus.approved: "Aprovado",
    PostStatus.denied: "Reprovado",
    PostStatus.published: "Publicado",
}


class PostFormat(StrEnum):
    """Formato de publicação no Instagram. Define quais mídias o post aceita."""

    feed = "feed"
    reels = "reels"

    @property
    def label(self) -> str:
        return POST_FORMAT_LABELS[self]


POST_FORMAT_LABELS = {
    PostFormat.feed: "Post",
    PostFormat.reels: "Reels",
}


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    agency_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("agencies.id", ondelete="SET NULL"), nullable=True
    )

    client_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("clients.id", ondelete="SET NULL"), nullable=True
    )

    writer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("writers.id", ondelete="SET NULL"), nullable=True
    )

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
    )

    __mapper_args__ = {"version_id_col": version}

    status: Mapped[PostStatus] = mapped_column(
        SQLEnum(PostStatus, name="poststatus"),
        default=PostStatus.draft,
        nullable=False,
    )

    format: Mapped[PostFormat] = mapped_column(
        SQLEnum(PostFormat, name="postformat"),
        default=PostFormat.feed,
        server_default=PostFormat.feed.value,
        nullable=False,
    )

    # Capa opcional do Reels: uma imagem da biblioteca da agência
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("medias.id", ondelete="SET NULL"), nullable=True
    )

    # Registro da publicação: gravado ao publicar e nunca mais alterado. Preserva quem
    # era o cliente e o redator mesmo depois de desvínculo ou exclusão das contas.
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_client_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    published_writer_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )

    agency: Mapped[Agency] = relationship(back_populates="posts")
    client: Mapped[Client] = relationship(back_populates="posts")
    writer: Mapped[Writer] = relationship(back_populates="posts")
    cover_media: Mapped[Media | None] = relationship("Media")

    medias: Mapped[list[PostMedia]] = relationship(
        "PostMedia",
        back_populates="post",
        cascade="all, delete-orphan",
        order_by="PostMedia.position",
    )
    comments: Mapped[list[Comment]] = relationship(
        back_populates="post",
        cascade="all, delete-orphan",
        order_by="Comment.created_at",
    )

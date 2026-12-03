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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core import Base


class PostStatus(StrEnum):
    draft = "draft"
    review = "review"
    approved = "approved"
    denied = "denied"
    # O cliente pediu ajustes (com comentário); o redator corrige e reenvia
    changes_requested = "changes_requested"
    # Aprovado e esperando a hora marcada para publicar no Instagram (travado)
    scheduled = "scheduled"
    # Sendo publicado no Instagram pelo worker (travado)
    publishing = "publishing"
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
    PostStatus.changes_requested: "Alteração solicitada",
    PostStatus.scheduled: "Agendado",
    PostStatus.publishing: "Publicando",
    PostStatus.published: "Publicado",
}


class PostFormat(StrEnum):
    """Formato de publicação no Instagram. Define quais mídias o post aceita."""

    feed = "feed"
    reels = "reels"

    @property
    def label(self) -> str:
        return POST_FORMAT_LABELS[self]


# Status em que o post não pode ser editado nem excluído
LOCKED_STATUSES = (PostStatus.scheduled, PostStatus.publishing)


class PublishError(StrEnum):
    """Por que a publicação no Instagram falhou. O texto mostrado é fixo (ver
    app/services/instagram_publish.py); o erro bruto da Meta vai só para o log."""

    token = "token"
    not_connected = "not_connected"
    media = "media"
    rate_limit = "rate_limit"
    # Bloqueio de atividade da Meta na conta (proteção contra spam, 4/2207051)
    blocked = "blocked"
    uncertain = "uncertain"
    unknown = "unknown"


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

    # Publicação no Instagram. Falha não é status: o post volta para Aprovado com
    # publish_error preenchido, e tudo isso é limpo ao publicar de novo ou editar.
    scheduled_for: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    publish_requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Passo do worker, para retomar depois de um restart sem publicar duas vezes
    publish_step: Mapped[str | None] = mapped_column(String(32), nullable=True)
    publish_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    publish_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    publish_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    ig_container_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ig_children_ids: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    publish_error: Mapped[PublishError | None] = mapped_column(
        SQLEnum(PublishError, name="publisherror"), nullable=True
    )
    publish_failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Publicado com ressalva (ex.: a Meta não anexou a legenda)
    publish_warning: Mapped[str | None] = mapped_column(String(64), nullable=True)

    agency: Mapped[Agency] = relationship(back_populates="posts")
    client: Mapped[Client] = relationship(back_populates="posts")
    writer: Mapped[Writer] = relationship(back_populates="posts")
    cover_media: Mapped[Media | None] = relationship("Media")
    instagram_media: Mapped[InstagramMedia | None] = relationship(
        back_populates="post", uselist=False
    )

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

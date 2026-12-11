from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.core import Base


class InstagramDeletionRequest(Base):
    """Pedido de exclusão de dados vindo da Meta. Só o código fica guardado, para
    a página de status responder."""

    __tablename__ = "instagram_deletion_requests"

    confirmation_code: Mapped[str] = mapped_column(String(32), primary_key=True)

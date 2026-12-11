from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.core import Base


class InstagramIdentity(Base):
    """Os dois IDs de uma conta do Instagram no app: o do escopo do app (`id` do
    /me) e o da conta profissional (`user_id`). Os avisos da Meta podem trazer o
    primeiro, e o histórico fica no segundo. Sobrevive a desconectar, para o
    pedido de exclusão achar o histórico depois."""

    __tablename__ = "instagram_identities"

    ig_scoped_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ig_user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

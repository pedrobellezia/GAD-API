from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import inspect as sa_inspect

from app.models import Agency, User
from app.schemas.user import UserCreate, UserRead, UserSummary
from app.utils.types import CNPJ, NormalizedEmail


class AgencyCreate(BaseModel):
    cnpj: CNPJ
    user: UserCreate
    kind: Literal["agency"]


class AgencyRead(BaseModel):
    id: UUID
    cnpj: CNPJ
    user: UserRead

    model_config = ConfigDict(from_attributes=True)


class AgencyPublicRead(BaseModel):
    """Agência vista por um membro: sem o e-mail da conta."""

    id: UUID
    cnpj: CNPJ
    user: UserSummary

    model_config = ConfigDict(from_attributes=True)


class AgencyMemberRead(BaseModel):
    """Membro (cliente, redator ou designer) listado pela agência: sem e-mail."""

    id: UUID
    user: UserSummary
    # Só para clientes: @ do Instagram conectado, para exibir nas listas
    instagram_username: str | None = None
    # Só para clientes: plano premium (libera o Instagram)
    is_premium: bool | None = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def _instagram(cls, data):
        # Lê a conta só se já estiver carregada (selectinload), para não disparar lazy load
        if hasattr(data, "user") and not isinstance(data, dict):
            account = None
            if "instagram_account" not in sa_inspect(data).unloaded:
                account = getattr(data, "instagram_account", None)
            return {
                "id": data.id,
                "user": data.user,
                "instagram_username": account.username if account else None,
                "is_premium": getattr(data, "is_premium", None),
            }
        return data


class ClientPremiumUpdate(BaseModel):
    is_premium: bool


class AgencyFilter(BaseModel):
    id: UUID | None = None
    user_email: NormalizedEmail | None = None
    user_name: str | None = None
    cnpj: str | None = None
    order_by: Literal["new", "old"] = "new"
    skip: Annotated[int, Field(ge=0)] = 0
    limit: Annotated[int, Field(ge=1)] = 100

    def apply_filters(self, query):
        if self.id:
            query = query.where(Agency.id == self.id)

        if self.cnpj:
            query = query.where(Agency.cnpj == self.cnpj)

        if self.user_email:
            query = query.where(User.email == self.user_email)

        if self.user_name:
            query = query.where(User.name.ilike(f"%{self.user_name}%"))

        if self.order_by == "old":
            query = query.order_by(Agency.created_at.asc())
        else:
            query = query.order_by(Agency.created_at.desc())

        query = query.offset(self.skip).limit(self.limit)
        return query

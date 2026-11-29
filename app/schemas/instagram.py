from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models import InstagramAccount


class InstagramAccountRead(BaseModel):
    """Perfil do Instagram conectado. Nunca inclui o token de acesso."""

    username: str
    name: str | None = None
    account_type: str | None = None
    profile_picture_url: str | None = None
    followers_count: int | None = None
    follows_count: int | None = None
    media_count: int | None = None
    profile_synced_at: datetime
    connected_at: datetime
    needs_reconnect: bool

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def _from_account(cls, data):
        if isinstance(data, InstagramAccount):
            from app.services.instagram import needs_reconnect

            return {
                "username": data.username,
                "name": data.name,
                "account_type": data.account_type,
                "profile_picture_url": data.profile_picture_url,
                "followers_count": data.followers_count,
                "follows_count": data.follows_count,
                "media_count": data.media_count,
                "profile_synced_at": data.profile_synced_at,
                "connected_at": data.created_at,
                "needs_reconnect": needs_reconnect(data),
            }
        return data


class InstagramConnectPayload(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    state: str = Field(min_length=1, max_length=2048)


class InstagramAuthorizeUrl(BaseModel):
    url: str

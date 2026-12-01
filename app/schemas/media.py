from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import inspect

from app.models import Media
from app.schemas.user import UserSummary
from app.utils.instagram_rules import MediaUse, compatible_uses
from app.utils.types import NonEmptyStr


class MediaDesignerUpdate(BaseModel):
    designer_id: UUID | None = None


class MediaUpdate(BaseModel):
    alias: NonEmptyStr


def _loaded(obj, attribute: str) -> bool:
    return attribute not in inspect(obj).unloaded


class MediaRead(BaseModel):
    id: UUID
    designer_id: UUID | None = None
    # Resumo público do designer (sem e-mail). Só é preenchido quando a consulta
    # carrega Media.designer.user; usuário desativado (oculto pela RLS) vira None.
    designer: UserSummary | None = None
    agency_id: UUID | None = None
    alias: str
    filename: str
    media_type: str
    mime_type: str
    size_bytes: int
    url: str | None = None
    # Miniatura WebP (imagens e vídeos) para listagens; o original fica em `url`
    thumbnail_url: str | None = None
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    # Usos do Instagram em que a mídia serve: feed, carousel, reels, cover
    compatible_uses: list[MediaUse] = []

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def _from_media(cls, data):
        if not isinstance(data, Media):
            return data
        designer = None
        # Nunca dispara lazy load (proibido na sessão async): só usa o que já veio
        if _loaded(data, "designer") and data.designer is not None:
            if _loaded(data.designer, "user"):
                designer = data.designer.user
        return {
            "id": data.id,
            "designer_id": data.designer_id,
            "designer": designer,
            "agency_id": data.agency_id,
            "alias": data.alias,
            "filename": data.filename,
            "media_type": getattr(data.media_type, "value", data.media_type),
            "mime_type": data.mime_type,
            "size_bytes": data.size_bytes,
            "width": data.width,
            "height": data.height,
            "duration_ms": data.duration_ms,
            "compatible_uses": compatible_uses(data),
        }

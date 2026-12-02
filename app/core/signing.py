"""URL pública e temporária de uma mídia, para a Meta baixar ao publicar.

A assinatura é HMAC-SHA256 de "<media_id>:<exp>" com MEDIA_SIGNING_KEY. Só ASCII
na URL (a Meta recusa caracteres fora disso).
"""

import hashlib
import hmac
import time
from uuid import UUID

from app.core.config import (
    MEDIA_SIGNED_URL_TTL_MINUTES,
    MEDIA_SIGNING_KEY,
    PUBLIC_API_URL,
)


def signing_configured() -> bool:
    return bool(MEDIA_SIGNING_KEY and PUBLIC_API_URL)


def _signature(media_id: UUID, exp: int) -> str:
    key = (MEDIA_SIGNING_KEY or "").encode()
    return hmac.new(key, f"{media_id}:{exp}".encode(), hashlib.sha256).hexdigest()


def signed_media_url(media_id: UUID, *, now: float | None = None) -> str:
    exp = int((now or time.time()) + MEDIA_SIGNED_URL_TTL_MINUTES * 60)
    sig = _signature(media_id, exp)
    return f"{PUBLIC_API_URL}/media/{media_id}/public?exp={exp}&sig={sig}"


def verify_media_signature(
    media_id: UUID, exp: int, sig: str, *, now: float | None = None
) -> bool:
    if not MEDIA_SIGNING_KEY or exp < (now or time.time()):
        return False
    return hmac.compare_digest(_signature(media_id, exp), sig)

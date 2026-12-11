"""Avisos que a Meta manda quando a pessoa remove o GAD do Instagram ou pede a
exclusão dos dados. Os dois chegam com `signed_request`, assinado com o app secret."""

import base64
import hashlib
import hmac
import json
import logging
import secrets
from urllib.parse import urlsplit

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import INSTAGRAM_APP_SECRET, INSTAGRAM_REDIRECT_URI
from app.exceptions import CustomAppError, CustomErrorType
from app.models import (
    InstagramAccount,
    InstagramAccountDay,
    InstagramDeletionRequest,
    InstagramIdentity,
    InstagramMedia,
    User,
)
from app.services.instagram import remove_account

logger = logging.getLogger(__name__)


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def parse_signed_request(signed_request: str, secret: str) -> dict | None:
    try:
        sig_b64, payload_b64 = signed_request.split(".", 1)
        sig = _b64decode(sig_b64)
        data = json.loads(_b64decode(payload_b64))
    except ValueError:
        return None
    expected = hmac.new(secret.encode(), payload_b64.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        return None
    if not isinstance(data, dict) or str(data.get("algorithm", "")).upper() != (
        "HMAC-SHA256"
    ):
        return None
    return data


def _user_id_from(signed_request: str) -> str:
    if not INSTAGRAM_APP_SECRET:
        raise CustomAppError(
            message="A integração com o Instagram não está configurada no servidor",
            error_type=CustomErrorType.internal_server_error,
        )
    data = parse_signed_request(signed_request, INSTAGRAM_APP_SECRET)
    user_id = str(data.get("user_id") or "") if data else ""
    if not user_id:
        raise CustomAppError(
            message="Requisição da Meta inválida",
            error_type=CustomErrorType.bad_request,
        )
    # Até confirmar com uma conta real qual dos dois IDs a Meta manda
    logger.info("Aviso da Meta para o Instagram %s", user_id)
    return user_id


async def _ig_user_ids(db: AsyncSession, user_id: str) -> set[str]:
    mapped = await db.scalars(
        select(InstagramIdentity.ig_user_id).where(
            InstagramIdentity.ig_scoped_id == user_id
        )
    )
    return {user_id, *mapped}


async def _remove_connected(
    db: AsyncSession, ig_user_ids: set[str], message: str
) -> None:
    account = await db.scalar(
        select(InstagramAccount).where(InstagramAccount.ig_user_id.in_(ig_user_ids))
    )
    if account is None:
        return
    owner = await db.scalar(
        select(User)
        .options(selectinload(User.client))
        .where(User.id == account.client_id)
    )
    await remove_account(
        db, account, actor=owner, message=message.format(name=owner.name)
    )


async def deauthorize(db: AsyncSession, signed_request: str) -> None:
    ig_user_ids = await _ig_user_ids(db, _user_id_from(signed_request))
    await _remove_connected(
        db, ig_user_ids, "{name} removeu o acesso do GAD pelo Instagram"
    )
    await db.commit()


def _status_url(code: str) -> str:
    parts = urlsplit(INSTAGRAM_REDIRECT_URI or "")
    return f"{parts.scheme}://{parts.netloc}/data-deletion?code={code}"


async def delete_data(db: AsyncSession, signed_request: str) -> dict:
    """Apaga tudo o que veio da Meta. Os posts continuam no GAD, sem o vínculo."""
    user_id = _user_id_from(signed_request)
    ig_user_ids = await _ig_user_ids(db, user_id)
    await _remove_connected(
        db, ig_user_ids, "{name} pediu a exclusão dos dados do Instagram"
    )
    await db.execute(
        delete(InstagramMedia).where(InstagramMedia.ig_user_id.in_(ig_user_ids))
    )
    await db.execute(
        delete(InstagramAccountDay).where(
            InstagramAccountDay.ig_user_id.in_(ig_user_ids)
        )
    )
    await db.execute(
        delete(InstagramIdentity).where(
            or_(
                InstagramIdentity.ig_scoped_id == user_id,
                InstagramIdentity.ig_user_id.in_(ig_user_ids),
            )
        )
    )
    code = secrets.token_hex(8)
    db.add(InstagramDeletionRequest(confirmation_code=code))
    await db.commit()
    return {"url": _status_url(code), "confirmation_code": code}


async def get_deletion_request(db: AsyncSession, code: str) -> InstagramDeletionRequest:
    request = await db.get(InstagramDeletionRequest, code)
    if request is None:
        raise CustomAppError(
            message="Pedido de exclusão não encontrado",
            error_type=CustomErrorType.not_found,
        )
    return request

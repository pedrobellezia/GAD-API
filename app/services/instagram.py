"""Conexão de contas do Instagram aos clientes: OAuth, perfil e renovação do token."""

import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    INSTAGRAM_APP_ID,
    INSTAGRAM_APP_SECRET,
    INSTAGRAM_PROFILE_TTL_MINUTES,
    INSTAGRAM_REDIRECT_URI,
    INSTAGRAM_SCOPES,
    INSTAGRAM_TOKEN_KEY,
    INSTAGRAM_TOKEN_MIN_AGE_HOURS,
    INSTAGRAM_TOKEN_REFRESH_BEFORE_DAYS,
)
from app.core.security import (
    create_instagram_state,
    decrypt_secret,
    encrypt_secret,
    verify_instagram_state,
)
from app.exceptions import CustomAppError, CustomErrorType
from app.models import (
    Client,
    InstagramAccount,
    InstagramIdentity,
    InstagramMedia,
    User,
    UserType,
)
from app.services import instagram_client as ig
from app.services.audit_log import record_audit

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://www.instagram.com/oauth/authorize"
# Chave do pg_try_advisory_lock da renovação em lote (evita rodar em dois workers)
REFRESH_LOCK_KEY = 7_340_211


def _now() -> datetime:
    return datetime.now(UTC)


def _ensure_configured() -> None:
    if not all(
        (
            INSTAGRAM_APP_ID,
            INSTAGRAM_APP_SECRET,
            INSTAGRAM_REDIRECT_URI,
            INSTAGRAM_TOKEN_KEY,
        )
    ):
        raise CustomAppError(
            message="A integração com o Instagram não está configurada no servidor",
            error_type=CustomErrorType.internal_server_error,
        )


PREMIUM_REQUIRED_MESSAGE = (
    "Conectar o Instagram está disponível no plano premium. Fale com a sua agência."
)


async def ensure_premium(db: AsyncSession, user: User) -> None:
    """Só cliente premium conecta o Instagram."""
    client = await db.get(Client, user.id)
    if client is None or not client.is_premium:
        raise CustomAppError(
            message=PREMIUM_REQUIRED_MESSAGE,
            error_type=CustomErrorType.forbidden,
        )


async def remove_account(
    db: AsyncSession, account: InstagramAccount, *, actor: User, message: str
) -> None:
    """Apaga a conta conectada e registra no histórico. Não faz commit."""
    username = account.username
    await db.delete(account)
    await record_audit(
        db,
        user=actor,
        action="instagram_disconnected",
        resource_type="instagram",
        resource_name=f"@{username}",
        message=message,
    )


def build_authorize_url(user: User) -> str:
    _ensure_configured()
    params = {
        "force_reauth": "true",
        "client_id": INSTAGRAM_APP_ID,
        "redirect_uri": INSTAGRAM_REDIRECT_URI,
        "response_type": "code",
        "scope": ",".join(INSTAGRAM_SCOPES),
        "state": create_instagram_state(user.id),
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def _apply_profile(account: InstagramAccount, profile: dict) -> None:
    account.username = profile.get("username") or account.username
    account.name = profile.get("name")
    account.account_type = profile.get("account_type")
    account.profile_picture_url = profile.get("profile_picture_url")
    account.followers_count = profile.get("followers_count")
    account.follows_count = profile.get("follows_count")
    account.media_count = profile.get("media_count")
    account.profile_synced_at = _now()


async def _remember_identity(db: AsyncSession, profile: dict) -> None:
    scoped_id, ig_user_id = profile.get("id"), profile.get("user_id")
    if not (scoped_id and ig_user_id):
        return
    await db.execute(
        insert(InstagramIdentity)
        .values(ig_scoped_id=str(scoped_id), ig_user_id=str(ig_user_id))
        .on_conflict_do_update(
            index_elements=[InstagramIdentity.ig_scoped_id],
            set_={"ig_user_id": str(ig_user_id)},
        )
    )


def _apply_token(account: InstagramAccount, token: ig.LongLivedToken) -> None:
    account.access_token_encrypted = encrypt_secret(token.access_token)
    account.token_expires_at = token.expires_at
    account.token_refreshed_at = _now()
    account.token_invalid_at = None


async def connect(
    db: AsyncSession, user: User, code: str, state: str
) -> InstagramAccount:
    _ensure_configured()
    await ensure_premium(db, user)
    if not verify_instagram_state(state, user.id):
        raise CustomAppError(
            message="A solicitação de conexão expirou ou é inválida. Tente conectar de novo.",
            error_type=CustomErrorType.bad_request,
        )

    # O Instagram acrescenta "#_" ao final do redirecionamento; não faz parte do código
    code = code.split("#", 1)[0].strip()
    try:
        short_token = await ig.exchange_code(code)
        token = await ig.exchange_long_lived(short_token)
        profile = await ig.fetch_profile(token.access_token)
    except ig.InstagramApiError as err:
        logger.warning(
            "Falha ao conectar Instagram: %s (code=%s)", err.message, err.code
        )
        raise CustomAppError(
            message="Não foi possível conectar ao Instagram. Tente de novo.",
            error_type=CustomErrorType.bad_request,
        ) from err

    ig_user_id = str(profile.get("user_id") or profile.get("id") or "")
    if not ig_user_id:
        raise CustomAppError(
            message="O Instagram não devolveu a identificação da conta",
            error_type=CustomErrorType.bad_request,
        )

    taken = await db.scalar(
        select(InstagramAccount).where(
            InstagramAccount.ig_user_id == ig_user_id,
            InstagramAccount.client_id != user.id,
        )
    )
    if taken:
        raise CustomAppError(
            message="Esta conta do Instagram já está conectada a outro cliente do GAD",
            error_type=CustomErrorType.conflict,
        )

    account = await db.scalar(
        select(InstagramAccount).where(InstagramAccount.client_id == user.id)
    )
    previous_username = None
    if account is None:
        account = InstagramAccount(client_id=user.id, ig_user_id=ig_user_id)
        db.add(account)
    elif account.ig_user_id != ig_user_id:
        # Trocou de conta: os posts antigos continuam ligados ao ig_user_id da conta
        # que publicou, nunca a este registro (que passa a ser da conta nova)
        previous_username = account.username
        await db.execute(
            update(InstagramMedia)
            .where(InstagramMedia.instagram_account_id == account.id)
            .values(instagram_account_id=None)
        )
        account.rate_limited_until = None
        account.token_invalid_at = None
    account.ig_user_id = ig_user_id
    _apply_token(account, token)
    _apply_profile(account, profile)
    await _remember_identity(db, profile)
    await db.flush()

    await record_audit(
        db,
        user=user,
        action="instagram_connected",
        resource_type="instagram",
        resource_id=account.id,
        resource_name=f"@{account.username}",
        message=(
            f"{user.name} trocou o Instagram de @{previous_username} para "
            f"@{account.username}"
            if previous_username
            else f"{user.name} conectou o Instagram @{account.username}"
        ),
    )
    await db.commit()
    await db.refresh(account)
    return account


async def disconnect(db: AsyncSession, user: User) -> None:
    account = await db.scalar(
        select(InstagramAccount).where(InstagramAccount.client_id == user.id)
    )
    if account is None:
        raise CustomAppError(
            message="Nenhuma conta do Instagram conectada",
            error_type=CustomErrorType.not_found,
        )
    await remove_account(
        db,
        account,
        actor=user,
        message=f"{user.name} desconectou o Instagram @{account.username}",
    )
    await db.commit()


def needs_reconnect(account: InstagramAccount) -> bool:
    return account.token_invalid_at is not None or account.token_expires_at <= _now()


async def _refresh_token_if_due(account: InstagramAccount) -> None:
    now = _now()
    old_enough = account.token_refreshed_at <= now - timedelta(
        hours=INSTAGRAM_TOKEN_MIN_AGE_HOURS
    )
    expiring = account.token_expires_at <= now + timedelta(
        days=INSTAGRAM_TOKEN_REFRESH_BEFORE_DAYS
    )
    if old_enough and expiring:
        token = await ig.refresh_token(decrypt_secret(account.access_token_encrypted))
        _apply_token(account, token)


async def sync_profile(
    db: AsyncSession, account: InstagramAccount, *, force: bool = False
) -> InstagramAccount:
    """Atualiza o perfil se estiver velho (ou se `force`). Renova o token quando for a hora."""
    if needs_reconnect(account):
        if force:
            raise CustomAppError(
                message="A conexão com o Instagram expirou. Conecte a conta de novo.",
                error_type=CustomErrorType.bad_request,
            )
        return account

    stale = account.profile_synced_at <= _now() - timedelta(
        minutes=INSTAGRAM_PROFILE_TTL_MINUTES
    )
    if not (force or stale):
        return account

    try:
        await _refresh_token_if_due(account)
        profile = await ig.fetch_profile(decrypt_secret(account.access_token_encrypted))
        _apply_profile(account, profile)
        await _remember_identity(db, profile)
    except ig.InstagramApiError as err:
        if err.is_invalid_token:
            account.token_invalid_at = _now()
            await db.commit()
            if force:
                raise CustomAppError(
                    message="A conexão com o Instagram expirou. Conecte a conta de novo.",
                    error_type=CustomErrorType.bad_request,
                ) from err
            return account
        logger.warning(
            "Falha ao atualizar Instagram @%s: %s", account.username, err.message
        )
        if force:
            raise CustomAppError(
                message="Não foi possível atualizar os dados do Instagram agora",
                error_type=CustomErrorType.internal_server_error,
            ) from err
        return account

    await db.commit()
    await db.refresh(account)
    return account


async def get_mine(db: AsyncSession, user: User, *, force: bool = False):
    account = await db.scalar(
        select(InstagramAccount).where(InstagramAccount.client_id == user.id)
    )
    if account is None:
        if force:
            raise CustomAppError(
                message="Nenhuma conta do Instagram conectada",
                error_type=CustomErrorType.not_found,
            )
        return None
    return await sync_profile(db, account, force=force)


async def _ensure_can_view(db: AsyncSession, viewer: User, client_id: UUID) -> None:
    client = await db.scalar(select(Client).where(Client.id == client_id))
    allowed = False
    if client is not None and client.agency_id is not None:
        if viewer.type == UserType.agency:
            allowed = client.agency_id == viewer.id
        elif viewer.type == UserType.writer and viewer.writer is not None:
            allowed = viewer.writer.agency_id == client.agency_id
    if viewer.type == UserType.client:
        allowed = viewer.id == client_id
    if not allowed:
        raise CustomAppError(
            message="Cliente não encontrado",
            error_type=CustomErrorType.not_found,
        )


async def get_for_client(db: AsyncSession, viewer: User, client_id: UUID):
    await _ensure_can_view(db, viewer, client_id)
    account = await db.scalar(
        select(InstagramAccount).where(InstagramAccount.client_id == client_id)
    )
    if account is None:
        return None
    return await sync_profile(db, account)


async def refresh_expiring_tokens(db: AsyncSession) -> int:
    """Renova os tokens que vencem logo. Usado pela tarefa periódica da API."""
    # Lock por transação: liberado sozinho no commit, mesmo com o pool de conexões
    locked = await db.scalar(
        text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": REFRESH_LOCK_KEY}
    )
    if not locked:
        await db.rollback()
        return 0

    now = _now()
    accounts = await db.scalars(
        select(InstagramAccount).where(
            InstagramAccount.token_invalid_at.is_(None),
            InstagramAccount.token_expires_at > now,
            InstagramAccount.token_expires_at
            <= now + timedelta(days=INSTAGRAM_TOKEN_REFRESH_BEFORE_DAYS),
            InstagramAccount.token_refreshed_at
            <= now - timedelta(hours=INSTAGRAM_TOKEN_MIN_AGE_HOURS),
        )
    )
    refreshed = 0
    for account in accounts.all():
        try:
            await _refresh_token_if_due(account)
            refreshed += 1
        except ig.InstagramApiError as err:
            if err.is_invalid_token:
                account.token_invalid_at = _now()
            logger.warning(
                "Falha ao renovar token do Instagram @%s: %s",
                account.username,
                err.message,
            )
    await db.commit()
    return refreshed

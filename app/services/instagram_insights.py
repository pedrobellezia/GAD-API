"""Métricas do Instagram: posts publicados pelo GAD e a conta do cliente.

A tela lê sempre do banco. A Meta só é chamada quando o número está velho, e
sempre com o token da conta que publicou (pelo `ig_user_id`), nunca com o da
conta atual do cliente: ele pode ter trocado de Instagram.
"""

import logging
from datetime import UTC, date, datetime, time, timedelta, timezone
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    INSTAGRAM_ACCOUNT_BACKFILL_DAYS,
    INSTAGRAM_ACCOUNT_REREAD_DAYS,
    INSTAGRAM_MEDIA_INSIGHTS_RECENT_DAYS,
    INSTAGRAM_MEDIA_INSIGHTS_TTL_MINUTES,
    INSTAGRAM_RATE_LIMIT_PAUSE_MINUTES,
)
from app.core.security import decrypt_secret
from app.exceptions import CustomAppError, CustomErrorType
from app.models import (
    InstagramAccount,
    InstagramAccountDay,
    InstagramMedia,
    Post,
    PostStatus,
    User,
)
from app.services import instagram_client as ig

logger = logging.getLogger(__name__)

INSIGHTS_LOCK_KEY = 7_340_213

FEED_METRICS = ["reach", "views", "likes", "comments", "saved", "shares"]
REELS_METRICS = [*FEED_METRICS, "ig_reels_avg_watch_time"]
ACCOUNT_METRICS = [
    "reach",
    "views",
    "accounts_engaged",
    "total_interactions",
    "likes",
    "comments",
    "shares",
    "saves",
]
# Somar dias não dá contas únicas: esses ficam fora dos totais do período
NON_ADDITIVE = {"reach", "accounts_engaged"}

BRAZIL_TZ = timezone(timedelta(hours=-3))


def _now() -> datetime:
    return datetime.now(UTC)


def _usable(account: InstagramAccount | None) -> bool:
    if account is None or account.token_invalid_at is not None:
        return False
    return not (account.rate_limited_until and account.rate_limited_until > _now())


async def _account_for(db: AsyncSession, ig_user_id: str) -> InstagramAccount | None:
    return await db.scalar(
        select(InstagramAccount).where(InstagramAccount.ig_user_id == ig_user_id)
    )


def _handle_meta_error(account: InstagramAccount, err: ig.InstagramApiError) -> None:
    if err.is_invalid_token:
        account.token_invalid_at = _now()
    elif err.is_rate_limited or err.is_action_blocked:
        account.rate_limited_until = _now() + timedelta(
            minutes=INSTAGRAM_RATE_LIMIT_PAUSE_MINUTES
        )
        logger.warning("Métricas pausadas para @%s: %s", account.username, err)


async def sync_media(
    db: AsyncSession, media: InstagramMedia, account: InstagramAccount
) -> None:
    """Lê os números atuais de um post. Sem conta utilizável, não faz nada."""
    if (
        media.removed_at
        or not _usable(account)
        or account.ig_user_id != media.ig_user_id
    ):
        return
    token = decrypt_secret(account.access_token_encrypted)
    metrics = REELS_METRICS if media.product_type == "REELS" else FEED_METRICS
    try:
        media.metrics = await ig.get_media_insights(token, media.ig_media_id, metrics)
        media.metrics_synced_at = _now()
    except ig.InstagramApiError as err:
        if err.is_not_found:
            # O token é desta mesma conta (conferido acima): o post foi apagado
            media.removed_at = _now()
            return
        _handle_meta_error(account, err)
        logger.warning("Falha ao ler métricas da mídia %s: %s", media.ig_media_id, err)


def _is_stale(media: InstagramMedia) -> bool:
    synced = media.metrics_synced_at
    return synced is None or _now() - synced > timedelta(
        minutes=INSTAGRAM_MEDIA_INSIGHTS_TTL_MINUTES
    )


def media_insights_read(
    media: InstagramMedia, account: InstagramAccount | None
) -> dict:
    return {
        "permalink": None if media.removed_at else media.permalink,
        "product_type": media.product_type,
        "published_at": media.ig_published_at,
        "metrics": media.metrics,
        "metrics_synced_at": media.metrics_synced_at,
        "removed_at": media.removed_at,
        # A conta que publicou não está mais conectada: números congelados
        "account_connected": account is not None and account.token_invalid_at is None,
    }


async def get_post_insights(db: AsyncSession, user: User, post_id: UUID) -> dict:
    from app.services.post import get_post_by_id

    post = await get_post_by_id(db, post_id, user=user)
    media = post.instagram_media
    if post.status != PostStatus.published or media is None:
        raise CustomAppError(
            message="Este post não foi publicado no Instagram pelo GAD",
            error_type=CustomErrorType.not_found,
        )
    account = await _account_for(db, media.ig_user_id)
    if _is_stale(media) and account is not None:
        await sync_media(db, media, account)
        await db.commit()
    return media_insights_read(media, account)


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=BRAZIL_TZ)
    return start, start + timedelta(days=1)


async def sync_account_days(db: AsyncSession, account: InstagramAccount) -> int:
    """Grava os dias que faltam da conta e relê os últimos (a Meta atrasa)."""
    if not _usable(account):
        return 0
    today = _now().astimezone(BRAZIL_TZ).date()
    saved = set(
        await db.scalars(
            select(InstagramAccountDay.day).where(
                InstagramAccountDay.ig_user_id == account.ig_user_id,
                InstagramAccountDay.day
                >= today - timedelta(days=INSTAGRAM_ACCOUNT_BACKFILL_DAYS),
            )
        )
    )
    days = [
        today - timedelta(days=n)
        for n in range(1, INSTAGRAM_ACCOUNT_BACKFILL_DAYS + 1)
        if n <= INSTAGRAM_ACCOUNT_REREAD_DAYS or today - timedelta(days=n) not in saved
    ]
    token = decrypt_secret(account.access_token_encrypted)
    count = 0
    for day in days:
        since, until = _day_bounds(day)
        try:
            values = await ig.get_account_insights(token, ACCOUNT_METRICS, since, until)
        except ig.InstagramApiError as err:
            _handle_meta_error(account, err)
            logger.warning(
                "Falha ao ler métricas da conta @%s: %s", account.username, err
            )
            break
        await db.execute(
            insert(InstagramAccountDay)
            .values(ig_user_id=account.ig_user_id, day=day, metrics=values)
            .on_conflict_do_update(
                index_elements=["ig_user_id", "day"],
                set_={"metrics": values, "updated_at": _now()},
            )
        )
        count += 1
    return count


async def run_insights_cycle(db: AsyncSession) -> int:
    """Tarefa periódica: dias da conta e posts recentes de cada conta conectada."""
    locked = await db.scalar(
        text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": INSIGHTS_LOCK_KEY}
    )
    if not locked:
        await db.rollback()
        return 0
    accounts = list(
        await db.scalars(
            select(InstagramAccount).where(InstagramAccount.token_invalid_at.is_(None))
        )
    )
    recent = _now() - timedelta(days=INSTAGRAM_MEDIA_INSIGHTS_RECENT_DAYS)
    synced = 0
    for account in accounts:
        synced += await sync_account_days(db, account)
        medias = await db.scalars(
            select(InstagramMedia).where(
                InstagramMedia.ig_user_id == account.ig_user_id,
                InstagramMedia.removed_at.is_(None),
                InstagramMedia.ig_published_at >= recent,
            )
        )
        for media in medias.all():
            await sync_media(db, media, account)
            synced += 1
    await db.commit()
    return synced


async def get_client_insights(
    db: AsyncSession, viewer: User, client_id: UUID, days: int
) -> dict:
    from app.services.instagram import _ensure_can_view

    await _ensure_can_view(db, viewer, client_id)
    account = await db.scalar(
        select(InstagramAccount).where(InstagramAccount.client_id == client_id)
    )
    today = _now().astimezone(BRAZIL_TZ).date()
    start = today - timedelta(days=days)

    series = []
    totals: dict[str, int] = {}
    if account is not None:
        rows = await db.scalars(
            select(InstagramAccountDay)
            .where(
                InstagramAccountDay.ig_user_id == account.ig_user_id,
                InstagramAccountDay.day >= start,
                InstagramAccountDay.day < today,
            )
            .order_by(InstagramAccountDay.day)
        )
        for row in rows.all():
            series.append({"day": row.day, "metrics": row.metrics})
            for name, value in row.metrics.items():
                if name not in NON_ADDITIVE:
                    totals[name] = totals.get(name, 0) + value

    # Posts do cliente publicados pelo GAD no período, de qualquer conta
    posts = []
    result = await db.execute(
        select(Post, InstagramMedia)
        .join(InstagramMedia, InstagramMedia.post_id == Post.id)
        .where(
            Post.client_id == client_id,
            InstagramMedia.ig_published_at
            >= datetime.combine(start, time.min, BRAZIL_TZ),
        )
        .order_by(InstagramMedia.ig_published_at.desc())
    )
    for post, media in result.all():
        posts.append(
            {
                "post_id": post.id,
                "title": post.title,
                **media_insights_read(
                    media,
                    account
                    if account and account.ig_user_id == media.ig_user_id
                    else None,
                ),
            }
        )

    return {
        "username": account.username if account else None,
        "followers_count": account.followers_count if account else None,
        "days": series,
        "totals": totals,
        "posts": posts,
    }

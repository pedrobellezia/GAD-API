"""Publicação dos posts aprovados no Instagram.

Um loop no lifespan da API (ver `app/app.py`) chama `run_publish_cycle` a cada
INSTAGRAM_PUBLISH_LOOP_SECONDS, ou na hora quando alguém pede para publicar. Cada
post avança um passo por ciclo, com a linha travada (FOR UPDATE SKIP LOCKED):

    início -> containers criados -> (carrossel: itens prontos -> carrossel criado)
    -> container pronto -> media_publish -> publicado

O passo fica em `posts.publish_step`, então um restart retoma de onde parou.
`media_publish` nunca é repetido às cegas: antes de publicar de novo, o status do
container diz se a publicação já aconteceu (PUBLISHED) ou não (FINISHED).

Falha não é status: o post volta para Aprovado com `publish_error`. A mensagem
mostrada sai de PUBLISH_ERROR_MESSAGES; o erro bruto da Meta vai só para o log.
"""

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import (
    INSTAGRAM_CAPTION_MAX_CHARS,
    INSTAGRAM_CAPTION_MAX_HASHTAGS,
    INSTAGRAM_CAPTION_MAX_MENTIONS,
    INSTAGRAM_CONTAINER_CHECK_SECONDS,
    INSTAGRAM_PUBLISH_MAX_ATTEMPTS,
    INSTAGRAM_PUBLISH_TIMEOUT_MINUTES,
)
from app.core.security import decrypt_secret
from app.core.signing import signed_media_url, signing_configured
from app.exceptions import CustomAppError
from app.models import (
    Client,
    InstagramAccount,
    InstagramMedia,
    Media,
    MediaType,
    Post,
    PostFormat,
    PostMedia,
    PostStatus,
    PublishError,
    User,
    Writer,
)
from app.services import instagram_client as ig
from app.services.audit_log import record_audit
from app.services.publish_file import prepare_publish_file

logger = logging.getLogger(__name__)

PUBLISH_ERROR_MESSAGES = {
    PublishError.token: (
        "A conexão com o Instagram do cliente expirou. Peça para ele reconectar."
    ),
    PublishError.not_connected: "O cliente não está com o Instagram conectado.",
    PublishError.media: (
        "O Instagram recusou uma das mídias. Confira o arquivo e tente de novo."
    ),
    PublishError.rate_limit: (
        "O Instagram limitou as publicações desta conta por agora. "
        "Tente de novo mais tarde."
    ),
    PublishError.blocked: (
        "O Instagram bloqueou temporariamente esta ação na conta do cliente. "
        "Tente de novo mais tarde."
    ),
    PublishError.uncertain: (
        "Não foi possível confirmar a publicação. "
        "Confira no Instagram antes de tentar de novo."
    ),
    PublishError.unknown: "Não foi possível publicar no Instagram. Tente de novo.",
}

# Passos gravados em posts.publish_step
STEP_ITEMS = "items"  # itens do carrossel criados, esperando ficarem prontos
STEP_CONTAINER = "container"  # container final criado, esperando ficar pronto
STEP_VERIFY = (
    "verify"  # media_publish com erro ou sem resposta: conferir antes de repetir
)

_HASHTAG = re.compile(r"(?<!\w)#\w+")
_MENTION = re.compile(r"(?<!\w)@[\w.]+")

_wake = asyncio.Event()


class PublishFailure(Exception):
    def __init__(self, error: PublishError, detail: str = ""):
        super().__init__(detail or error.value)
        self.error = error
        self.detail = detail


def wake_publisher() -> None:
    """Faz o loop rodar agora (ex.: "Publicar agora")."""
    _wake.set()


async def wait_for_work(timeout: float) -> None:
    try:
        await asyncio.wait_for(_wake.wait(), timeout)
    except TimeoutError:
        pass
    _wake.clear()


def caption_issue(content: str) -> str | None:
    """Motivo pelo qual a legenda não pode ir para o Instagram, ou None."""
    if len(content) > INSTAGRAM_CAPTION_MAX_CHARS:
        return (
            f"O texto do post passa de {INSTAGRAM_CAPTION_MAX_CHARS} caracteres, "
            "o limite da legenda no Instagram"
        )
    if len(_HASHTAG.findall(content)) > INSTAGRAM_CAPTION_MAX_HASHTAGS:
        return (
            f"O Instagram aceita no máximo {INSTAGRAM_CAPTION_MAX_HASHTAGS} "
            "hashtags por post"
        )
    if len(_MENTION.findall(content)) > INSTAGRAM_CAPTION_MAX_MENTIONS:
        return (
            f"O Instagram aceita no máximo {INSTAGRAM_CAPTION_MAX_MENTIONS} "
            "menções (@) por post"
        )
    return None


def classify_error(err: ig.InstagramApiError) -> PublishError:
    if err.is_invalid_token or err.is_permission:
        return PublishError.token
    if err.is_action_blocked:
        return PublishError.blocked
    if err.is_rate_limited:
        return PublishError.rate_limit
    if err.is_media_rejected:
        return PublishError.media
    return PublishError.unknown


def _now() -> datetime:
    return datetime.now(UTC)


def _post_query():
    return select(Post).options(
        selectinload(Post.medias).selectinload(PostMedia.media),
        selectinload(Post.cover_media),
        selectinload(Post.client).selectinload(Client.user),
        selectinload(Post.writer).selectinload(Writer.user),
    )


async def run_publish_cycle(session_factory: Callable[[], AsyncSession]) -> int:
    """Avança um passo de cada post pendente. Devolve quantos foram processados."""
    async with session_factory() as db:
        now = _now()
        ids = list(
            await db.scalars(
                select(Post.id)
                .where(
                    or_(
                        Post.status == PostStatus.publishing,
                        and_(
                            Post.status == PostStatus.scheduled,
                            Post.scheduled_for <= now,
                        ),
                    )
                )
                .order_by(Post.scheduled_for.asc().nulls_first())
                .limit(20)
            )
        )
    for post_id in ids:
        async with session_factory() as db:
            try:
                await process_post(db, post_id)
            except Exception:
                await db.rollback()
                logger.exception("Falha inesperada ao publicar o post %s", post_id)
    return len(ids)


async def process_post(db: AsyncSession, post_id) -> None:
    post = await db.scalar(
        _post_query()
        .where(
            Post.id == post_id,
            Post.status.in_((PostStatus.scheduled, PostStatus.publishing)),
        )
        .with_for_update(skip_locked=True, of=Post)
    )
    if post is None:
        return
    if post.status == PostStatus.scheduled:
        if post.scheduled_for and post.scheduled_for > _now():
            return
        _start(post)

    account = None
    try:
        account = await _get_account(db, post)
        await _advance(db, post, account)
    except PublishFailure as failure:
        logger.warning(
            "Publicação do post %s falhou (%s): %s",
            post.id,
            failure.error.value,
            failure.detail,
        )
        await _fail(db, post, failure.error)
    except ig.InstagramApiError as err:
        logger.warning(
            "Erro da Meta ao publicar o post %s: %s (code=%s, subcode=%s)",
            post.id,
            err.message,
            err.code,
            err.subcode,
        )
        if err.is_invalid_token and account is not None:
            account.token_invalid_at = _now()
        if err.is_retryable and post.publish_attempts < INSTAGRAM_PUBLISH_MAX_ATTEMPTS:
            post.publish_attempts += 1
        else:
            await _fail(db, post, classify_error(err))
    await db.commit()


def _start(post: Post) -> None:
    post.status = PostStatus.publishing
    post.publish_step = None
    post.publish_started_at = _now()
    post.publish_checked_at = None
    post.publish_attempts = 0
    post.ig_container_id = None
    post.ig_children_ids = None


async def _get_account(db: AsyncSession, post: Post) -> InstagramAccount:
    if post.client is None or not post.client.is_premium:
        raise PublishFailure(PublishError.not_connected, "cliente sem premium")
    account = await db.scalar(
        select(InstagramAccount).where(InstagramAccount.client_id == post.client_id)
    )
    if account is None:
        raise PublishFailure(PublishError.not_connected, "sem conta conectada")
    from app.services.instagram import needs_reconnect

    if needs_reconnect(account):
        raise PublishFailure(PublishError.token, "token vencido ou inválido")
    return account


def _timed_out(post: Post) -> bool:
    started = post.publish_started_at or _now()
    return _now() - started > timedelta(minutes=INSTAGRAM_PUBLISH_TIMEOUT_MINUTES)


def _should_wait(post: Post) -> bool:
    """Respeita o intervalo da Meta entre consultas de status."""
    checked = post.publish_checked_at
    return checked is not None and _now() - checked < timedelta(
        seconds=INSTAGRAM_CONTAINER_CHECK_SECONDS
    )


async def _advance(db: AsyncSession, post: Post, account: InstagramAccount) -> None:
    token = decrypt_secret(account.access_token_encrypted)
    if post.publish_step is None:
        await _create_containers(post, account, token)
        # Imagem costuma ficar pronta na hora: já confere uma vez
        post.publish_checked_at = None

    if _timed_out(post):
        raise PublishFailure(PublishError.unknown, "tempo esgotado")
    if _should_wait(post):
        return
    post.publish_checked_at = _now()

    if post.publish_step == STEP_ITEMS:
        statuses = [
            await ig.get_container_status(token, child)
            for child in post.ig_children_ids or []
        ]
        if any(s in ("ERROR", "EXPIRED") for s in statuses):
            raise PublishFailure(PublishError.media, f"itens: {statuses}")
        if not all(s == "FINISHED" for s in statuses):
            return
        post.ig_container_id = await ig.create_container(
            token,
            account.ig_user_id,
            {
                "media_type": "CAROUSEL",
                "children": ",".join(post.ig_children_ids or []),
                "caption": post.content,
            },
        )
        post.publish_step = STEP_CONTAINER
        return

    if post.publish_step == STEP_VERIFY:
        # Depois de um erro no media_publish, o status do container não é
        # confiável: em produção ele ficou ERROR com o post já no perfil.
        # Por isso o perfil é conferido antes de qualquer status.
        media_id = await _find_on_profile(post, token)
        if media_id:
            await _finish(db, post, account, token, media_id)
            return

    status = await ig.get_container_status(token, post.ig_container_id or "")
    if status in ("ERROR", "EXPIRED"):
        if post.publish_step == STEP_VERIFY:
            # Não está no perfil e o container morreu: não publicou
            raise PublishFailure(
                post.publish_error or PublishError.uncertain, f"container {status}"
            )
        raise PublishFailure(PublishError.media, f"container {status}")
    if status == "PUBLISHED":
        await _recover_published(db, post, account, token)
        return
    if status != "FINISHED":
        if post.publish_step == STEP_VERIFY and not status:
            raise PublishFailure(PublishError.uncertain, "status desconhecido")
        return
    if post.publish_step == STEP_VERIFY:
        if post.publish_attempts >= INSTAGRAM_PUBLISH_MAX_ATTEMPTS:
            raise PublishFailure(
                post.publish_error or PublishError.uncertain, "não publicou"
            )
    await _publish(db, post, account, token)


async def _create_containers(post: Post, account: InstagramAccount, token: str) -> None:
    if not signing_configured():
        raise PublishFailure(PublishError.unknown, "URL assinada não configurada")
    medias = [pm.media for pm in post.medias]
    if not medias:
        raise PublishFailure(PublishError.media, "post sem mídia")

    # Confere de novo as regras do Instagram (a mídia pode ter mudado de uso)
    from app.services.post import validate_post_format

    try:
        validate_post_format(post.format, medias, complete=True, cover=post.cover_media)
    except CustomAppError as err:
        raise PublishFailure(PublishError.media, err.message) from err
    if caption_issue(post.content):
        raise PublishFailure(PublishError.media, "legenda fora do limite")

    used, total = await ig.get_publishing_usage(token, account.ig_user_id)
    if used >= total:
        raise PublishFailure(PublishError.rate_limit, f"cota {used}/{total}")

    for media in medias + ([post.cover_media] if post.cover_media else []):
        await _prepare(media)

    user_id = account.ig_user_id
    if post.format == PostFormat.reels:
        params = {
            "media_type": "REELS",
            "video_url": signed_media_url(medias[0].id),
            "caption": post.content,
            "share_to_feed": "true",
        }
        if post.cover_media is not None:
            params["cover_url"] = signed_media_url(post.cover_media.id)
        post.ig_container_id = await ig.create_container(token, user_id, params)
        post.publish_step = STEP_CONTAINER
    elif len(medias) == 1:
        post.ig_container_id = await ig.create_container(
            token,
            user_id,
            {"image_url": signed_media_url(medias[0].id), "caption": post.content},
        )
        post.publish_step = STEP_CONTAINER
    else:
        children = []
        for media in medias:
            params = {"is_carousel_item": "true"}
            if media.media_type == MediaType.video:
                params |= {
                    "media_type": "VIDEO",
                    "video_url": signed_media_url(media.id),
                }
            else:
                params["image_url"] = signed_media_url(media.id)
            children.append(await ig.create_container(token, user_id, params))
        post.ig_children_ids = children
        post.publish_step = STEP_ITEMS


async def _prepare(media: Media) -> None:
    from app.services.media import get_media_path

    try:
        await asyncio.to_thread(
            prepare_publish_file, media, get_media_path(media.filename)
        )
    except Exception as err:
        logger.warning("Falha ao preparar a mídia %s", media.id, exc_info=True)
        raise PublishFailure(PublishError.media, f"preparo de {media.id}") from err


async def _publish(
    db: AsyncSession, post: Post, account: InstagramAccount, token: str
) -> None:
    try:
        result = await ig.publish_container(
            token, account.ig_user_id, post.ig_container_id or ""
        )
    except ig.InstagramApiError as err:
        if err.is_invalid_token or err.is_permission:
            raise
        # A Meta às vezes publica mesmo respondendo erro (visto com 4/2207051,
        # "a ação foi bloqueada"), e sem resposta não dá para saber. Em vez de
        # falhar ou repetir, confere no próximo ciclo; o erro fica guardado para
        # a mensagem, caso não tenha publicado.
        logger.warning(
            "media_publish do post %s respondeu erro: %s (code=%s, subcode=%s)",
            post.id,
            err.message,
            err.code,
            err.subcode,
        )
        post.publish_step = STEP_VERIFY
        post.publish_attempts += 1
        post.publish_error = (
            PublishError.uncertain if err.is_retryable else classify_error(err)
        )
        return
    media_id = str(result.get("id") or "")
    if not media_id:
        post.publish_step = STEP_VERIFY
        return
    warning = None
    if "CAPTION_NOT_ATTACHED" in str(result.get("config_issue", "")):
        warning = "caption_not_attached"
    await _finish(db, post, account, token, media_id, warning=warning)


async def _recover_published(
    db: AsyncSession, post: Post, account: InstagramAccount, token: str
) -> None:
    """O container já foi publicado (resposta perdida): acha a mídia no perfil."""
    media_id = await _find_on_profile(post, token)
    if media_id:
        await _finish(db, post, account, token, media_id)
        return
    raise PublishFailure(PublishError.uncertain, "publicado, mas não encontrado")


async def _find_on_profile(post: Post, token: str) -> str | None:
    """A mídia publicada por este post, pela legenda e pelo horário."""
    started = (post.publish_started_at or _now()) - timedelta(minutes=1)
    for item in await ig.list_recent_media(token):
        published = _parse_time(item.get("timestamp"))
        same_caption = (item.get("caption") or "").strip() == post.content.strip()
        same_type = item.get("media_type") in (None, _expected_media_type(post))
        if same_caption and same_type and published and published >= started:
            return str(item["id"])
    return None


def _expected_media_type(post: Post) -> str:
    """O media_type que a Meta devolve para a mídia publicada por este post."""
    if post.format == PostFormat.reels:
        return "VIDEO"
    return "CAROUSEL_ALBUM" if len(post.medias) > 1 else "IMAGE"


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        # A Meta usa "+0000"; fromisoformat aceita a partir do Python 3.11
        return datetime.fromisoformat(value)
    except ValueError:
        return None


async def _finish(
    db: AsyncSession,
    post: Post,
    account: InstagramAccount,
    token: str,
    media_id: str,
    *,
    warning: str | None = None,
) -> None:
    from app.services.post import freeze_publication

    permalink = None
    published_at = None
    try:
        info = await ig.get_media(token, media_id)
        permalink = info.get("permalink")
        published_at = _parse_time(info.get("timestamp"))
    except ig.InstagramApiError as err:
        logger.warning("Publicado, mas sem o link da mídia %s: %s", media_id, err)

    db.add(
        InstagramMedia(
            post_id=post.id,
            ig_user_id=account.ig_user_id,
            instagram_account_id=account.id,
            ig_media_id=media_id,
            product_type="REELS" if post.format == PostFormat.reels else "FEED",
            permalink=permalink,
            ig_published_at=published_at,
        )
    )
    post.status = PostStatus.published
    post.publish_warning = warning
    # Erro guardado numa tentativa anterior que, no fim, publicou
    post.publish_error = None
    post.publish_failed_at = None
    freeze_publication(post)
    _clear_progress(post)
    actor = await _audit_actor(db, post)
    if actor is not None:
        await record_audit(
            db,
            user=actor,
            action="instagram_published",
            resource_type="post",
            resource_id=post.id,
            resource_name=post.title,
            agency_id=post.agency_id,
            message=f"O post '{post.title}' foi publicado no Instagram @{account.username}.",
        )


def _clear_progress(post: Post) -> None:
    post.scheduled_for = None
    post.publish_step = None
    post.publish_checked_at = None
    post.publish_attempts = 0
    post.ig_container_id = None
    post.ig_children_ids = None


async def _fail(db: AsyncSession, post: Post, error: PublishError) -> None:
    post.status = PostStatus.approved
    post.publish_error = error
    post.publish_failed_at = _now()
    _clear_progress(post)
    actor = await _audit_actor(db, post)
    if actor is not None:
        await record_audit(
            db,
            user=actor,
            action="instagram_publish_failed",
            resource_type="post",
            resource_id=post.id,
            resource_name=post.title,
            agency_id=post.agency_id,
            message=(
                f"Falha ao publicar o post '{post.title}' no Instagram: "
                f"{PUBLISH_ERROR_MESSAGES[error]}"
            ),
        )


async def _audit_actor(db: AsyncSession, post: Post) -> User | None:
    """Quem pediu a publicação; se a conta sumiu, a agência do post."""
    for user_id in (post.publish_requested_by_id, post.agency_id):
        if user_id is not None:
            user = await db.get(User, user_id)
            if user is not None:
                return user
    return None

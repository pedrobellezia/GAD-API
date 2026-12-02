from datetime import UTC, datetime
from math import ceil

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, selectinload

from app.core import (
    INVITE_LINK_BLOCK_MINUTES,
    INVITE_LINK_MAX_ATTEMPTS,
    INVITE_LINK_WINDOW_MINUTES,
    pswd_hasher,
)
from app.models import (
    Agency,
    Client,
    Designer,
    InstagramAccount,
    InviteToken,
    Media,
    Post,
    PostStatus,
    User,
    UserType,
    Writer,
)
from app.schemas import AgencyCreate, AgencyFilter
from app.services.attempt_limit import (
    clear_attempts,
    get_blocked_until,
    record_failed_attempt,
)
from app.services.audit_log import record_audit
from app.services.instagram import remove_account
from app.services.invite_token import (
    invite_token_expiry_cutoff,
    normalize_invite_token,
)


async def get_agencies(db: AsyncSession, filters: AgencyFilter) -> list[Agency]:
    query = select(Agency).join(Agency.user).options(contains_eager(Agency.user))
    query = filters.apply_filters(query)

    result = await db.execute(query)
    return list(result.scalars().unique().all())


async def create_agency(db: AsyncSession, agency_data: AgencyCreate) -> None:
    new_user = User(**agency_data.user.model_dump(exclude={"pswd"}))
    new_user.pswd = pswd_hasher.hash(agency_data.user.pswd)
    new_user.type = UserType.agency
    db.add(new_user)
    await db.flush()
    new_agency = Agency(id=new_user.id, cnpj=agency_data.cnpj)
    db.add(new_agency)
    await db.flush()


async def get_agency_me(db: AsyncSession, user_id) -> Agency:
    agency = await db.scalar(
        select(Agency).options(selectinload(Agency.user)).where(Agency.id == user_id)
    )
    return agency


async def get_my_clients(db: AsyncSession, agency_id) -> list[Client]:
    if not agency_id:
        return []
    result = await db.execute(
        select(Client)
        .options(
            selectinload(Client.user),
            selectinload(Client.agency).selectinload(Agency.user),
            selectinload(Client.instagram_account),
        )
        .where(Client.agency_id == agency_id)
    )
    return list(result.scalars().all())


async def get_my_writers(db: AsyncSession, agency_id) -> list[Writer]:
    if not agency_id:
        return []
    result = await db.execute(
        select(Writer)
        .options(
            selectinload(Writer.user),
            selectinload(Writer.agency).selectinload(Agency.user),
        )
        .where(Writer.agency_id == agency_id)
    )
    return list(result.scalars().all())


async def get_my_designers(db: AsyncSession, agency_id) -> list[Designer]:
    if not agency_id:
        return []
    result = await db.execute(
        select(Designer)
        .options(
            selectinload(Designer.user),
            selectinload(Designer.agency).selectinload(Agency.user),
        )
        .where(Designer.agency_id == agency_id)
    )
    return list(result.scalars().all())


async def link_member_by_token(db: AsyncSession, member, token_str: str) -> None:
    if member.agency_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Usuário ja vinculado a uma agencia",
        )

    # Limite de erros por usuário: impede testar códigos em sequência
    attempt_key = f"invite_link:{member.id}"
    blocked_until = await get_blocked_until(db, attempt_key)
    if blocked_until:
        minutes = max(1, ceil((blocked_until - datetime.now(UTC)).total_seconds() / 60))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "Muitas tentativas com token inválido. "
                f"Tente novamente em {minutes} minuto{'s' if minutes > 1 else ''}."
            ),
        )

    token: InviteToken | None = await db.scalar(
        select(InviteToken)
        .where(InviteToken.token.in_(normalize_invite_token(token_str)))
        .where(InviteToken.created_at >= invite_token_expiry_cutoff())
        .with_for_update()
    )

    if not token:
        await record_failed_attempt(
            db,
            attempt_key,
            max_attempts=INVITE_LINK_MAX_ATTEMPTS,
            window_minutes=INVITE_LINK_WINDOW_MINUTES,
            block_minutes=INVITE_LINK_BLOCK_MINUTES,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Token de convite inválido ou expirado",
        )

    await clear_attempts(db, attempt_key, commit=False)

    member.agency_id = token.agency_id
    await record_audit(
        db,
        user=member.user,
        action="member_link",
        resource_type="user",
        resource_id=member.id,
        resource_name=member.user.name,
        agency_id=token.agency_id,
        message=f"{member.user.name} vinculou-se à agência.",
    )
    await db.delete(token)
    await db.commit()


async def unlink_member(
    db: AsyncSession,
    member: Client | Writer | Designer,
    *,
    actor: User,
    requesting_agency_id=None,
    commit: bool = True,
) -> None:
    is_self_unlink = requesting_agency_id is None

    if isinstance(member, Agency):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Não é possível desvincular uma agência",
        )

    if not member.agency_id:
        if is_self_unlink:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Usuário não possui agencia",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Usuario nao esta vinculado a nenhuma agencia",
        )

    if not is_self_unlink and member.agency_id != requesting_agency_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Usuario não esta vinculado a sua agencia",
        )

    agency_id = member.agency_id
    member_name = member.user.name

    if isinstance(member, Writer):
        posts = list(
            (
                await db.scalars(
                    select(Post).where(
                        Post.writer_id == member.id,
                        Post.agency_id == agency_id,
                    )
                )
            ).all()
        )
        for post in posts:
            post.writer_id = None
            await record_audit(
                db,
                user=actor,
                action="author_remove",
                resource_type="post",
                resource_id=post.id,
                resource_name=post.title,
                agency_id=agency_id,
                message=(
                    f"{actor.name} retirou a autoria do redator "
                    f"'{member_name}' do post '{post.title}'."
                ),
            )
    elif isinstance(member, Designer):
        medias = list(
            (
                await db.scalars(
                    select(Media).where(
                        Media.designer_id == member.id,
                        Media.agency_id == agency_id,
                    )
                )
            ).all()
        )
        for media in medias:
            media.designer_id = None
            await record_audit(
                db,
                user=actor,
                action="author_remove",
                resource_type="media",
                resource_id=media.id,
                resource_name=media.alias,
                agency_id=agency_id,
                message=(
                    f"{actor.name} retirou a autoria do designer "
                    f"'{member_name}' da mídia '{media.alias}'."
                ),
            )
    elif isinstance(member, Client):
        # Sem agência não há premium; o Instagram conectado cai junto
        if member.is_premium:
            await _apply_premium(db, member, False, actor=actor, agency_id=agency_id)
        posts = list(
            (
                await db.scalars(
                    select(Post).where(
                        Post.client_id == member.id,
                        Post.agency_id == agency_id,
                    )
                )
            ).all()
        )
        for post in posts:
            previous_status = post.status
            # Publicado é registro; um post no meio da publicação termina
            removed_client = post.status not in (
                PostStatus.published,
                PostStatus.publishing,
            )
            changed_status = previous_status in (
                PostStatus.review,
                PostStatus.approved,
                PostStatus.changes_requested,
                PostStatus.scheduled,
            )
            if removed_client:
                post.client_id = None
            if changed_status:
                post.status = PostStatus.draft
                post.scheduled_for = None
                post.publish_error = None
                post.publish_failed_at = None
            if removed_client:
                await record_audit(
                    db,
                    user=actor,
                    action="recipient_remove",
                    resource_type="post",
                    resource_id=post.id,
                    resource_name=post.title,
                    agency_id=agency_id,
                    message=(
                        f"{actor.name} retirou o cliente '{member_name}' "
                        f"do post '{post.title}'."
                    ),
                )
            if changed_status:
                await record_audit(
                    db,
                    user=actor,
                    action="status_change",
                    resource_type="post",
                    resource_id=post.id,
                    resource_name=post.title,
                    agency_id=agency_id,
                    message=(
                        f"{actor.name} alterou o status do post '{post.title}' "
                        f"de '{previous_status.label}' para '{post.status.label}'."
                    ),
                )

    member.agency_id = None
    await record_audit(
        db,
        user=actor,
        action="member_unlink",
        resource_type="user",
        resource_id=member.id,
        resource_name=member_name,
        agency_id=agency_id,
        message=(
            f"{member_name} saiu da agência."
            if actor.id == member.id
            else f"{actor.name} desvinculou '{member_name}' da agência."
        ),
    )
    if commit:
        await db.commit()


async def get_member_agency(db: AsyncSession, member) -> Agency:
    agency_id = member.agency_id

    if not agency_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuário nao possui agencia",
        )

    agency = await db.scalar(
        select(Agency).options(selectinload(Agency.user)).where(Agency.id == agency_id)
    )

    if not agency:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Não foi possível encontrar a agência do usuário",
        )

    return agency


async def _apply_premium(
    db: AsyncSession, client: Client, is_premium: bool, *, actor: User, agency_id
) -> None:
    """Liga ou desliga o premium. Ao desligar, o Instagram do cliente é desconectado.

    Espera `client.user` carregado. Não faz commit.
    """
    client.is_premium = is_premium
    client.premium_changed_at = datetime.now(UTC)
    client_name = client.user.name
    await record_audit(
        db,
        user=actor,
        action="premium_on" if is_premium else "premium_off",
        resource_type="user",
        resource_id=client.id,
        resource_name=client_name,
        agency_id=agency_id,
        message=(
            f"{actor.name} ativou o premium de '{client_name}'."
            if is_premium
            else f"{actor.name} desativou o premium de '{client_name}'."
        ),
    )
    if not is_premium:
        await _cancel_schedules(db, client, actor=actor, agency_id=agency_id)
    account = (
        None
        if is_premium
        else await db.scalar(
            select(InstagramAccount).where(InstagramAccount.client_id == client.id)
        )
    )
    if account is not None:
        await remove_account(
            db,
            account,
            actor=actor,
            message=(
                f"O Instagram @{account.username} de '{client_name}' foi desconectado "
                "porque o premium foi desativado."
            ),
        )


async def _cancel_schedules(
    db: AsyncSession, client: Client, *, actor: User, agency_id
) -> None:
    """Sem premium não há publicação: os agendados voltam para Aprovado."""
    posts = await db.scalars(
        select(Post).where(
            Post.client_id == client.id, Post.status == PostStatus.scheduled
        )
    )
    for post in posts.all():
        post.status = PostStatus.approved
        post.scheduled_for = None
        await record_audit(
            db,
            user=actor,
            action="instagram_schedule_cancel",
            resource_type="post",
            resource_id=post.id,
            resource_name=post.title,
            agency_id=agency_id,
            message=(
                f"O agendamento do post '{post.title}' foi cancelado porque o "
                f"premium de '{client.user.name}' foi desativado."
            ),
        )


async def set_client_premium(
    db: AsyncSession, agency_user: User, client_id, is_premium: bool
) -> Client:
    query = select(Client).options(
        selectinload(Client.user), selectinload(Client.instagram_account)
    )
    client = await db.scalar(query.where(Client.id == client_id))
    if not client or client.agency_id != agency_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Cliente não encontrado"
        )
    if client.is_premium != is_premium:
        await _apply_premium(
            db, client, is_premium, actor=agency_user, agency_id=agency_user.id
        )
        await db.commit()
    return await db.scalar(
        query.where(Client.id == client_id).execution_options(populate_existing=True)
    )

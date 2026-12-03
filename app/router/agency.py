from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_profile, get_current_user
from app.exceptions import CustomAppError, CustomErrorType
from app.models import Client, Designer, User, UserType, Writer
from app.schemas import (
    AgencyMemberRead,
    AgencyPublicRead,
    ClientPremiumUpdate,
    DetailsResponse,
    InviteTokenPayload,
)
from app.services import resolve_profile
from app.services.agency import (
    get_member_agency,
    get_my_clients,
    get_my_designers,
    get_my_writers,
    link_member_by_token,
    set_client_premium,
    unlink_member,
)
from app.services.user import get_profile

router = APIRouter()


@router.post(
    path="/link",
    status_code=status.HTTP_200_OK,
    response_model=DetailsResponse,
)
async def route_link_agency(
    payload: InviteTokenPayload,
    member: Writer | Client | Designer = Depends(
        get_current_profile(UserType.writer, UserType.client, UserType.designer)
    ),
    db: AsyncSession = Depends(get_db),
):
    await link_member_by_token(db=db, member=member, token_str=payload.token)
    return {"details": "Usuário vinculado a agencia com sucesso"}


@router.delete(
    path="/unlink",
    status_code=status.HTTP_200_OK,
    response_model=DetailsResponse,
)
async def route_unlink_agency_self(
    user: User = Depends(
        get_current_user(UserType.writer, UserType.client, UserType.designer)
    ),
    member: Writer | Client | Designer = Depends(
        get_current_profile(UserType.writer, UserType.client, UserType.designer)
    ),
    db: AsyncSession = Depends(get_db),
):
    await unlink_member(db=db, member=member, actor=user)
    return {"details": "Usuário desvinculado da agencia com sucesso"}


@router.get(
    path="/my",
    response_model=AgencyPublicRead,
    status_code=status.HTTP_200_OK,
)
async def route_get_my_agency(
    member: Writer | Client | Designer = Depends(
        get_current_profile(UserType.writer, UserType.client, UserType.designer)
    ),
    db: AsyncSession = Depends(get_db),
):
    return await get_member_agency(db=db, member=member)


@router.delete(
    path="/member/{user_id}/unlink",
    status_code=status.HTTP_200_OK,
    response_model=DetailsResponse,
)
async def route_agency_member_unlink(
    user_id: UUID,
    user: User = Depends(get_current_user(UserType.agency)),
    db: AsyncSession = Depends(get_db),
):
    member = await get_profile(db=db, user_id=user_id)
    if not member:
        raise CustomAppError(
            message="Usuário não encontrado", error_type=CustomErrorType.not_found
        )
    await unlink_member(
        db=db,
        member=member,
        actor=user,
        requesting_agency_id=user.id,
    )
    return {"details": "Usuario desvinculado com sucesso"}


@router.get(
    path="/clients",
    response_model=list[AgencyMemberRead],
    status_code=status.HTTP_200_OK,
)
async def route_get_clients(
    user: User = Depends(
        get_current_user(
            UserType.agency,
            UserType.writer,
            UserType.designer,
        )
    ),
    db: AsyncSession = Depends(get_db),
):
    # Cliente não vê outros clientes da agência (podem ser concorrentes entre si).
    # Agência, redatores e designers veem os clientes com quem trabalham.
    if user.type == UserType.agency:
        return await get_my_clients(db=db, agency_id=user.id)
    member = await resolve_profile(user)
    return await get_my_clients(db=db, agency_id=member.agency_id)


@router.patch(
    path="/clients/{client_id}/premium",
    response_model=AgencyMemberRead,
    status_code=status.HTTP_200_OK,
    summary="Liga ou desliga o premium do cliente (libera o Instagram)",
)
async def route_set_client_premium(
    client_id: UUID,
    payload: ClientPremiumUpdate,
    user: User = Depends(get_current_user(UserType.agency)),
    db: AsyncSession = Depends(get_db),
):
    return await set_client_premium(
        db=db, agency_user=user, client_id=client_id, is_premium=payload.is_premium
    )


@router.get(
    path="/writers",
    response_model=list[AgencyMemberRead],
    status_code=status.HTTP_200_OK,
)
async def route_get_writers(
    user: User = Depends(
        get_current_user(
            UserType.agency,
            UserType.client,
            UserType.writer,
            UserType.designer,
        )
    ),
    db: AsyncSession = Depends(get_db),
):
    if user.type == UserType.agency:
        return await get_my_writers(db=db, agency_id=user.id)
    member = await resolve_profile(user)
    return await get_my_writers(db=db, agency_id=member.agency_id)


@router.get(
    path="/designers",
    response_model=list[AgencyMemberRead],
    status_code=status.HTTP_200_OK,
)
async def route_get_designers(
    user: User = Depends(
        get_current_user(
            UserType.agency,
            UserType.client,
            UserType.writer,
            UserType.designer,
        )
    ),
    db: AsyncSession = Depends(get_db),
):
    if user.type == UserType.agency:
        return await get_my_designers(db=db, agency_id=user.id)
    member = await resolve_profile(user)
    return await get_my_designers(db=db, agency_id=member.agency_id)

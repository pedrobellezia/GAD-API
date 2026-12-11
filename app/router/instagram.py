from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User, UserType
from app.schemas import DetailsResponse
from app.schemas.instagram import (
    InstagramAccountRead,
    InstagramAuthorizeUrl,
    InstagramClientInsights,
    InstagramConnectPayload,
    InstagramDataDeletionResponse,
    InstagramDeletionStatus,
)
from app.services import instagram as instagram_service
from app.services import instagram_insights, instagram_meta

router = APIRouter()


@router.get(
    path="/authorize-url",
    response_model=InstagramAuthorizeUrl,
    summary="URL de autorização do Instagram para o cliente conectar a conta",
)
async def route_authorize_url(
    user: User = Depends(get_current_user(UserType.client)),
    db: AsyncSession = Depends(get_db),
):
    await instagram_service.ensure_premium(db, user)
    return {"url": instagram_service.build_authorize_url(user)}


@router.post(
    path="/connect",
    response_model=InstagramAccountRead,
    status_code=status.HTTP_200_OK,
    summary="Concluir a conexão com o código devolvido pelo Instagram",
)
async def route_connect(
    payload: InstagramConnectPayload,
    user: User = Depends(get_current_user(UserType.client)),
    db: AsyncSession = Depends(get_db),
):
    return await instagram_service.connect(db, user, payload.code, payload.state)


@router.get(
    path="/me",
    response_model=InstagramAccountRead | None,
    summary="Conta do Instagram conectada pelo cliente (atualiza se estiver velha)",
)
async def route_get_mine(
    user: User = Depends(get_current_user(UserType.client)),
    db: AsyncSession = Depends(get_db),
):
    return await instagram_service.get_mine(db, user)


@router.post(
    path="/me/refresh",
    response_model=InstagramAccountRead,
    summary="Buscar de novo os dados do perfil no Instagram",
)
async def route_refresh_mine(
    user: User = Depends(get_current_user(UserType.client)),
    db: AsyncSession = Depends(get_db),
):
    return await instagram_service.get_mine(db, user, force=True)


@router.delete(
    path="/me",
    response_model=DetailsResponse,
    summary="Desconectar a conta do Instagram",
)
async def route_disconnect(
    user: User = Depends(get_current_user(UserType.client)),
    db: AsyncSession = Depends(get_db),
):
    await instagram_service.disconnect(db, user)
    return {"details": "Instagram desconectado"}


@router.get(
    path="/clients/{client_id}",
    response_model=InstagramAccountRead | None,
    summary="Instagram de um cliente da agência (somente leitura)",
)
async def route_get_for_client(
    client_id: UUID,
    user: User = Depends(get_current_user(UserType.agency, UserType.writer)),
    db: AsyncSession = Depends(get_db),
):
    return await instagram_service.get_for_client(db, user, client_id)


@router.get(
    path="/clients/{client_id}/insights",
    response_model=InstagramClientInsights,
    summary="Métricas da conta e dos posts publicados de um cliente",
)
async def route_client_insights(
    client_id: UUID,
    days: Literal[7, 30, 90] = Query(30),
    user: User = Depends(
        get_current_user(UserType.agency, UserType.writer, UserType.client)
    ),
    db: AsyncSession = Depends(get_db),
):
    return await instagram_insights.get_client_insights(db, user, client_id, days)


@router.post(
    path="/deauthorize",
    response_model=DetailsResponse,
    summary="Aviso da Meta: a pessoa removeu o GAD pelo Instagram",
)
async def route_deauthorize(
    signed_request: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    await instagram_meta.deauthorize(db, signed_request)
    return {"details": "Instagram desconectado"}


@router.post(
    path="/data-deletion",
    response_model=InstagramDataDeletionResponse,
    summary="Aviso da Meta: a pessoa pediu a exclusão dos dados",
)
async def route_data_deletion(
    signed_request: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    return await instagram_meta.delete_data(db, signed_request)


@router.get(
    path="/data-deletion/{code}",
    response_model=InstagramDeletionStatus,
    summary="Status de um pedido de exclusão de dados (público)",
)
async def route_data_deletion_status(
    code: str,
    db: AsyncSession = Depends(get_db),
):
    return await instagram_meta.get_deletion_request(db, code)

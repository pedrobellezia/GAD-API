from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import Comment, Post, User, UserType
from app.router.media import media_read_response
from app.schemas import (
    CommentCreate,
    CommentRead,
    DetailsResponse,
    PostChangeRequest,
    PostCreate,
    PostFilter,
    PostMediaRead,
    PostPublishRequest,
    PostRead,
    PostStatusUpdate,
    PostUpdate,
    PostVersionPayload,
    PostWriterUpdate,
)
from app.schemas.instagram import InstagramMediaInsights
from app.services import instagram_insights
from app.services import post as post_service
from app.services.comment import create_comment, delete_comment, get_comments

router = APIRouter()


def comment_read_response(comment: Comment) -> CommentRead:
    return CommentRead.model_validate(comment)


def post_read_response(post: Post, request: Request, user: User) -> PostRead:
    response = PostRead.model_validate(post)
    medias = [
        PostMediaRead(
            position=pm.position,
            media=media_read_response(pm.media, request),
        )
        for pm in post.medias
    ]
    cover = media_read_response(post.cover_media, request) if post.cover_media else None
    update = {
        "medias": medias,
        "cover_media": cover,
        "instagram_permalink": (
            post.instagram_media.permalink if post.instagram_media else None
        ),
    }
    # Falha de publicação é assunto da agência e do redator: o cliente vê Aprovado
    if user.type == UserType.client:
        update |= {"publish_error": None, "publish_failed_at": None}
    return response.model_copy(update=update)


@router.get(
    "/{post_id}/comments",
    status_code=status.HTTP_200_OK,
    response_model=list[CommentRead],
)
async def get_post_comments_route(
    post_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    comments = await get_comments(db=db, post_id=post_id, user=user)
    return [comment_read_response(comment) for comment in comments]


@router.post(
    "/{post_id}/comments",
    status_code=status.HTTP_201_CREATED,
    response_model=CommentRead,
)
async def create_post_comment_route(
    post_id: UUID,
    comment_data: CommentCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    comment = await create_comment(
        db=db,
        post_id=post_id,
        user=user,
        comment_data=comment_data,
    )
    return comment_read_response(comment)


@router.delete(
    "/{post_id}/comments/{comment_id}",
    status_code=status.HTTP_200_OK,
    response_model=DetailsResponse,
)
async def delete_post_comment_route(
    post_id: UUID,
    comment_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    await delete_comment(
        db=db,
        post_id=post_id,
        comment_id=comment_id,
        user=user,
    )
    return {"details": "Comentário removido com sucesso"}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=PostRead,
    summary="Criar novo post",
)
async def create_post_route(
    post_data: PostCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user(UserType.writer)),
):
    post = await post_service.create_post(
        db=db,
        user=user,
        post_data=post_data,
    )
    return post_read_response(post, request, user)


@router.get(
    "",
    status_code=status.HTTP_200_OK,
    response_model=list[PostRead],
    summary="Listar posts",
)
async def get_posts_route(
    request: Request,
    filters: Annotated[PostFilter, Query()],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    posts = await post_service.get_posts(
        db=db,
        user=user,
        filters=filters,
    )
    return [post_read_response(post, request, user) for post in posts]


@router.get(
    "/{post_id}",
    status_code=status.HTTP_200_OK,
    response_model=PostRead,
    summary="Obter detalhes de um post",
)
async def get_post_by_id_route(
    post_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    post = await post_service.get_post_by_id(
        db=db,
        post_id=post_id,
        user=user,
    )
    return post_read_response(post, request, user)


@router.patch(
    "/{post_id}",
    status_code=status.HTTP_200_OK,
    response_model=PostRead,
    summary="Atualizar post",
)
async def update_post_route(
    post_id: UUID,
    post_data: PostUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    post = await post_service.update_post(
        db=db,
        user=user,
        post_id=post_id,
        post_data=post_data,
    )
    return post_read_response(post, request, user)


@router.patch(
    "/{post_id}/status",
    status_code=status.HTTP_200_OK,
    response_model=PostRead,
    summary="Alterar status do post",
)
async def transition_post_status_route(
    post_id: UUID,
    status_data: PostStatusUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    post = await post_service.transition_post_status(
        db=db,
        user=user,
        post_id=post_id,
        status_data=status_data,
    )
    return post_read_response(post, request, user)


@router.get(
    "/{post_id}/instagram",
    response_model=InstagramMediaInsights,
    summary="Link e métricas do post publicado no Instagram",
)
async def post_instagram_route(
    post_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    return await instagram_insights.get_post_insights(db, user, post_id)


@router.post(
    "/{post_id}/request-changes",
    status_code=status.HTTP_200_OK,
    response_model=PostRead,
    summary="Cliente pede alterações (comentário obrigatório)",
)
async def request_changes_route(
    post_id: UUID,
    payload: PostChangeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user(UserType.client)),
):
    post = await post_service.request_changes(db, user, post_id, payload)
    return post_read_response(post, request, user)


@router.post(
    "/{post_id}/publish",
    status_code=status.HTTP_200_OK,
    response_model=PostRead,
    summary="Publicar no Instagram agora ou agendar (também é o 'Tentar de novo')",
)
async def publish_post_route(
    post_id: UUID,
    payload: PostPublishRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user(UserType.agency, UserType.writer)),
):
    post = await post_service.request_publish(db, user, post_id, payload)
    return post_read_response(post, request, user)


@router.post(
    "/{post_id}/schedule/cancel",
    status_code=status.HTTP_200_OK,
    response_model=PostRead,
    summary="Cancelar o agendamento (o post volta para Aprovado)",
)
async def cancel_schedule_route(
    post_id: UUID,
    payload: PostVersionPayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user(UserType.agency, UserType.writer)),
):
    post = await post_service.cancel_schedule(db, user, post_id, payload)
    return post_read_response(post, request, user)


@router.patch(
    "/{post_id}/writer",
    status_code=status.HTTP_200_OK,
    response_model=PostRead,
    summary="Alterar redator do post",
)
async def update_post_writer_route(
    post_id: UUID,
    writer_data: PostWriterUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user(UserType.agency)),
):
    post = await post_service.update_post_writer(
        db=db,
        user=user,
        post_id=post_id,
        writer_data=writer_data,
    )
    return post_read_response(post, request, user)


@router.delete(
    "/{post_id}",
    status_code=status.HTTP_200_OK,
    response_model=DetailsResponse,
)
async def delete_post_route(
    post_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user()),
):
    await post_service.delete_post(
        db=db,
        user=user,
        post_id=post_id,
    )
    return DetailsResponse(details="Post excluído com sucesso")

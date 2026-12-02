import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import aiofiles
from fastapi import UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import (
    ALLOWED_FILE_TYPES,
    CHUNKS_PER_READ,
    LOCAL_STORAGE_PATH,
    MAX_FILE_BYTES,
    mime_detector,
)
from app.exceptions import CustomAppError, CustomErrorType
from app.models import (
    Designer,
    Media,
    MediaType,
    Post,
    PostMedia,
    PostStatus,
    User,
    UserType,
)
from app.schemas import MediaDesignerUpdate, MediaUpdate
from app.services.audit_log import record_audit
from app.services.media_probe import apply_probe, probe_media_file
from app.services.publish_file import remove_publish_file
from app.services.thumbnail import remove_thumbnail
from app.utils.instagram_rules import MediaUse, compatible_uses, media_use_issues

logger = logging.getLogger(__name__)


class MediaFileInfo(BaseModel):
    mime_type: str
    extension: str
    media_type: MediaType


async def validate_media_file(file: UploadFile) -> MediaFileInfo:
    mime, extension = await detect_file_type(file)

    if extension == ".mp4":
        media_type = MediaType.video
    else:
        media_type = MediaType.image

    return MediaFileInfo(mime_type=mime, extension=extension, media_type=media_type)


async def detect_file_type(file: UploadFile) -> tuple[str, str]:
    header = await file.read(2048)
    if not header:
        raise CustomAppError(
            message="Arquivo vazio ou corrompido",
            error_type=CustomErrorType.bad_request,
            filename=file.filename,
        )
    mime: str = mime_detector.from_buffer(header)
    await file.seek(0)

    if mime not in ALLOWED_FILE_TYPES:
        raise CustomAppError(
            message=f"Tipo de arquivo não suportado: {mime}",
            error_type=CustomErrorType.unsupported_media_type,
        )
    extension: str = ALLOWED_FILE_TYPES[mime]

    return mime, extension


async def store_media_file(file: UploadFile, extension: str):
    total_size: int = 0
    filename = f"{uuid4().hex}{extension}"
    full_path: Path = LOCAL_STORAGE_PATH / filename
    done = False

    try:
        async with aiofiles.open(full_path, "wb") as out_file:
            while chunk := await file.read(CHUNKS_PER_READ):
                total_size += len(chunk)

                if total_size > MAX_FILE_BYTES:
                    raise CustomAppError(
                        message=(
                            f"O arquivo {file.filename} excede o tamanho máximo permitido de {MAX_FILE_BYTES} bytes"
                        ),
                        error_type=CustomErrorType.payload_too_large,
                        filename=file.filename,
                    )

                await out_file.write(chunk)

        done = True
        return filename, total_size

    finally:
        if not done and full_path.exists():
            await asyncio.to_thread(full_path.unlink)


async def _probe_new_media(media: Media) -> None:
    """Lê as medidas da mídia recém-salva.

    Recusa o arquivo ilegível e o vídeo que não serve para nenhum uso do Instagram.
    Imagem sempre passa: qualquer imagem serve de capa do Reels.
    """
    path = LOCAL_STORAGE_PATH / media.filename
    try:
        probe = await asyncio.to_thread(probe_media_file, path, media.media_type)
    except Exception as exc:
        logger.warning("Falha ao ler as medidas de %s", media.filename, exc_info=True)
        raise CustomAppError(
            message="Não foi possível ler o arquivo. Ele pode estar corrompido.",
            error_type=CustomErrorType.bad_request,
        ) from exc
    apply_probe(media, probe)

    if media.media_type == MediaType.video and not compatible_uses(media):
        issues = media_use_issues(media, MediaUse.reels)
        raise CustomAppError(
            message=(
                f"O vídeo não pode ser publicado no Instagram: {'; '.join(issues)}."
            ),
            error_type=CustomErrorType.bad_request,
        )


async def upload_medias(
    db: AsyncSession,
    *,
    user: User,
    member: Designer,
    files: list[UploadFile],
    aliases: list[str],
) -> list[dict] | None:
    if not member.agency_id:
        raise CustomAppError(
            message="Apenas designers vinculados a uma agência podem enviar mídias",
            error_type=CustomErrorType.forbidden,
        )

    if len(aliases) != len(files):
        raise CustomAppError(
            message="O número de aliases deve ser igual ao número de arquivos",
            error_type=CustomErrorType.bad_request,
        )

    medias: list[Media] = []
    filename_list: list[str] = []
    file_errors: list[dict] = []

    try:
        for alias, file in zip(aliases, files, strict=True):
            try:
                if not alias or not alias.strip():
                    raise CustomAppError(
                        message="O alias da mídia não pode ser vazio",
                        error_type=CustomErrorType.bad_request,
                    )
                file_info = await validate_media_file(file)

                filename, size_bytes = await store_media_file(
                    file=file,
                    extension=file_info.extension,
                )
                media = Media(
                    alias=alias,
                    filename=filename,
                    media_type=file_info.media_type,
                    mime_type=file_info.mime_type,
                    size_bytes=size_bytes,
                    designer_id=member.id,
                    agency_id=member.agency_id,
                )
                try:
                    await _probe_new_media(media)
                except CustomAppError:
                    await asyncio.to_thread(
                        (LOCAL_STORAGE_PATH / filename).unlink, missing_ok=True
                    )
                    raise
                filename_list.append(filename)
                medias.append(media)
            except CustomAppError as exc:
                file_errors.append(
                    {
                        "alias": alias,
                        "error_type": exc.error_type.name,
                        "message": exc.message,
                    }
                )

        if medias:
            db.add_all(medias)
            await db.flush()
            for media in medias:
                await record_audit(
                    db,
                    user=user,
                    action="create",
                    resource_type="media",
                    resource_id=media.id,
                    resource_name=media.alias,
                    message=f"{user.name} enviou a mídia '{media.alias}'.",
                    agency_id=member.agency_id,
                )

        await db.commit()
        return file_errors or None

    except Exception:
        await db.rollback()
        for q in filename_list:
            file_path = LOCAL_STORAGE_PATH / q
            if file_path.exists():
                await asyncio.to_thread(file_path.unlink)

        raise
    finally:
        for file in files:
            await file.close()


def _with_designer():
    """Carrega o designer e o usuário dele, para o resumo público em MediaRead."""
    return selectinload(Media.designer).selectinload(Designer.user)


async def _reload_with_designer(db: AsyncSession, media: Media) -> Media:
    # populate_existing: atualiza a relação depois de trocar designer_id
    return await db.scalar(
        select(Media)
        .options(_with_designer())
        .where(Media.id == media.id)
        .execution_options(populate_existing=True)
    )


async def update_media_designer(
    db: AsyncSession,
    user: User,
    media_id,
    designer_data: MediaDesignerUpdate,
) -> Media:
    media = await db.scalar(
        select(Media).where(Media.id == media_id, Media.agency_id == user.id)
    )
    if not media:
        raise CustomAppError(
            message="Mídia não encontrada",
            error_type=CustomErrorType.not_found,
        )

    previous_designer_id = media.designer_id
    previous_designer_user = (
        await db.scalar(select(User).where(User.id == previous_designer_id))
        if previous_designer_id is not None
        else None
    )
    previous_designer_name = (
        previous_designer_user.name
        if previous_designer_user
        else str(previous_designer_id)
    )

    designer = None
    if designer_data.designer_id is None:
        media.designer_id = None
    else:
        designer = await db.scalar(
            select(Designer)
            .options(selectinload(Designer.user))
            .where(
                Designer.id == designer_data.designer_id,
                Designer.agency_id == media.agency_id,
            )
        )
        if not designer:
            raise CustomAppError(
                message="Designer inválido ou não vinculado à agência da mídia",
                error_type=CustomErrorType.bad_request,
            )
        media.designer_id = designer.id

    if media.designer_id != previous_designer_id:
        if previous_designer_id is not None:
            await record_audit(
                db,
                user=user,
                action="author_remove",
                resource_type="media",
                resource_id=media.id,
                resource_name=media.alias,
                message=(
                    f"{user.name} retirou a autoria do designer '{previous_designer_name}' "
                    f"da mídia '{media.alias}'."
                ),
            )
        if designer is not None:
            await record_audit(
                db,
                user=user,
                action="author_add",
                resource_type="media",
                resource_id=media.id,
                resource_name=media.alias,
                message=(
                    f"{user.name} adicionou a autoria do designer '{designer.user.name}' "
                    f"na mídia '{media.alias}'."
                ),
            )
    await db.commit()
    return await _reload_with_designer(db, media)


async def get_media_library(
    db: AsyncSession,
    user: User,
) -> list[Media]:
    if user.type == UserType.agency:
        agency_id = user.id
    elif user.type == UserType.writer:
        agency_id = user.writer.agency_id if user.writer else None
    elif user.type == UserType.designer:
        agency_id = user.designer.agency_id if user.designer else None
    else:
        return []

    if not agency_id:
        return []

    result = await db.scalars(
        select(Media)
        .options(_with_designer())
        .where(Media.agency_id == agency_id)
        .order_by(Media.created_at.desc())
    )
    return list(result.all())


async def get_media_for_view(
    db: AsyncSession,
    media_id,
    user: User,
) -> Media:
    media = await db.scalar(select(Media).where(Media.id == media_id))
    if not media:
        raise CustomAppError(
            message="Mídia não encontrada",
            error_type=CustomErrorType.not_found,
        )

    authorized = False
    if user.type == UserType.agency:
        authorized = media.agency_id == user.id
    elif user.type == UserType.writer:
        authorized = bool(user.writer and user.writer.agency_id == media.agency_id)
    elif user.type == UserType.designer:
        authorized = bool(user.designer and user.designer.agency_id == media.agency_id)
    elif user.type == UserType.client:
        authorized = (
            await db.scalar(
                select(PostMedia.id)
                .join(PostMedia.post)
                .where(
                    PostMedia.media_id == media.id,
                    Post.client_id == user.id,
                    Post.status != PostStatus.draft,
                )
                .limit(1)
            )
            is not None
        ) or (
            # Capa do Reels de um post do cliente
            await db.scalar(
                select(Post.id)
                .where(
                    Post.cover_media_id == media.id,
                    Post.client_id == user.id,
                    Post.status != PostStatus.draft,
                )
                .limit(1)
            )
            is not None
        )

    if not authorized:
        raise CustomAppError(
            message="Você não tem permissão para visualizar esta mídia",
            error_type=CustomErrorType.forbidden,
        )

    return media


def get_media_path(filename: str) -> Path:
    root = LOCAL_STORAGE_PATH.resolve()
    path = (root / filename).resolve()
    if path.parent != root:
        raise CustomAppError(
            message="Caminho de mídia inválido",
            error_type=CustomErrorType.internal_server_error,
        )
    return path


async def update_media(
    db: AsyncSession,
    user: User,
    media_id,
    media_data: MediaUpdate,
) -> Media:
    media = await db.scalar(select(Media).where(Media.id == media_id))
    if not media:
        raise CustomAppError(
            message="Mídia não encontrada",
            error_type=CustomErrorType.not_found,
        )

    if user.type == UserType.agency:
        authorized = media.agency_id == user.id
    else:
        authorized = user.type == UserType.designer and media.designer_id == user.id
    if not authorized:
        raise CustomAppError(
            message="Apenas o Designer criador ou a Agência pode editar a mídia",
            error_type=CustomErrorType.forbidden,
        )

    previous_alias = media.alias
    media.alias = media_data.alias
    if media.alias != previous_alias:
        await record_audit(
            db,
            user=user,
            action="update",
            resource_type="media",
            resource_id=media.id,
            resource_name=media.alias,
            message=(
                f"{user.name} alterou o alias da mídia de '{previous_alias}' "
                f"para '{media.alias}'."
            ),
        )
    await db.commit()
    return await _reload_with_designer(db, media)


async def delete_media(
    db: AsyncSession,
    user: User,
    media_id,
) -> None:
    media = await db.scalar(
        select(Media)
        .options(selectinload(Media.post_medias).selectinload(PostMedia.post))
        .where(Media.id == media_id)
    )
    if not media:
        raise CustomAppError(
            message="Mídia não encontrada",
            error_type=CustomErrorType.not_found,
        )

    if user.type == UserType.agency:
        authorized = media.agency_id == user.id
    else:
        authorized = user.type == UserType.designer and media.designer_id == user.id
    if not authorized:
        raise CustomAppError(
            message="Apenas o Designer criador ou a Agência pode excluir a mídia",
            error_type=CustomErrorType.forbidden,
        )

    posts = [post_media.post for post_media in media.post_medias]
    # Posts que usam a mídia como capa do Reels
    cover_posts = list(
        await db.scalars(select(Post).where(Post.cover_media_id == media.id))
    )
    if any(
        post.status
        in (
            PostStatus.approved,
            PostStatus.denied,
            PostStatus.scheduled,
            PostStatus.publishing,
            PostStatus.published,
        )
        for post in [*posts, *cover_posts]
    ):
        raise CustomAppError(
            message="A mídia não pode ser excluída porque está vinculada a um post final",
            error_type=CustomErrorType.conflict,
        )

    for post in posts:
        previous_status = post.status
        changed_status = previous_status != PostStatus.draft
        post.updated_at = datetime.now(UTC)
        if changed_status:
            post.status = PostStatus.draft
        await record_audit(
            db,
            user=user,
            action="media_remove",
            resource_type="post",
            resource_id=post.id,
            resource_name=post.title,
            agency_id=media.agency_id,
            message=f"{user.name} retirou a mídia '{media.alias}' do post '{post.title}'.",
        )
        if changed_status:
            await record_audit(
                db,
                user=user,
                action="status_change",
                resource_type="post",
                resource_id=post.id,
                resource_name=post.title,
                agency_id=media.agency_id,
                message=(
                    f"{user.name} alterou o status do post '{post.title}' "
                    f"de '{previous_status.label}' para '{post.status.label}'."
                ),
            )

    for post in cover_posts:
        post.cover_media_id = None
        post.updated_at = datetime.now(UTC)
        await record_audit(
            db,
            user=user,
            action="cover_remove",
            resource_type="post",
            resource_id=post.id,
            resource_name=post.title,
            agency_id=media.agency_id,
            message=(
                f"{user.name} excluiu a mídia '{media.alias}', que era a capa do "
                f"Reels '{post.title}'."
            ),
        )

    filename = media.filename
    await record_audit(
        db,
        user=user,
        action="delete",
        resource_type="media",
        resource_id=media.id,
        resource_name=media.alias,
        message=f"{user.name} excluiu a mídia '{media.alias}'.",
        agency_id=media.agency_id,
    )
    for post_media in media.post_medias:
        await db.delete(post_media)
    await db.delete(media)
    await db.commit()

    await remove_thumbnail(filename)
    await asyncio.to_thread(remove_publish_file, media)
    path = get_media_path(filename)
    if path.exists():
        try:
            await asyncio.to_thread(path.unlink)
        except OSError as exc:
            raise CustomAppError(
                message="Mídia removida do banco, mas não foi possível remover o arquivo",
                error_type=CustomErrorType.internal_server_error,
            ) from exc

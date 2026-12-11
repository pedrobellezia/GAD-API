import hashlib

from fastapi import Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import (
    LOGIN_BLOCK_MINUTES,
    LOGIN_MAX_ATTEMPTS,
    LOGIN_WINDOW_MINUTES,
    create_token,
    pswd_hasher,
)
from app.exceptions import CustomAppError, CustomErrorType
from app.models import User
from app.schemas import (
    AgencyCreate,
    ClientCreate,
    LoginPayload,
    RegisterPayload,
    WriterCreate,
)
from app.schemas.auth import ChangePasswordPayload
from app.schemas.designer import DesignerCreate
from app.services import create_agency
from app.services.attempt_limit import (
    clear_attempts,
    get_blocked_until,
    record_failed_attempt,
)
from app.services.audit_log import record_audit
from app.services.client import create_client
from app.services.designer import create_designer
from app.services.writer import create_writer


def _login_key(payload: LoginPayload, request: Request) -> str:
    client_host = request.client.host if request.client else "unknown"
    raw_key = f"{payload.email.lower()}:{client_host}"
    return hashlib.sha256(raw_key.encode()).hexdigest()


async def _is_login_blocked(db: AsyncSession, key: str) -> bool:
    return await get_blocked_until(db, key) is not None


async def _record_failed_login(db: AsyncSession, key: str) -> None:
    await record_failed_attempt(
        db,
        key,
        max_attempts=LOGIN_MAX_ATTEMPTS,
        window_minutes=LOGIN_WINDOW_MINUTES,
        block_minutes=LOGIN_BLOCK_MINUTES,
    )


async def _clear_login_attempts(db: AsyncSession, key: str) -> None:
    await clear_attempts(db, key)


async def login(db: AsyncSession, payload: LoginPayload, request: Request) -> str:
    key = _login_key(payload, request)
    if await _is_login_blocked(db, key):
        raise CustomAppError(
            message="Muitas tentativas de login. Tente de novo em alguns minutos.",
            error_type=CustomErrorType.too_many_requests,
        )

    query = select(User).from_statement(text("SELECT * FROM get_user_for_auth(:email)"))
    result: User | None = (
        await db.execute(query, {"email": payload.email})
    ).scalar_one_or_none()

    if not result:
        await _record_failed_login(db, key)
        raise CustomAppError(
            message="E-mail ou senha incorretos",
            error_type=CustomErrorType.unauthorized,
        )

    if not pswd_hasher.verify(payload.pswd, result.pswd):
        await _record_failed_login(db, key)
        raise CustomAppError(
            message="E-mail ou senha incorretos",
            error_type=CustomErrorType.unauthorized,
        )

    await _clear_login_attempts(db, key)

    if result.deleted_at is not None:
        if payload.restore:
            await db.execute(
                text("SELECT restore_user(:email)"),
                {"email": payload.email},
            )
            await db.refresh(result)
            await db.refresh(result, [result.type.value])
            await record_audit(
                db,
                user=result,
                action="restore",
                resource_type="user",
                resource_id=result.id,
                resource_name=result.name,
                message=f"{result.name} restaurou a própria conta.",
            )
            await db.commit()
        else:
            raise CustomAppError(
                message="Esta conta está desativada",
                error_type=CustomErrorType.conflict,
            )

    token = create_token(user_id=result.id)

    return token


async def register(db: AsyncSession, payload: RegisterPayload) -> None:
    match payload:
        case AgencyCreate():
            await create_agency(db=db, agency_data=payload)

        case WriterCreate():
            await create_writer(db=db, writer_data=payload)

        case ClientCreate():
            await create_client(db=db, client_data=payload)

        case DesignerCreate():
            await create_designer(db=db, designer_data=payload)


async def change_password(
    db: AsyncSession, user: User, payload: ChangePasswordPayload
) -> None:
    if not pswd_hasher.verify(payload.current_password, user.pswd):
        raise CustomAppError(
            message="A senha atual está incorreta",
            error_type=CustomErrorType.bad_request,
        )
    if payload.current_password == payload.new_password:
        raise CustomAppError(
            message="A nova senha precisa ser diferente da atual",
            error_type=CustomErrorType.bad_request,
        )

    user.pswd = pswd_hasher.hash(payload.new_password)
    await record_audit(
        db,
        user=user,
        action="password_change",
        resource_type="user",
        resource_id=user.id,
        resource_name=user.name,
        message=f"{user.name} alterou a própria senha.",
        personal=True,
    )
    await db.commit()

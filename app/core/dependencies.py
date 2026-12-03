from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import bearer_scheme, decode_token
from app.exceptions import CustomAppError, CustomErrorType
from app.models import Agency, Client, Designer, User, UserType, Writer
from app.schemas import JwtPayload
from app.services import load_user, resolve_profile


async def get_jwt_payload(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> JwtPayload:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise CustomAppError(
            message="Entre na sua conta para continuar",
            error_type=CustomErrorType.unauthorized,
        )

    return decode_token(credentials.credentials)


def get_current_user(*req_types: UserType):
    async def dependency(
        db: AsyncSession = Depends(get_db),
        payload: JwtPayload = Depends(get_jwt_payload),
    ) -> User:

        user_id = payload.sub

        user = await load_user(db, user_id)

        if not user:
            raise CustomAppError(
                message="Usuário não encontrado",
                error_type=CustomErrorType.unauthorized,
            )

        if user.deleted_at is not None:
            raise CustomAppError(
                message="Conta desativada", error_type=CustomErrorType.unauthorized
            )

        if req_types and user.type not in req_types:
            raise CustomAppError(
                message="Você não tem acesso a esta área",
                error_type=CustomErrorType.forbidden,
            )

        return user

    return dependency


def get_current_profile(*req_types: UserType):
    async def dependency(
        user: User = Depends(get_current_user(*req_types)),
    ) -> Client | Writer | Designer | Agency:
        member = await resolve_profile(user)
        if not member:
            raise CustomAppError(
                message="Perfil não encontrado", error_type=CustomErrorType.not_found
            )
        return member

    return dependency

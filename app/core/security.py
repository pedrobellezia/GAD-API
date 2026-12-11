import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import APIKeyHeader, HTTPBearer
from magic import Magic
from pwdlib import PasswordHash
from pydantic import ValidationError

from app.core import (
    API_KEY_ENV_NAME,
    API_KEY_HEADER_NAME,
    JWT_ALGORITHM,
    JWT_EXPIRES_MINUTES,
    JWT_SECRET_KEY,
    get_env,
)
from app.exceptions import CustomAppError, CustomErrorType
from app.schemas import JwtPayload

api_key_header = APIKeyHeader(name=API_KEY_HEADER_NAME, auto_error=False)
pswd_hasher = PasswordHash.recommended()
bearer_scheme = HTTPBearer(auto_error=False)
mime_detector = Magic(mime=True)


def get_api_key(api_key: str | None = Depends(api_key_header)) -> str:
    expected_key = get_env(API_KEY_ENV_NAME, required=True)

    if not (api_key and secrets.compare_digest(api_key, expected_key)):
        raise CustomAppError(
            message="Chave de API inválida ou ausente",
            error_type=CustomErrorType.unauthorized,
        )

    return api_key


def create_token(user_id: UUID) -> str:
    payload = {
        "sub": str(user_id),
        "exp": datetime.now(UTC) + timedelta(minutes=JWT_EXPIRES_MINUTES),
    }

    token = jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
    return token


def decode_token(token: str) -> JwtPayload:
    try:
        payload = jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
        return JwtPayload.model_validate(payload)

    except jwt.ExpiredSignatureError as err:
        raise CustomAppError(
            message="Sua sessão expirou. Entre de novo.",
            error_type=CustomErrorType.unauthorized,
        ) from err

    except (jwt.InvalidTokenError, ValidationError) as err:
        raise CustomAppError(
            message="Sessão inválida. Entre de novo.",
            error_type=CustomErrorType.unauthorized,
        ) from err


# --- Instagram: cifra do token de acesso e state do OAuth ---


def _instagram_fernet():
    from cryptography.fernet import Fernet

    from app.core.config import INSTAGRAM_TOKEN_KEY

    if not INSTAGRAM_TOKEN_KEY:
        raise RuntimeError("INSTAGRAM_TOKEN_KEY não configurada")
    return Fernet(INSTAGRAM_TOKEN_KEY.encode())


def encrypt_secret(value: str) -> str:
    return _instagram_fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    return _instagram_fernet().decrypt(value.encode()).decode()


INSTAGRAM_STATE_PURPOSE = "ig_connect"


def create_instagram_state(user_id: UUID) -> str:
    """State do OAuth: amarra a volta do Instagram ao usuário que iniciou a conexão."""
    from app.core.config import INSTAGRAM_STATE_TTL_MINUTES

    payload = {
        "sub": str(user_id),
        "purpose": INSTAGRAM_STATE_PURPOSE,
        "nonce": secrets.token_urlsafe(8),
        "exp": datetime.now(UTC) + timedelta(minutes=INSTAGRAM_STATE_TTL_MINUTES),
    }
    return jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)


def verify_instagram_state(state: str, user_id: UUID) -> bool:
    try:
        payload = jwt.decode(state, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.InvalidTokenError:
        return False
    return payload.get("purpose") == INSTAGRAM_STATE_PURPOSE and payload.get(
        "sub"
    ) == str(user_id)

"""Chamadas HTTP à API do Instagram (login do Instagram).

Só conversa com a Meta; regra de negócio e banco ficam em `services/instagram.py`.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from app.core.config import (
    INSTAGRAM_APP_ID,
    INSTAGRAM_APP_SECRET,
    INSTAGRAM_GRAPH_VERSION,
    INSTAGRAM_REDIRECT_URI,
)

OAUTH_TOKEN_URL = "https://api.instagram.com/oauth/access_token"
GRAPH_URL = "https://graph.instagram.com"
PROFILE_FIELDS = (
    "user_id,username,name,account_type,profile_picture_url,"
    "followers_count,follows_count,media_count"
)
TIMEOUT = httpx.Timeout(10.0)
# Código da Graph API para token inválido, vencido ou revogado
INVALID_TOKEN_CODE = 190


class InstagramApiError(Exception):
    def __init__(self, message: str, code: int | None = None, status: int = 0):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status

    @property
    def is_invalid_token(self) -> bool:
        return self.code == INVALID_TOKEN_CODE


@dataclass
class LongLivedToken:
    access_token: str
    expires_at: datetime


def _raise_for_error(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.is_success and "error" not in data and "error_type" not in data:
        return data

    # Formatos de erro: {"error": {"message", "code"}} na Graph API e
    # {"error_type", "code", "error_message"} na troca do código
    error = data.get("error") if isinstance(data.get("error"), dict) else data
    message = (
        error.get("message")
        or error.get("error_message")
        or f"Erro {response.status_code} na API do Instagram"
    )
    raise InstagramApiError(
        message, code=error.get("code"), status=response.status_code
    )


async def _request(method: str, url: str, **kwargs) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.request(method, url, **kwargs)
    except httpx.HTTPError as err:
        raise InstagramApiError("Não foi possível falar com o Instagram") from err
    return _raise_for_error(response)


def _expires_at(data: dict) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=int(data.get("expires_in", 0)))


async def exchange_code(code: str) -> str:
    """Troca o código do OAuth por um token de curta duração (1 hora)."""
    data = await _request(
        "POST",
        OAUTH_TOKEN_URL,
        data={
            "client_id": INSTAGRAM_APP_ID,
            "client_secret": INSTAGRAM_APP_SECRET,
            "grant_type": "authorization_code",
            "redirect_uri": INSTAGRAM_REDIRECT_URI,
            "code": code,
        },
    )
    # A resposta pode vir plana ou dentro de {"data": [...]}
    if isinstance(data.get("data"), list) and data["data"]:
        data = data["data"][0]
    token = data.get("access_token")
    if not token:
        raise InstagramApiError("O Instagram não devolveu o token de acesso")
    return token


async def exchange_long_lived(short_token: str) -> LongLivedToken:
    """Troca o token curto por um de longa duração (~60 dias)."""
    data = await _request(
        "GET",
        f"{GRAPH_URL}/access_token",
        params={
            "grant_type": "ig_exchange_token",
            "client_secret": INSTAGRAM_APP_SECRET,
            "access_token": short_token,
        },
    )
    return LongLivedToken(data["access_token"], _expires_at(data))


async def refresh_token(token: str) -> LongLivedToken:
    """Renova um token longo (precisa ter 24h ou mais e ainda não ter vencido)."""
    data = await _request(
        "GET",
        f"{GRAPH_URL}/refresh_access_token",
        params={"grant_type": "ig_refresh_token", "access_token": token},
    )
    return LongLivedToken(data["access_token"], _expires_at(data))


async def fetch_profile(token: str) -> dict:
    return await _request(
        "GET",
        f"{GRAPH_URL}/{INSTAGRAM_GRAPH_VERSION}/me",
        params={"fields": PROFILE_FIELDS, "access_token": token},
    )

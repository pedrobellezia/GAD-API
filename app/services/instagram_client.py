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
    "id,user_id,username,name,account_type,profile_picture_url,"
    "followers_count,follows_count,media_count"
)
TIMEOUT = httpx.Timeout(10.0)
# Criar container e publicar podem demorar mais (a Meta baixa o arquivo)
PUBLISH_TIMEOUT = httpx.Timeout(60.0)
# Código da Graph API para token inválido, vencido ou revogado
INVALID_TOKEN_CODE = 190
# Permissão negada ou retirada pelo usuário
PERMISSION_CODES = {10} | set(range(200, 300))
# Limite de chamadas (4, 17, 32, 613) e limite de publicações (9 / 2207042)
RATE_LIMIT_CODES = {4, 9, 17, 32, 613}
PUBLISH_LIMIT_SUBCODE = 2207042
# "A ação foi bloqueada": a Meta restringiu a atividade da conta (antispam)
ACTION_BLOCKED_SUBCODE = 2207051


class InstagramApiError(Exception):
    def __init__(
        self,
        message: str,
        code: int | None = None,
        status: int = 0,
        *,
        subcode: int | None = None,
        transient: bool = False,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.subcode = subcode
        self.transient = transient

    @property
    def is_invalid_token(self) -> bool:
        return self.code == INVALID_TOKEN_CODE

    @property
    def is_permission(self) -> bool:
        return self.code in PERMISSION_CODES

    @property
    def is_not_found(self) -> bool:
        """Objeto inexistente (ex.: post apagado no Instagram)."""
        return self.code == 100 and self.subcode == 33

    @property
    def is_action_blocked(self) -> bool:
        return self.subcode == ACTION_BLOCKED_SUBCODE

    @property
    def is_rate_limited(self) -> bool:
        return self.code in RATE_LIMIT_CODES or self.subcode == PUBLISH_LIMIT_SUBCODE

    @property
    def is_media_rejected(self) -> bool:
        """A Meta recusou o arquivo (formato, proporção, download)."""
        if self.subcode in (PUBLISH_LIMIT_SUBCODE, ACTION_BLOCKED_SUBCODE):
            return False
        return (self.subcode is not None and 2207000 <= self.subcode < 2208000) or (
            self.code is not None and 36000 <= self.code < 37000
        )

    @property
    def is_retryable(self) -> bool:
        """Falha passageira: rede, erro 5xx ou `is_transient` da Meta."""
        return self.transient or self.status == 0 or self.status >= 500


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
        message,
        code=error.get("code"),
        status=response.status_code,
        subcode=error.get("error_subcode"),
        transient=bool(error.get("is_transient")),
    )


async def _request(method: str, url: str, *, timeout=TIMEOUT, **kwargs) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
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


def _graph(path: str) -> str:
    return f"{GRAPH_URL}/{INSTAGRAM_GRAPH_VERSION}/{path}"


async def create_container(token: str, ig_user_id: str, params: dict) -> str:
    """Cria um container de mídia (imagem, vídeo, Reels, item ou carrossel)."""
    data = await _request(
        "POST",
        _graph(f"{ig_user_id}/media"),
        data={**params, "access_token": token},
        timeout=PUBLISH_TIMEOUT,
    )
    return str(data["id"])


async def get_container_status(token: str, container_id: str) -> str:
    """IN_PROGRESS, FINISHED, PUBLISHED, ERROR ou EXPIRED."""
    data = await _request(
        "GET",
        _graph(container_id),
        params={"fields": "status_code", "access_token": token},
    )
    return str(data.get("status_code") or "")


async def publish_container(token: str, ig_user_id: str, container_id: str) -> dict:
    """Publica o container. Pode voltar `config_issue` (ex.: legenda não anexada)."""
    return await _request(
        "POST",
        _graph(f"{ig_user_id}/media_publish"),
        data={"creation_id": container_id, "access_token": token},
        timeout=PUBLISH_TIMEOUT,
    )


async def get_publishing_usage(token: str, ig_user_id: str) -> tuple[int, int]:
    """(publicações nas últimas 24h, limite)."""
    data = await _request(
        "GET",
        _graph(f"{ig_user_id}/content_publishing_limit"),
        params={"fields": "quota_usage,config", "access_token": token},
    )
    item = (data.get("data") or [{}])[0]
    config = item.get("config") or {}
    return int(item.get("quota_usage") or 0), int(config.get("quota_total") or 50)


async def get_media(token: str, media_id: str) -> dict:
    return await _request(
        "GET",
        _graph(media_id),
        params={"fields": "id,permalink,timestamp,media_type", "access_token": token},
    )


async def list_recent_media(token: str, limit: int = 10) -> list[dict]:
    data = await _request(
        "GET",
        _graph("me/media"),
        params={
            "fields": "id,caption,media_type,permalink,timestamp",
            "limit": limit,
            "access_token": token,
        },
    )
    return list(data.get("data") or [])


async def get_media_insights(token: str, media_id: str, metrics: list[str]) -> dict:
    """Números de um post desde a publicação: {"reach": 120, ...}."""
    data = await _request(
        "GET",
        _graph(f"{media_id}/insights"),
        params={"metric": ",".join(metrics), "access_token": token},
    )
    values = {}
    for item in data.get("data") or []:
        points = item.get("values") or []
        if points and isinstance(points[0].get("value"), int):
            values[item["name"]] = points[0]["value"]
    return values


async def get_account_insights(
    token: str, metrics: list[str], since: datetime, until: datetime
) -> dict:
    """Totais da conta entre `since` e `until`: {"reach": 300, ...}."""
    data = await _request(
        "GET",
        _graph("me/insights"),
        params={
            "metric": ",".join(metrics),
            "period": "day",
            "metric_type": "total_value",
            "since": int(since.timestamp()),
            "until": int(until.timestamp()),
            "access_token": token,
        },
    )
    values = {}
    for item in data.get("data") or []:
        value = (item.get("total_value") or {}).get("value")
        if isinstance(value, int):
            values[item["name"]] = value
    return values

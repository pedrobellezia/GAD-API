from os import getenv
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def get_env(name: str, *, required: bool = False) -> str | None:
    value = getenv(name)
    if required and not value:
        raise RuntimeError(f"{name} variável de ambiente {name} não foi encontrada.")
    return value


API_KEY_ENV_NAME = "API_KEY"
API_KEY_HEADER_NAME = "X-API-KEY"
JWT_SECRET_KEY = get_env("SECRET_KEY", required=True)
JWT_ALGORITHM = "HS256"
JWT_EXPIRES_MINUTES = 60 * 36  # 36 horas
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_MINUTES = 15
LOGIN_BLOCK_MINUTES = 15
# Convites: código curto para digitar, sem caracteres ambíguos (0/O, 1/I/L)
INVITE_TOKEN_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
INVITE_TOKEN_LENGTH = 6
INVITE_TOKEN_TTL_DAYS = 7
# Tentativas de vínculo com token inválido, por usuário
INVITE_LINK_MAX_ATTEMPTS = 5
INVITE_LINK_WINDOW_MINUTES = 10
INVITE_LINK_BLOCK_MINUTES = 10
LOCAL_STORAGE_PATH = Path(get_env("LOCAL_STORAGE", required=True))
MAX_FILE_BYTES = 200 * 1024 * 1024  # 200mb
CHUNKS_PER_READ = 10 * 1024 * 1024  # 10mb
ALLOWED_FILE_TYPES = {
    "image/jpeg": ".jpeg",
    "image/png": ".png",
    "video/mp4": ".mp4",
}

# Integração com o Instagram (login do Instagram). Opcionais: sem elas as rotas
# /instagram respondem que a integração não está configurada.
INSTAGRAM_APP_ID = get_env("INSTAGRAM_APP_ID")
INSTAGRAM_APP_SECRET = get_env("INSTAGRAM_APP_SECRET")
INSTAGRAM_REDIRECT_URI = get_env("INSTAGRAM_REDIRECT_URI")
# Chave Fernet usada para cifrar os tokens de acesso no banco
INSTAGRAM_TOKEN_KEY = get_env("INSTAGRAM_TOKEN_KEY")
INSTAGRAM_GRAPH_VERSION = "v27.0"
INSTAGRAM_SCOPES = (
    "instagram_business_basic",
    "instagram_business_content_publish",
    "instagram_business_manage_insights",
)
INSTAGRAM_PROFILE_TTL_MINUTES = 60
INSTAGRAM_STATE_TTL_MINUTES = 10
# Renova o token quando faltar menos que isso para vencer (ele dura ~60 dias)
INSTAGRAM_TOKEN_REFRESH_BEFORE_DAYS = 30
INSTAGRAM_TOKEN_MIN_AGE_HOURS = 24
INSTAGRAM_REFRESH_JOB_INTERVAL_HOURS = 12

if not LOCAL_STORAGE_PATH.exists():
    LOCAL_STORAGE_PATH.mkdir(parents=True)

# Publicação no Instagram. A Meta baixa as mídias por uma URL pública assinada
# (HMAC com MEDIA_SIGNING_KEY) em PUBLIC_API_URL. Sem as duas, publicar responde
# que a publicação não está configurada.
MEDIA_SIGNING_KEY = get_env("MEDIA_SIGNING_KEY")
PUBLIC_API_URL = (get_env("PUBLIC_API_URL") or "").rstrip("/")
MEDIA_SIGNED_URL_TTL_MINUTES = 120
INSTAGRAM_PUBLISH_LOOP_SECONDS = 30
# Intervalo entre consultas ao status de um container (a Meta pede no máximo 1/min)
INSTAGRAM_CONTAINER_CHECK_SECONDS = 55
INSTAGRAM_PUBLISH_TIMEOUT_MINUTES = 30
INSTAGRAM_PUBLISH_MAX_ATTEMPTS = 5

# Métricas do Instagram
INSTAGRAM_INSIGHTS_JOB_INTERVAL_HOURS = 6
# Números de um post lidos há menos que isso vêm do banco, sem chamar a Meta
INSTAGRAM_MEDIA_INSIGHTS_TTL_MINUTES = 30
# A tarefa periódica atualiza os posts publicados nesse período
INSTAGRAM_MEDIA_INSIGHTS_RECENT_DAYS = 30
# Dias da conta guardados na primeira leitura (a Meta só guarda 90)
INSTAGRAM_ACCOUNT_BACKFILL_DAYS = 30
# A Meta fecha os números de um dia com até 48 h de atraso: relê os últimos dias
INSTAGRAM_ACCOUNT_REREAD_DAYS = 3
# Pausa quando a Meta avisa limite de chamadas
INSTAGRAM_RATE_LIMIT_PAUSE_MINUTES = 60
INSTAGRAM_CAPTION_MAX_CHARS = 2200
INSTAGRAM_CAPTION_MAX_HASHTAGS = 30
INSTAGRAM_CAPTION_MAX_MENTIONS = 20
SCHEDULE_MIN_MINUTES = 5
SCHEDULE_MAX_DAYS = 180

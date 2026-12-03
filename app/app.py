import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import IntegrityError

from app.core import get_env
from app.core.config import (
    INSTAGRAM_INSIGHTS_JOB_INTERVAL_HOURS,
    INSTAGRAM_PUBLISH_LOOP_SECONDS,
    INSTAGRAM_REFRESH_JOB_INTERVAL_HOURS,
)
from app.core.database import AsyncSessionLocal
from app.exceptions import (
    CustomAppError,
    custom_error_handler,
    integrity_error_handler,
    request_validation_handler,
    response_validation_handler,
)
from app.router import (
    agency_router,
    audit_log_router,
    auth_router,
    instagram_router,
    invite_token_router,
    me_router,
    media_router,
    post_router,
    user_router,
)

logger = logging.getLogger(__name__)


async def _instagram_token_refresh_loop() -> None:
    from app.services.instagram import refresh_expiring_tokens

    while True:
        try:
            async with AsyncSessionLocal() as db:
                count = await refresh_expiring_tokens(db)
            if count:
                logger.info("Tokens do Instagram renovados: %s", count)
        except Exception:
            logger.exception("Falha na renovação dos tokens do Instagram")
        await asyncio.sleep(INSTAGRAM_REFRESH_JOB_INTERVAL_HOURS * 3600)


async def _instagram_insights_loop() -> None:
    from app.services.instagram_insights import run_insights_cycle

    while True:
        try:
            async with AsyncSessionLocal() as db:
                count = await run_insights_cycle(db)
            if count:
                logger.info("Métricas do Instagram lidas: %s", count)
        except Exception:
            logger.exception("Falha ao ler as métricas do Instagram")
        await asyncio.sleep(INSTAGRAM_INSIGHTS_JOB_INTERVAL_HOURS * 3600)


async def _instagram_publish_loop() -> None:
    from app.services.instagram_publish import run_publish_cycle, wait_for_work

    while True:
        try:
            await run_publish_cycle(AsyncSessionLocal)
        except Exception:
            logger.exception("Falha no ciclo de publicação no Instagram")
        await wait_for_work(INSTAGRAM_PUBLISH_LOOP_SECONDS)


async def _media_probe_backfill() -> None:
    from app.services.media_probe import backfill_media_probes

    try:
        async with AsyncSessionLocal() as db:
            count = await backfill_media_probes(db)
        if count:
            logger.info("Medidas lidas de mídias antigas: %s", count)
    except Exception:
        logger.exception("Falha ao ler as medidas das mídias antigas")


@asynccontextmanager
async def lifespan(_: FastAPI):
    tasks = [
        asyncio.create_task(_instagram_token_refresh_loop()),
        asyncio.create_task(_media_probe_backfill()),
        asyncio.create_task(_instagram_publish_loop()),
        asyncio.create_task(_instagram_insights_loop()),
    ]
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Gad API", lifespan=lifespan)

app.include_router(agency_router, prefix="/agency", tags=["agency"])
app.include_router(audit_log_router, prefix="/audit-logs", tags=["audit"])
app.include_router(auth_router, prefix="/auth", tags=["auth"])
app.include_router(instagram_router, prefix="/instagram", tags=["instagram"])
app.include_router(me_router, prefix="/me", tags=["me"])
app.include_router(media_router, prefix="/media", tags=["media"])
app.include_router(post_router, prefix="/posts", tags=["posts"])
app.include_router(invite_token_router, prefix="/invite_token", tags=["invite_token"])
app.include_router(user_router, prefix="/users", tags=["users"])


app.add_exception_handler(RequestValidationError, request_validation_handler)
app.add_exception_handler(ResponseValidationError, response_validation_handler)
app.add_exception_handler(IntegrityError, integrity_error_handler)
app.add_exception_handler(CustomAppError, custom_error_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.app:app",
        host=get_env("HOST"),
        port=int(get_env("PORT")),
        reload=True,
    )

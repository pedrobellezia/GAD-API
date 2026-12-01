"""Leitura das medidas de uma mídia (dimensões, duração, fps, codecs).

Feita no upload e guardada na tabela `medias`. Com ela calculamos, sem abrir o
arquivo de novo, em quais usos do Instagram a mídia serve
(ver `app/utils/instagram_rules.py`).
"""

import asyncio
import logging
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import av
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import LOCAL_STORAGE_PATH
from app.models import Media, MediaType

logger = logging.getLogger(__name__)

# Orientações EXIF em que a foto está "deitada" e largura e altura se invertem
_EXIF_ORIENTATION = 0x0112
_ROTATED_ORIENTATIONS = {5, 6, 7, 8}


@dataclass
class MediaProbe:
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    fps: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    bitrate: int | None = None


def _probe_image(path: Path) -> MediaProbe:
    with Image.open(path) as image:
        width, height = image.size
        orientation = image.getexif().get(_EXIF_ORIENTATION)
    if orientation in _ROTATED_ORIENTATIONS:
        width, height = height, width
    return MediaProbe(width=width, height=height)


def _probe_video(path: Path) -> MediaProbe:
    with av.open(str(path)) as container:
        video = next((s for s in container.streams if s.type == "video"), None)
        if video is None:
            raise ValueError("O arquivo não tem uma faixa de vídeo")
        audio = next((s for s in container.streams if s.type == "audio"), None)

        duration = None
        if video.duration is not None and video.time_base is not None:
            duration = float(video.duration * video.time_base)
        elif container.duration is not None:
            duration = container.duration / av.time_base

        rate = video.average_rate or video.guessed_rate
        width = video.codec_context.width
        height = video.codec_context.height

        # Vídeo de celular costuma vir "deitado" com uma marca de rotação: a
        # rotação só aparece no quadro decodificado
        rotation = 0
        for frame in container.decode(video):
            rotation = int(getattr(frame, "rotation", 0) or 0)
            break
        if abs(rotation) % 180 == 90:
            width, height = height, width

        bitrate = container.bit_rate or None
        if not bitrate and duration:
            bitrate = int(path.stat().st_size * 8 / duration)

        return MediaProbe(
            width=width or None,
            height=height or None,
            duration_ms=int(duration * 1000) if duration else None,
            fps=round(float(rate), 3) if rate else None,
            video_codec=video.codec_context.name,
            audio_codec=audio.codec_context.name if audio else None,
            audio_sample_rate=audio.codec_context.sample_rate if audio else None,
            bitrate=bitrate,
        )


def probe_media_file(path: Path, media_type: MediaType) -> MediaProbe:
    """Lê as medidas. Lança exceção se o arquivo não puder ser lido."""
    if media_type == MediaType.video:
        return _probe_video(path)
    return _probe_image(path)


def apply_probe(media: Media, probe: MediaProbe) -> None:
    for field, value in asdict(probe).items():
        setattr(media, field, value)
    media.probed_at = datetime.now(UTC)


# Chave do pg_try_advisory_lock do backfill (evita rodar em dois workers)
BACKFILL_LOCK_KEY = 7_340_212
BACKFILL_BATCH = 50


async def backfill_media_probes(db: AsyncSession) -> int:
    """Lê as medidas das mídias enviadas antes deste recurso. Roda no startup.

    Mídia ilegível (arquivo sumiu ou corrompido) fica com as medidas nulas e
    `probed_at` preenchido, para não ser tentada de novo a cada startup.
    """
    locked = await db.scalar(
        text("SELECT pg_try_advisory_lock(:k)"), {"k": BACKFILL_LOCK_KEY}
    )
    if not locked:
        return 0
    done = 0
    try:
        while True:
            medias = list(
                await db.scalars(
                    select(Media)
                    .where(Media.probed_at.is_(None))
                    .order_by(Media.id)
                    .limit(BACKFILL_BATCH)
                )
            )
            if not medias:
                break
            for media in medias:
                path = LOCAL_STORAGE_PATH / media.filename
                try:
                    probe = await asyncio.to_thread(
                        probe_media_file, path, media.media_type
                    )
                except Exception:
                    logger.warning(
                        "Backfill: não foi possível ler a mídia %s", media.id
                    )
                    probe = MediaProbe()
                apply_probe(media, probe)
                done += 1
            await db.commit()
    finally:
        await db.execute(
            text("SELECT pg_advisory_unlock(:k)"), {"k": BACKFILL_LOCK_KEY}
        )
        await db.commit()
    return done

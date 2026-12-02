"""Regras do Instagram para cada uso de uma mídia, a partir das medidas guardadas.

Usos:
- ``feed``: imagem de um post com uma mídia só;
- ``carousel``: item de carrossel (imagem ou vídeo);
- ``reels``: vídeo do Reels;
- ``cover``: capa do Reels.

Fonte: documentação da Meta v27.0 (ig-user/media), lida em 2026-12-01. O que não é
documentado para vídeo de carrossel segue as regras do Reels. Formato do arquivo
(JPEG, sRGB, até 8 MB) não entra aqui: a versão enviada à Meta é convertida na
publicação. Mídia ainda sem medidas (antes do backfill) passa: não escondemos o que
não sabemos.
"""

from enum import StrEnum
from typing import Protocol

from app.models import MediaType


class MediaUse(StrEnum):
    feed = "feed"
    carousel = "carousel"
    reels = "reels"
    cover = "cover"


MEDIA_USE_LABELS = {
    MediaUse.feed: "o post",
    MediaUse.carousel: "o carrossel",
    MediaUse.reels: "o Reels",
    MediaUse.cover: "a capa do Reels",
}

# Proporção (largura / altura) de imagem no feed e no carrossel: de 9:16 a 1,91:1.
# Medido na API (v27.0, dez/2026), que vai além da documentação (4:5): a Meta
# aceitou até 0,5573 e recusou 0,5567 na vertical; aceitou 1,9286 e recusou 1,9320
# na horizontal (erro 36003/2207009, igual para item de carrossel). 9:16 e 3:4
# publicaram sem corte. Os limites ficam logo dentro dos medidos.
FEED_MIN_RATIO = 0.5575
FEED_MAX_RATIO = 1.92

REELS_MIN_SECONDS = 3
REELS_MAX_SECONDS = 15 * 60
REELS_MIN_FPS = 23
REELS_MAX_FPS = 60
REELS_MAX_WIDTH = 1920
REELS_MIN_RATIO = 0.01
REELS_MAX_RATIO = 10
REELS_MAX_BYTES = 300 * 1024 * 1024
REELS_MAX_BITRATE = 25_000_000
REELS_VIDEO_CODECS = {"h264", "hevc"}
REELS_AUDIO_CODECS = {"aac"}
REELS_MAX_SAMPLE_RATE = 48_000

_KNOWN_RATIOS = {
    "1:1": 1.0,
    "4:5": 0.8,
    "3:4": 0.75,
    "2:3": 2 / 3,
    "9:16": 9 / 16,
    "16:9": 16 / 9,
    "4:3": 4 / 3,
    "3:2": 1.5,
    "1,91:1": 1.91,
}


class ProbedMedia(Protocol):
    media_type: MediaType
    size_bytes: int
    width: int | None
    height: int | None
    duration_ms: int | None
    fps: float | None
    video_codec: str | None
    audio_codec: str | None
    audio_sample_rate: int | None
    bitrate: int | None


def _ratio_label(width: int, height: int) -> str:
    ratio = width / height
    for label, value in _KNOWN_RATIOS.items():
        # Folga pequena: 0,5567 (recusada) não pode virar "9:16" na mensagem
        if abs(ratio - value) < 0.005:
            return label
    return f"{ratio:.2f}".replace(".", ",") + ":1"


def _image_feed_issues(media: ProbedMedia) -> list[str]:
    if not media.width or not media.height:
        return []
    ratio = media.width / media.height
    if FEED_MIN_RATIO <= ratio <= FEED_MAX_RATIO:
        return []
    return [
        f"a proporção {_ratio_label(media.width, media.height)} não é aceita no "
        "feed, que aceita de 9:16 (vertical) a 1,91:1 (horizontal)"
    ]


def _video_issues(media: ProbedMedia) -> list[str]:
    issues: list[str] = []
    if media.duration_ms is not None:
        seconds = media.duration_ms / 1000
        if seconds < REELS_MIN_SECONDS:
            issues.append(
                f"o vídeo tem {seconds:.1f}s e o mínimo é 3s".replace(".", ",")
            )
        elif seconds > REELS_MAX_SECONDS:
            issues.append("o vídeo passa de 15 minutos")
    if media.fps is not None and not (
        REELS_MIN_FPS - 0.5 <= media.fps <= REELS_MAX_FPS + 0.5
    ):
        issues.append(f"o vídeo tem {round(media.fps)} fps e o aceito é de 23 a 60")
    if media.width and media.width > REELS_MAX_WIDTH:
        issues.append(
            f"a largura é de {media.width}px e o máximo é {REELS_MAX_WIDTH}px "
            "(exporte em 1080p)"
        )
    if media.width and media.height:
        ratio = media.width / media.height
        if not (REELS_MIN_RATIO <= ratio <= REELS_MAX_RATIO):
            issues.append(
                f"a proporção {_ratio_label(media.width, media.height)} não é aceita"
            )
    if media.video_codec and media.video_codec not in REELS_VIDEO_CODECS:
        issues.append(f"o codec de vídeo {media.video_codec} não é aceito (use H.264)")
    if media.audio_codec and media.audio_codec not in REELS_AUDIO_CODECS:
        issues.append(f"o codec de áudio {media.audio_codec} não é aceito (use AAC)")
    if media.audio_sample_rate and media.audio_sample_rate > REELS_MAX_SAMPLE_RATE:
        issues.append("o áudio passa de 48 kHz")
    if media.size_bytes > REELS_MAX_BYTES:
        issues.append("o vídeo passa de 300 MB")
    if media.bitrate and media.bitrate > REELS_MAX_BITRATE:
        issues.append(
            f"a taxa de bits é de {media.bitrate / 1_000_000:.0f} Mbps e o máximo é 25 Mbps"
        )
    return issues


def media_use_issues(media: ProbedMedia, use: MediaUse) -> list[str]:
    """Motivos pelos quais a mídia não serve para o uso (lista vazia: serve)."""
    is_video = media.media_type == MediaType.video
    if use == MediaUse.feed:
        if is_video:
            return ["um vídeo sozinho é publicado como Reels"]
        return _image_feed_issues(media)
    if use == MediaUse.carousel:
        return _video_issues(media) if is_video else _image_feed_issues(media)
    if use == MediaUse.reels:
        if not is_video:
            return ["o Reels precisa de um vídeo"]
        return _video_issues(media)
    # Capa: qualquer imagem (a Meta corta o centro em 9:16)
    return ["a capa precisa ser uma imagem"] if is_video else []


def compatible_uses(media: ProbedMedia) -> list[MediaUse]:
    return [use for use in MediaUse if not media_use_issues(media, use)]


def media_use_error(alias: str, media: ProbedMedia, use: MediaUse) -> str | None:
    """Mensagem de erro para o usuário, citando a mídia, ou None se ela serve."""
    issues = media_use_issues(media, use)
    if not issues:
        return None
    return f"A mídia '{alias}' não serve para {MEDIA_USE_LABELS[use]}: {'; '.join(issues)}."

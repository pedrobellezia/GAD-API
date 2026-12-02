from dataclasses import dataclass

import pytest

from app.exceptions import CustomAppError
from app.models import MediaType, PostFormat
from app.services.post import validate_post_format


@dataclass
class FakeMedia:
    alias: str
    media_type: MediaType
    width: int | None = None
    height: int | None = None
    size_bytes: int = 1_000_000
    duration_ms: int | None = None
    fps: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    bitrate: int | None = None


def image(alias, width=1080, height=1350):
    return FakeMedia(alias, MediaType.image, width, height)


def video(alias, **overrides):
    data = dict(width=1080, height=1920, duration_ms=10_000, fps=30, video_codec="h264")
    data.update(overrides)
    return FakeMedia(alias, MediaType.video, **data)


def test_draft_skips_instagram_rules():
    validate_post_format(PostFormat.feed, [image("Story", 1080, 2160)], complete=False)


def test_single_vertical_image_blocked_in_review():
    with pytest.raises(CustomAppError, match="'Story'"):
        validate_post_format(
            PostFormat.feed, [image("Story", 1080, 2160)], complete=True
        )


def test_carousel_checks_every_item():
    medias = [image("Capa"), video("Clipe"), image("Faixa", 3000, 1000)]
    with pytest.raises(CustomAppError, match="'Faixa'"):
        validate_post_format(PostFormat.feed, medias, complete=True)
    validate_post_format(PostFormat.feed, medias[:2], complete=True)


def test_reels_checks_video_and_cover():
    validate_post_format(
        PostFormat.reels,
        [video("Clipe")],
        complete=True,
        cover=image("Capa", 1080, 1920),
    )
    with pytest.raises(CustomAppError, match="'Curto'"):
        validate_post_format(
            PostFormat.reels, [video("Curto", duration_ms=2000)], complete=True
        )

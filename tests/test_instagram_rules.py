from dataclasses import dataclass

import pytest

from app.models import MediaType
from app.utils.instagram_rules import (
    MediaUse,
    compatible_uses,
    media_use_error,
    media_use_issues,
)


@dataclass
class FakeMedia:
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


def image(width, height):
    return FakeMedia(MediaType.image, width, height)


def video(**overrides):
    base = dict(
        width=1080,
        height=1920,
        duration_ms=15_000,
        fps=30,
        video_codec="h264",
        audio_codec="aac",
        audio_sample_rate=44_100,
        bitrate=8_000_000,
    )
    base.update(overrides)
    return FakeMedia(MediaType.video, **base)


@pytest.mark.parametrize(
    ("width", "height", "fits"),
    [
        (1080, 1350, True),  # 4:5
        (1080, 1080, True),  # 1:1
        (1200, 628, True),  # 1,91:1 arredondado
        (1080, 1440, True),  # 3:4
        (1080, 1620, True),  # 2:3
        (1080, 1920, True),  # 9:16
        (1080, 1929, True),  # logo acima do limite vertical (0,5599)
        (1080, 563, True),  # 1,918:1
        (1080, 1940, False),  # 0,5567: a Meta recusou
        (1080, 1950, False),  # mais alto que 9:16
        (1080, 559, False),  # 1,932:1: a Meta recusou
        (2000, 1000, False),  # 2:1
    ],
)
def test_image_ratio_in_feed(width, height, fits):
    media = image(width, height)
    assert (not media_use_issues(media, MediaUse.feed)) is fits
    assert (not media_use_issues(media, MediaUse.carousel)) is fits
    # Qualquer imagem serve de capa
    assert MediaUse.cover in compatible_uses(media)


def test_too_tall_image_only_fits_cover():
    assert compatible_uses(image(1080, 2160)) == [MediaUse.cover]


def test_valid_video_fits_reels_and_carousel():
    assert compatible_uses(video()) == [MediaUse.carousel, MediaUse.reels]


@pytest.mark.parametrize(
    "overrides",
    [
        {"duration_ms": 2_900},
        {"duration_ms": 15 * 60 * 1000 + 1000},
        {"fps": 61},
        {"fps": 15},
        {"width": 2160, "height": 3840},
        {"video_codec": "vp9"},
        {"audio_codec": "opus"},
        {"audio_sample_rate": 96_000},
        {"bitrate": 40_000_000},
    ],
)
def test_video_out_of_reels_rules(overrides):
    assert media_use_issues(video(**overrides), MediaUse.reels)


@pytest.mark.parametrize(
    "overrides",
    [
        {"duration_ms": 3_000},
        {"fps": 23.976},
        {"fps": 59.94},
        {"width": 1920, "height": 1080},
        {"video_codec": "hevc"},
        {"audio_codec": None, "audio_sample_rate": None},
    ],
)
def test_video_within_reels_rules(overrides):
    assert not media_use_issues(video(**overrides), MediaUse.reels)


def test_video_never_fits_feed_or_cover():
    uses = compatible_uses(video())
    assert MediaUse.feed not in uses
    assert MediaUse.cover not in uses


def test_unprobed_media_is_not_hidden():
    assert compatible_uses(FakeMedia(MediaType.image)) == [
        MediaUse.feed,
        MediaUse.carousel,
        MediaUse.cover,
    ]
    assert MediaUse.reels in compatible_uses(FakeMedia(MediaType.video))


def test_error_message_names_media_and_reason():
    message = media_use_error("Banner", image(1080, 2160), MediaUse.feed)
    assert message is not None
    assert "'Banner'" in message
    assert "9:16" in message
    assert media_use_error("Banner", image(1080, 1350), MediaUse.feed) is None

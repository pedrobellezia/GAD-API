from fractions import Fraction

import av
import pytest
from PIL import Image

from app.models import MediaType
from app.services.media_probe import probe_media_file


def test_probe_image(tmp_path):
    path = tmp_path / "a.png"
    Image.new("RGB", (1080, 1350), "white").save(path)
    probe = probe_media_file(path, MediaType.image)
    assert (probe.width, probe.height) == (1080, 1350)
    assert probe.duration_ms is None


def test_probe_image_with_exif_rotation(tmp_path):
    path = tmp_path / "a.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # girada 90°: a foto "em pé" está gravada deitada
    Image.new("RGB", (1920, 1080), "white").save(path, exif=exif)
    probe = probe_media_file(path, MediaType.image)
    assert (probe.width, probe.height) == (1080, 1920)


def _write_video(path, width, height, fps, seconds, *, audio=True):
    with av.open(str(path), "w") as container:
        stream = container.add_stream("h264", rate=fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        audio_stream = None
        if audio:
            audio_stream = container.add_stream("aac", rate=44_100)
        image = Image.new("RGB", (width, height), "black")
        for i in range(int(fps * seconds)):
            frame = av.VideoFrame.from_image(image)
            frame.pts = i
            frame.time_base = Fraction(1, fps)
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
        if audio_stream is not None:
            samples = 1024
            total = int(44_100 * seconds)
            for start in range(0, total, samples):
                frame = av.AudioFrame(format="fltp", layout="mono", samples=samples)
                frame.planes[0].update(bytes(samples * 4))
                frame.sample_rate = 44_100
                frame.pts = start
                for packet in audio_stream.encode(frame):
                    container.mux(packet)
            for packet in audio_stream.encode():
                container.mux(packet)


@pytest.mark.parametrize("audio", [True, False])
def test_probe_video(tmp_path, audio):
    path = tmp_path / "v.mp4"
    _write_video(path, 360, 640, 30, 2, audio=audio)
    probe = probe_media_file(path, MediaType.video)
    assert (probe.width, probe.height) == (360, 640)
    assert probe.fps == pytest.approx(30, abs=0.5)
    assert probe.duration_ms == pytest.approx(2000, abs=150)
    assert probe.video_codec == "h264"
    assert probe.audio_codec == ("aac" if audio else None)
    assert probe.bitrate


def test_probe_rejects_broken_file(tmp_path):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"not a video")
    with pytest.raises(av.error.InvalidDataError):
        probe_media_file(path, MediaType.video)

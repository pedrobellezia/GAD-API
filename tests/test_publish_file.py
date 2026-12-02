from fractions import Fraction

import av
from PIL import Image

from app.models import Media, MediaType
from app.services import publish_file
from app.services.publish_file import (
    moov_before_mdat,
    prepare_publish_file,
    render_publish_image,
)


def test_png_with_alpha_becomes_jpeg(tmp_path):
    source = tmp_path / "a.png"
    Image.new("RGBA", (2000, 1600), (255, 0, 0, 0)).save(source)
    target = tmp_path / "a.jpg"
    render_publish_image(source, target)
    with Image.open(target) as image:
        assert image.format == "JPEG"
        assert image.mode == "RGB"
        # Largura acima de 1440 é reduzida mantendo a proporção
        assert image.size == (1440, 1152)
        # Transparência vira fundo branco
        assert image.getpixel((10, 10)) == (255, 255, 255)


def _write_mp4(path):
    with av.open(str(path), "w") as container:
        stream = container.add_stream("h264", rate=30)
        stream.width, stream.height, stream.pix_fmt = 320, 240, "yuv420p"
        image = Image.new("RGB", (320, 240), "black")
        for i in range(30):
            frame = av.VideoFrame.from_image(image)
            frame.pts, frame.time_base = i, Fraction(1, 30)
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def test_video_gets_moov_at_start(tmp_path, monkeypatch):
    monkeypatch.setattr(publish_file, "PUBLISH_DIR", tmp_path / "publish")
    source = tmp_path / "v.mp4"
    _write_mp4(source)
    # O muxer padrão grava o índice no fim, como muitos editores
    assert not moov_before_mdat(source)
    media = Media(filename="v.mp4", media_type=MediaType.video)
    target = prepare_publish_file(media, source)
    assert target.suffix == ".mp4"
    assert moov_before_mdat(target)
    with av.open(str(target)) as container:
        assert container.streams.video[0].codec_context.name == "h264"
        assert container.streams.video[0].frames in (0, 30)

"""Versão de cada mídia que vai para a Meta.

- Imagem: JPEG sRGB de até 8 MB e no máximo 1440px de largura (a Meta só aceita
  JPEG e reduz acima disso).
- Vídeo: o original, com o índice (moov) no início. Se precisar, é remontado
  sem recodificar (cópia dos fluxos), o que não perde qualidade.

Os arquivos ficam em LOCAL_STORAGE/publish/ e são gerados pelo worker antes de
criar o container; a rota pública só entrega.
"""

import io
import logging
import os
import shutil
import struct
from pathlib import Path
from uuid import uuid4

import av
from PIL import Image, ImageCms, ImageOps

from app.core.config import LOCAL_STORAGE_PATH
from app.models import Media, MediaType

logger = logging.getLogger(__name__)

PUBLISH_DIR = LOCAL_STORAGE_PATH / "publish"
IMAGE_MAX_BYTES = 8 * 1024 * 1024
IMAGE_MAX_WIDTH = 1440
JPEG_QUALITIES = (92, 85, 78, 70, 60)
_SRGB = ImageCms.createProfile("sRGB")


def get_publish_path(media: Media) -> Path:
    suffix = ".mp4" if media.media_type == MediaType.video else ".jpg"
    root = PUBLISH_DIR.resolve()
    path = (root / f"{Path(media.filename).stem}{suffix}").resolve()
    if path.parent != root:
        raise ValueError("Caminho de publicação inválido")
    return path


def _to_srgb(image: Image.Image) -> Image.Image:
    icc = image.info.get("icc_profile")
    if not icc:
        return image
    try:
        source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        mode = "RGBA" if image.mode in ("RGBA", "LA", "PA") else "RGB"
        return ImageCms.profileToProfile(
            image.convert(mode), source, _SRGB, outputMode=mode
        )
    except Exception:
        logger.warning("Perfil de cor inválido; usando a imagem como está")
        return image


def _flatten(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def render_publish_image(source: Path, target: Path) -> None:
    with Image.open(source) as original:
        image = ImageOps.exif_transpose(original)
        image.load()
        image = _flatten(_to_srgb(image))
    if image.width > IMAGE_MAX_WIDTH:
        height = round(image.height * IMAGE_MAX_WIDTH / image.width)
        image = image.resize((IMAGE_MAX_WIDTH, height), Image.Resampling.LANCZOS)
    data = b""
    for quality in JPEG_QUALITIES:
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality, optimize=True)
        data = buffer.getvalue()
        if len(data) <= IMAGE_MAX_BYTES:
            break
    if len(data) > IMAGE_MAX_BYTES:
        raise ValueError("Não foi possível deixar a imagem com até 8 MB")
    _write_atomic(target, data)


def moov_before_mdat(path: Path) -> bool:
    """Lê só os cabeçalhos das caixas de primeiro nível do MP4."""
    with path.open("rb") as handle:
        while True:
            header = handle.read(8)
            if len(header) < 8:
                return False
            size, kind = struct.unpack(">I4s", header)
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            if size == 1:
                size = struct.unpack(">Q", handle.read(8))[0]
                handle.seek(size - 16, os.SEEK_CUR)
            elif size == 0:
                return False
            else:
                handle.seek(size - 8, os.SEEK_CUR)


def remux_faststart(source: Path, target: Path) -> None:
    tmp = target.with_name(f".{target.stem}.{uuid4().hex}.mp4")
    try:
        with (
            av.open(str(source)) as inp,
            av.open(
                str(tmp), "w", format="mp4", options={"movflags": "faststart"}
            ) as out,
        ):
            streams = [s for s in inp.streams if s.type in ("video", "audio")]
            mapping = {s.index: out.add_stream_from_template(s) for s in streams}
            for packet in inp.demux(streams):
                if packet.dts is None:
                    continue
                packet.stream = mapping[packet.stream.index]
                out.mux(packet)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _write_atomic(target: Path, data: bytes) -> None:
    tmp = target.with_name(f".{target.stem}.{uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def prepare_publish_file(media: Media, source: Path) -> Path:
    """Gera (se ainda não existe) e devolve o arquivo que a Meta vai baixar."""
    PUBLISH_DIR.mkdir(parents=True, exist_ok=True)
    target = get_publish_path(media)
    if target.is_file():
        return target
    if media.media_type == MediaType.image:
        render_publish_image(source, target)
    elif moov_before_mdat(source):
        # Já está pronto: um link evita duplicar o arquivo no disco
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
    else:
        remux_faststart(source, target)
    return target


def remove_publish_file(media: Media) -> None:
    try:
        get_publish_path(media).unlink(missing_ok=True)
    except Exception:
        logger.warning("Falha ao remover o arquivo de publicação de %s", media.id)

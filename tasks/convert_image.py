"""Pictures: Pillow for the common formats, plus HEIC (pillow-heif), camera RAW (rawpy), SVG (Qt) and FFmpeg
for the rare ones. Animations stay animated in GIF, WebP and PNG; PDF and TIFF keep every page."""
from __future__ import annotations

import io
import tempfile
from pathlib import Path

from core.errors import ToolFailedError
from tasks.formats import FFMPEG_IMAGE_EXTS, RAW_EXTS, canonical, ext_of

QUALITY = {"high": 95, "balanced": 85, "small": 65}
AVIF_QUALITY = {"high": 85, "balanced": 65, "small": 45}
SIZES = (4096, 2560, 1920, 1280, 800)  # longest side; pictures are never enlarged
_ANIMATED = ("gif", "webp", "png")
_PAGED = ("pdf", "tiff")
_NO_ALPHA = ("jpg", "bmp", "ppm", "pdf")
_PIL_NAME = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "avif": "AVIF", "heic": "HEIF", "gif": "GIF",
             "tiff": "TIFF", "bmp": "BMP", "ico": "ICO", "icns": "ICNS", "pdf": "PDF", "jp2": "JPEG2000",
             "tga": "TGA", "dds": "DDS", "ppm": "PPM", "qoi": "QOI"}


def open_image(path: Path):
    """The picture as a Pillow image, whatever program made it."""
    from PIL import Image
    ext = ext_of(path)
    if ext in RAW_EXTS:
        import rawpy
        with rawpy.imread(str(path)) as raw:
            return Image.fromarray(raw.postprocess(use_camera_wb=True))
    if ext == "svg":
        return _render_svg(path)
    if ext in FFMPEG_IMAGE_EXTS:
        return _decode_with_ffmpeg(path)
    _register_heif()
    image = Image.open(path)
    if ext == "icns":  # the largest picture inside; sizes are (width, height, scale)
        return image.icns.getimage(max(image.info["sizes"], key=lambda s: s[0] * s[2]))
    if ext == "ico" and image.info.get("sizes"):
        image.size = max(image.info["sizes"])
    return image


def _register_heif() -> None:
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:
        pass


def _render_svg(path: Path):
    """Draw an SVG at a useful size: its own, but at least 1024 px on the longest side."""
    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice, QSize
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(str(path))
    size = renderer.defaultSize()
    if not renderer.isValid() or size.isEmpty():
        raise ToolFailedError("เปิดไฟล์ SVG นี้ไม่ได้ ไฟล์อาจเสียหาย")
    scale = min(max(1024 / max(size.width(), size.height()), 1.0), 64)
    longest = max(size.width(), size.height()) * scale
    if longest > 8192:
        scale *= 8192 / longest
    image = QImage(QSize(max(round(size.width() * scale), 1), max(round(size.height() * scale), 1)),
                   QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    result = Image.open(io.BytesIO(bytes(buffer.data())))
    result.load()
    return result


def _decode_with_ffmpeg(path: Path):
    from PIL import Image

    from core.ffmpeg import run_ffmpeg
    with tempfile.TemporaryDirectory(prefix="cliphub-image-") as folder:
        png = Path(folder) / "frame.png"
        run_ffmpeg(["-i", str(path), "-frames:v", "1", "-f", "image2", str(png)], duration=0)
        result = Image.open(png)
        result.load()
        return result


def _prepare(image, target: str, max_side: int | None):
    from PIL import Image, ImageOps
    image = ImageOps.exif_transpose(image)  # phone photos carry their rotation as a note
    if image.mode.startswith("I;16") or image.mode in ("I", "F"):
        image = _to_8bit(image)
    has_alpha = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
    if has_alpha and target in _NO_ALPHA:
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, "white")
        flat.paste(rgba, mask=rgba.getchannel("A"))
        image = flat
    elif has_alpha:
        image = image.convert("RGBA")
    elif image.mode not in ("RGB", "L") or target in ("ico", "icns", "dds", "qoi", "heic", "avif"):
        image = image.convert("RGB")
    limit = min(max_side or 10**9, {"ico": 256, "icns": 1024}.get(target, 10**9))
    if max(image.size) > limit:
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    if target in ("ico", "icns"):  # icons are square
        side = max(image.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        square.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
        image = square if target == "ico" else square.resize((1024, 1024), Image.Resampling.LANCZOS)
    return image


def _to_8bit(image):
    """16-bit and floating-point greys, stretched over the range they use."""
    from PIL import Image
    low, high = image.getextrema()
    if image.mode.startswith("I;16"):
        low, high = 0, 65535
    scale = 255 / ((high - low) or 1)
    wide = image.convert("F")
    return Image.eval(wide, lambda v: v * scale - low * scale).convert("L")


def _save_options(target: str, quality: str) -> dict:
    if target in ("jpg", "webp", "heic"):
        options: dict = {"quality": QUALITY[quality]}
        if target == "jpg":
            options.update(optimize=True, progressive=True, subsampling=0 if quality == "high" else 2)
        return options
    return {
        "avif": {"quality": AVIF_QUALITY[quality]},
        "png": {"optimize": True},
        "tiff": {"compression": "tiff_deflate"},
        "jp2": {"quality_mode": "rates", "quality_layers": [{"high": 8, "balanced": 20, "small": 40}[quality]],
                "irreversible": True},
        "pdf": {"resolution": 150.0, "quality": QUALITY[quality]},
        "ico": {"sizes": [(s, s) for s in (16, 24, 32, 48, 64, 128, 256)]},
    }.get(target, {})


def convert_image(source: Path, output: Path, target: str, quality: str = "high", max_side: int | None = None,
                  progress=lambda _f: None, check=lambda: None) -> None:
    from PIL import Image, ImageSequence
    if target == "heic":
        try:
            import pillow_heif  # noqa: F401
        except ImportError as exc:
            raise ToolFailedError("ClipHUB ชุดนี้ไม่มีตัวเขียนไฟล์ HEIC") from exc
    image = open_image(source)
    check()
    count = getattr(image, "n_frames", 1)
    keep_all = count > 1 and (target in _ANIMATED or target in _PAGED) and canonical(ext_of(source)) != "psd"
    if keep_all:
        frames, durations = [], []
        for index, frame in enumerate(ImageSequence.Iterator(image)):
            check()
            durations.append(frame.info.get("duration", 100) or 100)
            frames.append(_prepare(frame.copy(), target, max_side))
            progress(0.8 * (index + 1) / count)
    else:
        image.load()
        frames, durations = [_prepare(image, target, max_side)], []
        progress(0.5)
    options = _save_options(target, quality)
    first = frames[0]
    icc = image.info.get("icc_profile")
    if icc and target in ("jpg", "png", "webp", "avif", "tiff", "heic") and image.mode in ("RGB", "RGBA", "P"):
        options["icc_profile"] = icc  # without it wide-gamut phone photos look washed out
    if len(frames) > 1:
        options.update(save_all=True, append_images=frames[1:])
        if target in _ANIMATED:
            options.update(duration=durations, loop=image.info.get("loop", 0))
        if target == "gif":
            options["disposal"] = 2
    if target == "gif" and first.mode == "RGB":
        frames[0] = first = first.convert("P", palette=Image.Palette.ADAPTIVE)
    check()
    first.save(output, _PIL_NAME[target], **options)
    progress(1.0)


def describe_image(path: Path) -> dict:
    """What the file card shows. Reads only the header where the format allows it."""
    from PIL import Image
    ext = ext_of(path)
    if ext in RAW_EXTS:
        import rawpy
        with rawpy.imread(str(path)) as raw:
            return {"dimensions": (raw.sizes.width, raw.sizes.height), "frames": 1, "alpha": False}
    if ext == "svg":
        from PySide6.QtSvg import QSvgRenderer
        size = QSvgRenderer(str(path)).defaultSize()
        if size.isEmpty():
            raise ToolFailedError("เปิดไฟล์ SVG นี้ไม่ได้ ไฟล์อาจเสียหาย")
        return {"dimensions": (size.width(), size.height()), "frames": 1, "alpha": True}
    if ext in FFMPEG_IMAGE_EXTS:
        image = _decode_with_ffmpeg(path)
    else:
        _register_heif()
        image = Image.open(path)
    alpha = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
    return {"dimensions": image.size, "frames": getattr(image, "n_frames", 1), "alpha": alpha}

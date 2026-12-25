"""Convert any file that is not video or audio: picks the engine for its category and runs it as a queue job.

Video and audio go through tasks.converter, which has codecs and GPU encoding.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import ClassVar

from core.base_task import BaseMediaTask
from core.errors import ClipHubError, InputError, ToolFailedError
from core.ffmpeg import run_ffmpeg
from tasks.formats import canonical, category_of, ext_of, targets_for

QUALITIES = ("high", "balanced", "small")


class FileConvertTask(BaseMediaTask):
    kind: ClassVar[str] = "convert"
    title: ClassVar[str] = "แปลงไฟล์"

    def __init__(self, input_path: str, output_path: str, target: str, quality: str = "high",
                 max_side: int | None = None) -> None:
        super().__init__(input_path, output_path)
        self.target, self.quality, self.max_side = target, quality, max_side
        self.category = category_of(input_path)
        self.display_name = Path(input_path).name

    def summary(self) -> str:
        source = ext_of(self.input_path).upper() or "?"
        return f"{self.category.name} · {source} → {self.target.removesuffix('-pages').upper()}"

    def validate(self) -> None:
        super().validate()
        if self.quality not in QUALITIES:
            raise InputError(f"ไม่รู้จักระดับคุณภาพ: {self.quality}")
        if self.target not in {t.key for t in targets_for(self.input_path)}:
            raise InputError(f"แปลง .{ext_of(self.input_path)} เป็น .{self.target} ไม่ได้")
        if Path(self.input_path).resolve() == Path(self.output_path).resolve():
            raise InputError("ไฟล์ปลายทางซ้ำกับไฟล์ต้นทาง ระบบไม่เขียนทับต้นฉบับ")

    def process(self) -> Path:
        source, partial = Path(self.input_path), self.partial_output()
        self.report_progress(1, "กำลังแปลงไฟล์")

        def progress(fraction: float) -> None:
            self.report_progress(max(1, min(99, fraction * 100)), "กำลังแปลงไฟล์")

        try:
            self._convert(source, partial, progress)
        except (ClipHubError, MemoryError):
            raise
        except ImportError as exc:
            raise ToolFailedError(f"ClipHUB ชุดนี้ไม่มีส่วนที่ใช้แปลงไฟล์นี้: {exc.name}") from exc
        except Exception as exc:
            raise ToolFailedError(f"แปลงไฟล์นี้ไม่ได้: {exc}") from exc
        self.check_cancelled()
        if not partial.is_file():
            raise ToolFailedError("แปลงไฟล์นี้ไม่ได้: ไม่มีผลลัพธ์")
        try:
            partial.replace(self.output_path)
        except OSError as exc:
            raise ToolFailedError(f"บันทึกไฟล์ปลายทางไม่สำเร็จ: {exc}") from exc
        return Path(self.output_path)

    def _convert(self, source: Path, partial: Path, progress) -> None:
        kind, check = self.category.key, self.check_cancelled
        if kind == "image":
            from tasks.convert_image import convert_image
            convert_image(source, partial, self.target, self.quality, self.max_side, progress, check)
        elif kind == "document":
            from tasks.convert_document import convert_document
            convert_document(source, partial, self.target, self.quality, progress, check, self.is_cancel_requested)
        elif kind == "data":
            from tasks.convert_data import convert_data
            convert_data(source, partial, self.target, progress, check, self.is_cancel_requested)
        elif kind in ("archive", "other"):
            from tasks.convert_archive import convert_archive
            convert_archive(source, partial, self.target, progress, check)
        elif kind == "subtitle":
            convert_subtitle(source, partial, self.target, self.is_cancel_requested)
        elif kind == "font":
            convert_font(source, partial, self.target)
        else:
            raise InputError(f"รูปแบบ .{ext_of(source)} ไม่รองรับ")


def convert_subtitle(source: Path, output: Path, target: str, is_cancelled=lambda: False) -> None:
    import tempfile

    from tasks.convert_document import read_text
    with tempfile.TemporaryDirectory(prefix="cliphub-sub-") as folder:
        # FFmpeg wants UTF-8, and old Thai subtitles are often in the Windows code page.
        clean = Path(folder) / f"source.{canonical(ext_of(source))}"
        clean.write_text("\n".join(read_text(source).splitlines()) + "\n", encoding="utf-8", newline="\n")
        made = Path(folder) / f"result.{'srt' if target == 'txt' else target}"
        muxer = {"txt": "srt", "vtt": "webvtt"}.get(target, target)
        run_ffmpeg(["-i", str(clean), "-f", muxer, str(made)], duration=0, is_cancelled=is_cancelled)
        text = made.read_text(encoding="utf-8")
        if not re.search(r"\d:\d\d[.,]\d+ *(-->|,)", text):  # FFmpeg writes an empty file for what it can't read
            raise ToolFailedError("ไม่พบคำบรรยายในไฟล์นี้")
        if target == "txt":
            cues = [block.split("\n", 2)[2] for block in re.split(r"\n\s*\n", text.strip()) if block.count("\n") >= 2]
            text = "\n".join(re.sub(r"<[^>]+>|\{\\[^}]*\}", "", cue).strip() for cue in cues) + "\n"
        output.write_text(text, encoding="utf-8")


def convert_font(source: Path, output: Path, target: str) -> None:
    from fontTools.ttLib import TTFont
    with TTFont(source) as font:
        font.flavor = target if target in ("woff", "woff2") else None
        font.save(output)

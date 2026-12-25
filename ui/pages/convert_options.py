"""Parts of the convert page for files that are not video or audio: the category tiles shown before a file is
chosen, the grid of formats, and the options card."""
from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListView, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from core.errors import ClipHubError
from core.ffmpeg import probe_media
from core.naming import safe_filename, strip_extension, unique_path
from tasks.convert_document import PAGE_DPI
from tasks.convert_image import SIZES
from tasks.file_converter import QUALITIES, FileConvertTask
from tasks.formats import (
    CATEGORIES, LOSSY_IMAGES, MEDIA, Category, Target, canonical, category, category_of, ext_of,
    method_note, missing_program_note, stem_of, targets_for,
)
from ui import theme
from ui.widgets import NameField, Segmented, card, fade_in, field_label, label

DAMAGED = "เปิดไฟล์นี้ไม่ได้ ไฟล์อาจเสียหาย หรือข้างในไม่ตรงกับนามสกุล"
QUALITY_NAMES = {"high": "คุณภาพสูง", "balanced": "สมดุล", "small": "ไฟล์เล็ก"}


class FormatGrid(QWidget):
    """Formats as equal buttons that wrap to the width. Same `add` / `group` as Segmented."""

    HEIGHT, GAP = 38, 8

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(self.GAP)
        self._columns = 0

    def add(self, text: str, button_id: int, tooltip: str = "") -> QPushButton:
        button = QPushButton(text)
        button.setProperty("chip", True)
        button.setCheckable(True)
        button.setFixedHeight(self.HEIGHT)
        button.setMinimumWidth(1)  # the grid decides the width
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if tooltip:
            button.setToolTip(tooltip)
        self.group.addButton(button, button_id)
        self._columns = 0
        self._arrange()
        return button

    def clear(self) -> None:
        for button in list(self.group.buttons()):
            self.group.removeButton(button)
            self._grid.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._columns = 0

    def _arrange(self) -> None:
        buttons = sorted(self.group.buttons(), key=self.group.id)
        if not buttons:
            return
        widest = max(max(b.sizeHint().width() for b in buttons), 74)
        columns = max(1, min((self.width() + self.GAP) // (widest + self.GAP), 6))
        if columns == self._columns:
            return
        for old in range(max(self._columns, columns, self._grid.columnCount())):
            self._grid.setColumnStretch(old, 1 if old < columns else 0)
        self._columns = columns
        for index, button in enumerate(buttons):
            self._grid.addWidget(button, *divmod(index, columns))
        rows = -(-len(buttons) // columns)
        self.setFixedHeight(rows * self.HEIGHT + (rows - 1) * self.GAP)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._arrange()


class CategoryTile(QFrame):
    """One kind of file ClipHUB converts. Click it to pick a file of that kind."""

    clicked = Signal(str)

    def __init__(self, item: Category) -> None:
        super().__init__()
        self.setObjectName("CategoryTile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(item.name)
        self._key, self._icon_name = item.key, item.icon
        self._icon = QLabel()
        self._icon.setObjectName("CategoryIcon")
        self._icon.setFixedSize(38, 38)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(label(item.name, "CategoryName"))
        examples = label(item.examples, "CategoryFormats", wrap=True)
        examples.setMinimumWidth(1)
        texts.addWidget(examples)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 11, 10, 11)
        row.setSpacing(11)
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addLayout(texts, 1)
        theme.on_change(self._refresh_icon)

    def _refresh_icon(self) -> None:
        self._icon.setPixmap(theme.icon_pixmap(self._icon_name, theme.hex_color("accent"), 20, 1.9))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self._key)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self._key)
        else:
            super().keyPressEvent(event)


class CategoryGrid(QWidget):
    chosen = Signal(str)  # category key

    def __init__(self) -> None:
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(10)
        self._columns = 0
        self._tiles = [CategoryTile(item) for item in CATEGORIES]
        for tile in self._tiles:
            tile.clicked.connect(self.chosen)
        self._arrange(4)

    def _arrange(self, columns: int) -> None:
        if columns == self._columns:
            return
        self._columns = columns
        for index in range(4):
            self._grid.setColumnStretch(index, 1 if index < columns else 0)
        for index, tile in enumerate(self._tiles):
            self._grid.addWidget(tile, *divmod(index, columns))

    def minimumSizeHint(self):  # noqa: N802 (Qt API)
        hint = super().minimumSizeHint()
        hint.setWidth(280)  # narrower windows get fewer columns, not clipped tiles
        return hint

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._arrange(4 if self.width() >= 880 else 2)


def file_filter(key: str = "") -> str:
    """Filter text for the file dialog, starting at one category."""
    def line(item: Category) -> str:
        return f"{item.name} ({' '.join(f'*.{e}' for e in sorted(item.inputs))})"

    chosen = [line(category(key))] if key else []
    return ";;".join([*chosen, "ทุกไฟล์ (*)", *[line(c) for c in CATEGORIES if c.key != key]])


# --- reading the file ------------------------------------------------------------------------------------
class FileProbe(QThread):
    """Reads what the page shows about any file, off the GUI thread."""

    probed = Signal(int, object)  # serial, {"kind", "media", "tiles", "targets", "error"}

    def __init__(self, serial: int, path: str) -> None:
        super().__init__()
        self._serial, self._path = serial, path

    def run(self) -> None:
        result: dict = {"kind": category_of(self._path).key, "media": None, "tiles": {}, "targets": [], "error": None}
        try:
            size = Path(self._path).stat().st_size
            if not size:
                raise ClipHubError("ไฟล์นี้ว่างเปล่า ไม่มีข้อมูลให้แปลง")
            if result["kind"] in MEDIA:
                result["media"] = self._media(size)
            elif result["kind"] == "other" and (media := self._maybe_media(size)):
                result.update(media=media, kind="video" if media["video"] else "audio")
            else:
                result["tiles"] = {"size": size, **self._describe(result["kind"])}
                result["targets"] = targets_for(self._path)
                if not result["targets"]:
                    raise ClipHubError(missing_program_note(self._path))
        except ClipHubError as exc:
            result["error"] = str(exc)
        except OSError as exc:
            # Pillow's "cannot identify image file" is an OSError without a system message
            result["error"] = f"อ่านไฟล์ไม่ได้: {exc.strerror}" if exc.strerror else DAMAGED
        except Exception:  # Pillow, rawpy and others each have their own errors for a damaged file
            result["error"] = DAMAGED
        self.probed.emit(self._serial, result)

    def _media(self, size: int) -> dict:
        info = probe_media(self._path)
        info["size"] = info["size"] or size
        if info["video"] is None and info["audio"] is None:
            raise ClipHubError("ไฟล์นี้ไม่มีภาพหรือเสียงให้แปลง")
        return info

    def _maybe_media(self, size: int) -> dict | None:
        """An unknown extension may still be a clip FFmpeg can read."""
        try:
            info = self._media(size)
        except ClipHubError:
            return None
        text_art = (info["video"] or {}).get("codec") == "ansi"  # FFmpeg "plays" any text file
        return info if info["duration"] > 0 and not text_art else None

    def _describe(self, kind: str) -> dict:
        path = Path(self._path)
        if kind == "image":
            from tasks.convert_image import describe_image
            return describe_image(path)
        if kind == "archive":
            from tasks.convert_archive import describe_archive
            return describe_archive(path)
        if ext_of(path) == "pdf":
            from tasks.convert_document import open_pdf
            pdf = open_pdf(path)
            pages = pdf.pageCount()
            pdf.close()
            return {"pages": pages}
        return {}


# --- options -----------------------------------------------------------------------------------------------
class FileOptions(QWidget):
    """What to turn the file into, how good, and its name."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._path = ""
        self._targets: list[Target] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, layout = card(spacing=8, margins=(22, 16, 22, 18))
        outer.addWidget(frame)
        layout.addWidget(field_label("แปลงเป็น"))
        self.formats = FormatGrid()
        self.formats.group.idToggled.connect(lambda _i, on: on and self._on_target())
        layout.addWidget(self.formats)
        self.tip = label("", "Note", wrap=True)
        layout.addWidget(self.tip)

        self.quality_box = QWidget()
        box = QVBoxLayout(self.quality_box)
        box.setContentsMargins(0, 6, 0, 0)
        box.setSpacing(8)
        self.quality_title = field_label("คุณภาพ")
        box.addWidget(self.quality_title)
        self.quality = Segmented()
        self.quality.setFixedHeight(theme.CONTROL_HEIGHT)
        for index, key in enumerate(QUALITIES):
            self.quality.add(QUALITY_NAMES[key], index)
        self.quality.group.button(0).setChecked(True)
        self.quality.group.idToggled.connect(lambda _i, on: on and self.changed.emit())
        box.addWidget(self.quality)
        layout.addWidget(self.quality_box)

        self.size_box = QWidget()
        box = QVBoxLayout(self.size_box)
        box.setContentsMargins(0, 6, 0, 0)
        box.setSpacing(8)
        box.addWidget(field_label("ขนาดภาพ"))
        self.size_combo = QComboBox()
        self.size_combo.setView(QListView())
        self.size_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.size_combo.addItem("ขนาดเดิม", None)
        for side in SIZES:
            self.size_combo.addItem(f"ด้านยาวไม่เกิน {side} px", side)
        self.size_combo.currentIndexChanged.connect(lambda _i: self.changed.emit())
        box.addWidget(self.size_combo)
        layout.addWidget(self.size_box)

        layout.addSpacing(6)
        layout.addWidget(field_label("ชื่อไฟล์"))
        self.name_field = NameField()
        self.name_field.changed.connect(self.changed)
        layout.addWidget(self.name_field)

    def set_file(self, path: str, targets: list[Target]) -> None:
        previous = self.target().key if self._targets else ""
        same_kind = bool(self._path) and category_of(path).key == category_of(self._path).key
        self._path, self._targets = path, targets
        self.name_field.edited = False
        self.formats.clear()
        for index, target in enumerate(targets):
            self.formats.add(target.label, index, target.tip)
        keep = next((i for i, t in enumerate(targets) if same_kind and t.key == previous), 0)
        self.formats.group.button(keep).setChecked(True)

    def target(self) -> Target:
        return self._targets[max(self.formats.group.checkedId(), 0)]

    def _on_target(self) -> None:
        target, kind = self.target(), category_of(self._path).key
        note = method_note(self._path, target.key)
        text = "\n".join(filter(None, (target.tip, note)))
        if text != self.tip.text() and self.isVisible():
            fade_in(self.tip, 180)
        self.tip.setText(text)
        self.tip.setVisible(bool(text))
        pages = target.key.endswith("-pages")
        self.quality_title.setText("ความคมชัด" if pages else "คุณภาพ")
        for index, key in enumerate(QUALITIES):
            self.quality.group.button(index).setText(f"{PAGE_DPI[key]} dpi" if pages else QUALITY_NAMES[key])
        self.quality_box.setVisible(pages or (kind == "image" and target.key in LOSSY_IMAGES))
        self.size_box.setVisible(kind == "image" and target.key not in ("ico", "icns"))
        self.changed.emit()

    def refresh_name(self, reserved: Collection[Path]) -> None:
        target = self.target()
        self.name_field.set_extension(target.extension)
        self.name_field.set_default(unique_path(Path(self._path).parent, f"{stem_of(self._path)}_converted",
                                                target.extension, reserved).stem.removesuffix(".tar"))

    def summary(self) -> str:
        target, parts = self.target(), []
        if not self.quality_box.isHidden():
            parts.append(self.quality.group.checkedButton().text())
        if not self.size_box.isHidden() and self.size_combo.currentData():
            parts.append(f"{self.size_combo.currentData()} px")
        source = canonical(ext_of(self._path)).upper() or "?"
        return " · ".join([f"{source} → {target.key.split('-')[0].upper()}", *parts])

    def build_task(self, reserved: Collection[Path]) -> FileConvertTask:
        target = self.target()
        stem = safe_filename(strip_extension(self.name_field.name(), target.extension)) or stem_of(self._path)
        output = unique_path(Path(self._path).parent, stem, target.extension, reserved)
        return FileConvertTask(
            self._path, str(output), target.key, QUALITIES[max(self.quality.group.checkedId(), 0)],
            None if self.size_box.isHidden() else self.size_combo.currentData())

"""What the converter knows: categories of files, and what each file can become.

A file only changes into formats of its own category. Formats that need another program (Microsoft Office or
LibreOffice) are listed only when that program is on the computer, so every choice shown really works.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from core import office

COMPOUND = ("tar.gz", "tar.bz2", "tar.xz")

RAW_EXTS = {"cr2", "cr3", "nef", "nrw", "arw", "dng", "orf", "rw2", "raf", "pef", "srw"}
FFMPEG_IMAGE_EXTS = {"exr", "hdr", "jxl", "dpx"}
VIDEO_EXTS = {"mp4", "mkv", "avi", "mov", "webm", "m4v", "flv", "wmv", "ts", "mts", "m2ts", "3gp", "3g2", "mpg",
              "mpeg", "vob", "ogv", "f4v", "asf", "rm", "rmvb", "divx", "mxf", "dv", "m2v", "y4m"}
AUDIO_EXTS = {"mp3", "wav", "aac", "flac", "m4a", "ogg", "oga", "opus", "wma", "aiff", "aif", "alac", "ac3", "amr",
              "m4b", "m4r", "mka", "mp2", "au", "caf", "ape", "wv", "dts", "tta", "voc"}


@dataclass(frozen=True)
class Category:
    key: str
    name: str
    icon: str
    examples: str
    inputs: frozenset[str]


@dataclass(frozen=True)
class Target:
    key: str        # what the engine makes: "jpg", "pdf", "png-pages"
    label: str
    tip: str = ""
    ext: str = ""   # file extension when it differs from key

    @property
    def extension(self) -> str:
        return self.ext or self.key


def _category(key: str, name: str, icon: str, examples: str, inputs: set[str]) -> Category:
    return Category(key, name, icon, examples, frozenset(inputs))


CATEGORIES = (
    _category("image", "รูปภาพ", "image", "JPG PNG WebP HEIC AVIF RAW", {
        "jpg", "jpeg", "jfif", "png", "apng", "webp", "avif", "heic", "heif", "bmp", "dib", "gif", "tif", "tiff",
        "ico", "icns", "tga", "ppm", "pgm", "pbm", "pnm", "pcx", "dds", "jp2", "j2k", "psd", "svg", "qoi", "xbm",
        "sgi", *RAW_EXTS, *FFMPEG_IMAGE_EXTS}),
    _category("video", "วิดีโอ", "film", "MP4 MOV MKV WebM GIF", VIDEO_EXTS),
    _category("audio", "เสียง", "music", "MP3 M4A WAV FLAC OGG", AUDIO_EXTS),
    _category("document", "เอกสาร", "document", "PDF Word PowerPoint EPUB", {
        "pdf", "docx", "docm", "dotx", "doc", "odt", "rtf", "txt", "log", "md", "markdown", "html", "htm", "xhtml",
        "epub", "pptx", "pptm", "ppt", "ppsx", "pps", "odp"}),
    _category("data", "ตารางและข้อมูล", "table", "Excel CSV JSON XML YAML", {
        "xlsx", "xlsm", "xlsb", "xls", "ods", "csv", "tsv", "json", "jsonl", "yaml", "yml", "xml"}),
    _category("archive", "ไฟล์บีบอัด", "archive", "ZIP 7Z RAR TAR ISO", {
        "zip", "7z", "rar", "tar", "tgz", "tbz2", "txz", *COMPOUND, "iso", "cab", "cbz", "cbr", "cb7"}),
    _category("subtitle", "ซับไตเติล", "subtitle", "SRT VTT ASS", {"srt", "vtt", "ass", "ssa"}),
    _category("font", "ฟอนต์", "font", "TTF OTF WOFF WOFF2", {"ttf", "otf", "woff", "woff2"}),
)
OTHER = _category("other", "ไฟล์อื่น ๆ", "file", "", set())
_BY_KEY = {c.key: c for c in (*CATEGORIES, OTHER)}
MEDIA = ("video", "audio")

_ALIASES = {"jpeg": "jpg", "jfif": "jpg", "apng": "png", "heif": "heic", "dib": "bmp", "tif": "tiff", "j2k": "jp2",
            "pgm": "ppm", "pbm": "ppm", "pnm": "ppm", "htm": "html", "xhtml": "html", "markdown": "md", "log": "txt",
            "yml": "yaml", "tgz": "tar.gz", "tbz2": "tar.bz2", "txz": "tar.xz", "ssa": "ass", "docm": "docm"}

_IMAGE = (
    Target("jpg", "JPG", "เปิดได้ทุกที่ ไม่เก็บพื้นหลังโปร่งใส"), Target("png", "PNG", "ไม่เสียคุณภาพ เก็บพื้นหลังโปร่งใส"),
    Target("webp", "WebP", "สำหรับเว็บ ไฟล์เล็กกว่า JPG"), Target("avif", "AVIF", "ไฟล์เล็กที่สุด สำหรับเว็บรุ่นใหม่"),
    Target("heic", "HEIC", "รูปแบบของ iPhone"), Target("gif", "GIF", "ไม่เกิน 256 สี เก็บภาพเคลื่อนไหว"),
    Target("tiff", "TIFF", "สำหรับงานพิมพ์"), Target("bmp", "BMP", "ไม่บีบอัด ไฟล์ใหญ่"),
    Target("ico", "ICO", "ไอคอน Windows"), Target("icns", "ICNS", "ไอคอน macOS"),
    Target("pdf", "PDF", "รูปละหนึ่งหน้า"), Target("jp2", "JP2", "JPEG 2000"),
    Target("tga", "TGA", "สำหรับเกมและงาน 3D"), Target("dds", "DDS", "เท็กซ์เจอร์ของเกม"),
    Target("ppm", "PPM", "ข้อมูลภาพดิบ"), Target("qoi", "QOI", "ไม่เสียคุณภาพ แปลงเร็วมาก"),
)
LOSSY_IMAGES = ("jpg", "webp", "avif", "heic", "jp2")

_DOC = {t.key: t for t in (
    Target("pdf", "PDF", "หน้าตาเหมือนกันทุกเครื่อง"), Target("docx", "Word (DOCX)", "แก้ไขต่อใน Word ได้"),
    Target("doc", "Word 97 (DOC)", "สำหรับ Word รุ่นเก่า"), Target("odt", "ODT", "สำหรับ LibreOffice"),
    Target("rtf", "RTF", "เปิดได้ในโปรแกรมเอกสารแทบทุกตัว"), Target("html", "HTML", "หน้าเว็บ"),
    Target("md", "Markdown", "ข้อความธรรมดาที่มีหัวข้อและรายการ"), Target("txt", "TXT", "ข้อความอย่างเดียว"),
    Target("epub", "EPUB", "หนังสืออิเล็กทรอนิกส์"),
    Target("jpg-pages", "JPG ทุกหน้า", "รูปละหนึ่งหน้า รวมไว้ในไฟล์ .zip", "zip"),
    Target("png-pages", "PNG ทุกหน้า", "รูปละหนึ่งหน้า รวมไว้ในไฟล์ .zip", "zip"),
    Target("pptx", "PowerPoint (PPTX)"), Target("ppt", "PowerPoint 97 (PPT)"), Target("odp", "ODP", "สำหรับ LibreOffice"),
)}
_DATA = {t.key: t for t in (
    Target("xlsx", "Excel (XLSX)"), Target("csv", "CSV", "ตารางคั่นด้วยจุลภาค"), Target("tsv", "TSV", "ตารางคั่นด้วยแท็บ"),
    Target("json", "JSON"), Target("yaml", "YAML"), Target("xml", "XML"), Target("html", "HTML", "ตารางบนหน้าเว็บ"),
    Target("md", "Markdown", "ตารางแบบ Markdown"), Target("pdf", "PDF"),
    Target("xls", "Excel 97 (XLS)", "สำหรับ Excel รุ่นเก่า"), Target("ods", "ODS", "สำหรับ LibreOffice"),
)}
_ARCHIVE = (
    Target("zip", "ZIP", "เปิดได้ทุกเครื่องโดยไม่ต้องลงโปรแกรม"), Target("7z", "7Z", "ไฟล์เล็กที่สุด"),
    Target("tar.gz", "TAR.GZ", "ใช้ทั่วไปบน Linux และ macOS"), Target("tar.xz", "TAR.XZ", "เล็กกว่า TAR.GZ แต่ช้ากว่า"),
    Target("tar.bz2", "TAR.BZ2"), Target("tar", "TAR", "รวมไฟล์โดยไม่บีบอัด"),
)
_SUBTITLE = (Target("srt", "SRT", "ใช้ได้กับโปรแกรมแทบทุกตัว"), Target("vtt", "VTT", "สำหรับเว็บ"),
             Target("ass", "ASS", "ปรับสีและตำแหน่งได้"), Target("txt", "TXT", "ข้อความอย่างเดียว ไม่มีเวลา"))

# Read by ClipHUB itself, without any other program.
BUILTIN_DOCS = {"docx", "docm", "dotx", "txt", "md", "html", "epub"}
BUILTIN_TABLES = {"xlsx", "xlsm", "csv", "tsv", "json", "jsonl", "yaml", "xml"}
_TEXT_TARGETS = ("pdf", "docx", "odt", "html", "md", "txt", "epub")


def ext_of(path: str | Path) -> str:
    """Lower-case extension, keeping compound ones: 'a.tar.gz' -> 'tar.gz'."""
    name = Path(path).name.lower()
    for compound in COMPOUND:
        if name.endswith("." + compound):
            return compound
    return Path(name).suffix.lstrip(".")


def stem_of(path: str | Path) -> str:
    name, ext = Path(path).name, ext_of(path)
    return name[: -len(ext) - 1] if ext else name


def canonical(ext: str) -> str:
    return _ALIASES.get(ext, ext)


def category(key: str) -> Category:
    return _BY_KEY[key]


def category_of(path: str | Path) -> Category:
    ext = ext_of(path)
    return next((c for c in CATEGORIES if ext in c.inputs), OTHER)


def targets_for(path: str | Path) -> list[Target]:
    """Everything this file can become here, best choice first, never its own format."""
    ext = canonical(ext_of(path))
    kind = category_of(path).key
    if kind == "image":
        found = list(_IMAGE)
    elif kind == "document":
        found = _document_targets(ext)
    elif kind == "data":
        found = _data_targets(ext)
    elif kind in ("archive", "other"):
        found = list(_ARCHIVE)
    elif kind == "subtitle":
        found = list(_SUBTITLE)
    elif kind == "font":
        desktop = _font_flavor(path)
        found = [Target(desktop, desktop.upper(), "ติดตั้งในเครื่องได้"), Target("woff2", "WOFF2", "สำหรับเว็บ ไฟล์เล็กที่สุด"),
                 Target("woff", "WOFF", "สำหรับเว็บรุ่นเก่า")]
        if ext in ("ttf", "otf"):  # the outlines decide which of the two it is, so there is nothing to change
            found = found[1:]
    else:
        return []  # video and audio have their own page section
    return [t for t in found if t.key != ext]


def _font_flavor(path: str | Path) -> str:
    """A web font holds either TrueType or OpenType outlines; its header says which it unpacks to."""
    try:
        with open(path, "rb") as font:
            return "otf" if b"OTTO" in font.read(8) else "ttf"
    except OSError:
        return "ttf"


def _document_targets(ext: str) -> list[Target]:
    if ext == "pdf":
        return [_DOC[k] for k in ("jpg-pages", "png-pages", "docx", "txt", "html", "md", "epub", "odt")]
    keys = list(_TEXT_TARGETS) if ext in BUILTIN_DOCS else []
    keys += [k for k in _DOC if k not in keys and office.engine_for(ext, k)]
    if "pdf" in keys and ext not in BUILTIN_DOCS:
        keys += ["jpg-pages", "png-pages"]
        if office.family_of(ext) == "word" and office.engine_for(ext, "docx"):
            keys += [k for k in ("html", "md", "epub") if k not in keys]  # through DOCX
    return [t for k, t in _DOC.items() if k in keys]


def _data_targets(ext: str) -> list[Target]:
    keys = {"xlsx", "csv", "tsv", "json", "yaml", "xml", "html", "md", "pdf"} if ext in BUILTIN_TABLES else set()
    if office.engine_for(ext, "xlsx"):  # XLS, XLSB, ODS: through XLSX
        keys |= {"xlsx", "csv", "tsv", "json", "yaml", "xml", "html", "md", "pdf"}
    if office.engine_for("xlsx", "xls"):
        keys |= {"xls", "ods"}
    return [t for k, t in _DATA.items() if k in keys]


def method_note(path: str | Path, target: str) -> str:
    """One line about how faithful the result is, or ""."""
    ext, kind = canonical(ext_of(path)), category_of(path).key
    if kind == "document":
        if ext == "pdf" and not target.endswith("-pages"):
            return "ดึงเฉพาะข้อความออกจาก PDF รูปและการจัดหน้าจะไม่ตามมา (PDF ที่สแกนมาไม่มีข้อความให้ดึง)"
        engine = office.engine_for(ext, "pdf" if target.endswith("-pages") else target)
        if engine:
            return f"แปลงด้วย {office.engine_name(engine)} ในเครื่องนี้ การจัดหน้าเหมือนต้นฉบับ"
        if ext in ("docx", "docm", "dotx") and target == "pdf":
            return "เก็บข้อความ ตาราง และรูป แต่การจัดหน้าอาจต่างจากต้นฉบับ (ถ้ามี Word หรือ LibreOffice จะเหมือนกว่า)"
    if kind == "data" and ext in ("xlsx", "xlsm", "xlsb", "xls", "ods") and target in ("csv", "tsv", "md"):
        return "รูปแบบนี้เก็บได้ตารางเดียว จะใช้ชีตแรก"
    if kind == "other":
        return "ClipHUB ไม่รู้จักไฟล์ชนิดนี้ จึงเปลี่ยนเนื้อหาข้างในไม่ได้ แต่บรรจุเป็นไฟล์บีบอัดได้"
    if kind == "image" and target == "jpg":
        return "ส่วนที่โปร่งใสจะกลายเป็นสีขาว"
    return ""


def missing_program_note(path: str | Path) -> str:
    """Why nothing is offered for a known file type."""
    if category_of(path).key in ("document", "data"):
        return "ไฟล์ชนิดนี้ต้องใช้ Microsoft Office หรือ LibreOffice ในเครื่องช่วยแปลง ติดตั้ง LibreOffice (ฟรี) แล้วเปิด ClipHUB ใหม่"
    return "ยังแปลงไฟล์ชนิดนี้ไม่ได้"

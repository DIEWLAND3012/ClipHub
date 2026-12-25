"""Documents: Word or LibreOffice when installed (see core.office), otherwise ClipHUB's own reader and writer.

The built-in path goes through Qt's text document: every source becomes headings, paragraphs, lists, tables and
pictures, and every target is written from that. It keeps the content, not the exact page layout.
PySide6 is imported inside the functions so this module loads without it.
"""
from __future__ import annotations

import base64
import html
import io
import posixpath
import re
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4
from xml.etree import ElementTree

from core import office
from core.errors import ToolFailedError
from tasks.formats import BUILTIN_DOCS, canonical, ext_of

PAGE_DPI = {"high": 300, "balanced": 200, "small": 120}
PDF_PASSWORD = "PDF นี้มีรหัสผ่าน แปลงไม่ได้"
_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                ".webp": "image/webp", ".bmp": "image/bmp", ".svg": "image/svg+xml"}
Check = Callable[[], None]


def convert_document(source: Path, output: Path, target: str, quality: str = "high",
                     progress: Callable[[float], None] = lambda _f: None, check: Check = lambda: None,
                     is_cancelled: Callable[[], bool] = lambda: False) -> None:
    ext = canonical(ext_of(source))
    pages = target.endswith("-pages")
    if ext == "pdf":
        if pages:
            pdf_to_images(source, output, target.split("-")[0], quality, progress, check)
            return
        write_document(_text_document(_pdf_text(source, progress, check)), output, target)
        return
    if not pages and office.engine_for(ext, target):
        progress(0.1)
        office.convert(source, output, ext, target, is_cancelled)
        return
    with tempfile.TemporaryDirectory(prefix="cliphub-doc-") as folder:
        if pages:
            pdf = Path(folder) / "document.pdf"
            convert_document(source, pdf, "pdf", quality, lambda f: progress(0.4 * f), check, is_cancelled)
            pdf_to_images(pdf, output, target.split("-")[0], quality, lambda f: progress(0.4 + 0.6 * f), check)
            return
        if ext not in BUILTIN_DOCS:  # DOC, RTF, ODT: Office makes a DOCX that ClipHUB can read
            docx = Path(folder) / "document.docx"
            office.convert(source, docx, ext, "docx", is_cancelled)
            source, ext = docx, "docx"
        progress(0.4)
        document = load_document(source, ext)
        check()
        progress(0.7)
        write_document(document, output, target)


# --- reading -----------------------------------------------------------------------------------------
def read_text(path: Path) -> str:
    """Text in UTF-8, UTF-16 or the old Thai Windows code page."""
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    for encoding in ("utf-8-sig", "cp874"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _new_document(base: Path | None = None):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QFont, QImage, QTextDocument

    class Document(QTextDocument):
        """Loads pictures only from inside the file or its own folder: never the internet, never elsewhere."""

        def loadResource(self, kind, url):  # noqa: N802 (Qt API)
            text = url.toString()
            if text.startswith("data:"):
                return super().loadResource(kind, url)
            if base is not None and QUrl(text).scheme() in ("", "file"):
                path = (base / unquote(QUrl(text).path())).resolve()
                if base.resolve() in path.parents and path.suffix.lower() in _IMAGE_TYPES:
                    return QImage(str(path))
            return QImage()

    document = Document()
    font = QFont()
    font.setFamilies(["Inter", "Noto Sans Thai"])  # the fonts bundled with the app
    font.setPointSizeF(11)
    document.setDefaultFont(font)
    document.setDefaultStyleSheet("table { border-collapse: collapse; } td, th { border: 1px solid #999; padding: 4px; }"
                                  "pre, code { font-family: Consolas, Menlo, monospace; }")
    return document


def _text_document(text: str):
    document = _new_document()
    document.setPlainText(text)
    return document


def load_document(path: Path, ext: str):
    if ext == "txt":
        return _text_document(read_text(path))
    document = _new_document(path.parent)
    if ext == "md":
        document.setMarkdown(re.sub(r"!\[\s*\]\(", "![image](", read_text(path)))  # Qt skips pictures without a caption
    elif ext == "html":
        document.setHtml(read_text(path))
    elif ext == "epub":
        document.setHtml(_epub_html(path))
    else:
        import mammoth
        try:
            with open(path, "rb") as source:
                body = mammoth.convert_to_html(source).value
        except (zipfile.BadZipFile, KeyError) as exc:
            raise ToolFailedError("เปิดเอกสารไม่ได้ ไฟล์อาจเสียหายหรือถูกล็อกด้วยรหัสผ่าน") from exc
        document.setHtml(body)
    return document


def _epub_html(path: Path) -> str:
    """All chapters in reading order as one page, pictures embedded."""
    try:
        with zipfile.ZipFile(path) as book:
            names = set(book.namelist())
            if "META-INF/encryption.xml" in names and b"EncryptedData" in book.read("META-INF/encryption.xml"):
                raise ToolFailedError("หนังสือนี้ถูกล็อกลิขสิทธิ์ (DRM) แปลงไม่ได้")
            container = ElementTree.fromstring(book.read("META-INF/container.xml"))
            opf = next(e.get("full-path") for e in container.iter() if e.tag.endswith("}rootfile"))
            package = ElementTree.fromstring(book.read(opf))
            base = posixpath.dirname(opf)
            items = {e.get("id"): e.get("href") for e in package.iter() if e.tag.endswith("}item")}
            spine = [items.get(e.get("idref")) for e in package.iter() if e.tag.endswith("}itemref")]
            chapters = []
            for href in filter(None, spine):
                name = posixpath.normpath(posixpath.join(base, unquote(href)))
                if name not in names:
                    continue
                text = book.read(name).decode("utf-8", "replace")
                body = re.search(r"<body[^>]*>(.*)</body>", text, re.S | re.I)
                folder = posixpath.dirname(name)

                def embed(match, folder=folder):
                    image = posixpath.normpath(posixpath.join(folder, unquote(match.group(2))))
                    kind = _IMAGE_TYPES.get(posixpath.splitext(image)[1].lower())
                    if image not in names or not kind:
                        return match.group(0)
                    data = base64.b64encode(book.read(image)).decode()
                    return f"{match.group(1)}data:{kind};base64,{data}"

                chapters.append(re.sub(r'(<img\b[^>]*?\bsrc=["\'])([^"\']+)', embed,
                                       body.group(1) if body else text, flags=re.I))
    except (zipfile.BadZipFile, KeyError, StopIteration, ElementTree.ParseError) as exc:
        raise ToolFailedError("เปิด EPUB นี้ไม่ได้ ไฟล์อาจเสียหาย") from exc
    return "\n".join(chapters)


def open_pdf(path: Path):
    from PySide6.QtPdf import QPdfDocument
    pdf = QPdfDocument(None)
    error = pdf.load(str(path))
    if error in (QPdfDocument.Error.IncorrectPassword, QPdfDocument.Error.UnsupportedSecurityScheme):
        raise ToolFailedError(PDF_PASSWORD)
    if error != QPdfDocument.Error.None_ or pdf.pageCount() < 1:
        raise ToolFailedError("เปิด PDF นี้ไม่ได้ ไฟล์อาจเสียหาย")
    return pdf


def _pdf_text(path: Path, progress, check: Check) -> str:
    pdf = open_pdf(path)
    pages = []
    for index in range(pdf.pageCount()):
        check()
        pages.append(pdf.getAllText(index).text().replace("\r\n", "\n").strip())
        progress(0.8 * (index + 1) / pdf.pageCount())
    pdf.close()
    text = "\n\n".join(p for p in pages if p)
    if not text:
        raise ToolFailedError("PDF นี้ไม่มีข้อความให้ดึง น่าจะเป็นไฟล์สแกน ลองแปลงเป็น JPG หรือ PNG แทน")
    text = "".join(c for c in text if c >= " " or c in "\n\t")
    # PDFs store Thai vowels and tone marks as separately placed glyphs; drop the gaps that puts before them.
    return re.sub(r"(?<=[\u0e01-\u0e4e]) +(?=[\u0e31\u0e33-\u0e3a\u0e47-\u0e4e])", "", text)


def pdf_to_images(source: Path, output: Path, fmt: str, quality: str, progress, check: Check) -> None:
    """Every page as a picture, in one ZIP."""
    from PySide6.QtCore import QBuffer, QIODevice, QSize
    from PySide6.QtGui import QImage, QPainter
    pdf = open_pdf(source)
    count, dpi = pdf.pageCount(), PAGE_DPI[quality]
    width = max(len(str(count)), 2)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:
        for index in range(count):
            check()
            points = pdf.pagePointSize(index)
            scale = min(dpi / 72, 10000 / max(points.width(), points.height(), 1))
            size = QSize(max(round(points.width() * scale), 1), max(round(points.height() * scale), 1))
            page = QImage(size, QImage.Format.Format_RGB32)
            page.fill(0xFFFFFFFF)
            painter = QPainter(page)
            painter.drawImage(0, 0, pdf.render(index, size))
            painter.end()
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            page.save(buffer, "JPEG" if fmt == "jpg" else "PNG", 92 if fmt == "jpg" else -1)
            archive.writestr(f"page-{index + 1:0{width}d}.{fmt}", bytes(buffer.data()))
            progress((index + 1) / count)
    pdf.close()


# --- writing -----------------------------------------------------------------------------------------
def write_document(document, output: Path, target: str) -> None:
    if target == "txt":
        output.write_text(document.toPlainText().replace("\ufffc", ""), encoding="utf-8")
    elif target == "md":
        text = re.sub(r"!\[[^\]]*\]\((?:data:|<data:)[^)]*\)", "", document.toMarkdown())
        output.write_text(text, encoding="utf-8")
    elif target == "html":
        output.write_text("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\"><title></title><style>body{max-width:"
                          "46rem;margin:2rem auto;padding:0 1rem;font-family:sans-serif;line-height:1.6}img{max-width:"
                          "100%}table{border-collapse:collapse}td{border:1px solid #999;padding:.3rem .6rem}</style>"
                          f"</head><body>\n{to_xhtml(document)}\n</body></html>\n", encoding="utf-8")
    elif target == "epub":
        _write_epub(document, output)
    elif target == "docx":
        _write_docx(document, output)
    elif target == "pdf":
        _write_pdf(document, output)
    elif target == "odt":
        from PySide6.QtGui import QTextDocumentWriter
        if not QTextDocumentWriter(str(output), b"ODF").write(document):
            raise ToolFailedError("บันทึกไฟล์ ODT ไม่สำเร็จ")
    else:
        raise ToolFailedError(f"ยังเขียนไฟล์ .{target} ไม่ได้")


def _write_pdf(document, output: Path) -> None:
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextCursor, QTextImageFormat
    writer = QPdfWriter(str(output))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(18, 18, 18, 18), QPageLayout.Unit.Millimeter)
    writer.setCreator("ClipHUB")
    # Our own page size, in the document's 96 dpi pixels; without one Qt adds a second margin and page numbers.
    page = QSizeF(174 / 25.4 * 96, 261 / 25.4 * 96)
    document.setDocumentMargin(0)
    changes = []
    for block in _blocks(document):
        for fragment in _fragments(block):
            if not fragment.charFormat().isImageFormat():
                continue
            image = QTextImageFormat(fragment.charFormat().toImageFormat())
            size = _picture(document, image.name()).size()
            if size.isEmpty():
                continue
            width = image.width() or size.width()
            height = image.height() or width * size.height() / size.width()
            fit = min(1.0, (page.width() - 2) / width, (page.height() - 40) / height)  # larger would be cut off
            image.setWidth(width * fit)
            image.setHeight(height * fit)
            changes.append((fragment.position(), fragment.length(), image))
    for position, length, image in changes:
        cursor = QTextCursor(document)
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.setCharFormat(image)
    document.setPageSize(page)
    document.print_(writer)


def _picture(document, name: str):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QImage, QTextDocument
    found = document.resource(QTextDocument.ResourceType.ImageResource.value, QUrl(name))
    if isinstance(found, QImage):
        return found
    if found is not None and not isinstance(found, str) and hasattr(found, "toImage"):
        return found.toImage()
    image = QImage()
    if found:
        image.loadFromData(found)
    return image


def _picture_bytes(document, name: str) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice
    image = _picture(document, name)
    if image.isNull():
        return b""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def _blocks(document) -> Iterator:
    block = document.begin()
    while block.isValid():
        yield block
        block = block.next()


def _fragments(block) -> Iterator:
    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        if fragment.isValid():
            yield fragment
        it += 1


def _structure(frame) -> Iterator[tuple[str, object]]:
    """("block", QTextBlock) and ("table", QTextTable) in reading order."""
    from PySide6.QtGui import QTextTable
    it = frame.begin()
    while not it.atEnd():
        child = it.currentFrame()
        if isinstance(child, QTextTable):
            yield "table", child
        elif child is not None:
            yield from _structure(child)
        elif it.currentBlock().isValid():
            yield "block", it.currentBlock()
        it += 1


def _cell_blocks(cell) -> Iterator:
    it = cell.begin()
    while not it.atEnd():
        if it.currentFrame() is None and it.currentBlock().isValid():
            yield it.currentBlock()
        it += 1


def _is_numbered(block) -> bool:
    from PySide6.QtGui import QTextListFormat
    return block.textList().format().style().value <= QTextListFormat.Style.ListDecimal.value


def _inline(document, block) -> str:
    out = []
    for fragment in _fragments(block):
        style = fragment.charFormat()
        if style.isImageFormat():
            data = _picture_bytes(document, style.toImageFormat().name())
            if data:
                # neighbouring copies of one picture share a fragment
                out.append(f'<img alt="" src="data:image/png;base64,{base64.b64encode(data).decode()}"/>'
                           * fragment.length())
            continue
        text = html.escape(fragment.text().replace("\ufffc", "")).replace("\u2028", "<br/>")
        heading = block.blockFormat().headingLevel() > 0
        for tag, on in (("b", style.fontWeight() >= 600 and not heading), ("i", style.fontItalic()),
                        ("u", style.fontUnderline() and not style.isAnchor()), ("s", style.fontStrikeOut())):
            if on:
                text = f"<{tag}>{text}</{tag}>"
        link = style.anchorHref()
        if link.startswith(("http://", "https://", "mailto:")):
            text = f'<a href="{html.escape(link, quote=True)}">{text}</a>'
        out.append(text)
    return "".join(out)


def to_xhtml(document) -> str:
    """Clean, well-formed markup (Qt's own HTML is a wall of inline styles)."""
    lines, open_list = [], ""
    for kind, item in _structure(document.rootFrame()):
        wanted = ("ol" if _is_numbered(item) else "ul") if kind == "block" and item.textList() else ""
        if wanted != open_list:
            if open_list:
                lines.append(f"</{open_list}>")
            if wanted:
                lines.append(f"<{wanted}>")
            open_list = wanted
        if kind == "table":
            lines.append("<table>")
            for row in range(item.rows()):
                cells = "".join(f"<td>{'<br/>'.join(_inline(document, b) for b in _cell_blocks(item.cellAt(row, c)))}</td>"
                                for c in range(item.columns()))
                lines.append(f"<tr>{cells}</tr>")
            lines.append("</table>")
            continue
        text = _inline(document, item)
        level = item.blockFormat().headingLevel()
        if wanted:
            lines.append(f"<li>{text}</li>")
        elif level:
            lines.append(f"<h{level}>{text}</h{level}>")
        elif text:
            lines.append(f"<p>{text}</p>")
    if open_list:
        lines.append(f"</{open_list}>")
    return "\n".join(lines)


def _write_docx(document, output: Path) -> None:
    import docx
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches
    result = docx.Document()

    def add_runs(paragraph, block) -> None:
        for fragment in _fragments(block):
            style = fragment.charFormat()
            if style.isImageFormat():
                data = _picture_bytes(document, style.toImageFormat().name())
                if data:
                    width = _picture(document, style.toImageFormat().name()).width() / 96
                    paragraph.add_run().add_picture(io.BytesIO(data), width=Inches(min(max(width, 0.2), 6)))
                continue
            run = paragraph.add_run(fragment.text().replace("\ufffc", "").replace("\u2028", "\n"))
            if block.blockFormat().headingLevel() == 0 and style.fontWeight() >= 600:
                run.bold = True
                run._r.get_or_add_rPr().append(OxmlElement("w:bCs"))  # Thai is a "complex script" with its own bold
            if style.fontItalic():
                run.italic = True
            if style.fontUnderline():
                run.underline = True
            if style.fontStrikeOut():
                run.font.strike = True

    for kind, item in _structure(document.rootFrame()):
        if kind == "table":
            table = result.add_table(item.rows(), item.columns())
            table.style = "Table Grid"
            for row in range(item.rows()):
                for column in range(item.columns()):
                    target = table.cell(row, column).paragraphs[0]
                    for index, block in enumerate(_cell_blocks(item.cellAt(row, column))):
                        add_runs(target if index == 0 else table.cell(row, column).add_paragraph(), block)
            continue
        level = item.blockFormat().headingLevel()
        if level:
            paragraph = result.add_heading(level=min(level, 9))
        elif item.textList():
            paragraph = result.add_paragraph(style="List Number" if _is_numbered(item) else "List Bullet")
        else:
            paragraph = result.add_paragraph()
        add_runs(paragraph, item)
    # Word keeps a separate font and size for Thai; the template leaves it tiny.
    for name, half_points in (("Normal", 24), ("Heading 1", 40), ("Heading 2", 32), ("Heading 3", 28)):
        properties = result.styles[name].element.get_or_add_rPr()
        fonts = properties.get_or_add_rFonts()
        for slot in ("ascii", "hAnsi", "cs"):
            fonts.attrib.pop(qn(f"w:{slot}Theme" if slot != "cs" else "w:cstheme"), None)
            fonts.set(qn(f"w:{slot}"), "Leelawadee UI")
        for old in properties.findall(qn("w:szCs")):
            properties.remove(old)
        size = OxmlElement("w:szCs")
        size.set(qn("w:val"), str(half_points))
        latin = properties.find(qn("w:sz"))
        latin.addnext(size) if latin is not None else properties.append(size)
    for language in result.styles.element.iter(qn("w:lang")):
        language.set(qn("w:bidi"), "th-TH")
    result.save(str(output))


def _write_epub(document, output: Path) -> None:
    body = to_xhtml(document)
    images: list[tuple[str, bytes]] = []

    def extract(match) -> str:
        name = f"image{len(images) + 1}.png"
        images.append((name, base64.b64decode(match.group(1))))
        return f'src="{name}"'

    body = re.sub(r'src="data:image/png;base64,([^"]+)"', extract, body)
    heading = re.search(r"<h\d>(.*?)</h\d>", body)
    title = re.sub(r"<[^>]+>", "", heading.group(1)) if heading else "ClipHUB"
    body = re.sub(r"<(/?)(u|s)>", lambda m: f"<{m[1]}span>" if m[1] else f'<span class="{m[2]}">', body)
    manifest = "".join(f'<item id="img{i}" href="{name}" media-type="image/png"/>'
                       for i, (name, _data) in enumerate(images))
    head = '<?xml version="1.0" encoding="utf-8"?>\n'
    page = (f'{head}<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{title}</title><style>.u{{text-decoration:'
            'underline}.s{text-decoration:line-through}td{border:1px solid #999;padding:.3em}img{max-width:100%}'
            f'</style></head><body>\n{body}\n</body></html>').replace(".u{{", ".u{")
    nav = (f'{head}<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>'
           f'{title}</title></head><body><nav epub:type="toc"><ol><li><a href="book.xhtml">{title}</a></li></ol></nav>'
           '</body></html>')
    opf = (f'{head}<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata '
           f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">urn:uuid:{uuid4()}</dc:identifier>'
           f'<dc:title>{title}</dc:title><dc:language>th</dc:language>'
           '<meta property="dcterms:modified">2000-01-01T00:00:00Z</meta></metadata><manifest>'
           '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
           f'<item id="book" href="book.xhtml" media-type="application/xhtml+xml"/>{manifest}</manifest>'
           '<spine><itemref idref="book"/></spine></package>')
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        book.writestr("META-INF/container.xml", f'{head}<container version="1.0" xmlns="urn:oasis:names:tc:'
                      'opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" '
                      'media-type="application/oebps-package+xml"/></rootfiles></container>')
        book.writestr("OEBPS/content.opf", opf)
        book.writestr("OEBPS/nav.xhtml", nav)
        book.writestr("OEBPS/book.xhtml", page)
        for name, data in images:
            book.writestr(f"OEBPS/{name}", data)

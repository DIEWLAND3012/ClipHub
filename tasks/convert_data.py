"""Tables and structured data: Excel, CSV, TSV, JSON, YAML, XML, and tables for HTML, Markdown and PDF.

Everything is read either as sheets (name -> rows) or as a free-form value (JSON, YAML, XML). A list of records
is both, so JSON turns into a spreadsheet and back.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from core import office
from core.errors import ToolFailedError
from tasks.convert_document import read_text
from tasks.formats import BUILTIN_TABLES, canonical, ext_of

Sheets = dict[str, list[list[Any]]]
_PLAIN_NUMBER = re.compile(r"-?(0|[1-9]\d{0,14})(\.\d+)?$")  # not 007, not a 16-digit card number


def convert_data(source: Path, output: Path, target: str, progress=lambda _f: None, check=lambda: None,
                 is_cancelled=lambda: False) -> None:
    ext = canonical(ext_of(source))
    if office.engine_for(ext, target):
        progress(0.1)
        office.convert(source, output, ext, target, is_cancelled)
        return
    with tempfile.TemporaryDirectory(prefix="cliphub-data-") as folder:
        if ext not in BUILTIN_TABLES:  # XLS, XLSB, ODS
            workbook = Path(folder) / "book.xlsx"
            office.convert(source, workbook, ext, "xlsx", is_cancelled)
            source, ext = workbook, "xlsx"
        try:
            value = load(source, ext)
        except ToolFailedError:
            raise
        except (ValueError, ElementTree.ParseError, zipfile.BadZipFile, KeyError, csv.Error) as exc:
            raise ToolFailedError(f"อ่านไฟล์ .{ext} นี้ไม่ได้ รูปแบบข้างในไม่ถูกต้อง: {exc}") from exc
        except Exception as exc:
            if type(exc).__module__.startswith(("yaml", "openpyxl")):
                raise ToolFailedError(f"อ่านไฟล์ .{ext} นี้ไม่ได้ รูปแบบข้างในไม่ถูกต้อง: {exc}") from exc
            raise
        check()
        progress(0.5)
        if target in ("xls", "ods"):
            workbook = Path(folder) / "table.xlsx"
            _write(value, workbook, "xlsx")
            office.convert(workbook, output, "xlsx", target, is_cancelled)
        else:
            _write(value, output, target)


# --- reading ----------------------------------------------------------------------------------------
def load(path: Path, ext: str) -> Sheets | Any:
    """Sheets for tables, otherwise whatever JSON / YAML / XML holds."""
    if ext in ("xlsx", "xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheets = Table({s.title: _trim([list(row) for row in s.iter_rows(values_only=True)])
                        for s in book.worksheets})
        book.close()
        return sheets
    text = read_text(path)
    if ext in ("csv", "tsv"):
        delimiter = "\t" if ext == "tsv" else _delimiter(text)
        csv.field_size_limit(2**31 - 1)
        rows = [[_number(cell) for cell in row] for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]
        return Table({"Sheet1": _trim(rows)})
    if ext == "json":
        return json.loads(text)
    if ext == "jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if ext == "yaml":
        import yaml
        return yaml.safe_load(text)
    root = ElementTree.fromstring(text.encode("utf-8") if "encoding=" not in text[:200] else path.read_bytes())
    return _from_xml(root)


class Table(dict):
    """Sheets, to tell them apart from a JSON object."""


def _delimiter(text: str) -> str:
    first = next((line for line in text.splitlines() if line.strip()), "")
    return max(",;\t|", key=first.count) if any(d in first for d in ",;\t|") else ","


def _number(cell: str) -> Any:
    if _PLAIN_NUMBER.match(cell):
        return float(cell) if "." in cell else int(cell)
    return cell


def _trim(rows: list[list[Any]]) -> list[list[Any]]:
    """Without the empty rows and columns spreadsheets carry around the data."""
    rows = list(rows)
    while rows and all(c in (None, "") for c in rows[-1]):
        rows.pop()
    width = max((i + 1 for row in rows for i, c in enumerate(row) if c not in (None, "")), default=0)
    return [[*row[:width], *[None] * (width - len(row))] for row in rows]


def _from_xml(node: ElementTree.Element) -> Any:
    children = list(node)
    if not children and not node.attrib:
        return (node.text or "").strip()
    result: dict[str, Any] = {f"@{k}": v for k, v in node.attrib.items()}
    for child in children:
        tag, value = child.tag.split("}")[-1], _from_xml(child)
        if tag not in result:
            result[tag] = value
        elif isinstance(result[tag], list):
            result[tag].append(value)
        else:
            result[tag] = [result[tag], value]
    if (node.text or "").strip():
        result["#text"] = node.text.strip()
    return result


# --- between the two shapes ----------------------------------------------------------------------------
def to_records(value: Any) -> Any:
    """Sheets as lists of {column: cell}; anything else unchanged."""
    if not isinstance(value, Table):
        return value
    result = {name: _records(rows) for name, rows in value.items()}
    return next(iter(result.values())) if len(result) == 1 else result


def _records(rows: list[list[Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    names: list[str] = []
    for index, cell in enumerate(rows[0]):
        name = base = str(cell).strip() if cell not in (None, "") else f"column{index + 1}"
        number = 2
        while name in names:  # two columns with one title must both survive
            name, number = f"{base}_{number}", number + 1
        names.append(name)
    return [dict(zip(names, row)) for row in rows[1:]]


def to_sheets(value: Any) -> Sheets:
    if isinstance(value, Table):
        return value
    while isinstance(value, dict) and len(value) == 1 and isinstance(next(iter(value.values())), (dict, list)):
        value = next(iter(value.values()))  # {"people": {"person": [...]}}: the list is the table
    if isinstance(value, dict) and value and all(_is_records(v) for v in value.values()):
        return {str(name): _rows(records) for name, records in value.items()}
    return {"Sheet1": _rows(value)}


def _is_records(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)


def _rows(value: Any) -> list[list[Any]]:
    if _is_records(value):
        names = list(dict.fromkeys(str(key) for item in value for key in item))
        return [names, *[[_cell(item.get(name)) for name in names] for item in value]]
    if isinstance(value, list):
        if value and all(isinstance(item, list) for item in value):
            return [[_cell(c) for c in item] for item in value]
        return [["value"], *[[_cell(item)] for item in value]]
    if isinstance(value, dict):
        return [["key", "value"], *[[str(k), _cell(v)] for k, v in value.items()]]
    return [["value"], [_cell(value)]]


def _cell(value: Any) -> Any:
    return json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, (dict, list)) else value


# --- writing ----------------------------------------------------------------------------------------------
def _write(value: Any, output: Path, target: str) -> None:
    if target == "json":
        text = json.dumps(to_records(value), ensure_ascii=False, indent=2, default=_plain)
        output.write_text(text + "\n", encoding="utf-8")
    elif target == "yaml":
        import yaml
        plain = json.loads(json.dumps(to_records(value), ensure_ascii=False, default=_plain))


        class Dumper(yaml.SafeDumper):
            """Quotes text made of digits: other YAML readers would turn 0812345678 into a number."""

        Dumper.add_representer(str, lambda dumper, text: dumper.represent_scalar(
            "tag:yaml.org,2002:str", text, style="'" if re.match(r"[-+.\d][\d.,_:e+-]*$", text) else None))
        output.write_text(yaml.dump(plain, Dumper=Dumper, allow_unicode=True, sort_keys=False), encoding="utf-8")
    elif target == "xml":
        root = _to_xml("data", to_records(value))
        ElementTree.indent(root)
        ElementTree.ElementTree(root).write(output, encoding="utf-8", xml_declaration=True)
    elif target == "xlsx":
        _write_xlsx(to_sheets(value), output)
    else:
        sheets = to_sheets(value)
        rows = next(iter(sheets.values()), [])
        if target in ("csv", "tsv"):
            # The byte-order mark makes Excel show Thai correctly.
            with open(output, "w", encoding="utf-8-sig", newline="") as out:
                csv.writer(out, delimiter="\t" if target == "tsv" else ",").writerows(
                    [[_text(c) for c in row] for row in rows])
        elif target == "md":
            output.write_text(_markdown(rows), encoding="utf-8")
        elif target == "html":
            output.write_text('<!DOCTYPE html>\n<html><head><meta charset="utf-8"><title></title><style>body{font-family:'
                              'sans-serif;margin:2rem}table{border-collapse:collapse;margin-bottom:2rem}th,td{border:1px '
                              'solid #ccc;padding:.35rem .7rem;text-align:left}th{background:#f3f3f5}</style></head><body>'
                              f"\n{_html(sheets)}\n</body></html>\n", encoding="utf-8")
        elif target == "pdf":
            from tasks.convert_document import _new_document, _write_pdf
            document = _new_document()
            document.setHtml(_html(sheets))
            _write_pdf(document, output)
        else:
            raise ToolFailedError(f"ยังเขียนไฟล์ .{target} ไม่ได้")


def _plain(value: Any) -> Any:
    return _text(value) if isinstance(value, (dt.date, dt.time, dt.timedelta)) else str(value)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, dt.datetime):
        return value.date().isoformat() if value.time() == dt.time() else value.isoformat(" ")
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return str(value)


def _write_xlsx(sheets: Sheets, output: Path) -> None:
    import openpyxl
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, WriteOnlyCell
    from openpyxl.utils import get_column_letter
    book = openpyxl.Workbook(write_only=True)
    for name, rows in (sheets or {"Sheet1": []}).items():
        title = re.sub(r"[\[\]:*?/\\]", " ", name)[:31] or "Sheet"
        sheet = book.create_sheet(title)
        if len(rows) > 1_048_576:
            raise ToolFailedError("ตารางนี้ยาวเกินที่ Excel รับได้ (1,048,576 แถว)")
        for index, column in enumerate(zip(*rows[:200])):  # wide enough to read; Excel shows ### for a narrow date
            width = max((len(_text(c)) for c in column), default=0)
            sheet.column_dimensions[get_column_letter(index + 1)].width = min(max(width + 3, 9), 60)
        for row in rows:
            cells = []
            for value in row:
                if isinstance(value, str):
                    cell = WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub("", value)[:32767])
                    cell.data_type = "s"  # text that starts with "=" stays text, it never becomes a formula
                    cells.append(cell)
                elif value is None or isinstance(value, (int, float, dt.date, dt.time, dt.timedelta)):
                    cells.append(value)
                else:
                    cells.append(str(value))
            sheet.append(cells)
    book.save(output)


def _markdown(rows: list[list[Any]]) -> str:
    if not rows:
        return ""
    lines = [[_text(c).replace("|", "\\|").replace("\n", "<br>") for c in row] for row in rows]
    width = max(len(line) for line in lines)
    lines = [[*line, *[""] * (width - len(line))] for line in lines]
    table = [lines[0], ["---"] * width, *lines[1:]]
    return "\n".join(f"| {' | '.join(line)} |" for line in table) + "\n"


def _html(sheets: Sheets) -> str:
    parts = []
    for name, rows in sheets.items():
        if len(sheets) > 1:
            parts.append(f"<h2>{html.escape(name)}</h2>")
        parts.append("<table>")
        for index, row in enumerate(rows):
            tag = "th" if index == 0 else "td"
            parts.append("<tr>" + "".join(f"<{tag}>{html.escape(_text(c))}</{tag}>" for c in row) + "</tr>")
        parts.append("</table>")
    return "\n".join(parts)


def _to_xml(tag: str, value: Any) -> ElementTree.Element:
    name = re.sub(r"[^\w.\-\u0e31\u0e34-\u0e3a\u0e47-\u0e4e]", "_", tag)  # Thai vowels and tone marks are allowed
    if not name or not (name[0].isalpha() or name[0] == "_"):
        name = f"_{name}"
    node = ElementTree.Element(name)
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).startswith("@") and not isinstance(item, (dict, list)):
                node.set(str(key)[1:], _text(item))
            elif key == "#text":
                node.text = _text(item)
            elif isinstance(item, list):
                node.extend(_to_xml(str(key), child) for child in item)
            else:
                node.append(_to_xml(str(key), item))
    elif isinstance(value, list):
        node.extend(_to_xml("item", child) for child in value)
    else:
        node.text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", _text(value))
    return node

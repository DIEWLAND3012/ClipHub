"""Microsoft Office or LibreOffice, when the computer has one: documents converted by them look like the original.

Office is driven by a small script run by Windows' script host, on a temporary copy of the file, with macros
off and nothing shown. Only the hidden Office process a conversion started is ever closed, never the user's.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from core.errors import TaskCancelledError, ToolFailedError

TIMEOUT = 300  # seconds; a document that takes longer is stuck on a dialog nobody can see

# file format numbers of SaveAs, per application
WORD = {"docx": 16, "doc": 0, "pdf": 17, "rtf": 6, "odt": 23, "txt": 7}
EXCEL = {"xlsx": 51, "xls": 56, "ods": 60, "pdf": 0}
POWERPOINT = {"pptx": 24, "ppt": 1, "pdf": 32, "odp": 35}
_APPS = {"word": ("Word.Application", "WINWORD.EXE", WORD), "excel": ("Excel.Application", "EXCEL.EXE", EXCEL),
         "powerpoint": ("PowerPoint.Application", "POWERPNT.EXE", POWERPOINT)}
APP_NAMES = {"word": "Microsoft Word", "excel": "Microsoft Excel", "powerpoint": "Microsoft PowerPoint"}
_FAMILY = {
    "word": {"docx", "docm", "doc", "dotx", "odt", "rtf"},
    "excel": {"xlsx", "xlsm", "xlsb", "xls", "ods"},
    "powerpoint": {"pptx", "pptm", "ppt", "ppsx", "pps", "odp"},
}

# A made-up password makes a protected file fail at once instead of asking for one.
_SCRIPT = r'''
Set args = WScript.Arguments
app = args(0) : src = args(1) : dst = args(2) : fmt = CLng(args(3))
Const NOPE = "cliphub-no-password"
If app = "word" Then
  Set w = CreateObject("Word.Application")
  w.Visible = False : w.DisplayAlerts = 0 : w.AutomationSecurity = 3
  On Error Resume Next
  Set d = w.Documents.Open(src, False, True, False, NOPE)
  If Err.Number = 0 Then
    If fmt = 7 Then
      d.SaveAs2 dst, fmt, , , , , , , , , , 65001
    Else
      d.SaveAs2 dst, fmt
    End If
  End If
  code = Err.Number : text = Err.Description
  d.Close 0
  w.Quit 0
ElseIf app = "excel" Then
  Set w = CreateObject("Excel.Application")
  w.Visible = False : w.DisplayAlerts = False : w.AutomationSecurity = 3
  On Error Resume Next
  Set d = w.Workbooks.Open(src, 0, True, , NOPE)
  If Err.Number = 0 Then
    If fmt = 0 Then
      d.ExportAsFixedFormat 0, dst
    Else
      d.SaveAs dst, fmt
    End If
  End If
  code = Err.Number : text = Err.Description
  d.Close False
  w.Quit
Else
  Set w = CreateObject("PowerPoint.Application")
  On Error Resume Next
  w.AutomationSecurity = 3
  Err.Clear
  Set d = w.Presentations.Open(src & "::" & NOPE, True, False, False)
  If Err.Number = 0 Then d.SaveAs dst, fmt
  code = Err.Number : text = Err.Description
  d.Close
  If w.Presentations.Count = 0 Then w.Quit
End If
If code <> 0 Then
  WScript.Echo text
  WScript.Quit 1
End If
'''

_lock = threading.Lock()  # one Office job at a time


def _registered(prog_id: str) -> bool:
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id + "\\CLSID"))
        return True
    except (ImportError, OSError):
        return False


@lru_cache(maxsize=None)
def office_app(name: str) -> bool:
    return sys.platform == "win32" and _registered(_APPS[name][0]) and shutil.which("cscript") is not None


@lru_cache(maxsize=None)
def libreoffice() -> str | None:
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for path in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                 "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if Path(path).is_file():
            return path
    return None


def family_of(ext: str) -> str | None:
    return next((name for name, exts in _FAMILY.items() if ext in exts), None)


def engine_for(source_ext: str, target_ext: str) -> str | None:
    """word | excel | powerpoint | libreoffice, or None when no installed program can do it."""
    family = family_of(source_ext)
    if family is None or target_ext not in _APPS[family][2]:
        return None
    if office_app(family):
        return family
    return "libreoffice" if libreoffice() else None


def engine_name(engine: str) -> str:
    return APP_NAMES.get(engine, "LibreOffice")


def convert(source: Path, target: Path, source_ext: str, target_ext: str,
            is_cancelled: Callable[[], bool] = lambda: False) -> None:
    """Convert with the installed program. `target` may have any name; the format is target_ext."""
    engine = engine_for(source_ext, target_ext)
    if engine is None:
        raise ToolFailedError("เครื่องนี้ไม่มี Microsoft Office หรือ LibreOffice สำหรับแปลงไฟล์นี้")
    while not _lock.acquire(timeout=0.2):
        if is_cancelled():
            raise TaskCancelledError("ยกเลิกงานแล้ว")
    folder = Path(tempfile.mkdtemp(prefix="cliphub-office-"))
    try:
        copy = folder / f"source.{source_ext}"  # a plain name, and never the user's own file
        shutil.copyfile(source, copy)
        if engine == "libreoffice":
            out = folder / "out" / f"source.{target_ext}"
            _run([libreoffice() or "soffice", "--headless", "--norestore",
                  f"-env:UserInstallation={(folder / 'profile').as_uri()}",
                  "--convert-to", target_ext, "--outdir", str(out.parent), str(copy)], is_cancelled, None)
        else:
            out = folder / f"result.{target_ext}"
            script = folder / "convert.vbs"
            script.write_text(_SCRIPT, encoding="ascii")
            _run(["cscript", "//nologo", "//B", str(script), engine, str(copy), str(out),
                  str(_APPS[engine][2][target_ext])], is_cancelled, _APPS[engine][1])
        if not out.is_file() or not out.stat().st_size:
            raise ToolFailedError(f"{engine_name(engine)} แปลงไฟล์นี้ไม่ได้ ไฟล์อาจเสียหายหรือมีรหัสผ่าน")
        shutil.copyfile(out, target)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        _lock.release()


def _run(command: list[str], is_cancelled: Callable[[], bool], app_exe: str | None) -> None:
    started = time.time()
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=flags)
    while process.poll() is None:
        cancelled = is_cancelled()
        if cancelled or time.time() - started > TIMEOUT:
            process.kill()
            process.wait()
            if app_exe:
                _close_hidden(app_exe, started)
            if cancelled:
                raise TaskCancelledError("ยกเลิกงานแล้ว")
            raise ToolFailedError("โปรแกรมเอกสารไม่ตอบสนอง ลองเปิดไฟล์นี้ดูว่ามีหน้าต่างถามอะไรค้างอยู่หรือไม่")
        time.sleep(0.1)


def _close_hidden(app_exe: str, started: float) -> None:
    """End the Office process this conversion started: launched by automation, and after we began."""
    if app_exe == "POWERPNT.EXE":
        return  # PowerPoint has a single process, which may hold the user's own slides
    age = int(time.time() - started) + 2
    query = (f"Get-CimInstance Win32_Process -Filter \"Name='{app_exe}'\" | Where-Object {{ "
             f"$_.CommandLine -like '*-Embedding*' -and $_.CreationDate -gt (Get-Date).AddSeconds(-{age}) }} | "
             "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", query], capture_output=True,
                   timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)

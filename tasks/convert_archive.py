"""Archives: the files inside go from one container to another through a temporary, uncompressed copy.

ZIP and TAR are read by Python, 7Z by py7zr, and RAR / ISO / CAB by the libarchive that ships with Windows and
macOS. Entries are only ever copied as data, never unpacked by their own path, so an archive with names like
"../../evil.exe" cannot write outside the temporary file.
"""
from __future__ import annotations

import ctypes
import io
import os
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO

from core.errors import ToolFailedError
from tasks.formats import canonical, ext_of

_TAR_MODE = {"tar": "", "tar.gz": "gz", "tar.bz2": "bz2", "tar.xz": "xz"}
_NATIVE = {"rar", "cbr", "iso", "cab"}
PASSWORD = "ไฟล์นี้มีรหัสผ่าน แปลงไม่ได้"
BROKEN = "เปิดไฟล์บีบอัดนี้ไม่ได้ ไฟล์อาจเสียหาย"
BLOCK = 1024 * 1024


@dataclass
class Entry:
    name: str
    size: int
    mtime: float
    is_dir: bool = False


def _clean(name: str) -> str:
    """A relative path with forward slashes and no '..', whatever the archive claims."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    if parts and len(parts[0]) == 2 and parts[0][1] == ":":
        parts = parts[1:]
    return "/".join(parts)


# --- reading -----------------------------------------------------------------------------------
def entries(source: Path, workdir: Path) -> Iterator[tuple[Entry, IO[bytes] | None]]:
    """Every file and folder inside, with a stream for the files."""
    ext = canonical(ext_of(source))
    if ext in ("zip", "cbz"):
        yield from _from_zip(source)
    elif ext in _TAR_MODE:
        yield from _from_tar(source)
    elif ext in ("7z", "cb7"):
        yield from _from_7z(source, workdir)
    elif ext in _NATIVE:
        yield from _from_native(source)
    else:  # a plain file, to be packed
        stat = source.stat()
        with open(source, "rb") as stream:
            yield Entry(source.name, stat.st_size, stat.st_mtime), stream


def _zip_name(info: zipfile.ZipInfo) -> str:
    """Old Windows programs store Thai names in the local code page without saying so."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for encoding in ("ascii", "utf-8", "cp874"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def _from_zip(source: Path):
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if info.flag_bits & 0x1:
                raise ToolFailedError(PASSWORD)
            try:
                mtime = datetime(*info.date_time).timestamp()
            except (ValueError, OSError, OverflowError):
                mtime = 0.0
            entry = Entry(_zip_name(info), info.file_size, mtime, info.is_dir())
            if entry.is_dir:
                yield entry, None
            else:
                with archive.open(info) as stream:
                    yield entry, stream


def _from_tar(source: Path):
    with tarfile.open(source, "r:*") as archive:
        for info in archive:
            if info.isdir():
                yield Entry(info.name, 0, info.mtime, True), None
            elif info.isfile() or info.islnk():  # links to files inside become copies; symlinks are left out
                try:
                    stream = archive.extractfile(info)
                except KeyError:
                    continue
                if stream is not None:
                    size = info.size if info.isfile() else archive.getmember(info.linkname).size
                    yield Entry(info.name, size, info.mtime), stream


def _from_7z(source: Path, workdir: Path):
    import py7zr
    with py7zr.SevenZipFile(source) as archive:
        if archive.needs_password():
            raise ToolFailedError(PASSWORD)
        infos = archive.list()
        folder = workdir / "7z"
        folder.mkdir()
        archive.extractall(folder)  # py7zr refuses names that leave the folder
    root = folder.resolve()
    for info in infos:
        mtime = info.creationtime.timestamp() if info.creationtime else 0.0
        if info.is_directory:
            yield Entry(info.filename, 0, mtime, True), None
            continue
        path = folder / info.filename
        if path.is_symlink() or not path.is_file() or root not in path.resolve().parents:
            continue
        with open(path, "rb") as stream:
            yield Entry(info.filename, path.stat().st_size, mtime), stream


class _NativeStream:
    """The current entry of a libarchive reader, as a file-like object."""

    def __init__(self, lib, handle) -> None:
        self._lib, self._handle = lib, handle
        self._buffer = ctypes.create_string_buffer(BLOCK)

    def read(self, size: int = BLOCK) -> bytes:
        got = self._lib.archive_read_data(self._handle, self._buffer, min(size if size > 0 else BLOCK, BLOCK))
        if got < 0:
            raise ToolFailedError(_native_error(self._lib, self._handle))
        return self._buffer.raw[:got]


def _native_error(lib, handle) -> str:
    text = (lib.archive_error_string(handle) or b"").decode("utf-8", "replace").lower()
    return PASSWORD if "encrypt" in text or "passphrase" in text or "password" in text else BROKEN


def _native_library():
    name = r"C:\Windows\System32\archiveint.dll" if sys.platform == "win32" else "/usr/lib/libarchive.2.dylib"
    if sys.platform.startswith("linux"):
        name = "libarchive.so.13"
    try:
        lib = ctypes.CDLL(name)
    except OSError as exc:
        raise ToolFailedError("ระบบปฏิบัติการนี้ไม่มีตัวอ่านไฟล์ RAR / ISO / CAB") from exc
    pointer = ctypes.c_void_p
    lib.archive_read_new.restype = pointer
    lib.archive_error_string.restype = ctypes.c_char_p
    lib.archive_entry_pathname_w.restype = ctypes.c_wchar_p
    lib.archive_entry_size.restype = ctypes.c_int64
    lib.archive_entry_mtime.restype = ctypes.c_longlong
    lib.archive_read_data.restype = ctypes.c_ssize_t
    lib.archive_read_data.argtypes = [pointer, pointer, ctypes.c_size_t]
    lib.archive_read_next_header.argtypes = [pointer, ctypes.POINTER(pointer)]
    lib.archive_read_open_filename_w.argtypes = [pointer, ctypes.c_wchar_p, ctypes.c_size_t]
    for name in ("archive_read_support_filter_all", "archive_read_support_format_all", "archive_read_free",
                 "archive_error_string", "archive_entry_pathname_w", "archive_entry_size", "archive_entry_mtime",
                 "archive_entry_filetype", "archive_entry_is_encrypted"):
        getattr(lib, name).argtypes = [pointer]
    return lib


def _from_native(source: Path):
    lib = _native_library()
    handle = lib.archive_read_new()
    try:
        lib.archive_read_support_filter_all(handle)
        lib.archive_read_support_format_all(handle)
        if lib.archive_read_open_filename_w(handle, str(source), 65536) != 0:
            raise ToolFailedError(_native_error(lib, handle))
        item = ctypes.c_void_p()
        while True:
            code = lib.archive_read_next_header(handle, ctypes.byref(item))
            if code == 1:  # end of archive
                return
            if code not in (0, -20):  # -20 is only a warning
                raise ToolFailedError(_native_error(lib, handle))
            name = lib.archive_entry_pathname_w(item)
            if not name:
                raise ToolFailedError("อ่านชื่อไฟล์ข้างในไม่ได้")
            if lib.archive_entry_is_encrypted(item):
                raise ToolFailedError(PASSWORD)
            kind = lib.archive_entry_filetype(item) & 0o170000
            entry = Entry(name, lib.archive_entry_size(item), lib.archive_entry_mtime(item), kind == 0o040000)
            if entry.is_dir:
                yield entry, None
            elif kind == 0o100000:
                yield entry, _NativeStream(lib, handle)
    finally:
        lib.archive_read_free(handle)


# --- writing -------------------------------------------------------------------------------------
def convert_archive(source: Path, output: Path, target: str, progress: Callable[[float], None] = lambda _f: None,
                    check: Callable[[], None] = lambda: None) -> int:
    """Repack `source` as `target`. Returns how many files went in."""
    # Next to the output: archives can be larger than the system drive's free space.
    with tempfile.TemporaryDirectory(prefix=".cliphub-", dir=output.parent) as folder:
        workdir = Path(folder)
        try:
            return _repack(source, output, target, workdir, progress, check)
        except (zipfile.BadZipFile, tarfile.TarError, EOFError) as exc:
            raise ToolFailedError(BROKEN) from exc
        except OSError as exc:
            if getattr(exc, "errno", None) == 28:
                raise ToolFailedError("พื้นที่ในไดรฟ์ไม่พอสำหรับแตกไฟล์") from exc
            raise
        except Exception as exc:
            if type(exc).__module__.split(".")[0] in ("py7zr", "_lzma", "zlib", "lzma"):
                raise ToolFailedError(PASSWORD if "Password" in type(exc).__name__ else BROKEN) from exc
            raise


def _repack(source, output, target, workdir, progress, check) -> int:
    total = max(source.stat().st_size, 1)
    written = count = 0
    seen: set[str] = set()

    def copy(stream, out) -> None:
        nonlocal written
        while block := stream.read(BLOCK):
            check()
            out.write(block)
            written += len(block)
            # Unpacked data is larger than the archive; this creeps towards the end without passing it.
            progress(min(written / (written + total), 0.95))

    with _writer(output, target, workdir, check) as add:
        for entry, stream in entries(source, workdir):
            check()
            name = _clean(entry.name)
            if not name:
                continue
            if entry.is_dir:
                if name not in seen:
                    add(Entry(name, 0, entry.mtime, True), None, copy)
                seen.add(name)
                continue
            if name in seen:
                continue
            seen.add(name)
            add(Entry(name, entry.size, entry.mtime), stream, copy)
            count += 1
    progress(1.0)
    return count


class _CheckedFile(io.FileIO):
    """A file that can be cancelled while a library reads it: compressing one large file takes minutes."""

    check = staticmethod(lambda: None)

    def read(self, size: int = -1) -> bytes:
        self.check()
        return super().read(size)


class _CheckedPath(type(Path())):  # py7zr opens the path it is given
    def open(self, mode="r", *args, **kwargs):  # noqa: A003
        if mode != "rb":
            return super().open(mode, *args, **kwargs)
        file = _CheckedFile(str(self), "rb")
        file.check = self.check
        return file


class _writer:  # noqa: N801 - used like a function
    """with _writer(...) as add: add(entry, stream, copy)"""

    def __init__(self, output: Path, target: str, workdir: Path, check: Callable[[], None]) -> None:
        self.target, self.workdir, self.check = target, workdir, check
        if target == "zip":
            self.archive = zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=6)
        elif target == "7z":
            import py7zr
            self.archive = py7zr.SevenZipFile(output, "w")
        else:
            self.archive = tarfile.open(output, f"w:{_TAR_MODE[target]}", format=tarfile.PAX_FORMAT)

    def __enter__(self):
        return self.add

    def __exit__(self, *exc_info) -> None:
        self.archive.close()

    def add(self, entry: Entry, stream, copy) -> None:
        if self.target == "zip":
            moment = datetime.fromtimestamp(max(entry.mtime, 315619200)).timetuple()[:6]  # ZIP starts in 1980
            info = zipfile.ZipInfo(entry.name + ("/" if entry.is_dir else ""), moment)
            info.compress_type = zipfile.ZIP_STORED if entry.is_dir else zipfile.ZIP_DEFLATED
            info.external_attr = (0o40755 << 16 | 0x10) if entry.is_dir else 0o100644 << 16
            if entry.is_dir:
                self.archive.writestr(info, b"")
            else:
                with self.archive.open(info, "w", force_zip64=True) as out:
                    copy(stream, out)
            return
        if self.target == "7z":
            if entry.is_dir:
                empty = self.workdir / "empty"
                empty.mkdir(exist_ok=True)
                self.archive.write(empty, entry.name)
                return
            temp = self._spool(entry, stream, copy)
            checked = _CheckedPath(temp)
            checked.check = self.check
            self.archive.write(checked, entry.name)
            temp.unlink()
            return
        info = tarfile.TarInfo(entry.name)
        info.mtime = int(entry.mtime)
        if entry.is_dir:
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            self.archive.addfile(info)
            return
        temp = self._spool(entry, stream, copy)  # a tar header needs the exact size first
        info.size = temp.stat().st_size
        with _CheckedFile(str(temp), "rb") as data:
            data.check = self.check
            self.archive.addfile(info, data)
        temp.unlink()

    def _spool(self, entry: Entry, stream, copy) -> Path:
        temp = self.workdir / "entry"
        with open(temp, "wb") as out:
            copy(stream, out)
        if entry.mtime > 0:
            os.utime(temp, (entry.mtime, entry.mtime))
        return temp


def describe_archive(path: Path) -> dict:
    """Number of files inside and their unpacked size, without unpacking (0 when it would take too long)."""
    ext = canonical(ext_of(path))
    try:
        if ext in ("zip", "cbz"):
            with zipfile.ZipFile(path) as archive:
                files = [i for i in archive.infolist() if not i.is_dir()]
                return {"files": len(files), "unpacked": sum(i.file_size for i in files)}
        if ext in ("7z", "cb7"):
            import py7zr
            with py7zr.SevenZipFile(path) as archive:
                files = [i for i in archive.list() if not i.is_directory]
                return {"files": len(files), "unpacked": sum(i.uncompressed or 0 for i in files)}
    except (zipfile.BadZipFile, OSError) as exc:
        raise ToolFailedError(BROKEN) from exc
    except Exception as exc:
        raise ToolFailedError(PASSWORD if "Password" in type(exc).__name__ else BROKEN) from exc
    return {}

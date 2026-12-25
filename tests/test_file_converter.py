"""Converting files that are not video or audio. Tests needing an optional package skip without it."""
import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from core.errors import ClipHubError
from tasks.convert_archive import convert_archive
from tasks.convert_data import convert_data
from tasks.formats import CATEGORIES, canonical, category_of, ext_of, stem_of, targets_for


def needs(*packages: str):
    missing = [p for p in packages if importlib.util.find_spec(p) is None]
    return unittest.skipIf(missing, f"needs {', '.join(missing)}")


class FormatTests(unittest.TestCase):
    def test_every_extension_belongs_to_one_category(self) -> None:
        seen: dict[str, str] = {}
        for item in CATEGORIES:
            for ext in item.inputs:
                self.assertNotIn(ext, seen, f"{ext} is in {seen.get(ext)} and {item.key}")
                seen[ext] = item.key

    def test_names(self) -> None:
        self.assertEqual(ext_of("a/งาน.tar.gz"), "tar.gz")
        self.assertEqual(stem_of("a/งาน.tar.gz"), "งาน")
        self.assertEqual(category_of("X.JPEG").key, "image")
        self.assertEqual(canonical("jpeg"), "jpg")
        self.assertEqual(category_of("model.blend").key, "other")

    def test_unknown_types_can_only_be_packed(self) -> None:
        keys = {t.key for t in targets_for("model.blend")}
        self.assertIn("zip", keys)
        self.assertLessEqual(keys, {"zip", "7z", "tar", "tar.gz", "tar.xz", "tar.bz2"})


class ConversionTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def test_csv_to_json_keeps_leading_zeros(self) -> None:
        source, output = self.dir / "a.csv", self.dir / "a.json"
        source.write_text("ชื่อ,เบอร์\nสมชาย,0812345678\n", encoding="utf-8-sig")
        convert_data(source, output, "json")
        self.assertEqual(json.loads(output.read_text(encoding="utf-8"))[0]["เบอร์"], "0812345678")

    @needs("openpyxl")
    def test_text_never_becomes_a_formula(self) -> None:
        import openpyxl
        source, output = self.dir / "a.csv", self.dir / "a.xlsx"
        source.write_text("x\n=1+1\n", encoding="utf-8")
        convert_data(source, output, "xlsx")
        self.assertEqual(openpyxl.load_workbook(output).active["A2"].data_type, "s")

    def test_archive_entries_cannot_leave_the_folder(self) -> None:
        source, output = self.dir / "a.zip", self.dir / "b.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("../../evil.txt", "x")
            archive.writestr("ไทย/ok.txt", "y")
        convert_archive(source, output, "zip", lambda _f: None, lambda: None)
        with zipfile.ZipFile(output) as archive:
            names = archive.namelist()
        self.assertFalse([n for n in names if ".." in n or n.startswith("/")])
        self.assertIn("ไทย/ok.txt", names)

    @needs("PIL")
    def test_transparent_png_to_jpg_is_white(self) -> None:
        from PIL import Image
        from tasks.convert_image import convert_image
        source, output = self.dir / "a.png", self.dir / "a.jpg"
        Image.new("RGBA", (20, 10), (0, 0, 0, 0)).save(source)
        convert_image(source, output, "jpg", "high", None, lambda _f: None, lambda: None)
        with Image.open(output) as made:
            self.assertEqual((made.size, made.getpixel((5, 5))), ((20, 10), (255, 255, 255)))

    @needs("PIL")
    def test_damaged_picture_is_a_clear_error(self) -> None:
        from tasks.file_converter import FileConvertTask
        source = self.dir / "a.png"
        source.write_bytes(b"not a picture")
        with self.assertRaises(ClipHubError):
            FileConvertTask(str(source), str(self.dir / "a.jpg"), "jpg").run()
        self.assertEqual([p.name for p in self.dir.iterdir()], ["a.png"])


if __name__ == "__main__":
    unittest.main()

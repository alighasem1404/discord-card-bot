import io
import unittest
import zipfile
from pathlib import Path

from cardbot.importer import parse_import
from cardbot.storage import MAX_IMAGE_BYTES, CardBotError

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
EXAMPLE = Path(__file__).parent.parent / "examples" / "major-arcana.csv"


def make_zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class ImporterTest(unittest.TestCase):
    def test_example_file(self):
        cards = parse_import(EXAMPLE.read_bytes())
        self.assertEqual(len(cards), 22)
        self.assertTrue(all(card.description for card in cards))

    def test_excel_files(self):
        for text in ("Name,Description\nSun,\"Warm, bright\"\n", "Name;Description\nSun;Warm, bright\n"):
            card = parse_import(text.encode("utf-8-sig"))[0]
            self.assertEqual((card.name, card.description), ("Sun", "Warm, bright"))

    def test_only_name_is_required_and_blank_lines_are_ignored(self):
        self.assertEqual([c.name for c in parse_import(b"name\nSun\n\nMoon\n")], ["Sun", "Moon"])

    def test_images_are_found_in_subfolders(self):
        data = make_zip({"cards/Sun.PNG": PNG, "__MACOSX/cards/Sun.PNG": b"junk"})
        self.assertEqual(parse_import(b"name,image\nSun,sun.png\n", data)[0].image, PNG)

    def test_mistakes_are_reported(self):
        archive = make_zip({"bad.png": b"text", "big.png": PNG + b"0" * MAX_IMAGE_BYTES})
        cases = [
            (b"title\nSun\n", None, "`name` column"),
            (b"", None, "`name` column"),
            (b"name\n", None, "no cards"),
            (b"name\nSun\nsun\n", None, "Line 3.*more than once"),
            (b"name,description\nSun,a,b\n", None, "Line 2.*too many columns"),
            (b"name,description\n,text\n", None, "Line 2.*empty"),
            (b"name,image\nSun,sun.png\n", None, "no ZIP"),
            (b"name,image\nSun,sun.png\n", archive, "not in the ZIP"),
            (b"name,image\nSun,bad.png\n", archive, "must be a PNG"),
            (b"name,image\nSun,big.png\n", archive, "larger than"),
            (b"name\nSun\n", b"not a zip", "ZIP file"),
            (b"name\n\xff\xfe\n", None, "CSV UTF-8"),
        ]
        for csv_data, zip_data, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(CardBotError, message):
                parse_import(csv_data, zip_data)


if __name__ == "__main__":
    unittest.main()

"""Read cards from a CSV file, with images from an optional ZIP file."""

import csv
import io
import zipfile
import zlib
from pathlib import PurePosixPath

from .storage import MAX_CARDS_PER_SET, MAX_IMAGE_BYTES, CardBotError, NewCard, name_key, validate_card

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_ERRORS_SHOWN = 10


class ImageArchive:
    """Looks up images by file name, whatever folder of the ZIP they are in."""

    def __init__(self, data: bytes) -> None:
        self.archive = zipfile.ZipFile(io.BytesIO(data))
        self.entries = {
            PurePosixPath(info.filename).name.casefold(): info
            for info in self.archive.infolist()
            if not info.is_dir() and not info.filename.startswith("__MACOSX/")
        }
        self.unpacked = 0

    def read(self, file_name: str) -> bytes:
        info = self.entries.get(PurePosixPath(file_name.replace("\\", "/")).name.casefold())
        if info is None:
            raise CardBotError(f"image `{file_name}` is not in the ZIP file")
        # Read one byte past the limit, so an oversized file is noticed without unpacking it all.
        with self.archive.open(info) as file:
            data = file.read(MAX_IMAGE_BYTES + 1)
        self.unpacked += len(data)
        if self.unpacked > MAX_UNPACKED_BYTES:
            raise CardBotError("the images are too large in total; import them in smaller groups")
        return data


def parse_import(csv_data: bytes, zip_data: bytes | None = None) -> list[NewCard]:
    try:
        text = csv_data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CardBotError(
            "I can't read that file. Save it as **CSV UTF-8** (in Excel: Save As → CSV UTF-8)."
        ) from None

    # Excel uses semicolons in countries where the comma is the decimal separator.
    header = text.partition("\n")[0]
    delimiter = ";" if ";" in header and "," not in header else ","

    try:
        images = ImageArchive(zip_data) if zip_data is not None else None
        return _parse_rows(csv.DictReader(io.StringIO(text), delimiter=delimiter), images)
    except csv.Error as error:
        raise CardBotError(f"That isn't a valid CSV file: {error}") from None
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        raise CardBotError("I can't read that ZIP file. It may be damaged or password-protected.") from None


def _parse_rows(reader: csv.DictReader, images: ImageArchive | None) -> list[NewCard]:
    reader.fieldnames = [(field or "").strip().casefold() for field in reader.fieldnames or []]
    if "name" not in reader.fieldnames:
        raise CardBotError("The first line of the CSV must be a header with a `name` column.")

    cards: list[NewCard] = []
    errors: list[str] = []
    seen: set[str] = set()
    for row in reader:
        line = reader.line_num
        try:
            if None in row:
                raise CardBotError("too many columns; put quotes around text that contains commas")
            name = row["name"] or ""
            if not any((value or "").strip() for value in row.values()):
                continue
            if name_key(name) in seen:
                raise CardBotError(f"**{name}** is in the file more than once")
            image_name = (row.get("image") or "").strip()
            image = None
            if image_name:
                if images is None:
                    raise CardBotError("has an image, but no ZIP file of images was attached")
                image = images.read(image_name)
            cards.append(validate_card(NewCard(name, row.get("description") or "", image)))
            seen.add(name_key(name))
        except CardBotError as error:
            errors.append(f"Line {line}: {error}")
            if len(errors) >= MAX_ERRORS_SHOWN:
                break
        if len(cards) > MAX_CARDS_PER_SET:
            raise CardBotError(f"A set can have at most {MAX_CARDS_PER_SET} cards.")

    if errors:
        raise CardBotError("Nothing was imported. Please fix:\n" + "\n".join(errors)[:1800])
    if not cards:
        raise CardBotError("That CSV file has no cards in it.")
    return cards

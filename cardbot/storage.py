"""Card sets on disk: a SQLite database plus a folder of image files."""

import logging
import random
import sqlite3
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

MAX_SET_NAME = 50
MAX_CARD_NAME = 100
MAX_DESCRIPTION = 1000
MAX_SETS_PER_SERVER = 100
MAX_CARDS_PER_SET = 1000
MAX_IMAGE_BYTES = 5 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS sets (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    UNIQUE (guild_id, name_key)
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY,
    set_id INTEGER NOT NULL REFERENCES sets (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    description TEXT NOT NULL,
    image_file TEXT,
    UNIQUE (set_id, name_key)
);
"""


class CardBotError(Exception):
    """A problem whose message is safe and useful to show to the Discord user."""


@dataclass(frozen=True)
class NewCard:
    name: str
    description: str = ""
    image: bytes | None = None


@dataclass(frozen=True)
class Card:
    name: str
    description: str
    image_path: Path | None


@dataclass(frozen=True)
class CardSet:
    id: int
    name: str
    card_count: int


def name_key(name: str) -> str:
    """The form used to compare names: ignores case and extra spaces."""
    return " ".join(name.split()).casefold()


def clean_name(name: str, kind: str, limit: int) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise CardBotError(f"The {kind} name can't be empty.")
    if len(cleaned) > limit:
        raise CardBotError(f"The {kind} name can't be longer than {limit} characters.")
    return cleaned


def image_extension(data: bytes) -> str | None:
    """Identify an image from its contents, since file names can't be trusted."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def validate_card(card: NewCard) -> NewCard:
    name = clean_name(card.name, "card", MAX_CARD_NAME)
    description = card.description.strip()
    if len(description) > MAX_DESCRIPTION:
        raise CardBotError(
            f"The description of **{name}** is longer than {MAX_DESCRIPTION} characters."
        )
    if card.image is not None:
        if len(card.image) > MAX_IMAGE_BYTES:
            raise CardBotError(
                f"The image for **{name}** is larger than {MAX_IMAGE_BYTES // 1024 // 1024} MB."
            )
        if image_extension(card.image) is None:
            raise CardBotError(f"The image for **{name}** must be a PNG, JPG, GIF or WebP file.")
    return NewCard(name, description, card.image)


class Storage:
    def __init__(self, data_dir: Path) -> None:
        self.image_dir = data_dir / "images"
        self.image_dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(data_dir / "cards.db")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        self.random = random.SystemRandom()

    def close(self) -> None:
        self.db.close()

    # Sets

    def list_sets(self, guild_id: int) -> list[CardSet]:
        rows = self.db.execute(
            """SELECT sets.id, sets.name, COUNT(cards.id) AS card_count
               FROM sets LEFT JOIN cards ON cards.set_id = sets.id
               WHERE guild_id = ? GROUP BY sets.id ORDER BY sets.name_key""",
            (guild_id,),
        )
        return [CardSet(**dict(row)) for row in rows]

    def find_set(self, guild_id: int, name: str) -> CardSet | None:
        row = self.db.execute(
            """SELECT id, name,
                      (SELECT COUNT(*) FROM cards WHERE set_id = sets.id) AS card_count
               FROM sets WHERE guild_id = ? AND name_key = ?""",
            (guild_id, name_key(name)),
        ).fetchone()
        return CardSet(**dict(row)) if row else None

    def get_set(self, guild_id: int, name: str) -> CardSet:
        found = self.find_set(guild_id, name)
        if found is None:
            raise CardBotError(f"There is no set called **{name}**. Use `/sets` to see them all.")
        return found

    def create_set(self, guild_id: int, name: str) -> CardSet:
        with self.db:
            return self._insert_set(guild_id, name)

    def _insert_set(self, guild_id: int, name: str) -> CardSet:
        name = clean_name(name, "set", MAX_SET_NAME)
        if self.find_set(guild_id, name):
            raise CardBotError(f"There is already a set called **{name}**.")
        if len(self.list_sets(guild_id)) >= MAX_SETS_PER_SERVER:
            raise CardBotError(f"A server can have at most {MAX_SETS_PER_SERVER} sets.")
        cursor = self.db.execute(
            "INSERT INTO sets (guild_id, name, name_key) VALUES (?, ?, ?)",
            (guild_id, name, name_key(name)),
        )
        return CardSet(cursor.lastrowid, name, 0)

    def delete_set(self, guild_id: int, name: str) -> CardSet:
        card_set = self.get_set(guild_id, name)
        images = self.db.execute(
            "SELECT image_file FROM cards WHERE set_id = ?", (card_set.id,)
        ).fetchall()
        with self.db:
            self.db.execute("DELETE FROM sets WHERE id = ?", (card_set.id,))
        self._delete_images(row["image_file"] for row in images)
        return card_set

    # Cards

    def list_cards(self, guild_id: int, set_name: str) -> list[Card]:
        card_set = self.get_set(guild_id, set_name)
        rows = self.db.execute(
            "SELECT * FROM cards WHERE set_id = ? ORDER BY name_key", (card_set.id,)
        )
        return [self._to_card(row) for row in rows]

    def add_card(self, guild_id: int, set_name: str, card: NewCard) -> CardSet:
        card_set = self.get_set(guild_id, set_name)
        _, skipped = self._insert_cards(guild_id, card_set.name, [card])
        if skipped:
            raise CardBotError(f"**{card_set.name}** already has a card called **{skipped[0]}**.")
        return self.get_set(guild_id, set_name)

    def import_cards(
        self, guild_id: int, set_name: str, cards: Iterable[NewCard]
    ) -> tuple[int, list[str]]:
        """Add many cards, creating the set if needed. All are saved or none are.

        Returns how many were added and the names skipped because they already existed.
        """
        return self._insert_cards(guild_id, set_name, cards)

    def _insert_cards(
        self, guild_id: int, set_name: str, cards: Iterable[NewCard]
    ) -> tuple[int, list[str]]:
        cards = [validate_card(card) for card in cards]
        written: list[str] = []
        skipped: list[str] = []
        try:
            with self.db:
                card_set = self.find_set(guild_id, set_name) or self._insert_set(guild_id, set_name)
                rows = self.db.execute("SELECT name_key FROM cards WHERE set_id = ?", (card_set.id,))
                existing = {row["name_key"] for row in rows}
                added = 0
                for card in cards:
                    key = name_key(card.name)
                    if key in existing:
                        skipped.append(card.name)
                        continue
                    if len(existing) >= MAX_CARDS_PER_SET:
                        raise CardBotError(f"A set can have at most {MAX_CARDS_PER_SET} cards.")
                    image_file = None
                    if card.image is not None:
                        image_file = f"{uuid.uuid4().hex}{image_extension(card.image)}"
                        written.append(image_file)
                        (self.image_dir / image_file).write_bytes(card.image)
                    self.db.execute(
                        """INSERT INTO cards (set_id, name, name_key, description, image_file)
                           VALUES (?, ?, ?, ?, ?)""",
                        (card_set.id, card.name, key, card.description, image_file),
                    )
                    existing.add(key)
                    added += 1
        except BaseException:
            self._delete_images(written)
            raise
        return added, skipped

    def remove_card(self, guild_id: int, set_name: str, card_name: str) -> str:
        card_set = self.get_set(guild_id, set_name)
        row = self.db.execute(
            "SELECT id, name, image_file FROM cards WHERE set_id = ? AND name_key = ?",
            (card_set.id, name_key(card_name)),
        ).fetchone()
        if row is None:
            raise CardBotError(f"**{card_set.name}** has no card called **{card_name}**.")
        with self.db:
            self.db.execute("DELETE FROM cards WHERE id = ?", (row["id"],))
        self._delete_images([row["image_file"]])
        return row["name"]

    def draw(self, guild_id: int, set_name: str, count: int = 1) -> list[Card]:
        """Pick up to `count` different cards, each with the same chance."""
        cards = self.list_cards(guild_id, set_name)
        if not cards:
            raise CardBotError(f"**{set_name}** has no cards yet.")
        return self.random.sample(cards, min(count, len(cards)))

    # Helpers

    def _to_card(self, row: sqlite3.Row) -> Card:
        image = row["image_file"]
        return Card(row["name"], row["description"], self.image_dir / image if image else None)

    def _delete_images(self, names: Iterable[str | None]) -> None:
        for name in names:
            if name:
                try:
                    (self.image_dir / name).unlink(missing_ok=True)
                except OSError:
                    log.warning("Could not delete image %s", name, exc_info=True)

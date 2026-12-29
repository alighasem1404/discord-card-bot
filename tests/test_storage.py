import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from cardbot import storage as storage_module
from cardbot.storage import CardBotError, NewCard, Storage

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
SERVER = 1
OTHER_SERVER = 2


class StorageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.storage = Storage(self.path)
        self.addCleanup(lambda: self.storage.close())

    def images(self):
        return list((self.path / "images").iterdir())

    def fill(self, name, count):
        self.storage.import_cards(SERVER, name, [NewCard(f"Card {i}") for i in range(count)])

    def test_names_ignore_case_and_spacing(self):
        self.storage.create_set(SERVER, "  My   Tarot ")
        self.assertEqual(self.storage.get_set(SERVER, "my tarot").name, "My Tarot")
        with self.assertRaises(CardBotError):
            self.storage.create_set(SERVER, "MY TAROT")

    def test_blank_name_is_rejected(self):
        with self.assertRaises(CardBotError):
            self.storage.create_set(SERVER, "   ")

    def test_servers_are_separate(self):
        self.fill("tarot", 3)
        self.assertEqual(self.storage.list_sets(OTHER_SERVER), [])
        for action in (self.storage.draw, self.storage.delete_set, self.storage.list_cards):
            with self.assertRaises(CardBotError):
                action(OTHER_SERVER, "tarot")
        self.storage.create_set(OTHER_SERVER, "tarot")
        self.assertEqual(self.storage.get_set(SERVER, "tarot").card_count, 3)

    def test_draw_only_uses_the_chosen_set(self):
        self.fill("a", 5)
        self.storage.import_cards(SERVER, "b", [NewCard("Only B")])
        self.assertEqual([card.name for card in self.storage.draw(SERVER, "b", 10)], ["Only B"])

    def test_multi_draw_has_no_duplicates(self):
        self.fill("a", 10)
        for _ in range(50):
            self.assertEqual(len({card.name for card in self.storage.draw(SERVER, "a", 10)}), 10)

    def test_draws_are_evenly_spread(self):
        self.fill("a", 4)
        counts = Counter(self.storage.draw(SERVER, "a")[0].name for _ in range(8000))
        self.assertEqual(len(counts), 4)
        for count in counts.values():
            self.assertAlmostEqual(count, 2000, delta=300)  # more than 7 standard deviations

    def test_draw_from_empty_set(self):
        self.storage.create_set(SERVER, "a")
        with self.assertRaisesRegex(CardBotError, "no cards"):
            self.storage.draw(SERVER, "a")

    def test_image_is_saved_and_removed_with_its_card(self):
        self.storage.create_set(SERVER, "a")
        self.storage.add_card(SERVER, "a", NewCard("Sun", "Warm", PNG))
        card = self.storage.draw(SERVER, "a")[0]
        self.assertEqual((card.description, card.image_path.read_bytes()), ("Warm", PNG))
        self.storage.remove_card(SERVER, "a", "sun")
        self.assertEqual(self.images(), [])

    def test_deleting_a_set_deletes_cards_and_images(self):
        self.storage.create_set(SERVER, "a")
        self.storage.add_card(SERVER, "a", NewCard("Sun", image=PNG))
        self.storage.delete_set(SERVER, "a")
        self.assertEqual(self.images(), [])
        self.assertEqual(self.storage.db.execute("SELECT COUNT(*) FROM cards").fetchone()[0], 0)

    def test_bad_images_are_rejected(self):
        self.storage.create_set(SERVER, "a")
        too_big = PNG + b"0" * storage_module.MAX_IMAGE_BYTES
        for data in (b"not an image", b"", too_big):
            with self.assertRaises(CardBotError):
                self.storage.add_card(SERVER, "a", NewCard("Sun", image=data))
        self.assertEqual(self.images(), [])

    def test_duplicate_card_is_rejected(self):
        self.storage.create_set(SERVER, "a")
        self.storage.add_card(SERVER, "a", NewCard("Sun"))
        with self.assertRaisesRegex(CardBotError, "already has"):
            self.storage.add_card(SERVER, "a", NewCard("SUN", image=PNG))
        self.assertEqual(self.images(), [])

    def test_failed_import_leaves_nothing_behind(self):
        with patch.object(storage_module, "MAX_CARDS_PER_SET", 1):
            with self.assertRaises(CardBotError):
                self.storage.import_cards(
                    SERVER, "a", [NewCard("One", image=PNG), NewCard("Two", image=PNG)]
                )
        self.assertEqual(self.storage.list_sets(SERVER), [])
        self.assertEqual(self.images(), [])

    def test_import_skips_existing_cards(self):
        self.fill("a", 2)
        result = self.storage.import_cards(SERVER, "a", [NewCard("card 0"), NewCard("New")])
        self.assertEqual(result, (1, ["card 0"]))

    def test_data_survives_a_restart(self):
        self.fill("a", 2)
        self.storage.close()
        self.storage = Storage(self.path)
        self.assertEqual(self.storage.get_set(SERVER, "a").card_count, 2)


if __name__ == "__main__":
    unittest.main()

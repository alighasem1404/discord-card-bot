"""Runs the real command code against a stand-in for Discord."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
from discord import app_commands

from cardbot import bot as bot_module
from cardbot.bot import CardBot, ConfirmDelete, DrawnCard, split_into_messages
from cardbot.storage import Card, CardBotError, NewCard, Storage

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
SERVER = 1


class BotTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.storage = Storage(Path(folder.name))
        self.addCleanup(self.storage.close)
        self.bot = CardBot(self.storage)

    def interaction(self, manage_guild=True, **namespace):
        response = MagicMock(
            defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()
        )
        response.is_done.return_value = False
        return MagicMock(
            client=self.bot,
            guild_id=SERVER,
            permissions=discord.Permissions(manage_guild=manage_guild),
            namespace=SimpleNamespace(**namespace),
            response=response,
            followup=MagicMock(send=AsyncMock()),
            edit_original_response=AsyncMock(),
        )

    def upload(self, data):
        return MagicMock(size=len(data), read=AsyncMock(return_value=data))

    def command(self, group, name):
        return self.bot.tree.get_command(group).get_command(name)

    def test_commands_as_sent_to_discord(self):
        commands = {c.name: c.to_dict(self.bot.tree) for c in self.bot.tree.get_commands()}
        self.assertEqual(set(commands), {"draw", "sets", "set", "card"})
        self.assertEqual([o["name"] for o in commands["draw"]["options"]], ["set", "count"])
        self.assertEqual(
            {o["name"] for o in commands["set"]["options"]}, {"create", "delete", "import"}
        )
        self.assertEqual({o["name"] for o in commands["card"]["options"]}, {"add", "remove", "list"})
        manage = discord.Permissions(manage_guild=True).value
        for name in ("set", "card"):
            self.assertEqual(int(commands[name]["default_member_permissions"]), manage)
        for name in ("draw", "sets"):
            self.assertIsNone(commands[name]["default_member_permissions"])

    async def test_groups_require_manage_server(self):
        for name in ("set", "card"):
            group = self.bot.tree.get_command(name)
            self.assertTrue(await group.interaction_check(self.interaction()))
            with self.assertRaises(app_commands.MissingPermissions):
                await group.interaction_check(self.interaction(manage_guild=False))

    async def test_draw_shows_name_description_and_image(self):
        self.storage.create_set(SERVER, "Tarot")
        self.storage.add_card(SERVER, "tarot", NewCard("Sun", "Warm", PNG))
        interaction = self.interaction()
        await bot_module.draw.callback(interaction, "tarot", 1)
        sent = interaction.followup.send.call_args.kwargs
        embed = sent["embeds"][0]
        self.assertEqual((embed.title, embed.description), ("Sun", "Warm"))
        self.assertEqual(embed.footer.text, "Tarot")
        self.assertEqual(embed.image.url, f"attachment://{sent['files'][0].filename}")

    async def test_draw_more_than_the_set_has(self):
        self.storage.import_cards(SERVER, "a", [NewCard("One"), NewCard("Two")])
        interaction = self.interaction()
        await bot_module.draw.callback(interaction, "a", 5)
        call = interaction.followup.send.call_args
        self.assertIn("only has 2", call.args[0])
        self.assertEqual(len(call.kwargs["embeds"]), 2)

    async def test_draw_still_works_if_the_image_file_is_gone(self):
        self.storage.create_set(SERVER, "a")
        self.storage.add_card(SERVER, "a", NewCard("Sun", image=PNG))
        self.storage.list_cards(SERVER, "a")[0].image_path.unlink()
        interaction = self.interaction()
        with self.assertLogs("cardbot.bot", "WARNING"):
            await bot_module.draw.callback(interaction, "a", 1)
        self.assertEqual(interaction.followup.send.call_args.kwargs["files"], [])

    async def drawn(self, *arguments):
        interaction = self.interaction()
        await bot_module.draw.callback(interaction, *arguments)
        embeds = interaction.followup.send.call_args.kwargs["embeds"]
        return len(embeds), embeds[0].footer.text.split(" · ")[0]

    async def test_count_can_follow_the_set_name(self):
        cards = [NewCard(str(i)) for i in range(12)]
        self.storage.import_cards(SERVER, "Tarot", cards)
        self.storage.import_cards(SERVER, "My Loot", cards)
        self.assertEqual(await self.drawn("tarot"), (1, "Tarot"))
        self.assertEqual(await self.drawn("tarot 3"), (3, "Tarot"))
        self.assertEqual(await self.drawn("my loot  10 "), (10, "My Loot"))
        self.assertEqual(await self.drawn("tarot", 2), (2, "Tarot"))
        for text in ("tarot 0", "tarot 11"):
            with self.assertRaisesRegex(CardBotError, "between 1 and 10"):
                await self.drawn(text)
        choices = await bot_module.suggest_draws(self.interaction(), "tar 3")
        self.assertEqual([choice.value for choice in choices], ["Tarot 3"])
        # With one set left to choose from, every count is offered as a suggestion.
        choices = await bot_module.suggest_draws(self.interaction(), "tarot")
        self.assertEqual(
            [choice.value for choice in choices],
            ["Tarot"] + [f"Tarot {number}" for number in range(2, 11)],
        )
        choices = await bot_module.suggest_draws(self.interaction(), "")
        self.assertEqual([choice.value for choice in choices], ["My Loot", "Tarot"])
        # A set whose own name ends in a number still works.
        self.storage.import_cards(SERVER, "Tarot 3", cards)
        self.assertEqual(await self.drawn("tarot 3"), (1, "Tarot 3"))
        self.assertEqual(await self.drawn("tarot 3 2"), (2, "Tarot 3"))

    async def test_draw_from_unknown_set_fails_before_replying(self):
        interaction = self.interaction()
        with self.assertRaises(CardBotError):
            await bot_module.draw.callback(interaction, "nope", 1)
        interaction.response.defer.assert_not_called()

    def test_big_draws_are_split_to_fit_discord_limits(self):
        big_images = [DrawnCard(Card(str(i), "", None), b"0" * 5_000_000) for i in range(3)]
        self.assertEqual([len(m) for m in split_into_messages(big_images)], [1, 1, 1])
        long_text = [DrawnCard(Card(str(i), "x" * 1000, None), None) for i in range(10)]
        self.assertEqual([len(m) for m in split_into_messages(long_text)], [4, 4, 2])

    async def test_create_add_import_list_and_remove(self):
        sets, cards = self.bot.tree.get_command("set"), self.bot.tree.get_command("card")
        await self.command("set", "create").callback(sets, self.interaction(), "a")
        add = self.command("card", "add").callback
        await add(cards, self.interaction(), "a", "Sun", "Warm", self.upload(PNG))
        import_ = self.command("set", "import").callback
        await import_(sets, self.interaction(), "a", self.upload(b"name\nMoon\nSun\n"), None)
        interaction = self.interaction()
        await self.command("card", "list").callback(cards, interaction, "a")
        listing = interaction.response.send_message.call_args.args[0]
        self.assertIn("2 card(s)", listing)
        self.assertIn("Moon", listing)
        await self.command("card", "remove").callback(cards, self.interaction(), "a", "sun")
        self.assertEqual([c.name for c in self.storage.list_cards(SERVER, "a")], ["Moon"])

    async def test_delete_needs_confirmation(self):
        self.storage.create_set(SERVER, "a")
        interaction = self.interaction()
        group = self.bot.tree.get_command("set")
        await self.command("set", "delete").callback(group, interaction, "a")
        view = interaction.response.send_message.call_args.kwargs["view"]
        self.assertIsInstance(view, ConfirmDelete)
        self.assertEqual(len(self.storage.list_sets(SERVER)), 1)
        await view.confirm.callback(self.interaction())
        self.assertEqual(self.storage.list_sets(SERVER), [])

    async def test_suggestions(self):
        self.storage.import_cards(SERVER, "Tarot", [NewCard("Sun"), NewCard("Moon")])
        self.storage.create_set(SERVER, "Loot")
        choices = await bot_module.suggest_sets(self.interaction(), "TAR")
        self.assertEqual([choice.name for choice in choices], ["Tarot"])
        choices = await bot_module.suggest_cards(self.interaction(set="tarot"), "su")
        self.assertEqual([choice.name for choice in choices], ["Sun"])
        self.assertEqual(await bot_module.suggest_cards(self.interaction(set=None), ""), [])

    async def test_errors_are_explained_privately(self):
        cases = [
            (CardBotError("No such set"), "No such set"),
            (app_commands.MissingPermissions(["manage_guild"]), "Manage Server"),
        ]
        for error, expected in cases:
            interaction = self.interaction()
            await bot_module.on_command_error(interaction, error)
            call = interaction.response.send_message.call_args
            self.assertIn(expected, call.args[0])
            self.assertTrue(call.kwargs["ephemeral"])


if __name__ == "__main__":
    unittest.main()

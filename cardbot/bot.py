"""The Discord side: slash commands and how cards are shown."""

import asyncio
import io
import logging
from dataclasses import dataclass

import discord
from discord import app_commands

from .importer import MAX_CSV_BYTES, MAX_ZIP_BYTES, parse_import
from .storage import (
    MAX_CARD_NAME,
    MAX_DESCRIPTION,
    MAX_IMAGE_BYTES,
    MAX_SET_NAME,
    Card,
    CardBotError,
    NewCard,
    Storage,
    name_key,
)

log = logging.getLogger(__name__)

MAX_DRAW = 10
MAX_CHOICES = 25
# Discord allows 10 MB of files and 6000 characters of embed text per message.
MESSAGE_FILE_BYTES = 9 * 1024 * 1024
MESSAGE_TEXT_CHARS = 5500

SetName = app_commands.Range[str, 1, MAX_SET_NAME]
CardName = app_commands.Range[str, 1, MAX_CARD_NAME]


class CardBot(discord.Client):
    def __init__(self, storage: Storage) -> None:
        super().__init__(
            intents=discord.Intents(guilds=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.storage = storage
        self.tree = app_commands.CommandTree(self)
        self.tree.add_command(draw)
        self.tree.add_command(list_sets)
        self.tree.add_command(SetCommands())
        self.tree.add_command(CardCommands())
        self.tree.error(on_command_error)

    async def setup_hook(self) -> None:
        commands = await self.tree.sync()
        log.info("Registered %d commands with Discord", len(commands))

    async def on_ready(self) -> None:
        log.info("Connected as %s, in %d server(s)", self.user, len(self.guilds))


async def reply(interaction: discord.Interaction, message: str, **kwargs) -> None:
    """Send a message only the person who used the command can see."""
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True, **kwargs)
    else:
        await interaction.response.send_message(message, ephemeral=True, **kwargs)


async def on_command_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
) -> None:
    cause = getattr(error, "original", error)
    if isinstance(cause, CardBotError):
        message = str(cause)
    elif isinstance(cause, app_commands.MissingPermissions):
        message = "You need the **Manage Server** permission to change card sets."
    else:
        log.error("Command failed", exc_info=cause)
        message = "Something went wrong. The details are in the bot's log."
    try:
        await reply(interaction, message)
    except discord.HTTPException:
        log.warning("Could not send an error message", exc_info=True)


# Suggestions while typing


def matching_choices(names: list[str], typed: str) -> list[app_commands.Choice[str]]:
    key = name_key(typed)
    matches = [name for name in names if key in name_key(name)]
    return [app_commands.Choice(name=name, value=name) for name in matches[:MAX_CHOICES]]


async def suggest_sets(
    interaction: discord.Interaction, typed: str
) -> list[app_commands.Choice[str]]:
    sets = interaction.client.storage.list_sets(interaction.guild_id)
    return matching_choices([card_set.name for card_set in sets], typed)


def split_count(storage: Storage, guild_id: int, text: str) -> tuple[str, int | None]:
    """Read "tarot 3" as 3 cards from "tarot", unless a set is really called "tarot 3"."""
    name, _, number = text.strip().rpartition(" ")
    if name and number.isascii() and number.isdigit() and not storage.find_set(guild_id, text):
        return name, int(number)
    return text, None


async def suggest_draws(
    interaction: discord.Interaction, typed: str
) -> list[app_commands.Choice[str]]:
    """Suggest sets, keeping a count typed after the name.

    Once only one set matches, also offer it with each count. Discord sends the suggestion
    someone picks instead of what they typed, so the counts have to be suggestions too.
    """
    name, count = split_count(interaction.client.storage, interaction.guild_id, typed)
    choices = await suggest_sets(interaction, name)
    if count is None:
        if len(choices) == 1:
            set_name = choices[0].value
            choices += [
                app_commands.Choice(name=f"{set_name} {number}", value=f"{set_name} {number}")
                for number in range(2, MAX_DRAW + 1)
            ]
        return choices
    if not 1 <= count <= MAX_DRAW:
        return []
    return [
        app_commands.Choice(name=f"{choice.name} {count}", value=f"{choice.value} {count}")
        for choice in choices
    ]


async def suggest_cards(
    interaction: discord.Interaction, typed: str
) -> list[app_commands.Choice[str]]:
    try:
        cards = interaction.client.storage.list_cards(
            interaction.guild_id, interaction.namespace.set or ""
        )
    except CardBotError:
        return []
    return matching_choices([card.name for card in cards], typed)


# Showing cards


@dataclass
class DrawnCard:
    card: Card
    image: bytes | None


def load_images(cards: list[Card]) -> list[DrawnCard]:
    drawn = []
    for card in cards:
        image = None
        if card.image_path:
            try:
                image = card.image_path.read_bytes()
            except OSError:
                log.warning("Missing image for card %r: %s", card.name, card.image_path)
        drawn.append(DrawnCard(card, image))
    return drawn


def split_into_messages(cards: list[DrawnCard]) -> list[list[DrawnCard]]:
    """Group cards so that each group fits within Discord's limits for one message."""
    messages: list[list[DrawnCard]] = []
    file_bytes = text_chars = 0
    for item in cards:
        size = len(item.image or b"")
        chars = len(item.card.name) + len(item.card.description) + 100  # 100 for the footer
        if (
            not messages
            or file_bytes + size > MESSAGE_FILE_BYTES
            or text_chars + chars > MESSAGE_TEXT_CHARS
        ):
            messages.append([])
            file_bytes = text_chars = 0
        messages[-1].append(item)
        file_bytes += size
        text_chars += chars
    return messages


@app_commands.command(description="Draw random cards from a set")
@app_commands.guild_only()
@app_commands.rename(set_name="set")
@app_commands.describe(
    set_name="Which set to draw from. Add a number to draw several, like: tarot 3",
    count="How many different cards to draw",
)
@app_commands.autocomplete(set_name=suggest_draws)
async def draw(
    interaction: discord.Interaction,
    set_name: app_commands.Range[str, 1, MAX_SET_NAME + 3],  # room for a count such as " 10"
    count: app_commands.Range[int, 1, MAX_DRAW] | None = None,
) -> None:
    storage = interaction.client.storage
    log.info("Draw requested: set=%r count=%r", set_name, count)
    if count is None:
        set_name, count = split_count(storage, interaction.guild_id, set_name)
        count = 1 if count is None else count
        if not 1 <= count <= MAX_DRAW:
            raise CardBotError(f"You can draw between 1 and {MAX_DRAW} cards at a time.")
    card_set = storage.get_set(interaction.guild_id, set_name)
    cards = storage.draw(interaction.guild_id, set_name, count)
    await interaction.response.defer()

    note = ""
    if len(cards) < count:
        note = f"**{card_set.name}** only has {len(cards)} card(s), so here they all are."

    position = 0
    for group in split_into_messages(load_images(cards)):
        embeds, files = [], []
        for item in group:
            position += 1
            embed = discord.Embed(
                title=item.card.name,
                description=item.card.description or None,
                color=discord.Color.blurple(),
            )
            footer = card_set.name
            if len(cards) > 1:
                footer += f" · {position} of {len(cards)}"
            embed.set_footer(text=footer)
            if item.image is not None:
                file_name = f"card{position}{item.card.image_path.suffix}"
                files.append(discord.File(io.BytesIO(item.image), file_name))
                embed.set_image(url=f"attachment://{file_name}")
            embeds.append(embed)
        await interaction.followup.send(note, embeds=embeds, files=files)
        note = ""


@app_commands.command(name="sets", description="List the card sets in this server")
@app_commands.guild_only()
async def list_sets(interaction: discord.Interaction) -> None:
    sets = interaction.client.storage.list_sets(interaction.guild_id)
    if not sets:
        await reply(interaction, "There are no card sets yet. Create one with `/set create`.")
        return
    # 50 sets per embed keeps the text under Discord's 4096-character limit.
    lines = [f"**{card_set.name}** ({card_set.card_count} cards)" for card_set in sets]
    pages = [lines[start : start + 50] for start in range(0, len(lines), 50)]
    embeds = [
        discord.Embed(
            title="Card sets" if number == 0 else None,
            description="\n".join(page),
            color=discord.Color.blurple(),
        )
        for number, page in enumerate(pages)
    ]
    await interaction.response.send_message(embed=embeds[0], ephemeral=True)
    for embed in embeds[1:]:
        await interaction.followup.send(embed=embed, ephemeral=True)


# Managing sets and cards


class ManagerCommands(app_commands.Group):
    """A command group for people with the Manage Server permission."""

    def __init__(self, name: str, description: str) -> None:
        super().__init__(
            name=name,
            description=description,
            guild_only=True,
            default_permissions=discord.Permissions(manage_guild=True),
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # default_permissions only hides the commands, and server admins can override it.
        if not interaction.permissions.manage_guild:
            raise app_commands.MissingPermissions(["manage_guild"])
        return True


async def read_upload(attachment: discord.Attachment, limit: int, kind: str) -> bytes:
    if attachment.size > limit:
        raise CardBotError(f"That {kind} is too large. The limit is {limit // 1024 // 1024} MB.")
    return await attachment.read()


class ConfirmDelete(discord.ui.View):
    def __init__(self, origin: discord.Interaction, set_name: str) -> None:
        super().__init__(timeout=60)
        self.origin = origin
        self.set_name = set_name

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        try:
            deleted = interaction.client.storage.delete_set(interaction.guild_id, self.set_name)
            message = f"Deleted **{deleted.name}** and its {deleted.card_count} card(s)."
        except CardBotError as error:
            message = str(error)
        await interaction.response.edit_message(content=message, view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Nothing was deleted.", view=None)

    async def on_timeout(self) -> None:
        try:
            await self.origin.edit_original_response(
                content="Timed out. Nothing was deleted.", view=None
            )
        except discord.HTTPException:
            pass


class SetCommands(ManagerCommands):
    def __init__(self) -> None:
        super().__init__("set", "Create, delete and import card sets")

    @app_commands.command(description="Create an empty card set")
    @app_commands.describe(name="Name of the new set")
    async def create(self, interaction: discord.Interaction, name: SetName) -> None:
        card_set = interaction.client.storage.create_set(interaction.guild_id, name)
        await reply(interaction, f"Created **{card_set.name}**. Add cards with `/card add`.")

    @app_commands.command(description="Delete a set and all its cards")
    @app_commands.rename(set_name="set")
    @app_commands.describe(set_name="Which set to delete")
    @app_commands.autocomplete(set_name=suggest_sets)
    async def delete(self, interaction: discord.Interaction, set_name: SetName) -> None:
        card_set = interaction.client.storage.get_set(interaction.guild_id, set_name)
        await reply(
            interaction,
            f"Delete **{card_set.name}** and its {card_set.card_count} card(s)? "
            "This can't be undone.",
            view=ConfirmDelete(interaction, card_set.name),
        )

    @app_commands.command(name="import", description="Add many cards from a CSV file")
    @app_commands.rename(set_name="set")
    @app_commands.describe(
        set_name="Set to add to (created if it doesn't exist)",
        file="CSV file with the columns name, description and image",
        images="ZIP file with the images named in the CSV",
    )
    @app_commands.autocomplete(set_name=suggest_sets)
    async def import_(
        self,
        interaction: discord.Interaction,
        set_name: SetName,
        file: discord.Attachment,
        images: discord.Attachment | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        csv_data = await read_upload(file, MAX_CSV_BYTES, "CSV file")
        zip_data = await read_upload(images, MAX_ZIP_BYTES, "ZIP file") if images else None
        cards = await asyncio.to_thread(parse_import, csv_data, zip_data)
        added, skipped = interaction.client.storage.import_cards(
            interaction.guild_id, set_name, cards
        )
        message = f"Added {added} card(s) to **{set_name}**."
        if skipped:
            message += f"\nSkipped {len(skipped)} already in the set: {', '.join(skipped)}"
        await reply(interaction, message[:2000])


class CardCommands(ManagerCommands):
    def __init__(self) -> None:
        super().__init__("card", "Add, remove and list cards")

    @app_commands.command(description="Add a card to a set")
    @app_commands.rename(set_name="set")
    @app_commands.describe(
        set_name="Which set to add to",
        name="Name of the card",
        description="Text shown under the name",
        image="PNG, JPG, GIF or WebP picture",
    )
    @app_commands.autocomplete(set_name=suggest_sets)
    async def add(
        self,
        interaction: discord.Interaction,
        set_name: SetName,
        name: CardName,
        description: app_commands.Range[str, 0, MAX_DESCRIPTION] = "",
        image: discord.Attachment | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        data = await read_upload(image, MAX_IMAGE_BYTES, "image") if image else None
        card_set = interaction.client.storage.add_card(
            interaction.guild_id, set_name, NewCard(name, description, data)
        )
        await reply(
            interaction,
            f"Added **{name}** to **{card_set.name}** ({card_set.card_count} cards now).",
        )

    @app_commands.command(description="Remove a card from a set")
    @app_commands.rename(set_name="set")
    @app_commands.describe(set_name="Which set the card is in", card="Which card to remove")
    @app_commands.autocomplete(set_name=suggest_sets, card=suggest_cards)
    async def remove(
        self, interaction: discord.Interaction, set_name: SetName, card: CardName
    ) -> None:
        removed = interaction.client.storage.remove_card(interaction.guild_id, set_name, card)
        await reply(interaction, f"Removed **{removed}** from **{set_name}**.")

    @app_commands.command(name="list", description="List the cards in a set")
    @app_commands.rename(set_name="set")
    @app_commands.describe(set_name="Which set to list")
    @app_commands.autocomplete(set_name=suggest_sets)
    async def list_(self, interaction: discord.Interaction, set_name: SetName) -> None:
        cards = interaction.client.storage.list_cards(interaction.guild_id, set_name)
        if not cards:
            await reply(interaction, f"**{set_name}** has no cards yet.")
            return
        lines = [card.name + (" 🖼️" if card.image_path else "") for card in cards]
        title = f"**{set_name}**: {len(cards)} card(s)"
        text = "\n".join(lines)
        if len(title) + len(text) < 1900:
            await reply(interaction, f"{title}\n{text}")
        else:
            file = discord.File(io.BytesIO(text.encode("utf-8")), "cards.txt")
            await reply(interaction, title, file=file)

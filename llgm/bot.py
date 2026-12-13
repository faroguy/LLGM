"""The Discord play-by-post bot. Rules of play and game handling are in bot_core.py; this file is only the Discord side.

The bot token is kept in the system keyring (never put it in a file). Save it once:

    python bot.py --set-token

The DISCORD_BOT_TOKEN environment variable overrides the saved token (use it where there's no keyring, e.g. a
headless Linux server). The game channel is discord.game_parent_channel_id in config.json, or the DISCORD_CHANNEL_ID
environment variable. Then:

    python bot.py

The host is the owner of the Discord application unless discord.host_user_id is set.
"""
import asyncio
import os
import sys

import discord
from discord import app_commands

from llgm import bot_core
from llgm.bot_core import Hub, Refused, load_settings, split_message

SEVEN_DAYS = 10080  # minutes: the longest auto-archive Discord offers
MAX_BUTTONS = 25


async def open_thread(parent, name, starter):
    """A new game's thread: a post in a forum channel, or a public thread in a text channel. A forum post can't exist
    without a first message, so `starter` is that message."""
    if isinstance(parent, discord.ForumChannel):
        created = await parent.create_thread(name=name[:100], content=starter, auto_archive_duration=SEVEN_DAYS)
        return created.thread
    return await parent.create_thread(name=name[:100], type=discord.ChannelType.public_thread,
                                      auto_archive_duration=SEVEN_DAYS)


class DiscordSurface:
    """What bot_core needs from Discord. Pings are off for everything except the users a prompt names."""

    def __init__(self, client):
        self.client = client
        self.typers = {}

    async def channel(self, channel_id):
        return self.client.get_channel(channel_id) or await self.client.fetch_channel(channel_id)

    async def post(self, thread_id, text, ping=()):
        channel = await self.channel(thread_id)
        await channel.send(text, allowed_mentions=self.mentions(ping))

    @staticmethod
    def mentions(users):
        if not users:
            return discord.AllowedMentions.none()
        return discord.AllowedMentions(everyone=False, roles=False, replied_user=False,
                                       users=[discord.Object(id=u) for u in users])

    async def host_log(self, text):
        settings = self.client.hub.settings
        if settings.host_log_channel_id:
            target = await self.channel(settings.host_log_channel_id)
        else:
            target = await self.client.fetch_user(settings.host_user_id)
        await target.send(text, allowed_mentions=discord.AllowedMentions.none())

    async def ack(self, message):
        await message.add_reaction("✅")

    async def refuse(self, message, text):
        await message.add_reaction("❌")
        await message.reply(text, mention_author=False, allowed_mentions=discord.AllowedMentions.none())

    async def set_typing(self, thread_id, on):
        task = self.typers.get(thread_id)
        if on and (task is None or task.done()):
            self.typers[thread_id] = asyncio.create_task(self.keep_typing(thread_id))
        elif not on and task:
            task.cancel()
            del self.typers[thread_id]

    async def keep_typing(self, thread_id):
        channel = await self.channel(thread_id)
        async with channel.typing():  # refreshes itself until cancelled
            await asyncio.Event().wait()

    async def ask(self, thread_id, text, ask, user_id):
        channel = await self.channel(thread_id)
        view = AskView(self.client.hub, thread_id, ask)
        return await channel.send(text, view=view, allowed_mentions=self.mentions([user_id]))

    async def close_ask(self, message, text):
        await message.edit(content=text, view=None, allowed_mentions=discord.AllowedMentions.none())

    async def archive(self, thread_id):
        channel = await self.channel(thread_id)
        await channel.edit(archived=True)


class AskButton(discord.ui.Button):
    def __init__(self, label, value, style=discord.ButtonStyle.secondary):
        super().__init__(label=label[:80], style=style)
        self.value = value

    async def callback(self, interaction):
        await self.view.submit(interaction, self.value)


class TextAnswer(discord.ui.Modal, title="Your answer"):
    answer = discord.ui.TextInput(label="Answer", required=False, max_length=200)

    def __init__(self, view):
        super().__init__()
        self.ask_view = view

    async def on_submit(self, interaction):
        await self.ask_view.submit(interaction, self.answer.value)


class TextButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Answer", style=discord.ButtonStyle.primary)

    async def callback(self, interaction):
        refusal = self.view.not_yours(interaction.user.id)
        if refusal:
            await interaction.response.send_message(refusal, ephemeral=True)
        else:
            await interaction.response.send_modal(TextAnswer(self.view))


class AskView(discord.ui.View):
    """Buttons for a reaction prompt. The worker's own timeout decides when it closes, so the view has none."""

    def __init__(self, hub, thread_id, ask):
        super().__init__(timeout=None)
        self.hub, self.thread_id, self.ask_id = hub, thread_id, ask["id"]
        if ask["kind"] == "yes_no":
            self.add_item(AskButton("Yes", True, discord.ButtonStyle.success))
            self.add_item(AskButton("No", False, discord.ButtonStyle.danger))
        elif ask["kind"] == "choice":
            for option in ask["options"][:MAX_BUTTONS]:
                self.add_item(AskButton(option, option))
        else:
            self.add_item(TextButton())

    def not_yours(self, user_id):
        game = self.hub.session(self.thread_id)
        ask = game.asks.get(self.ask_id) if game else None
        if not ask:
            return "That question has closed."
        return None if user_id == ask["user"] else "That question is for someone else."

    async def submit(self, interaction, value):
        refusal = await self.hub.answer(self.thread_id, self.ask_id, interaction.user.id, value)
        if refusal:
            await interaction.response.send_message(refusal, ephemeral=True)
        else:
            await interaction.response.defer()  # the worker's ask_closed updates the message


class ConfirmStop(discord.ui.View):
    def __init__(self, hub, host_id, thread_id):
        super().__init__(timeout=120)
        self.hub, self.host_id, self.thread_id = hub, host_id, thread_id

    @discord.ui.button(label="Stop the game", style=discord.ButtonStyle.danger)
    async def yes(self, interaction, _button):
        await interaction.response.edit_message(content="Stopping...", view=None)
        try:
            text = await self.hub.stop(self.host_id, self.thread_id)
        except Refused as e:
            text = str(e)
        await interaction.edit_original_response(content=text)

    @discord.ui.button(label="Keep playing", style=discord.ButtonStyle.secondary)
    async def no(self, interaction, _button):
        await interaction.response.edit_message(content="Nothing changed.", view=None)


class ConfirmDelete(discord.ui.View):
    def __init__(self, hub, user_id, system, name):
        super().__init__(timeout=120)
        self.hub, self.user_id, self.system, self.name = hub, user_id, system, name

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger)
    async def yes(self, interaction, _button):
        try:
            text = self.hub.delete_character(self.user_id, self.system, self.name)
        except Refused as e:
            text = str(e)
        await interaction.response.edit_message(content=text, view=None)

    @discord.ui.button(label="Keep", style=discord.ButtonStyle.secondary)
    async def no(self, interaction, _button):
        await interaction.response.edit_message(content="Nothing changed.", view=None)


async def respond(interaction, work, ephemeral=True):
    """Answer inside Discord's three seconds by deferring, then send what the work returns or the reason it refused."""
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        text = await work()
    except Refused as e:
        text = str(e)
    for piece in split_message(text) or ["Done."]:
        await interaction.followup.send(piece, ephemeral=ephemeral, allowed_mentions=discord.AllowedMentions.none())


def add_commands(tree, client):
    hub = lambda: client.hub  # noqa: E731  (the hub is created after the commands)
    game = app_commands.Group(name="game", description="Run a game")
    seat = app_commands.Group(name="seat", description="Take or leave a character")

    async def system_names(_interaction, current):
        games = [(s, bot_core.plugins.title(s)) for s in bot_core.table.list_systems() if hub().settings.allows(s)]
        return [app_commands.Choice(name=title[:100], value=s) for s, title in sorted(games, key=lambda g: g[1].lower())
                if current.lower() in s.lower() or current.lower() in title.lower()][:25]

    async def adventure_names(interaction, current):
        system = interaction.namespace.system
        if not hub().settings.allows(system):
            return []
        return [app_commands.Choice(name=title[:100], value=folder) for folder, title in bot_core.table.list_adventures(system)
                if current.lower() in title.lower()][:25]

    async def party_names(interaction, current):
        game_here = hub().games.get(interaction.channel_id)
        names = game_here.data["party"] if game_here else []
        return [app_commands.Choice(name=n, value=n) for n in names if current.lower() in n.lower()][:25]

    @game.command(name="new", description="Host: create a game and its thread")
    @app_commands.describe(party="Optional comma-separated party; leave blank for this system's usual party")
    @app_commands.autocomplete(system=system_names, adventure=adventure_names)
    async def game_new(interaction, system: str, adventure: str, party: str | None = None):
        async def work():
            spec = hub().check_new(interaction.user.id, system, adventure, party)
            parent = await client.fetch_channel(hub().settings.game_parent_channel_id)
            thread = await open_thread(parent, spec["title"], f"A new game of {spec['title']}.")
            await hub().create_game(thread.id, spec)
            return f"Created {thread.mention}."
        await respond(interaction, work)

    @game.command(name="start", description="Host: start this thread's game")
    async def game_start(interaction):
        await respond(interaction, lambda: hub().start_game(interaction.user.id, interaction.channel_id))

    @game.command(name="status", description="Round, seats and who the table is waiting on")
    async def game_status(interaction):
        async def work():
            return hub().game_status(interaction.channel_id)
        await respond(interaction, work)

    @game.command(name="pause", description="Host: stop calling the model, e.g. to free the GPU")
    async def game_pause(interaction):
        await respond(interaction, lambda: hub().pause(interaction.user.id, interaction.channel_id))

    @game.command(name="resume", description="Host: carry on after a pause, stop or crash")
    async def game_resume(interaction):
        await respond(interaction, lambda: hub().resume(interaction.user.id, interaction.channel_id))

    @game.command(name="stop", description="Host: end the game's process and keep its save")
    async def game_stop(interaction):
        try:
            hub().require_host(interaction.user.id)
            hub().game_in(interaction.channel_id)
        except Refused as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return
        await interaction.response.send_message("Stop this game? It stays saved, and /game resume can bring it back.",
                                                view=ConfirmStop(hub(), interaction.user.id, interaction.channel_id),
                                                ephemeral=True)

    async def claim_names(interaction, current):
        return [app_commands.Choice(name=label[:100], value=value) for label, value
                in hub().claim_options(interaction.user.id, interaction.channel_id) if current.lower() in label.lower()][:25]

    @seat.command(name="claim", description="Play in this game: pick one of your own characters, or a free one")
    @app_commands.autocomplete(character=claim_names)
    async def seat_claim(interaction, character: str):
        await respond(interaction, lambda: hub().claim(interaction.user.id, interaction.channel_id, character))

    @seat.command(name="kick", description="Host: take someone out of their seat (the AI plays it)")
    async def seat_kick(interaction, user: discord.User):
        await respond(interaction, lambda: hub().kick(interaction.user.id, interaction.channel_id, user.id))

    @seat.command(name="release", description="Hand your character back to the AI")
    async def seat_release(interaction):
        await respond(interaction, lambda: hub().release(interaction.user.id, interaction.channel_id))

    @seat.command(name="assign", description="Host: give someone a character")
    @app_commands.autocomplete(character=party_names)
    async def seat_assign(interaction, user: discord.User, character: str):
        await respond(interaction, lambda: hub().assign(interaction.user.id, interaction.channel_id, user.id, character))

    @app_commands.command(name="sheet", description="Your character sheet in this game, shown only to you")
    async def sheet(interaction):
        await respond(interaction, lambda: hub().sheet(interaction.user.id, interaction.channel_id))

    @app_commands.command(name="status", description="The squad's public status")
    async def status(interaction):
        await respond(interaction, lambda: hub().public_status(interaction.channel_id), ephemeral=False)

    @app_commands.command(name="note", description="Host: a director's note for the GM's next phase")
    async def note(interaction, text: str):
        await respond(interaction, lambda: hub().note(interaction.user.id, interaction.channel_id, text))

    character = app_commands.Group(name="character", description="Your own characters, for any game here")

    async def character_systems(_interaction, current):
        games = [(s, bot_core.library.game_name(s)) for s in hub().character_systems()]
        return [app_commands.Choice(name=title[:100], value=s) for s, title in sorted(games, key=lambda g: g[1].lower())
                if current.lower() in s.lower() or current.lower() in title.lower()][:25]

    async def my_characters(interaction, current):
        system = interaction.namespace.system
        return [app_commands.Choice(name=n[:100], value=n) for n in hub().character_names(interaction.user.id, system)
                if current.lower() in n.lower()][:25]

    @character.command(name="new", description="Make a character for a game; it carries on in your DMs")
    @app_commands.autocomplete(system=character_systems)
    async def character_new(interaction, system: str):
        await interaction.response.defer(ephemeral=True)
        try:
            hub().check_new_character(interaction.user.id, system)
            dm = await interaction.user.create_dm()
            word, name = bot_core.library.noun(system), bot_core.library.game_name(system)
            first = await dm.send(f"**Let's make your {name} {word}.** Answer the questions here, with the buttons. "
                                  "There's no time limit, and nothing is saved until it's finished. "
                                  "`/character cancel` in the server stops it.")
            await hub().new_character(interaction.user.id, system, dm.id)
            text = f"Let's carry on in our DMs: {first.jump_url}"
        except Refused as e:
            text = str(e)
        except discord.Forbidden:
            text = ("I can't send you direct messages. Allow DMs from this server's members (the server's Privacy "
                    "Settings), then try again.")
        await interaction.followup.send(text, ephemeral=True)

    @character.command(name="cancel", description="Stop making the character you're making")
    async def character_cancel(interaction):
        await respond(interaction, lambda: hub().cancel_character(interaction.user.id))

    @character.command(name="list", description="Your characters, shown only to you")
    @app_commands.autocomplete(system=character_systems)
    async def character_list(interaction, system: str | None = None):
        async def work():
            return hub().list_characters(interaction.user.id, system)
        await respond(interaction, work)

    @character.command(name="show", description="One of your characters in full, shown only to you")
    @app_commands.autocomplete(system=character_systems, name=my_characters)
    async def character_show(interaction, system: str, name: str):
        async def work():
            return hub().show_character(interaction.user.id, system, name)
        await respond(interaction, work)

    @character.command(name="delete", description="Delete one of your characters")
    @app_commands.autocomplete(system=character_systems, name=my_characters)
    async def character_delete(interaction, system: str, name: str):
        try:
            hub().check_delete_character(interaction.user.id, system, name)
        except Refused as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return
        await interaction.response.send_message(f"Delete {name}? This can't be undone.",
                                                view=ConfirmDelete(hub(), interaction.user.id, system, name), ephemeral=True)

    for command in (game, seat, character, sheet, status, note):
        tree.add_command(command)


class TableBot(discord.Client):
    def __init__(self, settings):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.settings = settings
        self.tree = app_commands.CommandTree(self)
        add_commands(self.tree, self)
        self.hub = Hub(DiscordSurface(self), settings)
        self.games_resumed = False

    async def setup_hook(self):
        if not self.settings.host_user_id:
            self.settings.host_user_id = (await self.application_info()).owner.id
        parent = await self.fetch_channel(self.settings.game_parent_channel_id)
        guild = discord.Object(id=parent.guild.id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

    async def on_ready(self):
        print(f"Connected as {self.user}. Host user id: {self.settings.host_user_id}. Press Ctrl+C to stop.", flush=True)
        if self.games_resumed:  # on_ready also fires after a reconnect
            return
        self.games_resumed = True
        for thread_id in list(self.hub.games):
            if self.hub.keeps_open(thread_id):
                await self.keep_thread_open(thread_id)
        await self.hub.resume_all()

    async def keep_thread_open(self, thread_id):
        try:
            thread = await self.fetch_channel(thread_id)
            if thread.archived:
                await thread.edit(archived=False)
        except discord.DiscordException as e:
            self.hub.write_log(f"Couldn't reopen thread {thread_id}: {e}")

    async def on_message(self, message):
        if not message.author.bot and message.channel.id in self.hub.games:
            await self.hub.on_message(message.channel.id, message.author.id, message.content, message)

    async def on_raw_thread_update(self, payload):
        """Discord archives idle threads, and play-by-post can go quiet that long."""
        if payload.data.get("thread_metadata", {}).get("archived") and self.hub.keeps_open(payload.thread_id):
            await self.keep_thread_open(payload.thread_id)

    async def close(self):
        await self.hub.shutdown()
        await super().close()


KEYRING_SERVICE, KEYRING_NAME = "LLGM", "DISCORD_BOT_TOKEN"


def saved_token():
    """The token from the system keyring (Windows Credential Manager, macOS Keychain, or the Secret Service on
    Linux), or None if it isn't saved there or no keyring is available."""
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, KEYRING_NAME)
    except Exception:
        return None


def set_token():
    import getpass
    import keyring
    token = getpass.getpass("Paste the bot token (it won't be shown), then press Enter: ").strip()
    if not token:
        sys.exit("No token entered; nothing saved.")
    try:
        keyring.set_password(KEYRING_SERVICE, KEYRING_NAME, token)
    except Exception as e:  # e.g. a Linux server with no Secret Service running
        sys.exit(f"Couldn't save to the system keyring ({e}). Set the DISCORD_BOT_TOKEN environment variable instead.")
    print(f"Saved to the system keyring as {KEYRING_SERVICE} / {KEYRING_NAME}.")


def main():
    if "--set-token" in sys.argv[1:]:
        return set_token()
    token = os.environ.get("DISCORD_BOT_TOKEN") or saved_token()
    settings = load_settings()
    if not token or not settings.game_parent_channel_id:
        missing = [what for what, ok in (("the bot token", token), ("the game channel id", settings.game_parent_channel_id))
                   if not ok]
        sys.exit(f"Missing {' and '.join(missing)}.\n\n{__doc__}")
    try:
        TableBot(settings).run(token)
    except discord.PrivilegedIntentsRequired:
        sys.exit("Turn on Message Content Intent on the Bot page of the Discord Developer Portal, then run this again.")
    except discord.LoginFailure:
        sys.exit("Discord rejected the bot token. Save a fresh one with: python bot.py --set-token")


if __name__ == "__main__":
    main()

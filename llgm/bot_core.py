"""The Discord bot's logic, with no Discord in it: games, seats, the worker processes, and what gets posted where.

bot.py connects this to Discord through a small "surface" object (see DiscordSurface). Tests use a fake one, so everything
here can be exercised against real game workers without a Discord account. Rules for what may reach the thread:
GM-only lines and tracebacks go to the host log, and only the bot's own prompts ever ping anybody.
"""
import asyncio
import json
import os
import re
import sys
import traceback
from dataclasses import dataclass, field
from datetime import datetime

from llgm import config, library, plugins, roster, table

SAVES = os.path.join(table.ROOT, "saves", "discord")
MESSAGE_LIMIT = 1900  # Discord allows 2,000 characters; the margin leaves room for labels
MAX_RESTARTS = 3
LIVE = ("running", "paused")  # a worker should exist for these, including after the bot restarts


class Refused(Exception):
    """A command that can't be done; the text is shown to the person who asked."""


@dataclass
class Settings:
    host_user_id: int = 0  # 0: bot.py fills in the owner of the Discord application
    game_parent_channel_id: int = 0
    host_log_channel_id: int = 0  # 0: direct messages to the host
    reaction_timeout_minutes: float = 30
    max_post_chars: int = 1500
    allowed_systems: list = None  # the games the bot offers; None: every installed game

    def allows(self, system):
        return self.allowed_systems is None or system in self.allowed_systems
    game_settings: dict = field(default_factory=dict)  # copied into each game.json, e.g. transcript_dir


def load_settings(env=os.environ):
    d = table.CFG.get("discord", {})
    known = {k: d[k] for k in Settings.__dataclass_fields__ if k in d}
    settings = Settings(**known)
    if not settings.game_parent_channel_id and env.get("DISCORD_CHANNEL_ID", "").isdigit():
        settings.game_parent_channel_id = int(env["DISCORD_CHANNEL_ID"])
    return settings


# ---------------------------------------------------------------- text

def split_message(text, limit=MESSAGE_LIMIT):
    """Cut text into pieces Discord accepts: at paragraphs if possible, then lines, then words."""
    text, pieces = text.strip(), []
    while len(text) > limit:
        for mark in ("\n\n", "\n", " "):
            cut = text.rfind(mark, 0, limit)
            if cut >= limit // 4:
                break
        else:
            cut = limit
        pieces.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        pieces.append(text)
    return pieces


def format_post(kind, who, text):
    if kind == "result":
        lines = text.strip().split("\n")
        icon = who if who and who != "TABLE" else "🎲"  # a system can choose its own (a game without dice, say)
        return split_message("\n".join([f"> {icon} {lines[0]}"] + [f"> {line}" for line in lines[1:]]))
    return split_message(f"**{who}:** {text.strip()}")


def clean_post(text):
    """A player's words become part of the GM's prompt, so they can't carry a code block that looks like GM commands,
    and Discord's mention codes mean nothing to the model."""
    text = text.replace("```", "")
    text = re.sub(r"<@[!&]?\d+>|<#\d+>", "someone", text)
    return re.sub(r"@(everyone|here)\b", r"\1", text).strip()


def classify_post(text, max_chars):
    """("ignore", None) for out-of-character or empty, ("too_long", length), or ("turn", cleaned text)."""
    raw = text.strip()
    if not raw or raw.startswith(("((", "//")):
        return "ignore", None
    if len(raw) > max_chars:
        return "too_long", len(raw)
    cleaned = clean_post(raw)
    return ("turn", cleaned) if cleaned else ("ignore", None)


def shown_value(value):
    return {True: "Yes", False: "No", "": "(none)", None: "(none)"}.get(value, str(value))


def mention(user_id):
    return f"<@{user_id}>"


# ---------------------------------------------------------------- what can be played

def characters(system):
    with open(os.path.join(plugins.folder(system), "characters.json"), encoding="utf-8") as f:
        return [n for n in json.load(f) if not n.startswith("_")]


def default_party(system, adventure=None):
    """The adventure's own team if its adventure.json names one (a starter set's pre-made heroes), else the config's."""
    meta = os.path.join(plugins.folder(system), "adventures", str(adventure or ""), "adventure.json")
    if adventure and os.path.exists(meta):
        with open(meta, encoding="utf-8") as f:
            own = json.load(f).get("party")
        if own:
            return list(own)
    return list(table.game_settings(system).get("party", []))


def worker_env():
    """A game worker finds the llgm package and the same home folder as the bot, wherever it's started from."""
    env = dict(os.environ, LLGM_HOME=table.ROOT)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (config.PACKAGE_PARENT, env.get("PYTHONPATH")) if p)
    return env


def atomic_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- one game

class Game:
    """One game thread and its worker process."""

    def __init__(self, hub, thread_id, data):
        self.hub, self.thread_id, self.data = hub, thread_id, data
        self.dir = os.path.join(hub.root, str(thread_id))
        self.proc = self.consumer = None
        self.stopping = False
        self.restarts = 0
        self.round, self.round_label = None, None
        self.round_open = False
        self.open_seats, self.posted = set(), set()
        self.acks = {}  # seat -> Discord messages waiting for their confirmation
        self.asks = {}  # ask id -> {"handle", "question", "user"}
        self.queries, self.next_query = {}, 0

    # --- simple facts
    @property
    def status(self):
        return self.data["status"]

    @status.setter
    def status(self, value):
        self.data["status"] = value
        self.hub.save()

    @property
    def seats(self):  # str(user id) -> character
        return self.data["seats"]

    def user_of(self, character):
        return next((int(u) for u, c in self.seats.items() if c == character), None)

    def waiting(self):
        return [s for s in self.open_seats if s not in self.posted]

    @property
    def busy(self):
        return self.proc is not None and self.status == "running" and not self.round_open and not self.asks

    async def show_typing(self):
        await self.hub.surface.set_typing(self.thread_id, self.busy)

    async def post(self, text, ping=()):
        await self.hub.surface.post(self.thread_id, text, ping=ping)

    async def log(self, text):
        await self.hub.host_log(f"[{self.data['title']}] {text}")

    # --- the worker process
    def write_settings(self):
        os.makedirs(self.dir, exist_ok=True)
        s = self.hub.settings
        atomic_json(os.path.join(self.dir, "game.json"), {
            "system": self.data["system"], "adventure": self.data["adventure"], "party": self.data["party"],
            "humans": list(self.seats.values()), "owners": {seat: uid for uid, seat in self.seats.items()},
            "chosen": {s: p for s, p in self.data.get("chosen", {}).items() if p},  # players' own characters
            "reaction_timeout": s.reaction_timeout_minutes * 60, **s.game_settings})

    async def start(self):
        self.write_settings()
        self.stopping = False
        self.proc = await asyncio.create_subprocess_exec(
            *self.hub.worker_command(self.dir), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=open(os.path.join(self.dir, "worker.log"), "ab"), limit=2 ** 24, cwd=table.ROOT, env=worker_env())
        lines = asyncio.Queue()
        asyncio.create_task(self.read(self.proc, lines))
        self.consumer = asyncio.create_task(self.consume(self.proc, lines))
        if self.status == "paused":
            await self.send("pause")

    async def send(self, kind, **fields):
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return False
        try:
            proc.stdin.write((json.dumps({"type": kind, **fields}) + "\n").encode("utf-8"))
            await proc.stdin.drain()
            return True
        except (OSError, RuntimeError):  # it died just now; consume() deals with that
            return False

    async def read(self, proc, lines):
        """Query replies are answered at once, so a sheet doesn't wait behind a backlog of posts."""
        async for raw in proc.stdout:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if msg.get("type") == "reply":
                waiter = self.queries.pop(msg.get("req"), None)
                if waiter and not waiter.done():
                    waiter.set_result(msg.get("text", ""))
            else:
                lines.put_nowait(msg)
        lines.put_nowait(None)

    async def consume(self, proc, lines):
        while (msg := await lines.get()) is not None:
            try:
                await self.handle(msg)
            except Exception:  # a failed Discord call must not stop the game
                self.hub.write_log(f"[{self.data['title']}] while handling {msg.get('type')}:\n{traceback.format_exc()}")
        code = await proc.wait()
        try:
            await self.exited(code)
        except Exception:
            self.hub.write_log(f"[{self.data['title']}] after the worker exited:\n{traceback.format_exc()}")

    async def exited(self, code):
        self.proc = None
        self.round_open = False
        self.open_seats, self.posted = set(), set()
        for ask in self.asks.values():
            await self.hub.surface.close_ask(ask["handle"], f"{ask['question']}\n(The table restarted; this no longer applies.)")
        self.asks.clear()
        await self.show_typing()
        if self.stopping or self.status not in LIVE:
            return
        self.restarts += 1
        if self.restarts > MAX_RESTARTS:
            self.status = "crashed"
            await self.post("The table stopped and couldn't restart. Your last save is safe; the host has the details.")
            await self.log(f"The worker exited with code {code} {MAX_RESTARTS + 1} times. See worker.log; "
                           "/game resume tries again.")
            return
        await self.log(f"The worker exited with code {code}; restarting it ({self.restarts} of {MAX_RESTARTS}).")
        await self.start()

    async def stop_worker(self, timeout=15):
        """Everything up to the last checkpoint is saved already, so killing a worker stuck in an LLM call is safe."""
        self.stopping = True
        proc, consumer = self.proc, self.consumer
        if proc is None:
            return
        await self.send("stop")
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), timeout)
        except asyncio.TimeoutError:
            proc.kill()
        await consumer

    async def query(self, what, seat=None):
        if self.proc is None:
            raise Refused("This game isn't running right now.")
        self.next_query += 1
        req = self.next_query
        waiter = self.queries[req] = asyncio.get_running_loop().create_future()
        await self.send("query", req=req, what=what, seat=seat)
        try:
            return await asyncio.wait_for(waiter, 15)
        except asyncio.TimeoutError:
            self.queries.pop(req, None)
            raise Refused("The table didn't answer in time. Try again in a moment.")

    # --- messages from the worker
    async def handle(self, msg):
        await getattr(self, "on_" + msg.get("type", "unknown"), self.on_unknown)(msg)

    async def on_unknown(self, msg):
        self.hub.write_log(f"[{self.data['title']}] unknown worker message: {msg}")

    async def on_ready(self, msg):
        await self.send("seats", humans=list(self.seats.values()))  # in case they changed while it was starting
        if msg.get("replaying"):
            await self.post("The table restarted; this round's results are being replayed. "
                            "Anything posted after your last round summary may be repeated with new dice.")
        await self.show_typing()

    async def on_post(self, msg):
        if msg["kind"] == "gm_only":
            await self.log(msg["text"])
            return
        for piece in format_post(msg["kind"], msg["who"], msg["text"]):
            await self.post(piece)

    async def on_notice(self, msg):
        if msg.get("text"):
            for piece in split_message(msg["text"]):
                await self.post(piece)

    async def on_open_round(self, msg):
        self.restarts = 0
        self.round = msg.get("round")
        label = msg.get("label")  # a system where one character acts at a time names its own round and turn
        self.round_label = label
        self.open_seats, self.posted = set(msg["seats"]), set(msg.get("posted", []))
        self.round_open = bool(self.waiting())
        names, ping = [], []
        for seat in sorted(self.waiting()):
            user = self.user_of(seat)
            if user is None:  # released while the worker was getting here
                self.open_seats.discard(seat)
                await self.send("close", seat=seat)
            else:
                shown = (msg.get("names") or {}).get(seat, seat)  # a character's own name, where the system has one
                names.append(f"{mention(user)} ({shown})")
                ping.append(user)
        self.round_open = bool(self.waiting())
        await self.show_typing()
        if names and label:
            for seat in sorted(self.waiting()):
                panel = (msg.get("panels") or {}).get(seat)
                if panel:
                    panel = panel.replace(" /sheet, /status, /quit.", "")  # console commands; Discord has /game ones
                    await self.post("\n".join(f"> {line}" if line.strip() else ">" for line in panel.strip().split("\n")))
            await self.post(f"**{label}:** your move, {', '.join(names)}. Post your action in this thread, ending with "
                            "the tag from your panel (/game sheet shows it). You can change it by posting again until "
                            "the table moves on. Start a message with (( or // to talk out of character.", ping=ping)
        elif names:
            await self.post(f"**Round {self.round}:** your move, {', '.join(names)}. Post your action in this thread. "
                            "You can change it by posting again until everyone has posted. "
                            "Start a message with (( or // to talk out of character.", ping=ping)
        sitting_out = [c for c in self.seats.values() if c not in self.open_seats]
        if sitting_out and not label:
            await self.post(f"Not acting this round: {', '.join(sorted(sitting_out))}.")

    async def on_turn_saved(self, msg):
        queue = self.acks.get(msg["seat"], [])
        if queue:
            await self.hub.surface.ack(queue.pop(0))

    async def on_turn_rejected(self, msg):
        queue = self.acks.get(msg.get("seat"), [])
        if queue:
            await self.hub.surface.refuse(queue.pop(0), f"That post didn't count: {msg.get('reason')}.")

    async def on_ask(self, msg):
        seat = msg.get("seat")
        user = self.user_of(seat) if seat else self.hub.settings.host_user_id
        if not user:  # nobody holds that seat any more
            await self.send("answer", id=msg["id"], value=msg.get("default"))
            return
        question = msg["question"][:1700]
        if msg.get("timeout") is None:  # e.g. making a character: no rush
            text = f"{mention(user)} {question}\n(Take your time: there's no time limit.)"
        else:
            minutes = round(msg.get("timeout", 0) / 60)
            text = f"{mention(user)} {question}\n(You have {minutes} minutes. If you don't answer: " \
                   f"{shown_value(msg.get('default'))}.)"
        handle = await self.hub.surface.ask(self.thread_id, text, msg, user)
        self.asks[msg["id"]] = {"handle": handle, "question": question, "user": user}
        await self.show_typing()

    async def on_ask_closed(self, msg):
        ask = self.asks.pop(msg["id"], None)
        if ask:
            value = shown_value(msg.get("value"))
            result = f"No answer in time, so the default stands: **{value}**" if msg.get("defaulted") else f"**{value}**"
            await self.hub.surface.close_ask(ask["handle"], f"{ask['question']}\n{result}")
        await self.show_typing()

    async def on_llm_wait(self, msg):
        await self.post("The table is waiting for the model to come back. Nothing is lost.")
        await self.log(f"Model unavailable: {msg.get('error')}")

    async def on_llm_ok(self, msg):
        await self.post("The model is back. Carrying on.")

    async def on_paused(self, msg):
        if self.status != "paused":
            self.status = "paused"
        await self.show_typing()
        if msg.get("reason"):
            await self.post("The table paused itself. The host has been told.")
            await self.log(f"Paused: {msg['reason']}. /game resume carries on.")

    async def on_resumed(self, msg):
        await self.show_typing()

    async def on_ended(self, msg):
        self.status = "ended"
        await self.hub.surface.set_typing(self.thread_id, False)
        await self.post(f"**Mission over:** {msg.get('outcome')}")
        await self.hub.surface.archive(self.thread_id)

    async def on_error(self, msg):
        self.status = "crashed"
        await self.post("The table hit a problem and stopped at its last save. The host has the details.")
        await self.log(f"The game crashed:\n```\n{msg.get('traceback', '')[-1700:]}\n```\n/game resume restarts it.")


# ---------------------------------------------------------------- making a character in a player's DMs

class Creation(Game):
    """One player making one character in their DMs: a worker process of its own (worker.py sees create.json), with no
    time limit, saved only when it's finished. Not in the registry: if the bot restarts, the player starts again."""

    def __init__(self, hub, channel_id, user_id, system):
        super().__init__(hub, channel_id, {"title": f"a new {library.noun(system)}", "system": system,
                                            "status": "running", "seats": {}})
        self.user_id, self.finished = user_id, False
        self.dir = os.path.join(hub.root, "creations", str(user_id))

    @property
    def status(self):
        return self.data["status"]

    @status.setter
    def status(self, value):
        self.data["status"] = value

    def write_settings(self):
        os.makedirs(self.dir, exist_ok=True)
        job = {"system": self.data["system"], "owner": str(self.user_id)}
        if self.hub.roster_dir():
            job["roster_dir"] = self.hub.roster_dir()
        atomic_json(os.path.join(self.dir, "create.json"), job)

    async def log(self, text):
        await self.hub.host_log(f"[{mention(self.user_id)} making {self.data['title']}] {text}")

    async def show_typing(self):
        pass

    async def on_ready(self, msg):
        pass

    async def on_ask(self, msg):
        question = msg["question"][:1900]
        handle = await self.hub.surface.ask(self.thread_id, question, msg, self.user_id)
        self.asks[msg["id"]] = {"handle": handle, "question": question, "user": self.user_id}

    async def on_created(self, msg):
        self.finished = True
        word = library.noun(self.data["system"])
        await self.post(f"**{msg['name']} is saved.**\n{msg.get('summary', '')}")
        await self.post(f"To play {msg['name']}, use `/seat claim` in a {library.game_name(self.data['system'])} game's "
                        f"thread and pick them. `/character list` shows all your {word}s.")

    async def on_error(self, msg):
        self.finished = True  # exited() needn't say it again
        await self.post("Something went wrong, so this wasn't saved. The host has the details. "
                        "`/character new` starts again.")
        await self.log(f"Character creation crashed:\n```\n{msg.get('traceback', '')[-1700:]}\n```")

    async def exited(self, code):
        self.proc = None
        for ask in self.asks.values():
            await self.hub.surface.close_ask(ask["handle"], f"{ask['question']}\n(This no longer applies.)")
        self.asks.clear()
        if self.hub.creations.get(self.thread_id) is self:
            del self.hub.creations[self.thread_id]
        if not self.finished and not self.stopping:
            await self.post("Making your character stopped unexpectedly, so it wasn't saved. `/character new` starts again.")
            await self.log(f"The creation worker exited with code {code}. See {os.path.join(self.dir, 'worker.log')}.")


# ---------------------------------------------------------------- all games, and the commands

class Hub:
    def __init__(self, surface, settings, root=SAVES, worker_command=None):
        self.surface, self.settings, self.root = surface, settings, root
        self.worker_command = worker_command or (lambda game_dir: [sys.executable, "-m", "llgm.worker", game_dir])
        os.makedirs(root, exist_ok=True)
        self.path = os.path.join(root, "registry.json")
        self.games = {}
        self.creations = {}  # DM channel id -> Creation (one at a time per player)
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                for thread_id, data in json.load(f)["games"].items():
                    self.games[int(thread_id)] = Game(self, int(thread_id), data)

    def save(self):
        atomic_json(self.path, {"games": {str(k): g.data for k, g in self.games.items()}})

    def write_log(self, text):
        with open(os.path.join(self.root, "host.log"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")

    async def host_log(self, text):
        """Kept in a file as well, so a Discord failure can't lose an error report."""
        self.write_log(text)
        for piece in split_message(text):
            try:
                await self.surface.host_log(piece)
            except Exception:
                self.write_log(f"Couldn't send that to Discord:\n{traceback.format_exc()}")

    async def resume_all(self):
        for game in self.games.values():
            if game.status in LIVE:
                await game.start()

    async def shutdown(self):
        """The bot is closing; games stay running or paused in the registry, so they come back with it. A character
        still being made isn't saved, so its player is told."""
        for c in list(self.creations.values()):
            try:
                await c.post("The bot is restarting, so this character wasn't finished or saved. "
                             "`/character new` starts again once it's back.")
            except Exception:
                pass
        await asyncio.gather(*(g.stop_worker() for g in [*self.games.values(), *self.creations.values()] if g.proc),
                             return_exceptions=True)

    def session(self, channel_id):
        """The game, or the character being made, that a question was asked in."""
        return self.games.get(channel_id) or self.creations.get(channel_id)

    def keeps_open(self, thread_id):
        game = self.games.get(thread_id)
        return bool(game) and game.status in ("setup", "running", "paused", "stopped", "crashed")

    # --- checks
    def require_host(self, user_id):
        if user_id != self.settings.host_user_id:
            raise Refused("Only the host can do that.")

    def game_in(self, thread_id):
        game = self.games.get(thread_id)
        if not game:
            raise Refused("Use this inside a game's thread.")
        return game

    def seat_of(self, game, user_id):
        return game.seats.get(str(user_id))

    # --- making a game
    def check_new(self, user_id, system, adventure, party=None):
        """Only names from the discovered lists get through, so Discord input can't reach a file path."""
        self.require_host(user_id)
        systems = [s for s in table.list_systems() if self.settings.allows(s)]
        if system not in systems:
            raise Refused(f"Unknown system. Available: {plugins.titles(systems)}.")
        adventures = dict(table.list_adventures(system))
        if adventure not in adventures:
            raise Refused(f"Unknown adventure. Available: {', '.join(adventures)}.")
        known = characters(system)
        if party:
            # forgiving about what Discord sends: any separator, case, spacing ("hero1"), or a pasted "party:" label
            key = lambda s: re.sub(r"[\s ​]+", "", s).lower()
            by_key = {key(n): n for n in known}
            raw = [n.strip() for n in re.split(r"[,;\n]+", re.sub(r"^\s*party\s*:\s*", "", party, flags=re.I)) if n.strip()]
            unknown = [n for n in raw if key(n) not in by_key]
            if unknown:
                raise Refused(f"I don't know {', '.join(repr(n) for n in unknown)}. The party is names separated by commas, from: "
                              f"{', '.join(known)}.")
            names = [by_key[key(n)] for n in raw]
        else:
            names = default_party(system, adventure)
        twice = sorted({n for n in names if names.count(n) > 1})
        if not names or twice:
            raise Refused(f"{', '.join(twice)} is in the party twice." if twice else f"The party needs at least one of: {', '.join(known)}.")
        return {"system": system, "adventure": adventure, "party": names, "title": adventures[adventure]}

    async def create_game(self, thread_id, spec):
        # The party is only a suggestion until the host starts: players may bring their own characters (a seat is
        # added for them), and at the start unclaimed premade characters make way so the party keeps this size.
        game = self.games[thread_id] = Game(self, thread_id, {**spec, "seats": {}, "status": "setup",
                                                              "size": len(spec["party"])})
        self.save()
        own, system = "", spec["system"]
        if library.supported(system):
            word, make = library.noun(system), f"`/character new` and pick {library.game_name(system)}: it makes one in your DMs."
            if self.placeholders(game):
                own = (f"\n{', '.join(self.placeholders(game))} {'are seats' if len(self.placeholders(game)) > 1 else 'is a seat'} "
                       f"for your own {word}: `/seat claim` and pick one of yours. No {word} yet? {make}")
            else:
                own = (f"\nBring your own {word} instead: `/seat claim` and pick one of yours, and they take a premade "
                       f"{word}'s place. No {word} yet? {make}")
        await game.post(f"**{spec['title']}**\nParty: {', '.join(spec['party'])}\n"
                        "Take a seat with `/seat claim`. Unclaimed seats are played by the AI. The party is settled when "
                        f"the host starts the game with `/game start`.{own}")
        return game

    async def start_game(self, user_id, thread_id):
        self.require_host(user_id)
        game = self.game_in(thread_id)
        if game.status != "setup":
            raise Refused("That game has already started. To carry on after a stop, use /game resume.")
        waiting = self.needs_character(game)
        if waiting:
            word = library.noun(game.data["system"])
            raise Refused(f"Still waiting for {', '.join(mention(u) for u, _ in waiting)} to pick a {word} "
                          f"(`/character new`, then {library.game_name(game.data['system'])}, makes one). To go without them, "
                          "`/seat kick` them.")
        self.settle_party(game)
        game.status = "running"
        await game.start()
        return f"Starting with {', '.join(game.data['party'])}. The first round is on its way."

    def settle_party(self, game):
        """At the start: every seat a player holds stays, and unclaimed premade characters are dropped, last first,
        until the party is back to its suggested size (players' own characters take premade ones' places)."""
        party, system = game.data["party"], game.data["system"]
        size, held = game.data.get("size", len(party)), set(game.seats.values())
        for name in reversed(list(party)):
            if len(party) <= size:
                break
            if name not in held and not library.is_placeholder(system, name):
                party.remove(name)
        game.data.pop("added", None)
        self.save()

    # --- players' own characters in a game (llgm/library.py)
    def roster_dir(self):
        return self.settings.game_settings.get("roster_dir")

    def own_characters(self, user_id, system):
        return library.usable(system, str(user_id), self.roster_dir()) if library.supported(system) else {}

    def placeholders(self, game):
        """The party's seats for players' own characters ("Pilot 1", "Hero 2")."""
        return [s for s in game.data["party"] if library.is_placeholder(game.data["system"], s)]

    def takes_own(self, game):
        """Whether players can bring their own characters to this game: before the start, in any game that makes
        characters; after it, only back to a seat their character already has."""
        return library.supported(game.data["system"]) and (game.status == "setup" or bool(self.placeholders(game)))

    def open_seat(self, game):
        """A free seat for a player's own character. Before the start, one is added to the party if none is free
        ("Hero 3"), and taken away again if its player leaves before the start."""
        free = [s for s in self.placeholders(game) if game.user_of(s) is None]
        if free:
            return free[0]
        if game.status != "setup":
            return None
        word = library.spec(game.data["system"])["seat"]
        seat = next((f"{word} {n}" for n in range(1, 10) if f"{word} {n}" not in game.data["party"]), None)
        if seat:
            game.data.setdefault("size", len(game.data["party"]))  # games made before sizes were kept
            game.data["party"].append(seat)
            game.data.setdefault("added", []).append(seat)
        return seat

    def needs_character(self, game):
        """[(user id, seat)] for players holding a seat without having picked their character yet."""
        chosen = game.data.get("chosen", {})
        return [(int(u), s) for u, s in game.seats.items() if s in self.placeholders(game) and not chosen.get(s)]

    def in_play(self, system, user_id, name, besides=None):
        """The unfinished game this player's character is already in, if any: a character plays one game at a time."""
        for g in self.games.values():
            if g is besides or g.data["system"] != system or g.status == "ended":
                continue
            if any(p and p["owner"] == str(user_id) and p["name"] == name for p in g.data.get("chosen", {}).values()):
                return g
        return None

    def how_to_make(self, system):
        return (f"Make one with `/character new` and pick {library.game_name(system)} (anywhere in the server; it carries "
                "on in your DMs), "
                "then come back here and `/seat claim` it.")

    def claim_options(self, user_id, thread_id):
        """[(label, value)] for /seat claim: the player's own characters for this game, then the free premade ones."""
        game = self.games.get(thread_id)
        if not game:
            return []
        system, out = game.data["system"], []
        if self.takes_own(game):
            word = library.noun(system)
            own = self.own_characters(user_id, system)
            out += [(f"{n} (your {word})", n) for n in own]
            if not own:
                out.append((f"I don't have a {word} yet", "-"))
        out += [(c, c) for c in game.data["party"] if c not in self.placeholders(game) and game.user_of(c) is None]
        return out

    # --- seats
    async def claim(self, user_id, thread_id, character):
        game = self.game_in(thread_id)
        system, held = game.data["system"], self.seat_of(game, user_id)
        if self.takes_own(game):
            own = self.own_characters(user_id, system)
            name = next((n for n in own if n.lower() == str(character).strip().lower()), None)
            if name:
                return await self.bring(game, user_id, name)
            if character not in game.data["party"] or character in self.placeholders(game):
                if own:
                    raise Refused(f"Pick one of your {library.noun(system)}s: {', '.join(own)}. Or "
                                  + self.how_to_make(system)[0].lower() + self.how_to_make(system)[1:])
                if character == "-" or character in self.placeholders(game):
                    return await self.hold_for(game, user_id)  # "I don't have one yet": hold a seat while they make one
        if held:
            raise Refused(f"You already hold {held}. Use /seat release first.")
        return await self.seat(game, user_id, character)

    async def bring(self, game, user_id, name):
        """Seat a player with one of their own characters, in a free seat meant for one."""
        system, word, held = game.data["system"], library.noun(game.data["system"]), self.seat_of(game, user_id)
        chosen = game.data.setdefault("chosen", {})
        if game.status == "ended":
            raise Refused("That game is over.")
        if game.status != "setup":  # only coming back to a seat their character already has in this game
            seat = next((s for s, p in chosen.items() if p and p["owner"] == str(user_id) and p["name"] == name), None)
            if seat and not held and game.user_of(seat) is None:
                return await self.seat(game, user_id, seat)
            raise Refused(f"This game has started, so new {word}s can't join it now. Bring {name} to the next one.")
        other = self.in_play(system, user_id, name, besides=game)
        if other:
            raise Refused(f"{name} is already in another game ({other.data['title']}). A {word} plays one game at a time.")
        seat = held if held in self.placeholders(game) else None
        if seat is None:
            seat = self.open_seat(game)
            if not seat:
                raise Refused(f"Every seat for players' own {word}s is taken in this party.")
            if held:
                await self.unseat(game, user_id)
            game.seats[str(user_id)] = seat
        chosen[seat] = {"owner": str(user_id), "name": name}
        self.save()
        await game.send("seats", humans=list(game.seats.values()))
        return f"{name} is in (in the {seat} seat)."

    async def hold_for(self, game, user_id):
        """A seat for a player who hasn't made a character yet. The game can't start until they pick one (or the host
        kicks them)."""
        system = game.data["system"]
        word, held = library.noun(system), self.seat_of(game, user_id)
        if game.status != "setup":
            raise Refused(f"This game has started, so new {word}s can't join it now. For the next one: "
                          + self.how_to_make(system))
        if held in self.placeholders(game):
            raise Refused(f"You have a seat already; it's waiting for your {word}. " + self.how_to_make(system))
        seat = self.open_seat(game)
        if not seat:
            raise Refused(f"Every seat for players' own {word}s is taken in this party.")
        if held:
            await self.unseat(game, user_id)
        game.seats[str(user_id)] = seat
        self.save()
        await game.send("seats", humans=list(game.seats.values()))
        return (f"You have a seat, but you don't have a {word} for {library.game_name(system)} yet. "
                + self.how_to_make(system) + " The game can't start until you've picked one.")

    async def kick(self, host_id, thread_id, user_id):
        self.require_host(host_id)
        game = self.game_in(thread_id)
        seat = await self.unseat(game, user_id)
        if not seat:
            raise Refused("They don't hold a seat in this game.")
        await game.post(f"The host has taken {mention(user_id)} out of {seat}. The AI plays that seat now.")
        return f"Done: {seat} is free."

    async def assign(self, host_id, thread_id, user_id, character):
        self.require_host(host_id)
        game = self.game_in(thread_id)
        if character in self.placeholders(game):
            pick = game.data.get("chosen", {}).get(character)
            if game.status != "setup" and (not pick or pick["owner"] != str(user_id)):
                raise Refused(f"{character}'s character isn't theirs, so they can't play it.")
        await self.unseat(game, user_id)
        holder = game.user_of(character)
        if holder is not None:
            await self.unseat(game, holder)
        return await self.seat(game, user_id, character)

    async def release(self, user_id, thread_id):
        game = self.game_in(thread_id)
        seat = await self.unseat(game, user_id)
        if not seat:
            raise Refused("You don't hold a seat in this game.")
        return f"You've left {seat}. The AI plays that seat now."

    async def seat(self, game, user_id, character):
        if game.status == "ended":
            raise Refused("That game is over.")
        if character not in game.data["party"]:
            raise Refused(f"{character} isn't in this party: {', '.join(game.data['party'])}.")
        if game.user_of(character) is not None:
            raise Refused(f"{character} is already taken.")
        game.seats[str(user_id)] = character
        self.save()
        await game.send("seats", humans=list(game.seats.values()))
        now = game.status == "setup" or character in game.open_seats
        return f"{character} is yours." + ("" if now else " You'll start with the next round.")

    async def unseat(self, game, user_id):
        seat = game.seats.pop(str(user_id), None)
        if seat:
            if game.status == "setup":  # their character goes with them (once a game starts, it stays in it)
                game.data.get("chosen", {}).pop(seat, None)
                if seat in game.data.get("added", []):  # a seat added for them goes too
                    game.data["added"].remove(seat)
                    game.data["party"].remove(seat)
            self.save()
            await game.send("seats", humans=list(game.seats.values()))
            if seat in game.waiting():  # the round shouldn't wait for someone who left
                game.open_seats.discard(seat)
                await game.send("close", seat=seat)
                if not game.waiting():
                    game.round_open = False
                    await game.show_typing()
        return seat

    # --- playing
    async def on_message(self, thread_id, user_id, text, handle):
        """A plain message in a game thread. Only seated players' messages become declarations."""
        game = self.games.get(thread_id)
        if not game or game.status not in LIVE:
            return
        seat = self.seat_of(game, user_id)
        if not seat:
            return
        kind, value = classify_post(text, self.settings.max_post_chars)
        if kind == "ignore":
            return
        if kind == "too_long":
            await self.surface.refuse(handle, f"That's {value} characters and the limit is "
                                              f"{self.settings.max_post_chars}. Shorten it and post again.")
            return
        if not game.round_open or seat not in game.open_seats:
            # the worker would hold a post made now and count it for the next round, unread by its author
            await self.surface.refuse(handle, "The table isn't waiting on you right now, so that didn't count. "
                                              "You'll be pinged when it's your move.")
            return
        game.acks.setdefault(seat, []).append(handle)
        game.posted.add(seat)
        if not game.waiting():  # closes here, so a second post can't land after the worker moves on
            game.round_open = False
        if not await game.send("turn", seat=seat, text=value):
            game.acks[seat].pop()
            await self.surface.refuse(handle, "The table is restarting. Post that again when you're pinged.")
            return
        await game.show_typing()

    async def answer(self, thread_id, ask_id, user_id, value):
        """A button or text box was used. Returns a refusal to show that person, or None."""
        game = self.session(thread_id)
        ask = game.asks.get(ask_id) if game else None
        if not ask:
            return "That question has closed."
        if user_id != ask["user"]:
            return "That question is for someone else."
        await game.send("answer", id=ask_id, value=value)
        return None

    # --- information
    async def sheet(self, user_id, thread_id):
        game = self.game_in(thread_id)
        seat = self.seat_of(game, user_id)
        if not seat:
            raise Refused("You don't hold a seat in this game.")
        return await game.query("sheet", seat)

    async def public_status(self, thread_id):
        return await self.game_in(thread_id).query("status")

    def game_status(self, thread_id):
        game = self.game_in(thread_id)
        lines = [f"**{game.data['title']}**: {game.status}"]
        if getattr(game, "round_label", None):
            lines.append(game.round_label)
        elif game.round is not None:
            lines.append(f"Round {game.round}")
        chosen = game.data.get("chosen", {})
        seats = [f"{c}{' (' + chosen[c]['name'] + ')' if chosen.get(c) else ''}: {mention(u)}" for u, c in game.seats.items()]
        lines.append("Seats: " + (", ".join(seats) if seats else "all AI"))
        waiting = self.needs_character(game)
        if waiting and game.status == "setup":
            lines.append(f"Still to pick a {library.noun(game.data['system'])}: " + ", ".join(mention(u) for u, _ in waiting))
        if game.round_open:
            lines.append("Waiting on: " + ", ".join(sorted(game.waiting())))
        elif game.busy:
            lines.append("The table is working.")
        return "\n".join(lines)

    # --- host controls
    async def note(self, user_id, thread_id, text):
        self.require_host(user_id)
        if not await self.game_in(thread_id).send("note", text=text):
            raise Refused("This game isn't running right now.")
        return "The GM will get that note at the start of the next round."

    async def pause(self, user_id, thread_id):
        self.require_host(user_id)
        game = self.game_in(thread_id)
        if game.status != "running":
            raise Refused(f"This game is {game.status}, so there's nothing to pause.")
        game.status = "paused"
        await game.send("pause")
        await game.show_typing()
        await game.post("The host has paused the table.")
        return "Paused. The model won't be called until /game resume. A call already under way still finishes."

    async def resume(self, user_id, thread_id):
        self.require_host(user_id)
        game = self.game_in(thread_id)
        if game.status == "setup":
            raise Refused("This game hasn't started yet. Use /game start.")
        if game.status in ("running", "ended"):
            raise Refused(f"This game is {game.status}.")
        if game.proc and game.status != "paused":  # still shutting down after a crash
            await game.consumer
        game.restarts = 0
        game.status = "running"
        if game.proc:
            await game.send("resume")
            await game.show_typing()
        else:
            await game.start()
        await game.post("The table is back.")
        return "Resumed."

    async def stop(self, user_id, thread_id):
        self.require_host(user_id)
        game = self.game_in(thread_id)
        if game.status not in LIVE:
            raise Refused(f"This game is {game.status}, so there's nothing to stop.")
        game.status = "stopped"
        await game.stop_worker()
        await game.post("The host has stopped this game. It's saved, and /game resume can bring it back.")
        return "Stopped and saved."

    # --- players' characters (/character ...)
    def character_systems(self):
        return [s for s in table.list_systems() if self.settings.allows(s) and library.supported(s)]

    def check_character_system(self, system):
        """Only names from the list get through, so Discord input can't reach a file path."""
        known = self.character_systems()
        if system not in known:
            raise Refused(f"Characters can be made for: {plugins.titles(known) or 'no game on this server yet'}.")
        return system

    def making(self, user_id):
        return next((c for c in self.creations.values() if c.user_id == user_id), None)

    def check_new_character(self, user_id, system):
        self.check_character_system(system)
        if self.making(user_id):
            raise Refused("You're already making a character in our DMs. Finish it there, or `/character cancel` it.")

    async def new_character(self, user_id, system, channel_id):
        """Making a character, in the player's DMs (`channel_id`). Returns its session."""
        self.check_new_character(user_id, system)
        c = self.creations[channel_id] = Creation(self, channel_id, user_id, system)
        await c.start()
        return c

    async def cancel_character(self, user_id):
        c = self.making(user_id)
        if not c:
            raise Refused("You aren't making a character right now.")
        await c.stop_worker()
        await c.post("Cancelled. Nothing was saved.")
        return "Cancelled. Nothing was saved."

    def character_names(self, user_id, system):
        if not library.supported(system):
            return []
        return list(roster.of(self.roster_dir(), system, str(user_id)))

    def list_characters(self, user_id, system=None):
        systems = [self.check_character_system(system)] if system else self.character_systems()
        lines = []
        for s in systems:
            mine = roster.of(self.roster_dir(), s, str(user_id))
            if not mine:
                continue
            lines.append(f"**{library.game_name(s)}**")
            for name, sheet in mine.items():
                game = self.in_play(s, user_id, name)
                lines.append(f"• {name}" + (" (retired)" if sheet.get("retired") else "")
                             + (f" (in {game.data['title']})" if game else ""))
        if not lines:
            return ("You haven't made any characters yet. `/character new` makes one, for: "
                    + plugins.titles(self.character_systems()) + ".")
        return "\n".join(lines + ["`/character show` shows one in full."])

    def show_character(self, user_id, system, name):
        self.check_character_system(system)
        sheet = roster.of(self.roster_dir(), system, str(user_id)).get(name)
        if not sheet:
            raise Refused(f"You don't have a {library.noun(system)} called {name}.")
        return library.summary(system, sheet)

    def check_delete_character(self, user_id, system, name):
        self.check_character_system(system)
        if name not in roster.of(self.roster_dir(), system, str(user_id)):
            raise Refused(f"You don't have a {library.noun(system)} called {name}.")
        game = self.in_play(system, user_id, name)
        if game:
            raise Refused(f"{name} is in a game that isn't over ({game.data['title']}). Leave it with /seat release first.")

    def delete_character(self, user_id, system, name):
        self.check_delete_character(user_id, system, name)
        roster.remove(self.roster_dir(), system, str(user_id), name)
        return f"{name} is deleted."

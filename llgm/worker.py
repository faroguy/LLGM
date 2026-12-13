"""One game in its own process, driven by the Discord bot over JSON lines on stdin/stdout.

    python -m llgm.worker <game_dir>

<game_dir>/game.json holds the game's settings: {"system", "adventure", "party", "humans", and optional "transcript_dir",
"reaction_timeout": seconds, "llm_backoff": seconds}. The save is <game_dir>/state.json.

Worker to bot: ready, post, notice, open_round, turn_saved, turn_rejected, ask, ask_closed, reply, llm_wait, llm_ok,
    paused, resumed, ended, error.
Bot to worker: turn {seat, text}, close {seat}, answer {id, value}, note {text}, seats {humans}, query {req, what, seat},
    pause, resume, stop.
Engines keep their settings in module globals, which is why each game gets a process of its own.
"""
import json
import os
import queue
import sys
import threading
import time
import traceback
import urllib.error

from llgm import common, filelock, table

LLM_ERRORS = (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ConnectionError)
OOM_LIMIT = 5  # this many out-of-memory replies in a row pauses the game: something else has the GPU


class Stop(Exception):
    """The bot asked this game to stop. Everything up to the last checkpoint is already saved."""


class Link:
    """The JSON-lines connection to the bot. Control messages are handled as they arrive, even during an LLM call;
    players' posts and answers wait on a queue for whichever step of the game needs them."""

    def __init__(self, out):
        self.out, self.lock = out, threading.Lock()
        self.events = queue.Queue()
        self.running = threading.Event(); self.running.set()  # cleared while paused
        self.stopping = threading.Event()
        self.notes, self.game = [], None

    def send(self, message_type, /, **fields):
        with self.lock:
            self.out.write(json.dumps({"type": message_type, **fields}) + "\n")
            self.out.flush()

    def listen(self, stream):
        for line in stream:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            kind = msg.get("type")
            if kind == "pause":
                self.running.clear(); self.send("paused")
            elif kind == "resume":
                self.running.set(); self.send("resumed")
            elif kind == "stop":
                self.stopping.set(); self.running.set(); self.events.put(msg)
            elif kind == "note":
                self.notes.append(msg.get("text", ""))
            elif kind == "seats" and self.game:
                self.game.eng.CFG["humans"] = list(msg.get("humans", []))
            elif kind == "query":
                self.answer_query(msg)
            else:
                self.events.put(msg)
        self.stopping.set(); self.running.set(); self.events.put({"type": "stop"})  # the bot went away

    def answer_query(self, msg):
        """Sheets and status read the game while it may be mid-step, which is fine for display."""
        text = ""
        try:
            eng, st = self.game.eng, self.game.st
            if msg.get("what") == "sheet":
                text = eng.human_panel(st, msg["seat"], full=True)
            elif msg.get("what") == "status":
                text = eng.status_block(st)
        except Exception as e:  # a display problem must never take the game down
            text = f"(Couldn't read that: {e})"
        self.send("reply", req=msg.get("req"), text=text)

    def check(self):
        if self.stopping.is_set():
            raise Stop

    def wait_running(self):
        self.running.wait()
        self.check()


class WorkerIO:
    """The game's input and output as messages to the bot."""
    humans_together = True  # AI seats first, then humans post in any order
    separate_gm_lines = True  # Conflict Points and refusals go to the host log

    def __init__(self, link, reaction_timeout):
        self.link, self.reaction_timeout, self.ask_id = link, reaction_timeout, 0
        self.raw = {}  # what each human actually posted, so their own words aren't posted back at them

    def post(self, kind, who, text, seat=None):
        raw = self.raw.pop(seat or who, None) if kind == "player" else None
        if raw is not None and not text.endswith("(AI stand-in)"):
            if text.startswith(raw) and text[len(raw):].strip():  # e.g. a reload note added to their post
                self.link.send("post", kind="result", who="TABLE", text=text[len(raw):].strip("[] \n"))
            return
        self.link.send("post", kind=kind, who=who, text=text)

    def notice(self, text, seat=None):
        self.link.send("notice", text=text.strip(), seat=seat)

    def _ask(self, kind, question, seat, default, options=None):
        """Ask one seat and wait for an answer or the timeout. Returns (value, whether it was the default)."""
        self.ask_id += 1
        patient = getattr(self, "untimed", False)  # common.untimed(): no deadline at all (e.g. character making)
        ask, deadline = self.ask_id, float("inf") if patient else time.monotonic() + self.reaction_timeout
        self.link.send("ask", id=ask, kind=kind, seat=seat, question=question, options=options, default=default,
                       timeout=None if patient else self.reaction_timeout)
        while True:
            self.link.check()
            try:
                msg = self.link.events.get(timeout=1.0 if patient else min(1.0, max(0.01, deadline - time.monotonic())))
            except queue.Empty:
                if time.monotonic() >= deadline:
                    self.link.send("ask_closed", id=ask, value=default, defaulted=True)
                    return default, True
                continue
            if msg.get("type") == "answer" and msg.get("id") == ask:
                self.link.send("ask_closed", id=ask, value=msg.get("value"), defaulted=False)
                return msg.get("value"), False
            self.reject(msg)

    def ask_yes_no(self, question, seat=None, default=False):
        return bool(self._ask("yes_no", question, seat, default)[0])

    def ask_choice(self, question, options, seat=None):
        value = self._ask("choice", question, seat, options[0], options)[0]
        return value if value in options else options[0]

    def ask_text(self, question, seat=None, default=""):
        return str(self._ask("text", question, seat, default)[0] or default).strip()

    def reject(self, msg):
        if msg.get("type") == "stop":
            raise Stop
        if msg.get("type") == "turn":
            self.link.send("turn_rejected", seat=msg.get("seat"), reason="no round is open right now")

    def collect_turns(self, eng, st, seats, declared, save):
        """Open the round to the seated humans. A newer post replaces an earlier one until the round closes."""
        closed = set()
        for seat in declared:
            self.raw[seat] = declared[seat]
        label = eng.round_label(st) if hasattr(eng, "round_label") else None  # e.g. one hero at a time
        names = {s: eng.display_name(st, s) for s in seats} if hasattr(eng, "display_name") else {}
        self.link.send("open_round", seats=seats, posted=[s for s in seats if s in declared], names=names,
                       round=st.get("cycle"), label=label, panels={s: eng.human_panel(st, s) for s in seats})
        while not all(s in declared or s in closed for s in seats):
            self.link.check()
            try:
                msg = self.link.events.get(timeout=1.0)
            except queue.Empty:
                continue
            kind, seat = msg.get("type"), msg.get("seat")
            if kind == "turn" and seat in seats:
                declared[seat] = self.raw[seat] = msg.get("text", "").strip()
                save()
                self.link.send("turn_saved", seat=seat, waiting=[s for s in seats if s not in declared and s not in closed])
            elif kind == "close" and seat in seats:
                closed.add(seat)
            else:
                self.reject(msg)
        return declared

    def player_turn(self, eng, st, name):  # only reached by an IO without humans_together
        raise NotImplementedError

    def between_rounds(self):
        return ""


def patient_chat(link, llm, backoff, lock_path):
    """Wrap the LLM call: never two games at once, wait through pauses, and retry through outages instead of dying."""
    table.OLLAMA_ATTEMPTS = 1

    def chat(role, system, user):
        failures = oom = 0
        while True:
            link.wait_running()
            try:
                with GpuLock(lock_path, link):
                    text = llm(role, system, user)
            except LLM_ERRORS as e:
                detail = str(e)
                if isinstance(e, urllib.error.HTTPError):
                    try:
                        detail += " " + e.read().decode("utf-8", "replace")
                    except (OSError, ValueError):
                        pass
                failures += 1
                oom = oom + 1 if "memory" in detail.lower() else 0
                if failures == 1:
                    link.send("llm_wait", error=detail[:300])
                if oom >= OOM_LIMIT:
                    link.running.clear()
                    link.send("paused", reason="out of GPU memory; free it, then resume the game")
                    oom = 0
                link.stopping.wait(min(300, backoff * failures))
                continue
            if failures:
                link.send("llm_ok")
            return text
    return chat


class GpuLock:
    """Only one game talks to the model at a time. The OS releases the lock if a worker dies."""

    def __init__(self, path, link):
        self.path, self.link, self.f = path, link, None

    def __enter__(self):
        self.f = open(self.path, "a+b")
        while True:
            self.link.check()
            if filelock.try_lock(self.f):
                return self
            time.sleep(0.5)

    def __exit__(self, *exc):
        filelock.unlock(self.f)
        self.f.close()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        sys.exit(__doc__)
    game_dir = os.path.abspath(argv[0])
    making = os.path.exists(os.path.join(game_dir, "create.json"))  # a player making a character in their DMs
    with open(os.path.join(game_dir, "create.json" if making else "game.json"), encoding="utf-8") as f:
        game = json.load(f)
    protocol = sys.stdout
    protocol.reconfigure(encoding="utf-8")
    sys.stdout = sys.stderr  # a stray print() must not corrupt the protocol
    link = Link(protocol)
    threading.Thread(target=link.listen, args=(sys.stdin,), daemon=True).start()
    common.set_io(WorkerIO(link, game.get("reaction_timeout", 1800)))
    table.chat = patient_chat(link, table.chat, game.get("llm_backoff", 30),
                              os.path.join(os.path.dirname(game_dir), "llm.lock"))
    try:
        create(link, game) if making else run(link, game, game_dir)
    except Stop:
        return 0
    except Exception:
        link.send("error", traceback=traceback.format_exc()[-1800:])
        return 3
    return 0


def run(link, game, game_dir):
    overrides = {"human": None, "humans": list(game.get("humans", [])), "saves_dir": game_dir}
    for key in ("party", "transcript_dir", "personas", "owners", "chosen", "roster_dir"):
        if game.get(key):
            overrides[key] = game[key]
    eng = table.load_system(game["system"], game.get("adventure"), overrides)
    path = os.path.join(game_dir, "state.json")
    resuming = os.path.exists(path)
    if resuming:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    else:
        st = eng.new_state()
    tb = link.game = table.Table(eng, st, path)
    replaying = tb.rollback_log() if resuming else False
    link.send("ready", resuming=resuming, replaying=replaying, title=eng.log_title(), system=eng.NAME, cycle=st["cycle"])
    if st["cycle"] == 0 and not st.get("pre_mission_done") and hasattr(eng, "pre_mission"):
        lines = eng.pre_mission(st)
        st["pre_mission_done"] = True
        if lines:
            tb.say("TABLE", "\n".join(lines))
    tb.checkpoint()
    while not st["ended"]:
        # A pause holds back a new round. A round already under way carries on, so players can still post: every model
        # call waits in patient_chat anyway.
        link.wait_running() if st.get("phase", "gm") == "gm" else link.check()
        note = "\n".join(link.notes) or None
        link.notes.clear()
        tb.cycle(note)
    from llgm import library
    saved = library.save_back(eng, st, eng.CFG.get("roster_dir"))
    if saved:
        tb.say("TABLE", f"Saved to their players' characters, as this game left them: {', '.join(saved)}.")
    tb.checkpoint()
    link.send("ended", outcome=st["ended"], cycle=st["cycle"])


def create(link, job):
    """One player makes one character in their DMs (create.json: {"system", "owner", "roster_dir"?}). No model, no
    time limit; nothing is saved unless it's finished."""
    from llgm import library, roster
    system, owner, where = job["system"], str(job["owner"]), job.get("roster_dir")
    link.send("ready", resuming=False, replaying=False, title=f"a new {library.noun(system)}", system=system, cycle=0)
    sheet = library.make(system, "you", True, set(roster.of(where, system, owner)))
    roster.save(where, system, owner, sheet)
    link.send("created", name=sheet["name"], summary=library.summary(system, sheet))


if __name__ == "__main__":
    sys.exit(main())

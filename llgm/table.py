"""AI tabletop table: one GM and several player agents on a local Ollama model.

The game system (rules engine, characters, adventures) is a plug-in folder found by llgm/plugins.py.
The script owns all mechanics; the GM narrates and issues JSON commands; players declare actions in prose.

Usage:
  python table.py                   # new game of the configured system, pause after each cycle
  python table.py --system starships  # pick another system for this run
  python table.py --auto 10         # run 10 cycles unattended
  python table.py --resume          # continue from saves/<system>.json
"""
import argparse, json, os, re, sys, time, urllib.error, urllib.request
from datetime import datetime

from llgm import config  # noqa: E402

ROOT = config.home()  # config.json, saves/, sessions/ (see llgm/config.py)
CFG = config.load(ROOT)

from llgm import common, plugins  # noqa: E402


def game_settings(name):
    """One game's own settings: its defaults.json overlaid by systems.<name> in config.json."""
    return config.merge(plugins.defaults(name), CFG["systems"].get(name, {}))


def default_system():
    return CFG.get("system") or (list_systems() or [None])[0]


def load_system(name=None, adventure=None, overrides=None):
    """Import the game's engine.py (see llgm.plugins) and configure it with the core config plus its own section.
    `overrides` are one game's own settings, e.g. {"party": [...], "humans": [...], "saves_dir": "..."}."""
    name = name or default_system()
    eng = plugins.module(name)
    cfg = {k: v for k, v in CFG.items() if k != "systems"} | game_settings(name)
    if adventure:
        cfg["adventure"] = adventure
    meta = os.path.join(plugins.folder(name), "adventures", str(cfg.get("adventure", "")), "adventure.json")
    if "party" not in (overrides or {}) and os.path.exists(meta):  # an adventure written for its own team
        with open(meta, encoding="utf-8") as f:
            own = json.load(f).get("party")
        if own:
            cfg["party"] = own
            if cfg.get("human") and cfg["human"] not in own:
                cfg["human"] = None
    eng.setup(cfg | (overrides or {}))
    return eng


# ---------------------------------------------------------------- LLM

USAGE = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
OLLAMA_ATTEMPTS = 6  # a game worker handles retries itself and sets this to 1


def chat_anthropic(role_cfg, system, user):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("ANTHROPIC_API_KEY is not set; the GM is configured to use Claude.")
    body = {"model": role_cfg["model"], "max_tokens": role_cfg.get("max_tokens", 1500),
            "temperature": role_cfg["temperature"],
            # The rules + overview are identical every call, so cache them.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-api-key": key,
                                          "anthropic-version": "2023-06-01"})
    t = time.time()
    for attempt in range(4):
        try:
            resp = json.loads(urllib.request.urlopen(req, timeout=300).read())
            break
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 529) and attempt < 3:
                time.sleep(10 * (attempt + 1)); continue
            raise SystemExit(f"Anthropic API error {e.code}: {e.read().decode()[:300]}")
    u = resp.get("usage", {})
    USAGE["input"] += u.get("input_tokens", 0); USAGE["output"] += u.get("output_tokens", 0)
    USAGE["cache_read"] += u.get("cache_read_input_tokens", 0)
    USAGE["cache_write"] += u.get("cache_creation_input_tokens", 0)
    text = "".join(b.get("text", "") for b in resp["content"] if b.get("type") == "text")
    return text.strip(), time.time() - t


def chat_claude_cli(role_cfg, system, user):
    """Run the turn through Claude Code headless mode (uses the Claude subscription login, not an API key)."""
    import shutil, subprocess
    work = os.path.join(ROOT, ".claude-gm")  # empty dir so no project CLAUDE.md is picked up
    os.makedirs(work, exist_ok=True)
    sys_path = os.path.join(work, "system.md")
    with open(sys_path, "w", encoding="utf-8") as f:
        f.write(system)
    exe = shutil.which("claude") or "claude"
    cmd = [exe, "-p", "--model", role_cfg["model"], "--system-prompt-file", sys_path, "--tools", "",
           "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence", "--output-format", "json"]
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # never bill an API key
    t = time.time()
    for attempt in range(3):
        p = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8", cwd=work,
                           env=env, timeout=600)
        try:
            resp = json.loads(p.stdout)
        except json.JSONDecodeError:
            resp = {"is_error": True, "result": (p.stdout or p.stderr)[-500:]}
        if not resp.get("is_error"):
            u = resp.get("usage", {})
            USAGE["input"] += u.get("input_tokens", 0); USAGE["output"] += u.get("output_tokens", 0)
            USAGE["cache_read"] += u.get("cache_read_input_tokens", 0)
            USAGE["cache_write"] += u.get("cache_creation_input_tokens", 0)
            return resp.get("result", "").strip(), time.time() - t
        msg = str(resp.get("result", ""))
        if "limit" in msg.lower():
            raise SystemExit(f"Claude usage limit reached; state is saved, resume later with --resume.\n{msg}")
        time.sleep(15)
    raise SystemExit(f"Claude Code failed: {msg}")


def chat(role_cfg, system, user):
    if role_cfg.get("provider") == "anthropic":
        return chat_anthropic(role_cfg, system, user)
    if role_cfg.get("provider") == "claude_cli":
        return chat_claude_cli(role_cfg, system, user)
    body = {"model": role_cfg["model"], "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": role_cfg["temperature"], "num_ctx": role_cfg["num_ctx"]}}
    if role_cfg.get("think") is not None:
        body["think"] = role_cfg["think"]
    req = urllib.request.Request(CFG["ollama_url"] + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    for attempt in range(OLLAMA_ATTEMPTS):  # Ollama can drop a request while it recovers from memory pressure
        try:
            resp = json.loads(urllib.request.urlopen(req, timeout=900).read())
            return resp["message"]["content"].strip(), time.time() - t
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == OLLAMA_ATTEMPTS - 1:
                raise
            wait = 20 * (attempt + 1)
            common.notice(f"\n(Ollama error: {e}; retrying in {wait}s)")
            time.sleep(wait)


def split_commands(text):
    m = None
    for m in re.finditer(r"```json\s*(.*?)```", text, re.S):
        pass
    if not m:
        return text.strip(), []
    try:
        cmds = json.loads(m.group(1))
        cmds = cmds if isinstance(cmds, list) else [cmds]
    except json.JSONDecodeError:
        cmds = [{"op": "_bad_json"}]
    return (text[:m.start()] + text[m.end():]).strip(), cmds


# ---------------------------------------------------------------- game loop

class Table:
    def __init__(self, eng, st, state_path):
        self.eng, self.st, self.state_path = eng, st, state_path
        if hasattr(eng, "restore"):
            eng.restore(st)  # e.g. characters made at the table live in the save
        log_dir =os.path.expandvars(eng.CFG.get("transcript_dir") or os.path.join(ROOT, "sessions"))
        os.makedirs(log_dir, exist_ok=True)
        if not st.get("log_file"):
            now, title = datetime.now(), eng.log_title()
            st["log_file"] = os.path.join(log_dir, f"{title} {now:%Y-%m-%d %H%M}.md")
            front = ""
            if CFG.get("workspace_id"):  # optional frontmatter for a notes app that files notes by workspace
                tags = "".join(f"  - {t}\n" for t in eng.TAGS)
                front = (f"---\ntype: text\ntags:\n{tags}categories: []\n"
                         f"author: {eng.NAME} Table\nworkspaces:\n  - {CFG['workspace_id']}\n"
                         f"created: {now.astimezone().isoformat()}\n---\n\n")
            with open(st["log_file"], "w", encoding="utf-8") as f:
                f.write(front + f"# {title} — {now:%Y-%m-%d %H:%M}\n\n"
                                f"Party: {', '.join(eng.CFG['party'])}\n\n")

    def say(self, who, text, public=True):
        seat = who
        if who in self.st.get("entities", {}) and hasattr(self.eng, "display_name"):
            who = self.eng.display_name(self.st, who)  # e.g. a seat shows the character's chosen name
        if hasattr(self.eng, "display_text"):
            text = self.eng.display_text(text)  # e.g. "Hero 2" becomes the hero's own name
        if public:
            self.st["transcript"].append({"who": who, "text": text})
        icon = getattr(self.eng, "RESULT_ICON", "🎲")
        line = f"**{who}:** {text}\n\n" if who != "TABLE" else f"> {icon} {text.replace(chr(10), chr(10) + '> ')}\n\n"
        with open(self.st["log_file"], "a", encoding="utf-8") as f:
            f.write(line)
        gm_name = self.eng.CFG.get("gm_title", "GM")
        shown_as = icon if who == "TABLE" and icon != "🎲" else who  # the bot uses a result's "who" as its icon
        if who == "TABLE" and getattr(common.IO, "separate_gm_lines", False):
            shown, gm_only = common.split_audience(text.split("\n"))
            if shown:
                common.IO.post("result", shown_as, "\n".join(shown))
            if gm_only:
                common.IO.post("gm_only", who, "\n".join(gm_only))
        elif seat != who:
            common.IO.post("player", who, text, seat=seat)
        else:
            common.IO.post("result" if who == "TABLE" else "narration" if who == gm_name else "player", shown_as, text)

    def checkpoint(self):
        """Save now, so a restart resumes from this exact step. The temporary file means a crash mid-write can't
        leave half a save behind."""
        st = self.st
        st["log_offset"] = os.path.getsize(st["log_file"])
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.state_path)

    def rollback_log(self):
        """On resume: drop transcript text written after the last checkpoint, because that step will replay."""
        offset, path = self.st.get("log_offset"), self.st["log_file"]
        if offset is not None and os.path.exists(path) and os.path.getsize(path) > offset:
            with open(path, "r+b") as f:
                f.truncate(offset)
            return True
        return False

    def gm(self, instruction):
        eng = self.eng
        for _ in range(CFG["max_gm_followups"]):
            text, secs = chat(CFG["gm"], eng.gm_system(self.st), eng.gm_user(self.st, instruction))
            prose, cmds = split_commands(text)
            # the GM sometimes imitates the script's result lines; only the script's own count
            prose = re.sub(r"(?m)^\s*\**TABLE:?\**:?.*(\n|$)", "", prose).strip()
            if prose and not self.repeats(prose):
                self.say(eng.CFG.get("gm_title", "GM"), prose)
            if not cmds:
                return
            results = eng.run_commands(self.st, cmds)
            if not results:  # nothing new happened (e.g. only repeated commands)
                return
            self.say("TABLE", "\n".join(results))
            if self.st["ended"]:
                return
            # bookkeeping-only commands (e.g. a journal line) need no second narration pass
            if all(c.get("op") in getattr(eng, "QUIET_OPS", ()) for c in cmds):
                return
            if hasattr(eng, "wants_followup") and not eng.wants_followup(self.st):  # e.g. only refused commands
                return
            instruction = ("The script resolved your commands (see the TABLE entry above). Narrate the "
                           "outcomes faithfully, play any NPC reactions, then hand the spotlight to the players. "
                           "The script has already applied every hit, damage and status listed there: never "
                           "re-apply them. Only add commands for NEW events that need resolving.")

    def repeats(self, prose):
        """True if the GM's narration is a near-copy of its previous message (a follow-up that adds nothing)."""
        import difflib
        last = next((t["text"] for t in reversed(self.st["transcript"])
                     if t["who"] == self.eng.CFG.get("gm_title", "GM")), "")
        return bool(last) and difflib.SequenceMatcher(None, last, prose).ratio() > 0.8

    def finish_turn(self, name, text):
        eng, st = self.eng, self.st
        if hasattr(eng, "player_said"):  # e.g. a secret choice the other players mustn't see
            text = eng.player_said(st, name, text)
        self.say(name, text)
        st.setdefault("turns", []).append(name)
        self.checkpoint()

    def ai_turn(self, name):
        return chat(CFG["players"], self.eng.player_system(name), self.eng.player_user(self.st, name))[0]

    def players(self):
        """Everyone who hasn't yet had their turn this round. A terminal plays in turn order. An IO that sets
        `humans_together` (play-by-post) runs the AI seats first, then collects the humans' posts in any order."""
        eng, st, io = self.eng, self.st, common.IO
        waiting = [n for n in eng.turn_order(st) if eng.can_act(st, n) and n not in st.get("turns", [])]
        if not getattr(io, "humans_together", False):
            for name in waiting:
                human = common.is_human(eng.CFG, name)
                self.finish_turn(name, io.player_turn(eng, st, name) if human else self.ai_turn(name))
            return
        seats = [n for n in waiting if common.is_human(eng.CFG, n)]
        for name in waiting:
            if name not in seats:
                self.finish_turn(name, self.ai_turn(name))
        if seats:
            declared = io.collect_turns(eng, st, seats, st.setdefault("declared", {}), self.checkpoint)
            for name in seats:
                text = declared.get(name)  # None: the deadline passed, so an AI stand-in plays this round
                self.finish_turn(name, text if text else self.ai_turn(name) + "\n\n(AI stand-in)")

    def summarize(self):
        text, _ = chat(CFG["gm"], "You keep concise campaign notes for a tabletop RPG.",
                       f"Previous summary:\n{self.st['summary']}\n\nNew events:\n"
                       + "\n\n".join(f"**{t['who']}:** {t['text']}" for t in self.st["transcript"][-40:])
                       + "\n\nWrite an updated summary of the whole adventure so far in under 250 words: where the "
                       "party is, what they know, key NPCs and their attitudes, open threads. Plain prose.")
        self.st["summary"] = text

    def cycle(self, note=None):
        """One round, resumable. st["phase"] says which step comes next and is saved after each, so a restart picks up
        there: the GM phase replays only if the restart came in the middle of it, and nothing else re-rolls."""
        st = self.st
        if st.get("phase", "gm") == "gm":
            instr = self.eng.cycle_instruction(st)
            upkeep = getattr(self.eng, "round_upkeep", None)  # optional: start-of-round effects such as burning
            if upkeep:
                lines = upkeep(st)
                if lines:
                    self.say("TABLE", "\n".join(lines))
            if note:
                instr += f"\n\nDirector's note from the human host (follow it): {note}"
            self.gm(instr)
            end = getattr(self.eng, "round_end", None)  # optional: end-of-round effects, after the actions resolve
            if end and not st["ended"]:
                lines = end(st)
                if lines:
                    self.say("TABLE", "\n".join(lines))
            st.update(phase="players", turns=[], declared={})
            self.checkpoint()
        if st["phase"] == "players":
            if not st["ended"]:
                self.players()
            st["phase"] = "wrap_up"
            self.checkpoint()
        st["cycle"] += 1
        st["scene_cycles"] = st.get("scene_cycles", 0) + 1
        if st["cycle"] % CFG["summary_every"] == 0:
            self.summarize()
        st.update(phase="gm", turns=[], declared={})
        self.checkpoint()


# ---------------------------------------------------------------- start-up menus

def list_systems():
    return plugins.names()


def list_adventures(system):
    """[(folder, title)] for every adventure folder of a system."""
    if not plugins.exists(system):
        return []
    base = os.path.join(plugins.folder(system), "adventures")
    found = []
    for n in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        meta = os.path.join(base, n, "adventure.json")
        title = None
        if os.path.exists(meta):
            with open(meta, encoding="utf-8") as f:
                title = json.load(f).get("title")
        if os.path.isdir(os.path.join(base, n)):
            found.append((n, title or n.replace("-", " ").title()))
    return found


def has_save(system, adventure):
    return os.path.exists(os.path.join(ROOT, "saves", f"{system}-{adventure}.json"))


def menu(question, items, default):
    """Numbered menu of (key, label); the default is listed first and taken on Enter."""
    from llgm.common import ask_choice
    items = sorted(items, key=lambda kv: kv[0] != default)
    labels = [label + (" (default)" if key == default else "") for key, label in items]
    return items[labels.index(ask_choice(question, labels))][0]


def choose_system(resume=False):
    names = {n: plugins.module(n).NAME for n in list_systems()}
    items = [(n, label + ("  [saved game]" if resume and any(has_save(n, a) for a, _ in list_adventures(n)) else ""))
             for n, label in names.items()]
    return menu("Choose a game system:", items, default_system())


def choose_adventure(system, resume):
    found = list_adventures(system)
    if len(found) <= 1:
        return found[0][0] if found else None
    default = game_settings(system).get("adventure") or found[0][0]
    items = [(n, title + ("  [saved game]" if resume and has_save(system, n) else "")) for n, title in found]
    return menu(f"Choose an adventure{' to resume' if resume else ''}:", items, default)


def archive_old_save(path):
    """Starting a new game replaces the save, so keep the last one next to it as <name>.previous."""
    if os.path.exists(path):
        os.replace(path, path + ".previous")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", help=f"game system, a plug-in folder name (default: {default_system()})")
    ap.add_argument("--adventure", help="adventure folder under the game's adventures/ (default: from config.json)")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--auto", type=int, default=0, help="run N cycles without pausing")
    ap.add_argument("--until-end", action="store_true", help="play unattended until the adventure ends (max 80 cycles)")
    args = ap.parse_args()
    if args.until_end:
        args.auto = 80
    # No --system: pick the system, then its adventure, from menus (unless nobody is at the keyboard)
    interactive = sys.stdin.isatty() and not args.auto
    system = args.system or (choose_system(args.resume) if interactive else default_system())
    if not system:
        sys.exit("No games found. Put game plug-ins in a folder named by plugin_paths in config.json, or LLGM_PLUGIN_PATH.")
    adventure = args.adventure or (choose_adventure(system, args.resume) if interactive and not args.system
                                   else None)
    eng = load_system(system, adventure)
    party, seated = eng.CFG["party"], common.humans(eng.CFG)
    for human in seated:
        if human not in party:
            sys.exit(f"config.json: human player '{human}' must also be listed in systems.{system}.party.")
    print(f"{eng.NAME}: {eng.log_title()}")
    if seated:
        print(f"You are playing {' and '.join(seated)}. The other players and the GM are AI.")
    state_path = os.path.join(ROOT, "saves", f"{system}-{eng.CFG.get('adventure', 'default')}.json")
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    resuming = args.resume and os.path.exists(state_path)
    if resuming:
        with open(state_path, encoding="utf-8") as f:
            st = json.load(f)
    else:
        archive_old_save(state_path)
        st = eng.new_state()
    for name in party:  # a member added to the party after this save joins fresh
        if name not in st["entities"]:
            eng.add_member(st, name)
            print(f"{name} joins the party (not in the saved game).")
    table = Table(eng, st, state_path)
    print(f"Transcript: {st['log_file']}")
    if st["cycle"] == 0 and not st.get("pre_mission_done") and hasattr(eng, "pre_mission"):
        lines = eng.pre_mission(st)  # e.g. drawing the mission's complications
        st["pre_mission_done"] = True
        if lines:
            table.say("TABLE", "\n".join(lines))
    if resuming:
        table.rollback_log()
    table.checkpoint()
    note, n = None, 0
    while not st["ended"]:
        table.cycle(note); note = None; n += 1
        if args.auto:
            if n >= args.auto:
                break
            continue
        cmd = common.IO.between_rounds()
        if cmd.lower() == "q":
            break
        note = cmd or None
    if st["ended"]:
        from llgm import library
        saved = library.save_back(eng, st, eng.CFG.get("roster_dir"))
        if saved:
            table.say("TABLE", f"Saved to their players' characters, as this game left them: {', '.join(saved)}.")
        table.checkpoint()
    if any(USAGE.values()):
        print(f"\nClaude tokens this run: {USAGE['input']} input, {USAGE['cache_read']} cached read, "
              f"{USAGE['cache_write']} cache write, {USAGE['output']} output")
    print(f"\nSaved. Resume with: python table.py --system {system} --adventure {eng.CFG.get('adventure')} --resume\nTranscript: {st['log_file']}")


if __name__ == "__main__":
    main()

"""Helpers shared by every game system plug-in."""
import json, os, random, re

RNG = random.SystemRandom()


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f) if path.endswith(".json") else f.read()


class ConsoleIO:
    """Everything the game shows or asks a person, at a terminal. A Discord worker supplies its own version."""

    def post(self, kind, who, text, seat=None):
        """kind: "narration" (the GM), "player" or "result" (the script's dice and effects)."""
        print(f"\n[{who}] {text}", flush=True)

    def notice(self, text, seat=None):
        print(text, flush=True)

    def ask_yes_no(self, question, seat=None, default=False):
        """Anything but y/yes means no; no input at all means the default."""
        try:
            answer = input(f"\n>>> {question} [y/N] ").strip().lower()
        except EOFError:
            return default
        return answer in ("y", "yes")

    def ask_choice(self, question, options, seat=None):
        """Numbered menu; returns the chosen option (the first on empty input)."""
        print(f"\n>>> {question}", flush=True)
        for i, o in enumerate(options, 1):
            print(f"  {i}. {o}")
        while True:
            try:
                a = input(f"Choose 1-{len(options)} [1] ").strip()
            except EOFError:
                return options[0]
            if not a:
                return options[0]
            if a.isdigit() and 1 <= int(a) <= len(options):
                return options[int(a) - 1]
            match = [o for o in options if o.lower().startswith(a.lower())]
            if len(match) == 1:
                return match[0]

    def ask_text(self, question, seat=None, default=""):
        try:
            return input(f"\n>>> {question} ").strip() or default
        except EOFError:
            return default

    def player_turn(self, eng, st, name):
        print(eng.human_panel(st, name), flush=True)
        while True:
            try:
                text = input(f"\n{name} > ").strip()
            except EOFError:
                raise SystemExit("Input closed. Resume with: python table.py --resume")
            if text in ("/sheet", "/s"):
                print(eng.human_panel(st, name, full=True), flush=True); continue
            if text == "/status":
                print(eng.status_block(st), flush=True); continue
            if text in ("/quit", "/q"):
                raise SystemExit("Stopped. Your game is saved at this turn. Resume with: python table.py --resume")
            if text:
                return text

    def between_rounds(self):
        """Returns "" to continue, "q" to quit, or a director's note."""
        try:
            return input("\n[Enter]=continue | q=quit | anything else = director's note for the GM > ").strip()
        except EOFError:
            return "q"


IO = ConsoleIO()


def set_io(io):
    global IO
    IO = io


def notice(text, seat=None):
    IO.notice(text, seat=seat)


class untimed:
    """`with untimed():` questions asked inside wait as long as the person needs (e.g. making a character, which
    shouldn't be rushed). A terminal never times out anyway; a Discord worker drops its reaction timer."""

    def __enter__(self):
        self.was = getattr(IO, "untimed", False)
        IO.untimed = True

    def __exit__(self, *exc):
        IO.untimed = self.was


def ask_human(question, seat=None):
    """Yes/no question for a human player."""
    return IO.ask_yes_no(question, seat=seat)


def ask_choice(question, options, seat=None):
    return IO.ask_choice(question, options, seat=seat)


def ask_text(question, seat=None, default=""):
    return IO.ask_text(question, seat=seat, default=default)


def shown_asking(show):
    """Questions that show people what `show(text)` makes of them: e.g. a seat called "Hero 2" becomes the hero's own
    name. Options are shown the same way, and the answer is handed back in the script's own terms.
    Returns (ask_choice, ask_human, ask_text, notice) for an engine to use instead of the plain ones."""
    def choice(question, options, seat=None):
        shown = [show(o) for o in options]
        if len(set(shown)) != len(shown):  # two options would look alike: leave them as they are
            shown = list(options)
        pick = ask_choice(show(question), shown, seat=seat)
        return options[shown.index(pick)] if pick in shown else pick

    def yes_no(question, seat=None):
        return ask_human(show(question), seat=seat)

    def text(question, seat=None, default=""):
        return ask_text(show(question), seat=seat, default=default)

    def tell(text_, seat=None):
        return notice(show(text_), seat=seat)
    return choice, yes_no, text, tell


def split_audience(lines):
    """Sort script results into (what players may see, what only the GM should). Lines in parentheses are addressed to
    the GM (refusals, hidden Conflict Points), and so is anything after " GM: " in a line."""
    public, gm = [], []
    for line in lines:
        if line.startswith("(") and line.endswith(")"):
            gm.append(line)
        elif " GM: " in line:
            head, tail = line.split(" GM: ", 1)
            public.append(head); gm.append("GM: " + tail)
        else:
            public.append(line)
    return public, gm


def humans(cfg):
    """The party members people play: config "humans" (a list), or the older single "human"."""
    return cfg.get("humans") or ([cfg["human"]] if cfg.get("human") else [])


def is_human(cfg, name):
    return name in humans(cfg)


def recent(st, n):
    return "\n\n".join(f"**{t['who']}:** {t['text']}" for t in st["transcript"][-n:])


class Adventure:
    """An adventure folder: 00-overview.md, then one NN-name.md per scene, plus optional adventure.json."""

    def __init__(self, folder):
        self.dir = folder
        files = sorted(f for f in os.listdir(folder) if re.match(r"\d\d-.*\.md$", f))
        self.overview_file, self.scenes = files[0], files[1:]
        meta = os.path.join(folder, "adventure.json")
        self.meta = load(meta) if os.path.exists(meta) else {}
        self.title = self.meta.get("title") or os.path.basename(folder).replace("-", " ").title()

    def file(self, name):
        return os.path.join(self.dir, name)

    def overview(self):
        return load(self.file(self.overview_file))

    def scene_title(self, st):
        return self.scenes[st["scene"]][3:-3].replace("-", " ")

    def scene_text(self, st):
        return load(self.file(self.scenes[st["scene"]]))

    def scene_header(self, st, party_word):
        """The CURRENT SCENE block and pacing advice for the GM's prompt."""
        n = st.get("scene_cycles", 0)
        # adventure.json can lengthen open-ended scenes: {"scene_rounds": {"03": 20}} (default 6 before "run long")
        soft = self.meta.get("scene_rounds", {}).get(self.scenes[st["scene"]][:2], 6)
        pacing = ("Play out this scene's situation as written, including its key encounter." if n < soft else
                  "This scene has run long. Steer toward its conclusion and use next_scene once its goals are met."
                  if n < soft + 4 else "This scene is overdue. Wrap it up in this message and issue next_scene.")
        gate = self.meta.get("scene_gates", {}).get(self.scene_key(st))
        if gate and not self.holds(st, gate) and n < gate.get("max_rounds", 10 ** 6):
            pacing = (f"keep playing this scene: {gate['why']} Offer the squad its options." if n < soft else
                      f"this scene has run long. Bring it to its decision now: {gate.get('resolve', gate['why'])}")
        nxt, skip = st["scene"] + 1, self.meta.get("skip_unless", {})
        while nxt < len(self.scenes) - 1 and self.scene_key(st, nxt) in skip \
                and not self.holds(st, skip[self.scene_key(st, nxt)]):
            nxt += 1
        after = (f"\n\n**When this scene ends:** the next scene is \"{self.scene_title(dict(st, scene=nxt))}\". "
                 f"When the text above says an event leads into it, or its goals are met, issue `next_scene` in that "
                 f"same message. Don't stage the next scene's events or enemies yourself: its text is given to you "
                 f"right after `next_scene`." if nxt < len(self.scenes) else
                 "\n\n**This is the final scene.** When it's resolved, issue `end_mission`.")
        progress = self.progress_text(st)
        head = (f"# CURRENT SCENE ({st['scene'] + 1} of {len(self.scenes)}): {self.scene_title(st)}\n"
                f"Follow this text for plot, locations, NPCs and clues. Do not invent fights or threats it "
                f"doesn't call for.\n\n{self.scene_text(st)}{after}" + (f"\n\n{progress}" if progress else ""))
        return head, f"this scene has had {n} rounds; {pacing}"

    # Mission progress. adventure.json can declare:
    #   "milestones": {"id": {"text": "...", "scenes": ["03"], "repeat": false}}  recorded with the milestone op
    #   "scene_gates": {"03": {"any": [ids], "why": "..."}}   next_scene refused until the condition holds
    #   "skip_unless": {"04": {"all": [ids], "why": "..."}}   the scene is skipped unless the condition holds
    # A condition is {"all": [...]} or {"any": [...]}; an id ending in "*" matches every id with that prefix.
    # It can add {"none": [ids]} (none of them done) and {"if_then": {"a": "b"}} (if a is done, b must be too; with
    # "if_then_rounds": N that stops applying once the scene has run N rounds).
    # adventure.json "score": {"label": "...", "ids": [ids]} is the script's own count of what the squad achieved.
    # A milestone can have "unless": id (refused once that id is done) and "show_if": id (hidden until then).

    def scene_key(self, st, scene=None):
        return self.scenes[st["scene"] if scene is None else scene][:2]

    def done(self, st, mid):
        got = st.get("milestones", {})
        return sum(v for k, v in got.items() if k.startswith(mid[:-1])) if mid.endswith("*") else got.get(mid, 0)

    def holds(self, st, cond):
        if any(self.done(st, i) for i in cond.get("none", [])):
            return False
        if any(self.done(st, i) for i in cond.get("or_any", [])):  # e.g. a disaster that ends the scene anyway
            return True
        if st.get("scene_cycles", 0) < cond.get("if_then_rounds", 10 ** 6) and any(
                self.done(st, a) and not self.done(st, b) for a, b in cond.get("if_then", {}).items()):
            return False
        ids = cond.get("all") or cond.get("any") or []
        hits = [self.done(st, i) > 0 for i in ids]
        return all(hits) if "all" in cond else any(hits) if "any" in cond else True

    def progress_text(self, st):
        """Checklist for the GM's state block: this scene's milestones, plus everything already achieved."""
        ms, here = self.meta.get("milestones", {}), self.scene_key(st)
        rows = []
        for mid, m in ms.items():
            n = self.done(st, mid)
            if m.get("show_if") and not self.done(st, m["show_if"]):
                continue
            if n or here in m.get("scenes", []):
                rows.append(f"  [{'x' if n else ' '}] {mid}: {m['text']}" + (f" (x{n})" if n > 1 else ""))
        if not rows:
            return ""
        if st["scene"] >= len(self.scenes) - 1 and self.score_lines(st):
            rows.append(f"  {self.score_lines(st)[0]} Your ending must match this count.")
        gate = self.meta.get("scene_gates", {}).get(here)
        return ("Mission progress (when the squad achieves one, record it: "
                "{\"op\": \"milestone\", \"id\": \"<id>\"}):\n" + "\n".join(rows)
                + (f"\nnext_scene is refused until: {gate['why']}" if gate and not self.holds(st, gate) else ""))

    def score_lines(self, st):
        s = self.meta.get("score")
        if not s:
            return []
        got = [i for i in s["ids"] if self.done(st, i)]
        return [f"{s['label']}: {len(got)} of {len(s['ids'])}" + (f" ({', '.join(got)})" if got else "") + "."]

    def milestone(self, st, c, out):
        ms, mid = self.meta.get("milestones", {}), c.get("id", "")
        if mid not in ms:
            out.append(f"(Unknown milestone '{mid}' ignored: only the ids in the Mission progress list count.)"); return
        if ms[mid].get("auto"):  # e.g. a vote's result or a countdown's disaster: only the script records it
            out.append(f"(Milestone '{mid}' is recorded by the script itself, not by command.)"); return
        if ms[mid].get("unless") and self.done(st, ms[mid]["unless"]):
            out.append(f"(Milestone '{mid}' refused: {ms[mid].get('unless_why', 'no longer possible')})"); return
        got = st.setdefault("milestones", {})
        if got.get(mid) and not ms[mid].get("repeat"):
            out.append(f"(Milestone '{mid}' is already recorded.)"); return
        got[mid] = got.get(mid, 0) + 1
        out.append(f"Mission progress: {ms[mid]['text']}" + (f" ({c['note']})" if c.get("note") else "") + ".")
        self.derive(st, mid, out)

    def derive(self, st, mid, out):
        """adventure.json "derived": {"id": {"when": "trigger_id", "count": [ids], "min": 3, "fail": "..."}}
        or {"all"/"any": [ids]}: the script records "id" itself when its condition holds (checked when "when" is
        recorded, or on every milestone if there's no "when")."""
        ms, got = self.meta.get("milestones", {}), st.setdefault("milestones", {})
        for did, rule in self.meta.get("derived", {}).items():
            if got.get(did) or rule.get("when", mid) != mid:
                continue
            if ms[did].get("unless") and got.get(ms[did]["unless"]):
                continue
            if "count" in rule:
                hits = [k for i in rule["count"] for k in ms
                        if (k.startswith(i[:-1]) if i.endswith("*") else k == i) and got.get(k)]
                ok = len(hits) >= rule["min"]
                if rule.get("when"):
                    out.append(f"Tally: {len(hits)} of {rule['min']} needed"
                               + (f" ({', '.join(hits)})" if hits else "") + ".")
            else:
                ok = self.holds(st, rule)
            if ok:
                got[did] = 1
                out.append(f"Mission progress: {ms[did]['text']}.")
                self.derive(st, did, out)  # chains, e.g. an alliance that secures a campus
            elif rule.get("fail"):
                out.append(rule["fail"])

    def scene_op(self, st, c, out, min_rounds, keep):
        """Handle next_scene / end_mission / milestone. `keep(entity)` says which entities survive a scene change.
        Returns True if the command was a scene command."""
        op, last = c.get("op"), len(self.scenes) - 1
        # adventure.json can set {"min_rounds": {"01": 1}} for short scenes (keyed by the file's number)
        min_rounds = self.meta.get("min_rounds", {}).get(self.scene_key(st), min_rounds)
        gate = self.meta.get("scene_gates", {}).get(self.scene_key(st))
        if op == "milestone":
            self.milestone(st, c, out)
        elif op == "next_scene" and st.get("scene_cycles", 0) < min_rounds:
            out.append(f"(next_scene refused: this scene has only had {st.get('scene_cycles', 0)} rounds. "
                       "Play out its remaining beats first.)")
        elif op == "next_scene" and gate and not self.holds(st, gate) \
                and st.get("scene_cycles", 0) < gate.get("max_rounds", 10 ** 6):  # a safety valve against stalls
            out.append(f"(next_scene refused: {gate['why']} Keep playing this scene: offer the squad its options.)")
        elif op == "next_scene" and st["scene"] >= last:
            out.append("(Already in the final scene; use end_mission when the debrief is done.)")
        elif op == "end_mission" and st["scene"] >= last and gate and st.get("scene_cycles", 0) < min_rounds:
            out.append(f"(end_mission refused: this scene has only had {st.get('scene_cycles', 0)} rounds. "
                       "Play out its beats first.)")
        elif op == "end_mission" and st["scene"] >= last and gate and not self.holds(st, gate) \
                and st.get("scene_cycles", 0) < gate.get("max_rounds", 10 ** 6):
            out.append(f"(end_mission refused: {gate['why']})")
        elif op == "end_mission" and st["scene"] < last:
            out.append(f"(end_mission refused: the adventure still has {last - st['scene']} "
                       "scene(s) to play, including its climax.)")
        elif op == "next_scene":
            st["scene"] = min(st["scene"] + 1, last); st["combat"] = None; st["scene_cycles"] = 0
            st["entities"] = {n: e for n, e in st["entities"].items() if keep(e)}
            skip = self.meta.get("skip_unless", {})
            while st["scene"] < last and self.scene_key(st) in skip and not self.holds(st, skip[self.scene_key(st)]):
                out.append(f"(Scene \"{self.scene_title(st)}\" skipped: {skip[self.scene_key(st)]['why']})")
                st["scene"] += 1
            out.append(f"--- New scene: {self.scene_title(st)} ---")
        elif op == "end_mission":
            st["ended"] = c.get("outcome", "ended"); out.append(f"MISSION OVER: {st['ended']}.")
            out += self.score_lines(st)
        else:
            return False
        return True

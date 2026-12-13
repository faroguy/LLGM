"""Questions for making a character, shared by every game that makes them.

Rules for every game: making a character is never rushed (callers wrap it in `untimed()`), questions speak to the player rather
than a seat, Discord buttons hold 80 characters (long options are posted in full first, with short buttons), and a
player can ask what an option means: a "❓ Ask about one of these" button, or `? name` in a long numbered list. What
an option means comes from the game's own glossary (its powers, skills, talents...).
"""
import difflib
import re

from llgm.common import RNG, ask_choice, ask_human, ask_text, notice

ASK = "❓ Ask about one of these"


def you(question):
    """Questions speak to the player (Discord already @-mentions them), never to a seat like 'Hero 1'."""
    return question[:1].upper() + question[1:]


class Glossary:
    """What the game's options mean. `entries` maps a name to its description; `kind_of(name)` says what it is (shown
    when a player asks); `name_of(option)` finds the entry an option is about ('Telekinesis (power, have d8)')."""

    def __init__(self, entries=None, kind_of=None, noun="option"):
        self.entries = entries or {}
        self.kind_of = kind_of or (lambda name: "")
        self.noun = noun

    def describe(self, name):
        return self.entries.get(name, "")

    def name_of(self, option):
        name = re.split(r" \(|:", option)[0].strip()
        return name if self.describe(name) else None

    def match(self, text):
        low = re.sub(r"[^a-z0-9 ]", "", str(text or "").lower()).strip()
        names = list(self.entries)
        exact = next((n for n in names if n.lower() == low), None)
        if exact or not low:
            return exact
        hits = [n for n in names if low in n.lower() or n.lower() in low]
        if len(hits) == 1:
            return hits[0]
        close = difflib.get_close_matches(low, [n.lower() for n in names], n=1, cutoff=0.7)
        return next(n for n in names if n.lower() == close[0]) if close else None


class Asker:
    """Questions for one seat. People get the shared IO (untimed by the caller); the AI decides with `ai(options)`."""

    glossary = Glossary()

    def __init__(self, seat, human, log, glossary=None):
        self.seat, self.human, self.log = seat, human, log
        if glossary is not None:
            self.glossary = glossary

    def tell(self, text):
        if self.human:
            notice(text, seat=self.seat)
        self.log.append(text)

    def choose(self, question, options, ai=None):
        options = [o for o in options if o]
        if not options:
            return None
        if len(options) == 1:
            if self.human:
                notice(f"{you(question)} **{options[0]}**: it's your only option.", seat=self.seat)
            return options[0]
        if not self.human:
            return ai(options) if ai else RNG.choice(options)
        known = {o: self.glossary.name_of(o) for o in options if self.glossary.name_of(o)}
        if known and any(self.glossary.describe(n) not in o for o, n in known.items()):  # show what each one is
            notice("\n".join(f"**{o}**: {self.glossary.describe(n)}" for o, n in known.items()), seat=self.seat)
        while True:
            pick = self._choose_once(question, options, asking=bool(known))
            if pick != ASK:
                return pick
            what = ask_text(f"Which {self.glossary.noun} would you like to know more about?", seat=self.seat, default="")
            self.explain(what)

    def _choose_once(self, question, options, asking):
        extra = [ASK] if asking else []
        if all(len(o) <= 80 for o in options) and len(options) + len(extra) <= 25:
            return ask_choice(you(question), options + extra, seat=self.seat)
        # Discord buttons hold 80 characters: post the full descriptions, and make the buttons just the names
        short = [o.split(":")[0].strip()[:80] for o in options]
        if len(options) + len(extra) <= 25 and len(set(short)) == len(short):
            notice("\n".join(f"**{s}**{o[len(s):]}" if o.startswith(s) else f"**{s}**: {o}" for s, o in zip(short, options)),
                   seat=self.seat)
            pick = ask_choice(f"{you(question)} (the details are just above)", short + extra, seat=self.seat)
            return ASK if pick == ASK else options[short.index(pick)]
        listing = "\n".join(f"{i + 1}. {o}" for i, o in enumerate(options))
        notice(listing, seat=self.seat)
        while True:
            ans = ask_text(f"{you(question)} Reply with the number from the list just above"
                           + (", or ask about one, e.g. `? name`." if asking else "."), seat=self.seat, default="1")
            low = (ans or "").strip().lower()
            if asking and re.match(r"^(\?|what('s| is| does)|tell me|explain|describe)", low):
                self.explain(re.sub(r"^(\?|what's|what is|what does|tell me about|tell me|explain|describe)\s*", "", low))
                continue
            m = re.fullmatch(r"\s*(\d+)\.?\s*", ans or "")
            if m and 1 <= int(m.group(1)) <= len(options):
                return options[int(m.group(1)) - 1]
            hit = [o for o in options if low and low in o.lower()]
            if len(hit) == 1:
                return hit[0]

    def explain(self, what):
        """The book's description of an option, found by name."""
        name = self.glossary.match(what)
        if name:
            kind = self.glossary.kind_of(name)
            notice(f"**{name}**" + (f" ({kind})" if kind else "") + f": {self.glossary.describe(name)}", seat=self.seat)
        else:
            notice(f"I couldn't find a {self.glossary.noun} called \"{str(what).strip()}\". Try its name as it's written in the list.",
                   seat=self.seat)

    def text(self, question, ai_value, default=""):
        if not self.human:
            return ai_value
        return (ask_text(you(question), seat=self.seat, default=default) or "").strip() or ai_value

    def yes(self, question, ai=False):
        return ask_human(you(question), seat=self.seat) if self.human else ai

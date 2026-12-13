"""Each player's own characters, made outside any game and brought into one.

A game that makes characters declares it in its engine:

    CREATION = {"noun": "pilot", "seat": "Pilot"}

with optional "module" (the creation module's name in the game's folder; default "creation"), "legacy_roster" (an
older roster file in the saves folder that moves into the library the first time it's read) and "game" (the name
shown to players, if not the engine's NAME). The creation module has
`make(seat, human, taken)` (the whole creation, untimed for people) and `summary(sheet)`; the engine has
`install(st, seat, sheet)` and `carry_forward(st)`, which returns {seat: the sheet as it stands after play} so results
are saved back to the character.

Placeholder seats ("Pilot 1", "Hero 2") are filled from the library: the character its player picked on
Discord (`chosen`), else one of the owner's (a terminal player is asked; the AI's seats keep theirs), else a new one.
"""
import re

from llgm import plugins, roster
from llgm.common import ask_choice, is_human, notice, untimed


def spec(system):
    """The game's CREATION declaration, or None."""
    return plugins.creation(system)


def systems():
    """Every installed game that makes characters."""
    return [n for n in plugins.names() if spec(n)]


def supported(system):
    return bool(spec(system))


def noun(system):
    return spec(system)["noun"]


def game_name(system):
    return spec(system).get("game") or plugins.title(system)


def module(system):
    return plugins.module(system, spec(system).get("module", "creation"))


def is_placeholder(system, name):
    return supported(system) and bool(re.fullmatch(rf"{spec(system)['seat']} [1-9]", str(name)))


def make(system, seat, human, taken=()):
    return module(system).make(seat, human, taken)


def summary(system, sheet):
    text = module(system).summary(sheet)
    if sheet.get("retired"):
        text += "\n(Retired.)"
    history = sheet.get("history") or []
    if history:
        text += f"\nPlayed {len(history)} time{'s' if len(history) != 1 else ''}; last: {history[-1].get('title')}, {history[-1].get('outcome')}."
    return text


def usable(system, owner, roster_dir=None):
    """An owner's characters that can join a game: {name: sheet}."""
    return {n: s for n, s in roster.of(roster_dir, system, owner).items() if not s.get("retired")}


def fill_seats(st, cfg, system, seats, taken, install, roster_dir=None, build=None):
    """Seat a character in each placeholder seat; returns lines for the transcript. `taken` is the names already in the
    party; `build(seat, human, taken)` makes a new one when the game needs more than `make` knows (e.g. which
    playbooks already in use). Who owns each seat's character is kept in the save (`owner_of`) for carrying results
    back."""
    build = build or (lambda seat, human, names: make(system, seat, human, names))
    out = []
    owners, chosen = cfg.get("owners") or {}, cfg.get("chosen") or {}
    word = noun(system)
    for seat in seats:
        human = is_human(cfg, seat)
        owner = str(owners.get(seat) or (cfg.get("owner", "console") if human else f"ai:{seat}"))
        mine = {n: s for n, s in usable(system, owner, roster_dir).items() if n not in taken}
        pick, sheet = chosen.get(seat), None
        if pick:
            owner = str(pick["owner"])
            sheet = usable(system, owner, roster_dir).get(pick["name"])
            if sheet is None and human:
                notice(f"Your {word} {pick['name']} isn't saved any more, so let's sort out another.", seat=seat)
        if sheet is None and mine and human:
            notice(f"Your {word}s:\n\n" + "\n\n".join(summary(system, s) for s in mine.values()), seat=seat)
            with untimed():
                answer = ask_choice(f"Bring back one of your {word}s, or make a new one?",
                                    list(mine)[:24] + [f"Make a new {word}"], seat=seat)
            sheet = mine.get(answer)
        elif sheet is None and mine and cfg.get(f"ai_{word.lower()}s", "reuse") == "reuse":
            sheet = next(iter(mine.values()))
        if sheet is None:
            sheet = build(seat, human, set(taken) | set(roster.of(roster_dir, system, owner)))
            roster.save(roster_dir, system, owner, sheet)
            out.append(f"{seat} is a new {word}: " + module(system).summary(sheet))
        else:
            out.append(f"{seat} is {sheet['name']}, back again.")
        install(st, seat, sheet)
        st.setdefault("owner_of", {})[seat] = owner
        taken = set(taken) | {sheet["name"]}
    return out


def save_back(eng, st, roster_dir=None, title=None):
    """After a game: each seated library character, as play left it, goes back to its owner's list. Once per game."""
    if st.get("saved_back") or not hasattr(eng, "carry_forward"):
        return []
    system = getattr(eng, "SYSTEM_KEY", None) or st.get("system")
    saved = []
    for seat, sheet in (eng.carry_forward(st) or {}).items():
        owner = (st.get("owner_of") or {}).get(seat)
        if not owner or not sheet.get("name"):
            continue
        sheet = dict(sheet)
        sheet["history"] = list(sheet.get("history") or []) + [{"title": title or eng.log_title(), "outcome": st.get("ended")}]
        roster.save(roster_dir, system, owner, sheet)
        saved.append(sheet["name"])
    st["saved_back"] = True
    return saved

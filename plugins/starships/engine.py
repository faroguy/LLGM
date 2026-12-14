"""Starships in FATE: a Fate Core hack where each player's character is a capital ship.

Ships roll 4dF + a ship skill on the ladder and use Fate's four actions, aspects, fate points and compels. Damage
fills a Shields track (4 boxes), then Hull (6), one box per shift; consequences soak only what the boxes can't take.
Enemy ships stand at a range band from each other ship (Far, Long, Close, Broadside), and fighters, bombers and mines
are pieces on the field of their own. The rules are in rules/gm-rules.md; README.md has the setting and credits.
"""
import difflib
import json
import os
import re
from itertools import combinations

from llgm.common import RNG, Adventure, ask_human, ask_text, is_human, load, recent

NAME = "Starships in FATE"
TAGS = ["starships-in-fate", "session-transcript"]
CREATION = {"noun": "ship", "seat": "Ship"}  # players' own ships, made with /character new (see creation.py)
HERE = os.path.dirname(os.path.abspath(__file__))

CFG, SHIPS, TEMPLATES, ADV = {}, {}, {}, None
NAMES = {}  # "Ship 2" -> the ship's own name, for seats filled from the players' own ships
GM_RULES = load(os.path.join(HERE, "rules", "gm-rules.md"))
PLAYER_RULES = load(os.path.join(HERE, "rules", "player-rules.md"))

LADDER = {8: "Legendary", 7: "Epic", 6: "Fantastic", 5: "Superb", 4: "Great", 3: "Good", 2: "Fair",
          1: "Average", 0: "Mediocre", -1: "Poor", -2: "Terrible"}
SKILLS = ("Command", "Maneuver", "Fighters", "Bombers", "Point Defense", "Weapons", "Engines", "Crew", "Systems",
          "Engineering", "Sensors")
CLASSES = ("Frigate", "Destroyer", "Cruiser", "Battleship", "Carrier")
CONSEQ = {"mild": 2, "moderate": 4, "severe": 6}
STEPS = ("mild", "moderate", "severe")
BANDS = ("Far", "Long", "Close", "Broadside")
CRAFT = ("Fighters", "Bombers", "Mines")
CRAFT_SKILL = {"Fighters": "Fighters", "Bombers": "Bombers", "Mines": "Bombers"}
CRAFT_ETA = {"Far": None, "Long": 2, "Close": 1, "Broadside": 0}  # rounds to reach a target at that range
CRAFT_TOUGHNESS = 2  # attacks an ancillary craft (or a minefield) takes before it's ineffective
# Default defence against each attacking skill; the GM can name another with "defense".
DEFENSE = {"Weapons": "Maneuver", "Point Defense": "Maneuver", "Engines": "Maneuver", "Maneuver": "Maneuver",
           "Systems": "Systems", "Crew": "Crew", "Sensors": "Sensors", "Command": "Command",
           "Engineering": "Engineering"}
SEAT_RE = re.compile(r"\b(SHIP|Ship) ([1-9])\b")


def setup(cfg):
    global ADV
    CFG.clear(); CFG.update(cfg)
    SHIPS.clear()
    SHIPS.update({k: v for k, v in load(os.path.join(HERE, "characters.json")).items() if not k.startswith("_")})
    ADV = Adventure(os.path.join(HERE, "adventures", cfg.get("adventure", "rogue-asteroid")))
    TEMPLATES.clear()
    TEMPLATES.update({k: v for k, v in load(os.path.join(HERE, "enemies.json")).items() if not k.startswith("_")})
    extra = ADV.file("npc-templates.json")  # an adventure's own ships and stations
    if os.path.exists(extra):
        TEMPLATES.update({k: v for k, v in load(extra).items() if not k.startswith("_")})


def log_title():
    return ADV.title


def ladder(n):
    return f"{LADDER.get(n, 'Legendary+' if n > 8 else 'Abysmal')} ({n:+d})"


# ---------------------------------------------------------------- ships made by players (the "Ship N" seats)

def is_seat(name):
    return bool(SEAT_RE.fullmatch(str(name)))


def roster_dir():
    """Players' own ships outlive any one game (a Discord game's saves_dir is its own folder)."""
    return CFG.get("roster_dir")


def install(st, seat, ship):
    """Seat a player's own ship: the sheet lives in the save (`built`) so a resumed game has it."""
    st.setdefault("built", {})[seat] = ship
    SHIPS[seat] = ship
    NAMES[seat] = ship["name"]
    st["entities"][seat] = new_ship(ship, "pc")


def restore(st):
    NAMES.clear()
    for seat, ship in st.get("built", {}).items():
        SHIPS[seat] = ship
        NAMES[seat] = ship["name"]


def display_name(st, seat):
    return NAMES.get(seat, seat)


def display_text(text):
    """'Ship 2' becomes the ship's own name in anything people (or the model) read."""
    if not NAMES or not text:
        return text

    def sub(m):
        name = NAMES.get(f"Ship {m.group(2)}")
        return (name.upper() if m.group(1) == "SHIP" else name) if name else m.group(0)
    return SEAT_RE.sub(sub, text)


def seat_named(name):
    low = str(name or "").strip().lower()
    return next((s for s, n in NAMES.items() if n.lower() == low), None)


def pre_mission(st):
    """Empty "Ship N" seats get their ships before the first scene: the one its player picked on Discord, else one of
    the owner's saved ships, else a new one (creation.py). New ships are saved under their owner."""
    from llgm import library
    seats = [n for n in CFG["party"] if is_seat(n) and n not in st.get("built", {})]
    taken = {n for n in CFG["party"] if not is_seat(n)} | set(NAMES.values())
    return library.fill_seats(st, CFG, "starships", seats, taken, install, roster_dir())


def carry_forward(st):
    """Ships come home repaired, with the scenario's milestone: significant at the end of each scenario, major at the
    end of a story arc (adventure.json "milestone"). Their sheets then go back to their owners."""
    if st.get("ended") and not st.get("end_milestone_done"):
        level = ADV.meta.get("milestone", "significant")
        lines = award(st, level)
        st["end_milestone_done"] = True
        st.setdefault("advancement", []).extend(lines)
    return {seat: dict(ship) for seat, ship in st.get("built", {}).items()}


def award(st, level, only=None):
    """A milestone for the players' own ships (people only: the example ships and the AI's ships stay as written)."""
    from . import advancement
    lines = []
    for seat, ship in st.get("built", {}).items():
        if only and seat != only:
            continue
        line = advancement.advance(seat, ship, level, is_human(CFG, seat))
        if line:
            SHIPS[seat] = ship
            lines.append(line)
    return lines


def cmd_award_milestone(st, c, out):
    """The host (through a director's note) awards a milestone during play, e.g. a minor one at the end of a session."""
    level = str(c.get("level", "minor")).lower()
    if level not in ("minor", "significant", "major"):
        out.append("(Milestone levels: minor, significant, major.)"); return
    only = find(st, c["who"]) if c.get("who") else None
    lines = award(st, level, only)
    out.extend(lines or [f"(No player's own ship to advance: the example ships and the AI's ships stay as written.)"])


# ---------------------------------------------------------------- state

def new_ship(sheet, kind, side=None):
    return {"kind": kind, "side": side or ("fleet" if kind == "pc" else sheet.get("side", "enemy")),
            "fp": sheet.get("refresh", 3) if kind == "pc" else 0, "statuses": [],
            "shields": 0, "hull": 0, "shields_offline": False, "shield_hit": False,
            "consequences": {k: None for k in (STEPS if kind == "pc" else sheet.get("consequences", STEPS))},
            "free_invokes": {}, "craft": {}}


def placeholder(seat):
    """A seat whose ship isn't made yet (it's made before the first scene)."""
    return {"name": seat, "class": "", "aspects": [f"{seat}: a ship still to be chosen"], "skills": {}, "stunts": {},
            "refresh": 3, "shields": 4, "hull": 6, "seat": True}


def new_state():
    NAMES.clear()
    for n in CFG["party"]:
        if n not in SHIPS and is_seat(n):
            SHIPS[n] = placeholder(n)
    return {"system": "starships", "entities": {n: new_ship(SHIPS[n], "pc") for n in CFG["party"]}, "aspects": {},
            "gm_fp": len(CFG["party"]), "scene": 0, "combat": None, "ranges": {}, "default_range": "Far",
            "hazards": {}, "summary": "The session has not started yet.", "transcript": [], "cycle": 0,
            "ended": None, "log_file": None}


def add_member(st, name):
    if name not in SHIPS and is_seat(name):
        SHIPS[name] = placeholder(name)
    st["entities"][name] = new_ship(SHIPS[name], "pc")


def add_npcs(st, template, names):
    t = TEMPLATES[template]
    for n in names:
        st["entities"][n] = dict(new_ship(t, "npc"), template=template)


def sheet(st, who):
    e = st["entities"][who]
    if e["kind"] == "pc":
        return SHIPS[who]
    if e["kind"] == "craft":
        return sheet(st, e["owner"]) if e["owner"] in st["entities"] else {"skills": {}}
    return TEMPLATES[e["template"]]


def find(st, name):
    if not (name or "").strip():
        raise KeyError("no ship named")
    name = seat_named(name) or name
    if name in st["entities"]:
        return name
    low = name.lower()
    for n in st["entities"]:
        if n.lower() == low or display_name(st, n).lower() == low:
            return n
    for n in st["entities"]:  # "Stalwart" for "H.M.S. Stalwart"
        if low in n.lower().split(" ", 1)[-1:] or n.lower().endswith(" " + low):
            return n
    for t in TEMPLATES:
        if low.startswith(t.lower()) or t.lower().startswith(low):
            add_npcs(st, t, [name])
            return name
    close = difflib.get_close_matches(name, list(st["entities"]), n=1, cutoff=0.85)
    if close:
        return close[0]
    raise KeyError(f"unknown ship '{name}'")


def out_of_play(e):
    return bool({"Adrift", "Conceded", "Ineffective"} & set(e["statuses"]))


def skill_of(st, who, skill):
    s = sheet(st, who)
    skill = next((k for k in SKILLS if k.lower() == str(skill).lower()), skill)
    return skill, s.get("skills", {}).get(skill, 0)


def max_track(st, who, track):
    return sheet(st, who).get(track, 4 if track == "shields" else 6)


def all_aspects(st, who):
    e, s = st["entities"][who], sheet(st, who)
    own = list(s.get("aspects", []))
    cons = [c for c in e.get("consequences", {}).values() if c]
    return own, cons, list(st["aspects"])


# ---------------------------------------------------------------- range bands

def pair(a, b):
    return "|".join(sorted((a, b)))


def range_between(st, a, b):
    ea, eb = st["entities"].get(a, {}), st["entities"].get(b, {})
    if ea.get("kind") == "craft" or eb.get("kind") == "craft":
        return "Broadside"  # craft that have arrived are right on top of their target
    return st["ranges"].get(pair(a, b), st.get("default_range", "Far"))


# ---------------------------------------------------------------- dice and invokes

def four_df():
    return [RNG.choice((-1, 0, 1)) for _ in range(4)]


def fmt_dice(d):
    return "".join({-1: "-", 0: "0", 1: "+"}[x] for x in d)


def roll(st, who, skill, bonus=0):
    skill, rating = skill_of(st, who, skill)
    d = four_df()
    return {"who": who, "skill": skill, "rating": rating, "dice": d, "total": sum(d) + rating + bonus,
            "bonus": bonus, "invokes": [], "notes": []}


def match_aspect(name, pool):
    low = (name or "").lower()
    return next((a for a in pool if a.lower() == low), None) or \
        next(iter(difflib.get_close_matches(name or "", pool, n=1, cutoff=0.6)), None)


def ask_invoke(st, who, r, need, options):
    e = st["entities"][who]
    free = [a for a in options if e["free_invokes"].get(a) or st["aspects"].get(a, {}).get("free", {}).get(who)]
    menu = "\n".join(f"    {i}. {a}" for i, a in enumerate(options, 1))
    ans = ask_text(f"You rolled {fmt_dice(r['dice'])} for {r['total']:+d}; you need {need:+d} more to succeed. "
                   f"Fate points: {e['fp']}. Free invokes: {', '.join(free) or 'none'}.\n{menu}\n"
                   f"Invoke which aspect for +2? (number, or Enter to accept the roll)", seat=who)
    return options[int(ans) - 1] if ans.isdigit() and 0 < int(ans) <= len(options) else None


def spend_invoke(st, who, aspect):
    """Pay for one invoke: a free invoke if there is one, else a fate point (player ships) or the GM's pool."""
    e = st["entities"][who]
    if e["free_invokes"].get(aspect):
        e["free_invokes"][aspect] -= 1
        return "free invoke"
    sa = st["aspects"].get(aspect)
    if sa and sa.get("free", {}).get(who):
        sa["free"][who] -= 1
        if sa.get("boost") and not any(sa["free"].values()):
            del st["aspects"][aspect]  # a boost is gone once used
        return "free invoke"
    if e["kind"] == "pc" and e["fp"] > 0:
        e["fp"] -= 1
        return "1 fate point"
    if e["kind"] != "pc" and st["gm_fp"] > 0:
        st["gm_fp"] -= 1
        return "1 GM fate point"
    return None


def apply_invokes(st, r, target_total, offered):
    """After the roll: invoke offered aspects (+2 each, each aspect once) until the roll beats the target."""
    who = r["who"]
    e = st["entities"][who]
    own, cons, scene = all_aspects(st, who)
    pool = own + cons + scene
    offered = [m for m in (match_aspect(a, pool) for a in offered or []) if m]
    free = [a for a in scene if st["aspects"][a].get("free", {}).get(who)] + \
           [a for a in e["free_invokes"] if e["free_invokes"][a]]
    order = list(dict.fromkeys(free + offered))
    used = set()
    while r["total"] <= target_total:
        need = target_total + 1 - r["total"]
        options = [a for a in order if a not in used]
        if not options:
            break
        if is_human(CFG, who):
            a = ask_invoke(st, who, r, need, options)
            if not a:
                break
        else:
            a = options[0]
            if a not in free and e["kind"] == "pc" and need > 2 and e["fp"] < (need + 1) // 2:
                break  # can't close the gap: don't waste fate points
        paid = spend_invoke(st, who, a)
        used.add(a)
        if paid:
            r["total"] += 2
            r["invokes"].append(f"{a} (+2, {paid})")
    return r


def fmt(st, r):
    inv = f" + invokes: {'; '.join(r['invokes'])}" if r["invokes"] else ""
    bon = f" {r['bonus']:+d}" + (f" ({', '.join(r['notes'])})" if r["notes"] else "") if r["bonus"] or r["notes"] else ""
    return (f"{display_name(st, r['who'])} rolls {r['skill']} {ladder(r['rating'])}: [{fmt_dice(r['dice'])}]{bon}{inv} "
            f"= {ladder(r['total'])}")


def outcome(shifts):
    return "SUCCEEDS WITH STYLE" if shifts >= 3 else "SUCCEEDS" if shifts >= 1 else "TIES" if shifts == 0 else "FAILS"


def boost(st, who, name):
    st["aspects"][f"{name} (boost)"] = {"free": {who: 1}, "boost": True}


# ---------------------------------------------------------------- damage

def tracks_txt(st, who):
    e = st["entities"][who]
    if e["kind"] == "craft":
        return f"hits {e['hits']}/{CRAFT_TOUGHNESS}" + (f", arriving in {e['eta']} round(s)" if e["eta"] else "")
    sh, hu = max_track(st, who, "shields"), max_track(st, who, "hull")
    shields = "offline" if e["shields_offline"] else "[" + "X" * e["shields"] + "." * (sh - e["shields"]) + "]"
    return f"shields {shields} hull [{'X' * e['hull']}{'.' * (hu - e['hull'])}]"


def take_hit(st, who, shifts, out, source=""):
    """A hit of N shifts fills N boxes: Shields first (unless they're offline), then Hull. Shifts the boxes can't take
    are soaked by consequences; a ship that can't soak them all is adrift."""
    e, name = st["entities"][who], display_name(st, who)
    if e["kind"] == "craft":
        e["hits"] += 1
        if e["hits"] >= CRAFT_TOUGHNESS:
            craft_down(st, who, out)
        else:
            out.append(f"{name} is hit ({e['hits']} of {CRAFT_TOUGHNESS}).")
        return
    sh_free = 0 if e["shields_offline"] else max_track(st, who, "shields") - e["shields"]
    if sheet(st, who).get("rules", {}).get("adamantine") and sh_free == 0 and shifts == 1:
        out.append(f"{name}'s Adamantine Plating shrugs off the single point of damage.")
        return
    parts, rem = [], shifts
    take = min(rem, sh_free)
    if take:
        e["shields"] += take; e["shield_hit"] = True; rem -= take
        parts.append(f"{take} to shields")
    take = min(rem, max_track(st, who, "hull") - e["hull"])
    if take:
        e["hull"] += take; rem -= take
        parts.append(f"{take} to hull")
    if rem > 0:
        slots = sorted(((k, CONSEQ[k]) for k, v in e["consequences"].items() if v is None), key=lambda x: x[1])
        best = None
        for n in range(1, len(slots) + 1):
            for combo in combinations(slots, n):
                total = sum(v for _, v in combo)
                if total >= rem and (best is None or total < sum(v for _, v in best)):
                    best = combo
            if best:
                break
        if best is None:
            e["statuses"].append("Adrift")
            out.append(f"{name} takes {shifts} shifts ({', '.join(parts) or 'no boxes left'}) and can't soak the last "
                       f"{rem}: {name} is ADRIFT, out of the fight (recoverable and repairable later). The attacker "
                       f"says how it ends up.")
            return
        for k, v in best:
            label = f"Damaged by {display_name(st, source) if source in st['entities'] else source or 'the attack'} ({k})"
            e["consequences"][k] = label
            if source in st["entities"]:
                st["entities"][source]["free_invokes"][label] = 1  # the attacker's free invoke on it
            parts.append(f"a {k.upper()} consequence \"{label}\" soaks {v}")
        out.append(f"{name} takes {shifts} shifts: " + "; ".join(parts) + f". Now {tracks_txt(st, who)}. GM: rename "
                   "each new consequence for what the hit did (a breached deck, a fire, a damaged system).")
        return
    out.append(f"{name} takes {shifts} shift{'s' if shifts != 1 else ''}: {', '.join(parts)}. Now {tracks_txt(st, who)}.")


def craft_down(st, who, out):
    """An ancillary craft (or minefield) that has taken its 2 attacks is ineffective: it goes home to be repaired."""
    e = st["entities"].pop(who)
    owner = e["owner"]
    if owner in st["entities"]:
        st["entities"][owner]["craft"][e["type"]] = "needs repair"
    back = "is swept away" if e["type"] == "Mines" else "is ineffective and returns to its carrier"
    out.append(f"{display_name(st, who)} {back}. {display_name(st, owner)} can spend an action to repair and rearm "
               f"them (`rearm`).")


# ---------------------------------------------------------------- commands

def hazard_penalty(st, skill):
    kinds = set(st.get("hazards", {}).values())
    if skill == "Sensors" and "obscuring" in kinds:
        return -2, "obscuring hazard"
    if skill == "Maneuver" and "navigational" in kinds:
        return -2, "navigational hazard"
    return 0, ""


def cmd_roll(st, c, out):
    """Overcome or create an advantage against passive opposition or an opposing ship."""
    who = find(st, c["who"])
    action = c.get("action", "overcome")
    skill = skill_of(st, who, c.get("skill", "Mediocre"))[0]
    pen, why = hazard_penalty(st, skill)
    r = roll(st, who, skill, int(c.get("bonus", 0)) + pen)
    if why:
        r["notes"].append(why)
    if c.get("against"):
        opp = find(st, c["against"])
        o = roll(st, opp, c.get("against_skill") or skill, int(c.get("against_bonus", 0)))
        target, opp_txt = o["total"], fmt(st, o)
    else:
        target = int(c.get("difficulty", 2))
        opp_txt = f"opposition {ladder(target)}"
    if st["entities"][who]["kind"] == "pc" or c.get("invoke"):
        apply_invokes(st, r, target, c.get("invoke"))
    shifts = r["total"] - target
    out.append(f"{fmt(st, r)} vs {opp_txt}: {outcome(shifts)} ({shifts:+d} shifts)"
               + (f" [{c['why']}]" if c.get("why") else ""))
    if action == "create_advantage":
        name = c.get("aspect") or "Advantage"
        tgt = find(st, c["target"]) if c.get("target") else None
        if shifts >= 1:
            n = 2 if shifts >= 3 else 1
            st["aspects"][name] = {"free": {who: n}, **({"on": tgt} if tgt else {})}
            out.append(f"New aspect{' on ' + display_name(st, tgt) if tgt else ''}: \"{name}\" with {n} free "
                       f"invoke{'s' if n > 1 else ''} for {display_name(st, who)}.")
        elif shifts == 0:
            boost(st, who, name)
            out.append(f"{display_name(st, who)} gets a boost: \"{name} (boost)\".")
        else:
            out.append("No advantage created. GM: you may create it anyway with the free invoke going to the "
                       "other side.")
    elif action == "overcome":
        if shifts == 0:
            out.append("Tie: success at a minor cost, or a lesser version of the goal.")
        elif shifts < 0:
            out.append("Failure, or success at a serious cost (GM's choice; say which).")
        elif shifts >= 3:
            boost(st, who, f"{display_name(st, who)}'s Momentum")
            out.append(f"With style: {display_name(st, who)} also gets a boost.")


def craft_of(st, owner, kind):
    return next((n for n, e in st["entities"].items()
                 if e["kind"] == "craft" and e["owner"] == owner and e["type"] == kind), None)


def cmd_attack(st, c, out):
    who, target = find(st, c["who"]), find(st, c["target"])
    we, te = st["entities"][who], st["entities"][target]
    if out_of_play(te):
        out.append(f"({display_name(st, target)} is already out of the fight.)"); return
    if out_of_play(we):
        out.append(f"({display_name(st, who)} is out of the fight and can't attack.)"); return
    skill = skill_of(st, who, c.get("skill") or "Weapons")[0]
    bonus, notes, halve = int(c.get("bonus", 0)), [], False
    if we["kind"] == "craft":  # an attack by a flight of craft uses its carrier's skill
        if we["eta"]:
            out.append(f"({display_name(st, who)} are still {we['eta']} round(s) from the fight.)"); return
        skill = CRAFT_SKILL[we["type"]]
        who = we["owner"]
    elif skill in ("Fighters", "Bombers"):
        flight = craft_of(st, who, skill)
        if not flight:
            out.append(f"({display_name(st, who)} has no {skill.lower()} out. Launch them first with `launch`.)"); return
        if st["entities"][flight]["eta"]:
            out.append(f"({display_name(st, who)}'s {skill.lower()} are still {st['entities'][flight]['eta']} round(s) "
                       f"from the fight.)"); return
    band = "Broadside" if skill in ("Fighters", "Bombers") else range_between(st, who, target)
    if te["kind"] == "craft":
        if skill == "Point Defense":
            bonus += 1; notes.append("eased: Point Defense against craft")
    elif skill == "Weapons":
        if band == "Far":
            out.append(f"({display_name(st, target)} is at Far range: out of range for all weapons.)"); return
        if band == "Long":
            bonus -= 1; notes.append("hindered: Long range")
        elif band == "Broadside":
            bonus += 1; notes.append("eased: Broadside")
    elif skill == "Point Defense":
        if band != "Broadside":
            out.append(f"(Point Defense reaches a capital ship only at Broadside; {display_name(st, target)} is at "
                       f"{band}.)"); return
        halve = True
    if c.get("system"):
        bonus -= 1; notes.append(f"hindered: aiming at the {c['system']}")
    a = roll(st, who, skill, bonus)
    a["notes"] = notes
    if te["kind"] == "craft":
        dskill = c.get("defense") or CRAFT_SKILL[te["type"]]
        defender = te["owner"] if te["owner"] in st["entities"] else target
    else:
        defender = target
        dskill = c.get("defense") or (
            max(("Point Defense", "Fighters"), key=lambda s: skill_of(st, target, s)[1])
            if skill in ("Fighters", "Bombers") else DEFENSE.get(skill, "Maneuver"))
        if dskill == "Bombers" and not craft_of(st, target, "Mines"):
            out.append(f"({display_name(st, target)} has no mines out to defend with; it defends with Maneuver.)")
            dskill = "Maneuver"
    d = roll(st, defender, dskill, int(c.get("defense_bonus", 0)))
    d["who"] = defender
    if we["kind"] == "pc" or c.get("invoke"):
        apply_invokes(st, a, d["total"], c.get("invoke"))
    if st["entities"][defender]["kind"] == "pc":
        apply_invokes(st, d, a["total"] - 1, c.get("defend_invoke"))
    shifts = a["total"] - d["total"]
    out.append(f"{fmt(st, a)} vs {fmt(st, d)}: attack {outcome(shifts)} ({shifts:+d} shifts)"
               + (f" on {display_name(st, target)}" if defender != target else ""))
    if shifts >= 1:
        hit = shifts
        if halve:
            hit = max(1, shifts // 2)
            out.append(f"Point Defense against a capital ship deals half the shifts: {hit}.")
        if shifts >= 3 and c.get("reduce_for_boost"):
            hit -= 1
            boost(st, who, f"{display_name(st, who)}'s Opening")
        if c.get("harm") is False:
            out.append(f"No damage to the tracks ({skill} attack). GM: say what the {hit} shift(s) cost "
                       f"{display_name(st, target)}, as a consequence or an aspect.")
        else:
            take_hit(st, target, hit, out, who)
        if c.get("system") and te["kind"] != "craft":
            out.append(f"GM: the hit strikes {display_name(st, target)}'s {c['system']}. Describe what it does; if it's "
                       f"the shield generator, take the shields offline with the `system` command.")
    elif shifts == 0:
        boost(st, who, f"{display_name(st, who)}'s Near Miss")
        out.append(f"Tie: no damage, but {display_name(st, who)} gets a boost.")
    elif shifts <= -3:
        boost(st, defender, f"{display_name(st, defender)}'s Counter")
        out.append(f"{display_name(st, defender)} defends with style and gets a boost.")


def cmd_launch(st, c, out):
    """Launch fighters or bombers toward a target, or drop mines around the ship."""
    who = find(st, c["who"])
    kind = next((k for k in CRAFT if k.lower() == str(c.get("craft", "")).lower().rstrip("s") + "s"
                 or k.lower() == str(c.get("craft", "")).lower()), None)
    if not kind:
        out.append(f"(Launch what? One of: {', '.join(CRAFT)}.)"); return
    e = st["entities"][who]
    if sheet(st, who).get("class") != "Carrier":
        out.append(f"({display_name(st, who)} isn't a carrier: only carriers have fighters and bombers, and their "
                   f"bombers drop the mines.)"); return
    if e["craft"].get(kind) == "needs repair":
        out.append(f"({display_name(st, who)}'s {kind.lower()} need repairing and rearming first (`rearm`).)"); return
    if craft_of(st, who, kind):
        out.append(f"({display_name(st, who)}'s {kind.lower()} are already out.)"); return
    eta = 0
    if kind != "Mines" and c.get("target"):
        band = range_between(st, who, find(st, c["target"]))
        eta = CRAFT_ETA[band]
        if eta is None:
            out.append("(Craft can't reach a target at Far range.)"); return
    name = f"{who} {kind}"
    st["entities"][name] = {"kind": "craft", "type": kind, "owner": who, "side": e["side"], "hits": 0, "eta": eta,
                            "statuses": [], "free_invokes": {}, "consequences": {}}
    e["craft"][kind] = "out"
    if kind == "Mines":
        out.append(f"{display_name(st, who)} drops mines around itself: while they last it can defend with Bombers. "
                   f"They're swept away after {CRAFT_TOUGHNESS} attacks.")
    else:
        out.append(f"{display_name(st, who)} launches its {kind.lower()}"
                   + (f" toward {display_name(st, find(st, c['target']))}" if c.get("target") else "")
                   + (f": they arrive in {eta} round(s)." if eta else ": they're in the fight at once."))


def cmd_rearm(st, c, out):
    who = find(st, c["who"])
    e = st["entities"][who]
    kinds = [k for k, v in e["craft"].items() if v == "needs repair"]
    kind = next((k for k in kinds if k.lower().startswith(str(c.get("craft", "")).lower()[:4])), None) \
        or (kinds[0] if kinds else None)
    if not kind:
        out.append(f"({display_name(st, who)} has no craft waiting for repair.)"); return
    e["craft"][kind] = "ready"
    out.append(f"{display_name(st, who)} spends its action repairing and rearming its {kind.lower()}: ready to launch.")


def cmd_range(st, c, out):
    band = next((b for b in BANDS if b.lower() == str(c.get("band", "")).lower()), None)
    if not band:
        out.append(f"(Range bands: {', '.join(BANDS)}.)"); return
    if not c.get("who") and not c.get("target"):
        st["default_range"] = band
        st["ranges"] = {}
        out.append(f"Every ship is now at {band} range from the other side."); return
    who = find(st, c["who"])
    targets = [find(st, c["target"])] if c.get("target") else \
        [n for n, e in st["entities"].items() if e["kind"] != "craft" and e["side"] != st["entities"][who]["side"]]
    for t in targets:
        st["ranges"][pair(who, t)] = band
    out.append(f"{display_name(st, who)} is now at {band} range from {', '.join(display_name(st, t) for t in targets)}.")


def cmd_contest(st, c, out):
    """One exchange of a contest: the winner scores a victory (two with style); first to 3 wins."""
    name = c.get("name", "Contest")
    who, opp = find(st, c["who"]), find(st, c["against"])
    a = roll(st, who, c.get("skill"), int(c.get("bonus", 0)))
    b = roll(st, opp, c.get("against_skill") or c.get("skill"), int(c.get("against_bonus", 0)))
    if st["entities"][who]["kind"] == "pc":
        apply_invokes(st, a, b["total"], c.get("invoke"))
    if st["entities"][opp]["kind"] == "pc":
        apply_invokes(st, b, a["total"], c.get("against_invoke"))
    score = st.setdefault("contests", {}).setdefault(name, {who: 0, opp: 0})
    score.setdefault(who, 0); score.setdefault(opp, 0)
    diff = a["total"] - b["total"]
    out.append(f"CONTEST \"{name}\": {fmt(st, a)} vs {fmt(st, b)}.")
    if diff == 0:
        out.append("Tie: no victory this exchange. GM: add an unexpected twist as a situation aspect.")
        return
    winner = who if diff > 0 else opp
    score[winner] += 2 if abs(diff) >= 3 else 1
    out.append(f"{display_name(st, winner)} wins the exchange{' with style (2 victories)' if abs(diff) >= 3 else ''}. "
               "Score: " + ", ".join(f"{display_name(st, k)} {v}" for k, v in score.items()) + ".")
    if score[winner] >= 3:
        out.append(f"{display_name(st, winner).upper()} WINS THE CONTEST \"{name}\".")
        del st["contests"][name]


def cmd_compel(st, c, out):
    who = find(st, c["who"])
    e, aspect, what = st["entities"][who], c.get("aspect", ""), c.get("what", "")
    if e["kind"] != "pc":
        out.append("(Compels are offered to the players' ships.)"); return
    if is_human(CFG, who):
        accept = ask_human(f"COMPEL on \"{aspect}\": {what}. Accept for +1 fate point? (Refusing costs 1 FP; you "
                           f"have {e['fp']}.)", seat=who)
    else:
        accept = c.get("accept", True) or e["fp"] == 0
    if accept:
        e["fp"] += 1
        out.append(f"COMPEL accepted: {display_name(st, who)}'s \"{aspect}\" - {what}. +1 fate point (now {e['fp']}).")
    elif e["fp"] > 0:
        e["fp"] -= 1
        out.append(f"{display_name(st, who)} refuses the compel on \"{aspect}\" by paying 1 fate point (now {e['fp']}).")


def cmd_aspect(st, c, out):
    name = c["name"]
    if c.get("remove"):
        st["aspects"].pop(name, None)
        st.get("hazards", {}).pop(name, None)
        for e in st["entities"].values():
            for k, v in e.get("consequences", {}).items():
                if v == name:
                    e["consequences"][k] = None
        out.append(f"Aspect removed: \"{name}\"."); return
    if c.get("rename"):
        for e in st["entities"].values():
            for k, v in e.get("consequences", {}).items():
                if v == c["rename"]:
                    e["consequences"][k] = name
            for e2 in st["entities"].values():
                if c["rename"] in e2.get("free_invokes", {}):
                    e2["free_invokes"][name] = e2["free_invokes"].pop(c["rename"])
        out.append(f"\"{c['rename']}\" is now \"{name}\"."); return
    on = find(st, c["on"]) if c.get("on") else None
    st["aspects"][name] = {"free": {}, **({"on": on} if on else {})}
    out.append(f"Situation aspect: \"{name}\"" + (f" (on {display_name(st, on)})" if on else "") + ".")


def cmd_hazard(st, c, out):
    """A space hazard: an aspect for the scene, plus its effect (Hazards rules)."""
    name, kind = c.get("name", "Hazard"), str(c.get("kind", "")).lower()
    if c.get("remove"):
        st["hazards"].pop(name, None); st["aspects"].pop(name, None)
        out.append(f"The hazard \"{name}\" is resolved or left behind."); return
    if kind not in ("obscuring", "navigational", "destructive"):
        out.append("(Hazard kinds: obscuring, navigational, destructive.)"); return
    st["hazards"][name] = kind
    st["aspects"][name] = {"free": {}}
    effect = {"obscuring": "Sensors rolls are 2 harder while it lasts",
              "navigational": "Maneuver rolls are 2 harder while it lasts",
              "destructive": "GM: apply its harm with `damage` (e.g. 1 to every ship each round) or `shields_down`"}[kind]
    out.append(f"Hazard ({kind}): \"{name}\". {effect}.")


def cmd_damage(st, c, out):
    """Damage from something that isn't an attack roll: a hazard, a collision, a reactor breach."""
    names = c.get("targets") or ([c["target"]] if c.get("target") else [])
    if names == ["all"]:
        names = [n for n, e in st["entities"].items() if e["kind"] != "craft" and not out_of_play(e)]
    for n in names:
        who = find(st, n)
        if not out_of_play(st["entities"][who]):
            take_hit(st, who, int(c.get("shifts", 1)), out, c.get("source", "the hazard"))


def cmd_shields_down(st, c, out):
    """Strip a ship's shields (fill the track), e.g. a destructive hazard."""
    names = c.get("targets") or [c.get("target")]
    if names == ["all"]:
        names = [n for n, e in st["entities"].items() if e["kind"] != "craft"]
    for n in names:
        who = find(st, n)
        e = st["entities"][who]
        e["shields"] = max_track(st, who, "shields"); e["shield_hit"] = True
        out.append(f"{display_name(st, who)}'s shields are stripped: {tracks_txt(st, who)}.")


def cmd_system(st, c, out):
    """A ship system knocked out or brought back. The shield generator takes the Shields track with it."""
    who = find(st, c["target"] if c.get("target") else c["who"])
    system, online = c.get("system", "system"), str(c.get("status", "offline")).lower() == "online"
    e = st["entities"][who]
    aspect = f"{system} Offline"
    if "shield" in system.lower():
        e["shields_offline"] = not online
    if online:
        st["aspects"].pop(aspect, None)
        out.append(f"{display_name(st, who)}'s {system} is back online. Now {tracks_txt(st, who)}.")
    else:
        st["aspects"][aspect] = {"free": {}, "on": who}
        out.append(f"{display_name(st, who)}'s {system} is OFFLINE (\"{aspect}\"). Now {tracks_txt(st, who)}.")


def cmd_repair(st, c, out):
    """Skills can recover boxes (never raise the maximum): clear marks from a track."""
    who = find(st, c["who"])
    e = st["entities"][who]
    track = "shields" if str(c.get("track", "hull")).lower().startswith("sh") else "hull"
    n = min(int(c.get("boxes", 1)), e[track])
    e[track] -= n
    out.append(f"{display_name(st, who)} recovers {n} {track} box{'es' if n != 1 else ''}. Now {tracks_txt(st, who)}.")


def cmd_concede(st, c, out):
    who = find(st, c["who"])
    e = st["entities"][who]
    n = 1 + sum(1 for v in e["consequences"].values() if v)
    e["statuses"].append("Conceded")
    if e["kind"] == "pc":
        e["fp"] += n
        out.append(f"{display_name(st, who)} CONCEDES: it leaves the fight on its own terms and gains {n} fate point(s) "
                   f"(now {e['fp']}). The other side says what it loses, within reason.")
    else:
        out.append(f"{display_name(st, who)} CONCEDES and withdraws on its own terms.")


def cmd_recover(st, c, out):
    """A consequence heals (after repairs, or between scenarios)."""
    who = find(st, c["who"])
    e = st["entities"][who]
    slot = c.get("slot", "mild")
    if not e["consequences"].get(slot):
        out.append(f"({display_name(st, who)} has no {slot} consequence.)"); return
    old = e["consequences"][slot]
    e["consequences"][slot] = None
    out.append(f"{display_name(st, who)}'s {slot} consequence \"{old}\" is repaired.")


def cmd_downgrade(st, c, out):
    """A consequence one step less serious (e.g. the Stalwart's Shake it Off): a mild one goes away."""
    who = find(st, c["who"])
    e = st["entities"][who]
    slot = c.get("slot") or next((k for k in reversed(STEPS) if e["consequences"].get(k)), None)
    if not slot or not e["consequences"].get(slot):
        out.append(f"({display_name(st, who)} has no such consequence.)"); return
    text = e["consequences"][slot]
    e["consequences"][slot] = None
    i = STEPS.index(slot)
    if i == 0:
        out.append(f"{display_name(st, who)}'s mild consequence \"{text}\" goes away completely."); return
    lower = STEPS[i - 1]
    if e["consequences"].get(lower):
        out.append(f"(Its {lower} slot is already taken: \"{e['consequences'][lower]}\" stays and \"{text}\" is "
                   f"gone.)")
        return
    new = text.replace(f"({slot})", f"({lower})")
    e["consequences"][lower] = new
    out.append(f"{display_name(st, who)}'s {slot} consequence becomes {lower}: \"{new}\".")


def cmd_fp(st, c, out):
    who = find(st, c["who"])
    e = st["entities"][who]
    n = int(c.get("amount", 1))
    e["fp"] = max(0, e["fp"] + n)
    out.append(f"{display_name(st, who)} {'gains' if n > 0 else 'spends'} {abs(n)} fate point(s)"
               f"{' - ' + c['why'] if c.get('why') else ''} (now {e['fp']}).")


def cmd_start_conflict(st, c, out):
    if st["combat"]:
        out.append("(A fight is already under way.)"); return
    rows = []
    for n, e in st["entities"].items():
        if out_of_play(e) or e["kind"] == "craft" or e.get("side") == "neutral":
            continue
        rows.append((skill_of(st, n, "Sensors")[1], skill_of(st, n, "Maneuver")[1], RNG.random(), n))
    rows.sort(reverse=True)
    st["combat"] = {"round": 1, "order": [r[3] for r in rows]}
    out.append("BATTLE. Turn order by Sensors: " + ", ".join(f"{display_name(st, n)} ({ladder(r)})"
                                                            for r, _, _, n in rows))


def end_fight(st):
    """After a fight: shields come back up and craft come home; hull damage and consequences stay until repaired."""
    st["combat"] = None
    for n in [n for n, e in st["entities"].items() if e["kind"] == "craft"]:
        st["entities"].pop(n)
    for e in st["entities"].values():
        e["shields"], e["shield_hit"] = 0, False
        e["craft"] = {k: ("ready" if v == "out" else v) for k, v in e.get("craft", {}).items()}


def run_commands(st, cmds):
    out = []
    ops = {"roll": cmd_roll, "attack": cmd_attack, "launch": cmd_launch, "rearm": cmd_rearm, "range": cmd_range,
           "compel": cmd_compel, "contest": cmd_contest, "aspect": cmd_aspect, "hazard": cmd_hazard,
           "damage": cmd_damage, "shields_down": cmd_shields_down, "system": cmd_system, "repair": cmd_repair,
           "concede": cmd_concede, "recover": cmd_recover, "downgrade": cmd_downgrade, "fp": cmd_fp, "award_milestone": cmd_award_milestone,
           "start_conflict": cmd_start_conflict}
    for c in cmds:
        op = c.get("op")
        if op in ("overcome", "create_advantage"):
            c = dict(c, op="roll", action=op); op = "roll"
        try:
            # adventure.json "battle_continues": ["03"]: that scene's battle (and everything on the field) carries on
            # into the next scene. Otherwise only the fleet and neutral ships and stations stay.
            carry = op == "next_scene" and ADV.scene_key(st) in ADV.meta.get("battle_continues", [])
            combat, scene = st["combat"], st["scene"]
            keep = (lambda e: True) if carry else (lambda e: e["kind"] == "pc" or e.get("side") == "neutral")
            if ADV.scene_op(st, c, out, CFG.get("scene_min_rounds", 2), keep):
                if carry and st["scene"] != scene:
                    st["combat"] = combat
                elif op == "next_scene" and st["scene"] != scene:  # a new scene: its aspects, hazards and ranges go
                    st["aspects"], st["hazards"], st["ranges"] = {}, {}, {}
                    st["default_range"] = "Far"
                    st["gm_fp"] = len(CFG["party"])
                    end_fight(st)
                    for e in st["entities"].values():
                        e["statuses"] = [s for s in e["statuses"] if s != "Conceded"]
            elif op in ops:
                ops[op](st, c, out)
            elif op == "spawn":
                if c.get("template") not in TEMPLATES:
                    out.append(f"(No ship template '{c.get('template')}'. Templates: {', '.join(TEMPLATES)}.)"); continue
                add_npcs(st, c["template"], c["names"])
                if c.get("band"):
                    for n in c["names"]:
                        for p in [p for p, e in st["entities"].items() if e["kind"] == "pc"]:
                            st["ranges"][pair(n, p)] = c["band"]
                out.append(f"Present: {', '.join(c['names'])} ({c['template']})"
                           + (f" at {c['band']} range." if c.get("band") else "."))
            elif op == "end_conflict":
                end_fight(st)
                out.append("The battle ends. Shields come back up and craft return home; hull damage and "
                           "consequences stay until repaired.")
            else:
                out.append(f"(Unknown command '{op}' ignored.)")
        except Exception as ex:
            out.append(f"(Command {op} failed: {ex})")
    return out


# ---------------------------------------------------------------- turn flow

def round_upkeep(st):
    """Start of a battle round: shields that took no damage last round recover a box, and craft close in."""
    if not st["combat"]:
        return []
    out = []
    for n, e in list(st["entities"].items()):
        if e["kind"] == "craft":
            if e["eta"]:
                e["eta"] -= 1
                if not e["eta"]:
                    out.append(f"{display_name(st, n)} reach the fight.")
            continue
        if out_of_play(e):
            continue
        if e["shields"] and not e["shield_hit"] and not e["shields_offline"]:
            e["shields"] -= 1
        e["shield_hit"] = False
    return out


def turn_order(st):
    if st["combat"]:
        order = [n for n in st["combat"]["order"] if n in CFG["party"]]
        return order + [n for n in CFG["party"] if n not in order]
    return list(CFG["party"])


def can_act(st, name):
    return not out_of_play(st["entities"][name])


def cycle_instruction(st):
    if st["cycle"] == 0:
        return ("Open the scenario as its first scene describes: the fleet's orders, where they are, and what they see. "
                "Offer an opening compel if one fits. End with a clear prompt for the captains.")
    if st["combat"]:
        st["combat"]["round"] += 1
        return ("Resolve the ships' declared actions (attacks, launches, advantages, overcome rolls, moves between "
                "range bands) and take the enemy ships' turns, including their craft. Then describe the new situation.")
    return ("Respond to what the captains just said and did. Roll only when the outcome is uncertain and interesting. "
            "Offer a compel when an aspect would make life complicated. Advance the scene; use next_scene when its "
            "purpose is resolved.")


# ---------------------------------------------------------------- prompts

def officers(rating):
    """The Command rating is the quality of the captain and officers (0 = ordinary officers)."""
    return {0: "ordinary officers", 1: "capable officers", 2: "very good officers"}.get(rating, "exceptional officers")


def status_block(st, gm=False):
    lines = []
    if gm:
        lines.append(f"GM fate points this scene: {st['gm_fp']}")
    if st["aspects"]:
        lines.append("Scene aspects: " + "; ".join(
            f"\"{k}\"" + (f" on {display_name(st, v['on'])}" if v.get("on") else "")
            + (" (free invokes: " + ", ".join(f"{display_name(st, w)} {n}" for w, n in v['free'].items() if n) + ")"
               if any(v.get("free", {}).values()) else "") for k, v in st["aspects"].items()))
    if st["combat"]:
        lines.append(f"BATTLE round {st['combat']['round']}; order: "
                     + ", ".join(display_name(st, n) for n in st["combat"]["order"]))
    enemies = [n for n, e in st["entities"].items() if e["kind"] == "npc"]
    if enemies:
        ranges = []
        for n in enemies:
            bands = {range_between(st, n, p) for p, e in st["entities"].items() if e["kind"] == "pc"}
            ranges.append(f"{n} {'/'.join(sorted(bands, key=BANDS.index)) if bands else st['default_range']}")
        lines.append("Range from the fleet: " + "; ".join(ranges))
    for n, e in st["entities"].items():
        cons = [v for v in e.get("consequences", {}).values() if v]
        stat = (f"; consequences: {'; '.join(cons)}" if cons else "") + \
            (f"; {', '.join(e['statuses'])}" if e["statuses"] else "")
        if e["kind"] == "pc":
            craft = ", ".join(f"{k.lower()} {v}" for k, v in e["craft"].items() if v != "ready")
            lines.append(f"- {display_name(st, n)}: {e['fp']} fate points; {tracks_txt(st, n)}{stat}"
                         + (f"; craft: {craft}" if craft else ""))
        elif e["kind"] == "craft":
            lines.append(f"- {display_name(st, n)} [{e['type'].lower()}, {e['side']}]: {tracks_txt(st, n)}")
        else:
            t = TEMPLATES[e["template"]]
            lines.append(f"- {n} [{e['template']}, {e['side']}]: {tracks_txt(st, n)}{stat}"
                         + (f"; aspects: {'; '.join(t.get('aspects', []))}" if gm else ""))
    return "\n".join(lines)


def template_line(k, v):
    sk = ", ".join(f"{s} {v2:+d}" for s, v2 in sorted(v.get("skills", {}).items(), key=lambda x: -x[1]))
    return (f"- {k} ({v.get('side', 'enemy')}): aspects {v.get('aspects', [])}; skills {sk}; shields "
            f"{v.get('shields', 4)}, hull {v.get('hull', 6)}" + (f". {v['note']}" if v.get("note") else ""))


def gm_system(st):
    pcs = "\n".join(f"- {display_name(st, n)}: " + "; ".join(SHIPS[n]["aspects"])
                    + (f". Stunts: " + "; ".join(f"{k}: {v}" for k, v in SHIPS[n].get("stunts", {}).items())
                       if SHIPS[n].get("stunts") else "") for n in CFG["party"])
    return display_text(GM_RULES + "\n\n# The players' ships (compel their aspects!)\n" + pcs
                        + "\n\n# Scenario overview (GM only)\n" + ADV.overview()
                        + "\n\n# Ship templates for `spawn`\n" + "\n".join(template_line(k, v) for k, v in TEMPLATES.items()))


GM_CHECKLIST = (
    "\n\nBefore you finish, check the captains' latest turns and put the matching commands in your JSON block:\n"
    "1. A captain who named a skill in parentheses, e.g. \"(Weapons)\", gets a roll or attack with that skill.\n"
    "2. \"[Invoke: Aspect]\" goes in that roll's \"invoke\" list; the script spends the fate point only if needed.\n"
    "3. Attacks, launches, advantages, overcome attempts and range changes each get their command, with exact names.\n"
    "4. When an aspect would complicate a ship's life right now, add a `compel`.\n"
    "5. When the scene's purpose is resolved, add `next_scene` instead of inventing a new situation.")


def gm_user(st, instruction):
    scene, pacing = ADV.scene_header(st, "ships")
    check = GM_CHECKLIST if st.get("transcript") else ""
    return display_text(f"{scene}\n\n# Story so far\n{st['summary']}\n\n# Current state\n{status_block(st, gm=True)}\n\n"
                        f"# Recent table talk\n{recent(st, CFG['recent_turns']) or '(nothing yet)'}\n\n"
                        f"# Your turn ({pacing})\n{instruction}{check}")


def sheet_text(name):
    s = SHIPS[name]
    sk = {}
    for k, v in s.get("skills", {}).items():
        sk.setdefault(v, []).append(k)
    skills = "; ".join(f"{ladder(v)}: {', '.join(ks)}" for v, ks in sorted(sk.items(), reverse=True))
    return (f"{s.get('name', name)}" + (f": {s['description']}" if s.get("description") else "")
            + f"\nHigh concept: {s['aspects'][0]}." + (f" Other aspects: {'; '.join(s['aspects'][1:])}." if s['aspects'][1:] else "")
            + f"\nSkills: {skills or 'none yet'} (anything else is Mediocre +0)."
            + ("\nStunts:\n" + "\n".join(f"- {k}: {v}" for k, v in s["stunts"].items()) if s.get("stunts") else "")
            + f"\nRefresh: {s.get('refresh', 3)}. Shields {s.get('shields', 4)}, Hull {s.get('hull', 6)}.")


def persona(name):
    """The captain's voice comes from the ship's aspects; the Command rating is how good the officers are."""
    own = (CFG.get("personas") or {}).get(display_name({}, name)) or (CFG.get("personas") or {}).get(name)
    if own:
        return own
    s = SHIPS[name]
    cmd = s.get("skills", {}).get("Command", 0)
    return (f"You are the captain of {s.get('name', name)}, speaking for the ship and its crew. Let the ship's aspects "
            f"shape your voice and choices: {'; '.join(s['aspects'])}. Your Command is {ladder(cmd)}: you have "
            f"{officers(cmd)}, and you and your officers sound like it.")


def player_system(name):
    others = ", ".join(display_name({}, n) for n in CFG["party"] if n != name)
    return display_text(PLAYER_RULES + f"\n\n# YOU COMMAND {display_name({}, name).upper()}\n{persona(name)}\n\n"
                        + sheet_text(name) + f"\nThe rest of your fleet: {others}.")


def player_user(st, name):
    e = st["entities"][name]
    tactics = ("\n\n# Battle\nOn your turn: attack, launch or rearm craft, create an advantage, overcome an obstacle, "
               "move between range bands (Engines), or concede. Name the skill in parentheses.") if st["combat"] else ""
    return display_text(
        f"# Story so far\n{st['summary']}\n\n# Current situation\n{status_block(st)}\n\nYou have {e['fp']} fate "
        f"points.{tactics}\n\n# Recent table talk\n{recent(st, CFG['recent_turns'])}\n\n# Your turn\nWhat does the "
        f"captain of {display_name(st, name)} say and order now? Answer in character, 2-5 sentences, first person. Be "
        f"proactive and dramatic; lean into your ship's aspects. Name a skill in parentheses only for a risky attempt, "
        f"and add \"[Invoke: Aspect]\" if you'd spend a fate point on one.")


def human_panel(st, name, full=False):
    e = st["entities"][name]
    cons = [v for v in e["consequences"].values() if v]
    lines = [f"\n==================== YOUR TURN: {display_name(st, name).upper()} ====================",
             f"Fate points {e['fp']} | {tracks_txt(st, name)}" + (f" | consequences: {'; '.join(cons)}" if cons else ""),
             "Aspects: " + "; ".join(SHIPS[name]["aspects"])]
    if st["aspects"]:
        lines.append("Scene aspects: " + "; ".join(st["aspects"]))
    if st["combat"]:
        lines.append(f"BATTLE round {st['combat']['round']}. Order: "
                     + ", ".join(display_name(st, n) for n in st["combat"]["order"]))
    if full:
        lines.append(sheet_text(name))
    lines.append("Write in first person as the captain. '(Skill)' for a risky roll, '[Invoke: Aspect]' to offer a "
                 "fate point (you'll also be asked after rolls). /sheet, /status, /quit.")
    return display_text("\n".join(lines))

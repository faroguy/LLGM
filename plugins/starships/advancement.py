"""Milestones (Fate Core, "Advancement & Change"): how a player's own ship changes between and during scenarios.

- Minor (the host can award one during play, e.g. at the end of a session): choose ONE of: swap two skills' ratings,
  or replace a +1 skill with one not on the sheet; change a stunt for another; buy a new stunt if refresh allows (never
  below 1); rename an aspect other than the High Concept (or add one the ship doesn't have yet).
- Significant (the end of each scenario): a minor milestone, plus one skill point: a new skill at +1, or one skill up a
  rank. The skill cap is +3, and no rank may hold more skills than the rank below it.
- Major (the end of a story arc: Dimensional Invaders): a significant milestone, plus +1 refresh (which can buy a new
  stunt at once), a skill above the cap (raising the cap), and the High Concept can be renamed.

Only players' own ships advance (the seats filled from their character library). The example ships and the AI's ships
stay as written. Choices are asked of the ship's player with no time limit.
"""
from llgm import asking
from llgm.common import untimed

from . import creation

LEVELS = ("minor", "significant", "major")
CAP, MAX_OTHER_ASPECTS, MIN_REFRESH = 3, creation.OTHER_ASPECTS, creation.MIN_REFRESH
SKIP = "Nothing this time"


def allowed_skills(ship):
    return [s for s in creation.SKILLS if ship.get("class") == "Carrier" or s not in creation.CARRIER_ONLY]


def column_ok(skills, cap):
    """Fate's skill column: no rank may hold more skills than the rank below it, and nothing above the cap."""
    counts = {r: sum(1 for v in skills.values() if v == r) for r in range(1, cap + 2)}
    return all(v <= cap for v in skills.values()) and all(counts[r] <= counts[r - 1] for r in range(2, cap + 1))


def minor(ask, ship, log):
    skills, stunts, aspects = ship["skills"], ship["stunts"], ship["aspects"]
    options = []
    if len(skills) >= 2:
        options.append("Swap two skills' ratings")
    if any(v == 1 for v in skills.values()) and [s for s in allowed_skills(ship) if s not in skills]:
        options.append("Replace a +1 skill with one not on the sheet")
    if stunts:
        options.append("Change a stunt for another")
    if ship.get("refresh", 3) > MIN_REFRESH:
        options.append(f"Buy a new stunt (refresh {ship.get('refresh', 3)} → {ship.get('refresh', 3) - 1})")
    if len(aspects) - 1 < MAX_OTHER_ASPECTS:
        options.append("Add an aspect")
    if len(aspects) > 1:
        options.append("Rename an aspect (not the High Concept)")
    pick = ask.choose("A minor milestone: choose one change for your ship.", options + [SKIP])
    if pick.startswith("Swap"):
        a = ask.choose("Swap which skill...", [f"{s} +{v}" for s, v in skills.items()]).rsplit(" ", 1)[0]
        b = ask.choose(f"...with which skill? ({a} is +{skills[a]})",
                       [f"{s} +{v}" for s, v in skills.items() if s != a]).rsplit(" ", 1)[0]
        skills[a], skills[b] = skills[b], skills[a]
        log.append(f"swapped {a} and {b}")
    elif pick.startswith("Replace"):
        old = ask.choose("Replace which +1 skill?", [s for s, v in skills.items() if v == 1])
        new = ask.choose("With which skill?", [s for s in allowed_skills(ship) if s not in skills])
        del skills[old]
        skills[new] = 1
        log.append(f"replaced {old} with {new} at +1")
    elif pick.startswith("Change a stunt"):
        old = ask.choose("Change which stunt?", list(stunts))
        name, text = new_stunt(ask)
        del stunts[old]
        stunts[name] = text
        log.append(f"changed the stunt {old} for {name}")
    elif pick.startswith("Buy"):
        name, text = new_stunt(ask)
        stunts[name] = text
        ship["refresh"] = ship.get("refresh", 3) - 1
        log.append(f"bought the stunt {name} (refresh now {ship['refresh']})")
    elif pick == "Add an aspect":
        a = ask.text("The new aspect?", "").strip()
        if a:
            aspects.append(a)
            log.append(f"added the aspect \"{a}\"")
    elif pick.startswith("Rename"):
        old = ask.choose("Rename which aspect?", aspects[1:])
        new = ask.text(f"Its new wording? (now \"{old}\")", "").strip()
        if new:
            aspects[aspects.index(old)] = new
            log.append(f"renamed \"{old}\" to \"{new}\"")


def new_stunt(ask):
    while True:
        name = ask.text("Name the new stunt.", "").strip()
        if name:
            return name, ask.text(f"What does {name} do?", "").strip() or name
        ask.tell("The stunt needs a name.")


def skill_point(ask, ship, log, cap):
    """Spend this milestone's skill point, and any saved from before. A point that can't be spent without breaking the
    skill column is saved for a later milestone."""
    skills = ship["skills"]
    points, ship["skill_points"] = 1 + ship.get("skill_points", 0), 0
    for _ in range(points):
        options = {}
        for s in allowed_skills(ship):
            if column_ok(dict(skills, **{s: skills.get(s, 0) + 1}), cap):
                options[f"{s} +{skills[s]} → +{skills[s] + 1}" if s in skills else f"{s}: new at +1"] = s
        if not options:
            ask.tell("There's no way to spend a skill point that keeps the skill column, so it's saved for later.")
            ship["skill_points"] += 1
            log.append("saved a skill point")
            continue
        pick = options[ask.choose("A skill point: buy a new skill at +1, or raise one a rank.", list(options))]
        skills[pick] = skills.get(pick, 0) + 1
        log.append(f"{pick} is now +{skills[pick]}")


def advance(seat, ship, level, human):
    """One milestone for one ship. Returns a line for the table (or "" if nothing changed)."""
    if level not in LEVELS or not human:
        return ""
    log = []
    ask = asking.Asker(seat, True, [], creation.glossary())
    with untimed():
        ask.tell(f"**{ship['name']}** reaches a **{level} milestone**.")
        minor(ask, ship, log)
        if level in ("significant", "major"):
            cap = CAP + (1 if level == "major" else 0) + ship.get("cap_raised", 0)
            skill_point(ask, ship, log, cap)
            if level == "major" and max(ship["skills"].values(), default=0) > CAP + ship.get("cap_raised", 0):
                ship["cap_raised"] = ship.get("cap_raised", 0) + 1
        if level == "major":
            ship["refresh"] = ship.get("refresh", 3) + 1
            log.append(f"refresh +1 (now {ship['refresh']})")
            if ask.yes("You gain a point of refresh. Spend it on a new stunt now?"):
                name, text = new_stunt(ask)
                ship["stunts"][name] = text
                ship["refresh"] -= 1
                log.append(f"bought the stunt {name} (refresh now {ship['refresh']})")
            if ask.yes(f"Rename your High Concept? (now \"{ship['aspects'][0]}\")"):
                while True:
                    hc = ask.text(f"The new High Concept (it must still name the class, {ship.get('class', '')}).", "").strip()
                    if hc and ship.get("class", "").lower() in hc.lower():
                        log.append(f"High Concept now \"{hc}\"")
                        ship["aspects"][0] = hc
                        break
                    ask.tell(f"The High Concept must include \"{ship.get('class', '')}\".")
        ask.tell("Saved to your ship:\n\n" + creation.summary(ship))
    return f"{ship['name']} ({level} milestone): " + ("; ".join(log) if log else "no changes") + "."

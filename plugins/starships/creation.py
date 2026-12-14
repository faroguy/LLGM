"""Making a ship (Ship Creation): mostly a normal Fate character, except the High Concept must name one of the ship
classes. A medium-power game, so the best starting skill is +3: one skill at +3, two at +2 and three at +1.
Then aspects (the ship's history and traditions), and a stunt: something that sets this ship apart.

People are asked each step with no time limit. The AI takes one of the four example ships instead of inventing one.
The result is a sheet in the same form as characters.json.
"""
import copy
import datetime
import json
import os

from llgm import asking
from llgm.common import RNG, load, untimed

HERE = os.path.dirname(os.path.abspath(__file__))
CLASSES = {
    "Frigate": "Small and agile. Usually favouring high agility to scout and patrol, the frigate is the first into a "
               "system to find the enemy and then report back to the main force.",
    "Destroyer": "A fast and manoeuvrable ship designed to escort the larger ships of the fleet and defend them against "
                 "a variety of threats. Usually heavily armed and ready to eliminate any opposition.",
    "Cruiser": "The customisable ship. Cruisers are often the medium-sized ships in a fleet and take on very "
               "specialised roles: not always weapons, but perhaps a sensor platform, a tractor-beam specialist, or "
               "a boarding ship.",
    "Battleship": "Obsolete in a modern ocean navy, but alive and well in space. All about guns, and lots of them; "
                  "occasionally the platform for a specialised weapon too big for a cruiser.",
    "Carrier": "Carries smaller ships: most often fighters and bombers, perhaps one more than the other, but sometimes "
               "landing ships to invade a planet or even a few frigates.",
}
SKILLS = {
    "Command": "Morale and coordination: give other ships bonuses by coordinating them, overcome morale problems.",
    "Maneuver": "Avoid obstacles or other ships; create formation aspects the fleet can use.",
    "Fighters": "Fighters do damage to ships and other craft, defend against fighters and bombers, screen another ship.",
    "Bombers": "Bombers do damage to capital ships, drop mines to protect the ship, drop special munitions on obstacles.",
    "Point Defense": "Destroy attacking fighters and bombers, clear debris, and at Broadside range hit a capital ship.",
    "Weapons": "Attack an enemy ship at any range, or destroy large obstacles without much precision.",
    "Engines": "Move between range bands, escape a conflict, use warp in exciting ways.",
    "Crew": "Board an enemy ship, defend against boarding, solve problems inside the ship.",
    "Systems": "Use non-weapon systems to damage, protect, remove obstacles or help another ship.",
    "Engineering": "Fix broken systems, overcharge a system, stop ongoing damage (fire, hull breach).",
    "Sensors": "Scan anomalies, point out weaknesses, jam enemy scanners and cut through their jamming.",
}
OTHER_ASPECTS = 2  # the example ships have one or two besides their High Concept
STUNTS = 2         # the example ships have one or two


def glossary():
    entries = dict(CLASSES) | SKILLS
    kinds = {k: "ship class" for k in CLASSES} | {k: "skill" for k in SKILLS}
    return asking.Glossary(entries, lambda n: kinds.get(n, ""), noun="class or skill")


def pregenerated():
    return {k: v for k, v in load(os.path.join(HERE, "characters.json")).items() if not k.startswith("_")}


def ai_ship(taken=()):
    """The AI captains one of the example ships rather than making up a ship of its own."""
    free = [s for n, s in pregenerated().items() if n not in taken]
    return copy.deepcopy(RNG.choice(free or list(pregenerated().values())))


def make(seat, human, taken=()):
    if not human:
        ship = ai_ship(taken)
        ship["made"] = datetime.date.today().isoformat()
        return ship
    log = []
    ask = asking.Asker(seat, True, log, glossary())
    with untimed():
        ask.tell("Let's build your ship. It's mostly a normal Fate character, except your ship is the character: "
                 "its High Concept names its class, its skills are what the ship and crew are good at, and its Command "
                 "rating shows how good its captain and officers are.")
        while True:
            name = ask.text("What is your ship called? (e.g. H.M.S. Stalwart)", "").strip()
            if name and name not in taken:
                break
            ask.tell("That name is taken." if name else "Your ship needs a name.")
        cls = ask.choose("Which class is it?", [f"{k}: {v}" for k, v in CLASSES.items()]).split(":")[0]
        while True:
            hc = ask.text(f"Its High Concept: a short description that names its class (e.g. \"Rugged {cls}\").", "").strip()
            if cls.lower() in hc.lower():
                break
            ask.tell(f"The High Concept must include its class, \"{cls}\".")
        aspects = [hc]
        for i in range(OTHER_ASPECTS):
            a = ask.text(f"Another aspect{' (optional)' if i else ''}: its history, a tradition, a quirk "
                         f"(e.g. \"Lots of Duct Tape\"). Leave it blank to skip.", "").strip()
            if not a:
                break
            aspects.append(a)
        skills, left = {}, list(SKILLS)
        for rating, count in ((3, 1), (2, 2), (1, 3)):
            for n in range(count):
                pick = ask.choose(f"Choose a skill at +{rating}" + (f" ({n + 1} of {count})" if count > 1 else "") + ".",
                                  [f"{s}: {SKILLS[s]}" for s in left]).split(":")[0]
                skills[pick] = rating
                left.remove(pick)
        stunts = {}
        ask.tell("Stunts are something extra cool that only your ship can do. Talk with your GM about what makes "
                 "sense for its class and role. Examples: Adamantine Plating (\"When you would take 1 damage after "
                 "your shields are down, that damage is nullified\"); Parade Rest (\"When using Command for peaceful "
                 "purposes, gain a +2 to the roll\").")
        while len(stunts) < STUNTS:
            sname = ask.text("Name a stunt." if not stunts else "Name another stunt (optional: leave it blank to skip).",
                             "").strip()
            if not sname:
                if stunts:
                    break
                ask.tell("Your ship needs at least one stunt.")
                continue
            stunts[sname] = ask.text(f"What does {sname} do?", "").strip() or sname
        ship = {"name": name, "class": cls, "aspects": aspects, "skills": skills, "stunts": stunts, "refresh": 3,
                "shields": 4, "hull": 6, "made": datetime.date.today().isoformat()}
        ask.tell("Your ship is ready:\n\n" + summary(ship))
    return ship


def summary(ship):
    sk = {}
    for k, v in ship.get("skills", {}).items():
        sk.setdefault(v, []).append(k)
    skills = "; ".join(f"+{v} {', '.join(ks)}" for v, ks in sorted(sk.items(), reverse=True))
    stunts = "; ".join(f"{k}: {v}" for k, v in ship.get("stunts", {}).items())
    return (f"**{ship['name']}** ({ship.get('class', '')}): {'; '.join(ship['aspects'])}\nSkills: {skills}"
            + (f"\nStunts: {stunts}" if stunts else "")
            + f"\nRefresh {ship.get('refresh', 3)}, Shields {ship.get('shields', 4)}, Hull {ship.get('hull', 6)}")


if __name__ == "__main__":
    print(json.dumps(make("Ship 1", False), indent=1))

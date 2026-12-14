"""The bundled example game, Starships in FATE: damage tracks, range bands, craft, hazards, scenes and ship creation."""
import os
import shutil
import tempfile

os.environ.pop("LLGM_PLUGIN_PATH", None)

from llgm import common, plugins, table  # noqa: E402

table.CFG["plugin_paths"] = []  # the bundled plugins/ folder, whatever the home config says
ok = True


def check(label, cond, detail=None):
    global ok
    ok &= bool(cond)
    print(("[ok]   " if cond else "[FAIL] ") + label + ("" if cond or detail is None else f"\n       {detail}"))


FLEET = ["H.M.S. Stalwart", "I.S.S. Unity", "U.S.S. Valorous", "I.S.S. Submission"]
eng = table.load_system("starships", "rogue-asteroid", {"party": list(FLEET), "human": None, "humans": []})
DICE = []


def fixed_dice():
    return DICE.pop(0) if DICE else [0, 0, 0, 0]


eng.four_df = fixed_dice


def run(st, *cmds, dice=()):
    DICE[:] = [list(d) for d in dice]
    return eng.run_commands(st, list(cmds))


def ent(st, n):
    return st["entities"][n]


# ---------------------------------------------------------------- the game is found and set up
check("the example game is installed under plugins/", "starships" in plugins.names()
      and plugins.title("starships") == "Starships in FATE")
check("it makes ships for players", plugins.creation("starships") == {"noun": "ship", "seat": "Ship"})
names = [a for a, _ in table.list_adventures("starships")]
check("all three scenarios are there", {"rogue-asteroid", "twisted-space", "dimensional-invaders"} <= set(names))
for adv in names:
    e2 = table.load_system("starships", adv, {"party": list(FLEET), "human": None, "humans": []})
    st2 = e2.new_state()
    check(f"{adv}: four scenes after the overview, and the GM prompt builds",
          len(e2.ADV.scenes) == 4 and "CURRENT SCENE" in e2.gm_user(st2, "go") and "Ship templates" in e2.gm_system(st2))
eng = table.load_system("starships", "rogue-asteroid", {"party": list(FLEET), "human": None, "humans": []})
eng.four_df = fixed_dice
check("the default scenario is Rogue Asteroid", plugins.defaults("starships")["adventure"] == "rogue-asteroid")
check("the default party is the four example ships", plugins.defaults("starships")["party"] == FLEET)

st = eng.new_state()
s = ent(st, "H.M.S. Stalwart")
check("ships start undamaged with Refresh 3 fate points", s["shields"] == 0 and s["hull"] == 0 and s["fp"] == 3)

# ---------------------------------------------------------------- damage
out = []
eng.take_hit(st, "H.M.S. Stalwart", 3, out)
check("a hit of 3 fills 3 shield boxes", s["shields"] == 3 and s["hull"] == 0)
eng.take_hit(st, "H.M.S. Stalwart", 3, out)
check("then the rest of the shields, then the hull", s["shields"] == 4 and s["hull"] == 2)
eng.take_hit(st, "H.M.S. Stalwart", 6, out)
check("consequences soak only what the boxes can't take", s["hull"] == 6 and s["consequences"]["mild"]
      and not s["consequences"]["moderate"], out[-1])
eng.take_hit(st, "H.M.S. Stalwart", 5, out)
check("a bigger overflow takes the smallest consequence that covers it", s["consequences"]["severe"]
      and not s["consequences"]["moderate"])
eng.take_hit(st, "H.M.S. Stalwart", 7, out)
check("a hit that can't be soaked leaves the ship adrift", "Adrift" in s["statuses"] and not eng.can_act(st, "H.M.S. Stalwart"))

st = eng.new_state()
u = ent(st, "I.S.S. Unity")
u["shields"] = 4
out = []
eng.take_hit(st, "I.S.S. Unity", 1, out)
check("Adamantine Plating: 1 damage with the shields down is nullified", u["hull"] == 0 and "Adamantine" in out[-1])
eng.take_hit(st, "I.S.S. Unity", 2, out)
check("...but not 2", u["hull"] == 2)

v = ent(st, "U.S.S. Valorous")
st["combat"] = {"round": 1, "order": list(FLEET)}
v["shields"], v["shield_hit"] = 2, False
u["shields"], u["shield_hit"] = 2, True
eng.round_upkeep(st)
check("shields not hit last round recover a box; shields that were hit don't", v["shields"] == 1 and u["shields"] == 2)
eng.round_upkeep(st)
check("...and recover the round after", u["shields"] == 1)
st["combat"] = None

st = eng.new_state()
out = run(st, {"op": "system", "target": "I.S.S. Submission", "system": "Shield Generator", "status": "offline"})
eng.take_hit(st, "I.S.S. Submission", 2, out)
check("with the shield generator offline, hits go straight to the hull", ent(st, "I.S.S. Submission")["hull"] == 2
      and ent(st, "I.S.S. Submission")["shields"] == 0)
run(st, {"op": "repair", "who": "I.S.S. Submission", "track": "hull", "boxes": 5})
check("repairs recover boxes, never more than are marked", ent(st, "I.S.S. Submission")["hull"] == 0)

# consequences step down (the Stalwart's Shake it Off)
st = eng.new_state()
s = ent(st, "H.M.S. Stalwart")
s["consequences"]["moderate"] = "Hull Breach (moderate)"
run(st, {"op": "downgrade", "who": "H.M.S. Stalwart", "slot": "moderate"})
check("a moderate consequence steps down to mild", s["consequences"]["mild"] == "Hull Breach (mild)"
      and not s["consequences"]["moderate"])
run(st, {"op": "downgrade", "who": "Stalwart"})
check("a mild consequence stepped down goes away completely", not any(s["consequences"].values()))

# ---------------------------------------------------------------- range bands and attacks
st = eng.new_state()
out = run(st, {"op": "spawn", "template": "R.N.S. Pummeler", "names": ["R.N.S. Pummeler 1", "R.N.S. Pummeler 2"]},
          {"op": "spawn", "template": "R.N.S. Instigator", "names": ["R.N.S. Instigator"]})
check("the Royal Nautilus Navy baseline spawns", {"R.N.S. Pummeler 1", "R.N.S. Pummeler 2", "R.N.S. Instigator"}
      <= set(st["entities"]) and ent(st, "R.N.S. Pummeler 1")["side"] == "enemy")
out = run(st, {"op": "attack", "who": "H.M.S. Stalwart", "target": "R.N.S. Pummeler 1", "skill": "Weapons"})
check("at Far, ships are out of range for all weapons", "out of range" in out[0] and ent(st, "R.N.S. Pummeler 1")["shields"] == 0)
run(st, {"op": "range", "band": "Long"})
out = run(st, {"op": "attack", "who": "H.M.S. Stalwart", "target": "R.N.S. Pummeler 1", "skill": "Weapons"},
          dice=[[1, 1, 1, 1], [0, 0, 0, 0]])
# Stalwart Weapons 2 + 4 - 1 (Long) = 5 vs Pummeler Maneuver 2 + 0 = 2: 3 shifts
check("Weapons at Long range are hindered, and Maneuver defends", "hindered: Long range" in out[0]
      and "Maneuver" in out[0] and ent(st, "R.N.S. Pummeler 1")["shields"] == 3, out)
run(st, {"op": "range", "who": "H.M.S. Stalwart", "target": "R.N.S. Pummeler 1", "band": "Broadside"})
check("one ship's range to one enemy can change on its own",
      eng.range_between(st, "H.M.S. Stalwart", "R.N.S. Pummeler 1") == "Broadside"
      and eng.range_between(st, "H.M.S. Stalwart", "R.N.S. Pummeler 2") == "Long")
out = run(st, {"op": "attack", "who": "H.M.S. Stalwart", "target": "R.N.S. Pummeler 1", "skill": "Weapons"})
check("Weapons at Broadside are eased", "eased: Broadside" in out[0])
out = run(st, {"op": "attack", "who": "I.S.S. Unity", "target": "R.N.S. Pummeler 2", "skill": "Point Defense"})
check("Point Defense reaches a capital ship only at Broadside", "only at Broadside" in out[0])
run(st, {"op": "range", "who": "I.S.S. Unity", "target": "R.N.S. Pummeler 2", "band": "Broadside"})
before = ent(st, "R.N.S. Pummeler 2")["shields"]
out = run(st, {"op": "attack", "who": "I.S.S. Unity", "target": "R.N.S. Pummeler 2", "skill": "Point Defense"},
          dice=[[1, 1, 1, 1], [-1, -1, 0, 0]])
# Unity PD 1 + 4 = 5 vs Maneuver 2 - 2 = 0: 5 shifts, halved to 2
check("Point Defense against a capital ship deals half its shifts", ent(st, "R.N.S. Pummeler 2")["shields"] - before == 2, out)
out = run(st, {"op": "attack", "who": "H.M.S. Stalwart", "target": "R.N.S. Pummeler 1", "skill": "Weapons",
               "system": "engines"})
check("aiming at a system hinders the attack", "hindered: aiming at the engines" in out[0], out)

# ---------------------------------------------------------------- craft
st = eng.new_state()
run(st, {"op": "spawn", "template": "Frigate Shark", "names": ["Frigate Shark 1"], "band": "Long"})
check("Sharks have 2 shield boxes", eng.max_track(st, "Frigate Shark 1", "shields") == 2)
out = run(st, {"op": "attack", "who": "I.S.S. Unity", "target": "Frigate Shark 1", "skill": "Fighters"})
check("fighters must be launched before they attack", "Launch them first" in out[0])
st["combat"] = {"round": 1, "order": list(FLEET)}
out = run(st, {"op": "launch", "who": "I.S.S. Unity", "craft": "Fighters", "target": "Frigate Shark 1"})
check("craft launched at Long take 2 rounds to arrive", ent(st, "I.S.S. Unity Fighters")["eta"] == 2, out)
out = run(st, {"op": "attack", "who": "I.S.S. Unity", "target": "Frigate Shark 1", "skill": "Fighters"})
check("...and can't attack before then", "still 2 round" in out[0])
eng.round_upkeep(st); eng.round_upkeep(st)
out = run(st, {"op": "attack", "who": "I.S.S. Unity", "target": "Frigate Shark 1", "skill": "Fighters"})
check("once they arrive the carrier attacks with its Fighters skill", out[0].startswith("I.S.S. Unity rolls Fighters"), out)
out = run(st, {"op": "launch", "who": "Frigate Shark 1", "craft": "Fighters"})
check("only carriers have fighters", "Frigate Shark 1 Fighters" not in st["entities"] and "only carriers" in out[0], out)
out = run(st, {"op": "launch", "who": "U.S.S. Valorous", "craft": "Mines"})
check("...and bombers, so only carriers drop mines", "U.S.S. Valorous Mines" not in st["entities"], out)
run(st, {"op": "spawn", "template": "Carrier Shark", "names": ["Carrier Shark 1"], "band": "Broadside"})
out = run(st, {"op": "launch", "who": "Carrier Shark 1", "craft": "Bombers", "target": "U.S.S. Valorous"})
check("craft launched at Broadside are in the fight at once", ent(st, "Carrier Shark 1 Bombers")["eta"] == 0, out)
out = run(st, {"op": "attack", "who": "U.S.S. Valorous", "target": "Carrier Shark 1 Bombers", "skill": "Point Defense"},
          dice=[[1, 1, 0, 0], [0, 0, 0, 0]])
check("Point Defense against craft is eased, and the carrier's skill defends", "eased: Point Defense against craft" in out[0]
      and "Carrier Shark 1 rolls Bombers" in out[0], out)
check("one attack isn't enough to stop a flight", ent(st, "Carrier Shark 1 Bombers")["hits"] == 1)
out = run(st, {"op": "attack", "who": "U.S.S. Valorous", "target": "Carrier Shark 1 Bombers", "skill": "Point Defense"},
          dice=[[1, 1, 0, 0], [0, 0, 0, 0]])
check("after 2 attacks the craft are ineffective and go home",
      "Carrier Shark 1 Bombers" not in st["entities"] and ent(st, "Carrier Shark 1")["craft"]["Bombers"] == "needs repair", out)
out = run(st, {"op": "launch", "who": "Carrier Shark 1", "craft": "Bombers"})
check("they can't launch again until repaired", "repairing and rearming" in out[0])
out = run(st, {"op": "rearm", "who": "Carrier Shark 1", "craft": "Bombers"})
check("the carrier spends an action to repair and rearm them", ent(st, "Carrier Shark 1")["craft"]["Bombers"] == "ready", out)

out = run(st, {"op": "attack", "who": "Frigate Shark 1", "target": "I.S.S. Unity", "skill": "Weapons", "defense": "Bombers"})
check("defending with Bombers needs mines out", "no mines out" in out[0])
run(st, {"op": "launch", "who": "I.S.S. Unity", "craft": "Mines"})
out = run(st, {"op": "attack", "who": "Frigate Shark 1", "target": "I.S.S. Unity", "skill": "Weapons", "defense": "Bombers"})
check("with mines out, the ship defends with Bombers", "I.S.S. Unity rolls Bombers" in out[0], out)
out = run(st, {"op": "attack", "who": "Frigate Shark 1", "target": "I.S.S. Unity Mines", "skill": "Point Defense"},
          dice=[[1, 1, 1, 1], [0, 0, 0, 0]] * 2)
run(st, {"op": "attack", "who": "Frigate Shark 1", "target": "I.S.S. Unity Mines", "skill": "Point Defense"},
    dice=[[1, 1, 1, 1], [0, 0, 0, 0]])
check("mines are swept away after 2 attacks", "I.S.S. Unity Mines" not in st["entities"])
run(st, {"op": "end_conflict"})
check("after the battle, craft are home and ready, and shields are back up",
      not any(e["kind"] == "craft" for e in st["entities"].values())
      and ent(st, "I.S.S. Unity")["craft"]["Fighters"] == "ready" and ent(st, "I.S.S. Unity")["shields"] == 0)

# ---------------------------------------------------------------- hazards
st = eng.new_state()
run(st, {"op": "hazard", "name": "Tumbling Asteroid Belt", "kind": "navigational"})
out = run(st, {"op": "roll", "who": "H.M.S. Stalwart", "action": "overcome", "skill": "Maneuver", "difficulty": 2})
check("a navigational hazard makes Maneuver rolls 2 harder", "navigational hazard" in out[0] and "-2" in out[0], out)
run(st, {"op": "damage", "targets": ["all"], "shifts": 1})
check("destructive hazards can damage every ship", all(e["shields"] == 1 for e in st["entities"].values()))

# ---------------------------------------------------------------- scenes
st = eng.new_state()
st["scene_cycles"] = 5
run(st, {"op": "spawn", "template": "R.N.S. Pummeler", "names": ["R.N.S. Pummeler 1"]})
out = run(st, {"op": "next_scene"})
check("a new scene sends the enemies away", "R.N.S. Pummeler 1" not in st["entities"] and st["scene"] == 1, out)
st["scene"], st["scene_cycles"] = 2, 30
out = run(st, {"op": "next_scene"})
check("Hold the Line won't end while the asteroid is still coming... until it runs very long", st["scene"] == 3, out)
st["scene"], st["scene_cycles"] = 2, 3
out = run(st, {"op": "next_scene"})
check("...and is refused early on", st["scene"] == 2 and "refused" in out[0])
run(st, {"op": "milestone", "id": "asteroid_stopped"})
out = run(st, {"op": "next_scene"})
check("stopping the asteroid opens the aftermath", st["scene"] == 3)

di = table.load_system("starships", "dimensional-invaders", {"party": list(FLEET), "human": None, "humans": []})
di.four_df = fixed_dice
st = di.new_state()
st["scene_cycles"] = 5
di.run_commands(st, [{"op": "spawn", "template": "Research Station", "names": ["Tycho Station"]}])
di.run_commands(st, [{"op": "next_scene"}])
check("neutral stations stay from scene to scene", "Tycho Station" in st["entities"] and st["scene"] == 1)
st["scene"], st["scene_cycles"] = 2, 5
di.run_commands(st, [{"op": "spawn", "template": "Carrier Shark", "names": ["Carrier Shark 1"]}, {"op": "start_conflict"},
                     {"op": "milestone", "id": "plan_found"}, {"op": "next_scene"}])
check("The Swarm's battle carries on into Close the Rift", st["scene"] == 3 and "Carrier Shark 1" in st["entities"]
      and st["combat"])

# ---------------------------------------------------------------- prompts and voices
st = eng.new_state()
ps = eng.player_system("U.S.S. Valorous")
check("a captain's voice comes from the ship's aspects", "Intimidatingly Shiny" in ps and "Form over Function" in ps)
check("Command shows the quality of the officers", "very good officers" in ps
      and "ordinary officers" in eng.player_system("H.M.S. Stalwart"))
check("the status block and the human panel build", "Stalwart" in eng.status_block(st)
      and "YOUR TURN" in eng.human_panel(st, "I.S.S. Unity", full=True))

# ---------------------------------------------------------------- making ships
from llgm import library  # noqa: E402


class ScriptedIO(common.ConsoleIO):
    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def notice(self, text, seat=None):
        self.seen.append(text)

    def post(self, kind, who, text, seat=None):
        self.seen.append(text)

    def ask_text(self, question, seat=None, default=""):
        self.seen.append(question)
        return self.answers.pop(0)

    def ask_choice(self, question, options, seat=None):
        self.seen.append(question)
        want = self.answers.pop(0)
        return next((o for o in options if o.split(":")[0] == want), None) or next(o for o in options if o.startswith(want))

    def ask_yes_no(self, question, seat=None, default=False):
        return True


old_io = common.IO
io = ScriptedIO(["", "Last Light", "Destroyer", "Old Warhorse", "Rugged Destroyer", "Paint Older Than the Crew", "",
                 "Weapons", "Maneuver", "Point Defense", "Engines", "Crew", "Sensors",
                 "", "Broadside Specialist", "+2 to Weapons attacks at Broadside range.",
                 "Ram Plating", "+2 to Engines attacks when ramming.", ""])
common.set_io(io)
try:
    ship = library.make("starships", "Ship 1", True, taken={"H.M.S. Stalwart"})
finally:
    common.set_io(old_io)
check("a person names their ship and picks its class", ship["name"] == "Last Light" and ship["class"] == "Destroyer")
check("the High Concept must name the class", ship["aspects"][0] == "Rugged Destroyer"
      and any("must include its class" in t for t in io.seen))
check("one skill at +3, two at +2, three at +1", sorted(ship["skills"].values()) == [1, 1, 1, 2, 2, 3]
      and ship["skills"]["Weapons"] == 3)
check("at least one stunt; the first is free and a second costs 1 refresh",
      list(ship["stunts"]) == ["Broadside Specialist", "Ram Plating"]
      and any("at least one stunt" in t for t in io.seen) and (ship["refresh"], ship["shields"], ship["hull"]) == (2, 4, 6))
check("aspects beyond the High Concept can wait for later sessions", ship["aspects"] == ["Rugged Destroyer", "Paint Older Than the Crew"])
check("a destroyer isn't offered Fighters or Bombers", any("aren't offered" in t for t in io.seen))
check("the summary shows the ship", "Last Light" in library.summary("starships", ship))
ai = library.make("starships", "Ship 2", False, taken=set(FLEET[:3]))
check("the AI captains an example ship not already in the party", ai["name"] == "I.S.S. Submission")

tmp = tempfile.mkdtemp()
try:
    e3 = table.load_system("starships", "rogue-asteroid",
                           {"party": ["H.M.S. Stalwart", "Ship 1"], "human": None, "humans": [], "roster_dir": tmp,
                            "chosen": {"Ship 1": {"owner": "123", "name": "Last Light"}}, "owners": {"Ship 1": "123"}})
    from llgm import roster  # noqa: E402
    roster.save(tmp, "starships", "123", ship)
    st = e3.new_state()
    lines = e3.pre_mission(st)
    check("a player's own ship takes its seat", e3.display_name(st, "Ship 1") == "Last Light"
          and e3.SHIPS["Ship 1"]["name"] == "Last Light", lines)
    check("and its name replaces the seat in what people read", e3.display_text("Ship 1 fires") == "Last Light fires")
    check("its captain is found by the ship's name", e3.find(st, "Last Light") == "Ship 1")
    e3.restore(st)
    check("a resumed game knows the ship", e3.display_name(st, "Ship 1") == "Last Light")
    check("ships go home with their sheets", e3.carry_forward(st)["Ship 1"]["name"] == "Last Light")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---------------------------------------------------------------- milestones
from starships import advancement  # noqa: E402  (the plug-in folder is on sys.path once loaded)

check("the skill column: no rank holds more skills than the rank below",
      advancement.column_ok({"A": 3, "B": 2, "C": 2, "D": 1, "E": 1, "F": 1, "G": 1}, 3)
      and not advancement.column_ok({"A": 3, "B": 2, "C": 2, "D": 2, "E": 1, "F": 1}, 3)
      and not advancement.column_ok({"A": 4, "B": 2, "C": 1}, 3))

tmp = tempfile.mkdtemp()
try:
    e4 = table.load_system("starships", "rogue-asteroid",
                           {"party": ["H.M.S. Stalwart", "Ship 1"], "human": None, "humans": ["Ship 1"], "roster_dir": tmp,
                            "chosen": {"Ship 1": {"owner": "123", "name": "Last Light"}}, "owners": {"Ship 1": "123"}})
    roster.save(tmp, "starships", "123", ship)
    st = e4.new_state()
    e4.pre_mission(st)
    io = ScriptedIO(["Add an aspect", "Scrapper's Luck"])
    common.set_io(io)
    try:
        out = e4.run_commands(st, [{"op": "award_milestone", "level": "minor"}])
    finally:
        common.set_io(old_io)
    built = st["built"]["Ship 1"]
    check("a minor milestone during play: one change, e.g. an aspect left blank at creation",
          built["aspects"][-1] == "Scrapper's Luck" and "minor milestone" in out[0], out)
    io = ScriptedIO(["Nothing this time", "Systems"])
    common.set_io(io)
    try:
        st["ended"] = "the asteroid diverted"
        back = e4.carry_forward(st)
    finally:
        common.set_io(old_io)
    check("the end of a scenario is a significant milestone: a skill point too", back["Ship 1"]["skills"].get("Systems") == 1
          and "significant milestone" in st["advancement"][0], st.get("advancement"))
    check("a raise that breaks the skill column isn't offered", not any("Weapons +3" in t for t in io.seen)
          and not any("Engines +1 →" in t for t in io.seen))
    check("it happens once per game", e4.carry_forward(st)["Ship 1"]["skills"]["Systems"] == 1)
    check("the example ships aren't changed", e4.SHIPS["H.M.S. Stalwart"]["skills"] == eng.SHIPS["H.M.S. Stalwart"]["skills"])

    sheet = dict(back["Ship 1"], stunts=dict(back["Ship 1"]["stunts"]), skills=dict(back["Ship 1"]["skills"]),
                 aspects=list(back["Ship 1"]["aspects"]))
    io = ScriptedIO(["Nothing this time", "Command", "Point Blank", "+1 to Weapons at Broadside.", "Veteran Destroyer"])
    common.set_io(io)
    try:
        line = advancement.advance("Ship 1", sheet, "major", True)
    finally:
        common.set_io(old_io)
    check("a major milestone: +1 refresh spent on a new stunt at once, and a new High Concept",
          sheet["refresh"] == 2 and "Point Blank" in sheet["stunts"] and sheet["aspects"][0] == "Veteran Destroyer", line)
    check("the AI's ships don't advance", advancement.advance("Ship 2", dict(ai), "major", False) == "")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\nALL PASS" if ok else "\nSOME CHECKS FAILED")

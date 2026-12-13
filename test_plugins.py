"""The plug-in loader: games found in configured folders, in order, imported either way, with their own declarations."""
import json
import os
import shutil
import sys
import tempfile

from llgm import config, library, plugins, roster, table

ok = True


def check(label, cond):
    global ok
    ok &= bool(cond)
    print(("[ok]   " if cond else "[FAIL] ") + label)


ENGINE = '''NAME = "{title}"
TAGS = ["test"]
CREATION = {{"noun": "pilot", "seat": "Pilot"}}
'''
CREATION = '''from . import engine
def make(seat, human, taken=()):
    return {"name": "Ace " + seat, "game": engine.NAME}
def summary(sheet):
    return sheet["name"]
'''


def make_game(base, name, title):
    os.makedirs(os.path.join(base, name, "adventures", "first-flight"), exist_ok=True)
    with open(os.path.join(base, name, "engine.py"), "w", encoding="utf-8") as f:
        f.write(ENGINE.format(title=title))
    with open(os.path.join(base, name, "__init__.py"), "w", encoding="utf-8") as f:
        f.write("")
    with open(os.path.join(base, name, "creation.py"), "w", encoding="utf-8") as f:
        f.write(CREATION)
    with open(os.path.join(base, name, "adventures", "first-flight", "adventure.json"), "w", encoding="utf-8") as f:
        json.dump({"title": "First Flight"}, f)


TMP = tempfile.mkdtemp()
real_env = os.environ.pop("LLGM_PLUGIN_PATH", None)
real_paths = table.CFG.pop("plugin_paths", None)
try:
    # --- the default
    check("with nothing configured, games come from plugins/ beside the package",
          plugins.search_paths(env={}) == [plugins.DEFAULT_PATH]
          and plugins.DEFAULT_PATH == os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins"))

    # --- a folder that is a package: games keep the package's name
    pkg = os.path.join(TMP, "llgm_test_pkg")
    make_game(pkg, "orbit", "Orbit")
    with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as f:
        f.write("")
    table.CFG["plugin_paths"] = [pkg]
    check("games in a package folder are imported under the package",
          plugins.module("orbit").__name__ == "llgm_test_pkg.orbit.engine")
    check("each game's folder is known", plugins.folder("orbit") == os.path.join(pkg, "orbit"))

    # --- an outside folder that isn't a package: games are top-level packages
    one, two = os.path.join(TMP, "one"), os.path.join(TMP, "two")
    make_game(one, "llgm_test_skyward", "Skyward")
    make_game(two, "llgm_test_skyward", "Skyward (second copy)")
    make_game(two, "llgm_test_deep", "The Deep")
    table.CFG["plugin_paths"] = [one, two]
    check("config plugin_paths are searched in order", plugins.search_paths(env={}) == [one, two])
    check("games in every folder are found", {"llgm_test_skyward", "llgm_test_deep"} <= set(plugins.names())
          and "orbit" not in plugins.names())
    check("the first folder holding a name wins", plugins.folder("llgm_test_skyward") == os.path.join(one, "llgm_test_skyward"))
    eng = plugins.module("llgm_test_skyward")
    check("an outside game is imported by its own name", eng.__name__ == "llgm_test_skyward.engine" and eng.NAME == "Skyward")
    check("its relative imports work", library.make("llgm_test_skyward", "Pilot 1", False)["game"] == "Skyward")
    check("its creation declaration is read", library.supported("llgm_test_skyward")
          and library.noun("llgm_test_skyward") == "pilot" and library.is_placeholder("llgm_test_skyward", "Pilot 2"))
    check("players see a game's full name, its NAME", plugins.title("llgm_test_deep") == "The Deep"
          and plugins.titles(["llgm_test_skyward", "llgm_test_deep"]) == "Skyward, The Deep")
    check("...in the character library too, unless CREATION names another",
          library.game_name("llgm_test_skyward") == "Skyward")
    check("an unknown game shows its folder name", plugins.title("nowhere") == "nowhere")
    check("its adventures are listed", table.list_adventures("llgm_test_deep") == [("first-flight", "First Flight")])
    try:
        plugins.folder("nowhere")
        check("an unknown game is a clear error", False)
    except plugins.UnknownGame as e:
        check("an unknown game is a clear error", "nowhere" in str(e) and one in str(e))
    check("...and lists no adventures", table.list_adventures("nowhere") == [])

    # --- the environment variable comes before the config
    env = {"LLGM_PLUGIN_PATH": os.pathsep.join([two, ""])}
    check("LLGM_PLUGIN_PATH is searched before plugin_paths", plugins.search_paths(env=env) == [two, one])
    home = os.path.join(TMP, "home")
    os.makedirs(home)
    with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"plugin_paths": ["games", os.path.join(TMP, "one")]}, f)
    check("relative plugin_paths are taken from the config's folder when it loads",
          config.load(home)["plugin_paths"] == [os.path.join(home, "games"), os.path.join(TMP, "one")])

    # --- a game's legacy roster moves into the library once (its CREATION names the old file)
    old = os.path.join(TMP, "old")
    make_game(old, "llgm_test_old", "Old Wings")
    with open(os.path.join(old, "llgm_test_old", "engine.py"), "a", encoding="utf-8") as f:
        f.write('CREATION["legacy_roster"] = "old-pilots.json"\n')
    table.CFG["plugin_paths"] = [one, two, old]
    R = os.path.join(TMP, "roster")
    os.makedirs(R)
    for name, who in (("old-pilots.json", "Blaze"), ("skyward-pilots.json", "X")):
        with open(os.path.join(R, name), "w", encoding="utf-8") as f:
            json.dump({"console": {who: {"name": who}}}, f)
    check("a declared legacy roster moves into the library", "Blaze" in roster.load(R, "llgm_test_old").get("console", {})
          and os.path.exists(os.path.join(R, "old-pilots.json.moved")) and os.path.exists(roster.path(R, "llgm_test_old")))
    check("other games have none", roster.load(R, "llgm_test_skyward") == {}
          and os.path.exists(os.path.join(R, "skyward-pilots.json")))
    check("an unknown game's roster is just empty", roster.load(R, "nowhere") == {})
finally:
    table.CFG.pop("plugin_paths", None)
    if real_paths is not None:
        table.CFG["plugin_paths"] = real_paths
    if real_env is not None:
        os.environ["LLGM_PLUGIN_PATH"] = real_env
    for p in (TMP, os.path.join(TMP, "one"), os.path.join(TMP, "two"), os.path.join(TMP, "old")):
        if p in sys.path:
            sys.path.remove(p)

shutil.rmtree(TMP, ignore_errors=True)
print("\nALL PASS" if ok else "\nSOME CHECKS FAILED")
sys.exit(0 if ok else 1)

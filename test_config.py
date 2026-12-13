"""Settings and the home folder: defaults under config.json, game defaults under their section, LLGM_HOME."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

from llgm import bot_core, config, plugins, table

ok = True


def check(label, cond):
    global ok
    ok &= bool(cond)
    print(("[ok]   " if cond else "[FAIL] ") + label)


TMP = tempfile.mkdtemp()
try:
    # --- the home folder
    check("without LLGM_HOME the home is the folder above the package", config.home(env={}) == config.PACKAGE_PARENT)
    check("LLGM_HOME sets it", config.home(env={"LLGM_HOME": TMP}) == os.path.abspath(TMP))

    # --- settings: defaults, then config.json
    check("with no config.json every default is there", config.load(TMP) == config.DEFAULTS
          and config.load(TMP) is not config.DEFAULTS)
    with open(os.path.join(TMP, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"gm": {"model": "other"}, "summary_every": 9, "systems": {"x": {"party": ["A"]}}}, f)
    cfg = config.load(TMP)
    check("config.json overrides single keys inside a section", cfg["gm"]["model"] == "other"
          and cfg["gm"]["num_ctx"] == config.DEFAULTS["gm"]["num_ctx"] and cfg["summary_every"] == 9)
    check("...and loading never changes the defaults", config.DEFAULTS["gm"]["model"] != "other")
    merged = config.merge({"a": {"b": 1, "c": [1]}, "d": 1}, {"a": {"c": [2]}, "e": 2})
    check("merge: dictionaries key by key, lists replaced", merged == {"a": {"b": 1, "c": [2]}, "d": 1, "e": 2})
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.example.json"), encoding="utf-8") as f:
        example = json.load(f)
    check("config.example.json names only real settings",
          not [k for k in example if not k.startswith("_") and k not in config.DEFAULTS])
    check("...and its Discord keys are real ones",
          not [k for k in example["discord"] if not k.startswith("_") and k not in bot_core.Settings.__dataclass_fields__])

    # --- a game's defaults.json sits under its config section
    games = os.path.join(TMP, "games")
    os.makedirs(os.path.join(games, "llgm_test_cfg"))
    with open(os.path.join(games, "llgm_test_cfg", "engine.py"), "w", encoding="utf-8") as f:
        f.write('NAME = "Config Test"\nTAGS = []\n')
    with open(os.path.join(games, "llgm_test_cfg", "defaults.json"), "w", encoding="utf-8") as f:
        json.dump({"party": ["One", "Two"], "adventure": "start", "personas": {"One": "brave"}}, f)
    real = table.CFG.get("plugin_paths"), dict(table.CFG["systems"])
    table.CFG["plugin_paths"] = [games]
    try:
        check("a game's defaults.json is its settings", table.game_settings("llgm_test_cfg")["party"] == ["One", "Two"])
        table.CFG["systems"]["llgm_test_cfg"] = {"adventure": "other", "personas": {"Two": "wary"}}
        s = table.game_settings("llgm_test_cfg")
        check("...with config.json's section laid over it", s["adventure"] == "other" and s["party"] == ["One", "Two"]
              and s["personas"] == {"One": "brave", "Two": "wary"})
        check("the bot's default party comes from there too", bot_core.default_party("llgm_test_cfg") == ["One", "Two"])
        real_system, table.CFG["system"] = table.CFG.get("system"), None
        check("with no system set, the first installed game is the default", table.default_system() == "llgm_test_cfg")
        table.CFG["system"] = real_system
    finally:
        table.CFG["plugin_paths"] = real[0] if real[0] is not None else []
        table.CFG["systems"].clear()
        table.CFG["systems"].update(real[1])
        if games in sys.path:
            sys.path.remove(games)

    # --- the bot starts its workers as python -m llgm.worker, from anywhere
    env = bot_core.worker_env()
    check("a worker gets the bot's home folder", env["LLGM_HOME"] == table.ROOT
          and env["PYTHONPATH"].split(os.pathsep)[0] == config.PACKAGE_PARENT)
    p = subprocess.run([sys.executable, "-c", "import llgm.worker, llgm.table as t; print(t.ROOT)"], cwd=TMP, env=env,
                       capture_output=True, text=True, timeout=120)
    check("...and finds the llgm package and that home from another folder",
          p.returncode == 0 and p.stdout.strip() == table.ROOT)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("\nALL PASS" if ok else "\nSOME CHECKS FAILED")
sys.exit(0 if ok else 1)

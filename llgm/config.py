"""Where LLGM keeps its files, and its settings.

The home folder holds config.json, saves/ and sessions/ (transcripts, unless a game sets transcript_dir). It is the
LLGM_HOME environment variable if set, else the folder above the llgm package.

Settings are DEFAULTS, overlaid by <home>/config.json (which may be missing). Each game's own section is
`systems.<name>` in config.json, overlaid on the game's defaults.json if it has one (see llgm.plugins.defaults).
config.example.json lists every key.
"""
import copy
import json
import os

PACKAGE_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULTS = {
    "system": None,                     # the game played when none is chosen; None: the first installed game
    "plugin_paths": [],                 # folders holding games (see llgm.plugins)
    "ollama_url": "http://localhost:11434",
    "gm": {"model": "gemma4:26b", "temperature": 0.8, "think": False, "num_ctx": 16384},
    "players": {"model": "gemma4:26b", "temperature": 0.9, "think": False, "num_ctx": 16384},
    "recent_turns": 14,                 # turns of the transcript each model sees in full
    "summary_every": 5,                 # cycles between story-so-far summaries
    "scene_min_rounds": 3,
    "max_gm_followups": 3,
    "discord": {},                      # see llgm.bot_core.Settings
    "systems": {},                      # {game name: that game's own settings}
}


def home(env=None):
    env = os.environ if env is None else env
    path = env.get("LLGM_HOME", "").strip()
    return os.path.abspath(os.path.expanduser(os.path.expandvars(path))) if path else PACKAGE_PARENT


def merge(base, over):
    """`over` laid on `base`: dictionaries merge key by key, anything else replaces."""
    out = copy.deepcopy(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load(folder):
    """DEFAULTS overlaid by <folder>/config.json, if there is one. Relative plugin_paths become absolute, taken
    from that folder."""
    path = os.path.join(folder, "config.json")
    own = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            own = json.load(f)
    cfg = merge(DEFAULTS, own)
    cfg["plugin_paths"] = [os.path.normpath(os.path.join(folder, os.path.expanduser(os.path.expandvars(p))))
                           for p in cfg.get("plugin_paths") or []]
    return cfg

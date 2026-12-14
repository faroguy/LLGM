"""Finding and importing game plug-ins.

A game is a folder `<name>/` holding an `engine.py` (the contract is in llgm/__init__.py). Games are looked for in
these folders, in order; the first folder holding a name wins:

  1. LLGM_PLUGIN_PATH, an environment variable: folders separated by os.pathsep (";" on Windows, ":" elsewhere)
  2. "plugin_paths" in config.json: a list of folders, relative ones taken from the config's folder
  3. if neither names a folder: `plugins/` beside the llgm package (the bundled example game, starships, lives there)

How a game is imported depends on its folder. If the folder is itself a Python package (it has an `__init__.py`,
say `mygames/`), games are imported as `<folder>.<name>`, so `mygames.space.engine`; otherwise games are top-level
packages, `space.engine`, with the folder put on sys.path. Inside a game, relative imports (`from . import data`)
work either way; for the engine's helpers, import `llgm.common` and `llgm.asking`.
"""
import importlib
import json
import os
import sys

PACKAGE_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATH = os.path.join(PACKAGE_PARENT, "plugins")


class UnknownGame(LookupError):
    """No folder in the plug-in search path holds a game by this name."""


def search_paths(env=None):
    """The folders searched for games, in order."""
    from llgm import table  # here, not at the top: table imports this module
    env = os.environ if env is None else env
    found = [p for p in env.get("LLGM_PLUGIN_PATH", "").split(os.pathsep) if p.strip()]
    found += [os.path.join(table.ROOT, os.path.expanduser(os.path.expandvars(p)))
              for p in table.CFG.get("plugin_paths") or []]
    paths = []
    for p in found or [DEFAULT_PATH]:
        p = os.path.normpath(os.path.abspath(p))
        if p not in paths:
            paths.append(p)
    return paths


def _games():
    """{name: (game folder, import prefix, folder that must be on sys.path)} for every game in the search path."""
    games = {}
    for base in search_paths():
        if not os.path.isdir(base):
            continue
        if os.path.exists(os.path.join(base, "__init__.py")):
            prefix, parent = os.path.basename(base) + ".", os.path.dirname(base)
        else:
            prefix, parent = "", base
        for name in sorted(os.listdir(base)):
            if name not in games and os.path.exists(os.path.join(base, name, "engine.py")):
                games[name] = (os.path.join(base, name), prefix, parent)
    return games


def _entry(name):
    games = _games()
    if name not in games:
        raise UnknownGame(f"No game called {name!r}. Looked in: {', '.join(search_paths())}")
    return games[name]


def names():
    """Every installed game's folder name, sorted."""
    return sorted(_games())


def exists(name):
    return name in _games()


def folder(name):
    """The game's own folder (characters.json, adventures/, rules/ ...)."""
    return _entry(name)[0]


def module(name, part="engine"):
    """Import one of a game's modules: module("starships") is its engine, module("starships", "creation") its creation rules."""
    _path, prefix, parent = _entry(name)
    if parent not in sys.path:
        sys.path.append(parent)
    return importlib.import_module(f"{prefix}{name}.{part}")


def title(name):
    """The game's full name as players see it: its engine's NAME (the folder name if it has none)."""
    try:
        return getattr(module(name), "NAME", None) or name
    except UnknownGame:
        return name


def titles(names):
    """A readable list of games by their full names."""
    return ", ".join(title(n) for n in names)


def defaults(name):
    """The game's own default settings, from defaults.json in its folder ({} if none). config.json's
    systems.<name> section is laid over these."""
    path = os.path.join(folder(name), "defaults.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def creation(name):
    """The game's CREATION declaration (see llgm/library.py), or None if it doesn't make characters."""
    try:
        return getattr(module(name), "CREATION", None)
    except UnknownGame:
        return None

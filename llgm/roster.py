"""Saved characters, one file per game: <roster_dir>/characters/<system>.json = {owner: {character name: sheet}}.

An owner is a Discord user id, "console" for the keyboard, or "ai:<seat>" for the AI's own seats. Only a character's
owner may bring it into a game. The files are plain JSON in the home folder, so the host can read, edit or delete them.
A game's older roster file (its CREATION "legacy_roster") moves in here the first time it's read.
"""
import contextlib
import json
import os
import time

from llgm import config, filelock

DEFAULT_DIR = os.path.join(config.home(), "saves")


def path(roster_dir, system):
    return os.path.join(roster_dir or DEFAULT_DIR, "characters", f"{system}.json")


def _legacy_file(system):
    from llgm import plugins  # here, not at the top: plug-ins import this module
    return (plugins.creation(system) or {}).get("legacy_roster")


def load(roster_dir, system):
    p = path(roster_dir, system)
    legacy = None if os.path.exists(p) else _legacy_file(system)
    old = legacy and os.path.join(roster_dir or DEFAULT_DIR, legacy)
    if old and os.path.exists(old):
        with open(old, encoding="utf-8") as f:
            data = json.load(f)
        write(roster_dir, system, data)
        os.replace(old, old + ".moved")
        return data
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write(roster_dir, system, data):
    p = path(roster_dir, system)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


@contextlib.contextmanager
def locked(roster_dir, system):
    """The bot and game workers all write these files: one at a time, or a change could be lost."""
    p = path(roster_dir, system) + ".lock"
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a+b") as f:
        for _ in range(400):  # up to 20 seconds, then carry on rather than hang
            if filelock.try_lock(f):
                break
            time.sleep(0.05)
        try:
            yield
        finally:
            filelock.unlock(f)


def save(roster_dir, system, owner, sheet):
    with locked(roster_dir, system):
        data = load(roster_dir, system)
        data.setdefault(str(owner), {})[sheet["name"]] = sheet
        write(roster_dir, system, data)


def of(roster_dir, system, owner):
    """One owner's characters for one game: {name: sheet}."""
    return load(roster_dir, system).get(str(owner), {})


def remove(roster_dir, system, owner, name):
    with locked(roster_dir, system):
        data = load(roster_dir, system)
        if data.get(str(owner), {}).pop(name, None) is None:
            return False
        write(roster_dir, system, data)
        return True

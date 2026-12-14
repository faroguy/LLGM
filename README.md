# LLGM: Large Language Game Master

Play tabletop role-playing games with a language model as the game master and AI players around the table, with
room for you (and friends, over Discord) to take seats of your own.

The model tells the story; the script owns the rules. The GM narrates and asks for things by issuing small JSON
commands (roll this, damage that, move to the next scene), and the game's own Python code resolves them, keeps the
character sheets, and saves after every step. Players declare their actions in prose. Because the mechanics are
code, dice are real dice, a hit point lost stays lost, and a game can be stopped and resumed at any turn.

Each game system is a **plug-in**: a folder with an `engine.py`. The engine comes with an example game, Starships in FATE; the games
you write (or adapt from books you own) live in your own folders, outside this repository.

## What you need

- Python 3.12 or newer, on Windows, macOS or Linux
- [Ollama](https://ollama.com) running a model for the GM and players. The default is `gemma4:26b` with a 16K
  context; any chat model that follows instructions well enough will do. A Claude model can run the GM instead
  (see `config.example.json`).
- For the Discord bot: a Discord application with a bot token

```
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip install -r requirements.txt
```

## Playing at the terminal

```
python table.py                      # menus: choose a game and an adventure
python table.py --system starships   # a particular game
python table.py --auto 10            # 10 rounds unattended, then pause
python table.py --until-end          # all-AI: play to the end of the adventure
python table.py --resume             # carry on from the last save
```

Saves go to `saves/` and transcripts (Markdown) to `sessions/`, in the home folder (below).

## Settings and where things live

Copy `config.example.json` to `config.json` and change what you need; every key is optional. The **home folder**
holds `config.json`, `saves/` and `sessions/`. It's the folder this README is in, unless the `LLGM_HOME`
environment variable names another.

Games are looked for in, in order: the folders in `LLGM_PLUGIN_PATH` (separated by `;` on Windows, `:`
elsewhere), then `plugin_paths` in `config.json`, else `plugins/` here. Keeping your own games and saves outside
the repository is one line in a config file:

```json
{"plugin_paths": ["/home/me/rpg/games"]}
```

or set `LLGM_HOME` to a folder of your own holding `config.json`, `saves/` and your games.

## Writing a game

A game is a folder `<name>/` with an `engine.py`. The full contract is in [`llgm/__init__.py`](llgm/__init__.py);
in short, the engine provides:

- `NAME`, `TAGS`, `setup(cfg)`, `log_title()`
- `new_state()`: the game state, a JSON-friendly dict that is saved after every step
- `gm_system(st)`, `gm_user(st, instruction)`, `player_system(name)`, `player_user(st, name)`: the prompts
- `run_commands(st, commands)`: resolve the GM's JSON commands and return what happened, as lines of text
- `status_block(st)`, `turn_order(st)`, `can_act(st, name)`, `cycle_instruction(st)` and a few optional hooks

Optional files in the game's folder: `defaults.json` (its settings, under `systems.<name>` in `config.json`),
`characters.json`, and `adventures/<name>/` with an `adventure.json` and the scene notes the GM reads. A game that
lets players make characters outside play declares `CREATION` (see `llgm/library.py`).

Inside a game, import the shared helpers from `llgm.common` (dice, asking players, notices) and `llgm.asking`,
and your own modules relatively (`from . import data`). `plugins/starships/` is a complete example, with character creation.

## The Discord bot

Play by post: each game is a thread, players claim seats, and AI seats fill the rest. Make characters in DMs with
`/character new` (for games that support it).

```
python bot.py --set-token            # once: saved in the system keyring, never in a file
python bot.py
```

Set `discord.game_parent_channel_id` in `config.json`. Where there's no keyring (a headless server), set the
`DISCORD_BOT_TOKEN` environment variable instead. To keep the bot running on Linux, a systemd user service:

```ini
# ~/.config/systemd/user/llgm-bot.service
[Unit]
Description=LLGM Discord bot
After=network-online.target

[Service]
WorkingDirectory=/home/me/llgm
Environment=LLGM_HOME=/home/me/rpg
ExecStart=/home/me/llgm/.venv/bin/python bot.py
Restart=on-failure

[Install]
WantedBy=default.target
```

then `systemctl --user enable --now llgm-bot`. On Windows, Task Scheduler can run the same command at log-on.

## Tests

```
python run_tests.py
```

runs every `test_*.py`; they need no model and no network.

## Licence

MIT; see [LICENSE](LICENSE). Game plug-ins are their authors' own: if you adapt a published game for your own
table, keep that plug-in to yourself unless its licence says otherwise.

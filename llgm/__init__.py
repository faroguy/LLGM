"""LLGM (Large Language Game Master): an AI tabletop table.

One GM and several player agents run on a language model; the script owns all mechanics.
Game systems are plug-ins. Each is a package `<name>/` whose `engine.py` provides:

  NAME, TAGS                       display name and transcript tags
  setup(cfg)                       called once with the merged config (core keys + the system's section)
  log_title()                      adventure title, used for the transcript file name
  new_state() / add_member(st, n)  fresh game state / a party member added to a resumed save
  run_commands(st, cmds) -> [str]  resolve the GM's JSON commands; the script owns all mechanics
  gm_system(st), gm_user(st, instruction)
  player_system(name), player_user(st, name)
  status_block(st, gm=False)       party/NPC status text
  human_panel(st, name, full=False)  what the human player sees on their turn
  turn_order(st) -> [names]        party members in acting order this cycle
  can_act(st, name)                False if the member skips their turn (unconscious, dead...)
  cycle_instruction(st) -> str     the GM's standing instruction for this cycle (advances combat rounds)
  round_upkeep(st) -> [str]        optional: start-of-round effects (e.g. drawing a random room), shown as a TABLE entry
  round_end(st) -> [str]           optional: end-of-round effects after the GM resolves the actions (e.g. burning)
  pre_mission(st) -> [str]         optional: runs once before a new game's first cycle (e.g. drawing the mission's complications)
  QUIET_OPS                        optional: ops that need no follow-up narration when a batch holds only them
  wants_followup(st) -> bool       optional: False skips the follow-up narration pass after a batch of commands
  player_said(st, name, text)      optional: filter a player's turn before it's shown (records secrets, tags)

Shared helpers for plug-ins live in `llgm.common` (dice, asking, notices) and `llgm.asking`.
Modules: table (the game loop), worker (one game for the Discord bot), bot_core / bot (Discord),
library / roster (character creation and saved characters).
"""

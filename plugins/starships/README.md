# Starships in FATE

The example game that comes with LLGM: a setting-agnostic Fate hack where **each player's character is a capital
ship**. The ship's skills, aspects and stunts are the ship, its captain and its crew; the GM plays every other ship,
station and NPC. Ranges, manoeuvres and systems are abstracted into skills and stunts, and damage into tracks and
consequences.

```
python table.py --system starships                          # the default scenario, Rogue Asteroid
python table.py --system starships --adventure twisted-space
```

## The scenarios

Three linked scenarios, each playable on its own. **Rogue Asteroid is a fine starting point.**

1. **Rogue Asteroid** (`rogue-asteroid`): an asteroid takes a hard turn toward an inhabited planet. The fleet must
   divert or destroy it, and hold off the Royal Nautilus Navy, who don't want their experiment disrupted.
2. **Twisted Space** (`twisted-space`): rescue a science ship from a patch of non-Euclidean space, and don't scan
   the ship. Science and engineering, then questions from the Admiralty.
3. **Dimensional Invaders** (`dimensional-invaders`): a research station's experiment opens a rift in space, and
   ships from another dimension come through. Protect the station until the scientists can close the rift, then
   close it.

## Ships

- **The fleet:** four ready-made ships, one each of four classes: H.M.S. Stalwart (frigate), I.S.S. Unity
  (carrier), U.S.S. Valorous (battleship) and I.S.S. Submission (cruiser), in `characters.json`. Players can take one
  of these, or bring a ship of their own: on Discord, `/character new` and pick Starships in FATE; at the terminal,
  put `"Ship 1"` in the party.
- **Making a ship:** a High Concept that names its class (Frigate, Destroyer, Cruiser, Battleship or Carrier), usually
  2 or 3 more aspects (they can be added over the first few sessions), one skill at +3, two at +2 and three at +1, and
  Refresh 3. The first stunt is free; each extra stunt lowers the refresh by 1. Only carriers have Fighters and
  Bombers.
- **Milestones** (Fate Core's advancement): players' own ships get a significant milestone at the end of each
  scenario and a major one at the end of Dimensional Invaders, which closes the arc. Each player makes their ship's
  choices privately, and the changes are saved to the ship. The host can award a minor milestone during play, e.g. at
  the end of a session, with a director's note (`/note Award a minor milestone`). The example ships and the AI's
  ships stay as written.
- **The enemies** (`enemies.json`): the Royal Nautilus Navy's Instigator and Pummeler, and five Sharks from another
  dimension.

## The rules in brief

The full digests the models read are in `rules/`.

- **Skills:** Command, Maneuver, Fighters, Bombers, Point Defense, Weapons, Engines, Crew, Systems, Engineering,
  Sensors. The uses listed for each are examples; the GM rules on others. **Command** is also the quality of the
  captain and officers: high is excellent, 0 is ordinary.
- **Damage:** Shields 4 and Hull 6. A hit of N shifts fills N boxes, Shields first. Shields not hit in a round recover a
  box at the start of the next. Consequences (mild 2, moderate 4, severe 6) soak only what the boxes can't take. A ship
  that can't soak a hit is adrift: out of the fight, but recoverable.
- **Range bands:** Far (out of weapons range; detecting is hindered by 2, stealth eased by 2), Long (Weapons hindered;
  craft take 2 rounds), Close (craft take 1 round), Broadside (Weapons eased; point defense can hit a capital ship for
  half its shifts, minimum 1; craft in range at once). Moving between bands uses Engines, usually with no roll.
- **Fighters, bombers and mines** belong to carriers only, and are pieces of their own. They become ineffective after 2 attacks (Point Defense
  against them is eased), then return to their carrier, which can spend an action repairing and rearming them.
  Bombers can drop mines to protect their ship.
- **Hazards:** obscuring (Sensors 2 harder), navigational (Maneuver 2 harder) and destructive (stripped shields, or
  damage every round).
- **Hindered / eased:** the difficulty is 1 higher / lower.

## Credits

Starships in FATE, its ships and its scenarios are by Faroguy, released with LLGM under the MIT licence.

This work is based on Fate Core System and Fate Accelerated Edition (found at http://www.faterpg.com/), products of
Evil Hat Productions, LLC, developed, authored, and edited by Leonard Balsera, Brian Engard, Jeremy Keller, Ryan
Macklin, Mike Olson, Clark Valentine, Amanda Valentine, Fred Hicks, and Rob Donoghue, and licensed for our use under
the Creative Commons Attribution 3.0 Unported license (http://creativecommons.org/licenses/by/3.0/).

Fate™ is a trademark of Evil Hat Productions, LLC.

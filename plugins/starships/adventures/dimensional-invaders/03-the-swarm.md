## Scene 3: The Swarm
**Purpose:** protect the research station until the scientists work out how to close the rift.

**The siege:** `start_conflict`. More Sharks come through the rift as time passes, **ships of various classes**, building up:
- Start with one or two (Frigate or Destroyer Sharks), then add more every round or two.
- Bring in a **Cruiser Shark** (Systems tricks) and a **Battle Shark** (heavy Weapons, Point Defense against craft) as it goes on.
- **Eventually a Carrier Shark** comes through and launches fighters and bombers. Record `carrier_arrived` when it does. That's the high point of the pressure.
- Pace the arrivals to the fleet: enough to strain them, not so many that they have no chance. Sharks that are adrift drift back toward the rift or simply stop.

**The station:** it can't move, and the Sharks go for it. It has Shields 4 and Hull 6, no skills to defend with, and it must not fall. Protecting it means screening it (Fighters, Maneuver formations), shooting down what attacks it, and repairing it.

**The scientists:** they're working on how to close the rift. A fleet ship can help (Sensors data, Systems, Engineering, or Command to keep the scientists calm and working). Advantages created to help them speed things along.
- After enough rounds, or once the fleet has helped them enough, **the scientists have a plan**: record `plan_found`. Make the plan fit what the fleet has learned about the rift and the technology, and make it something the fleet must carry out themselves, near the rift, under fire.

**Scene ends** when the plan is found and the fleet moves to carry it out (next_scene; the battle carries on into the next scene).

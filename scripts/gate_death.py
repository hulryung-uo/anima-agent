#!/usr/bin/env python3
"""PHASE3-IMPL §8.1 — force a death and watch `recover_death` run.

    python scripts/gate_death.py

**What has never happened.** Across all 96 runs in this repository, `reflex_fired`
totals `{"stuck": 54, "survive": 16}`. `RecoverDeathReflex` — the longest and most
consequential piece of body code we own, the one whose docstring cites anima2 dying
eight times in its underwear — has never fired anywhere, including on the mock. It
exists because `SurviveReflex` running before the armour skills is how anima2 lost
eight warriors, and that ordering has been asserted only by unit tests.

**The predicate**, and it is a conjunction because each half can be true without the
other being interesting:

* the world's half — the character was dead and is not dead any more;
* the body's half — `reflex_totals["recover_death"]["fired"] >= 1`.

The second is what refuses the false pass. ServUO can stand a ghost up on its own (a
healer NPC, an admin, a shard rule); a gate that only watched `player.dead` go down
would report a green light for a path that never executed, and that is the one failure
mode a gate has.

**What is NOT claimed.** That a death happens on its own. Nobody died in five live days
and this gate does not change that — the fixture is what it is, and changing it would be
redefining B1 (PHASE2-IMPL §0 refused that for the same reason). §8.1's own sentence:
half the debt.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.gates.forced import Forcer  # noqa: E402
from anima_agent.gates.harness import (  # noqa: E402
    common_args,
    gate_gm,
    report,
    run_gate_day,
)


def dressed(snap) -> bool:
    """Wait until the character is wearing something before killing it.

    A warrior killed at tick 20 has nothing on and nothing in its corpse, so the half of
    `DeathRecoveryActivity` that this project actually cares about — take the gear back
    and PUT IT ON, §1.2(c) — would have nothing to do and would report success for a
    walk to a healer. B1's five days all had the plate on by about tick 150.
    """
    obs = snap.obs
    if obs is None or obs.player.dead:
        return False
    serial = int(obs.player.serial)
    # "Worn" is `container == the player` AND a layer that is not the backpack: an
    # `ItemView` carries both (`contract.py:88-96`, "0 if not equipped; 0x15 ==
    # backpack"), and the pack itself is worn from the moment the character logs in, so
    # counting it would make this true at tick 1 and the gate would kill a naked man.
    worn = [i for i in (obs.items or ())
            if i.container == serial and i.layer not in (0, 0x15)]
    return len(worn) >= 2


def make_forcer(loop, keeper, meta) -> Forcer:
    gm = gate_gm(keeper, meta)
    serial = gm.player_serial

    def force() -> bool:
        return gm.command_on("[Kill", serial)

    def fired(snap) -> bool:
        obs = snap.obs
        return bool(obs is not None and not obs.player.dead and obs.player.hits > 0)

    return Forcer(loop, at_tick=ARGS.at_tick, force=force, fired=fired,
                  ready=dressed, name="recover_death")


def main(argv=None) -> int:
    global ARGS
    parser = common_args(argparse.ArgumentParser(description=__doc__))
    ARGS = parser.parse_args(argv)
    result = run_gate_day(name="death", reflex_name="recover_death",
                          make_forcer=make_forcer, args=ARGS)
    return report(result)


ARGS = None

if __name__ == "__main__":
    raise SystemExit(main())

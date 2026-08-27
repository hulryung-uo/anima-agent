#!/usr/bin/env python3
"""PHASE3-IMPL §8.1 — force poison and watch `cure` run.

    python scripts/gate_cure.py

**Why `cure` is its own reflex, and why that has never been demonstrated.** anima2 put
poison and wounds inside one `Survive` skill routed through one `_usable_bandage`, so a
cure that failed set a 30-tick cooldown that ALSO blocked ordinary wound bandaging
(`survival.py:335-341`). Splitting them is one of the few places this project claims to
have improved on anima2 by design rather than by measurement — and `CureReflex` has
fired zero times in 96 runs, so "by design" is all it has been.

**How the state is forced.** `[Set Poison 1` on the character. ServUO's `Poison` is
`[Parsable]` with a static `Parse` that takes a level or a name (`Server/Poison.cs:62`),
and `Mobile.Poison` is a `CommandProperty(AccessLevel.GameMaster)`
(`Server/Mobile.cs:9449`). Lesser (level 1) rather than Deadly, deliberately: the gate
is measuring whether the cure path runs, and a poison that kills the character before
the bandage lands would measure `recover_death` instead — which is the gate next door.

**The predicate**, a conjunction for `gate_death`'s reason:

* the world's half — the character was poisoned and is not poisoned any more;
* the body's half — `reflex_totals["cure"]["fired"] >= 1`.

Lesser poison expires on its own. Without the second half, this gate would pass on a
timer, and it would pass on a timer *every single time*.

**A refusal that is not a failure.** `CureReflex.check` declines when there is no
bandage in the pack, when a cursor is already open, or during its own cooldown. Those
are correct behaviours and they are indistinguishable from "the path is dead" unless the
gate waits for a body that can actually cure — which is why `ready` requires bandages.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.body.reflexes import bandage_in_pack  # noqa: E402
from anima_agent.gates.forced import Forcer  # noqa: E402
from anima_agent.gates.harness import (  # noqa: E402
    common_args,
    gate_gm,
    report,
    run_gate_day,
)


def curable(snap) -> bool:
    """Alive, not already poisoned, holding a bandage, and no cursor open.

    Every clause is one of `CureReflex.check`'s own early returns. Forcing poison into a
    body that would decline for a reason the reflex is right about produces a red gate
    and a wrong finding.
    """
    obs = snap.obs
    if obs is None or obs.player.dead or obs.player.poisoned:
        return False
    if obs.pending_target is not None:
        return False
    return bandage_in_pack(obs) is not None


def make_forcer(loop, keeper, meta) -> Forcer:
    gm = gate_gm(keeper, meta)
    serial = gm.player_serial
    seen = {"poisoned": False}

    def force() -> bool:
        # Level 1 == Lesser (`Server/Poison.cs::GetPoison(int)`). The int form is used
        # rather than the name because `Parse` tries `int.TryParse` FIRST, so it is the
        # spelling that cannot be ambiguous with a shard's renamed poison list.
        return gm.command_on("[Set Poison 1", serial)

    def fired(snap) -> bool:
        obs = snap.obs
        if obs is None:
            return False
        if obs.player.poisoned:
            # The gate has to SEE the poison land before it can call its disappearance a
            # cure. Without this latch, a `[Set Poison` that silently failed would make
            # the predicate true on the very first poll, for the trivial reason that an
            # unpoisoned character is not poisoned.
            seen["poisoned"] = True
            return False
        return seen["poisoned"]

    return Forcer(loop, at_tick=ARGS.at_tick, force=force, fired=fired,
                  ready=curable, name="cure")


def main(argv=None) -> int:
    global ARGS
    parser = common_args(argparse.ArgumentParser(description=__doc__))
    ARGS = parser.parse_args(argv)
    result = run_gate_day(name="cure", reflex_name="cure",
                          make_forcer=make_forcer, args=ARGS)
    return report(result)


ARGS = None

if __name__ == "__main__":
    raise SystemExit(main())

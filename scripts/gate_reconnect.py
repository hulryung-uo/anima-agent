#!/usr/bin/env python3
"""PHASE3-IMPL §8.1 — kill the BRIDGE, not us, and watch `reconnect` run.

    python scripts/gate_reconnect.py

**This is the gate B4 could not be.** B4 sent `SIGKILL` to our own process, which is a
real and valuable thing to measure — the day came back, `restart_check` passed 8/8 five
times, the goal survived byte for byte — but it can say nothing at all about
`ReconnectReflex`, because a reflex needs a process to run in and B4 destroyed the
process. The bridge is the other half of the pair: kill it alone and everything that
would run stays alive to run.

**What the reflex claims, and what it does not.** It does not reconnect. `ResilientIpcBody`
does that itself (`anima2/ipc_body.py:790`, where `restart_count` goes up). What the
reflex does is *invalidate the sensing the reconnect made false* — an open cursor, an
opened bank box, a corpse we were mid-loot of — and hand the body back after two clean
observations. anima2 hid the whole problem inside the body, and the PoC's verdict
checklist classified a bridge restart as `fixture/transport` and threw the run away
(`docs/RUNS.md:50-68`). A day is 1200 ticks and has to be lived through one.

**The predicate**, three clauses because this reflex has three distinct jobs:

* the bridge came back — `sensed.restart_count` is greater than it was;
* the body is connected again;
* `reflex_totals["reconnect"]["fired"] >= 1`.

The first without the third is `ResilientIpcBody` doing its job and the reflex sleeping
through it, which is precisely the state this project has been in for two phases without
knowing.

**No GM.** This gate is the one that does not touch the character, so it needs no
`GuardedGm.for_gate` and writes no `phase: "gate"` GM row. What it needs is the bridge's
pid, and `staging/warrior.py:450` already writes it to `pids.json`.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.gates.forced import Forcer  # noqa: E402
from anima_agent.gates.harness import (  # noqa: E402
    common_args,
    report,
    run_gate_day,
)
from anima_agent.staging.warrior import pids_path  # noqa: E402


def settled(snap) -> bool:
    """Connected, observing, and not already inside a reflex.

    Killing the bridge while `survive` holds the body would make the gate a test of what
    happens when two reflexes want the body at once — a real question, and not this one.
    """
    obs = snap.obs
    if obs is None or obs.player.dead:
        return False
    holding = snap.reflexes[0] if snap.reflexes else None
    return holding is None


def _bridge_pid(loop, run_dir: Path) -> int:
    """The bridge's pid, taken off the LIVE body — never off `pids.json` (D26).

    The first version of this function read the file, on the reasoning that
    `ResilientIpcBody` may have respawned since arm time and a cached pid would name a
    dead process. That reasoning was right and the fix was wrong: **the file is the
    cache.** `write_pids` is called by staging (`staging/warrior.py:450`) and by nothing
    on the restart path, so after any respawn `pids.json` still names the pid staging
    saw. The gate proved it on its first live attempt — it read 95719, the process had
    been dead since the spontaneous restart at tick 151, and `os.kill` raised
    `ProcessLookupError` into a gate that then reported, accurately, that it had failed
    to force anything.

    `ResilientIpcBody.current_pid` is a property that reads `self._inner._proc.pid`, so
    it is the pid of the bridge that exists NOW by construction. `_pid_of` in
    `staging/warrior.py` already tries it first, for the same reason.

    The GM check stays: the two bridges are two processes and killing the wrong one
    would take the prey watcher and the second verdict with it while this script
    reported a clean bridge kill.
    """
    body = getattr(getattr(loop, "sensed", None), "body", None)
    pid = 0
    for getter in (lambda o: o.current_pid, lambda o: o._inner._proc.pid,  # noqa: SLF001
                   lambda o: o._proc.pid):                                 # noqa: SLF001
        try:
            pid = int(getter(body) or 0)
        except Exception:  # noqa: BLE001 - each shape is tried, none is required
            continue
        if pid:
            break
    if not pid:
        raise RuntimeError(f"no live bridge pid on {type(body).__name__}")
    gm_pid = 0
    try:
        gm_pid = int(json.loads(pids_path(run_dir).read_text(encoding="utf-8"))
                     .get("gm_pid") or 0)
    except Exception:  # noqa: BLE001 - the GM check is a guard, not a requirement
        gm_pid = 0
    if pid and pid == gm_pid:
        raise RuntimeError("the live bridge pid is the GM's; refusing to kill")
    return pid


def make_forcer(loop, keeper, meta) -> Forcer:
    run_dir = Path(RUN_DIR["path"])
    before = {"restarts": None, "pid": None}

    def force() -> bool:
        sensed = getattr(loop, "sensed", None)
        before["restarts"] = int(getattr(sensed, "restart_count", 0) or 0)
        pid = _bridge_pid(loop, run_dir)
        before["pid"] = pid
        os.kill(pid, signal.SIGKILL)
        return True

    def fired(snap) -> bool:
        sensed = getattr(loop, "sensed", None)
        if sensed is None or before["restarts"] is None:
            return False
        return bool(int(getattr(sensed, "restart_count", 0) or 0) > before["restarts"]
                    and getattr(sensed, "connected", False))

    return Forcer(loop, at_tick=ARGS.at_tick, force=force, fired=fired,
                  ready=settled, name="reconnect")


def main(argv=None) -> int:
    global ARGS
    parser = common_args(argparse.ArgumentParser(description=__doc__))
    ARGS = parser.parse_args(argv)

    # The run directory is not known until `run_gate_day` has made it, and the forcer
    # needs it to find `pids.json`. A mutable box rather than a global for the same
    # reason `restart_meta` is one in `run_day.py`: the value is written by the callee.
    def make(loop, keeper, meta):
        RUN_DIR["path"] = getattr(keeper, "run_dir", RUN_DIR["path"])
        return make_forcer(loop, keeper, meta)

    result = run_gate_day(name="reconnect", reflex_name="reconnect",
                          make_forcer=make, args=ARGS)
    return report(result)


ARGS = None
RUN_DIR = {"path": ""}

if __name__ == "__main__":
    raise SystemExit(main())

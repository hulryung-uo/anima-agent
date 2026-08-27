"""PHASE3-IMPL §8.1 — force a state, watch one code path, write down what ran.

**The debt this pays, and the half of it that stays unpaid.** Summing
`meta.day.reflex_fired` over every one of the 96 runs in this repository gives
`{"stuck": 54, "survive": 16}`. `recover_death`, `cure` and `reconnect` have never
fired — PHASE2-IMPL §0.1 recorded "0 live" and the true number is 0 anywhere, mock
included. Three reflexes have therefore been shipped, tested against fixtures, and
carried through five live days without one line of evidence that they run in a world.

anima2 had already met this problem and had already answered it, and its answer was not
a benchmark: `live_frame_overdue_gate.py` **forces the state and watches whether one
code path runs**. That is what this module is. A gate proves a path executes. It cannot
prove the path is ever *reached on its own* — nobody died and nothing used poison in
five live days, that is a fact about the fixture, and changing the fixture would be
redefining B1 (PHASE2-IMPL §0 refused exactly that). **Half the debt, and the half is
named** so that a later reader does not find three green gates and conclude more.

**Why this is not a benchmark, enforced rather than promised.** §3.5's trust boundary
says the GM may not touch the character while the model plays, and every one of these
gates does precisely that. So: a gate writes to `runs/gate-*`, its GM is opened by
`GuardedGm.for_gate` (a different constructor with a different, disjoint command list,
§12 R6), every GM row it writes carries `phase: "gate"`, and no number it produces is
counted toward any pass line. The day still runs with a real model on a real shard,
because a reflex that fires while nothing else is happening has not been shown to
survive a day that is happening.

**The forcing thread never observes.** It reads `BodyLoop.snapshot()`, which is a value
the loop already computed. A second observer on the same bridge steals the journal
deltas the day is reading (C11), and B4 learned that one the expensive way.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

#: How often the forcing thread looks at the tick clock. The day's own snapshot cadence
#: is `DAY_SNAPSHOT_TICKS`; this is finer because a gate's whole output is "at which tick
#: did it fire", and a coarse poll would report the poll interval instead.
POLL_S = 0.25

#: How long a gate waits, after forcing, for the predicate to become true. Generous on
#: purpose: `recover_death` walks to a healer, and `DeathRecoveryActivity` is the longest
#: activity in the body. A gate that timed out at the wall clock of a fixture test would
#: report "the path does not run" about a path that runs slowly.
SETTLE_S = 240.0


@dataclass
class GateResult:
    """What one gate saw. Written to `gate.json` beside the day it forced.

    `passed` is one predicate and it is computed here rather than read off by a human,
    for `b1_passed`'s reason: a pass condition worked out from two other numbers is one
    that gets worked out differently twice.
    """

    gate: str
    passed: bool = False
    #: Why not, when not. Empty on a pass.
    reason: str = ""
    #: The tick the forcing command was issued at, and the wall clock it took to land.
    forced_at_tick: int | None = None
    forced_ok: bool | None = None
    force_error: str = ""
    #: The tick and wall-clock at which the predicate first held.
    fired_at_tick: int | None = None
    settle_s: float | None = None
    #: `reflex_totals[name]` at the end, and the reflex's own `state` block.
    reflex_fired: int = 0
    reflex_state: dict = field(default_factory=dict)
    #: Everything the gate looked at while deciding, in order. A gate that fails is a
    #: finding about the harness, and a finding with no trail is a guess.
    observations: list = field(default_factory=list)
    #: The day around it — a gate whose day died proves nothing about the reflex.
    day: dict = field(default_factory=dict)
    run_dir: str = ""

    def write(self, run_dir: str | Path) -> Path:
        path = Path(run_dir) / "gate.json"
        path.write_text(json.dumps(asdict(self), indent=2, default=str) + "\n",
                        encoding="utf-8")
        return path


class Forcer(threading.Thread):
    """Waits for the moment, forces the state ONCE, and watches for the predicate.

    Once, and the counter that says so is `self.forces`. A gate that retried until it
    saw what it wanted would be measuring its own retry loop — anima2's spawner filled a
    pocket every three seconds for the same kind of reason (`staging/warrior.py:900`),
    and the fix there was to make the condition, not the loop, do the work.
    """

    def __init__(self, loop: Any, *, at_tick: int, force: Callable[[], bool],
                 fired: Callable[[Any], bool], name: str,
                 ready: Callable[[Any], bool] | None = None,
                 settle_s: float = SETTLE_S) -> None:
        super().__init__(name=f"gate-{name}", daemon=True)
        self.loop = loop
        self.at_tick = at_tick
        self.force = force
        self.fired = fired
        self.ready = ready
        self.settle_s = settle_s
        self.gate_name = name
        self._stop = threading.Event()
        self.forces = 0
        self.result = GateResult(gate=name)

    # --- the two halves ----------------------------------------------------------

    def _note(self, what: str, **kw: Any) -> None:
        row = {"t": round(time.time(), 3), "what": what}
        row.update(kw)
        self.result.observations.append(row)

    def _tick(self) -> int:
        return int(getattr(self.loop, "ticks", 0) or 0)

    def _snapshot(self) -> Any:
        try:
            return self.loop.snapshot()
        except Exception as exc:  # noqa: BLE001 - a gate must not kill the day it rides
            self._note("snapshot_failed", error=f"{type(exc).__name__}: {exc}")
            return None

    def run(self) -> None:
        if not self._wait_for_the_moment():
            return
        self._force()
        self._watch()

    def _wait_for_the_moment(self) -> bool:
        """Tick `at_tick`, and — if the gate asked for one — a world that is ready.

        `ready` exists because two of the three gates need a dressed character: killing a
        warrior who has not yet picked up its plate measures `recover_death` against an
        empty corpse, and `cure` needs bandages in the pack or the reflex declines by
        design (`reflexes.py::CureReflex.check`). Declining correctly and never running
        look identical from outside, and this is what keeps them apart.
        """
        deadline = time.monotonic() + self.settle_s * 2
        while not self._stop.wait(POLL_S):
            if time.monotonic() > deadline:
                self.result.reason = (
                    f"the world never reached the gate's starting condition "
                    f"(tick {self._tick()} of {self.at_tick})")
                self._note("gave_up_waiting", tick=self._tick())
                return False
            tick = self._tick()
            if tick < self.at_tick:
                continue
            snap = self._snapshot()
            if snap is None or getattr(snap, "obs", None) is None:
                continue
            if self.ready is not None and not self.ready(snap):
                continue
            self._note("moment", tick=tick)
            return True
        return False

    def _force(self) -> None:
        self.result.forced_at_tick = self._tick()
        try:
            ok = bool(self.force())
        except Exception as exc:  # noqa: BLE001
            self.result.forced_ok = False
            self.result.force_error = f"{type(exc).__name__}: {exc}"
            self._note("force_raised", error=self.result.force_error)
            return
        self.forces += 1
        self.result.forced_ok = ok
        self._note("forced", ok=ok, tick=self.result.forced_at_tick)

    def _watch(self) -> None:
        """Poll the predicate until it holds or `settle_s` runs out. Never forces again."""
        t0 = time.monotonic()
        while not self._stop.wait(POLL_S):
            snap = self._snapshot()
            if snap is not None:
                try:
                    if self.fired(snap):
                        self.result.fired_at_tick = self._tick()
                        self.result.settle_s = round(time.monotonic() - t0, 2)
                        self.result.passed = True
                        self._note("fired", tick=self.result.fired_at_tick,
                                   settle_s=self.result.settle_s)
                        return
                except Exception as exc:  # noqa: BLE001
                    self._note("predicate_raised",
                               error=f"{type(exc).__name__}: {exc}")
            if time.monotonic() - t0 > self.settle_s:
                self.result.reason = (
                    f"forced at tick {self.result.forced_at_tick} and the predicate "
                    f"never held within {self.settle_s:g}s")
                self._note("timed_out", tick=self._tick())
                return

    def close(self) -> GateResult:
        self._stop.set()
        self.join(timeout=POLL_S * 8)
        return self.result


def run_gate(result: GateResult, *, loop: Any, day_meta: dict, reflex_name: str,
             run_dir: str | Path) -> GateResult:
    """Fold the day's own record into the gate's, then judge.

    The predicate the `Forcer` watched is about the WORLD (the ghost is standing up, the
    poison is gone, the bridge is back). This adds the second half, which is about the
    BODY: `reflex_totals[name]["fired"] >= 1`. Both are required, and they are two
    claims — a world that healed itself while the reflex sat idle would satisfy the
    first and is exactly the false pass a gate exists to refuse.
    """
    totals = (getattr(loop, "reflex_totals", None) or {}).get(reflex_name) or {}
    result.reflex_fired = int(totals.get("fired", 0) or 0)
    try:
        _holding, states, _recent = loop.reflex_state()
        result.reflex_state = dict(states.get(reflex_name) or {})
    except Exception:  # noqa: BLE001
        result.reflex_state = {}
    result.day = {k: day_meta.get(k) for k in
                  ("ticks", "wall_s", "deaths", "kills", "banked", "reflex_fired",
                   "spent_usd")}
    result.run_dir = str(run_dir)
    if result.passed and result.reflex_fired < 1:
        # The world got there and the reflex did not take it there. On `recover_death`
        # that is the shard's own auto-resurrection; on `cure` it is the poison timing
        # out. Both are the world doing the gate's job for it, and neither is evidence.
        result.passed = False
        result.reason = (f"the predicate held but {reflex_name} never fired — the world "
                         f"got there without the reflex, which is not what this proves")
    if not result.passed and not result.reason:
        result.reason = "the predicate never held"
    result.write(run_dir)
    return result

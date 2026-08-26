"""Did the episode succeed? One definition, used by both scenarios (POC-IMPL §10.1).

anima2's live gate hard-coded the bank box's serial for the mock and had no definition
at all of "our box" on the shard, which meant the mock run and the live run were being
scored by two different rules and neither had a baseline assertion (§D7). So there is
one function here, it reads the observation through `obsview`'s owner-filtered helpers,
and scenario M and scenario S both call it with nothing but a different `min_gold`.

Two things it deliberately does NOT do:

- It never looks at the bank box's *serial*. "Ours" is "worn at `BANKBOX_LAYER` by our
  own player", which is the only definition that survives a shard where every character
  standing at the bank has a box in the observation.
- It never asks how the gold got there. A deposit by popup, by saying "bank", or by a
  route nobody predicted all score the same, because the goal is the deposit.

`baseline` is the other half and is not optional: a run that starts with the gold
already banked, or with no gold at all, proves nothing about the model. §10.1 classifies
that as `fixture_failed`, and this is where that is decided.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .anima2 import obsview
from .anima2.constants import CORPSE_GRAPHIC, GOLD_GRAPHIC

#: ServUO notoriety for something that will fight back (`obs/labels.py:76`). The four
#: staged shops read 1; the Ettin reads 4. Used only by `leftovers` below.
HOSTILE_NOTORIETY = frozenset({3, 4, 5, 6})


@dataclass(frozen=True)
class Verdict:
    """The scored state of one observation.

    `banked`/`carried` ride along even when `passed` is false because the controller
    records the running maximum of `banked` across the episode: a value that goes DOWN
    without a bridge restart is a bounce, and one that goes down WITH a restart is a
    transport problem to re-run rather than a model failure (§10.1).
    """

    passed: bool
    banked: int
    carried: int
    box: int | None
    reason: str = ""

    def __bool__(self) -> bool:
        return self.passed


def bank_deposit(obs: Any, *, min_gold: int) -> Verdict:
    """`passed` when the box exists, holds at least `min_gold`, and the pack holds none.

    All three clauses matter. Without the box clause a run that never opened one could
    pass on a shard where somebody else's gold is visible; without `carried == 0` a
    partial deposit passes, which is exactly the failure §D2's amount bug produced — a
    trip that banked one coin and looked like it had worked.
    """
    box = obsview.bank_serial(obs)
    banked = obsview.bank_amount(obs, GOLD_GRAPHIC)
    carried = obsview.pack_amount(obs, GOLD_GRAPHIC)
    passed = box is not None and banked >= min_gold and carried == 0
    reason = ""
    if not passed:
        if box is None:
            reason = "no bank box in the observation"
        elif banked < min_gold:
            reason = f"banked {banked} < {min_gold}"
        else:
            reason = f"still carrying {carried}"
    return Verdict(passed=passed, banked=banked, carried=carried, box=box, reason=reason)


def baseline(obs: Any, expected_gold: int) -> Verdict:
    """The pre-episode assertion: the gold is carried, nothing is banked, no box is open.

    Run BEFORE the model gets a turn. A failure here is a broken fixture — the staging
    did not take, the GM never removed the starting gold, a previous run left a box
    open — and §10.1 requires it be recorded as `fixture_failed` rather than counted as
    a model failure. Counting a bad fixture against the model is how a project talks
    itself out of a result it actually earned.
    """
    box = obsview.bank_serial(obs)
    banked = obsview.bank_amount(obs, GOLD_GRAPHIC)
    carried = obsview.pack_amount(obs, GOLD_GRAPHIC)
    problems = []
    if carried != expected_gold:
        problems.append(f"carrying {carried}, expected {expected_gold}")
    if banked != 0:
        problems.append(f"{banked} already banked")
    if box is not None:
        problems.append(f"bank box 0x{box:08X} already visible")
    return Verdict(passed=not problems, banked=banked, carried=carried, box=box,
                   reason="; ".join(problems))


def leftovers(obs: Any) -> dict:
    """What the pocket was already holding when the day started (D7, PHASE2-IMPL §8.5).

    `baseline` asserts the three things a bank trip needs — the gold is carried, nothing
    is banked, no box is open. It has never asserted that the WORLD is clean, and D7 is
    what that cost: staging wiped NPCs and not items, so day 5 of B1 inherited the
    previous day's corpses and 496 gold with them (`RUNS.md:1456`). That was fixed after
    the five days, and B6 is the benchmark that depends on the fix holding.

    B6's design uses D1 — the day whose memory is empty — as the within-pair control for
    D2. That is only valid if the two days start in the same world, so the pre-registered
    rule is: every number here is 0 on D1, and a pair whose D1 shows residue is not a
    pair. Read rather than asserted, because a reading in `meta.json` is checkable
    afterwards by somebody who was not watching, and a fourth clause on `baseline` would
    change what `fixture_failed` means for the five B1 days too.
    """
    corpses = [i for i in (getattr(obs, "items", None) or ())
               if i.graphic == CORPSE_GRAPHIC]
    hostiles = [m for m in (getattr(obs, "mobiles", None) or ())
                if int(getattr(m, "notoriety", 0) or 0) in HOSTILE_NOTORIETY]
    return {
        "corpses": len(corpses),
        "corpse_serials": [f"0x{i.serial:08X}" for i in corpses[:8]],
        "ground_gold": obsview.ground_amount(obs, GOLD_GRAPHIC),
        "hostiles": len(hostiles),
        # One number a reader can compare across days without reading the list.
        "clean": not corpses and not hostiles
        and obsview.ground_amount(obs, GOLD_GRAPHIC) == 0,
    }


def bank_deposit_min(obs: Any, *, min_gold: int = 1) -> Verdict:
    """`bank_deposit` without the `carried == 0` clause — Phase 1's judge (C9).

    The PoC's episode was "take this pile to the box and come back empty", so a
    partial deposit had to fail: `carried == 0` is what caught §D2's amount bug. A
    warrior's day is the opposite shape. It kills, loots, buys bandages and banks
    what it does not need, and **carrying working capital is the correct state at
    every moment of it** — a day judged by `bank_deposit` would fail on the tick the
    next ettin died, however much was in the box.

    So the clause that survives is the one the benchmark is actually about: a box of
    ours exists and it holds at least `min_gold`. B1's pass condition is
    `deaths == 0 and banked_final > 0` (§8.4), and this is the `banked_final > 0` half.
    `carried` still rides along on the `Verdict` because the run log wants both
    numbers, and because a day that ends with 2,000 in the pack and 1 in the box is a
    finding rather than a pass, even though it passes.
    """
    box = obsview.bank_serial(obs)
    banked = obsview.bank_amount(obs, GOLD_GRAPHIC)
    carried = obsview.pack_amount(obs, GOLD_GRAPHIC)
    passed = box is not None and banked >= min_gold
    reason = ""
    if not passed:
        reason = ("no bank box in the observation" if box is None
                  else f"banked {banked} < {min_gold}")
    return Verdict(passed=passed, banked=banked, carried=carried, box=box, reason=reason)

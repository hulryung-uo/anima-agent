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
from .anima2.constants import GOLD_GRAPHIC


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

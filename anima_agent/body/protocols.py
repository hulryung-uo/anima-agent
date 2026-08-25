"""Contracts shared by the body loop, the tool layer and the report renderer.

POC-IMPL §4 (execution model) and §5 (SensedBody state). This module holds only
the *types* — no anima2 imports, no game logic — so that the loop, the tools and
the backends can be written and tested independently. Observation-shaped values
are typed ``Any``: the vendored ``anima_agent.anima2.contract`` types land later
and nothing here needs to know their fields.
"""

from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

# POC-IMPL §7: the closed vocabulary of Outcome.kind. ok=False is reserved for
# schema_rejected and body_error; blocked/timeout/bounced are *information*.
OUTCOME_KINDS: frozenset[str] = frozenset(
    {
        "arrived",
        "blocked",
        "timeout",
        "done",
        "no_change",
        "refused",
        "bounced",
        "interrupted",
        "schema_rejected",
        "body_error",
        # Phase 1 verbs (PHASE1-IMPL §4): a fight that ended in a corpse, and a vendor
        # window that opened but did not carry what was asked for.
        "killed",
        "no_offer",
    }
)


@dataclass
class Outcome:
    """What an Activity concluded. ``text`` becomes the first line of the tool result."""

    kind: str
    text: str
    data: dict = field(default_factory=dict)


@runtime_checkable
class Activity(Protocol):
    """One unit of body work, driven by the loop thread one observe at a time."""

    name: str
    deadline_ticks: int

    def start(self, sensed: Any) -> None:
        """Issue the first action (e.g. WalkTo). Called once, on the loop thread."""
        ...

    def step(self, sensed: Any) -> Outcome | None:
        """Called after every observe. Return None to keep going."""
        ...


@dataclass(frozen=True)
class HeldItem:
    """The one item on the cursor (POC-IMPL D3). ``from_*`` are kept so a bounce is recognisable."""

    serial: int
    graphic: int
    amount: int
    from_container: int | None
    from_pos: Any


@dataclass
class BankState:
    """Bank box open/closed tracking (POC-IMPL D4).

    ``opened_turn`` is the tool_call_idx that opened it; ``closed_reason`` is set
    on every Walk/WalkTo the tools issue. Items staying visible is *not* open.
    """

    box_serial: int | None = None
    opened_turn: int | None = None
    item_count: int | None = None
    closed_reason: str | None = None


@dataclass
class ActionRecord:
    """One line of the report's ``[last actions]``. Filled by ToolRunner.dispatch."""

    tool: str
    args: dict
    outcome_kind: str | None
    text: str | None
    tool_call_idx: int


@dataclass
class PopupState:
    """The last context menu we fetched. Goes stale when the player moves (U-c)."""

    menu: Any
    fetched_at_dist: int
    fetched_turn: int
    stale: bool = False


@dataclass(frozen=True)
class SensedSnapshot:
    """Immutable view of the last observation plus the sensed state on top of it."""

    obs: Any
    held: HeldItem | None = None
    bank: BankState = field(default_factory=BankState)
    journal: tuple = ()
    last_actions: tuple = ()
    names: dict = field(default_factory=dict)
    terrain: Any = None
    pos_history: tuple = ()
    player_serial: int | None = None
    popup: PopupState | None = None
    # --- Phase 1 (PHASE1-IMPL §3, §6) -----------------------------------------
    #: `(observes, hits, hits_max)` per observation, newest last — what `[you]`
    #: renders `(-24 over 10s)` from.
    hp_history: tuple = ()
    #: Accumulated 0x0B events as `(observes, seq, serial, amount)`, deduped on
    #: `seq`. `serial` is who was HURT, never who swung (`contract.DamageEvent`).
    damage: tuple = ()
    #: Every serial we have ever sent an `Attack` at — the half of "that corpse is
    #: mine" that no observation carries.
    attacked: frozenset = frozenset()
    #: `{name: Reflex.state}` plus `"holding"`, filled by `BodyLoop.snapshot()`
    #: (the reflexes belong to the loop, not to `SensedBody`). Empty when a
    #: snapshot is taken straight off a `SensedBody`.
    reflexes: tuple = ()


class LoopDead(RuntimeError):
    """Raised by ``submit`` once the loop has died on a body exception (POC-IMPL §4)."""


@runtime_checkable
class LoopLike(Protocol):
    """What the tool layer needs from BodyLoop. Implemented in body/loop.py."""

    tick_s: float
    dead: bool

    def submit(self, activity: Activity) -> concurrent.futures.Future[Outcome]:
        """Queue the single in-flight activity. Raises LoopDead if the loop died."""
        ...

    def snapshot(self) -> SensedSnapshot:
        """Immutable copy of the latest observation + sensed state."""
        ...

    def cancel(self, reason: str) -> None:
        """Resolve the in-flight activity as Outcome("interrupted", reason)."""
        ...

    def stop(self, timeout: float) -> None:
        """Cancel, stop the thread, close the body."""
        ...


# =================================================================================
# Phase 1 — reflexes (PHASE1-IMPL §2.4, §3)
# =================================================================================
#
# The PoC's reflex seam was `reflex(sensed, activity) -> Outcome | None`: it could
# END an activity and nothing else. Phase 1 needs a reflex that ACTS — bandages,
# flees, answers a resurrection gump — so the seam grows into the protocol below.
# `BodyLoop` still accepts the old callable form; `tests/test_loop.py` pins it.
#
# Everything here is a TYPE. The five reflexes and their thresholds live in
# `body/reflexes.py`, which is the module that acts on them — a threshold with two
# homes is the defect PHASE1-IMPL §1.2(b) traces a class of anima2 deaths to.


@runtime_checkable
class Reflex(Protocol):
    """Code that takes the body away from the model when reacting late is fatal.

    Five clauses, driven by `BodyLoop` one observation at a time:

    - `check(sensed)` returns `None` to stay quiet, or the REASON it is firing. The
      reason is a fact about the world in the model's own vocabulary ("hp 39/150, 3
      hostiles within 6"), because it becomes the text of the `interrupted` result
      the in-flight tool comes back as (§3.3). It is never an instruction.
    - `make_activity(sensed)` builds the work. The loop drives it exactly as it
      drives a tool's activity — same `start`/`step`/`finish` contract — and when
      one finishes while `released` is still false, the loop asks for another. That
      is how `SurviveReflex` applies a second bandage without a loop of its own.
    - `released(sensed)` is checked FIRST every tick, before the activity is
      stepped, so a reflex whose condition has cleared gives the body back on the
      observation that cleared it rather than one activity later.
    - `state` is what the report's `[reflexes]` line and the B1 harness read
      (§1.2(b): "am I healing" is a state, not a calculation). Read-only.
    - `priority`: higher takes the body from lower. Equal priorities do not
      preempt each other — first to fire keeps it, which is what stops flapping.
    """

    name: str
    priority: int

    def check(self, sensed: Any) -> str | None:
        """`None` = quiet. A string = fire, and this is why, in facts."""
        ...

    def make_activity(self, sensed: Any) -> Activity:
        """The next unit of work. Called again if one finishes before release."""
        ...

    def released(self, sensed: Any) -> bool:
        """Give the body back?  Checked before every step."""
        ...

    @property
    def state(self) -> dict:
        """What `[reflexes]` and `ready_to_fight` read. Never written from outside."""
        ...


#: How an interrupted tool result reads when a reflex TOOK the body mid-tool
#: (§3.3, path 1). Formatted with `reflex=` and `reason=`; the reason is whatever
#: `Reflex.check` returned. `Outcome.text` leads with its own kind here because
#: every §7 result line does and `_recording` strips the duplicate for the report.
INTERRUPTED_TOOK_BODY = "interrupted: {reflex} took the body — {reason}"

#: How a tool that waited in the queue and ran out of its own deadline reads
#: (§2.4 rule 2). A submit made while a reflex holds the body is NOT refused — it
#: queues, because a refusal costs the model a turn to retry — and this is what it
#: gets if the reflex outlasts it.
INTERRUPTED_HELD_BODY = "interrupted: {reflex} held the body for {seconds}s ({doing})"


def interrupted_took_body(reflex: str, reason: str) -> str:
    """`interrupted: survive took the body — hp 39/150, 3 hostiles within 6`."""
    return INTERRUPTED_TOOK_BODY.format(reflex=reflex, reason=reason)


def interrupted_held_body(reflex: str, seconds: float, doing: str) -> str:
    """`interrupted: recover_death held the body for 41s (looting my corpse)`."""
    return INTERRUPTED_HELD_BODY.format(
        reflex=reflex, seconds=f"{seconds:.0f}", doing=doing)

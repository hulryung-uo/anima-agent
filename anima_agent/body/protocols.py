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

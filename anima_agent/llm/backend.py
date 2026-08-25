"""Backend protocol shared by the Claude Agent SDK and (later) local models.

POC-IMPL §9.2. A backend drives one episode: it owns the model conversation and
the wall clock, and it writes ``turns.jsonl``. It never touches the body — every
effect goes through :class:`~anima_agent.tools.runner.ToolRunner`.

Phase 1 adds a second entry point, ``run_day`` (PHASE1-IMPL §2.3, C27), and leaves
``run_episode`` untouched. The two are not variants of each other: an episode is one
``query`` driven to a conclusion, and a day is a session that is re-entered every time
something happens to the character. Keeping both is what lets the PoC's M/S/P be
re-run at any point to say whether a regression is in the harness or in the day.

``StopReason`` gains ``"day_over"`` for the one exit a day has that an episode does
not — the clock ran out, which is the NORMAL end and not a failure. Everything else a
day can stop on (``budget``, ``wall_clock``, ``error``) already had a name.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..runlog import RunLogger
    from ..tools.runner import ToolRunner
    from ..tools.spec import ToolSpec

StopReason = Literal[
    "done",
    "day_over",
    "max_turns",
    "wall_clock",
    "error",
    "budget",
    "interrupted",
    "fixture_failed",
    "misconfigured",
    "body_error",
]


@dataclass
class TurnRecord:
    """One model call. ``turn`` counts distinct ``AssistantMessage.message_id``."""

    turn: int
    message_id: str | None
    #: Which wake this turn belongs to (§2.3). `None` for an episode, which has no
    #: wakes; a day numbers them from zero, and it is the only way to read a
    #: `turns.jsonl` of two hundred rows back into the day that produced them.
    wake_idx: int | None = None
    assistant_text: str = ""
    thinking_text: str = ""
    tool_uses: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    wall_s: float = 0.0

    def to_row(self) -> dict[str, Any]:
        return {
            "turn": self.turn,
            "message_id": self.message_id,
            "wake_idx": self.wake_idx,
            "assistant_text": self.assistant_text,
            "thinking_text": self.thinking_text,
            "tool_uses": self.tool_uses,
            "usage": self.usage,
            "wall_s": round(self.wall_s, 3),
        }


@dataclass
class EpisodeResult:
    """What one episode produced. Returned on *every* exit path (POC-IMPL §9.3)."""

    turns: int
    tool_calls: int
    stop: StopReason
    usage: dict[str, Any] = field(default_factory=dict)
    backend: dict[str, Any] = field(default_factory=dict)
    #: How many times the model was woken (§2.3). Zero for an episode — there is one
    #: `query` and it is not a wake — so a reader can tell the two shapes apart from
    #: the result alone.
    wakes: int = 0


@runtime_checkable
class DayLike(Protocol):
    """What a backend needs from `controller.day.DayController` (§2.3).

    Stated as a protocol so the backend never imports the controller: the day decides
    the cadence and the budget ladder, the backend decides how to talk to a model, and
    a test can drive either one with a stand-in for the other. Every method here is
    called from the backend's own loop, and `await_wake` is the only one that blocks —
    it runs on a worker thread so the SDK transport keeps pumping while a day is quiet.
    """

    def opening(self) -> str: ...

    def await_wake(self) -> Any: ...

    def render_wake(self, event: Any, *, reinject_goal: bool = False) -> str: ...

    def note_wake(self, **kwargs: Any) -> dict: ...

    def close(self) -> None: ...


@runtime_checkable
class Backend(Protocol):
    name: str

    def run_day(
        self,
        *,
        system: str,
        goal: str,
        tools: Sequence["ToolSpec"],
        runner: "ToolRunner",
        day: DayLike,
        max_turns: int,
        log: "RunLogger",
    ) -> EpisodeResult: ...

    def run_episode(
        self,
        *,
        system: str,
        goal: str,
        tools: Sequence["ToolSpec"],
        runner: "ToolRunner",
        max_turns: int,
        wall_s: float,
        log: "RunLogger",
    ) -> EpisodeResult: ...

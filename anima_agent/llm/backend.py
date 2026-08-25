"""Backend protocol shared by the Claude Agent SDK and (later) local models.

POC-IMPL §9.2. A backend drives one episode: it owns the model conversation and
the wall clock, and it writes ``turns.jsonl``. It never touches the body — every
effect goes through :class:`~anima_agent.tools.runner.ToolRunner`.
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
    assistant_text: str = ""
    thinking_text: str = ""
    tool_uses: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    wall_s: float = 0.0

    def to_row(self) -> dict[str, Any]:
        return {
            "turn": self.turn,
            "message_id": self.message_id,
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


@runtime_checkable
class Backend(Protocol):
    name: str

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

"""Backend-independent tool definitions and the adapters onto each LLM API.

POC-IMPL §9.1. A ``ToolSpec`` knows nothing about the Claude Agent SDK; the three
``to_*_tool`` functions are the only places an SDK/provider shape appears, and
``to_sdk_tool`` is one generic factory — we never hand-write a wrapper per tool.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

import anyio

from ..body.protocols import LoopLike, Outcome

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..runlog import RunLogger
    from .runner import ToolRunner

# POC-IMPL D19: serials travel as strings so hex and decimal both work and the
# model can copy `0x00000800` verbatim out of the report.
SERIAL_SCHEMA: dict[str, Any] = {
    "type": "string",
    "pattern": "^(0x[0-9A-Fa-f]{1,8}|[0-9]{1,10})$",
}


def parse_serial(s: str) -> int:
    """`"0x0800"` or `"2048"` -> 2048. Raises ValueError on anything else."""
    return int(s, 0)


@dataclass
class ToolResult:
    """What a tool run produced. ``text`` is what the model reads."""

    ok: bool
    text: str
    outcome: Outcome | None = None
    data: dict = field(default_factory=dict)

    def to_mcp(self) -> dict[str, Any]:
        return {
            "content": [{"type": "text", "text": self.text}],
            "is_error": not self.ok,
        }


@dataclass
class ToolCtx:
    """Everything a tool's ``run`` may touch. It never sees the raw body."""

    loop: LoopLike
    sensed_snapshot_fn: Callable[[], Any]
    report_fn: Callable[[Any], str]
    log: "RunLogger | None" = None
    judge: Callable[[Any], Any] | None = None

    def snapshot(self) -> Any:
        return self.sensed_snapshot_fn()


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    run: Callable[[ToolCtx, dict], ToolResult]
    read_only: bool = False


def to_sdk_tool(spec: ToolSpec, runner: "ToolRunner") -> Any:
    """One generic Claude-Agent-SDK adapter for every ToolSpec.

    The handler hands the blocking dispatch to a worker thread: the body is owned
    by the BodyLoop thread and a sync RPC inside the SDK's event loop would freeze
    the transport (POC-IMPL D9).
    """
    from claude_agent_sdk import SdkMcpTool

    async def handler(args: dict[str, Any]) -> dict[str, Any]:
        result = await anyio.to_thread.run_sync(runner.dispatch, spec.name, args)
        return result.to_mcp()

    handler.__name__ = f"sdk_tool_{spec.name}"
    return SdkMcpTool(
        name=spec.name,
        description=spec.description,
        input_schema=spec.input_schema,
        handler=handler,
    )


def to_openai_tool(spec: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": spec.input_schema,
            "strict": True,
        },
    }


def to_anthropic_tool(spec: ToolSpec) -> dict[str, Any]:
    return {
        "name": spec.name,
        "description": spec.description,
        "input_schema": spec.input_schema,
        "strict": True,
    }

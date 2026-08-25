"""Live smoke test for ClaudeSdkBackend (POC-IMPL §9.3).

Runs the *real* SDK against two fake tools — no body, no shard. Opt in with
``ANIMA_SMOKE=1``; skipped otherwise so the default suite stays offline.

The point is not the model's answer but the harness contract: the options come up
with exactly our MCP tools, `permission_mode="dontAsk"` produces no permission
denials, a 3-second blocking tool does not stall the transport, and both jsonl
files get written.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

import pytest

from anima_agent.body.protocols import BankState, Outcome, SensedSnapshot
from anima_agent.llm.claude_sdk import ClaudeSdkBackend
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.spec import ToolResult, ToolSpec

pytestmark = pytest.mark.skipif(
    os.environ.get("ANIMA_SMOKE") != "1",
    reason="needs the Claude CLI and network; set ANIMA_SMOKE=1",
)


@dataclass
class FakeLoop:
    tick_s: float = 0.0
    dead: bool = False
    cancels: list = field(default_factory=list)

    def snapshot(self) -> SensedSnapshot:
        return SensedSnapshot(
            obs={"player": {"serial": 1, "pos": [100, 100]}, "items": []},
            bank=BankState(),
        )

    def submit(self, activity):  # pragma: no cover - unused here
        raise NotImplementedError

    def cancel(self, reason: str) -> None:
        self.cancels.append(reason)

    def stop(self, timeout: float) -> None:
        pass


def _ping(ctx, args) -> ToolResult:
    return ToolResult(ok=True, text="pong", outcome=Outcome("done", "pong"))


def _slow(ctx, args) -> ToolResult:
    # Deliberately blocking: the SDK adapter must run this off the event loop.
    time.sleep(3)
    return ToolResult(ok=True, text="slept 3s", outcome=Outcome("done", "slept 3s"))


TOOLS = [
    ToolSpec(
        name="ping",
        description="Ping the body. Returns pong.",
        input_schema={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        run=_ping,
        read_only=True,
    ),
    ToolSpec(
        name="slow",
        description="Take a slow reading of the body. Takes about 3 seconds.",
        input_schema={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        run=_slow,
    ),
]


def test_backend_smoke(tmp_path, monkeypatch):
    # Subscription auth: an inherited ANTHROPIC_API_KEY would switch billing modes.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    loop = FakeLoop()
    log = RunLogger.create(tmp_path, "smoke")
    runner = ToolRunner(loop, TOOLS, log, None, lambda snap: "[you] Anima (0x00000001) pos (100,100)")
    backend = ClaudeSdkBackend(model="claude-opus-5", effort="low")

    t0 = time.time()
    result = backend.run_episode(
        system="You are a test harness probe. Use only the provided tools. Be terse.",
        goal="Call ping once, then call slow once, then reply with exactly DONE.",
        tools=TOOLS,
        runner=runner,
        max_turns=6,
        wall_s=120.0,
        log=log,
    )
    wall = time.time() - t0

    assert wall < 60, f"wall clock {wall:.1f}s"
    assert result.stop in ("done", "max_turns"), result.backend
    assert result.backend["permission_denials"] in ([], None), result.backend["permission_denials"]
    assert result.backend["session_id"]
    assert result.backend["init_tools"] == ["mcp__uo__ping", "mcp__uo__slow"] or set(
        result.backend["init_tools"]
    ) == {"mcp__uo__ping", "mcp__uo__slow"}

    calls = log.read_jsonl("tool_calls.jsonl")
    assert [c["tool_name"] for c in calls] == ["ping", "slow"], calls
    assert all(c["ok"] for c in calls)
    assert calls[1]["duration_ms"] >= 3000
    # The report is rendered once per call and attached to what the model read.
    assert calls[0]["result_text"].endswith("[you] Anima (0x00000001) pos (100,100)")
    assert calls[1]["report_before"] == "[you] Anima (0x00000001) pos (100,100)"

    turns = log.read_jsonl("turns.jsonl")
    assert turns, "turns.jsonl empty"
    assert result.turns == len(turns)
    tool_uses = [u for t in turns for u in t["tool_uses"]]
    assert [u["name"] for u in tool_uses] == ["mcp__uo__ping", "mcp__uo__slow"]
    assert [u["tool_call_idx"] for u in tool_uses] == [0, 1]

    meta = log.read_meta()
    assert meta["backend"]["model"] == "claude-opus-5"
    assert meta["backend"]["effort"] == "low"
    assert meta["stop"] == result.stop
    assert log.path("system_prompt.txt").exists()
    assert log.path("tools.json").exists()

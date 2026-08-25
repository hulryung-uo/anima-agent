"""ClaudeSdkBackend — drives one episode through the Claude Agent SDK.

POC-IMPL §9.3. The options here are the measured ones: ``tools=[]`` strips the
built-in toolset, ``setting_sources=[]`` + ``strict_mcp_config=True`` keep the
user's ``~/.claude`` hooks/plugins out of the session, and every UO tool is
exposed as one in-process MCP tool named ``mcp__uo__<name>``.

Three things this file is responsible for beyond talking to the SDK:

* the wall clock — ``anyio.move_on_after`` (the SDK transport is only protected
  against anyio cancellation), then ``loop.cancel`` + ``interrupt`` + drain;
* the init assertion — if the session did not come up with exactly our tools and
  a connected ``uo`` server, the episode stops as ``misconfigured`` rather than
  producing a result that looks like a model failure;
* schema rejections — the SDK refuses a bad tool input *before* the handler, so
  ToolRunner never sees it; the backend supplements that row itself.
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Sequence
from typing import Any

import anyio

from ..runlog import RunLogger
from ..tools.runner import ToolRunner
from ..tools.spec import ToolSpec, to_sdk_tool
from .backend import EpisodeResult, StopReason, TurnRecord

MCP_SERVER_NAME = "uo"
DRAIN_S = 30.0
INTERRUPT_S = 15.0


class _Misconfigured(Exception):
    """Raised inside the stream loop when the init message fails the assertion."""


def _mcp_name(tool_name: str) -> str:
    return f"mcp__{MCP_SERVER_NAME}__{tool_name}"


def allowed_tool_names(tools: Sequence[ToolSpec]) -> list[str]:
    """The names the session is opened with — and the exact set the init assertion
    demands back.

    One function for both because they are one claim. A run that withholds a tool
    (`--exclude-tools say`) is only a valid experiment if the withheld tool is absent
    from the MCP server, from `allowed_tools` and from what the init message reports;
    computing those from `tools` in two places is how one of them would eventually be
    left behind and a "the model chose the popup" result would be worth nothing.
    """
    return [_mcp_name(s.name) for s in tools]


def _flatten_content(content: Any) -> str:
    """Content blocks -> text. Accepts a str, a list of blocks, or {"content": [...]}."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return _flatten_content(content.get("content"))
    parts = []
    for item in content:
        if isinstance(item, dict):
            parts.append(str(item.get("text", "")))
        else:
            parts.append(str(item))
    return "\n".join(p for p in parts if p)


def _result_text(block: Any) -> str:
    """Flatten a ToolResultBlock's content to text."""
    return _flatten_content(getattr(block, "content", None))


class ClaudeSdkBackend:
    """Backend implementation for the Claude Agent SDK."""

    name = "claude_sdk"

    def __init__(
        self,
        model: str = "claude-opus-5",
        effort: str = "medium",
        cli_path: str | None = None,
        max_budget_usd: float = 5.0,
    ) -> None:
        self.model = model
        self.effort = effort
        self.cli_path = cli_path
        self.max_budget_usd = max_budget_usd

    # -- entry point ---------------------------------------------------------

    def run_episode(
        self,
        *,
        system: str,
        goal: str,
        tools: Sequence[ToolSpec],
        runner: ToolRunner,
        max_turns: int,
        wall_s: float,
        log: RunLogger,
    ) -> EpisodeResult:
        return anyio.run(
            self._run_episode,
            system,
            goal,
            list(tools),
            runner,
            max_turns,
            wall_s,
            log,
        )

    async def _run_episode(
        self,
        system: str,
        goal: str,
        tools: list[ToolSpec],
        runner: ToolRunner,
        max_turns: int,
        wall_s: float,
        log: RunLogger,
    ) -> EpisodeResult:
        from claude_agent_sdk import (
            ClaudeAgentOptions,
            ClaudeSDKClient,
            HookMatcher,
            __version__ as sdk_version,
            create_sdk_mcp_server,
        )

        try:
            from claude_agent_sdk._cli_version import __cli_version__ as cli_version
        except Exception:  # pragma: no cover - older SDKs
            cli_version = None

        state = _EpisodeState(runner=runner, log=log, tools=tools, t0=time.time())

        if log is not None:
            log.write_text("system_prompt.txt", system)
            log.write_text(
                "tools.json",
                json.dumps(
                    [
                        {
                            "name": s.name,
                            "description": s.description,
                            "input_schema": s.input_schema,
                            "read_only": s.read_only,
                        }
                        for s in tools
                    ],
                    indent=2,
                ),
            )

        async def crosscheck(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
            # PostToolUse hooks MUST return a dict; returning None is an error on
            # every call. This one only cross-checks and grabs the transcript path.
            try:
                state.transcript_path = input_data.get("transcript_path") or state.transcript_path
                # Measured 2026-08-25 on SDK 0.2.144 / CLI 2.1.239: for an SDK MCP
                # tool `tool_response` is the content-block *list* itself, not the
                # {"content": [...]} dict POC-IMPL §9.3 guessed at.
                text = _flatten_content(input_data.get("tool_response"))
                key = tool_use_id or input_data.get("tool_use_id")
                if key:
                    state.hook_texts[key] = text
                state.hook_events.append(
                    {
                        "tool_use_id": key,
                        "tool_name": input_data.get("tool_name"),
                        "text_len": len(text),
                    }
                )
            except Exception:  # a hook must never break the episode
                pass
            return {}

        server = create_sdk_mcp_server(
            name=MCP_SERVER_NAME,
            version="0.1.0",
            tools=[to_sdk_tool(s, runner) for s in tools],
        )
        options = ClaudeAgentOptions(
            model=self.model,
            effort=self.effort,  # thinking is left adaptive
            system_prompt=system,
            tools=[],
            mcp_servers={MCP_SERVER_NAME: server},
            allowed_tools=allowed_tool_names(tools),
            permission_mode="dontAsk",
            setting_sources=[],
            strict_mcp_config=True,
            max_turns=max_turns,
            max_budget_usd=self.max_budget_usd,
            hooks={"PostToolUse": [HookMatcher(hooks=[crosscheck], timeout=5)]},
            **({"cli_path": self.cli_path} if self.cli_path else {}),
        )

        stop: StopReason | None = None
        try:
            async with ClaudeSDKClient(options=options) as client:
                await client.query(goal)
                with anyio.move_on_after(wall_s) as cs:
                    try:
                        async for message in client.receive_response():
                            state.record(message)
                    except _Misconfigured:
                        stop = "misconfigured"

                if stop == "misconfigured":
                    with anyio.move_on_after(INTERRUPT_S):
                        await client.interrupt()
                elif cs.cancelled_caught:
                    # The transport is only protected against anyio cancellation;
                    # the interrupt and the drain must live outside the scope.
                    runner.loop.cancel("wall_clock")
                    with anyio.move_on_after(INTERRUPT_S):
                        await client.interrupt()
                    with anyio.move_on_after(DRAIN_S):
                        try:
                            async for message in client.receive_response():
                                state.record(message)
                        except _Misconfigured:
                            pass
                    stop = "wall_clock"
        except _Misconfigured:
            stop = "misconfigured"
        except Exception as e:
            state.error = f"{type(e).__name__}: {e}"
            stop = stop or "error"

        state.flush_turn()

        if stop is None:
            stop = state.stop_from_result()

        backend_info: dict[str, Any] = {
            "name": self.name,
            "model": self.model,
            "effort": self.effort,
            "cli_version": cli_version,
            "cli_path": self.cli_path,
            "sdk_version": sdk_version,
            "session_id": state.session_id,
            "reported_turns": state.reported_turns,
            "terminal_reason": state.terminal_reason,
            "result_subtype": state.result_subtype,
            "permission_denials": state.permission_denials,
            "total_cost_usd": state.total_cost_usd,
            "rate_limit_events": state.rate_limit_events,
            "init_tools": state.init_tools,
            "init_mcp_servers": state.init_mcp_servers,
            "misconfigured_reason": state.misconfigured_reason,
            "error": state.error,
            "transcript_path": state.transcript_path,
            "hook_events": len(state.hook_events),
            "hook_mismatches": state.hook_mismatches,
        }
        if log is not None:
            log.meta({"backend": backend_info, "stop": stop, "usage": state.usage})
            state.copy_transcript()

        return EpisodeResult(
            turns=state.turn_count,
            tool_calls=state.mcp_tool_uses,
            stop=stop,
            usage=state.usage or {},
            backend=backend_info,
        )


class _EpisodeState:
    """Accumulates the stream into turns.jsonl rows and episode metadata."""

    def __init__(
        self, runner: ToolRunner, log: RunLogger | None, tools: list[ToolSpec], t0: float
    ) -> None:
        self.runner = runner
        self.log = log
        self.expected_tools = set(allowed_tool_names(tools))
        self.t0 = t0

        self.turn_count = 0
        self.mcp_tool_uses = 0
        self.seen_executed = 0
        self.current: TurnRecord | None = None
        self.pending: dict[str, dict[str, Any]] = {}

        self.usage: dict[str, Any] = {}
        self.session_id: str | None = None
        self.reported_turns: int | None = None
        self.terminal_reason: str | None = None
        self.result_subtype: str | None = None
        self.permission_denials: list[Any] | None = None
        self.total_cost_usd: float | None = None
        self.rate_limit_events: list[dict[str, Any]] = []
        self.init_tools: list[str] | None = None
        self.init_mcp_servers: Any = None
        self.misconfigured_reason: str | None = None
        self.transcript_path: str | None = None
        self.hook_events: list[dict[str, Any]] = []
        self.hook_texts: dict[str, str] = {}
        self.hook_mismatches: list[str] = []
        self.error: str | None = None

    # -- stream --------------------------------------------------------------

    def record(self, message: Any) -> None:
        from claude_agent_sdk import (
            AssistantMessage,
            RateLimitEvent,
            ResultMessage,
            SystemMessage,
            TextBlock,
            ThinkingBlock,
            ToolResultBlock,
            ToolUseBlock,
            UserMessage,
        )

        if isinstance(message, SystemMessage) and message.subtype == "init":
            self._check_init(message.data or {})
            return

        if isinstance(message, AssistantMessage):
            self._on_assistant(message, TextBlock, ThinkingBlock, ToolUseBlock)
            return

        if isinstance(message, UserMessage):
            content = message.content
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, ToolResultBlock):
                        self._on_tool_result(block)
            return

        if isinstance(message, RateLimitEvent):
            info = message.rate_limit_info
            self.rate_limit_events.append(
                {
                    "status": getattr(info, "status", None),
                    "rate_limit_type": getattr(info, "rate_limit_type", None),
                    "utilization": getattr(info, "utilization", None),
                    "resets_at": getattr(info, "resets_at", None),
                }
            )
            return

        if isinstance(message, ResultMessage):
            self.result_subtype = message.subtype
            self.session_id = message.session_id
            self.reported_turns = message.num_turns
            self.terminal_reason = message.terminal_reason
            self.permission_denials = message.permission_denials
            self.total_cost_usd = message.total_cost_usd
            if message.usage:
                self.usage = message.usage
            return

    def _check_init(self, data: dict[str, Any]) -> None:
        self.init_tools = list(data.get("tools") or [])
        self.init_mcp_servers = data.get("mcp_servers")
        problems = []
        if set(self.init_tools) != self.expected_tools:
            problems.append(
                f"tools mismatch: got {sorted(self.init_tools)}, "
                f"expected {sorted(self.expected_tools)}"
            )
        servers = self.init_mcp_servers or []
        connected = any(
            isinstance(s, dict)
            and s.get("name") == MCP_SERVER_NAME
            and s.get("status") == "connected"
            for s in servers
        )
        if not connected:
            problems.append(f"mcp server 'uo' not connected: {servers!r}")
        if problems:
            self.misconfigured_reason = " ; ".join(problems)
            raise _Misconfigured(self.misconfigured_reason)

    def _on_assistant(self, message: Any, TextBlock, ThinkingBlock, ToolUseBlock) -> None:
        mid = message.message_id
        if self.current is None or self.current.message_id != mid:
            self.flush_turn()
            self.turn_count += 1
            self.current = TurnRecord(turn=self.turn_count, message_id=mid)
        turn = self.current
        if message.usage:
            turn.usage = message.usage
        for block in message.content:
            if isinstance(block, ToolUseBlock):
                entry = {
                    "tool_use_id": block.id,
                    "name": block.name,
                    "input": block.input,
                    "tool_call_idx": None,
                }
                if block.name in self.expected_tools:
                    # Join rule (§9.4): the k-th mcp__uo__* tool use is tool_call_idx k.
                    entry["tool_call_idx"] = self.mcp_tool_uses
                    self.mcp_tool_uses += 1
                turn.tool_uses.append(entry)
                self.pending[block.id] = entry
            elif isinstance(block, ThinkingBlock):
                turn.thinking_text += block.thinking
            elif isinstance(block, TextBlock):
                turn.assistant_text += block.text
        turn.wall_s = time.time() - self.t0

    def _on_tool_result(self, block: Any) -> None:
        entry = self.pending.pop(block.tool_use_id, None)
        if entry is None or entry.get("tool_call_idx") is None:
            return  # not one of ours
        text_seen = _result_text(block)
        hooked = self.hook_texts.pop(block.tool_use_id, None)
        if hooked is not None and hooked != text_seen:
            # The PostToolUse hook is a cross-check only: the model and the hook
            # must have read the same bytes for the same tool_use_id.
            self.hook_mismatches.append(block.tool_use_id)
        if self.runner.executed > self.seen_executed:
            self.seen_executed += 1
            return  # ToolRunner already wrote this row
        # The SDK refused the input before the handler ran, so no row exists.
        name = str(entry["name"]).removeprefix(f"mcp__{MCP_SERVER_NAME}__")
        text = text_seen or "Input validation error"
        self.runner.record_schema_rejection(name, entry.get("input"), text)

    # -- turns.jsonl ---------------------------------------------------------

    def flush_turn(self) -> None:
        if self.current is None:
            return
        if self.log is not None:
            self.log.turn(self.current.to_row())
        self.current = None

    # -- exits ---------------------------------------------------------------

    def stop_from_result(self) -> StopReason:
        subtype = self.result_subtype
        if subtype == "error_max_turns":
            return "max_turns"
        if subtype == "error_max_budget_usd":
            return "budget"
        # aborted_streaming / aborted_tools mean the turn was cancelled. The
        # wall-clock path sets stop itself, so anything left here is an interrupt.
        if (self.terminal_reason or "").startswith("aborted"):
            return "interrupted"
        if subtype == "success":
            return "done"
        return "error"

    def copy_transcript(self) -> None:
        if not self.transcript_path or self.log is None:
            return
        try:
            shutil.copyfile(self.transcript_path, self.log.path("transcript.jsonl"))
        except Exception:  # pragma: no cover - transcript is a nice-to-have
            pass

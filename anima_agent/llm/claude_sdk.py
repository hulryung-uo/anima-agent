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

``run_day`` (PHASE1-IMPL §2.3) is the same session, re-entered. ``ClaudeSDKClient.query``
appends to the conversation rather than starting one (``client.py:248-277`` sends a
single user message), so a day is one ``query``/``receive_response`` pair per WAKE
inside one ``async with``. Four things change and nothing else does:

* **the wall clock moves from the episode to the response.** ``RESPONSE_S`` bounds one
  answer, not the day; the day is bounded by the tick clock, and the same machine —
  ``move_on_after`` + ``loop.cancel`` + ``interrupt`` + drain — is applied per response.
* **``max_turns`` is a runaway guard, not a budget** (§2.6). Measured 2026-08-25 by
  ``tests/test_backend_multiturn.py`` and written up in ``docs/RUNS.md``: it bounds ONE
  ``query()``'s agent loop, not the session — three queries at ``max_turns=2`` each ran
  to completion, each reporting ``num_turns: 2``. Nothing here depends on that anyway:
  it is set high, the day ends on the clock, and a response that came back
  ``error_max_turns`` would continue to the next wake instead of ending the day.
  ``max_budget_usd`` IS depended on — the SDK enforces it per session, and a response
  ending ``error_max_budget_usd`` stops the day as ``budget``.
* **context is read every wake** (``get_context_usage()``), because §2.5's compaction is
  invisible otherwise and a compacted session that lost the goal looks exactly like a
  model that stopped caring about it.
* **the last message is not answered.** ``day_over`` is sent so the transcript records
  that the character was told, and the day does not wait for a reply (C17).
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Sequence
from contextlib import asynccontextmanager
from typing import Any

import anyio

from ..runlog import RunLogger
from ..tools.runner import ToolRunner
from ..tools.spec import ToolSpec, to_sdk_tool
from .backend import EpisodeResult, StopReason, TurnRecord

MCP_SERVER_NAME = "uo"
DRAIN_S = 30.0
INTERRUPT_S = 15.0

#: §2.3. One ANSWER may take five minutes; a day may take an hour. Past this the model
#: is not thinking, it is waiting on a tool that will not return, so the loop is
#: cancelled and the session is interrupted and the next wake happens anyway. The day
#: survives it — which is the whole reason the bound is per response.
RESPONSE_S = 300.0

#: How long the final `day_over` message is given to produce a reply before the session
#: is interrupted. Not a wait for an answer (§2.3 does not want one) — a bounded chance
#: for the transcript to record that the message landed.
DAY_OVER_S = 20.0

#: How often the day's clock is checked while a response is in flight. §2.1 says the
#: day is 1200 ticks, and a response that outlives the day would make that false: the
#: first mock day ran to tick 1,536 of 200 because ONE response called twenty-seven
#: tools over five minutes and nothing was watching the clock while it did. A day that
#: can be extended by a model that keeps talking is not the same benchmark as anima2's.
DAY_POLL_S = 0.25

#: PHASE2-IMPL §6.3's preservation list, handed to the summariser at `PreCompact`.
#:
#: It is a list of things to KEEP and not a procedure: the summariser is a tool of the
#: harness, not a policy of the model, and the same rule that keeps the judge out of the
#: agent's reach (PLAN §3.1-8) applies to it.
#:
#: **Measured caveat, 2026-08-26 on SDK 0.2.144.** `PreCompactHookInput` carries
#: `custom_instructions` INWARD (`types.py:366-370`), but `HookSpecificOutput`
#: (`types.py:486-495`) has no `PreCompact` member at all — there is no typed way to
#: send instructions back. The dict below is emitted anyway because the SDK forwards
#: hook output to the CLI verbatim (`_internal/query.py:545`), so if the CLI honours it
#: we get §6.3's second gain and if it does not we lose nothing. What we do NOT do is
#: claim it lands: §6.3's first gain — a definite compaction count — is the one this
#: hook is actually depended on for, and it needs no output at all. C17's rule.
COMPACT_KEEP = (
    "Keep, verbatim: the current goal; the bank box serial and what it holds; the tile "
    "the character stands on and the tiles it has found blocked; which enemies are "
    "alive and where; what the reflexes did and why. Drop tool results older than the "
    "last two wakes."
)

#: What an activity cut short by one of those two deadlines is TOLD, since the sentence
#: is what the model reads back as its tool result. "day_over" is a harness word.
CUT_REASON = {
    "response_timeout": "response_timeout — five minutes on one answer",
    "day_over": "the day ended while this was running",
}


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
        resume: str | None = None,
        fork_session: bool = False,
        resume_session_at: str | None = None,
        resume_drops_turn: str | None = None,
        autocompact: str | int | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.cli_path = cli_path
        self.max_budget_usd = max_budget_usd
        #: PHASE2-IMPL §3.2's CONTROL arm, and nothing more. The registered pass
        #: condition is B4-files — a new session handed `identity.md`, `goals.md`'s
        #: current line, top-k memories and a `[restart]` summary. This is the other
        #: arm: give the model its whole transcript back and see whether that is what
        #: was needed. `None` is the files arm, which is every day this project runs
        #: except the one or two that measure the ceiling.
        self.resume = resume
        #: `True` whenever `resume` is set, in practice: §3.2 forks so that the
        #: pre-kill transcript survives as evidence rather than being appended to.
        self.fork_session = fork_session
        #: §3.2's answer to C11. A `SIGKILL` lands mid-response, so the transcript can
        #: end on an assistant `tool_use` with no `tool_result` after it. These two
        #: (`types.py:2174-2205`) fork at the last COMPLETE turn instead. A refusal is
        #: documented as deterministic, so `_run_day` retries once WITHOUT them rather
        #: than with the same request again.
        self.resume_session_at = resume_session_at
        self.resume_drops_turn = resume_drops_turn
        #: §12 R5's investigation item, answered. The CLI takes
        #: `--autocompact <auto|tokens>` (100k-1M) and `ClaudeAgentOptions.extra_args`
        #: (`types.py:2091-2096`) passes arbitrary flags straight through
        #: (`_internal/transport/subprocess_cli.py:731-745`). So the 967,000-token
        #: threshold measured in §6.1 is NOT out of our hands after all, and a day that
        #: wants live compaction evidence can ask for it. `None` leaves the CLI's own
        #: default untouched, which is what every B1 regression and every registered
        #: Phase 2 day uses — lowering it is an experiment change and has to be
        #: registered as one (§6.5).
        self.autocompact = autocompact

    # -- one session's options, shared by both entry points -------------------

    def _options(
        self,
        system: str,
        tools: list[ToolSpec],
        runner: ToolRunner,
        log: RunLogger | None,
        state: "_EpisodeState",
        max_turns: int,
        truncate: bool = True,
    ) -> Any:
        """The measured option set, plus the two files a run record needs on disk.

        One function for the episode and the day because the session is the same
        session: same MCP server, same `allowed_tools`, same init assertion, same
        `dontAsk`. If a day were opened with a different set, a Phase 1 result could
        differ from a Phase 0 one for a reason nobody had written down (§9.3).
        """
        from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, create_sdk_mcp_server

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

        async def precompact(input_data: dict, tool_use_id: str | None,
                             context: Any) -> dict:
            """PHASE2-IMPL §6.3. The session is about to be summarised — say so.

            §2.5 had to infer a compaction from the context percentage falling twenty
            points, and wrote in its own comment that "the SDK reports what the window
            holds and never says it summarised". It does now (`types.py:270, 366-370`),
            and this is the whole of what it takes to stop guessing. The heuristic is
            deliberately NOT removed: `DayController._settle_compaction` compares the
            two and records a disagreement, because two signals that differ is a
            finding and picking a winner in silence is what D4 was.
            """
            trigger = "auto"
            try:
                trigger = str(input_data.get("trigger") or "auto")
                state.compact_events.append({
                    "trigger": trigger,
                    "custom_instructions": input_data.get("custom_instructions"),
                    "at": round(time.time() - state.t0, 3),
                })
                day = state.day
                if day is not None and hasattr(day, "note_compaction"):
                    day.note_compaction(trigger)
            except Exception:  # a hook must never break the day
                pass
            # See `COMPACT_KEEP`: untyped on this SDK, forwarded verbatim, and not
            # depended on. The count above is what §6.3 actually buys.
            return {"hookSpecificOutput": {"hookEventName": "PreCompact",
                                           "customInstructions": COMPACT_KEEP}}

        server = create_sdk_mcp_server(
            name=MCP_SERVER_NAME,
            version="0.1.0",
            tools=[to_sdk_tool(s, runner) for s in tools],
        )
        return ClaudeAgentOptions(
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
            hooks={"PostToolUse": [HookMatcher(hooks=[crosscheck], timeout=5)],
                   "PreCompact": [HookMatcher(hooks=[precompact], timeout=5)]},
            **self._resume_options(truncate=truncate),
            **({"extra_args": {"autocompact": str(self.autocompact)}}
               if self.autocompact is not None else {}),
            **({"cli_path": self.cli_path} if self.cli_path else {}),
        )

    def _resume_options(self, *, truncate: bool = True) -> dict:
        """§3.2's control arm, as option keys. `{}` for the files arm.

        `session_id` is never set alongside these: `types.py:2007-2012` forbids it
        unless `fork_session` is on, and the day has no reason to name its own session.
        """
        if not self.resume:
            return {}
        out: dict[str, Any] = {"resume": self.resume,
                               "fork_session": bool(self.fork_session)}
        if truncate and self.resume_session_at:
            out["resume_session_at"] = self.resume_session_at
            if self.resume_drops_turn:
                out["resume_drops_turn"] = self.resume_drops_turn
        return out

    @staticmethod
    def _versions() -> tuple[str | None, str | None]:
        from claude_agent_sdk import __version__ as sdk_version

        try:
            from claude_agent_sdk._cli_version import __cli_version__ as cli_version
        except Exception:  # pragma: no cover - older SDKs
            cli_version = None
        return sdk_version, cli_version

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
        from claude_agent_sdk import ClaudeSDKClient

        sdk_version, cli_version = self._versions()

        state = _EpisodeState(runner=runner, log=log, tools=tools, t0=time.time())
        options = self._options(system, tools, runner, log, state, max_turns)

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

        backend_info = state.backend_info(self, sdk_version, cli_version)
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


    # -- a day (PHASE1-IMPL §2.3) --------------------------------------------

    def run_day(
        self,
        *,
        system: str,
        goal: str,
        tools: Sequence[ToolSpec],
        runner: ToolRunner,
        day: Any,
        max_turns: int = 10_000,
        log: RunLogger,
    ) -> EpisodeResult:
        """One session, re-entered every time something happens (§2.3)."""
        return anyio.run(self._run_day, system, goal, list(tools), runner, day,
                         max_turns, log)

    async def _run_day(
        self,
        system: str,
        goal: str,
        tools: list[ToolSpec],
        runner: ToolRunner,
        day: Any,
        max_turns: int,
        log: RunLogger,
    ) -> EpisodeResult:
        from claude_agent_sdk import ClaudeSDKClient

        sdk_version, cli_version = self._versions()
        state = _EpisodeState(runner=runner, log=log, tools=tools, t0=time.time())
        # Before `_options`: the `PreCompact` hook closes over `state` and reaches the
        # controller through it (§6.3), and a hook that fired on the first response
        # would otherwise have nowhere to report.
        state.day = day
        state.resume_session_at_used = self.resume_session_at if self.resume else None
        options = self._options(system, tools, runner, log, state, max_turns)

        stop: StopReason | None = None
        event: Any = None
        reinject = False
        subtypes: list[str] = []
        try:
            async with self._session(ClaudeSDKClient, options, state, rebuild=(
                    lambda: self._options(system, tools, runner, log, state, max_turns,
                                          truncate=False))) as client:
                await client.query(day.opening())
                while True:
                    started = time.time()
                    state.wake_idx = day_wakes(day)
                    state.result_subtype = None

                    cut = await self._one_response(client, state, day)
                    if cut == "misconfigured":
                        stop = "misconfigured"
                        with anyio.move_on_after(INTERRUPT_S):
                            await client.interrupt()
                        break
                    if cut is not None:
                        # Two ways one answer can be cut short, and the SAME machine
                        # ends both (§2.3): the activity is cancelled so the tool comes
                        # back with a reason, the session is interrupted, and what is
                        # left of the stream is drained. `response_timeout` then goes on
                        # to the next wake — five minutes on one answer means a tool is
                        # stuck, not that the day is over. `day_over` does not: the
                        # clock ran out mid-answer, and nothing after it is counted.
                        runner.loop.cancel(CUT_REASON.get(cut, cut))
                        with anyio.move_on_after(INTERRUPT_S):
                            await client.interrupt()
                        with anyio.move_on_after(DRAIN_S):
                            try:
                                async for message in client.receive_response():
                                    state.record(message)
                            except _Misconfigured:
                                pass
                    timed_out = cut == "response_timeout"
                    state.flush_turn()
                    if state.result_subtype:
                        subtypes.append(state.result_subtype)
                    # §3.3: which session this segment is, so `resume.json` gives the
                    # control arm something to resume FROM and `meta.json.segments`
                    # can name the transcript each half of a restarted day left.
                    if hasattr(day, "note_session"):
                        day.note_session(state.session_id, state.transcript_path)

                    note = day.note_wake(
                        event=event,
                        cost_usd=state.total_cost_usd,
                        context=await self._context(client),
                        turns=state.turn_count,
                        tool_calls=state.mcp_tool_uses,
                        result_subtype=state.result_subtype,
                        wall_s=time.time() - started,
                        extra={"response_timeout": timed_out},
                    )
                    reinject = bool(note.get("reinject_goal"))
                    if note.get("stop"):
                        stop = note["stop"]
                        break
                    if state.result_subtype == "error_max_budget_usd":
                        # §2.6's other half. `max_turns` we deliberately do not depend
                        # on; `max_budget_usd` we do, because it is the SDK's own copy
                        # of the cap the day is already counting towards, and a session
                        # that has hit it will not answer another wake anyway.
                        stop = "budget"
                        break

                    event = await anyio.to_thread.run_sync(day.await_wake)
                    if getattr(event, "kind", "") == "day_over":
                        stop = await self._say_goodnight(client, day, event, state, runner)
                        break
                    await client.query(day.render_wake(event, reinject_goal=reinject))
        except _Misconfigured:
            stop = "misconfigured"
        except Exception as e:
            state.error = f"{type(e).__name__}: {e}"
            stop = stop or "error"

        state.flush_turn()
        if hasattr(day, "note_cost"):
            # The goodnight response is billed after the last wake was recorded.
            day.note_cost(state.total_cost_usd)
        if stop is None:
            stop = getattr(day, "stop_reason", None) or "day_over"

        backend_info = state.backend_info(self, sdk_version, cli_version)
        backend_info["response_subtypes"] = subtypes
        backend_info["max_turns_requested"] = max_turns
        if log is not None:
            log.meta({"backend": backend_info, "stop": stop, "usage": state.usage,
                      "day": day.meta() if hasattr(day, "meta") else {}})
            state.copy_transcript()
        return EpisodeResult(turns=state.turn_count, tool_calls=state.mcp_tool_uses,
                             stop=stop, usage=state.usage or {}, backend=backend_info,
                             wakes=day_wakes(day))

    @asynccontextmanager
    async def _session(self, client_cls: Any, options: Any, state: "_EpisodeState",
                       *, rebuild: Any) -> Any:
        """Open the session, and handle §3.2 step 4's one deterministic refusal.

        `resume_session_at`/`resume_drops_turn` fork the control arm at the last
        COMPLETE turn, because a `SIGKILL` lands mid-response and the transcript can
        end on an assistant `tool_use` with no `tool_result` after it (C11). The CLI
        validates that truncation and refuses it when the discarded range holds
        anything it cannot attribute to the dropped turn — and the SDK documents the
        refusal as **deterministic** (`types.py:2196-2199`).

        So it is retried ONCE, and not with the same request: the truncation is dropped
        and the session is resumed plainly. If that fails too the exception is raised
        and `_run_day` records the day as `error` — §3.2's rule is that the control
        arm's failure is recorded as `resume_failed` and the files arm is judged on its
        own, and a control arm that takes the experiment down with it is worth less
        than no control arm.
        """
        try:
            client = client_cls(options=options)
            await client.connect()
        except Exception as exc:  # noqa: BLE001 - narrowed by the text below
            if "Resume rejected by --resume-drops-turn:" not in str(exc):
                raise
            state.resume_drops_turn_rejected = True
            state.resume_session_at_used = None
            client = client_cls(options=rebuild())
            await client.connect()
        try:
            yield client
        finally:
            await client.disconnect()

    async def _one_response(self, client: Any, state: "_EpisodeState", day: Any) -> str | None:
        """Consume one answer. Returns why it was cut short, or `None` if it finished.

        Two deadlines, and they mean different things. `RESPONSE_S` is a hang detector:
        one answer taking five minutes is a tool that will not return, and the day goes
        on without it. The day's own clock is the BENCHMARK: §2.1 defines a day as 1200
        `BodyLoop` ticks, and a response is not allowed to outlive it — otherwise a
        model that keeps calling tools simply gets a longer day than anima2 got, and
        the comparison the whole phase rests on is gone.

        The watchdog is a task rather than a check between messages because the gap
        between two messages is a whole tool call: a 60-second `attack` would overshoot
        the end of the day by a minute, and the point of the clock is that it is the
        clock.
        """
        cut: dict[str, str | None] = {"reason": None}

        async def watchdog() -> None:
            while not day.clock.over() and not day.clock.wall_over():
                await anyio.sleep(DAY_POLL_S)
            cut["reason"] = "day_over"
            scope.cancel()

        with anyio.move_on_after(RESPONSE_S) as clock:
            async with anyio.create_task_group() as tg:
                with anyio.CancelScope() as scope:
                    tg.start_soon(watchdog)
                    try:
                        async for message in client.receive_response():
                            state.record(message)
                            # D20's other half: tell the day WHICH session this is as
                            # soon as it is known, so `resume.json`'s next snapshot
                            # carries it. §8.1's kill lands inside the first response,
                            # and a session id that only reaches the day at the END of
                            # one is a session id §3.2's control arm never sees.
                            state.publish_session(day)
                    except _Misconfigured:
                        cut["reason"] = "misconfigured"
                tg.cancel_scope.cancel()
        if clock.cancelled_caught and cut["reason"] is None:
            cut["reason"] = "response_timeout"
        return cut["reason"]

    async def _say_goodnight(self, client: Any, day: Any, event: Any,
                             state: "_EpisodeState", runner: ToolRunner) -> StopReason:
        """Close the tools, send the last message, and do not wait for an answer (§2.3).

        Bounded rather than fire-and-forget: the transcript should show the message
        landing, and an un-drained response would leave the session's `__aexit__`
        waiting on a model that has nothing left to affect.

        The tools are closed FIRST, and that is not tidiness. Run d-m2 answered its own
        `day_over` message with a `drop_into` that banked 334 gold at tick 203 of a
        200-tick day — a pass earned three ticks after the benchmark ended. The message
        says "nothing you do now is counted"; closing the gate is what makes the
        sentence true instead of a request.
        """
        runner.close("the day is over — nothing you do now reaches the world")
        await client.query(day.render_wake(event))
        with anyio.move_on_after(DAY_OVER_S) as cs:
            try:
                async for message in client.receive_response():
                    state.record(message)
            except _Misconfigured:  # pragma: no cover - init already asserted
                pass
        if cs.cancelled_caught:
            with anyio.move_on_after(INTERRUPT_S):
                await client.interrupt()
        state.flush_turn()
        return (event.data or {}).get("reason") or getattr(day, "stop_reason", None) \
            or "day_over"

    @staticmethod
    async def _context(client: Any) -> dict:
        """`get_context_usage()`, or `{}` on a CLI that has no such request (§2.5)."""
        try:
            with anyio.move_on_after(INTERRUPT_S):
                usage = await client.get_context_usage()
            return dict(usage or {})
        except Exception:  # pragma: no cover - older CLIs, or a session mid-interrupt
            return {}


def day_wakes(day: Any) -> int:
    return int(getattr(day, "wakes", 0) or 0)


def fork_point(session_id: str, *, directory: str | None = None) -> tuple[str | None,
                                                                         str | None]:
    """§3.2 steps 1-3: where to re-open a transcript that was cut off mid-response.

    A `SIGKILL` lands wherever it lands, so the last assistant message in the
    transcript may carry a `tool_use` block whose `tool_result` never arrived. Resuming
    onto that is undefined; §3.2's answer is to fork at the last **complete** turn.

    "Complete" here is mechanical and deliberately conservative: walk back to the last
    `user` message, and keep everything before it. The entry we resume AT is the one
    just before that prompt, and the prompt itself is the turn we declare we are
    dropping — which is exactly the pairing `resume_drops_turn` documents
    (`types.py:2200-2205`: "the last transcript entry of the turn you are keeping" and
    "the prompt UUID of the turn immediately after it").

    Returns `(resume_session_at, resume_drops_turn)`, or `(None, None)` when the
    transcript is unreadable or too short to fork — in which case the caller resumes
    plainly, which is §3.2 step 4's fallback anyway.
    """
    try:
        from claude_agent_sdk import get_session_messages

        messages = get_session_messages(session_id, directory=directory)
    except Exception:  # noqa: BLE001 - a missing transcript is a plain resume
        return (None, None)
    for i in range(len(messages) - 1, 0, -1):
        if getattr(messages[i], "type", "") == "user":
            return (getattr(messages[i - 1], "uuid", None),
                    getattr(messages[i], "uuid", None))
    return (None, None)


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
        #: Which wake the turns being recorded belong to (§2.3). Stays `None` for an
        #: episode, so `turns.jsonl` from the PoC and from a day read the same.
        self.wake_idx: int | None = None
        self.seen_executed = 0
        self.current: TurnRecord | None = None
        self.pending: dict[str, dict[str, Any]] = {}

        self.usage: dict[str, Any] = {}
        self.session_id: str | None = None
        #: What `publish_session` has already told the day, so the per-message call is
        #: a comparison rather than a write (D20).
        self._published_session: str | None = None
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
        #: PHASE2-IMPL §6.3. One entry per `PreCompact`, with its `trigger`. Kept here
        #: as well as forwarded to the controller so that `meta.json.backend` records
        #: it even for an episode, which has no day controller to forward it to.
        self.compact_events: list[dict[str, Any]] = []
        #: §3.2 step 4. Which of the two resume shapes actually opened the session, and
        #: whether the truncating one was refused — a `ProcessError` carrying
        #: `Resume rejected by --resume-drops-turn:` is documented as deterministic
        #: (`types.py:2196-2199`), so it is recorded rather than retried identically.
        self.resume_session_at_used: str | None = None
        self.resume_drops_turn_rejected = False
        #: The `DayController`, so the `PreCompact` hook can reach it. `None` for an
        #: episode. Set before `_options` builds the hook that closes over this state.
        self.day: Any = None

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
            # D20. The session id, at the FIRST message that carries one, rather than
            # only at the `ResultMessage`. §3.2's control arm resumes from the id in
            # `resume.json`, and §8.1's kill predicate fires at tick >=200 with two
            # kills — which B1 measured, five times, to be inside the model's FIRST
            # response (its first wake landed at tick ~750-1000). So the id was recorded
            # once per response and the kill always came first: `--arm resume` refused
            # every live attempt with "the killed process never reached a wake", and the
            # two sections were mutually exclusive as written.
            #
            # This records a fact earlier. It does not change what the model is sent,
            # what the day does, or when anything is billed.
            # `SystemMessage` has two fields, `subtype` and `data` — no `session_id`
            # attribute — so the id lives in the payload. `AssistantMessage` carries one
            # directly (`_on_assistant` below reads it), and between the two the day
            # learns which session it is on the first message of the run rather than on
            # the last message of the first response.
            data = message.data or {}
            self.session_id = data.get("session_id") or self.session_id
            self._check_init(data)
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

    def publish_session(self, day: Any) -> None:
        """Hand the day the session id the moment it changes. Idempotent and cheap."""
        sid = self.session_id
        if not sid or sid == self._published_session:
            return
        self._published_session = sid
        if hasattr(day, "note_session"):
            try:
                day.note_session(sid, self.transcript_path)
            except Exception:  # noqa: BLE001 - a bookkeeping call never ends a day
                pass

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
        # D20. Every assistant message names its session; the `init` system message
        # names it too, in its payload. Reading both is belt and braces for the one
        # fact §3.2's control arm cannot do without.
        self.session_id = getattr(message, "session_id", None) or self.session_id
        mid = message.message_id
        if self.current is None or self.current.message_id != mid:
            self.flush_turn()
            self.turn_count += 1
            self.current = TurnRecord(turn=self.turn_count, message_id=mid,
                                      wake_idx=self.wake_idx)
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

    # -- the run record ------------------------------------------------------

    def backend_info(self, backend: Any, sdk_version: Any, cli_version: Any) -> dict:
        """`meta.json`'s `backend` block. One builder for the episode and the day.

        Not two, because the two runs have to be readable against each other: a
        `session_id`, a `total_cost_usd` or a `rate_limit_events` that appeared in one
        shape and not the other would make a Phase 0 and a Phase 1 record diffable only
        by hand (§9.4).
        """
        return {
            "name": backend.name,
            "model": backend.model,
            "effort": backend.effort,
            "cli_version": cli_version,
            "cli_path": backend.cli_path,
            "sdk_version": sdk_version,
            "session_id": self.session_id,
            "reported_turns": self.reported_turns,
            "terminal_reason": self.terminal_reason,
            "result_subtype": self.result_subtype,
            "permission_denials": self.permission_denials,
            "total_cost_usd": self.total_cost_usd,
            "rate_limit_events": self.rate_limit_events,
            "init_tools": self.init_tools,
            "init_mcp_servers": self.init_mcp_servers,
            "misconfigured_reason": self.misconfigured_reason,
            "error": self.error,
            "transcript_path": self.transcript_path,
            "hook_events": len(self.hook_events),
            "hook_mismatches": self.hook_mismatches,
            # §6.3: the definite count, next to §2.5's guess in `meta.json.day`.
            "compactions_hook": len(self.compact_events),
            "compact_events": self.compact_events[:20],
            # §3.2: which arm this segment ran, on the record rather than in the
            # command line that started it.
            "arm": "resume" if backend.resume else "files",
            "resume": backend.resume,
            "fork_session": bool(backend.fork_session),
            "resume_session_at_used": self.resume_session_at_used,
            "resume_drops_turn_rejected": self.resume_drops_turn_rejected,
            "autocompact": backend.autocompact,
        }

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

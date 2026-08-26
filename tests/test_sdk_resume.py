"""What `resume` does on OUR option set, measured rather than assumed (§3.1, §10).

§3.2 chose the files arm and demoted `resume` to a control. That choice is only worth
anything if the control actually works — a "control arm" that cannot open a session is
not a ceiling, it is a broken experiment — and it only works if it survives the four
things this session does that a plain SDK session does not: `tools=[]`,
`setting_sources=[]`, `strict_mcp_config=True`, and one in-process MCP server whose
exact tool list the init assertion demands back (`llm/claude_sdk.py:627-647`).

So this runs the round trip and writes down what came back. **It asserts the harness,
not the answer.** Three things it does assert, because §3 depends on each:

1. **the init assertion passes on a resumed session.** If it did not, B4-resume would
   come back `misconfigured` and §3.2's control would be measuring our option set
   rather than the transcript.
2. **`fork_session=True` gives a new session id and leaves the original on disk.** §3.2
   forks precisely so the pre-kill transcript survives as evidence.
3. **the resumed session recalls a tool result from before the fork, with no tool.**
   That is what the control arm is FOR — the transcript carrying what our files would
   otherwise have to.

And one thing it measures without asserting: whether `total_cost_usd` accumulates
across a resume. §3.1 says it does not — a session that ended at $0.013079 was resumed
and its first response reported $0.000814 — and `DayController._fold_cost` is written
to be correct either way. Which it actually is belongs in a FILE, next to
`max_turns_finding.json`, so that the sentence `docs/RUNS.md` quotes and the bytes it
came from are one artefact (§2.6's format, followed here on purpose).

Opt in with `ANIMA_SMOKE=1`; skipped otherwise so the default suite stays offline.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import anyio
import pytest

from anima_agent.body.protocols import BankState, Outcome, SensedSnapshot
from anima_agent.llm.claude_sdk import (
    MCP_SERVER_NAME,
    ClaudeSdkBackend,
    _EpisodeState,
    allowed_tool_names,
    fork_point,
)
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.spec import ToolResult, ToolSpec

pytestmark = pytest.mark.skipif(
    os.environ.get("ANIMA_SMOKE") != "1",
    reason="needs the Claude CLI and network; set ANIMA_SMOKE=1",
)

#: Where the finding goes. `docs/RUNS.md` quotes this file rather than a transcript.
FINDING = "resume_finding.json"

#: The number the resumed session has to say back. A word rather than a fact about the
#: world: the point is that it came out of the TRANSCRIPT and not out of a tool, and a
#: model that guessed it would have to guess a random-looking integer.
SECRET = 40617


@dataclass
class FakeLoop:
    tick_s: float = 0.0
    dead: bool = False
    cancels: list = field(default_factory=list)

    def snapshot(self) -> SensedSnapshot:
        return SensedSnapshot(obs={"player": {"serial": 1}}, bank=BankState())

    def submit(self, activity):  # pragma: no cover - unused here
        raise NotImplementedError

    def cancel(self, reason: str) -> None:
        self.cancels.append(reason)

    def stop(self, timeout: float) -> None:
        pass


def _reading(ctx, args) -> ToolResult:
    text = f"the dial reads {SECRET}"
    return ToolResult(ok=True, text=text, outcome=Outcome("done", text))


TOOLS = [ToolSpec(
    name="read_dial",
    description="Read the dial. Returns the number on it.",
    input_schema={"type": "object", "properties": {}, "required": [],
                  "additionalProperties": False},
    run=_reading,
    read_only=True,
)]

SYSTEM = "You are a test harness probe. Use only the provided tools. Be terse."


async def _drain(client, state, seconds: float = 120.0) -> str:
    """One response, recorded, and its assistant text."""
    from claude_agent_sdk import AssistantMessage, TextBlock

    said: list[str] = []
    with anyio.move_on_after(seconds):
        async for message in client.receive_response():
            state.record(message)
            if isinstance(message, AssistantMessage):
                said += [b.text for b in message.content if isinstance(b, TextBlock)]
    state.flush_turn()
    return "\n".join(said)


def test_a_session_of_ours_can_be_resumed_and_forked(tmp_path, monkeypatch):
    """§3.1's measurement, re-run as a test, and §3.2's control arm proven openable."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    log = RunLogger.create(tmp_path, "resume")
    runner = ToolRunner(FakeLoop(), TOOLS, log, None, lambda snap: "[you] probe")
    first = ClaudeSdkBackend(model="claude-opus-5", effort="low")
    state_a = _EpisodeState(runner=runner, log=log, tools=TOOLS, t0=0.0)
    observed: dict = {"a": {}, "b": {}}

    async def session_a() -> None:
        from claude_agent_sdk import ClaudeSDKClient

        options = first._options(SYSTEM, TOOLS, runner, log, state_a, 20)
        async with ClaudeSDKClient(options=options) as client:
            await client.query("Call read_dial once, then reply with just the number.")
            said = await _drain(client, state_a)
            observed["a"] = {
                "session_id": state_a.session_id,
                "result_subtype": state_a.result_subtype,
                "total_cost_usd": state_a.total_cost_usd,
                "init_tools": state_a.init_tools,
                "said": said[-200:],
                "transcript_path": state_a.transcript_path,
                "compactions_hook": len(state_a.compact_events),
            }

    anyio.run(session_a)

    session_id = state_a.session_id
    assert session_id, "no session id came back, so there is nothing to resume"
    assert state_a.init_tools == allowed_tool_names(TOOLS)
    assert log.read_jsonl("tool_calls.jsonl"), "the tool never ran, so nothing was recalled"

    # --- and now the control arm: the same options, plus `resume` + `fork_session` ---
    at, drops = fork_point(session_id, directory=os.getcwd())
    second = ClaudeSdkBackend(model="claude-opus-5", effort="low",
                              resume=session_id, fork_session=True,
                              resume_session_at=at, resume_drops_turn=drops)
    state_b = _EpisodeState(runner=runner, log=log, tools=TOOLS, t0=0.0)
    state_b.resume_session_at_used = at

    async def session_b() -> None:
        from claude_agent_sdk import ClaudeSDKClient

        options = second._options(SYSTEM, TOOLS, runner, log, state_b, 20)
        async with second._session(ClaudeSDKClient, options, state_b, rebuild=(
                lambda: second._options(SYSTEM, TOOLS, runner, log, state_b, 20,
                                        truncate=False))) as client:
            await client.query(
                "Without calling any tool, what number did the dial read? "
                "Reply with just the number.")
            said = await _drain(client, state_b)
            observed["b"] = {
                "session_id": state_b.session_id,
                "result_subtype": state_b.result_subtype,
                "total_cost_usd": state_b.total_cost_usd,
                "init_tools": state_b.init_tools,
                "said": said[-200:],
                "resume_session_at": at,
                "resume_drops_turn": drops,
                "resume_drops_turn_rejected": state_b.resume_drops_turn_rejected,
                "recalled_without_a_tool": str(SECRET) in said,
            }

    anyio.run(session_b)

    # --- the finding, in a file, in `max_turns_finding.json`'s shape -----------------
    costs = [observed["a"].get("total_cost_usd"), observed["b"].get("total_cost_usd")]
    accumulates = _accumulates(costs)
    finding = {
        "sdk_options": ["tools=[]", "setting_sources=[]", "strict_mcp_config=True",
                        "permission_mode=dontAsk", f"mcp_servers={{{MCP_SERVER_NAME}}}"],
        "a": observed["a"],
        "b": observed["b"],
        "same_session_id": observed["a"].get("session_id") == observed["b"].get(
            "session_id"),
        "init_assertion_survived_resume": observed["b"].get("init_tools")
                                          == allowed_tool_names(TOOLS),
        # The sentence RUNS.md quotes. Written by the code that ran the experiment so
        # that the claim and the evidence cannot drift apart (§2.6's format).
        "total_cost_usd_accumulates_across_resume": accumulates,
        "reading": (
            "total_cost_usd CARRIES across a resume — the day's budget would double-count"
            if accumulates else
            "total_cost_usd does NOT carry across a resume — the resumed session bills "
            "from zero, so a restarted day has to seed `spent_usd` from resume.json "
            "(§3.3) and leave `_cost_last` at zero (`controller/resume.py`)"),
    }
    log.write_text(FINDING, json.dumps(finding, indent=2) + "\n")
    print(json.dumps(finding, indent=2))

    # --- what §3 actually depends on -------------------------------------------------
    assert log.path(FINDING).exists()
    assert observed["b"]["session_id"], "the resumed session never reported an id"
    assert observed["b"]["init_tools"] == allowed_tool_names(TOOLS), (
        "the init assertion failed on a resumed session — B4-resume would come back "
        "`misconfigured` and the control arm would be measuring our options, not the "
        "transcript")
    assert not finding["same_session_id"], (
        "fork_session=True must branch, so the pre-kill transcript survives as evidence")
    assert observed["b"]["recalled_without_a_tool"], (
        "the resumed session did not carry the tool result across the fork — that is "
        "the whole of what the control arm is for")


def test_the_fork_point_is_the_last_complete_turn(tmp_path, monkeypatch):
    """§3.2 steps 1-3, and C11's reason for them.

    A `SIGKILL` lands mid-response, so the transcript can end on an assistant
    `tool_use` with no `tool_result` after it. `fork_point` walks back to the last
    `user` prompt and pairs "keep everything before this" with "this is the turn we are
    dropping" — the pairing `resume_drops_turn` documents (`types.py:2200-2205`).
    """
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from claude_agent_sdk import get_session_messages

    log = RunLogger.create(tmp_path, "forkpoint")
    runner = ToolRunner(FakeLoop(), TOOLS, log, None, lambda snap: "[you] probe")
    backend = ClaudeSdkBackend(model="claude-opus-5", effort="low")
    state = _EpisodeState(runner=runner, log=log, tools=TOOLS, t0=0.0)

    async def probe() -> None:
        from claude_agent_sdk import ClaudeSDKClient

        options = backend._options(SYSTEM, TOOLS, runner, log, state, 20)
        async with ClaudeSDKClient(options=options) as client:
            for word in ("ONE", "TWO"):
                await client.query(f"Reply with exactly {word}.")
                await _drain(client, state)

    anyio.run(probe)

    at, drops = fork_point(state.session_id, directory=os.getcwd())
    assert at and drops and at != drops
    messages = get_session_messages(state.session_id, directory=os.getcwd())
    uuids = [m.uuid for m in messages]
    assert uuids.index(at) == uuids.index(drops) - 1
    assert messages[uuids.index(drops)].type == "user", (
        "the dropped turn is a user prompt, per `resume_drops_turn`'s rule of thumb")

    # A session id nobody has heard of forks nowhere, and says so by returning nothing
    # rather than by raising — §3.2 step 4's fallback is a plain resume.
    assert fork_point("00000000-0000-0000-0000-000000000000") == (None, None)


def _accumulates(costs: list) -> bool:
    """Did the resumed session's bill start above where the first one ended?"""
    seen = [c for c in costs if isinstance(c, (int, float))]
    return len(seen) == 2 and seen[1] >= seen[0]

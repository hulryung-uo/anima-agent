"""What `max_turns` actually means, measured rather than assumed (§2.6, §10's table).

The SDK hands `max_turns` to the CLI once, as `--max-turns`, at process start
(`_internal/transport/subprocess_cli.py:600-601`), and the type's docstring says only
"maximum conversational turns before the query stops" (`types.py:2015-2018`). Two
readings survive that sentence and they are not close:

* **per query** — every `client.query()` gets its own allowance, and a day of two
  hundred wakes is two hundred allowances;
* **per session** — the allowance is spent once, and wake 40 of a day comes back
  `error_max_turns` with nothing having gone wrong.

Phase 0 never had to know, because it called `query()` exactly once. A day calls it
every time something happens, so the answer decides whether `max_turns` is a runaway
guard (§2.6's decision) or a live budget that would silently end days.

**This test does not assert which it is.** It runs the experiment §2.6 registered —
`max_turns=2`, three queries, one blocking tool so a turn is actually consumed — and
writes what came back to a file for `docs/RUNS.md` to quote. Asserting the answer would
mean having decided it in advance, which is the thing §2.6 says we have not done. What
it DOES assert is that the harness survives either answer: a response that ends
`error_max_turns` must not end the day, because §2.3's loop goes on to the next wake.

Opt in with `ANIMA_SMOKE=1`; skipped otherwise so the default suite stays offline.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import anyio
import pytest

from anima_agent.body.protocols import BankState, Outcome, SensedSnapshot
from anima_agent.llm.claude_sdk import ClaudeSdkBackend, _EpisodeState
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.spec import ToolResult, ToolSpec

pytestmark = pytest.mark.skipif(
    os.environ.get("ANIMA_SMOKE") != "1",
    reason="needs the Claude CLI and network; set ANIMA_SMOKE=1",
)

#: Deliberately small. Two turns is enough for "answer, then use a tool, then answer",
#: so a session-wide allowance is exhausted inside the first query and a per-query one
#: is not. Anything larger blurs the two readings together.
MAX_TURNS = 2

#: Where the finding goes. `docs/RUNS.md` quotes this file rather than a transcript, so
#: that the sentence in the document and the bytes it came from are one artefact.
FINDING = "max_turns_finding.json"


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


def _ping(ctx, args) -> ToolResult:
    return ToolResult(ok=True, text="pong", outcome=Outcome("done", "pong"))


TOOLS = [ToolSpec(
    name="ping",
    description="Ping the body. Returns pong.",
    input_schema={"type": "object", "properties": {}, "required": [],
                  "additionalProperties": False},
    run=_ping,
    read_only=True,
)]


def test_what_max_turns_counts(tmp_path, monkeypatch):
    """Three queries in one session at `max_turns=2`, and what each one came back as."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    log = RunLogger.create(tmp_path, "maxturns")
    runner = ToolRunner(FakeLoop(), TOOLS, log, None, lambda snap: "[you] probe")
    backend = ClaudeSdkBackend(model="claude-opus-5", effort="low")
    state = _EpisodeState(runner=runner, log=log, tools=TOOLS, t0=0.0)

    prompts = [
        "Call ping once, then reply with exactly ONE.",
        "Call ping once, then reply with exactly TWO.",
        "Call ping once, then reply with exactly THREE.",
    ]
    observed: list[dict] = []

    async def probe() -> None:
        from claude_agent_sdk import ClaudeSDKClient

        options = backend._options(
            "You are a test harness probe. Use only the provided tools. Be terse.",
            TOOLS, runner, log, state, MAX_TURNS)
        async with ClaudeSDKClient(options=options) as client:
            for idx, prompt in enumerate(prompts):
                state.wake_idx = idx
                state.result_subtype = None
                before = state.turn_count
                await client.query(prompt)
                with anyio.move_on_after(120):
                    async for message in client.receive_response():
                        state.record(message)
                state.flush_turn()
                usage = await backend._context(client)
                observed.append({
                    "query": idx,
                    "result_subtype": state.result_subtype,
                    "terminal_reason": state.terminal_reason,
                    "reported_turns": state.reported_turns,
                    "our_turns_this_query": state.turn_count - before,
                    "total_cost_usd": state.total_cost_usd,
                    "context_total_tokens": usage.get("totalTokens"),
                    "context_percentage": usage.get("percentage"),
                })

    anyio.run(probe)

    subtypes = [row["result_subtype"] for row in observed]
    per_query = all(s != "error_max_turns" for s in subtypes[1:])
    finding = {
        "max_turns": MAX_TURNS,
        "queries": len(prompts),
        "observed": observed,
        # The sentence RUNS.md quotes. Written by the code that ran the experiment so
        # that the claim and the evidence cannot drift apart.
        "reading": ("per query — a second and third query at max_turns=2 ran normally"
                    if per_query else
                    "per session — the allowance is spent once and later queries come "
                    "back error_max_turns"),
        "cost_usd_is_cumulative": _monotonic([r["total_cost_usd"] for r in observed]),
        "tool_calls": len(log.read_jsonl("tool_calls.jsonl")),
    }
    log.write_text(FINDING, json.dumps(finding, indent=2) + "\n")
    print(json.dumps(finding, indent=2))

    assert len(observed) == 3, "the session did not survive three queries"
    # Whichever reading is true, `turns.jsonl` has to be readable BY WAKE, because that
    # is how §2.3 asks a day of two hundred rows to be read back.
    turns = log.read_jsonl("turns.jsonl")
    assert turns and {t["wake_idx"] for t in turns} <= {0, 1, 2}
    assert log.path(FINDING).exists()


def _monotonic(values: list) -> bool:
    """Does `total_cost_usd` grow across responses (cumulative) or restart (per call)?

    §2.7's ladder reads this number, and `DayController._fold_cost` is written to be
    correct under both — but which one it actually is belongs in the record.
    """
    seen = [v for v in values if isinstance(v, (int, float))]
    return all(b >= a for a, b in zip(seen, seen[1:])) if len(seen) > 1 else False

"""ToolRunner.dispatch: order, schema rejections, report attachment, logging, lock.

POC-IMPL §9.1/§9.4. No body, no SDK: a fake LoopLike and fake tools.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

import pytest

from anima_agent.body.protocols import BankState, LoopDead, Outcome, SensedSnapshot
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.spec import SERIAL_SCHEMA, ToolResult, ToolSpec


@dataclass
class FakeLoop:
    """Minimal LoopLike: snapshot() returns whatever the test staged."""

    tick_s: float = 0.0
    dead: bool = False
    obs: dict = field(default_factory=lambda: {"player": {"serial": 1}, "items": [], "terrain": {"walk": "..."}})
    journal: tuple = ()
    cancels: list = field(default_factory=list)

    def snapshot(self) -> SensedSnapshot:
        return SensedSnapshot(obs=dict(self.obs), bank=BankState(), journal=self.journal)

    def submit(self, activity):  # pragma: no cover - tools here do not use it
        raise NotImplementedError

    def cancel(self, reason: str) -> None:
        self.cancels.append(reason)

    def stop(self, timeout: float) -> None:
        pass


@dataclass
class FakeVerdict:
    passed: bool
    banked: int


def make_runner(tmp_path, tools, judge=None, report_fn=None, loop=None):
    loop = loop or FakeLoop()
    log = RunLogger(tmp_path / "mock_bank-20260825-120000")
    runner = ToolRunner(loop, tools, log, judge, report_fn)
    return runner, loop, log


def echo_tool(name="look", text="ok", read_only=True, run=None):
    return ToolSpec(
        name=name,
        description=f"{name} description",
        input_schema={
            "type": "object",
            "properties": {"serial": SERIAL_SCHEMA},
            "required": [],
            "additionalProperties": False,
        },
        run=run or (lambda ctx, args: ToolResult(ok=True, text=text, outcome=Outcome("done", text))),
        read_only=read_only,
    )


def test_dispatch_captures_before_state_and_judges_after(tmp_path):
    seen = {}

    def run(ctx, args):
        # Mutate the world the way a real tool would, so before/after differ.
        ctx.loop.obs = {"player": {"serial": 1}, "items": [{"serial": 2048}]}
        seen["args"] = args
        return ToolResult(ok=True, text="lifted 0x0800", outcome=Outcome("done", "lifted"))

    def judge(obs):
        return FakeVerdict(passed=bool(obs.get("items")), banked=250 if obs.get("items") else 0)

    runner, loop, log = make_runner(
        tmp_path, [echo_tool("pick_up", run=run)], judge=judge, report_fn=lambda snap: "[you] Anima"
    )
    result = runner.dispatch("pick_up", {"serial": "0x0800"})

    assert result.ok is True
    assert seen["args"] == {"serial": "0x0800"}
    (row,) = log.read_jsonl("tool_calls.jsonl")
    assert row["tool_name"] == "pick_up"
    assert row["tool_call_idx"] == 0
    assert row["tool_input"] == {"serial": "0x0800"}
    # obs_before is the pre-run observation, whitelisted (no terrain).
    assert row["obs_before"] == {"player": {"serial": 1}, "items": []}
    assert "terrain" not in row["obs_before"]
    assert row["report_before"] is None  # first call
    assert row["ok"] is True
    assert row["outcome_kind"] == "done"
    # The judge runs on the observation *after* the tool.
    assert row["judge_value_after"] == 250
    assert row["judge_passed_after"] is True
    assert row["duration_ms"] >= 0
    assert row["run_id"] == "mock_bank-20260825-120000"


def test_report_is_attached_once_and_becomes_the_next_report_before(tmp_path):
    reports = iter(["[you] report A", "[you] report B"])
    runner, loop, log = make_runner(tmp_path, [echo_tool("look")], report_fn=lambda snap: next(reports))

    first = runner.dispatch("look", {})
    assert first.text == "ok\n\n[you] report A"
    assert runner.last_report_text == "[you] report A"

    second = runner.dispatch("look", {})
    assert second.text == "ok\n\n[you] report B"

    rows = log.read_jsonl("tool_calls.jsonl")
    assert rows[0]["report_before"] is None
    assert rows[1]["report_before"] == "[you] report A"
    # The result text logged is the one the model saw, report included.
    assert rows[0]["result_text"] == "ok\n\n[you] report A"


def test_schema_rejection_uses_the_sdk_wording(tmp_path):
    spec = ToolSpec(
        name="walk",
        description="walk",
        input_schema={
            "type": "object",
            "properties": {"dir": {"type": "integer", "minimum": 0, "maximum": 7}},
            "required": ["dir"],
            "additionalProperties": False,
        },
        run=lambda ctx, args: ToolResult(ok=True, text="moved"),
    )
    runner, loop, log = make_runner(tmp_path, [spec], report_fn=lambda snap: "[you] report")

    result = runner.dispatch("walk", {"dir": 9})
    assert result.ok is False
    assert result.outcome.kind == "schema_rejected"
    assert result.text.startswith("Input validation error: ")
    # No report is attached to a rejection — the model saw none.
    assert "[you] report" not in result.text
    assert runner.last_report_text is None

    (row,) = log.read_jsonl("tool_calls.jsonl")
    assert row["outcome_kind"] == "schema_rejected"
    assert row["ok"] is False
    assert row["obs_before"] is None


def test_unknown_and_ungated_tools_are_refused(tmp_path):
    runner, loop, log = make_runner(tmp_path, [echo_tool("look"), echo_tool("walk")])

    assert runner.dispatch("teleport", {}).text == "Tool 'teleport' not found"

    runner.set_exposed(["look"])
    assert runner.exposed_names == ["look"]
    assert runner.dispatch("walk", {}).ok is False
    assert runner.dispatch("look", {}).ok is True

    runner.set_exposed(None)
    assert runner.dispatch("walk", {}).ok is True


def test_body_exceptions_become_body_error_not_a_crash(tmp_path):
    def boom(ctx, args):
        raise LoopDead("loop died: bridge closed")

    runner, loop, log = make_runner(tmp_path, [echo_tool("walk_to", run=boom)])
    result = runner.dispatch("walk_to", {})
    assert result.ok is False
    assert result.outcome.kind == "body_error"
    assert "bridge closed" in result.text
    assert log.read_jsonl("tool_calls.jsonl")[0]["outcome_kind"] == "body_error"


def test_journal_during_is_captured_from_the_sensed_ring(tmp_path):
    def run(ctx, args):
        ctx.loop.journal = ctx.loop.journal + ((2.0, "Anima: Bank container has 0 items, 0 stones"),)
        return ToolResult(ok=True, text="selected [1]", outcome=Outcome("done", "selected"))

    loop = FakeLoop(journal=((1.0, "older line"),))
    runner, loop, log = make_runner(tmp_path, [echo_tool("popup_select", run=run)], loop=loop)
    runner.dispatch("popup_select", {})

    (row,) = log.read_jsonl("tool_calls.jsonl")
    assert row["journal_during"] == ["Anima: Bank container has 0 items, 0 stones"]


def test_dispatch_is_serialized_by_the_lock(tmp_path):
    trace = []

    def run(ctx, args):
        trace.append(("enter", args["serial"]))
        time.sleep(0.05)
        trace.append(("exit", args["serial"]))
        return ToolResult(ok=True, text="done", outcome=Outcome("done", "done"))

    runner, loop, log = make_runner(tmp_path, [echo_tool("use", run=run)])

    threads = [
        threading.Thread(target=runner.dispatch, args=("use", {"serial": s}))
        for s in ("0x0001", "0x0002", "0x0003")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Never interleaved: every enter is immediately followed by its own exit.
    assert len(trace) == 6
    for i in range(0, 6, 2):
        assert trace[i][0] == "enter" and trace[i + 1] == ("exit", trace[i][1])
    # And the indices are handed out in execution order.
    assert [r["tool_call_idx"] for r in log.read_jsonl("tool_calls.jsonl")] == [0, 1, 2]


def test_record_schema_rejection_supplements_a_row_for_the_backend(tmp_path):
    runner, loop, log = make_runner(tmp_path, [echo_tool("look")], report_fn=lambda snap: "[you] r")
    runner.dispatch("look", {})
    idx = runner.record_schema_rejection("pick_up", {"serial": 2048}, "Input validation error: 2048 is not of type 'string'")

    rows = log.read_jsonl("tool_calls.jsonl")
    assert idx == 1
    assert rows[1]["tool_call_idx"] == 1
    assert rows[1]["outcome_kind"] == "schema_rejected"
    assert rows[1]["ok"] is False
    # report_before is the report the model actually had in hand.
    assert rows[1]["report_before"] == "[you] r"
    assert runner.executed == 1


def test_a_broken_judge_does_not_fail_the_tool(tmp_path):
    def judge(obs):
        raise RuntimeError("obsview blew up")

    runner, loop, log = make_runner(tmp_path, [echo_tool("look")], judge=judge)
    assert runner.dispatch("look", {}).ok is True
    row = log.read_jsonl("tool_calls.jsonl")[0]
    assert row["judge_value_after"] is None and row["judge_passed_after"] is None


@pytest.mark.parametrize("args", [None, {}])
def test_dispatch_accepts_missing_args(tmp_path, args):
    runner, loop, log = make_runner(tmp_path, [echo_tool("look")])
    assert runner.dispatch("look", args).ok is True


# --- D9: one call, one row (PHASE2-IMPL §11's P2-F, found by the B5 sweep) ------------

def _rows(log):
    import json
    path = log.tool_calls_path
    if not path.exists():
        return []
    return [json.loads(t) for t in path.read_text().splitlines() if t.strip()]


def test_a_call_after_the_day_is_over_writes_exactly_one_row(tmp_path):
    """D9. `executed` is the backend's "did the runner already write this row?".

    `ToolRunner.close()` writes a `refused` row and used not to move the counter, so
    `llm/claude_sdk.py:_on_tool_result` concluded the SDK had rejected the input before
    any handler ran and wrote a SECOND row — `schema_rejected` — for the same
    `tool_use_id`. Found in the B5 sweep, where a probe that kept calling after the
    clock ran out reported six tool calls and had made three.

    It matters beyond the count: B6's entire pass condition is `tool_calls(D2) <=
    tool_calls(D1)`, and a day whose model talked past the end of the clock would have
    had its calls silently doubled on one side of that comparison.
    """
    from anima_agent.body.loop import BodyLoop
    from anima_agent.body.sensed import SensedBody
    from anima_agent.runlog import RunLogger
    from anima_agent.scenarios.mock_bank import MOCK_BANK
    from anima_agent.tools.runner import ToolRunner
    from anima_agent.tools.v0 import TOOLS_V0

    loop = BodyLoop(SensedBody(MOCK_BANK.make_body(), tick_s=0), tick_s=0)
    loop.start()
    assert loop.wait_ready(5)
    try:
        log = RunLogger(tmp_path / "run")
        runner = ToolRunner(loop, TOOLS_V0, log, None, None)
        runner.dispatch("look", {})
        before = runner.executed

        runner.close("the day is over — nothing you do now reaches the world")
        result = runner.dispatch("look", {})

        assert result.outcome.kind == "refused"
        assert runner.executed == before + 1, (
            "the row was written here, so the backend must not write a second one")
        rows = _rows(log)
        assert len(rows) == 2
        assert [r["outcome_kind"] for r in rows] == [None, "refused"] or \
               rows[-1]["outcome_kind"] == "refused"
        assert "schema_rejected" not in [r["outcome_kind"] for r in rows]
    finally:
        loop.stop(5)


def test_arguments_this_runner_rejected_itself_write_exactly_one_row(tmp_path):
    """D9's other half: `_reject` writes the row, so the counter moves there too.

    And the counter is deliberately NOT moved inside `record_schema_rejection`, which
    the backend calls for the case where no row exists at all — moving it there would
    make the next real tool result skip its own row instead.
    """
    from anima_agent.body.loop import BodyLoop
    from anima_agent.body.sensed import SensedBody
    from anima_agent.runlog import RunLogger
    from anima_agent.scenarios.mock_bank import MOCK_BANK
    from anima_agent.tools.runner import ToolRunner
    from anima_agent.tools.v0 import TOOLS_V0

    loop = BodyLoop(SensedBody(MOCK_BANK.make_body(), tick_s=0), tick_s=0)
    loop.start()
    assert loop.wait_ready(5)
    try:
        log = RunLogger(tmp_path / "run")
        runner = ToolRunner(loop, TOOLS_V0, log, None, None)

        before = runner.executed
        result = runner.dispatch("walk", {"dir": "north"})   # dir must be an integer
        assert result.outcome.kind == "schema_rejected"
        assert runner.executed == before + 1
        assert len(_rows(log)) == 1

        # The backend's own door, for the rejection the SDK made before we saw it.
        seen = runner.executed
        runner.record_schema_rejection("walk", {"dir": 99}, "Input validation error")
        assert runner.executed == seen, (
            "the backend writes this row and then decides for itself; bumping the "
            "counter here would cost the NEXT call its row")
        assert len(_rows(log)) == 2
    finally:
        loop.stop(5)

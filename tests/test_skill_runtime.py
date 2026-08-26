"""The sandbox: four caps, a reflex that cannot be swallowed, and a kind nobody chose.

§2.4 and §2.6, and the three registered defects the (c) pass found (§13 C13, C14, C15).
Every test here drives `compile_skill(...).run(ctx, args)` — the same call
`ToolRunner._run_locked` makes — against SCRIPTED primitives, because the properties
being asserted are about the runtime and not about the world. The scripting is a
`dataclasses.replace` on the real `ToolSpec`s, so the NAMES the checker sees are the
real nineteen and no test here can pass against a namespace the real one would refuse.

The one thing this file cannot test by running it is §12 R3's deadlock, and it does not
try: `ToolRunner._lock` is a plain `threading.Lock` and a test that reached it would
hang the suite rather than fail it. The guarantee is structural instead — `dispatch` is
not a name in the namespace — and `test_a_skill_cannot_call_dispatch` asserts that the
CHECKER refuses it, which is where the defect is caught.
"""

from __future__ import annotations

import dataclasses
import json
import time
import types

import pytest

from anima_agent.body.protocols import LoopDead, Outcome, SensedSnapshot
from anima_agent.skills import CheckError, check, runtime
from anima_agent.skills.runtime import (
    SKILL_CALL_CAP,
    SKILL_DATA_MAX,
    SKILL_LOOP_CAP,
    SKILL_TICK_CAP,
)
from anima_agent.skills.spec import SkillArg, SkillMeta, compile_skill
from anima_agent.tools.spec import ToolCtx, ToolResult
from anima_agent.tools.v3 import TOOLS_V3


# --- a world that does exactly what a test says ---------------------------------------

class FakeLoop:
    """A loop with a clock a test winds by hand and a `record_action` it counts."""

    def __init__(self, tick_s: float = 0.4) -> None:
        self.tick_s = tick_s
        self.dead = False
        self.sensed = types.SimpleNamespace(observes=0, turn=0)
        self.recorded: list[tuple] = []

    def snapshot(self):
        return SensedSnapshot(obs=None)

    def record_action(self, tool, args, kind, text, idx):
        self.recorded.append((tool, kind))


class FakeRunner:
    """The two facts `SkillRun` reads off a `ToolRunner` and nothing else."""

    def __init__(self, tool_call_idx: int = 4) -> None:
        self.tool_call_idx = tool_call_idx
        self.last_report_text = "[you] hp 150/150"
        self._closed_reason: str | None = None


class Log:
    """A `RunLogger` stand-in that keeps `skill_steps.jsonl` in memory."""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def append_jsonl(self, name: str, row: dict) -> dict:
        assert name == "skill_steps.jsonl"
        self.rows.append(dict(row))
        return row


class Script:
    """What each primitive call does, in order, plus what it costs."""

    def __init__(self, kinds=("done",), ticks: int = 0, sleep: float = 0.0) -> None:
        self.kinds = list(kinds)
        self.ticks = ticks
        self.sleep = sleep
        self.calls: list[tuple[str, dict]] = []

    def outcome_for(self, n: int) -> str:
        return self.kinds[min(n, len(self.kinds) - 1)]


@pytest.fixture
def sandbox(monkeypatch):
    """Compile a skill against scripted primitives and run it. Returns the result."""

    def make(source: str, *, args=None, script=None, loop=None, runner=None,
             log=None, meta=None):
        script = script or Script()
        loop = loop or FakeLoop()
        runner = runner if runner is not None else FakeRunner()
        log = log if log is not None else Log()

        def scripted(spec):
            def run(ctx, tool_args):
                n = len(script.calls)
                script.calls.append((spec.name, dict(tool_args)))
                loop.sensed.observes += script.ticks
                if script.sleep:
                    time.sleep(script.sleep)
                kind = script.outcome_for(n)
                text = f"{spec.name} says {kind}"
                return ToolResult(ok=kind not in ("schema_rejected", "body_error"),
                                  text=text, outcome=Outcome(kind, text))
            return dataclasses.replace(spec, run=run)

        specs = tuple(scripted(s) for s in runtime.ACTION_SPECS)
        monkeypatch.setattr(runtime, "ACTION_SPECS", specs)

        declared = meta or SkillMeta(name="probe", description="a scripted skill")
        spec = compile_skill(source, declared)
        assert not isinstance(spec, CheckError), getattr(spec, "sentence", spec)

        ctx = ToolCtx(loop=loop, sensed_snapshot_fn=loop.snapshot,
                      report_fn=lambda _s: "", log=log, judge=None)
        previous = runtime.bind(runtime.SkillEnv(runner=runner, log=log))
        try:
            result = spec.run(ctx, args or {})
        finally:
            runtime.bind(previous)
        return types.SimpleNamespace(result=result, script=script, loop=loop,
                                     log=log, runner=runner, spec=spec)

    return make


def body(*lines: str, name: str = "probe", args: str = "") -> str:
    return f"def {name}({args}):\n" + "\n".join(f"    {ln}" for ln in lines)


# =====================================================================================
# §2.4 — the four caps, each ending as `timeout`
# =====================================================================================

def test_the_call_cap_ends_the_skill_as_a_timeout(sandbox):
    out = sandbox(body("n = 0",
                       "while n < 1000:",
                       "    n = n + 1",
                       "    look()",
                       "return {'n': n}"))
    assert out.result.outcome.kind == "timeout"
    assert len(out.script.calls) == SKILL_CALL_CAP
    assert "primitive calls is the cap" in out.result.text


def test_the_tick_cap_ends_the_skill_as_a_timeout(sandbox):
    """150 ticks is 60s at the shard's 0.4s pump — `WALK_TO_DEADLINE_S`, the most
    generous deadline any of our tools has."""
    script = Script(ticks=SKILL_TICK_CAP // 2)
    out = sandbox(body("n = 0",
                       "while n < 1000:",
                       "    n = n + 1",
                       "    look()",
                       "return {'n': n}"), script=script)
    assert out.result.outcome.kind == "timeout"
    # Two, not three: the loop guard checks the clock at the top of every iteration,
    # so the cap is reached before the third `look` is even reached — which is the
    # arrangement that makes a loop calling nothing at all stoppable too.
    assert len(out.script.calls) == 2
    assert "ticks is the cap" in out.result.text


def test_the_loop_cap_ends_the_skill_as_a_timeout(sandbox):
    """A loop that calls no primitive at all still stops — the guard is in the loop
    body, not in the primitive gate, which is the only place it could catch this."""
    out = sandbox(body("n = 0",
                       "while n < 100000:",
                       "    n = n + 1",
                       "return {'n': n}"))
    assert out.result.outcome.kind == "timeout"
    assert "iterations of one loop is the cap" in out.result.text
    assert out.script.calls == []


def test_two_sequential_loops_each_get_their_own_budget(sandbox):
    """§2.4's cap is on any ONE loop. Two loops of `SKILL_LOOP_CAP` are not the
    runaway a single loop of twice that is, and a shared counter could not tell them
    apart."""
    n = SKILL_LOOP_CAP - 1
    out = sandbox(body("a = 0", f"while a < {n}:", "    a = a + 1",
                       "b = 0", f"while b < {n}:", "    b = b + 1",
                       "return {'a': a, 'b': b}"))
    assert out.result.outcome.kind == "no_change"
    assert out.result.data == {"a": n, "b": n}


def test_the_wall_clock_cap_backs_the_tick_cap_up(sandbox, monkeypatch):
    """For the window in which the body is not pumping at all — a stalled bridge —
    and no tick ever arrives to be counted."""
    monkeypatch.setattr(runtime, "SKILL_WALL_S", 0.01)
    out = sandbox(body("n = 0", "while n < 1000:", "    n = n + 1", "    look()",
                       "return {'n': n}"),
                  script=Script(sleep=0.02))
    assert out.result.outcome.kind == "timeout"
    assert "wall clock is the cap" in out.result.text
    assert len(out.script.calls) == 1


def test_a_cap_is_a_result_and_not_an_error(sandbox):
    """`ok=False` stays reserved for `schema_rejected` and `body_error`
    (POC-IMPL §7) — a cap is information about how the run went."""
    out = sandbox(body("n = 0", "while n < 100000:", "    n = n + 1", "return {}"))
    assert out.result.ok is True


# =====================================================================================
# §13 C13 — a reflex cannot be swallowed
# =====================================================================================

INTERRUPT_AND_CARRY_ON = body(
    "seen = []",
    "for i in range(5):",
    "    r = look()",
    "    seen = seen + [r.kind]",
    "return {'seen': seen}")


def test_interrupted_ends_the_frame_immediately(sandbox):
    """The skill asked for five `look`s. The second came back `interrupted`, and the
    remaining three never went out — the body belongs to a reflex now, and the
    statements still in that frame were written against a world that has moved."""
    out = sandbox(INTERRUPT_AND_CARRY_ON,
                  script=Script(kinds=("done", "interrupted", "done")))
    assert len(out.script.calls) == 2
    assert out.result.outcome.kind == "interrupted"
    assert "a reflex took the body" in out.result.text


def test_a_skill_that_ignores_interrupted_still_cannot_swallow_it(sandbox):
    """§2.6's example checks `r.kind == "interrupted"` and returns; this one does not,
    and gets exactly the same treatment. That is the point of C13 — the guarantee is
    the runtime's and never the skill author's."""
    out = sandbox(body("for i in range(5):", "    look()", "return {'done': True}"),
                  script=Script(kinds=("interrupted",)))
    assert len(out.script.calls) == 1
    assert out.result.outcome.kind == "interrupted"


# =====================================================================================
# §13 C14 — the day can end while a skill is inside it
# =====================================================================================

def test_a_primitive_does_not_go_out_after_the_day_closed(sandbox):
    """`ToolRunner.close()` guards the ENTRANCE to dispatch, and a skill is already
    past it. Run d-m2 landed 334 gold in a bank box on tick 203 of a 200-tick day
    through exactly this hole, so §2.4 makes `_closed_reason` the FIRST of the four
    checks before every primitive."""
    runner = FakeRunner()
    calls = {"n": 0}

    class Closing(Script):
        def outcome_for(self, n):
            calls["n"] += 1
            if calls["n"] == 2:
                runner._closed_reason = "the day is over"
            return "done"

    out = sandbox(body("for i in range(6):", "    look()", "return {'i': 6}"),
                  script=Closing(), runner=runner)
    assert len(out.script.calls) == 2, "a third primitive reached the body"
    assert "the day is over" in out.result.text


def test_a_skill_started_after_the_close_does_nothing_at_all(sandbox):
    runner = FakeRunner()
    runner._closed_reason = "the day is over"
    out = sandbox(body("look()", "return {'ran': True}"), runner=runner)
    assert out.script.calls == []
    assert out.result.outcome.kind == "no_change"
    assert "the day is over" in out.result.text


def test_a_dead_loop_is_a_body_error(sandbox):
    loop = FakeLoop()
    loop.dead = True
    out = sandbox(body("look()", "return {}"), loop=loop)
    assert out.result.ok is False
    assert out.result.outcome.kind == "body_error"
    assert LoopDead  # named so the import above is the thing being tested


# =====================================================================================
# §2.6 — the four rules for `kind`, and the skill's inability to choose it
# =====================================================================================

@pytest.mark.parametrize("kinds,expected", [
    (("done", "done"), "done"),
    (("blocked", "done"), "done"),          # one `done` anywhere wins
    (("blocked", "blocked"), "blocked"),    # otherwise the last one
    (("done", "refused"), "done"),
    (("refused", "refused"), "refused"),
])
def test_the_kind_comes_from_the_primitives(sandbox, kinds, expected):
    out = sandbox(body("look()", "look()", "return {'said': 'i succeeded'}"),
                  script=Script(kinds=kinds))
    assert out.result.outcome.kind == expected


def test_a_skill_that_calls_nothing_is_no_change(sandbox):
    out = sandbox(body("return {'claim': 'i banked everything'}"))
    assert out.result.outcome.kind == "no_change"
    assert out.script.calls == []


def test_a_skill_cannot_declare_its_own_success(sandbox):
    """PLAN §1's failure class (c) — "가짜 성공/실패" — as a property. Whatever the
    dictionary says, `kind` is the primitives'."""
    out = sandbox(body("look()", "return {'kind': 'done', 'ok': True}"),
                  script=Script(kinds=("blocked",)))
    assert out.result.outcome.kind == "blocked"
    assert out.result.data == {"kind": "done", "ok": True}


def test_the_data_is_the_returned_dictionary_and_the_text_carries_the_trace(sandbox):
    """§13 C12: one line for `[last actions]`, and the step-by-step trace under it."""
    out = sandbox(body("for i in range(3):", "    look()", "return {'looks': 3}"))
    lines = out.result.text.splitlines()
    assert len(lines) == 4
    assert lines[0].startswith("looks 3 (look ×3, all done) in ")
    assert lines[1].strip().startswith("1. look()")
    assert lines[3].strip().startswith("3. look()")


def test_only_the_skill_lands_in_last_actions(sandbox):
    """Seven primitives inside one skill would push the other four slots out of a
    five-slot ring (`tools/v0.py:273-302`). The primitives are given a loop with
    nothing to record with; the skill's own `_recording` wrapper puts the one line."""
    out = sandbox(body("for i in range(4):", "    look()", "return {}"))
    assert out.loop.recorded == [("probe", "done")]


def test_a_return_that_is_not_a_dictionary_is_recorded_as_such(sandbox):
    out = sandbox(body("look()", "return 7"))
    assert out.result.data == {}
    assert "not a dictionary" in out.result.text


def test_a_two_kilobyte_return_is_truncated_and_says_so(sandbox):
    out = sandbox(body("big = [i for i in range(4000)]",
                       "return {'big': big, 'small': 1}"))
    encoded = json.dumps(out.result.data)
    assert len(encoded.encode()) <= SKILL_DATA_MAX
    assert out.result.data["truncated"]["dropped"] == ["big"]
    assert out.result.data["small"] == 1


# =====================================================================================
# §9.1 — the row a step leaves behind
# =====================================================================================

def test_every_primitive_writes_a_skill_steps_row_immediately(sandbox):
    """§13 C15: `tool_calls.jsonl`'s row is written after `spec.run` returns, so a
    `SIGKILL` inside a skill leaves no trace of it at all. These are appended as they
    happen, which is what a B4-style restart reads."""
    out = sandbox(body("for i in range(3):", "    look()", "return {}"))
    assert len(out.log.rows) == 3
    for i, row in enumerate(out.log.rows):
        assert row["skill"] == "probe" and row["skill_version"] == 1
        assert row["step_idx"] == i
        assert row["tool_name"] == "look"
        assert row["report_before"] == "[you] hp 150/150"


def test_a_step_row_points_at_its_parent_tool_call(sandbox):
    """`_run_locked` bumps `tool_call_idx` and THEN calls `spec.run`, so the skill's
    own row index is one behind the counter while it runs. That index is the join."""
    out = sandbox(body("look()", "return {}"), runner=FakeRunner(tool_call_idx=9))
    assert out.log.rows[0]["skill_call_idx"] == 8


def test_a_step_row_has_the_tool_call_columns_plus_four(sandbox):
    """Task contract 3 (§11): this column set is B's and `scripts/distill.py` depends
    on it. A superset of `tool_calls.jsonl`'s, never a different shape."""
    out = sandbox(body("look()", "return {}"))
    row = out.log.rows[0]
    for column in ("obs_before", "report_before", "tool_name", "tool_input",
                   "result_text", "ok", "outcome_kind", "judge_value_after",
                   "judge_passed_after", "duration_ms", "journal_during",
                   "tool_call_idx"):
        assert column in row, column
    for column in ("skill", "skill_version", "skill_call_idx", "step_idx"):
        assert column in row, column


def test_the_steps_interleave_back_onto_the_tool_calls():
    """§9.1's join, without a run: the parent sorts before its own children and a row
    the model made keeps `by == "model"` and `skill_call_idx == None`."""
    from anima_agent.skills.steps import interleave
    tool_calls = [{"tool_call_idx": 0, "tool_name": "look"},
                  {"tool_call_idx": 1, "tool_name": "gear_up"},
                  {"tool_call_idx": 2, "tool_name": "wait"}]
    steps = [{"skill": "gear_up", "skill_version": 2, "skill_call_idx": 1,
              "step_idx": i, "tool_name": "equip"} for i in range(3)]
    rows = interleave(tool_calls, steps)
    assert [r["tool_name"] for r in rows] == [
        "look", "gear_up", "equip", "equip", "equip", "wait"]
    assert [r["by"] for r in rows] == [
        "model", "model", "skill:gear_up@2", "skill:gear_up@2", "skill:gear_up@2",
        "model"]
    assert [r["skill_call_idx"] for r in rows] == [None, None, 1, 1, 1, None]


# =====================================================================================
# §12 R3 — the re-entrancy the checker catches
# =====================================================================================

def test_a_skill_cannot_call_dispatch():
    """The D-1 regression. `ToolRunner._lock` is a plain `threading.Lock` around the
    whole of `_run_locked`, so a re-entrant `dispatch` deadlocks — and an `RLock` is
    not the fix, because a re-entrant dispatch would consume `tool_call_idx` values and
    break the join rule (`llm/claude_sdk.py:907`) that the replay, check (b) and
    `pairs.jsonl` all stand on. It is caught in the checker instead."""
    for attempt in ("dispatch('look', {})",
                    "runner.dispatch('look', {})",
                    "ctx.loop.submit(1)"):
        result = check(body(attempt, "return {}"))
        assert not result.ok
        assert result.rule in ("unknown-name", "attribute-whitelist")
        assert result.rule in result.sentence


def test_the_scripted_primitives_are_the_real_nineteen():
    """A guard on this file itself: the scripting replaces `run`, never a name."""
    assert {s.name for s in runtime.ACTION_SPECS} <= {s.name for s in TOOLS_V3}
    assert len(runtime.ACTION_SPECS) == 19


def test_the_arguments_a_skill_declares_reach_the_function(sandbox):
    meta = SkillMeta(name="probe", description="x",
                     args=(SkillArg("serial", "serial"), SkillArg("n", "integer")))
    out = sandbox(body("return {'serial': serial, 'n': n}", args="serial, n"),
                  args={"serial": "0x0000000A", "n": 3}, meta=meta)
    assert out.result.data == {"serial": "0x0000000A", "n": 3}


def test_a_serial_read_out_of_the_world_is_coerced_for_the_tool_schema(sandbox):
    """`pack()` hands a skill the NUMBER and `equip`'s schema wants `"0x40000010"`
    (POC-IMPL D19). The coercion is driven by the tool's own schema, so it cannot
    drift away from a list of argument names."""
    out = sandbox(body("r = equip(serial=2048, layer=None)", "return {'kind': r.kind}"))
    assert out.script.calls[0][1]["serial"] == "2048"


def test_an_argument_the_tool_does_not_have_is_a_schema_rejection_not_a_crash(sandbox):
    out = sandbox(body("r = look(nonsense=1)", "return {'kind': r.kind}"))
    assert out.result.data["kind"] == "schema_rejected"
    assert out.script.calls == []

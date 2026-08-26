"""Stage 1 of §4's ladder — the same world three times, against a `MockBody`.

    | stage | where | what judges | cost |
    |---|---|---|---|
    | **1. unit** | `MockBody`/`CombatMockBody` | the task's success predicate | ~0 |
    | 2. live gate | the shard, a staged pocket, briefly | the same predicate + alive | ~$0.3 |
    | 3. fitness kernel | the gate's own trajectory | a score the agent cannot touch | 0 |

This module is the first row. `scripts/skill_gate.py` is the other two, and it calls
this one first: **each stage only ever looks at what the stage before it passed.**

**Three verdicts, and they are `Verdict3`'s vocabulary** (`scenarios/probe.py`) rather
than a fourth spelling of the same idea:

- `passed` — the predicate is true **and** at least one primitive ran.
- `failed` — the predicate is false.
- `stalled` — no primitive ran at all. **It does not count as a pass**, and it is not a
  failure of the world either. C11 found this hole in B5's negative predicates and a
  skill falls into it far more easily than a model does: one empty `for` is enough.

**Three runs of the same world, and 3/3 or it has not passed.** The mock is free, and
`CombatMockBody`'s fight is not deterministic (`_creatures_act`) — a `hunt_one` that
works once in three is a skill that will be called all day.

**What a run collects.** `skill_steps.jsonl`'s rows, through the same writer a live day
uses (`SkillRun._write_step` calls `log.append_jsonl`), and one snapshot per step plus
one before and one after. The snapshots are what the predicate reads the world off; the
rows are what tells `stalled` from `failed`. Neither is the skill's own account of
itself, which is §2.6's rule restated at the rung above it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from ..body.loop import BodyLoop
from ..body.sensed import SensedBody
from . import runtime
from .tasks import Task

__all__ = [
    "UNIT_RUNS", "StepLog", "UnitRun", "Stage1", "unit_verify", "run_once",
]

#: §4.1: "같은 월드를 세 번 돌린다 … 3/3 이 아니면 통과가 아니다."
UNIT_RUNS = 3

#: How long a stage-1 run waits for the mock body's first observation. Generous, and it
#: is a fixture that has never needed more than a fraction of it — a stage that hung
#: here would look like a failing skill, which is the wrong diagnosis to hand an
#: authoring agent (§3.3).
READY_S = 5.0


# =====================================================================================
# collecting what happened
# =====================================================================================

class StepLog:
    """A `RunLogger`-shaped sink that keeps rows in memory and snapshots beside them.

    `SkillRun._write_step` asks for `append_jsonl(name, row)` and nothing else, so this
    is the whole of the interface. It takes a snapshot on every step because a predicate
    about a world that changed mid-skill (`hunt_one`: alive, then dead) needs more than
    the two ends — and because taking it HERE means the snapshot is from the same
    instant the row is, rather than from whenever the caller got around to asking.
    """

    def __init__(self, loop: Any) -> None:
        self.loop = loop
        self.rows: list[dict] = []
        self.snaps: list[Any] = []
        self.calls: list[dict] = []

    def tool_call(self, row: dict) -> None:
        """`ToolRunner._log_row`'s one call into the log. The parent rows are kept
        separately: a predicate is handed `skill_steps.jsonl`'s rows (§4.1's signature),
        and the setup's own tool calls are not part of what the skill did."""
        self.calls.append(dict(row))

    def append_jsonl(self, name: str, row: dict) -> None:
        from .steps import SKILL_STEPS_FILE
        if name != SKILL_STEPS_FILE:
            return
        self.rows.append(dict(row))
        self.snaps.append(self.loop.snapshot())

    def mark(self) -> None:
        """A snapshot with no row beside it — the two ends of the window."""
        self.snaps.append(self.loop.snapshot())


@dataclass(frozen=True)
class UnitRun:
    """One of the three."""

    verdict: str
    reason: str
    primitives: int
    ticks: int
    result_kind: str
    result_text: str
    rows: tuple[dict, ...] = ()
    args: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.verdict == "passed"


@dataclass(frozen=True)
class Stage1:
    """The three, and whether they were all three."""

    task: str
    skill: str
    runs: tuple[UnitRun, ...]

    @property
    def passed(self) -> bool:
        return bool(self.runs) and all(r.verdict == "passed" for r in self.runs)

    @property
    def tally(self) -> str:
        return f"{sum(1 for r in self.runs if r.verdict == 'passed')}/{len(self.runs)}"

    @property
    def verdicts(self) -> tuple[str, ...]:
        return tuple(r.verdict for r in self.runs)

    def __bool__(self) -> bool:
        return self.passed

    def to_json(self) -> dict:
        return {
            "stage": 1,
            "task": self.task,
            "skill": self.skill,
            "passed": self.passed,
            "tally": self.tally,
            "runs": [
                {"verdict": r.verdict, "reason": r.reason, "primitives": r.primitives,
                 "ticks": r.ticks, "result_kind": r.result_kind,
                 "result_text": r.result_text.split("\n", 1)[0], "args": r.args,
                 "tools": [row.get("tool_name") for row in r.rows]}
                for r in self.runs
            ],
        }


# =====================================================================================
# one run
# =====================================================================================

def run_once(task: Task, spec: Any, *, tools: Any = None) -> UnitRun:
    """Build the world, run the setup, call the skill once, judge the world.

    The runner is a real `ToolRunner` over the real tool table plus this one skill, so
    the setup primitives and the skill go down the same path they go down on a live day
    — §2.1's decision ("a skill is a new TENANT of the dispatch path") is only worth
    anything if the rung that admits skills to the library exercises that path.
    """
    from functools import partial

    from .. import judge as judge_mod
    from ..tools.runner import ToolRunner
    from ..tools.v3 import TOOLS_V3, make_report_fn

    body = task.world()
    loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
    loop.start()
    if not loop.wait_ready(READY_S):
        loop.stop(READY_S)
        return UnitRun("failed", f"the mock body was not ready in {READY_S:.0f}s",
                       0, 0, "", "")
    table = list(TOOLS_V3 if tools is None else tools) + [spec]
    log = StepLog(loop)
    runner = ToolRunner(loop, table, log,
                        partial(judge_mod.bank_deposit, min_gold=1),
                        make_report_fn(loop))
    previous = runtime.bind(runtime.SkillEnv(runner=runner, log=log))
    started = time.monotonic()
    try:
        for tool, args in task.setup(loop.snapshot()):
            result = runner.dispatch(tool, dict(args))
            kind = result.outcome.kind if result.outcome is not None else "?"
            if kind in ("refused", "schema_rejected", "body_error"):
                return UnitRun(
                    "failed",
                    f"the task's own setup could not run: {tool} → {kind}: "
                    f"{(result.text or '').splitlines()[0][:160]}",
                    0, 0, "", "")
        # The snapshot the arguments are read off IS the snapshot the predicate calls
        # "before" — one reading, so a predicate can never disagree with the call it is
        # judging about what the world looked like when it started.
        log.mark()
        args = task.args(log.snaps[0])
        result = runner.dispatch(task.name, args)
        log.mark()
    finally:
        runtime.bind(previous)
        loop.stop(READY_S)

    elapsed = int(time.monotonic() - started)
    kind = result.outcome.kind if result.outcome is not None else ""
    text = result.text or ""
    rows = tuple(log.rows)

    # `stalled` first, and it is checked before the predicate rather than after: a
    # predicate that happened to be true of a world nobody touched (an already-geared
    # character, an already-empty pack) would otherwise report a pass for a skill that
    # did nothing at all. That is C11's hole, and it is wider here than in B5.
    if not rows:
        return UnitRun("stalled", "the skill called no primitive at all",
                       0, elapsed, kind, text, rows, args)
    if task.max_ticks and elapsed > task.max_ticks:
        return UnitRun("failed",
                       f"took {elapsed} ticks, and the task's ceiling is "
                       f"{task.max_ticks}",
                       len(rows), elapsed, kind, text, rows, args)
    ok = bool(task.succeeded(list(rows), list(log.snaps)))
    if not ok:
        return UnitRun("failed", f"{task.name}'s success condition is false of the "
                                 f"world the skill left behind",
                       len(rows), elapsed, kind, text, rows, args)
    return UnitRun("passed", f"{len(rows)} primitives, and the world says so",
                   len(rows), elapsed, kind, text, rows, args)


def unit_verify(task: Task, spec: Any, *, runs: int = UNIT_RUNS,
                tools: Any = None) -> Stage1:
    """§4.1. The same world `runs` times, and 3/3 or it has not passed.

    Every run is executed even after one has failed. The cost is nothing (a mock) and
    the value is the shape of the failure: one `failed` out of three is a skill that
    races the world, three out of three is a skill that is simply wrong, and an
    authoring agent repairs those two differently (§3.3).
    """
    name = getattr(spec, "name", task.name)
    return Stage1(task=task.name, skill=name,
                  runs=tuple(run_once(task, spec, tools=tools) for _ in range(runs)))

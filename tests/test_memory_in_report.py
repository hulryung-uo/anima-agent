"""§1.2 (R-B) — the third place a `[you wrote]` block can ride, and its three conditions.

**The measurement this repairs.** B6 gave a day a memory and then measured how much of
the day the memory was in: two messages — the opening, and one corpse wake — against 53
and 64 tool calls. The model called `recall` zero times on one day and once on the
other. So B6's `underpowered` verdict could not tell "memory did not help" apart from
"memory was barely there", and `docs/RUNS.md` registered the repair as **§5.2's
re-examination of where top-k is carried**, explicitly not as a prompt sentence telling
the model to call `recall`.

**And the repair is not "put it in the report".** PHASE2-IMPL §5.2 already refused that,
on two grounds neither of which the measurement weakened: every line of a report is an
observation and a recalled lesson is not one, and a report rides on every tool result so
the same three lessons would be read fifty times a day. Both survive here — the first
because the block is appended AFTER the rendered report and the renderer is untouched
(`test_report_v2.py`'s assertion still passes, and this file asserts that it does), the
second because of the three conditions:

    1. the call ended in `MEMORY_IN_REPORT_KINDS` — something the world said no to;
    2. the top-k drawn from that result is not the set carried last time;
    3. at most `MEMORY_IN_REPORT_MAX = 8` blocks in a day.

**The switch is off by default and this file asserts that too.** R-B is an experiment
change whose pre-registration is a commit of its own (§11's P3-F). A default of `True`
would mean the change was running before the prediction was written, and the whole
value of the registration is that it was not.
"""

from __future__ import annotations

import functools
import json

import pytest

from anima_agent import judge
from anima_agent.body.loop import BodyLoop
from anima_agent.body.protocols import Outcome
from anima_agent.body.sensed import SensedBody
from anima_agent.memory import MemoryStore, REPORT_MAX_CHARS, set_active
from anima_agent.runlog import RunLogger
from anima_agent.scenarios.mock_bank import STARTING_GOLD, make_world
from anima_agent.tools import v0 as v0_mod
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v0 import (
    MEMORY_IN_REPORT_K,
    MEMORY_IN_REPORT_KINDS,
    MEMORY_IN_REPORT_MAX,
    make_report_fn,
)
from anima_agent.tools.v2 import TOOLS_V2

PERSONA = "anima@127.0.0.1:2594"

#: Lessons whose words the failure sentences below actually hit. The index is keyword
#: based (`kb/_textindex.py`), so a fixture whose lessons share no words with the
#: failures would test the plumbing against a search that can never return anything.
LESSONS = [
    ("a wall that blocked one step blocks the whole run of tiles beside it",
     "walk_to stopped at (105,105) and the map showed a wall running six tiles"),
    ("a serial the observation has not shown is one the shard answers with silence",
     "three tools refused an unknown serial and each said to call look first"),
    ("the armourer stocks no bandages before noon",
     "vendor_buy answered no_offer across four openings"),
]


@pytest.fixture
def bench(tmp_path):
    """`runner, store = bench(memory_in_report=...)` — the tool layer with a memory."""
    loops: list[BodyLoop] = []
    ticks = {"n": 529}

    def make(*, memory_in_report: bool = False, lessons=LESSONS):
        body = make_world()
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"run-{len(loops):02d}")
        store = MemoryStore(
            tmp_path / f"memory-{len(loops):02d}" / PERSONA, PERSONA,
            run_id=log.run_id, tick_fn=lambda: ticks["n"],
            log_path=log.path("memory.jsonl"))
        for text, evidence in lessons:
            assert store.write("lesson", text, evidence, author="model").ok
        set_active(store)
        runner = ToolRunner(
            loop, TOOLS_V2, log,
            functools.partial(judge.bank_deposit, min_gold=STARTING_GOLD),
            make_report_fn(loop, memory=store, memory_in_report=memory_in_report))
        return runner, store

    yield make
    set_active(None)
    for loop in loops:
        loop.stop(5)


@pytest.fixture(autouse=True)
def _clean_outcome_slot():
    """The thread-local is process state; a leaked value would leak between tests."""
    v0_mod._take_outcome()  # noqa: SLF001 - clearing is the documented read
    yield
    v0_mod._take_outcome()  # noqa: SLF001


def blocks(text: str) -> list[str]:
    return [line for line in (text or "").splitlines() if line.startswith("[you wrote]")]


def carried(store) -> list[dict]:
    rows = [json.loads(line) for line in
            store.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if r["op"] == "carried"]


# --- the switch -----------------------------------------------------------------------

def test_the_switch_is_off_by_default(bench):
    """R-B does not run before its own registration commit (§11's P3-F)."""
    runner, _store = bench()  # no `memory_in_report=`
    result = runner.dispatch("walk_to", {"x": 400, "y": 400, "reach": 2})
    assert result.outcome.kind in MEMORY_IN_REPORT_KINDS, result.text
    assert blocks(result.text) == []


def test_off_and_on_differ_only_in_what_is_appended(bench):
    """The report itself is the same string either way — that is the whole design."""
    off_runner, _ = bench(memory_in_report=False)
    on_runner, _ = bench(memory_in_report=True)
    args = {"x": 400, "y": 400, "reach": 2}
    off = off_runner.dispatch("walk_to", dict(args)).text
    on = on_runner.dispatch("walk_to", dict(args)).text
    assert blocks(off) == [] and blocks(on)
    assert on.startswith(off), "the block is appended, nothing before it changed"


# --- condition 1: only after the world said no ----------------------------------------

def test_the_six_kinds_are_reflects_bad_outcomes_plus_two():
    """§1.2's first row, against the set it says it extends."""
    from anima_agent.cognition.reflect import BAD_OUTCOMES

    assert BAD_OUTCOMES < MEMORY_IN_REPORT_KINDS
    assert MEMORY_IN_REPORT_KINDS - BAD_OUTCOMES == {"refused", "no_change"}
    assert "done" not in MEMORY_IN_REPORT_KINDS


def test_a_call_that_worked_carries_nothing(bench):
    """`done` is the model getting what it asked for; a lesson under it has no reader."""
    runner, store = bench(memory_in_report=True)
    result = runner.dispatch("look", {})
    assert result.outcome.kind == "done"
    assert blocks(result.text) == []
    assert carried(store) == []


def test_a_refusal_carries_something(bench):
    runner, store = bench(memory_in_report=True)
    result = runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": "valuables"})
    assert result.outcome.kind == "refused"
    assert len(blocks(result.text)) == 1
    assert len(carried(store)) == 1
    assert carried(store)[0]["why"] == "report"


@pytest.mark.parametrize("kind", sorted(MEMORY_IN_REPORT_KINDS))
def test_every_one_of_the_six_kinds_fires_and_nothing_else_does(bench, kind):
    """Straight at `_carried_block`, so the six are tested as a set and not by luck."""
    runner, store = bench(memory_in_report=True)
    del runner
    state = {"prev": None, "carried": 0}
    v0_mod._note_outcome(kind, "stopped after four steps; the next tile is blocked by a wall")  # noqa: SLF001
    assert v0_mod._carried_block(store, True, state)  # noqa: SLF001
    assert state["carried"] == 1

    v0_mod._note_outcome("done", "arrived at (2589,409)")  # noqa: SLF001
    assert v0_mod._carried_block(store, True, state) == ""  # noqa: SLF001
    assert state["carried"] == 1


def test_the_outcome_slot_is_cleared_whether_the_switch_is_on_or_off(bench):
    """Both arms accumulate the same state, or the pair is not comparable (§1.2)."""
    _runner, store = bench()
    v0_mod._note_outcome("blocked", "walk_to came back blocked")  # noqa: SLF001
    assert v0_mod._carried_block(store, False, {"prev": None, "carried": 0}) == ""  # noqa: SLF001
    # Off consumed it, so a later ON render finds nothing rather than the stale kind.
    assert v0_mod._carried_block(store, True, {"prev": None, "carried": 0}) == ""  # noqa: SLF001


def test_a_wake_render_cannot_pick_up_a_tool_calls_outcome(bench):
    """The day controller renders through the same `report_fn` (`day.py:639`).

    It renders no tool result, so it must find an empty slot — which it does because
    the tool's own render already read and cleared it.
    """
    runner, store = bench(memory_in_report=True)
    del store
    result = runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": "valuables"})
    assert len(blocks(result.text)) == 1
    again = runner.report_fn(runner.loop.snapshot())
    assert blocks(again) == []


# --- condition 2: never the same set twice running ------------------------------------

def test_the_same_set_is_not_carried_twice_running(bench):
    """§5.2's discipline, and it shares the wake's cursor rather than keeping its own."""
    runner, store = bench(memory_in_report=True)
    first = runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": "valuables"})
    second = runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": "valuables"})
    assert len(blocks(first.text)) == 1
    assert blocks(second.text) == [], "the same two lessons, immediately again"
    assert len(carried(store)) == 1


def test_a_different_failure_carries_a_different_set(bench):
    runner, store = bench(memory_in_report=True)
    runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": "valuables"})
    other = runner.dispatch("walk_to", {"x": 400, "y": 400, "reach": 2})
    assert other.outcome.kind in MEMORY_IN_REPORT_KINDS
    rows = carried(store)
    assert len(rows) == 2
    assert rows[0]["hit_paths"] != rows[1]["hit_paths"]


def test_the_cursor_is_shared_with_the_wake_and_not_a_second_copy(bench):
    """Two "what did we show last time" cursors is the drift `[you wrote]` cannot
    afford — the model would see a line reappear and read it as new (§5.2)."""
    _runner, store = bench(memory_in_report=True)
    first = store.report_block("an unknown serial the observation has not shown")
    assert first
    signature = store._last_wake  # noqa: SLF001
    assert signature
    assert store.report_block("an unknown serial the observation has not shown") == ""


# --- condition 3: eight a day ---------------------------------------------------------

def test_the_day_stops_at_eight(bench):
    """§1.2's third row. B1's days had 5–15 bad outcomes; 8 is the middle."""
    assert MEMORY_IN_REPORT_MAX == 8
    _runner, store = bench(memory_in_report=True)
    state = {"prev": None, "carried": 0}
    fired = 0
    # Alternate two queries so condition 2 never suppresses one, and go well past 8.
    queries = ["stopped after four steps; the next tile is blocked by a wall",
               "the armourer answered no_offer for bandages this morning"]
    for i in range(40):
        v0_mod._note_outcome("blocked", queries[i % 2])  # noqa: SLF001
        if v0_mod._carried_block(store, True, state):  # noqa: SLF001
            fired += 1
    assert fired == MEMORY_IN_REPORT_MAX
    assert state["carried"] == MEMORY_IN_REPORT_MAX
    assert len(carried(store)) == MEMORY_IN_REPORT_MAX


def test_the_days_budget_is_what_section_one_two_costed(bench):
    """<= 8 x 200 characters. The number in §1.2's table, checked rather than quoted."""
    assert REPORT_MAX_CHARS == 200
    assert MEMORY_IN_REPORT_K == 2
    _runner, store = bench(memory_in_report=True)
    spent = 0
    state = {"prev": None, "carried": 0}
    queries = ["stopped after four steps; the next tile is blocked by a wall",
               "the armourer answered no_offer for bandages this morning"]
    for i in range(40):
        v0_mod._note_outcome("blocked", queries[i % 2])  # noqa: SLF001
        spent += len(v0_mod._carried_block(store, True, state))  # noqa: SLF001
    assert spent <= MEMORY_IN_REPORT_MAX * REPORT_MAX_CHARS


def test_a_block_never_carries_more_than_two_lessons(bench):
    _runner, store = bench(memory_in_report=True)
    block = store.report_block("stopped after four steps; the next tile is blocked by a wall")
    body = [line for line in block.splitlines() if line.strip()][1:]
    assert 0 < len(body) <= MEMORY_IN_REPORT_K


# --- what §5.2 refused, still refused --------------------------------------------------

def test_the_report_renderer_is_untouched(bench):
    """`test_report_v2.py`'s snapshot is the assertion; this says why it still holds."""
    runner, _store = bench(memory_in_report=True)
    result = runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": "valuables"})
    text = result.text
    assert "[you wrote]" in text
    # The block is BELOW the last line of the report and separated by a blank line, so
    # nothing inside the report is a lesson.
    before, _sep, after = text.partition("\n\n[you wrote]")
    assert "[you wrote]" not in before
    assert "lessons/" not in before
    assert after.strip(), "and the block itself is not empty"


def test_the_report_v2_snapshot_still_passes():
    """§11's P3-A row names this file by name. Run its assertion here as well.

    Duplicated on purpose: the two tests would be run by two different commands and
    the one that must not break is the OLD one, so it is worth this file failing for
    the same reason rather than only the other one.
    """
    from anima_agent.anima2.mock_ext import make_combat_world
    from anima_agent.obs.report import SituationReport
    from anima_agent.watchers import WatcherBoard

    body = make_combat_world(ettins=1)
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    text = SituationReport.render(sensed.snapshot(), watchers=WatcherBoard())
    assert "[you wrote]" not in text
    assert "lessons/" not in text


# --- the measurement §1.2's table asks for --------------------------------------------

def test_reached_messages_counts_messages_and_not_searches(bench):
    """`memory_reached_messages` is R-B's first pass condition, so it has to be exact.

    A `recall` that returned the same set as last time carried NOTHING, and counting it
    would make the metric say memory reached a message it was absent from.
    """
    runner, store = bench(memory_in_report=True)
    assert store.reached_messages == 0

    assert store.opening_block("a wall blocked the walk and the serial was unknown")
    assert store.reached_messages == 1

    runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": "valuables"})
    assert store.reached_messages == 2
    assert store.carried_in_report == 1

    runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": "valuables"})
    assert store.reached_messages == 2, "a suppressed set reached no message"
    assert store.carried_in_report == 1
    assert len(carried(store)) == store.reached_messages


def test_a_carried_row_names_the_paths_it_quoted(bench):
    """§1.2's fourth metric: citations per lesson path, out of `memory.jsonl`."""
    _runner, store = bench(memory_in_report=True)
    assert store.report_block("stopped after four steps; the next tile is blocked by a wall")
    row = carried(store)[-1]
    assert row["op"] == "carried"
    assert row["why"] == "report"
    assert row["hit_paths"] and all(p.startswith("lessons/") for p in row["hit_paths"])
    assert row["k"] == len(row["hit_paths"])


def test_the_op_is_in_the_files_vocabulary():
    """`memory.jsonl` has one `op` set and its readers switch on it (§9.1)."""
    from anima_agent.memory import OPS

    assert "carried" in OPS


def test_a_memory_that_raises_never_fails_a_tool_call(bench):
    """§7. `ok=False` is the harness breaking, and a memory read is not the harness."""
    runner, _store = bench(memory_in_report=True)

    class Broken:
        def report_block(self, *_a, **_k):
            raise RuntimeError("the directory went away")

    state = {"prev": None, "carried": 0}
    v0_mod._note_outcome("blocked", "anything at all")  # noqa: SLF001
    assert v0_mod._carried_block(Broken(), True, state) == ""  # noqa: SLF001
    assert state["carried"] == 0
    result = runner.dispatch("look", {})
    assert result.ok


def test_with_no_memory_at_all_nothing_changes(bench):
    """B6's `--memory none` arm. `None` leaves the report byte for byte what it was."""
    del bench
    state = {"prev": None, "carried": 0}
    v0_mod._note_outcome("blocked", "anything at all")  # noqa: SLF001
    assert v0_mod._carried_block(None, True, state) == ""  # noqa: SLF001
    assert Outcome("blocked", "x").kind in MEMORY_IN_REPORT_KINDS

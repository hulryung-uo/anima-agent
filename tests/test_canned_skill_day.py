"""A day with a skill in it and no model in it — §10's one test, and §11 P3-B's third.

**The criterion, verbatim**: seven `equip`s become **one row in `tool_calls.jsonl`,
seven rows in `skill_steps.jsonl`, and eight pairs**. Everything else in this file is
there to make those three numbers mean something.

The reason this is the Phase 3 canned test and not one of three is that B7 is the only
benchmark whose plumbing a canned run can traverse end to end — B8 needs a model by
definition and B2-solo needs a shard. So what a canned day has to protect is **§9.1's
plumbing**, and that is the one thing in this phase that could break quietly: a
successful skill library erases its own distillation data (§13 C11), and nothing about
a passing day would say so.

The `hand` arm at the bottom is the counterfactual, and it is what turns the three
numbers into a claim: the SAME seven equips, driven one tool call at a time, leave
seven rows and seven pairs. That is the shape Phase 2 had and the shape the skill
takes away — and the shape `skill_steps.jsonl` gives back.
"""

from __future__ import annotations

import functools
import json
import sys
from pathlib import Path

import pytest

from anima_agent import judge
from anima_agent.anima2.constants import PLATE_ARMOR_LAYERS
from anima_agent.anima2.mock_ext import (
    WARRIOR_ARMOUR_SERIAL_BASE,
    WARRIOR_SERIAL,
    WARRIOR_SWORD_SERIAL,
    make_combat_world,
)
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.skills import runtime
from anima_agent.skills.spec import SkillMeta, compile_skill
from anima_agent.skills.steps import SKILL_STEPS_FILE, interleave
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v3 import TOOLS_V3, make_report_fn

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

#: §0.2's measurement, as a skill: 85.8% of a day is five verbs and one of them is the
#: same seven calls every time. This is that block, written in the DSL §2.3 allows —
#: not §2.6's worked example, which uses a set comprehension and `.append` and would be
#: refused by §2.3's own node and attribute lists (see `test_skill_check.py`).
GEAR_UP = '''
def gear_up():
    worn_now = [w["graphic"] for w in worn()]
    put_on = []
    for item in pack():
        if item["layer"] is None or item["graphic"] in worn_now:
            continue
        r = equip(serial=item["serial"], layer=None)
        if r.kind == "interrupted":
            return {"note": "a reflex took the body", "put_on": put_on}
        if r.kind == "done":
            put_on = put_on + [item["serial"]]
    return {"put_on": put_on}
'''

GEAR_UP_META = SkillMeta(
    name="gear_up",
    description=("Put on everything in your backpack that is worn somewhere and that "
                 "you are not already wearing."),
    version=1,
)

#: The seven the fixture stows: a katana and one plate piece per layer (§0.2's
#: `equip ×7`, which `make_combat_world(stow_gear=True)` stages).
GEAR = (WARRIOR_SWORD_SERIAL,) + tuple(
    WARRIOR_ARMOUR_SERIAL_BASE + i for i in range(len(PLATE_ARMOR_LAYERS)))


@pytest.fixture
def day(tmp_path):
    """A resurrected warrior with its things in its pack, and a real run log."""
    loops: list[BodyLoop] = []

    def make(*, with_skill: bool = True, **world):
        body = make_combat_world(ettins=0, stow_gear=True, gold=50, bandages=3,
                                 **world)
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"skill-day-{len(loops):02d}")
        log.meta({"scenario": "canned_skill_day", "tag": "p3b",
                  "backend": {"model": "none"}})

        tools = list(TOOLS_V3)
        if with_skill:
            spec = compile_skill(GEAR_UP, GEAR_UP_META)
            assert hasattr(spec, "run"), getattr(spec, "sentence", spec)
            tools.append(spec)
        runner = ToolRunner(loop, tools, log,
                            functools.partial(judge.bank_deposit, min_gold=1),
                            make_report_fn(loop))
        # The day's one wiring line (§2.5): the runtime needs the runner for the two
        # facts a `ToolCtx` does not carry — whether the day has ended, and which
        # `tool_call_idx` the skill's own row got.
        previous = runtime.bind(runtime.SkillEnv(runner=runner, log=log))
        return runner, log, body, previous

    yield make
    for loop in loops:
        loop.stop(5)
    runtime.bind(runtime.SkillEnv())


def rows(log: RunLogger, name: str = "tool_calls.jsonl") -> list[dict]:
    path = log.path(name)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def worn_layers(body) -> set[int]:
    return {i.layer for i in body.items.values()
            if i.container == WARRIOR_SERIAL and i.layer
            and i.serial in GEAR}


# =====================================================================================
# §11 P3-B: one tool call, seven steps, eight pairs
# =====================================================================================

def test_seven_equips_are_one_tool_call_seven_steps_and_eight_pairs(day):
    runner, log, body, _prev = day()
    assert worn_layers(body) == set(), "a day that starts geared proves nothing"

    result = runner.dispatch("gear_up", {})

    # --- the world actually changed. Read off the OBSERVATION, never off the result.
    assert len(worn_layers(body)) == 7
    assert result.ok and result.outcome.kind == "done", result.text
    assert sorted(result.data["put_on"]) == sorted(GEAR)

    # --- one row in tool_calls.jsonl
    calls = rows(log)
    assert len(calls) == 1
    assert calls[0]["tool_name"] == "gear_up"
    assert calls[0]["tool_call_idx"] == 0
    assert calls[0]["outcome_kind"] == "done"

    # --- seven in skill_steps.jsonl
    steps = rows(log, SKILL_STEPS_FILE)
    assert len(steps) == 7
    assert [s["tool_name"] for s in steps] == ["equip"] * 7
    assert [s["step_idx"] for s in steps] == list(range(7))
    assert {s["skill"] for s in steps} == {"gear_up"}
    assert {s["skill_call_idx"] for s in steps} == {0}

    # --- eight pairs: the parent, then its seven children, in order
    pairs = interleave(calls, steps)
    assert len(pairs) == 8
    assert [p["tool_name"] for p in pairs] == ["gear_up"] + ["equip"] * 7
    assert [p["by"] for p in pairs] == ["model"] + ["skill:gear_up@1"] * 7
    assert [p["skill_call_idx"] for p in pairs] == [None] + [0] * 7


def test_the_pairs_the_skill_would_have_erased(day):
    """§13 C11, measured — and P3-E's `pairs/2` is the measurement of the repair.

    `pairs.jsonl` is built out of `tool_calls.jsonl` (`scripts/distill.py`) and a skill
    call is ONE row — so the `pairs/1` reading of this day is 1 pair where the
    hand-driven day is 7. That loss is real, it is what `skill_steps.jsonl` exists to
    repair, and this test is what would notice if the repair were ever quietly removed.

    P3-E wired the repair through: `scripts/distill.py` now reads the second file and
    emits `pairs/2`, so the `pairs/1` reading of this directory is no longer the whole
    output — it is the PROJECTION of it onto `by == "model"`, which is where the one row
    still is. The number to watch is that one, not the total.
    """
    import distill as distill_mod

    runner, log, _body, _prev = day()
    runner.dispatch("gear_up", {})
    pairs = distill_mod.distill(log.run_dir)
    only_the_parent = [p for p in pairs if p["by"] == "model"]
    assert len(only_the_parent) == 1
    assert only_the_parent[0]["action"]["tool"] == "gear_up"
    assert only_the_parent[0]["schema"] == "pairs/2"
    assert only_the_parent[0]["skill_call_idx"] is None

    restored = interleave(rows(log), rows(log, SKILL_STEPS_FILE))
    assert len(restored) == 8
    # And that is exactly what the distilled file now holds, one row per primitive.
    assert len(pairs) == 8
    assert sum(1 for p in pairs if p["by"] == "skill:gear_up@1") == 7


def test_the_same_seven_by_hand_are_seven_tool_calls(day):
    """The `hand` arm. Same world, same seven equips, one tool call each — Phase 2's
    shape, and the number the skill arm has to be compared against."""
    runner, log, body, _prev = day(with_skill=False)
    for serial in GEAR:
        result = runner.dispatch("equip", {"serial": f"0x{serial:08X}", "layer": None})
        assert result.outcome.kind == "done", result.text

    assert len(worn_layers(body)) == 7
    calls = rows(log)
    assert len(calls) == 7
    assert rows(log, SKILL_STEPS_FILE) == []

    pairs = interleave(calls, [])
    assert len(pairs) == 7
    assert {p["by"] for p in pairs} == {"model"}
    assert {p["skill_call_idx"] for p in pairs} == {None}


def test_the_skill_arm_ends_in_the_same_world_as_the_hand_arm(day):
    """A turn count that fell because the skill did less is not a saving. Both arms
    are asked for the same world and the assertion is on the world."""
    skill_runner, _log, skill_body, _p1 = day()
    skill_runner.dispatch("gear_up", {})
    hand_runner, _log2, hand_body, _p2 = day(with_skill=False)
    for serial in GEAR:
        hand_runner.dispatch("equip", {"serial": f"0x{serial:08X}", "layer": None})
    assert worn_layers(skill_body) == worn_layers(hand_body)


# =====================================================================================
# what the model reads
# =====================================================================================

def test_the_ring_gets_one_line_and_the_result_carries_the_seven(day):
    """§13 C12. Seven lines would push the other four slots out of a five-slot ring
    (`tools/v0.py:273-302`); one line would hide seven actions. The answer is one line
    in the ring and the trace in the result the model has just read."""
    runner, _log, _body, _prev = day()
    result = runner.dispatch("gear_up", {})

    recorded = runner.loop.snapshot().last_actions
    assert [a.tool for a in recorded] == ["gear_up"]

    head, *trace = result.outcome.text.splitlines()
    assert head.startswith("put_on 7 (equip ×7, all done) in ")
    assert len(trace) == 7
    assert trace[0].strip().startswith("1. equip(serial=")


def test_the_result_the_model_sees_has_the_report_attached_exactly_once(day):
    """The skill goes through `_run_locked` like any other tool, so the report is
    rendered once, by the runner, and the journal cursor advances once. A runtime that
    rendered per primitive would eat the lines the model is about to be shown."""
    runner, _log, _body, _prev = day()
    result = runner.dispatch("gear_up", {})
    assert result.text.count("[you]") == 1


def test_a_skill_is_a_tool_and_nothing_about_the_path_changed(day):
    """§2.1. Registered, it is a `ToolSpec`, it goes through `dispatch`, it consumes
    one `tool_call_idx`, and `executed` counts it once — the counter
    `llm/claude_sdk.py:_on_tool_result` reads to tell a real call from a rejection."""
    runner, _log, _body, _prev = day()
    before = runner.executed
    runner.dispatch("gear_up", {})
    assert runner.executed == before + 1
    assert runner.tool_call_idx == 1
    assert "gear_up" in runner.exposed_names


def test_a_second_call_finds_nothing_left_to_do(day):
    """`no_change`, computed — the skill returns an empty `put_on` and calls no
    primitive, and §2.6's first rule says what that is. A skill that claimed `done`
    here is PLAN §1's failure class (c)."""
    runner, log, _body, _prev = day()
    runner.dispatch("gear_up", {})
    again = runner.dispatch("gear_up", {})
    assert again.outcome.kind == "no_change"
    assert again.data["put_on"] == []
    assert len(rows(log, SKILL_STEPS_FILE)) == 7, "the second call touched nothing"


def test_the_step_rows_carry_the_judge_the_parent_row_carries(day):
    """§9.1: the step columns are `tool_calls.jsonl`'s plus four, and that includes
    `judge_value_after` — so check (a) of `classify.py` can run inside a skill, which
    is §12 R9's whole answer to a skill that swallows a failure."""
    runner, log, _body, _prev = day()
    runner.dispatch("gear_up", {})
    parent = rows(log)[0]
    steps = rows(log, SKILL_STEPS_FILE)
    assert set(parent) - {"run_id", "ts"} <= set(steps[0])
    assert all(s["judge_value_after"] == 0 for s in steps)
    assert parent["judge_value_after"] == 0


def test_the_day_can_end_in_the_middle_of_a_skill(day):
    """§13 C14 against the real runner: `close()` guards the entrance to `dispatch`
    and the skill is already inside. Closing mid-flight has to stop the next
    primitive, not the one after the skill returns."""
    runner, log, body, _prev = day()
    original = runner.tools["equip"].run
    state = {"n": 0}

    def counting(ctx, args):
        state["n"] += 1
        if state["n"] == 3:
            runner.close("refused: the day is over")
        return original(ctx, args)

    runner.tools["equip"] = __import__("dataclasses").replace(
        runner.tools["equip"], run=counting)
    result = runner.dispatch("gear_up", {})

    assert len(rows(log, SKILL_STEPS_FILE)) == 3
    assert len(worn_layers(body)) == 3
    assert "the day is over" in result.text

"""A day with SKILLS in it replays only if the primitives are in the log too (§9.1).

`tests/test_replay_phase2.py` made the Phase 2 version of this argument: tool calls
alone do not reproduce a day, because a body that acts for itself leaves changes no
tool call explains — and `reflex.jsonl` is what makes the day readable again.

Phase 3 opens the same hole from the other side, and §13 C11 is where it was found. A
skill call is ONE row of `tool_calls.jsonl`. Seven `equip`s become one `gear_up`, and
the file that a replay reads no longer contains a single thing the body actually did.
Worse than the reflex case: there, the file at least recorded the model's own calls
correctly. Here the row names a tool that does not exist outside this run's library, so
a replay cannot even attempt it.

Three claims, and the third is the one that matters:

1. **`skill_steps.jsonl` + `tool_calls.jsonl` interleave into the primitives that ran.**
   The parent row first, then its own steps, joined on `skill_call_idx` — an equality
   against the parent's `tool_call_idx`, not a reconstruction.
2. **Replaying those primitives on a fresh world reaches the same verdict**, step for
   step and outcome for outcome, with the skill nowhere in the replay's tool set.
3. **Replaying `tool_calls.jsonl` alone does not** — it cannot: the only body-touching
   verb in the recorded day is a name the replay does not have. That is the whole
   argument for the second file, and it is the same shape as `reflex.jsonl`'s.

A fourth, about the three files together: a reflex that takes the body mid-skill is
recorded by `reflex.jsonl` while the primitives around it are recorded by
`skill_steps.jsonl`, and the two join on `ts` exactly as §9.2 already joins a reflex to
a tool call. `scripts/distill.py` labels the steps with the reflex that held the body,
which is what stops a bandage inside a skill from reading as something the skill did.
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
import distill as distill_mod  # noqa: E402

#: §0.2's block as a skill — the same source `tests/test_canned_skill_day.py` drives,
#: written to §2.3 as it is enforced.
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

GEAR_UP_META = SkillMeta(name="gear_up", version=1, description=(
    "Put on everything in your backpack that is worn somewhere and that you are not "
    "already wearing."))

GEAR = (WARRIOR_SWORD_SERIAL,) + tuple(
    WARRIOR_ARMOUR_SERIAL_BASE + i for i in range(len(PLATE_ARMOR_LAYERS)))

#: What the model did, once the skill exists. Two of these touch the body directly and
#: the third is seven calls wearing one name.
RECORDED = [("look", {}), ("gear_up", {}), ("look", {})]


@pytest.fixture
def world(tmp_path):
    """A resurrected warrior with its things in its pack, and a real run log.

    `tick_s=0` for the same reason the canned day uses it: nothing here is about the
    body acting over time, and a free-running loop makes the replay's comparison a
    comparison of two deterministic sequences rather than of two races.
    """
    loops: list[BodyLoop] = []

    def make(name: str, *, with_skill: bool):
        body = make_combat_world(ettins=0, stow_gear=True, gold=50, bandages=3)
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / name)
        log.meta({"scenario": "canned_skill_day", "tag": "p3e-replay",
                  "backend": {"model": "none"},
                  "verdict": {"b1_passed": True, "banked": 0, "deaths": 0}})
        tools = list(TOOLS_V3)
        if with_skill:
            spec = compile_skill(GEAR_UP, GEAR_UP_META)
            assert hasattr(spec, "run"), getattr(spec, "sentence", spec)
            tools.append(spec)
        runner = ToolRunner(loop, tools, log,
                            functools.partial(judge.bank_deposit, min_gold=1),
                            make_report_fn(loop))
        runtime.bind(runtime.SkillEnv(runner=runner, log=log))
        return runner, log, body

    yield make
    for loop in loops:
        loop.stop(5)
    runtime.bind(runtime.SkillEnv())


def rows(log: RunLogger, name: str = "tool_calls.jsonl") -> list[dict]:
    path = log.path(name)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def worn_layers(body) -> set[int]:
    return {i.layer for i in body.items.values()
            if i.container == WARRIOR_SERIAL and i.layer and i.serial in GEAR}


def primitives(calls: list[dict], steps: list[dict]) -> list[tuple[str, dict]]:
    """What actually touched the body, in the body's own order.

    The interleaved list contains both the skill call and its steps; a replay wants the
    steps and NOT the call, because replaying both would put the seven `equip`s in
    twice. So a row is dropped when some other row names it as a parent — which is the
    join, read the other way round.
    """
    merged = interleave(calls, steps)
    parents = {row["skill_call_idx"] for row in merged
               if row.get("skill_call_idx") is not None}
    return [(row["tool_name"], dict(row.get("tool_input") or {}))
            for row in merged
            if not (row["by"] == "model" and row.get("tool_call_idx") in parents)]


# --- 1. the two files interleave into what ran ----------------------------------------

def test_the_recorded_day_is_three_calls_and_seven_steps(world):
    runner, log, body = world("recorded", with_skill=True)
    assert worn_layers(body) == set(), "a day that starts geared proves nothing"

    for tool, args in RECORDED:
        runner.dispatch(tool, args)

    calls, steps = rows(log), rows(log, SKILL_STEPS_FILE)
    assert [c["tool_name"] for c in calls] == ["look", "gear_up", "look"]
    assert [s["tool_name"] for s in steps] == ["equip"] * 7
    assert {s["skill_call_idx"] for s in steps} == {1}, "joined to gear_up's own index"

    merged = interleave(calls, steps)
    assert [r["tool_name"] for r in merged] == [
        "look", "gear_up", "equip", "equip", "equip", "equip", "equip", "equip",
        "equip", "look"]
    assert [r["by"] for r in merged] == (
        ["model", "model"] + ["skill:gear_up@1"] * 7 + ["model"])


# --- 2. the primitives replay to the same place ---------------------------------------

def test_replaying_the_primitives_reaches_the_same_body(world):
    """The replay claim. The second world never hears the word `gear_up` — its tool set
    is `TOOLS_V3` and nothing else — and it ends up wearing the same seven things."""
    runner, log, body = world("recorded", with_skill=True)
    for tool, args in RECORDED:
        runner.dispatch(tool, args)
    recorded_layers = worn_layers(body)
    assert len(recorded_layers) == 7

    replay_runner, replay_log, replay_body = world("replay", with_skill=False)
    assert "gear_up" not in replay_runner.tools, (
        "the replay must not have the skill, or it is not replaying the primitives")
    outcomes = []
    for tool, args in primitives(rows(log), rows(log, SKILL_STEPS_FILE)):
        outcomes.append(replay_runner.dispatch(tool, args).outcome.kind)

    assert worn_layers(replay_body) == recorded_layers
    assert outcomes == ["done"] + ["done"] * 7 + ["done"]
    # And the same verdict, taken by the same judge on the same observation.
    assert (judge.bank_deposit(replay_runner.loop.snapshot().obs, min_gold=1).banked
            == judge.bank_deposit(runner.loop.snapshot().obs, min_gold=1).banked)


def test_the_replay_wrote_ten_rows_where_the_recording_wrote_three(world):
    """The shape §9.1 gives back. Nine of the recording's ten primitives are invisible
    in `tool_calls.jsonl`; in the replay every one of them is a row of its own, which is
    what makes the two days comparable at all."""
    runner, log, _body = world("recorded", with_skill=True)
    for tool, args in RECORDED:
        runner.dispatch(tool, args)

    replay_runner, replay_log, _replay_body = world("replay", with_skill=False)
    for tool, args in primitives(rows(log), rows(log, SKILL_STEPS_FILE)):
        replay_runner.dispatch(tool, args)

    assert len(rows(log)) == 3
    assert len(rows(replay_log)) == 9
    assert rows(replay_log, SKILL_STEPS_FILE) == []
    assert ([r["tool_name"] for r in interleave(rows(log),
                                                rows(log, SKILL_STEPS_FILE))
             if r["tool_name"] != "gear_up"]
            == [r["tool_name"] for r in rows(replay_log)])


# --- 3. tool calls ALONE do not -------------------------------------------------------

def test_without_skill_steps_the_recorded_day_cannot_be_replayed_at_all(world):
    """PHASE1-IMPL §10's argument, in its Phase 3 form. The recorded file's only
    body-touching verb is a name the replay does not have — so a distillation that had
    only `tool_calls.jsonl` would be training on a day whose middle is missing."""
    runner, log, _body = world("recorded", with_skill=True)
    for tool, args in RECORDED:
        runner.dispatch(tool, args)

    replay_runner, _replay_log, replay_body = world("bare", with_skill=False)
    refused = []
    for row in rows(log):
        result = replay_runner.dispatch(row["tool_name"], dict(row["tool_input"] or {}))
        if not result.ok:
            refused.append(row["tool_name"])

    assert refused == ["gear_up"]
    assert worn_layers(replay_body) == set(), (
        "the calls alone put nothing on; the seven decisions are only in the second file")


def test_distill_reads_the_recorded_day_as_ten_rows_and_pairs_one_as_one(world):
    """§13 C11's number, both ways round. `pairs/2` sees ten rows where the `pairs/1`
    reading of the same directory saw three — and §9.3's fifth rule then hands L2 the
    three decisions the model actually made."""
    runner, log, _body = world("recorded", with_skill=True)
    for tool, args in RECORDED:
        runner.dispatch(tool, args)

    pairs = distill_mod.distill(log.run_dir)
    assert len(pairs) == 10
    assert sum(1 for p in pairs if p["by"] == "model") == 3
    assert sum(1 for p in pairs if p["by"].startswith("skill:")) == 7

    for row in pairs:
        row["labels"]["kernel_ok"] = True
    chosen = distill_mod.select(pairs)
    assert chosen["stats"]["dropped_skill_steps"] == 7
    assert [p["action"]["tool"] for p in chosen["pairs"]] == ["look", "gear_up", "look"]


# --- 4. the three files together ------------------------------------------------------

def test_a_step_carries_the_stamp_a_reflex_span_is_joined_on(world):
    """§9.2's join is on `ts`, and a step row has to carry one or a reflex that held the
    body mid-skill could never be attributed. Asserted here rather than assumed, because
    `skill_steps.jsonl` is written by a different writer than `tool_calls.jsonl`."""
    runner, log, _body = world("recorded", with_skill=True)
    runner.dispatch("gear_up", {})

    steps = rows(log, SKILL_STEPS_FILE)
    assert steps and all(s.get("ts") for s in steps)
    spans = distill_mod.reflex_spans([
        {"reflex": "survive", "ts": steps[0]["ts"], "tick": 0},
        {"reflex": "survive", "ts": steps[-1]["ts"], "tick": 1}])
    assert distill_mod.reflex_at(spans, steps[3]["ts"]) == "survive"

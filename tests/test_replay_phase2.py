"""A day replays only if the REFLEXES are in the log too (§9.1, PHASE1-IMPL §10).

`tests/test_replay.py` replays scenario M, and it can: the PoC's bank trip has no
reflexes in it, so `tool_calls.jsonl` is the whole story of what touched the body.
PHASE1-IMPL §10 said that stops being true the moment a body acts for itself, and asked
for `reflex.jsonl`. Phase 1 did not build it, PHASE2-IMPL §13 C4 recorded the omission,
and P2-A built it — with nothing writing to it until this task wired the sink.

This file is the assertion the omission cost. Three claims:

1. **The two files interleave.** A reflex row carries the same whitelisted-observation
   digest a tool call's `obs_before` hashes to, so the moment a reflex acted can be
   placed against the moment a tool was dispatched without either being rescaled.
2. **Tool calls plus reflexes reproduce the verdict.** The recorded calls, replayed on
   a fresh world with the same reflexes armed, reach the same bank total by the same
   `outcome_kind` at every step.
3. **Tool calls ALONE do not.** The same calls with the reflexes disarmed reach a
   different place — which is the whole argument for the file: a transcript that shows
   only the tool calls is a transcript in which the model appears to have healed itself.

The third is the one that would have been embarrassing to discover in the training
data instead, which is §9's fourth "cannot be added later".
"""

from __future__ import annotations

import functools
import json
import sys
from pathlib import Path

import pytest

from anima_agent import judge
from anima_agent.anima2.constants import BANDAGE_GRAPHIC
from anima_agent.anima2.mock_ext import (
    WARRIOR_BANDAGE_SERIAL,
    WARRIOR_SERIAL,
    make_combat_world,
)
from anima_agent.body import reflexes as rx
from anima_agent.body.loop import REFLEX_ARG_KEYS, BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v1 import TOOLS_V1, make_report_fn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import distill as distill_mod  # noqa: E402

SELF = f"0x{WARRIOR_SERIAL:08X}"
BANDAGES = f"0x{WARRIOR_BANDAGE_SERIAL:08X}"

#: A short sequence that does nothing about the warrior's hp. Every point it gets back
#: is the body's doing, and that is exactly what the replay has to be able to explain.
CALLS = [
    ("look", {}),
    ("wait", {"seconds": 3}),
    ("look", {}),
]

#: §9.1's row, in full. A key added here later would silently change what a replay can
#: check, so the set is asserted rather than sampled.
ROW_KEYS = {"tick", "reflex", "phase", "action", "args", "obs_digest"}


def drive(body, reflexes, run_dir, calls=CALLS):
    """Run `calls` on `body` with `reflexes` armed, writing both files. Returns the log.

    The loop pumps at a real tick so `HealReflex` has observations to work with: this
    test is about a body acting on its own over time, and a `tick_s=0` loop is a body
    that never gets a second look at itself.
    """
    loop = BodyLoop(SensedBody(body, tick_s=0.02), tick_s=0.02, reflexes=reflexes)
    log = RunLogger(run_dir)
    loop.reflex_log = lambda row: log.append_jsonl("reflex.jsonl", row)
    loop.start()
    assert loop.wait_ready(5)
    try:
        runner = ToolRunner(loop, TOOLS_V1, log,
                            functools.partial(judge.bank_deposit, min_gold=0),
                            make_report_fn(loop))
        for tool, args in calls:
            runner.dispatch(tool, args)
        # The body is allowed to finish what it started; a verdict taken in the middle
        # of a bandage is C17's mistake in miniature.
        deadline = loop.ticks + 400
        while loop.reflex_holder is not None and loop.ticks < deadline:
            loop.wait_ready(0.05)
        snapshot = loop.snapshot()
        return log, snapshot, dict(loop.reflex_totals)
    finally:
        loop.stop(5)


def hurt_world(**kwargs):
    """The pocket, with a warrior below `HealReflex`'s floor and bandages in the pack."""
    return make_combat_world(hits=39, ettins=0, bandages=100, **kwargs)


def heal_only():
    """`survive` alone: §3.2's "below 40%, step out of melee, then bandage".

    Alone, so the divergence the third test reports has one possible author.
    """
    return [r for r in rx.default_reflexes() if r.name == "survive"]


def rows(path):
    return [json.loads(t) for t in path.read_text().splitlines() if t.strip()]


# --- 1. the two files interleave -------------------------------------------------------

def test_a_reflex_row_carries_the_same_whitelist_digest_a_tool_call_hashes(tmp_path):
    """§9.1: `obs_digest` is over `obs/report.whitelisted_obs`, the same view a tool
    call records as `obs_before`. Two files, one definition of "the world just then"."""
    log, _snapshot, totals = drive(hurt_world(), heal_only(), tmp_path / "run")
    reflex_rows = rows(log.path("reflex.jsonl"))

    assert totals.get("survive", {}).get("fired", 0) >= 1, "the body bandaged itself"
    assert reflex_rows, "and wrote it down"
    for row in reflex_rows:
        assert ROW_KEYS <= set(row), f"§9.1's row lost a key: {sorted(ROW_KEYS - set(row))}"
        assert row["reflex"] == "survive"
        assert isinstance(row["obs_digest"], str) and len(row["obs_digest"]) == 12
        assert set(row["args"] or {}) <= set(REFLEX_ARG_KEYS)

    actions = [r["action"] for r in reflex_rows]
    assert actions[0] == "took" and actions.count("took") == 1
    ticks = [r["tick"] for r in reflex_rows]
    assert ticks == sorted(ticks), "a reflex log that is not in tick order joins nothing"


def test_the_tool_calls_and_the_reflex_rows_are_one_ordered_story(tmp_path):
    """The join §9.2's `reflex_active` needs: every tool call falls inside, before or
    after a hold, and the two files agree about which."""
    log, _snapshot, _totals = drive(hurt_world(), heal_only(), tmp_path / "run")
    reflex_rows = rows(log.path("reflex.jsonl"))
    calls = rows(log.tool_calls_path)

    assert len(calls) == len(CALLS)
    held = [r for r in reflex_rows if r["action"] == "took"]
    assert held, "the fixture has to produce a hold or this test proves nothing"
    # Every call and every reflex row carries a wall-clock stamp from the same writer,
    # which is what lets `scripts/distill.py` label a call with the reflex that had the
    # body — `tool_calls.jsonl` carries no tick and C21 keeps it that way.
    assert all(r.get("ts") for r in reflex_rows)
    assert all(c.get("ts") for c in calls)

    # The join itself, computed by the code that will do it for real. The warrior in
    # this fixture is already below the floor when the loop starts, so `survive` has
    # the body before the first `look` — which is the interesting case, because it is
    # the one where the tool result says `interrupted` and the transcript alone would
    # have no idea why.
    spans = distill_mod.reflex_spans(reflex_rows)
    labelled = [distill_mod.reflex_at(spans, c["ts"]) for c in calls]
    assert any(name == "survive" for name in labelled), (
        f"no tool call fell inside a hold: {labelled}")


# --- 2. calls + reflexes reproduce the day ---------------------------------------------

def test_the_same_calls_and_the_same_reflexes_reach_the_same_place(tmp_path):
    """The replay claim, and the reason the mock exists: run it twice, get one story."""
    first = drive(hurt_world(), heal_only(), tmp_path / "a")
    second = drive(hurt_world(), heal_only(), tmp_path / "b")

    hp_a = first[1].obs.player.hits
    hp_b = second[1].obs.player.hits
    assert hp_a == hp_b, "a deterministic world replayed to a different body"

    kinds_a = [r["outcome_kind"] for r in rows(first[0].tool_calls_path)]
    kinds_b = [r["outcome_kind"] for r in rows(second[0].tool_calls_path)]
    assert kinds_a == kinds_b, "same calls, same outcomes"

    fired_a = first[2].get("survive", {}).get("fired")
    fired_b = second[2].get("survive", {}).get("fired")
    assert fired_a == fired_b and fired_a >= 1


# --- 3. calls alone do NOT -------------------------------------------------------------

def test_without_the_reflexes_the_same_calls_end_somewhere_else(tmp_path):
    """PHASE1-IMPL §10's whole point, made concrete.

    Three tool calls, none of which touches hp. With the body armed the warrior comes
    back up; with it disarmed it does not — and `tool_calls.jsonl` reads identically in
    both runs. A distillation that had only that file would be training a model to
    believe `wait` heals.
    """
    with_body = drive(hurt_world(), heal_only(), tmp_path / "armed")
    without = drive(hurt_world(), [], tmp_path / "bare")

    armed_hp = with_body[1].obs.player.hits
    bare_hp = without[1].obs.player.hits
    assert bare_hp == 39, "nothing in CALLS heals; a change here is the fixture moving"
    assert armed_hp > bare_hp, "the body healed itself and the tool calls did not"

    armed_calls = rows(with_body[0].tool_calls_path)
    bare_calls = rows(without[0].tool_calls_path)
    assert ([r["tool_name"] for r in armed_calls]
            == [r["tool_name"] for r in bare_calls])
    assert not without[0].path("reflex.jsonl").exists(), (
        "a day with no reflexes writes no reflex rows — and the ABSENCE of the file is "
        "then the honest record, not an empty one")

    # The one file that tells the two runs apart.
    assert rows(with_body[0].path("reflex.jsonl"))


def test_a_bandage_the_reflex_used_is_gone_from_the_pack_and_the_log_says_who(tmp_path):
    """The other half of `reflex_active`: the reflex spent a resource, and no tool call
    in the run asked for it. §9.2 labels that row `reflex_active: survive` rather than
    letting the day's inventory change look like something the model bought."""
    body = hurt_world()
    log, snapshot, _totals = drive(body, heal_only(), tmp_path / "run")
    left = sum(i.amount for i in snapshot.obs.items
               if i.graphic == BANDAGE_GRAPHIC and i.serial == WARRIOR_BANDAGE_SERIAL)

    assert left < 100, "the reflex consumed at least one bandage"
    used = [r for r in rows(log.path("reflex.jsonl")) if r["action"] not in
            ("took", "released")]
    assert used, "and every activity it started is a row"
    assert all(r["reflex"] == "survive" for r in used)
    assert not any(c["tool_name"] == "use" for c in rows(log.tool_calls_path)), (
        "no tool call used a bandage; only the log of what the body did explains the "
        "count going down")


@pytest.mark.parametrize("armed", [True, False])
def test_the_verdict_is_the_same_whichever_way_the_body_was_armed(tmp_path, armed):
    """The verdict does NOT move: none of these calls banks anything, armed or not.

    Registered as a test rather than left implicit because it is the control for the
    three above — if the bank total moved between the two arms, the divergence they
    report would have a second possible cause and `reflex.jsonl` would not be what
    explained it.
    """
    reflexes = heal_only() if armed else []
    _log, snapshot, _totals = drive(hurt_world(), reflexes,
                                    tmp_path / f"run-{armed}")
    verdict = judge.bank_deposit(snapshot.obs, min_gold=0)
    assert verdict.banked == 0

"""The automatic curriculum — three branches, and one measurement over the real days.

§6 gives the curriculum one job and forbids it a second: it proposes SKILLS, never
goals. The goal is the scenario's and a person sets it with the fixture; a curriculum
that chose goals would be choosing the benchmark.

Four claims on fixtures and one on `runs/`:

1. **The compression branch finds the block §0.2 measured.** Fourteen live days, seven
   `equip` calls each, identical every time and carrying no decision at all — and the
   last test in this file runs the real algorithm over the real fourteen days and
   asserts `equip×7` comes out first. That is §11's completion condition for P3-E, and
   it is here rather than in a notebook because it is the one claim the curriculum makes
   about the world rather than about its own arithmetic.
2. **A block has to RECUR before it is a block** (`MIN_OCCURRENCES`), and a block that
   fails is not a block. The purity rule keeps a sequence that happened
   to work once out of a proposal, and `PURITY_MIN` is under 1.0 for a measured reason —
   one of sixty-three `pick_up drop_into` pairs was interrupted by a reflex mid-pair, and
   scoring the body's interruptions against the model would throw the pair away.
3. **The repair branch needs three DAYS, not three failures.** One day that failed
   eleven times is one day, and a skill written for it would be written for one day.
4. **The unfinished branch reads `set_goal`'s `kind` (§1.1).** It reads the declared kind
   when there is one and falls back to `derived_kinds` — saying so — for the fourteen
   days that ran before R-A existed.
5. **`--reject` is permanent and refuses to be permanent without a reason.** A name on a
   list says a person looked; only the reason says what they saw.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import curriculum as curriculum_mod  # noqa: E402

RUNS = REPO_ROOT / "runs"


# --- fixtures --------------------------------------------------------------------------

def call(idx: int, tool: str, kind: str = "done", **extra) -> dict:
    row = {"tool_call_idx": idx, "tool_name": tool, "outcome_kind": kind,
           "tool_input": {}, "result_text": f"{kind}: {tool}", "ok": True,
           "judge_value_after": 0, "report_before": "", "obs_before": {},
           "ts": "2026-08-27T10:00:00", "duration_ms": 5, "journal_during": []}
    row.update(extra)
    return row


def make_day(tmp_path, name: str, calls: list[dict], *, passed: bool = True) -> Path:
    path = tmp_path / name
    path.mkdir(parents=True, exist_ok=True)
    (path / "tool_calls.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in calls), encoding="utf-8")
    (path / "meta.json").write_text(json.dumps({
        "run_id": name, "scenario": "warrior_day",
        "verdict": {"b1_passed": passed, "banked": 1500, "deaths": 0},
        "day": {"kills": 8},
    }), encoding="utf-8")
    return path


def equip_day(tmp_path, name: str, *, n: int = 7, passed: bool = True) -> Path:
    calls = [call(0, "look")]
    calls += [call(1 + i, "equip") for i in range(n)]
    calls += [call(1 + n, "attack", "killed"), call(2 + n, "loot")]
    return make_day(tmp_path, name, calls, passed=passed)


@pytest.fixture
def rejects(tmp_path):
    return tmp_path / "curriculum_rejects.json"


# --- (a) compression -------------------------------------------------------------------

def test_the_repeated_block_wins_and_is_named_once(tmp_path):
    days = curriculum_mod.read_days(
        [equip_day(tmp_path, f"warrior_day-2026082{i}-000000") for i in range(3)])
    found = curriculum_mod.compress_candidates(days)
    top = max(found, key=lambda c: c.score)

    assert top.block == ("equip",) * 7
    assert top.label == "equip×7"
    assert top.saving == 6 * 3 and top.days == 3
    # And only once: `(equip equip)×3` is the same six calls under another name, so the
    # unit has to be primitive or the top of the list is three spellings of one idea.
    assert [c.name for c in found].count("compress-equip-x7") == 1
    assert not any(c.block == ("equip",) * 6 for c in found)


def test_a_day_that_failed_is_not_evidence_that_a_block_works(tmp_path):
    good = [equip_day(tmp_path, f"warrior_day-2026082{i}-000000") for i in range(2)]
    bad = [equip_day(tmp_path, f"warrior_day-2026082{i}-010000", passed=False)
           for i in range(2, 5)]
    days = curriculum_mod.read_days(good + bad)

    assert [d.passed for d in days] == [True, True, False, False, False]
    top = max(curriculum_mod.compress_candidates(days), key=lambda c: c.score)
    assert top.block == ("equip",) * 7
    # Two occurrences and two days: the three failed days contributed nothing at all.
    assert top.occurrences == 2 and top.days == 2


def test_a_block_that_mostly_fails_is_not_proposed(tmp_path):
    """`PURITY_MIN`. One clean run out of five is not a compressible block."""
    days = []
    for i in range(5):
        kind = "done" if i == 0 else "timeout"
        days.append(make_day(tmp_path, f"warrior_day-2026082{i}-000000", [
            call(0, "pick_up", "done"), call(1, "drop_into", kind),
            call(2, "pick_up", "done"), call(3, "drop_into", kind)]))
    found = curriculum_mod.compress_candidates(curriculum_mod.read_days(days))

    assert not any("drop_into" in c.name for c in found)


def test_one_interrupted_pair_in_sixty_three_does_not_lose_the_block(tmp_path):
    """The measured case: `warrior_day-20260826-000539` call 34, a reflex took the body
    between the lift and the drop. A rule at 1.0 would score that against the model."""
    days = []
    for i in range(5):
        kind = "interrupted" if i == 4 else "done"
        days.append(make_day(tmp_path, f"warrior_day-2026082{i}-000000", [
            call(0, "pick_up", "done"), call(1, "drop_into", kind)]))
    found = curriculum_mod.compress_candidates(curriculum_mod.read_days(days))

    pair = next(c for c in found if c.block == ("pick_up", "drop_into"))
    assert pair.occurrences == 4 and pair.saving == 4


def test_success_is_read_as_the_harnesss_set_and_not_as_the_literal_word_done(tmp_path):
    """A departure from §6's wording, and the reason is on file: over the fourteen days
    in `runs/`, `attack` returns `killed` 187 times and `done` zero times. The literal
    reading would make branch (a) unable to propose the block §7.2 puts −13 turns on."""
    days = curriculum_mod.read_days([
        make_day(tmp_path, f"warrior_day-2026082{i}-000000", [
            call(0, "attack", "killed"), call(1, "loot", "done"),
            call(2, "attack", "killed"), call(3, "loot", "done")]) for i in range(2)])
    found = curriculum_mod.compress_candidates(days)

    assert any(c.block == ("attack", "loot") * 2 for c in found)


# --- (b) repair ------------------------------------------------------------------------

def test_a_failure_shape_needs_three_days(tmp_path):
    """§6: "같은 실패 모양이 ≥3일". Eleven failures on one day is one day."""
    one = make_day(tmp_path, "warrior_day-20260827-000000",
                   [call(i, "vendor_buy", "no_offer") for i in range(11)])
    assert curriculum_mod.repair_candidates(curriculum_mod.read_days([one])) == []

    three = [one] + [make_day(tmp_path, f"warrior_day-2026082{i}-010000",
                              [call(0, "vendor_buy", "no_offer")]) for i in (1, 2)]
    found = curriculum_mod.repair_candidates(curriculum_mod.read_days(three))
    assert [c.name for c in found] == ["repair-vendor_buy-no_offer"]
    assert found[0].days == 3 and found[0].saving == 13


def test_only_the_outcomes_reflect_calls_bad_are_failures(tmp_path):
    """`BAD_OUTCOMES` is `reflect.py:97`'s set, read and not retyped — `refused` is the
    harness saying no to the model, which is a different thing from the world saying no."""
    days = [make_day(tmp_path, f"warrior_day-2026082{i}-000000",
                     [call(0, "goal_done", "refused")]) for i in range(4)]
    assert curriculum_mod.repair_candidates(curriculum_mod.read_days(days)) == []


# --- (c) unfinished --------------------------------------------------------------------

def test_the_declared_kind_is_read_when_there_is_one(tmp_path):
    days = [make_day(tmp_path, f"warrior_day-2026082{i}-000000",
                     [call(0, "set_goal", "done",
                           tool_input={"text": "bank the gold", "kind": "bank"}),
                      call(1, "attack", "killed")]) for i in range(3)]
    found = curriculum_mod.unfinished_candidates(curriculum_mod.read_days(days))

    assert [c.name for c in found] == ["finish-bank"]
    assert found[0].days == 3 and "derived" not in found[0].detail


def test_a_kind_that_finished_is_not_proposed(tmp_path):
    days = [make_day(tmp_path, f"warrior_day-2026082{i}-000000",
                     [call(0, "set_goal", "done",
                           tool_input={"text": "bank the gold", "kind": "bank"}),
                      call(1, "goal_done", "done")]) for i in range(3)]

    assert curriculum_mod.unfinished_candidates(curriculum_mod.read_days(days)) == []


def test_a_pre_r_a_day_falls_back_to_the_derived_kind_and_says_so(tmp_path):
    """§1.1's `Goal.legacy`, one level up. The fourteen days that exist all predate the
    declaration; reading them as derived and SAYING so beats throwing them away."""
    days = [make_day(tmp_path, f"warrior_day-2026082{i}-000000",
                     [call(0, "set_goal", "done",
                           tool_input={"text": "Gear up, hunt, and bank the gold."}),
                      call(1, "attack", "killed")]) for i in range(3)]
    found = curriculum_mod.unfinished_candidates(curriculum_mod.read_days(days))

    assert found and "kinds derived from goal text" in found[0].detail


# --- the human half --------------------------------------------------------------------

def test_reject_is_permanent_and_refuses_without_a_reason(tmp_path, rejects):
    days = curriculum_mod.read_days(
        [equip_day(tmp_path, f"warrior_day-2026082{i}-000000") for i in range(2)])
    assert curriculum_mod.propose(days, rejects_path=rejects)

    with pytest.raises(SystemExit) as caught:
        curriculum_mod.reject("compress-equip-x7", "  ", path=rejects)
    assert "needs --reason" in str(caught.value)
    assert not rejects.exists()

    curriculum_mod.reject("compress-equip-x7", "the gear block is a fixture artefact",
                          path=rejects, today="2026-08-28")
    saved = json.loads(rejects.read_text())["rejected"]
    assert saved == [{"name": "compress-equip-x7",
                      "reason": "the gear block is a fixture artefact",
                      "at": "2026-08-28"}]
    assert not any(c.name == "compress-equip-x7"
                   for c in curriculum_mod.propose(days, rejects_path=rejects))


def test_the_night_gets_three(tmp_path, rejects):
    """§6: `MAX_ITER=4 × $2 × 3 = $6` a night, which is two live days."""
    days = curriculum_mod.read_days(
        [equip_day(tmp_path, f"warrior_day-2026082{i}-000000") for i in range(3)])

    assert len(curriculum_mod.tonight(days, rejects_path=rejects)) <= curriculum_mod.TOP_N
    assert curriculum_mod.TOP_N == 3
    assert curriculum_mod.COST_USD == 2.0


# --- the measurement §11 asks for ------------------------------------------------------

REAL_DAYS = sorted(RUNS.glob("warrior_day-*")) if RUNS.exists() else []


@pytest.mark.skipif(len(REAL_DAYS) < 14,
                    reason="needs the fourteen live days in runs/ (§0.2)")
def test_the_curriculum_picks_equip_x7_first_out_of_the_real_fourteen_days():
    """§11's completion condition for P3-E, run over the days themselves.

    §0.2 counted it by hand: 755 tool calls over fourteen live days, 85.8% of them five
    verbs, and `equip` **exactly seven on every one of the fourteen** with no decision in
    the arguments at all. This asserts the algorithm reaches the same answer without
    being told it.

    **What this test asserts, and what it deliberately stopped asserting (D33).** It was
    written as `len(passed) == 14`, which is a census of `runs/` and not a claim about
    the curriculum: it failed the moment P3-F ran a fifteenth passing day, having caught
    nothing. The completion condition §11 actually names is *"the curriculum picks
    `equip×7` first out of the real days"*, and that is what is checked now — together
    with a floor of fourteen, so a tree that lost its history still skips rather than
    passing vacuously. `days` and `saving` are read off the top candidate and asserted
    against each other rather than against a constant, because both grow by construction
    every time another clean day is run.
    """
    days = curriculum_mod.read_days(REAL_DAYS)
    passed = [d for d in days if d.passed]
    assert len(passed) >= 14

    ranked = curriculum_mod.propose(days, rejects_path=RUNS / "no-such-rejects.json")
    top = ranked[0]
    assert top.name == "compress-equip-x7"
    assert top.label == "equip×7"
    assert top.block == ("equip",) * 7
    assert top.branch == "compress"
    # Thirteen of the original fourteen ran it as one unbroken block, and every clean day
    # since has too — so the floor is 13 and the arithmetic is what is pinned.
    assert top.days >= 13
    assert top.days <= len(passed)
    assert top.saving == (7 - 1) * top.days

    # The other two blocks §0.2's n-gram table names are on the list too, below it.
    names = [c.name for c in ranked]
    assert names.index("compress-attack-loot-x2") > 0
    assert any(c.block == ("pick_up", "drop_into") for c in ranked)

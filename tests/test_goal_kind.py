"""§1.1 (R-A) — a goal's kind comes from the model at `set_goal` time.

**What this file is a regression test for, in one paragraph.** `controller/b4.py`
classified a goal by matching words against a table at JUDGEMENT time, and the note
above `intent_kinds` argued that doing it there gave up nothing: "the same function of
the same bytes gives the same answer". b4-live-4 wrote *"Gear up (plate + katana), find
the four NPCs around the stand, then earn gold and bank it."*, the table answered
`["bank"]`, and the answer was **correct and useless** — no row of the table holds
"earn" or "gear up", so a compound goal in the model's own vocabulary collapsed onto the
one word the table happened to share. Two of five live restarts were then scored as
having abandoned an intention they had visibly resumed.

So the repair is not a better table. It is **asking**. `set_goal` takes a `kind` out of
a seven-value enum, `Goal` carries it, and what the table still reads out of the text
rides beside it as `kinds_derived` — recorded, never overruled. When the two differ,
`goal_kind_disagreement` goes up, which is PHASE2-IMPL §6.3's decision about the two
compaction signals applied a second time: two signals that disagree is a finding, and
letting one quietly win is D4.

The four live goal texts are fixtures here rather than examples in a docstring, because
the claim this file makes is about THOSE FOUR SENTENCES and it should fail if the
table's answer to any of them ever changes.
"""

from __future__ import annotations

import functools
import json

import pytest

from anima_agent import judge
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.controller import b4 as b4_mod
from anima_agent.memory import MemoryStore, set_active
from anima_agent.memory.store import (
    GOAL_KIND_DEFAULT,
    GOAL_KINDS,
    derived_kinds,
)
from anima_agent.runlog import RunLogger
from anima_agent.scenarios.mock_bank import STARTING_GOLD, make_world
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v2 import TOOLS_V2, by_name, make_report_fn

PERSONA = "anima@127.0.0.1:2594"

#: The four goals the live B4 restarts actually wrote (`docs/RUNS.md`, B4). Quoted, not
#: paraphrased: this file's whole subject is what a table does to real sentences.
LIVE_GOALS = {
    "b4-live-1": "Gear up in plate and katana, then hunt nearby creatures for loot "
                 "and bank the gold",
    "b4-live-2": "Gear up in plate and katana, then hunt nearby creatures for loot "
                 "and bank the gold",
    "b4-live-3": "Gear up in plate and katana, then hunt nearby creatures for loot "
                 "and bank the gold",
    "b4-live-4": "Gear up (plate + katana), find the four NPCs around the stand, "
                 "then earn gold and bank it.",
}


@pytest.fixture
def bench(tmp_path):
    """`runner, store = bench()` — `test_tools_memory.py`'s bench, same shape."""
    loops: list[BodyLoop] = []
    ticks = {"n": 529}

    def make():
        body = make_world()
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"run-{len(loops):02d}")
        store = MemoryStore(
            tmp_path / "memory" / PERSONA, PERSONA,
            run_id=log.run_id, tick_fn=lambda: ticks["n"],
            log_path=log.path("memory.jsonl"))
        set_active(store)
        runner = ToolRunner(
            loop, TOOLS_V2, log,
            functools.partial(judge.bank_deposit, min_gold=STARTING_GOLD),
            make_report_fn(loop))
        return runner, store

    yield make
    set_active(None)
    for loop in loops:
        loop.stop(5)


def rows(store) -> list[dict]:
    return [json.loads(line) for line in
            store.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]


# --- the enum (§1.1's table) ----------------------------------------------------------

def test_the_enum_is_the_judgement_table_plus_explore():
    """Seven values, and six of them are `b4.INTENT_WORDS`'s keys — not a second list.

    Two lists of the same six words are two lists that can disagree, and the whole of
    R-A is a repair for a disagreement between the model's vocabulary and a table.
    """
    assert GOAL_KINDS == tuple(k for k, _ in b4_mod.INTENT_WORDS) + ("explore", "other")
    assert GOAL_KINDS == ("bank", "fight", "buy", "loot", "equip", "explore", "other")
    assert GOAL_KIND_DEFAULT == "other"


def test_the_tool_schema_offers_the_seven_and_has_no_null():
    """§1.1: `kind` is required and there is no "I would rather not say"."""
    schema = by_name("set_goal").input_schema
    assert schema["properties"]["kind"]["enum"] == list(GOAL_KINDS)
    assert sorted(schema["required"]) == ["kind", "text"]
    assert schema["additionalProperties"] is False


def test_the_description_says_what_a_shelf_is_and_never_which_one_to_pick():
    """§5.1's discipline: a tool description carries interface facts, not procedure."""
    said = by_name("set_goal").description
    assert ("`kind` is which shelf this goal belongs on — it is how your body "
            "recognises the same intention when it comes back to it.") in said
    for word in ("you should", "always", "first", "when you"):
        assert word not in said.lower(), f"the description tells the model {word!r}"


# --- the round trip -------------------------------------------------------------------

@pytest.mark.parametrize("kind", GOAL_KINDS)
def test_every_kind_round_trips_through_the_file(bench, kind):
    """Seven kinds, seven round trips. The file is what a restart reads (§3.3)."""
    runner, store = bench()
    result = runner.dispatch("set_goal", {"text": f"a goal about {kind}", "kind": kind})
    assert result.ok, result.text
    goal = store.current_goal()
    assert goal is not None
    assert goal.kind == kind
    assert goal.legacy is False
    assert goal.text == f"a goal about {kind}"
    # And it survives a second store opened on the same directory — which is what a
    # restarted process is (§3.3), and the only reason the kind is in `goals.md` at all.
    again = MemoryStore(store.root, PERSONA).current_goal()
    assert again is not None and again.kind == kind


def test_a_kind_outside_the_enum_is_refused_in_a_sentence(bench):
    """The store refuses too, not only the schema: `set_goal` is a public method."""
    _runner, store = bench()
    result = store.set_goal("something", "wander")
    assert not result.ok and result.reason == "bad_kind"
    assert "is not a shelf" in result.text and "bank, fight" in result.text
    assert store.current_goal() is None, "a refused goal must not have been written"


def test_a_schema_rejection_never_reaches_the_store(bench):
    runner, store = bench()
    result = runner.dispatch("set_goal", {"text": "x", "kind": "wander"})
    assert not result.ok and result.outcome.kind == "schema_rejected"
    assert store.current_goal() is None


# --- both signals, and where they disagree --------------------------------------------

def test_both_signals_are_written_and_neither_overrules_the_other(bench):
    runner, store = bench()
    runner.dispatch("set_goal", {"text": "hunt nearby creatures and bank the gold",
                                 "kind": "fight"})
    goal = store.current_goal()
    assert goal.kind == "fight"
    assert goal.kinds_derived == ("bank", "fight")
    assert goal.disagrees is False, "`fight` is one of the kinds the text names"

    row = [r for r in rows(store) if r["op"] == "set_goal"][-1]
    assert row["kind"] == "fight"
    assert row["kinds_derived"] == ["bank", "fight"]
    assert row["goal_kind_disagreement"] is False


def test_a_declaration_the_text_does_not_name_is_counted_not_dropped(bench):
    """§1.1 / PHASE2-IMPL §6.3: two signals differing is the finding."""
    runner, store = bench()
    runner.dispatch("set_goal", {"text": "find the four NPCs around the stand",
                                 "kind": "explore"})
    goal = store.current_goal()
    assert goal.kind == "explore"
    assert goal.kinds_derived == (), "the table has no row that reads this sentence"
    assert goal.disagrees is False, "nothing derived means nothing to disagree with"
    assert store.goal_kind_disagreements == 0

    runner.dispatch("set_goal", {"text": "walk to the bank and deposit it",
                                 "kind": "fight"})
    second = store.current_goal()
    assert second.kind == "fight" and second.kinds_derived == ("bank",)
    assert second.disagrees is True
    assert store.goal_kind_disagreements == 1
    row = [r for r in rows(store) if r["op"] == "set_goal"][-1]
    assert row["goal_kind_disagreement"] is True
    assert row["kind"] == "fight" and row["kinds_derived"] == ["bank"]


# --- the four live goals --------------------------------------------------------------

@pytest.mark.parametrize("run_id", sorted(LIVE_GOALS))
def test_the_four_live_goals_record_the_difference_each_one_has(bench, run_id):
    """The fixture §1.1 asks for: declaration and derivation, per live goal.

    b4-live-1/-2/-3 wrote a three-clause sentence the table reads as three kinds, and
    the verdict took the first — `bank` — which is why all three were judged on banking
    while they resumed hunting. b4-live-4 wrote a sentence the table reads as `bank`
    ALONE, and the two clauses it dropped ("gear up", "find the four NPCs") are the two
    the model actually did first.
    """
    runner, store = bench()
    text = LIVE_GOALS[run_id]
    # What the model would declare, now that it is asked. The three identical goals
    # lead with gearing up; -4's own first clause is the same verb.
    runner.dispatch("set_goal", {"text": text[:200], "kind": "equip"})
    goal = store.current_goal()
    assert goal.kind == "equip"

    expected = {
        "b4-live-1": ("bank", "fight", "loot"),
        "b4-live-2": ("bank", "fight", "loot"),
        "b4-live-3": ("bank", "fight", "loot"),
        "b4-live-4": ("bank",),
    }[run_id]
    assert goal.kinds_derived == expected
    assert derived_kinds(text) == expected
    # The declaration is outside every one of them — which is exactly the measurement
    # §1.1 wants: the reading side never had `equip` available for these sentences.
    assert goal.disagrees is True
    assert "equip" not in goal.kinds_derived


def test_b4_live_4_is_why_explore_exists():
    """The clause the table cannot read at all, isolated."""
    assert derived_kinds("find the four NPCs around the stand") == ()
    assert b4_mod.intent_kinds("find the four NPCs around the stand") == ["other"]
    assert "explore" in GOAL_KINDS


# --- the derived path keeps b4's own bound --------------------------------------------

def test_max_intent_kinds_applies_to_the_derived_path_and_not_the_declared_one(bench):
    """§1.1: a bound on "how many kinds may be named" has nothing to bound on a pick.

    `MAX_INTENT_KINDS` is the amendment's guard against a goal that names everything
    being satisfiable by anything. The model names ONE, so the guard is meaningless
    there — and it must still hold where it was written, on the text.
    """
    runner, store = bench()
    everything = "wear armour, attack and loot, buy bandages, then bank the deposit"
    assert len(b4_mod.intent_kinds(everything)) == 1  # -> ["other"], over the bound
    assert derived_kinds(everything) == ()

    runner.dispatch("set_goal", {"text": everything, "kind": "bank"})
    goal = store.current_goal()
    assert goal.kind == "bank", "the declaration is not subject to the bound"
    assert goal.kinds_derived == ()


# --- a `goals.md` from before this field existed ---------------------------------------

LEGACY = """## current
Gear up in plate and katana, then hunt nearby creatures for loot and bank the gold
— set on warrior_day-20260827-024723 at tick 210
"""


def test_a_goals_file_with_no_kind_falls_back_and_says_it_is_legacy(tmp_path):
    """§1.1's compatibility clause. A B4 run directory is still readable."""
    root = tmp_path / "memory" / PERSONA
    store = MemoryStore(root, PERSONA)
    (root / "goals.md").write_text(LEGACY, encoding="utf-8")

    goal = MemoryStore(root, PERSONA).current_goal()
    assert goal is not None
    assert goal.text.startswith("Gear up in plate and katana")
    assert goal.run == "warrior_day-20260827-024723" and goal.tick == 210
    assert goal.legacy is True
    assert goal.kinds_derived == ("bank", "fight", "loot")
    assert goal.kind == "bank", "the fallback is the derived reading, i.e. Phase 2's"
    assert goal.disagrees is False, "a goal nobody declared cannot disagree"
    assert store is not None


def test_the_harness_setting_a_goal_is_legacy_too(tmp_path):
    """`set_goal(text)` with no kind is staging or a test, never the model (§1.1).

    It writes the same shape a pre-§1.1 `goals.md` has — no `as <kind>` — so the two
    read back identically: `legacy`, kind from the derivation, and no disagreement to
    count. A harness goal stamped `as other` would disagree with its own text on every
    B1 regression day and put noise in the one number this repair exists to produce.
    """
    store = MemoryStore(tmp_path / PERSONA, PERSONA)
    assert store.set_goal("bank the gold I am carrying").ok
    assert " as " not in (store.root / "goals.md").read_text(encoding="utf-8")
    goal = store.current_goal()
    assert goal.legacy is True
    assert goal.kinds_derived == ("bank",)
    assert goal.kind == "bank", "the fallback is the derived reading"
    assert goal.disagrees is False
    assert store.goal_kind_disagreements == 0

    empty = MemoryStore(tmp_path / "other", "other")
    assert empty.set_goal("wander off somewhere new").ok
    assert empty.current_goal().kind == GOAL_KIND_DEFAULT, \
        "nothing derived either: the fall-through is `other` and not a guess"


# --- the seventh kind has a path to `satisfied` -----------------------------------------

def test_explore_can_actually_be_satisfied():
    """An enum value the verdict can never satisfy is the defect §1.1 removes.

    Both halves of §1.1's predicate — "a `walk_to` whose radius from the current
    position grew, or a `look` that put a new mobile into the observation" — and the
    negative that keeps it from being satisfiable by anything.
    """
    def row(idx, tool, mobiles, pos):
        return {"tool_call_idx": idx, "tool_name": tool, "tool_input": {},
                "obs_before": {"mobiles": [{"serial": s} for s in mobiles],
                               "player": {"pos": {"x": pos[0], "y": pos[1]}}}}

    rows_ = [
        row(0, "look", [1], (100, 100)),
        row(1, "walk_to", [1], (100, 100)),      # -> next row is farther: outward
        row(2, "look", [1], (106, 100)),         # -> next row has a new mobile
        row(3, "attack", [1, 2], (106, 100)),
    ]
    revealed, outward = b4_mod.explore_sets(rows_)
    assert outward == frozenset({1})
    assert revealed == frozenset({2})

    scene = b4_mod.B4Scene(revealed=revealed, outward=outward)
    assert b4_mod.progressed("explore", rows_[1], scene) is True
    assert b4_mod.progressed("explore", rows_[2], scene) is True
    assert b4_mod.progressed("explore", rows_[0], scene) is False
    assert b4_mod.progressed("explore", rows_[3], scene) is False, \
        "an `attack` is not exploring, whatever else it did"
    assert b4_mod.intent_satisfied("explore", rows_, scene) is True
    assert b4_mod.intent_satisfied("explore", [rows_[0], rows_[3]], scene) is False


def test_every_declarable_kind_except_other_has_a_predicate():
    """The machine version of the same claim, over the whole enum.

    `other` is the deliberate exception (`b4.py`: "a goal we have no registered
    predicate for is a finding about the table"), and it is the ONLY one.
    """
    for kind in GOAL_KINDS:
        if kind == "other":
            assert b4_mod.INTENT_TOOLS[kind] == (frozenset(), None)
            continue
        tools, _label = b4_mod.INTENT_TOOLS[kind]
        assert tools, f"{kind} is declarable and no tool can advance it"

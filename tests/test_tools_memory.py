"""The four memory verbs, through the real ToolRunner (§1.4, §10).

Same shape and same argument as `test_tools_mock.py`: the schemas the model is handed,
the refusal that happens before anything is written, the `ok` flag, and the exact
sentence that comes back. What is different is what the tools touch — a directory
instead of a body — and every assertion here is about one of §1.4's four decisions.

- `remember` has three shelves and no `path`. A free path would leave the index not
  knowing what to index, and a lesson written somewhere nothing reads is a silent
  failure rather than a refusal.
- `recall` searches what YOU wrote. Not the journal — §1.4 — and the test for that is
  a journal stuffed with the very words the query uses.
- `set_goal` is not `remember`, because §8.3's B4 verdict has to read the sentence
  MECHANICALLY, and the previous goal goes to `## abandoned` rather than away.
- `goal_done` refuses when there is nothing to finish, because "done" with no
  antecedent is the model telling itself a story.

`ok=False` appears nowhere in this file on purpose. A cap, a duplicate and a missing
goal are the world saying no (§7); the only error a memory tool can raise is the
harness failing, and there is no such path that a model can reach.
"""

from __future__ import annotations

import functools

import jsonschema
import pytest

from anima_agent import judge
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.memory import MemoryStore, limits, set_active
from anima_agent.runlog import RunLogger
from anima_agent.scenarios.mock_bank import STARTING_GOLD, make_world
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v1 import TOOLS_V1
from anima_agent.tools.v2 import (
    MEMORY_TOOLS,
    TOOL_GROUPS_V2,
    TOOL_NAMES_V2,
    TOOLS_V2,
    WIKI_TOOLS,
    by_name,
    make_report_fn,
)

PERSONA = "anima@127.0.0.1:2594"


@pytest.fixture
def bench(tmp_path):
    """`runner, store = bench()` — the tool layer with a memory directory behind it."""
    loops: list[BodyLoop] = []
    ticks = {"n": 529}

    def make(**world):
        body = make_world(**world)
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"run-{len(loops):02d}")
        store = MemoryStore(
            tmp_path / "memory" / PERSONA, PERSONA,
            run_id=log.run_id, model="claude-opus-5", session_id="sess-1",
            tick_fn=lambda: ticks["n"], log_path=log.path("memory.jsonl"))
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


def head(result) -> str:
    """The tool's own line — everything before the situation report."""
    return (result.text or "").split("\n\n")[0]


# --- the surface (§1.4, §1.5) -------------------------------------------------------

def test_this_task_adds_exactly_four_verbs():
    assert [s.name for s in MEMORY_TOOLS] == [
        "remember", "recall", "set_goal", "goal_done"]
    assert len(TOOLS_V2) == len(TOOLS_V1) + len(MEMORY_TOOLS) + len(WIKI_TOOLS)


@pytest.mark.skipif(not WIKI_TOOLS,
                    reason="wiki_search/wiki_read are P2-B's (patch 12) and have not "
                           "landed; TOOLS_V2 says so with an empty WIKI_TOOLS")
def test_the_phase_two_surface_is_twenty_five():
    """§1.4: nineteen plus six, counted with `len` and never with a literal."""
    assert len(TOOLS_V2) == len(TOOLS_V1) + 6
    assert {"wiki_search", "wiki_read"} <= set(TOOL_NAMES_V2)


def test_v1_is_untouched():
    """§0.2: B1's regression arm is `--tools v1`, byte for byte the Phase 1 day."""
    assert TOOLS_V2[: len(TOOLS_V1)] == TOOLS_V1


def test_the_mind_group_is_defined_and_not_switched_on():
    """§1.5 / §12 R7: defining a group is documentation; exposing one is an experiment."""
    assert TOOL_GROUPS_V2["mind"] == (
        "remember", "recall", "set_goal", "goal_done", "wiki_search", "wiki_read")
    assert set(TOOL_GROUPS_V2) > {"core", "fight", "trade"}


@pytest.mark.parametrize("name", ["remember", "recall", "set_goal", "goal_done"])
def test_every_schema_is_strict(name):
    """§1.4's shared contract with v0/v1: every key required, nothing extra."""
    schema = by_name(name).input_schema
    assert schema["additionalProperties"] is False
    assert sorted(schema["required"]) == sorted(schema["properties"])
    jsonschema.Draft7Validator.check_schema(schema)


def test_remember_has_no_path_argument():
    """§1.4: three shelves, fixed. A free path is an index that cannot be built."""
    schema = by_name("remember").input_schema
    assert "path" not in schema["properties"]
    assert schema["properties"]["where"]["enum"] == ["lesson", "place", "person"]


def test_there_is_no_forget():
    """§1.4: tidying is L3's and is logged; deletion by the model breaks B6's account."""
    assert "forget" not in TOOL_NAMES_V2


# --- remember (§1.4) ----------------------------------------------------------------

def test_remember_writes_a_lesson_and_says_where(bench):
    runner, store = bench()
    result = runner.dispatch("remember", {
        "where": "lesson",
        "text": "the banker's ray is walkable only if I leave going south first",
        "evidence": "walk_to came back blocked three times at (2589,409)"})
    assert result.ok
    assert head(result) == ("remembered as lessons/"
                            "the-bankers-ray-is-walkable-only.md")
    assert (store.root / "lessons" / "the-bankers-ray-is-walkable-only.md").exists()


def test_remember_appends_a_place_and_a_person(bench):
    runner, store = bench()
    place = runner.dispatch("remember", {
        "where": "place", "text": "the bank stands at (3719,2220)",
        "evidence": "I opened the box there at tick 500"})
    person = runner.dispatch("remember", {
        "where": "person", "text": "the healer by the gate resurrects for nothing",
        "evidence": "she did it and asked for no coin"})
    assert head(place).startswith("remembered in places.md: the bank stands")
    assert head(person).startswith("remembered in people.md: the healer")
    assert (store.root / "places.md").read_text().count("\n") == 1
    assert (store.root / "people.md").read_text().count("\n") == 1


def test_remember_refuses_empty_evidence(bench):
    runner, _store = bench()
    result = runner.dispatch("remember", {
        "where": "lesson", "text": "go to the bank when hp is low", "evidence": " "})
    assert result.ok, "a refusal is not an error (§7)"
    assert head(result) == ("refused: evidence is empty — say what you saw that made "
                            "this true")
    assert result.outcome.kind == "refused"


def test_remember_refuses_the_same_lesson_twice(bench):
    runner, _store = bench()
    runner.dispatch("remember", {
        "where": "lesson", "text": "two ettins at once took me to 39 of 150",
        "evidence": "hp read 39/150"})
    again = runner.dispatch("remember", {
        "where": "lesson", "text": "two ettins at once took me to 39 of 150",
        "evidence": "it happened again"})
    assert again.ok
    assert head(again).startswith("refused: you already have that one — "
                                  "lessons/two-ettins-at-once-took-me.md, written on "
                                  "day ")


def test_remember_refuses_a_full_memory_and_names_what_to_lose(bench):
    runner, store = bench()
    for i in range(limits.LESSON_FILES_MAX):
        store.write("lesson", f"lesson {i} about the road and the ettins",
                    evidence=f"tick {i}")
    result = runner.dispatch("remember", {
        "where": "lesson", "text": "one more thing about the road",
        "evidence": "tick 1201"})
    assert "least-recalled are lessons/" in head(result)


def test_a_bad_shelf_is_a_schema_rejection(bench):
    """The enum is in the schema, so the runner refuses before the store sees it."""
    runner, _store = bench()
    result = runner.dispatch("remember", {
        "where": "rule", "text": "hp below 60 means bank", "evidence": "I decided"})
    assert not result.ok and result.outcome.kind == "schema_rejected"


def test_remember_lands_in_last_actions(bench):
    """§5's action awareness: the model must see that it wrote something down."""
    runner, _store = bench()
    result = runner.dispatch("remember", {
        "where": "lesson", "text": "the road north is faster than the gate",
        "evidence": "I timed both"})
    assert "remember(" in result.text


# --- recall (§1.4) ------------------------------------------------------------------

def test_recall_returns_what_you_wrote_with_the_file(bench):
    runner, store = bench()
    store.write("lesson", "two ettins at once took me to 39 of 150",
                evidence="hp read 39/150")
    store.write("place", "the bank stands at (3719,2220)", evidence="I banked")
    result = runner.dispatch("recall", {"query": "ettins", "k": 3})
    assert result.ok
    text = head(result)
    assert text.startswith("1 thing you wrote:")
    assert "lessons/two-ettins-at-once-took-me.md" in text
    assert "39 of 150" in text


def test_recall_says_so_when_nothing_matches(bench):
    runner, _store = bench()
    result = runner.dispatch("recall", {"query": "poison", "k": None})
    assert head(result) == 'nothing you have written matches "poison"'


def test_recall_never_returns_the_journal(bench):
    """§1.4: a searchable journal is a top-k full of transcript (PLAN §3.1-4)."""
    runner, store = bench()
    for _ in range(20):
        store.append_journal("poison poison poison the ettin poisoned me for 15")
    store.write("lesson", "ettins hit hard", evidence="15 damage")
    result = runner.dispatch("recall", {"query": "poison ettin", "k": 5})
    assert "journal" not in head(result)


def test_recall_k_is_bounded_by_the_schema(bench):
    runner, _store = bench()
    result = runner.dispatch("recall", {"query": "anything", "k": 9})
    assert not result.ok and result.outcome.kind == "schema_rejected"


# --- set_goal / goal_done (§1.4) ----------------------------------------------------

def test_set_goal_replaces_current_and_files_the_old_one(bench):
    runner, store = bench()
    runner.dispatch("set_goal", {"text": "kill three more ettins", "kind": "fight"})
    result = runner.dispatch("set_goal",
                             {"text": "bank the 1466 gold I am carrying",
                              "kind": "bank"})
    assert head(result) == ('your goal is now: bank the 1466 gold I am carrying '
                            '(the previous one, "kill three more ettins", is filed '
                            'as abandoned)')
    goals = (store.root / "goals.md").read_text()
    assert "## current" in goals and "## abandoned" in goals
    assert store.current_goal().text == "bank the 1466 gold I am carrying"
    assert "kill three more ettins" in goals.split("## abandoned")[1]


def test_the_current_goal_is_machine_readable(bench):
    """§1.4: B4's verdict reads this block, so it is one sentence and not free text."""
    runner, store = bench()
    runner.dispatch("set_goal", {"text": "bank the 1466 gold I am carrying",
                                 "kind": "bank"})
    goal = store.current_goal()
    assert goal.text == "bank the 1466 gold I am carrying"
    assert goal.run == store.run_id and goal.tick == 529


def test_goal_done_moves_it_and_keeps_the_note(bench):
    runner, store = bench()
    runner.dispatch("set_goal", {"text": "bank the 1466 gold I am carrying",
                                 "kind": "bank"})
    result = runner.dispatch("goal_done", {"note": "the box holds 1466 now"})
    assert head(result) == ('done: bank the 1466 gold I am carrying — '
                            '"the box holds 1466 now"')
    assert store.current_goal() is None
    assert "the box holds 1466 now" in (store.root / "goals.md").read_text()


def test_goal_done_with_no_goal_is_refused(bench):
    runner, _store = bench()
    result = runner.dispatch("goal_done", {"note": "I did something"})
    assert result.ok and head(result) == "refused: you have no current goal"


def test_a_goal_over_two_hundred_characters_is_a_schema_rejection(bench):
    runner, _store = bench()
    result = runner.dispatch("set_goal", {"text": "x" * (limits.GOAL_TEXT_MAX + 1),
                                          "kind": "other"})
    assert not result.ok and result.outcome.kind == "schema_rejected"


# --- the `--memory none` arm (§0.2) -------------------------------------------------

def test_without_a_store_the_verbs_refuse_in_a_sentence(bench):
    """B6's control arm runs with no memory, and that is not a harness failure (§7)."""
    runner, _store = bench()
    set_active(None)
    for name, args in (("remember", {"where": "lesson", "text": "x", "evidence": "y"}),
                       ("recall", {"query": "x", "k": None}),
                       ("set_goal", {"text": "x", "kind": "other"}),
                       ("goal_done", {"note": "x"})):
        result = runner.dispatch(name, args)
        assert result.ok, f"{name} raised instead of refusing"
        assert head(result).startswith("refused: nothing you write today outlives it")

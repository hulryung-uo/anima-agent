"""Compaction: a signal instead of a guess, and what a wake carries after one (§6.3, §6.4).

PHASE1-IMPL §2.5 had to infer a compaction from the context percentage falling twenty
points, and said so in its own comment: *"the SDK reports what the window holds and
never says it summarised."* On SDK 0.2.144 that is no longer true — `HookEvent` has
`"PreCompact"` and `PreCompactHookInput` carries a `trigger` (`types.py:270, 366-370`)
— and §6.3 is the decision to use it.

The decision has a shape that matters more than the wiring: **the heuristic is not
deleted.** Two independent signals now say whether the session was summarised, and when
they differ the difference is COUNTED rather than resolved. §6.3 gives the reason in one
clause — D4 was a defect caused by reading one signal and calling it the answer — and a
`compaction_disagreement` in `meta.json` is a finding a person can go and look at.

§6.4 is the other half: what the wake after a compaction puts back. Phase 1 could only
infer that `reinject_goal` had fired by looking at `compacted`; now `day.jsonl` says
`["goal", "identity", "lessons:3"]` in as many words, and the k rises from §5.2's two to
three because a compaction is the moment the model has lost the most.

This file is separate from `test_day_loop.py` on purpose: that file is Phase 1's
statement about cost and its compaction case still passes untouched, which is itself
part of what P2-C had to leave true.
"""

from __future__ import annotations

import json

import pytest

from anima_agent import judge
from anima_agent.anima2.mock_ext import make_combat_world
from anima_agent.body.loop import BodyLoop, Event
from anima_agent.body.sensed import SensedBody
from anima_agent.controller.day import REINJECTED, REINJECT_LESSONS_K, DayController
from anima_agent.llm.claude_sdk import COMPACT_KEEP
from anima_agent.runlog import RunLogger


@pytest.fixture
def controller(tmp_path):
    made = []

    def make(**kw):
        sensed = SensedBody(make_combat_world(ettins=1), tick_s=0)
        loop = BodyLoop(sensed, tick_s=0)
        sensed.observe()
        loop.ticks = 1
        made.append(sensed)
        kw.setdefault("goal", "Bank what you earn.")
        kw.setdefault("judge", lambda obs: judge.bank_deposit_min(obs, min_gold=1))
        kw.setdefault("log", RunLogger(tmp_path / f"day-{len(made)}"))
        return DayController(loop, **kw).start()

    yield make
    for sensed in made:
        sensed.close()


def rows(day) -> list[dict]:
    return [json.loads(line)
            for line in day.log.day_path.read_text().splitlines()]


# --- §6.3: the hook is a fact -----------------------------------------------------------


def test_the_hook_alone_is_enough_to_call_a_wake_compacted(controller):
    """No twenty-point fall anywhere; the session simply said it was summarising."""
    day = controller()
    day.note_wake(context={"totalTokens": 90_000, "percentage": 75.0})

    day.note_compaction("auto")
    note = day.note_wake(context={"totalTokens": 88_000, "percentage": 74.0})

    assert note["reinject_goal"] is True
    assert day.compactions == 1
    assert day.hook_compactions == 1
    row = rows(day)[-1]
    assert row["compacted"] is True and row["compacted_hook"] is True
    assert row["compacted_guessed"] is False


def test_the_heuristic_still_fires_on_a_session_with_no_hook_attached(controller):
    """§2.5's rule, unchanged. Every Phase 1 run replayed against this code, and
    `test_day_loop`'s scripted backend, have no hook — and must still be read."""
    day = controller()
    day.note_wake(context={"totalTokens": 90_000, "percentage": 75.0})
    note = day.note_wake(context={"totalTokens": 30_000, "percentage": 25.0})

    assert note["reinject_goal"] is True
    assert day.compactions == 1 and day.hook_compactions == 0
    assert rows(day)[-1]["compacted_guessed"] is True


def test_two_signals_that_disagree_are_recorded_rather_than_resolved(controller):
    """§6.3's first gain, and the discipline attached to it.

    Picking a winner in silence is what D4 was. Both readings go in the row, the
    disagreement is counted, and `meta.json` carries the count — so a day where the
    heuristic saw something the hook did not is a thing somebody can go and read.
    """
    day = controller()
    day.note_wake(context={"totalTokens": 90_000, "percentage": 75.0})

    # The heuristic sees a fall; the hook never fired.
    day.note_wake(context={"totalTokens": 30_000, "percentage": 25.0})
    assert day.compaction_disagreement == 1

    # The hook fires; the percentage barely moves.
    day.note_compaction("manual")
    day.note_wake(context={"totalTokens": 29_000, "percentage": 24.0})
    assert day.compaction_disagreement == 2

    # And they agree: nothing happened, and nothing is counted.
    day.note_wake(context={"totalTokens": 30_000, "percentage": 25.0})
    assert day.compaction_disagreement == 2

    meta = day.meta()
    assert meta["compaction_disagreement"] == 2
    assert meta["compactions"] == 2 and meta["compactions_hook"] == 1
    assert [e["trigger"] for e in meta["compact_events"]] == ["manual"]


def test_a_hook_that_fires_twice_between_wakes_is_one_compaction_each(controller):
    """The hook is edge-triggered per wake, so a burst is not swallowed."""
    day = controller()
    day.note_compaction("auto")
    day.note_compaction("auto")
    day.note_wake(context={})
    assert day.hook_compactions == 2
    assert day.compactions == 1, "one wake reports one compaction, and the count is the hook's"
    assert day.meta()["compactions_hook"] == 2


def test_the_preservation_list_says_what_to_keep_and_not_what_to_do(controller):
    """§6.3's second gain, and the caveat attached to it.

    `COMPACT_KEEP` is a list of things the summariser must not lose. It is not a
    procedure and not a policy — the summariser is a tool of the harness, and PLAN
    §3.1-8's rule that the evaluator is out of the agent's reach puts it on the same
    side of the line. Whether this SDK has an OUTPUT channel for it is a separate
    question the constant's own comment answers honestly.
    """
    for phrase in ("the current goal", "the bank box serial",
                   "the tile the character stands on", "which enemies are alive",
                   "what the reflexes did"):
        assert phrase in COMPACT_KEEP
    assert "Drop tool results older than the last two wakes." in COMPACT_KEEP


# --- §6.4: what goes back in front of the model ------------------------------------------


class Store:
    """The two methods §6.4 needs off a memory, and nothing else."""

    def __init__(self, identity="You are Anima, a warrior.", lessons=()):
        self._identity = identity
        self._lessons = list(lessons)
        self.asked: list[int] = []

    def identity(self) -> str:
        return self._identity

    def topk_for(self, event, *, goal="", k=None, dedupe=True):
        self.asked.append(k)
        return self._lessons[:k or 2]

    def opening_block(self, goal):
        return ""

    def wake_block(self, event):
        return ""


def test_a_wake_after_a_compaction_carries_the_goal_the_identity_and_three_lessons(
        controller):
    """§6.4, and the k that rises from two to three because of when this happens."""
    store = Store(lessons=["lessons/a.md — back off at 40%",
                           "lessons/b.md — bank each lot as you get it",
                           "lessons/c.md — the banker is south",
                           "lessons/d.md — never four ettins"])
    day = controller(memory=store)
    day.note_wake(context={"totalTokens": 90_000, "percentage": 75.0})
    note = day.note_wake(context={"totalTokens": 30_000, "percentage": 25.0})
    assert note["reinject_goal"] is True

    text = day.render_wake(Event("idle", 300, {"ticks": 112}),
                           reinject_goal=note["reinject_goal"])
    assert "(your goal, again: Bank what you earn.)" in text
    assert "You are Anima, a warrior." in text
    assert "[you wrote]" in text
    assert text.count("lessons/") == REINJECT_LESSONS_K
    assert "lessons/d.md" not in text
    assert store.asked == [REINJECT_LESSONS_K]


def test_what_was_reinjected_is_written_down_rather_than_inferred(controller):
    """§6.4's last line, and the distinction it turns on.

    `note_wake` returns what the NEXT message has to carry; the ROW says what the
    message that started THIS wake actually did. A record and an intention are
    different things, and Phase 1 could only infer that either had happened by looking
    at `compacted`.
    """
    day = controller(memory=Store())
    day.note_wake(context={"totalTokens": 90_000, "percentage": 75.0})
    assert rows(day)[-1]["reinjected"] == []

    note = day.note_wake(context={"totalTokens": 30_000, "percentage": 25.0})
    assert note["reinject"] == list(REINJECTED)
    assert rows(day)[-1]["reinjected"] == [], "nothing has been sent yet"

    day.render_wake(Event("idle", 300, {"ticks": 112}),
                    reinject_goal=note["reinject_goal"])
    day.note_wake(context={"totalTokens": 31_000, "percentage": 26.0})
    assert rows(day)[-1]["reinjected"] == ["goal", "identity", "lessons:3"]

    # And it is not carried a second time by a wake that did not reinject.
    day.render_wake(Event("idle", 400, {"ticks": 112}))
    day.note_wake(context={"totalTokens": 32_000, "percentage": 27.0})
    assert rows(day)[-1]["reinjected"] == []


def test_a_day_with_no_memory_reinjects_the_goal_and_nothing_else(controller):
    """§0.2's control arm. `--memory none` has to stay Phase 1 byte for byte."""
    day = controller()
    day.note_wake(context={"totalTokens": 90_000, "percentage": 75.0})
    day.note_wake(context={"totalTokens": 30_000, "percentage": 25.0})

    event = Event("idle", 300, {"ticks": 112})
    text = day.render_wake(event, reinject_goal=True)
    assert "(your goal, again: Bank what you earn.)" in text
    assert "[you wrote]" not in text
    assert day.reinjections == 0
    plain = day.render_wake(event)
    assert plain.startswith("[woke]") and "again" not in plain


def test_a_memory_that_throws_costs_the_wake_a_block_and_not_the_day(controller):
    """The rule `_memory_block` already followed, extended to §6.4's two calls."""

    class Broken(Store):
        def identity(self):
            raise RuntimeError("the directory went away")

        def topk_for(self, *a, **kw):
            raise RuntimeError("and so did the index")

    day = controller(memory=Broken())
    day.note_wake(context={"totalTokens": 90_000, "percentage": 75.0})
    day.note_wake(context={"totalTokens": 30_000, "percentage": 25.0})
    text = day.render_wake(Event("idle", 300, {"ticks": 112}), reinject_goal=True)

    assert "(your goal, again: Bank what you earn.)" in text
    assert day.memory_errors == 2
    assert "[day]" in text, "the report is still under the wake"


def test_compaction_is_not_a_reflection_trigger(controller):
    """§6.4's closing paragraph, as a shape rather than as prose.

    A compaction is a HARNESS event, not a world event. Nothing in the controller
    reaches for reflection when one happens — if it did, "what triggered the
    reflection" would have us in the answer.
    """
    day = controller(memory=Store())
    day.note_compaction("auto")
    note = day.note_wake(context={})
    assert set(note) == {"stop", "reinject_goal", "reinject", "row"}
    assert "reflect" not in json.dumps(rows(day)[-1])

"""Two days with no model in either of them (§10, §11's P2-A completion criterion).

`test_canned_bank_trip.py` asked whether the tools can express a bank trip;
`test_canned_warrior_day.py` asked whether they can express a day of fighting. This
file asks the question Phase 2 adds, and it is a question about the SEAM between two
days rather than about either one:

    **Does what the model wrote on day one reach the first message of day two?**

Every part of that sentence is driven by hand here. D1's tool calls are a fixed list —
one `set_goal`, one `goal_done`, one more `set_goal` left standing, two `remember`s —
and D2 is a fresh loop, a fresh controller, a fresh run directory and a fresh store
object, sharing exactly one thing with D1: the directory `memory/<persona>/`. If D2's
opening carries the lesson, then the whole of §1 and §5.2 works with no model in the
loop, and a B6 pair that fails afterwards is a fact about the MODEL.

Which is the same argument the two earlier canned files make, and the reason to pay
for a third: when a benchmark fails, the harness must already be innocent.

Two negatives are as load-bearing as the positive. §5.2 keeps `[you wrote]` OUT of the
situation report — a report rides on every tool result, so a memory in it is fifty
repetitions a day, and worse, it puts a recalled sentence in the one block whose every
other line is an observation. And §5.2's wake carries top-k only when the SET changed,
so a quiet stretch of identical wakes does not read the same two files back at the
model until it stops looking at them.
"""

from __future__ import annotations

import functools

import pytest

from anima_agent import judge
from anima_agent.anima2.mock_ext import WARRIOR_BANKER_SERIAL, make_combat_world
from anima_agent.body.loop import BodyLoop, Event
from anima_agent.body.sensed import SensedBody
from anima_agent.controller import day as day_mod
from anima_agent.controller.day import DayController
from anima_agent.memory import MemoryStore, set_active
from anima_agent.memory.store import OPENING_MAX_CHARS, WAKE_MAX_CHARS
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v2 import TOOLS_V2, make_report_fn

PERSONA = "anima@127.0.0.1:2594"
GOAL = "Live out the day and put what you earn in the bank."
IDENTITY = ("You are Anima, a warrior on 127.0.0.1:2594, in a pocket north of the "
            "bank with a healer, a banker and a provisioner.")

#: What D1 learns, in the model's own words. TWO lessons, and the difference between
#: them is §5.2's whole retrieval design rather than variety for its own sake: the
#: query at the opening is the day's GOAL sentence, and the query at a wake is the
#: EVENT. So one of these rides the opening and the other does not — and the one that
#: does not is not lost, it is what the damage wake and `recall` are for. A fixture in
#: which both lessons matched everything would hide exactly that.
LESSON_BANK = "the day I earned most was the day I banked each lot as soon as I had it"
LESSON_ETTIN = "two ettins at once took me to 39 of 150 and I left before the third"
PLACE = "the banker stands at the north end of the pocket and the box opens from there"

#: Slugs, spelled out because the assertion that matters is that D2 gets the FILE and
#: not a paraphrase of it (§1.3: one file, one lesson, one path).
BANK_PATH = "lessons/the-day-i-earned-most-was.md"
ETTIN_PATH = "lessons/two-ettins-at-once-took-me.md"


class Day:
    """One day: a body, a loop, a runner, a controller, and the store behind them.

    Built the way a run builds it — `tools/v2.TOOLS_V2` through the real `ToolRunner`,
    the real `make_report_fn`, the real `DayController` — because the thing under test
    is the wiring and a rig that shortcut any of it would be testing itself.
    """

    def __init__(self, tmp_path, name: str, *, memory: bool = True, tick: int = 0):
        self.ticks = {"n": tick}
        self.body = make_combat_world()
        self.sensed = SensedBody(self.body, tick_s=0)
        self.loop = BodyLoop(self.sensed, tick_s=0)
        self.loop.start()
        assert self.loop.wait_ready(5)
        self.log = RunLogger(tmp_path / "runs" / f"warrior_day-{name}")
        self.store = None
        if memory:
            self.store = MemoryStore(
                tmp_path / "memory" / PERSONA, PERSONA,
                run_id=self.log.run_id, model="claude-opus-5",
                session_id=f"session-{name}", tick_fn=lambda: self.ticks["n"],
                log_path=self.log.path("memory.jsonl"))
        set_active(self.store)
        self.controller = DayController(
            self.loop, goal=GOAL, memory=self.store, log=self.log,
            judge=functools.partial(judge.bank_deposit_min, min_gold=1)).start()
        self.runner = ToolRunner(
            self.loop, TOOLS_V2, self.log,
            functools.partial(judge.bank_deposit_min, min_gold=1),
            make_report_fn(self.loop, day_fn=self.controller.day_status))

    def call(self, name: str, **args):
        return self.runner.dispatch(name, args)

    def close(self) -> None:
        self.controller.close()
        self.loop.stop(5)
        set_active(None)


@pytest.fixture
def days(tmp_path):
    made: list[Day] = []

    def make(name: str, **kw) -> Day:
        day = Day(tmp_path, name, **kw)
        made.append(day)
        return day

    yield make
    for day in reversed(made):
        day.close()


def head(result) -> str:
    return (result.text or "").split("\n\n")[0]


def drive_d1(day: Day) -> None:
    """D1's canned hand: §10's "remember 2회 + set_goal 1회", plus what frames them.

    The two goals are not padding. One is finished (`goal_done`) so `## done` has an
    entry, and the second is left STANDING — because the sentence D2 has to be handed
    is "what you were in the middle of", and a day that tidily closed everything would
    prove the goal file round-trips without proving §5.2 carries an intention across
    the gap (which is what B4 will lean on, §1.4).
    """
    day.ticks["n"] = 120
    assert day.call("set_goal", text="find the banker and open the box", kind="bank").ok
    assert day.call("look").ok

    day.ticks["n"] = 412
    assert head(day.call("goal_done", note="the box is open at the north end")) == (
        'done: find the banker and open the box — "the box is open at the north end"')

    day.ticks["n"] = 812
    fight = day.call("remember", where="lesson", text=LESSON_ETTIN,
                     evidence="hp read 39/150 with two of them on me at (2589,409)")
    assert head(fight) == f"remembered as {ETTIN_PATH}"
    money = day.call("remember", where="lesson", text=LESSON_BANK,
                     evidence="banked 466 then 358 and finished on 1561")
    assert head(money) == f"remembered as {BANK_PATH}"
    place = day.call("remember", where="place", text=PLACE,
                     evidence=f"popup_request on 0x{WARRIOR_BANKER_SERIAL:08X} listed "
                              "Open Bankbox")
    assert head(place).startswith("remembered in places.md:")

    day.ticks["n"] = 1100
    assert day.call("set_goal", text="bank the 1466 gold I am carrying", kind="bank").ok
    day.store.append_journal("tick 1100: carrying 1466, walking south to the box")


# --- the criterion (§11's P2-A row) -------------------------------------------------

def test_day_two_opens_with_what_day_one_wrote(days):
    """**The completion criterion.** No model anywhere in this test.

    D1 writes; the process that wrote it is torn down; D2 is built from nothing but
    the directory. What comes back is §5.2's opening block: identity, the sentence D1
    was in the middle of, and the lesson — with its path, so the model can `recall`
    around it rather than having to trust a quotation.
    """
    d1 = days("d1")
    d1.store.set_identity(IDENTITY)
    assert "[you wrote]" not in d1.controller.opening(), (
        "D1 starts empty; a memory block on an empty store would mean the block is "
        "not reading the directory at all")
    drive_d1(d1)
    d1.close()

    d2 = days("d2")
    opening = d2.controller.opening()

    assert "[you wrote]" in opening
    assert LESSON_BANK in opening, opening
    assert BANK_PATH in opening, opening
    assert "[your goal] bank the 1466 gold I am carrying" in opening
    assert IDENTITY in opening
    assert GOAL in opening, "today's goal is still the last thing before the report"


def test_the_opening_block_stays_inside_its_budget(days):
    """§5.2: 1,200 characters, and §5.3 costs the day on that number."""
    d1 = days("d1")
    d1.store.set_identity(IDENTITY)
    for i in range(12):
        d1.store.write("lesson", f"lesson {i} about ettins, gold and the bank box",
                       evidence=f"seen at tick {i * 40}")
    d1.store.set_goal("bank the 1466 gold I am carrying")
    d1.close()

    d2 = days("d2")
    block = d2.store.opening_block(GOAL)
    assert len(block) <= OPENING_MAX_CHARS
    assert block.count("[you wrote]") == 1
    # Three lessons, not twelve: §5.2's k=3, and whole lines only (§1.3 — half a
    # lesson is a lesson that lies).
    assert block.count("lessons/") == 3


def test_a_day_without_memory_opens_exactly_as_phase_one_did(days):
    """§0.2's control arm, and the regression guard on this whole change.

    `--memory none` has to be Phase 1 byte for byte, or B6's D1 and its control are
    not the same day and the difference between them is partly ours.
    """
    plain = days("plain", memory=False)
    opening = plain.controller.opening()
    assert opening == f"{GOAL}\n\n{plain.controller.report()}"
    assert "[you wrote]" not in opening
    event = Event("idle", 100, {"ticks": 112})
    assert plain.controller.render_wake(event) == (
        f"[woke] {day_mod._wake_line(event)}\n{plain.controller.report()}")


# --- §5.2's two negatives -----------------------------------------------------------

def test_the_report_never_carries_a_memory(days):
    """§5.2: the report is observations only, and it rides on every tool result."""
    d1 = days("d1")
    d1.store.set_identity(IDENTITY)
    drive_d1(d1)
    d1.close()

    d2 = days("d2")
    assert d2.store.search("ettins", k=3), "the lesson is findable, so this is a real test"
    result = d2.call("look")
    assert "[you wrote]" not in result.text
    assert LESSON_ETTIN not in result.text and LESSON_BANK not in result.text
    assert "[you wrote]" not in d2.controller.report()


def test_a_wake_carries_memory_once_and_not_again(days):
    """§5.2: top-k rides a wake only when the SET changed."""
    d1 = days("d1")
    drive_d1(d1)
    d1.close()

    d2 = days("d2")
    hit = Event("damage", 300, {"amount": 15, "hits": 1, "hits_left": 96,
                                "hits_max": 150, "from": None, "name": "an ettin"})
    first = d2.controller.render_wake(hit)
    assert "[you wrote]" in first and LESSON_ETTIN[:30] in first
    assert first.index("[woke]") < first.index("[you wrote]") < first.index("[you]")

    again = d2.controller.render_wake(hit)
    assert "[you wrote]" not in again, (
        "the same two files a second time is the model learning to skip the block")


def test_the_wake_block_stays_inside_its_budget(days):
    d1 = days("d1")
    for i in range(8):
        # Six distinct leading words per lesson: §1.3's slug is the first six, and two
        # lessons that shared them would be one refused duplicate (§1.4), which would
        # make this a test of the dedupe rule instead of the budget.
        d1.store.write("lesson",
                       f"hurt {i} times by an ettin means backing off and healing "
                       "before anything else at all",
                       evidence=f"hp fell at tick {i * 90}")
    d1.close()
    d2 = days("d2")
    block = d2.store.wake_block(Event("damage", 300, {"name": "an ettin"}))
    assert 0 < len(block) <= WAKE_MAX_CHARS
    assert block.count("lessons/") == 2, "§5.2's k=2 on a wake"


def test_the_day_is_over_wake_carries_nothing(days):
    """§5.2's table has no row for `day_over`: a lesson under it cannot be acted on."""
    d1 = days("d1")
    drive_d1(d1)
    d1.close()
    d2 = days("d2")
    assert d2.store.topk_for(Event("day_over", 1200, {"reason": "day_over"})) == []


# --- what the seam is made of (§1, §11 R11) -----------------------------------------

def test_day_two_shares_a_directory_and_nothing_else(days):
    """PLAN §3.1-4: what survives is FILES, not a transcript and not a session."""
    d1 = days("d1")
    drive_d1(d1)
    d1_run, d1_session = d1.log.run_id, d1.store.session_id
    d1.close()

    d2 = days("d2")
    assert d2.log.run_id != d1_run
    assert d2.store.session_id != d1_session
    assert d2.store.root == d1.store.root
    assert d2.log.run_dir != d1.log.run_dir
    # The lesson names the day it was learned on, which is how `memory.jsonl` and the
    # file agree about a fact that outlived the run that produced it (§1.3).
    text = (d2.store.root / ETTIN_PATH).read_text()
    assert d1_run in text and d1_session in text


def test_the_day_can_assert_its_own_starting_condition(days):
    """§12 R11: D1's condition is "no lessons", asserted before a model runs."""
    d1 = days("d1")
    assert d1.store.stat()["lessons"] == 0
    drive_d1(d1)
    d1.close()
    d2 = days("d2")
    stat = d2.store.stat()
    assert stat["lessons"] == 2 and stat["files"] >= 5
    assert stat["persona"] == PERSONA and stat["bytes"] > 0
    assert len(stat["sha256"]) == 64


def test_the_journal_travels_with_the_directory_but_not_into_the_prompt(days):
    """§1.4: L3 reads the journal; the opening and `recall` never do."""
    d1 = days("d1")
    drive_d1(d1)
    d1.close()
    d2 = days("d2")
    assert "walking south to the box" in d2.store.journal_text()
    assert "walking south to the box" not in d2.controller.opening()

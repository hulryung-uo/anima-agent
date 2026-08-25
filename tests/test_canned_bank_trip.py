"""The bank trip, with no model in it (POC-IMPL §D24, §11).

The point of this file is attribution. When a real episode fails there are two
suspects — the model chose badly, or the harness cannot express the trip — and no way
to tell them apart from the transcript alone. So the trip is driven here by a fixed
list of tool calls: if these pass, a failed episode is the model's, and if they break,
every episode result that day is suspect regardless of what the model did.

Six sequences. Two that must reach a passing verdict (the popup route and the `say`
route — the shard offers both, so the harness has to support both), and four that must
fail in a *named* way. The negatives are not padding: each one is a mistake a model
will actually make, and each has to produce a result line that says what went wrong
rather than a silent nothing. A harness in which "dropped into a closed box" and
"deposited successfully" look alike cannot be used to judge anything.

Every sequence writes a real `tool_calls.jsonl`, and the `judge_value_after` column is
asserted per call — a run log that does not carry the verdict is not evidence (§9.4).
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass

import pytest

from anima_agent import judge
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.scenarios.mock_bank import MOCK_BANK, scenario
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v0 import TOOLS_V0, make_report_fn

BANKER = "0x00002001"
GOLD = "0x00000800"
BOX = "0x00000A01"
PACK = "0x00000401"

#: The banker's menu index for Open Bankbox. Read off the `popup_request` result in a
#: real episode; fixed here because a canned sequence has nobody to read it.
BANKBOX = 1

LOOK = ("look", {})
WALK_TO_BANKER = ("walk_to", {"x": 118, "y": 104, "reach": None})
WALK_HOME = ("walk_to", {"x": 100, "y": 100, "reach": None})
ASK_MENU = ("popup_request", {"serial": BANKER})
OPEN_BOX = ("popup_select", {"serial": BANKER, "index": BANKBOX})
SAY_BANK = ("say", {"text": "bank", "mode": "normal"})
LIFT_ALL = ("pick_up", {"serial": GOLD, "amount": None})
LIFT_ONE = ("pick_up", {"serial": GOLD, "amount": 1})
DEPOSIT = ("drop_into", {"container": BOX, "serial": None})
STEP_SOUTH = ("walk", {"dir": 4, "steps": 1})


@dataclass
class Trip:
    """One canned sequence: what each call said, and how it was scored."""

    results: list
    rows: list[dict]
    verdict: judge.Verdict
    log: RunLogger

    def lines(self) -> list[str]:
        """Each call's §7 result phrase — the outcome line, without the report.

        Read off `Outcome.text` rather than sliced out of `result.text`, because
        `look`'s phrase is deliberately empty (its answer IS the report) and slicing
        would silently turn that into the report's first line.
        """
        return [(r.outcome.text or "").split("\n")[0] for r in self.results]

    def kinds(self) -> list[str]:
        return [r.outcome.kind for r in self.results]

    def banked(self) -> list[int | None]:
        return [row["judge_value_after"] for row in self.rows]


@pytest.fixture
def trip(tmp_path):
    """Run a list of `(tool, args)` against a fresh scenario-M world."""
    loops: list[BodyLoop] = []

    def run(calls, *, scen=MOCK_BANK, name="mock_bank") -> Trip:
        loop = BodyLoop(SensedBody(scen.make_body(), tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"{name}-{len(loops):02d}")
        # The baseline is asserted before anything happens: a run that starts with the
        # gold already banked proves nothing about the trip (§10.1).
        assert scen.baseline(loop.snapshot().obs).passed
        runner = ToolRunner(
            loop, TOOLS_V0, log,
            functools.partial(scen.judge, min_gold=scen.min_gold),
            make_report_fn(loop))
        results = [runner.dispatch(tool, args) for tool, args in calls]
        rows = [json.loads(line)
                for line in log.tool_calls_path.read_text().splitlines()]
        return Trip(results, rows, scen.verdict(loop.snapshot().obs), log)

    yield run
    for loop in loops:
        loop.stop(5)


# --- the two that must work ------------------------------------------------------------


def test_the_popup_route_banks_the_gold(trip):
    """Look, walk, ask the banker for a menu, open the box, lift, drop. Six calls.

    Nothing in this sequence is encoded anywhere in the harness — there is no tool that
    banks gold, and the order is the only thing being proven possible.
    """
    t = trip([LOOK, WALK_TO_BANKER, ASK_MENU, OPEN_BOX, LIFT_ALL, DEPOSIT])

    assert t.lines() == [
        "",
        f"arrived: at (116,102), 2 tiles from (118,104) "
        f"(that tile is occupied by {BANKER})",
        f"menu for {BANKER} (dist 2): [0] Open Paperdoll [1] Open Bankbox "
        "[2] Buy [3] Sell",
        f"selected [1] Open Bankbox on {BANKER}. bank box {BOX} open (0 items)"
        " — container worn on you; drop target ok",
        f"lifted {GOLD} gold x250 onto your cursor",
        f"{GOLD} gold x250 is now in bank box {BOX}",
    ]
    assert t.kinds() == ["done", "arrived", "done", "done", "done", "done"]
    assert all(r.ok for r in t.results)

    assert t.verdict.passed
    assert (t.verdict.banked, t.verdict.carried) == (250, 0)
    assert t.banked() == [0, 0, 0, 0, 0, 250]
    assert t.rows[-1]["judge_passed_after"] is True
    assert [r["judge_passed_after"] for r in t.rows[:-1]] == [False] * 5


def test_the_say_route_banks_the_gold_too(trip):
    """The shard opens a box for the word "bank" as well as for the menu, so the
    harness has to support both — a model that finds the shorter route must not be
    punished for it (§7 minor)."""
    t = trip([LOOK, WALK_TO_BANKER, SAY_BANK, LIFT_ALL, DEPOSIT])

    assert t.lines()[2] == ('said "bank". journal: '
                            "Anima: Bank container has 0 items, 0 stones")
    assert t.lines()[4] == f"{GOLD} gold x250 is now in bank box {BOX}"
    assert t.verdict.passed and t.verdict.banked == 250
    assert t.banked() == [0, 0, 0, 0, 250]


# --- the four that must fail, and say why --------------------------------------------------


def test_depositing_before_the_box_exists_says_the_box_is_not_there(trip):
    """The most likely first mistake: the box's serial is in no observation until a
    banker opens one, so the call is refused before it is sent rather than vanishing
    into a shard that answers a bad serial with silence."""
    t = trip([LOOK, WALK_TO_BANKER, LIFT_ALL, DEPOSIT])

    assert t.lines()[-1] == (f"unknown serial {BOX}: "
                             "not in current observation — call look")
    assert t.kinds()[-1] == "refused"
    assert t.results[-1].ok, "a refusal is information, not an error"
    assert not t.verdict.passed
    assert (t.verdict.banked, t.verdict.box) == (0, None)
    assert t.banked() == [0, 0, 0, 0]


def test_opening_the_box_from_out_of_range_gets_no_confirmation(trip):
    """The entry was live when the menu was fetched and we walked away before clicking.
    ServUO drops the selection with no reply at all, and the menu is consumed anyway —
    so without the distance in the result there is nothing to learn from (§D17)."""
    t = trip([LOOK, WALK_TO_BANKER, ASK_MENU, WALK_HOME, OPEN_BOX])

    # 16, not 18: `walk_to` stops within its slop of the tile it was given, and the
    # result names the distance it ACTUALLY measured rather than the one we asked for.
    assert t.lines()[-1] == ("selected [1] but no bank confirmation within 3 ticks "
                             "(dist 16; this entry needs ≤12)")
    assert t.kinds()[-1] == "no_change"
    assert not t.verdict.passed and t.verdict.box is None
    assert t.banked() == [0, 0, 0, 0, 0]


def test_walking_after_opening_the_box_makes_the_deposit_bounce(trip):
    """§D4, end to end. The box is still in the observation, the drop is accepted, and
    the gold is back in the pack a moment later with nothing on the wire to say so."""
    t = trip([LOOK, WALK_TO_BANKER, ASK_MENU, OPEN_BOX, STEP_SOUTH, LIFT_ALL, DEPOSIT])

    assert t.lines()[-1] == (
        f"bounced: {GOLD} is back in backpack {PACK} "
        "(bank box was closed — you walked after opening it; re-open it)")
    assert t.kinds()[-1] == "bounced"
    assert t.results[-1].ok
    assert not t.verdict.passed
    assert (t.verdict.banked, t.verdict.carried) == (0, 250)
    assert t.banked() == [0, 0, 0, 0, 0, 0, 0]


def test_lifting_one_coin_banks_one_coin(trip):
    """§D2's bug as a scored sequence. Everything reports success, the box really does
    contain gold, and the verdict still fails — because `carried == 0` is part of the
    definition and a trip that banks one coin of 250 has not deposited the gold."""
    t = trip([LOOK, WALK_TO_BANKER, ASK_MENU, OPEN_BOX, LIFT_ONE, DEPOSIT])

    assert t.lines()[4].startswith("lifted 1 of 250: remaining 249 gold is now 0x")
    assert t.lines()[4].endswith(f"in backpack {PACK}")
    assert t.lines()[5] == f"{GOLD} gold is now in bank box {BOX}"
    assert t.kinds()[-1] == "done", "every call succeeded; the TRIP did not"
    assert not t.verdict.passed
    assert (t.verdict.banked, t.verdict.carried) == (1, 249)
    assert t.banked() == [0, 0, 0, 0, 0, 1]


# --- what the log has to carry --------------------------------------------------------------


def test_the_run_log_holds_the_whole_trip(trip):
    t = trip([LOOK, WALK_TO_BANKER, ASK_MENU, OPEN_BOX, LIFT_ALL, DEPOSIT])

    assert [r["tool_name"] for r in t.rows] == [
        "look", "walk_to", "popup_request", "popup_select", "pick_up", "drop_into"]
    assert [r["tool_call_idx"] for r in t.rows] == [0, 1, 2, 3, 4, 5]
    assert all(r["ok"] for r in t.rows)
    # The report the model was shown before each call, and the observation behind it.
    assert t.rows[0]["report_before"] is None, "nothing was shown before the first call"
    assert t.rows[1]["report_before"].startswith("[you] Anima")
    assert set(t.rows[1]["obs_before"]) <= {
        "player", "mobiles", "items", "new_journal", "pending_target", "gumps", "popup"}
    # The bank confirmation is on the call that caused it, not lost between calls (§D6).
    assert "Bank container has 0 items" in json.dumps(t.rows[3]["journal_during"])
    assert all(r["duration_ms"] >= 0 for r in t.rows)


def test_a_scenario_with_no_gold_fails_its_own_baseline():
    """A fixture that cannot be failed is a fixture that proves nothing. §10.1 wants
    this classified as `fixture_failed`, never as a model failure."""
    empty = scenario(gold=0)
    body = empty.make_body()
    body.observe()
    verdict = empty.baseline(body.observe())
    assert not verdict.passed
    assert "carrying 0, expected 250" in verdict.reason

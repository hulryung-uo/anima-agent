"""The six watchers: one shape each must catch, and one normal run all six stay quiet on.

PHASE1-IMPL §5 and §10. The discipline is the PoC's `test_classify`: a detector is only
as good as its silence, and a watcher that fires on an ordinary day is worse than none —
it spends the model's attention and, once ignored, hides the run it was written for. So
every catching test has a mirror, and the last test in this file drives a whole quiet
run through the board and asserts nothing at all came out.

The second thing under test is the principle itself: **watchers never act**. Nothing here
hands a watcher a body, and `test_a_watcher_has_no_way_to_touch_the_body` says so
mechanically, because that separation is what anima2's alarm-and-repair-in-one-function
lost (`AUDIT §56.1`).
"""

from __future__ import annotations

from anima_agent.anima2.contract import Attack
from anima_agent.anima2.mock_ext import make_combat_world
from anima_agent.body.sensed import SensedBody
from anima_agent.watchers import (
    COST_THRESHOLDS,
    QUIET_TICKS,
    WEDGE_TICKS,
    Alarm,
    BudgetWatcher,
    DeathWatcher,
    LoopWatcher,
    NothingLandsWatcher,
    ProgressWatcher,
    WatcherBoard,
    WedgeWatcher,
)

from conftest import ETTIN_SERIALS

STAND = (2587, 408)


# --- ProgressWatcher ---------------------------------------------------------------


def test_no_progress_fires_when_nothing_at_all_has_moved():
    """`village.py:1001` — reward, steps, speech and position flat together."""
    watcher = ProgressWatcher()
    fired = None
    for tick in range(QUIET_TICKS + 2):
        fired = watcher.note(tick, pos=STAND, banked=0, kills=0) or fired
    assert fired is not None
    assert fired.name == "NO PROGRESS"
    assert "banked 0" in fired.text and "(2587,408)" in fired.text


def test_no_progress_stays_quiet_while_any_one_signal_moves():
    """A warrior mid-bandage does not move; a warrior between kills earns nothing. Each
    alone is a normal minute, and firing on either would be noise inside one."""
    watcher = ProgressWatcher()
    for tick in range(QUIET_TICKS * 2):
        pos = (STAND[0] + tick % 3, STAND[1])
        assert watcher.note(tick, pos=pos, banked=0, kills=0) is None


def test_a_finished_tool_counts_as_progress_even_standing_still():
    """`attack` from one tile for four minutes is a fight, not a stuck day."""
    watcher = ProgressWatcher()
    for tick in range(QUIET_TICKS * 2):
        acted = tick % 50 == 0
        assert watcher.note(tick, pos=STAND, banked=0, kills=0, acted=acted) is None


def test_no_progress_says_it_once_per_window_and_not_once_per_tick():
    """`FRAME OVERDUE` printed 3,881 lines in one run (`village.py:1379-1382`)."""
    watcher = ProgressWatcher()
    fired = [watcher.note(t, pos=STAND, banked=0, kills=0) for t in range(QUIET_TICKS * 3)]
    assert len([f for f in fired if f]) == 2


# --- WedgeWatcher ------------------------------------------------------------------


def test_a_wedge_that_comes_back_is_reported_and_a_single_one_is_not():
    """The first wedge belongs to `StuckReflex`; the second is the evidence it is not
    going to be enough (§3.2)."""
    watcher = WedgeWatcher()
    assert watcher.note_wedge(10, "(2587,408)") is None
    fired = watcher.note_wedge(80, "(2587,408)")
    assert fired is not None and fired.name == "WEDGED WALK"
    assert "x2 at (2587,408)" in fired.text


def test_two_wedges_at_different_tiles_are_two_problems_not_one():
    watcher = WedgeWatcher()
    assert watcher.note_wedge(10, "(1,1)") is None
    assert watcher.note_wedge(20, "(2,2)") is None


def test_steps_that_go_nowhere_for_long_enough_are_a_wedge_on_their_own():
    """The `SensedBody.act` hook: a step issued from a tile that never changes."""
    watcher = WedgeWatcher()
    fired = [watcher.note_walk(t, STAND) for t in range(WEDGE_TICKS * 3)]
    assert [f for f in fired if f], "steps from one tile for 180 ticks are a wedge"


def test_a_walk_that_is_working_never_wedges():
    watcher = WedgeWatcher()
    for tick in range(WEDGE_TICKS * 4):
        assert watcher.note_walk(tick, (STAND[0] + tick, STAND[1])) is None


# --- LoopWatcher -------------------------------------------------------------------


def test_the_same_call_three_times_running_is_reported():
    """The PoC's own classification checklist (b), `docs/RUNS.md:58`."""
    watcher = LoopWatcher()
    args = {"serial": 0x40001234}
    assert watcher.note_tool(1, "look", args, "done") is None
    assert watcher.note_tool(2, "look", args, "done") is None
    fired = watcher.note_tool(3, "look", args, "done")
    assert fired is not None and "3 times running" in fired.text


def test_the_same_tool_with_different_arguments_is_not_a_loop():
    watcher = LoopWatcher()
    for i in range(6):
        assert watcher.note_tool(i, "walk_to", {"x": i, "y": 0}, "arrived") is None


def test_three_interrupts_of_one_tool_name_the_reflex_that_keeps_doing_it():
    """Risk R1 (§12): every part behaves as designed and the day fills with interrupts.

    The threshold that causes it lives in the reflex and nowhere else (§1.2(a)), so the
    causal fact is one the model cannot otherwise see."""
    watcher = LoopWatcher()
    text = "survive took the body — hp 39/150, 3 hostiles within 6"
    fired = None
    for i in range(3):
        fired = watcher.note_tool(i, "attack", {"serial": 0x3001, "max_seconds": 60},
                                  "interrupted", text) or fired
    assert fired is not None
    assert "interrupted 3 times running" in fired.text
    assert "by survive" in fired.text
    assert "keep happening" in fired.text


def test_a_tool_that_starts_working_again_clears_its_interrupt_run():
    watcher = LoopWatcher()
    text = "survive took the body — hp 39/150"
    watcher.note_tool(1, "attack", {"serial": 0x3001}, "interrupted", text)
    watcher.note_tool(2, "attack", {"serial": 0x3001}, "interrupted", text)
    watcher.note_tool(3, "attack", {"serial": 0x3002}, "killed", "it is dead")
    assert watcher.note_tool(4, "attack", {"serial": 0x3001}, "interrupted", text) is None


# --- BudgetWatcher -----------------------------------------------------------------


def test_each_dollar_threshold_is_crossed_once():
    watcher = BudgetWatcher()
    fired = [watcher.note_wake(t, spent_usd=usd, ticks_left=900 - t)
             for t, usd in enumerate([1.0, 6.1, 6.9, 8.2, 9.0, 10.4])]
    said = [f for f in fired if f]
    assert len(said) == len(COST_THRESHOLDS)
    assert "$6.10 of $10 spent, 899 ticks left" in said[0].text


def test_a_cheap_day_says_nothing_about_money():
    watcher = BudgetWatcher()
    for tick in range(20):
        assert watcher.note_wake(tick, spent_usd=0.05 * tick, context_frac=0.2) is None


def test_a_context_window_at_eighty_percent_is_said_once():
    """§12 R3: the model knowing compaction is coming is the difference between losing
    the goal and restating it."""
    watcher = BudgetWatcher()
    assert watcher.note_wake(1, context_frac=0.79) is None
    fired = watcher.note_wake(2, context_frac=0.83)
    assert fired is not None and fired.name == "context"
    assert "83%" in fired.text
    assert watcher.note_wake(3, context_frac=0.91) is None


# --- DeathWatcher ------------------------------------------------------------------


def test_death_and_resurrection_are_two_edges_and_one_count():
    watcher = DeathWatcher()
    assert watcher.note(1, dead=False, pos=STAND) is None
    died = watcher.note(2, dead=True, pos=(2589, 406))
    assert died is not None and died.name == "DIED" and "(2589,406)" in died.text
    assert watcher.note(3, dead=True, pos=(2589, 406)) is None
    back = watcher.note(65, dead=False, pos=(2575, 408))
    assert back is not None and back.name == "BACK ALIVE" and "63 ticks" in back.text
    assert watcher.count == 1
    assert watcher.last.ticks_dead == 63


def test_a_day_that_starts_on_a_ghost_still_counts_the_death():
    """`deaths == 0` is half of B1's verdict (PLAN §6) and has to mean what it says."""
    watcher = DeathWatcher()
    assert watcher.note(1, dead=True, pos=STAND) is not None
    assert watcher.count == 1


def test_a_day_with_no_deaths_counts_none_and_says_nothing():
    watcher = DeathWatcher()
    for tick in range(200):
        assert watcher.note(tick, dead=False, pos=STAND) is None
    assert watcher.count == 0


def test_deaths_are_counted_from_the_observation_and_not_from_a_claim():
    """The whole reason this reads `PlayerView.dead`: a run scored on the agent's
    account of its day has scored the agent's narration (PLAN §3.1-3)."""
    body = make_combat_world(ettins=1, pinned=True)
    sensed = SensedBody(body, tick_s=0.4)
    watcher = DeathWatcher()
    for tick in range(5):
        obs = sensed.observe()
        watcher.note(tick, dead=obs.player.dead, pos=(obs.player.pos.x, obs.player.pos.y))
    assert watcher.count == 0
    body.hurt(body.player.serial, 999)
    obs = sensed.observe()
    watcher.note(9, dead=obs.player.dead, pos=(obs.player.pos.x, obs.player.pos.y))
    assert watcher.count == 1


# --- NothingLandsWatcher -----------------------------------------------------------


def test_nothing_lands_fires_on_kills_and_gold_with_an_empty_bank_box():
    watcher = NothingLandsWatcher()
    fired = watcher.note(400, kills=6, looted_gold=890, banked=0)
    assert fired is not None and fired.name == "NOTHING LANDS"
    assert "6 kills and 890 gold looted" in fired.text


def test_nothing_lands_is_quiet_once_anything_has_landed():
    watcher = NothingLandsWatcher()
    assert watcher.note(400, kills=6, looted_gold=890, banked=143) is None


def test_a_warrior_three_kills_into_a_morning_is_not_yet_a_failure():
    """Kills alone are not the shape — a fighter that has not walked to a banker yet is
    having a normal day."""
    watcher = NothingLandsWatcher()
    assert watcher.note(100, kills=2, looted_gold=300, banked=0) is None
    assert watcher.note(120, kills=6, looted_gold=0, banked=0) is None


# --- the board ---------------------------------------------------------------------


def test_the_board_derives_tool_calls_from_the_report_s_own_action_ring():
    """No edit to `ToolRunner` needed for `LoopWatcher` to see a repeat: `[last actions]`
    is the same data one tick later, keyed by a monotonic `tool_call_idx`."""
    board = WatcherBoard()
    body = make_combat_world(ettins=0)
    sensed = SensedBody(body, tick_s=0.4)
    sensed.observe()
    fired = []
    for idx in range(3):
        sensed.record_action("look", {"serial": 0x2001}, "done", "a banker", idx)
        fired += board.observe(sensed.snapshot(), tick=idx)
    assert [a.name for a in fired] == ["!stalled"]


def test_a_report_rendered_twice_cannot_make_one_call_count_twice():
    board = WatcherBoard()
    body = make_combat_world(ettins=0)
    sensed = SensedBody(body, tick_s=0.4)
    sensed.observe()
    sensed.record_action("look", {}, "done", "", 1)
    snap = sensed.snapshot()
    assert board.observe(snap, tick=1) == []
    assert board.observe(snap, tick=2) == []
    assert board.observe(snap, tick=3) == []


def test_hooking_dispatch_directly_turns_the_derived_path_off():
    """The same call must not arrive by both roads and be counted twice."""
    board = WatcherBoard()
    body = make_combat_world(ettins=0)
    sensed = SensedBody(body, tick_s=0.4)
    sensed.observe()
    for idx in range(2):
        board.note_tool(idx, "look", {}, "done", "")
        sensed.record_action("look", {}, "done", "", idx)
    assert board.observe(sensed.snapshot(), tick=2) == []
    assert board.note_tool(3, "look", {}, "done", "") is not None


def test_the_board_shows_at_most_three_alarms_newest_first():
    board = WatcherBoard()
    board.note_wake(1, spent_usd=6.5)
    board.note_wake(2, spent_usd=8.5)
    board.note_wake(3, spent_usd=10.5)
    board.death.note(4, dead=False)
    board.death.note(5, dead=True, pos=STAND)
    shown = board.alarms(6)
    assert len(shown) == 3
    assert shown[0].name == "DIED"
    assert len(board.all_alarms()) == 4


def test_a_quiet_normal_run_produces_no_alarms_at_all():
    """The mirror of every test above, and the one that matters most.

    A hundred ticks of an ordinary fight: the warrior stands in the staged pocket, an
    ettin walks in and hits it, tools finish, nothing is wedged, nothing repeats, the
    bank box is untouched because the day has not gone there yet. Six watchers, zero
    lines. A detector that fires here would be spending the model's attention on every
    report of a day that is going fine.
    """
    board = WatcherBoard()
    body = make_combat_world(ettins=1, pinned=False, ettin_damage=(1, 2))
    sensed = SensedBody(body, tick_s=0.4)
    sensed.act(Attack(serial=ETTIN_SERIALS[0]))
    fired = []
    for tick in range(100):
        sensed.observe()
        if tick % 20 == 0:
            sensed.record_action("look", {"serial": tick}, "done", "you see", tick)
        fired += board.observe(sensed.snapshot(), tick=tick, banked=0,
                               kills=tick // 40, looted_gold=0)
        board.note_wake(tick, spent_usd=0.004 * tick, context_frac=0.1)
    assert fired == [], [a.line() for a in fired]
    assert board.alarms(100) == []
    assert board.deaths == 0


def test_a_watcher_has_no_way_to_touch_the_body():
    """§5, principle 1. anima2 had the alarm and the repair in one function in several
    places, and "the alarm fired exactly on time and the warrior died anyway" was the
    consequence (`AUDIT §56.1`)."""
    board = WatcherBoard()
    for watcher in board.watchers:
        assert not any(hasattr(watcher, name)
                       for name in ("act", "body", "submit", "make_activity", "step"))
    assert isinstance(board.death.note(1, dead=True, pos=STAND), Alarm)

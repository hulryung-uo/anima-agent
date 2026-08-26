"""The day loop: what wakes the model, what does not, and what a wake costs (§2, §10).

P1-E's completion criterion names four things this file has to hold down — the 200ms
damage window, `IDLE_WAKE_TICKS`, `day_over` not waiting for an answer, and the three
budget thresholds — plus §2.5's compaction detection. Every one of them is a rule about
COST, and cost is the one property of a day that no amount of watching a transcript will
show you: a run that woke the model forty times too often looks, in the transcript,
exactly like a run that did not.

So the tests are written against the rule and not against a run. The loop's thread is
never started here. `_observe` is called by hand with a snapshot taken by hand, which is
exactly what `BodyLoop.run` does with it, and the whole file is deterministic — a timing
test that fails once a fortnight teaches a project to re-run its suite instead of reading
it.

The two exceptions are marked where they occur: `test_two_reports_never_overlap` is about
a lock and therefore has to run two threads, and `test_a_scripted_day_runs_end_to_end`
starts the loop because it is the one test that asks whether the pieces fit together.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import time

import pytest

from anima_agent import judge
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.controller import day as day_mod
from anima_agent.controller.day import (
    COST_CAP_USD,
    COST_NARROW_USD,
    COST_SLOW_USD,
    DAMAGE_COALESCE_S,
    DAY_TICKS,
    IDLE_WAKE_TICKS,
    DayClock,
    DayController,
)
from anima_agent.llm.backend import EpisodeResult
from anima_agent.obs import report as report_mod
from anima_agent.runlog import RunLogger
from anima_agent.scenarios.mock_day import scenario as day_scenario
from anima_agent.tools.v0 import make_report_fn
from anima_agent.tools.v1 import TOOLS_V1

PLAYER = 0x1
ETTIN_A = 0x00003001


# --- the rig ---------------------------------------------------------------------------


class Hand:
    """A body loop driven by hand: one observe per `tick()`, no thread, no clock.

    `BodyLoop.run` does exactly this — observe, bump `ticks`, call `on_tick` — so a
    controller driven from here sees what it sees in production, in an order a test can
    state. What it does NOT get is the reflex phase and the activity step, which is the
    point: this file is about the controller, and `test_loop_reflex.py` is about those.
    """

    def __init__(self, body, *, reflexes=None):
        self.body = body
        self.sensed = SensedBody(body, tick_s=0)
        self.loop = BodyLoop(self.sensed, tick_s=0, reflexes=list(reflexes or []))
        self.sensed.observe()
        self.loop.ticks = 1

    def tick(self, n: int = 1) -> None:
        for _ in range(n):
            self.sensed.observe()
            self.loop.ticks += 1
            observer = self.loop.on_tick
            if observer is not None:
                observer(self.loop.snapshot(), self.loop.ticks)

    def skip(self, n: int) -> None:
        """Advance the tick counter without observing — a quiet stretch, cheaply."""
        self.loop.ticks += n

    def drain(self, controller: DayController) -> list:
        out = []
        while True:
            try:
                out.append(controller.events.get_nowait())
            except Exception:
                return out


@pytest.fixture
def hand(combat_world):
    made: list[Hand] = []

    def make(**world):
        rig = Hand(combat_world(**world))
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.sensed.close()


def controller_for(rig: Hand, **kwargs) -> DayController:
    kwargs.setdefault("judge", lambda obs: judge.bank_deposit_min(obs, min_gold=1))
    kwargs.setdefault("day_ticks", DAY_TICKS)
    kwargs.setdefault("goal", "Live out the day.")
    return DayController(rig.loop, **kwargs).start()


def kinds(events) -> list[str]:
    return [e.kind for e in events]


# --- the clock (§2.1) ------------------------------------------------------------------


def test_the_clock_counts_ticks_and_not_seconds(hand):
    """§2.1. A model that thinks for a minute has spent that minute of its day, because
    the loop kept observing — which is the only reading under which our 1200 ticks and
    anima2's 1200 ticks are the same benchmark."""
    rig = hand()
    clock = DayClock(rig.loop, day_ticks=10).start()
    assert clock.elapsed() == 0 and clock.remaining() == 10 and not clock.over()
    rig.tick(9)
    assert clock.elapsed() == 9 and not clock.over()
    rig.tick(1)
    assert clock.over() and clock.remaining() == 0


def test_the_wall_clock_is_a_net_and_not_the_clock(hand):
    """§2.1's safety net: a day that has not advanced a tick in an hour still ends."""
    rig = hand()
    clock = DayClock(rig.loop, day_ticks=DAY_TICKS, wall_s=0.0).start()
    assert clock.wall_over() and not clock.over()


# --- damage: one wake per 200ms window (§2.2) ------------------------------------------


def test_three_hits_inside_one_window_are_one_wake(hand):
    """§2.2's coalescing rule, and the single most expensive thing to get wrong.

    An ettin swinging every two seconds against a warrior with two friends produces a
    0x0B every few ticks. One wake per event is the difference between §2.7's $4 day and
    a $40 one, and the model gains nothing from being told about the second hit before
    it has answered the first.
    """
    rig = hand(ettins=1)
    controller = controller_for(rig)
    for amount in (7, 11, 9):
        rig.body.hurt(PLAYER, amount)
        rig.tick()
    assert kinds(rig.drain(controller)) == [], "the window is still open"

    time.sleep(DAMAGE_COALESCE_S)
    rig.tick()
    events = rig.drain(controller)
    assert kinds(events) == ["damage"]
    assert events[0].data["amount"] == 27
    assert events[0].data["hits"] == 3
    assert events[0].data["hits_left"] == rig.sensed.obs.player.hits


def test_a_hit_after_the_window_is_a_second_wake(hand):
    """The window closes; it does not swallow the rest of the fight."""
    rig = hand(ettins=1)
    controller = controller_for(rig)
    rig.body.hurt(PLAYER, 5)
    rig.tick()
    time.sleep(DAMAGE_COALESCE_S)
    rig.tick()
    rig.body.hurt(PLAYER, 6)
    rig.tick()
    time.sleep(DAMAGE_COALESCE_S)
    rig.tick()
    events = [e for e in rig.drain(controller) if e.kind == "damage"]
    assert [e.data["amount"] for e in events] == [5, 6]


def test_damage_already_queued_is_merged_into_the_wake_it_would_repeat(hand):
    """The other half of coalescing (§2.2): hits that arrived while the model was busy.

    Two damage events sitting in the queue are one thing that happened to the character.
    Anything of a DIFFERENT kind is left alone — it is a different fact, and it will be
    the next wake.
    """
    rig = hand(ettins=1)
    controller = controller_for(rig)
    rig.loop.publish("damage", {"amount": 10, "hits": 1, "hits_left": 140, "hits_max": 150})
    rig.loop.publish("damage", {"amount": 5, "hits": 1, "hits_left": 135, "hits_max": 150})
    rig.loop.publish("corpse", {"corpse": 1, "killed": 2})

    wake = controller.await_wake()
    assert wake.kind == "damage" and wake.data["amount"] == 15 and wake.data["hits"] == 2
    assert controller.await_wake().kind == "corpse", "the corpse was not swallowed"


def test_the_wake_line_says_what_happened_before_the_report(hand):
    """§2.2's message shape, and §3.3's rule that a reflex is reported as a FACT."""
    rig = hand(ettins=1)
    controller = controller_for(rig)
    damage = day_mod.Event("damage", 40, {"amount": 15, "hits": 1, "hits_left": 96,
                                          "hits_max": 150, "from": "0x00003001 (an ettin)"})
    text = controller.render_wake(damage)
    assert text.splitlines()[0] == (
        "[woke] damage: 15 from 0x00003001 (an ettin) · your hp 96/150")
    assert "[you] Anima" in text, "a wake with no report gives the model nothing to read"

    released = day_mod.Event("reflex_released", 60, {
        "reflex": "survive", "note": "hp 118/150 after 2 bandages", "held_ticks": 30})
    assert controller.render_wake(released).splitlines()[0] == (
        "[woke] reflex released: survive — hp 118/150 after 2 bandages (held 30 ticks)")


# --- the other event sources (§2.2's table) --------------------------------------------


def test_the_first_crossing_under_forty_percent_is_one_event(hand):
    """§2.2: `hp_floor` fires on the FIRST crossing and re-arms on the way back up.

    It is not a second copy of `SurviveReflex`'s threshold in any sense that matters —
    it decides nothing, it names a crossing. §1.2(a)'s failure was a threshold copy that
    could DISAGREE with the reflex about what to do; this one has nothing to disagree
    about.
    """
    rig = hand(ettins=1)
    controller = controller_for(rig)
    rig.body.hurt(PLAYER, 100)          # 150 -> 50, still 33%... no: 50/150 = 33%
    rig.tick()
    first = [e for e in rig.drain(controller) if e.kind == "hp_floor"]
    assert len(first) == 1 and first[0].data["hits"] == 50

    rig.body.hurt(PLAYER, 10)
    rig.tick()
    assert [e for e in rig.drain(controller) if e.kind == "hp_floor"] == []

    rig.body.player.hits = 150
    rig.tick()
    rig.body.hurt(PLAYER, 120)
    rig.tick()
    assert len([e for e in rig.drain(controller) if e.kind == "hp_floor"]) == 1


def test_death_and_coming_back_are_both_wakes(hand):
    """`DeathWatcher` COUNTS the edge (§5); this publishes it. Two readers, one edge."""
    rig = hand(ettins=1, hits=10)
    controller = controller_for(rig)
    rig.body.hurt(PLAYER, 50)
    rig.tick()
    assert "death" in kinds(rig.drain(controller))
    assert controller.board.deaths == 1

    rig.body.player.dead = False
    rig.body.player.hits = 10
    rig.tick()
    assert "alive" in kinds(rig.drain(controller))


def test_a_corpse_we_made_is_a_wake_and_a_corpse_we_did_not_is_not(hand):
    """§2.2 calls a kill a decision point. Somebody else's kill is not one of ours —
    the ownership half of `[corpses]` is `sensed.attacked`, which no observation carries."""
    rig = hand(ettins=2, prey_gap=2)
    controller = controller_for(rig)
    rig.body.hurt(ETTIN_A, 500)         # dies, but we never swung at it
    rig.tick()
    assert "corpse" not in kinds(rig.drain(controller))

    other = 0x00003002
    rig.sensed.attacked.add(other)
    rig.body.hurt(other, 500)
    rig.tick()
    events = [e for e in rig.drain(controller) if e.kind == "corpse"]
    assert len(events) == 1 and events[0].data["killed"] == other


def test_only_whitelisted_journal_lines_are_worth_a_wake(hand):
    """§2.2's whitelist. Everything else still reaches the model — in the report, on the
    next wake, for free. This list is about what is worth PAYING for."""
    rig = hand(ettins=1)
    controller = controller_for(rig)
    rig.body.inject_journal("", "You have killed an ettin.")
    rig.body.inject_journal("", "The sun is shining.")
    rig.tick()
    events = [e for e in rig.drain(controller) if e.kind == "journal"]
    assert len(events) == 1
    assert events[0].data["lines"] == ["You have killed an ettin."]

    # A line that names us is on the list too, whoever said it — being spoken to is
    # the whole reason `say` exists and the banker answers by name.
    rig.body.inject_journal("Bertram the banker", "Anima, your box is open.")
    rig.tick()
    spoken = [e for e in rig.drain(controller) if e.kind == "journal"]
    assert len(spoken) == 1 and "Anima" in spoken[0].data["lines"][0]


def test_a_watcher_alarm_is_a_wake_and_reaches_the_report(hand):
    """§5's second principle: an alarm is an LLM INPUT. It arrives twice on purpose —
    as the reason for the wake, and as a `[watchers]` line in the report under it."""
    rig = hand(ettins=1)
    controller = controller_for(rig)
    rig.body.hurt(PLAYER, 50)
    rig.tick()                          # a death watcher edge is not it; force a wedge
    assert controller.board.note_wedge(rig.loop.ticks, (2587, 408)) is None, (
        "the first wedge is what StuckReflex is for (§3.2)")
    alarm = controller.board.note_wedge(rig.loop.ticks, (2587, 408))
    assert alarm is not None, "the SECOND wedge at one tile is what WEDGED WALK means"
    rig.loop.publish("watcher", {"alarm": alarm.line(), "name": alarm.name})
    wake = next(e for e in rig.drain(controller) if e.kind == "watcher")
    assert wake.data["alarm"] == alarm.line()
    assert "[watchers]" in controller.report()


# --- idle, and the end of the day (§2.2) -----------------------------------------------


def test_a_quiet_stretch_wakes_the_model_once_every_idle_window(hand):
    """§2.2's `idle`. 112 ticks ≈ 45 seconds: long enough to be cheap, short enough that
    a warrior in an empty pocket does not sleep through the prey watcher refilling it."""
    rig = hand(ettins=0)
    controller = controller_for(rig)
    box: dict = {}
    waiter = threading.Thread(target=lambda: box.setdefault("wake", controller.await_wake()),
                              daemon=True)
    waiter.start()

    rig.skip(IDLE_WAKE_TICKS - 1)
    waiter.join(0.3)
    assert waiter.is_alive() and "wake" not in box, "one tick short is not a wake"

    rig.skip(1)
    waiter.join(2.0)
    assert not waiter.is_alive(), "112 quiet ticks is a wake"
    assert box["wake"].kind == "idle" and box["wake"].data["ticks"] >= IDLE_WAKE_TICKS


def test_the_end_of_the_day_beats_everything_in_the_queue(hand):
    """C17/§2.3: `day_over` is returned as soon as the clock is out, whatever else is
    waiting. It is the last message and nothing after it is counted."""
    rig = hand(ettins=1)
    controller = controller_for(rig, day_ticks=5)
    rig.loop.publish("damage", {"amount": 9, "hits": 1})
    rig.skip(5)
    wake = controller.await_wake()
    assert wake.kind == "day_over" and wake.data["reason"] == "day_over"
    assert "the day is over" in controller.render_wake(wake)
    assert controller.stop_reason == "day_over"


def test_the_wall_clock_ends_the_day_under_its_own_name(hand):
    """A day that ran four times its length is not a day that finished (§2.1)."""
    rig = hand(ettins=1)
    controller = controller_for(rig, day_ticks=DAY_TICKS, wall_s=0.0)
    assert controller.await_wake().data["reason"] == "wall_clock"
    assert controller.stop_reason == "wall_clock"


# --- money and context (§2.7, §2.5) ----------------------------------------------------


def test_the_three_budget_thresholds_do_three_different_things(hand):
    """§2.7's ladder, and the division of labour §5 insists on: `BudgetWatcher` SAYS the
    number and the controller ACTS on it. Both read the same `spent_usd`, and neither
    can be changed without the other noticing."""
    rig = hand(ettins=1)
    controller = controller_for(rig)

    assert controller.idle_ticks == IDLE_WAKE_TICKS
    assert controller.wants("idle") and controller.wants("journal")

    controller.note_wake(cost_usd=COST_SLOW_USD, context={})
    assert controller.idle_ticks == IDLE_WAKE_TICKS * 2, "$6 halves the idle cadence"
    assert controller.wants("journal"), "$6 does not narrow what wakes you"

    controller.note_wake(cost_usd=COST_NARROW_USD, context={})
    assert not controller.wants("journal") and not controller.wants("idle")
    assert controller.wants("damage") and controller.wants("death")
    assert controller.wants("day_over"), "the day must always be able to end"

    note = controller.note_wake(cost_usd=COST_CAP_USD, context={})
    assert note["stop"] == "budget"
    assert controller.await_wake().data["reason"] == "budget"


def test_the_budget_watcher_says_the_number_the_controller_acted_on(hand):
    """The alarm and the lever come off one reading, or the model is told one thing while
    the harness does another."""
    rig = hand(ettins=1)
    controller = controller_for(rig)
    controller.note_wake(cost_usd=6.2, context={})
    lines = [a.line() for a in controller.board.all_alarms()]
    assert any("$6.20 of $10 spent" in line for line in lines), lines


def test_cost_is_accumulated_whether_the_sdk_reports_a_total_or_a_response(hand):
    """§2.6 leaves this undecided and P1-E measures it, so the accumulator has to be
    right under BOTH readings — otherwise the number the ladder acts on depends on an
    answer we have not got yet."""
    rig = hand(ettins=1)
    cumulative = controller_for(rig)
    for value in (0.5, 1.2, 2.0):
        cumulative.note_wake(cost_usd=value, context={})
    assert cumulative.spent_usd == pytest.approx(2.0)

    rig2 = hand(ettins=1)
    per_response = controller_for(rig2)
    for value in (0.5, 0.4, 0.3):
        per_response.note_wake(cost_usd=value, context={})
    assert per_response.spent_usd == pytest.approx(1.2)


def test_a_compaction_puts_the_goal_back_in_front_of_the_model(hand):
    """§2.5. The SDK never says it summarised; a fifth of the window disappearing is not
    something a conversation does by growing. The insurance is the same sentence again —
    not a restatement, so that a transcript reader can see nothing was added."""
    rig = hand(ettins=1)
    controller = controller_for(rig, goal="Bank what you earn.")
    assert controller.note_wake(context={"totalTokens": 90_000, "percentage": 75.0})[
        "reinject_goal"] is False
    note = controller.note_wake(context={"totalTokens": 30_000, "percentage": 25.0})
    assert note["reinject_goal"] is True and controller.compactions == 1

    idle = day_mod.Event("idle", 200, {"ticks": 112})
    assert "Bank what you earn." in controller.render_wake(idle, reinject_goal=True)
    assert "Bank what you earn." not in controller.render_wake(idle)
    assert controller.max_context_tokens == 90_000


def test_every_wake_leaves_a_row_with_its_cost_and_its_context(tmp_path, hand):
    """§8.3 and P1-E's completion criterion: per-wake cost and context, on disk."""
    rig = hand(ettins=1)
    log = RunLogger(tmp_path / "day")
    controller = controller_for(rig, log=log)
    controller.note_wake(cost_usd=0.4, context={"totalTokens": 12_000, "percentage": 9.4},
                         turns=3, tool_calls=5, result_subtype="success")
    controller.note_wake(event=day_mod.Event("damage", 12, {"amount": 15, "hits": 1}),
                         cost_usd=0.9, context={"totalTokens": 20_000, "percentage": 15.6},
                         turns=6, tool_calls=9, result_subtype="success")
    rows = [json.loads(line) for line in log.day_path.read_text().splitlines()]
    assert [r["event"] for r in rows] == ["opening", "damage"]
    assert [r["wake_idx"] for r in rows] == [0, 1]
    assert rows[1]["spent_usd"] == pytest.approx(0.9)
    assert rows[1]["context_tokens"] == 20_000 and rows[1]["context_pct"] == 15.6
    assert rows[1]["tool_calls"] == 9 and rows[1]["deaths"] == 0
    assert "banked" in rows[1] and "kills" in rows[1] and "reflex_holding" in rows[1]


# --- the judge (C9) --------------------------------------------------------------------


def test_a_day_is_judged_on_the_box_and_not_on_an_empty_pack(hand):
    """C9. A warrior carrying working capital is in the correct state, and
    `bank_deposit` would fail it on the tick the next ettin died."""
    rig = hand(ettins=1)
    obs = rig.sensed.obs
    assert judge.bank_deposit_min(obs, min_gold=1).banked == 0
    assert judge.bank_deposit_min(obs, min_gold=1).reason == "no bank box in the observation"


# --- the report is rendered by two threads now (§6, C25) -------------------------------


def test_two_reports_never_overlap(hand, monkeypatch):
    """C25: the tool worker and the controller both render and both advance the journal
    cursor. Without the lock they interleave, and the same line is shown twice or not at
    all — a defect that would surface as a model 'hallucinating' a repeat.

    Two threads and a slow render, so the overlap would be certain rather than likely if
    the lock were removed.
    """
    rig = hand(ettins=1)
    report_fn = make_report_fn(rig.loop)
    inside = []
    overlaps = []
    real = report_mod.SituationReport.render

    def slow(snapshot, **kwargs):
        inside.append(1)
        if len(inside) > 1:
            overlaps.append(1)
        time.sleep(0.05)
        inside.pop()
        return real(snapshot, **kwargs)

    monkeypatch.setattr(report_mod.SituationReport, "render", staticmethod(slow))
    snapshot = rig.loop.snapshot()
    threads = [threading.Thread(target=report_fn, args=(snapshot,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert not overlaps, "render + advance_cursor is one critical section (§6)"


# --- the whole thing, with a scripted model (§11 P1-E) ---------------------------------


class ScriptedBackend:
    """A 'model' that is a list of tool calls — `test_canned_warrior_day`'s argument.

    When a real day fails there are two suspects, and only one of them is the model. A
    day that a fixed script can drive to a passing verdict says the harness expresses a
    day; anything the model then fails at is the model's.
    """

    name = "scripted"

    def __init__(self, script):
        self.script = list(script)
        self.wakes_seen: list[str] = []

    def run_day(self, *, system, goal, tools, runner, day, max_turns, log):
        assert goal in day.opening(), "the opening carries the goal and one report"
        event = None
        for step in self.script:
            note = day.note_wake(event=event, cost_usd=0.01 * (day.wakes + 1),
                                 context={"totalTokens": 9_000 + 900 * day.wakes,
                                          "percentage": 5.0 + day.wakes},
                                 turns=day.wakes, tool_calls=runner.tool_call_idx,
                                 result_subtype="success")
            if note.get("stop"):
                break
            for name, args in step:
                runner.dispatch(name, args)
            event = day.await_wake()
            self.wakes_seen.append(event.kind)
            if event.kind == "day_over":
                day.render_wake(event)      # sent; not answered (§2.3)
                break
            day.render_wake(event, reinject_goal=note["reinject_goal"])
        return EpisodeResult(turns=day.wakes, tool_calls=runner.tool_call_idx,
                             stop=day.stop_reason or "day_over", wakes=day.wakes)


def test_a_scripted_day_runs_end_to_end(tmp_path):
    """The one test here that starts the loop: does the whole seam fit together.

    A fight, a corpse, a bank trip, and a day that ends on its own clock — with the
    verdict computed off the bank box by `bank_deposit_min` and `deaths` counted off the
    observation stream. `b1_passed` in `meta.json` is §8.4's pass condition, written by
    the harness so that a reader never has to work it out from two other numbers.
    """
    from anima_agent.anima2.mock_ext import (
        VENDOR_GAP,
        WARRIOR_BANK_BOX_SERIAL,
        WARRIOR_BANKER_SERIAL,
        WARRIOR_STAND,
    )

    sx, sy = WARRIOR_STAND
    banker = f"0x{WARRIOR_BANKER_SERIAL:08X}"
    box = f"0x{WARRIOR_BANK_BOX_SERIAL:08X}"
    script = [
        [("look", {})],
        [("attack", {"serial": f"0x{ETTIN_A:08X}", "max_seconds": 60})],
        [("walk_to", {"x": sx, "y": sy + VENDOR_GAP, "reach": 2}),
         ("popup_request", {"serial": banker}),
         ("popup_select", {"serial": banker, "index": 1})],
        [("pick_up", {"serial": "0x00000800", "amount": None}),
         ("drop_into", {"container": box, "serial": None})],
        [("wait", {"seconds": 1})],
    ]
    backend = ScriptedBackend(script)
    # A rehearsal of a rehearsal: the same scenario at a tenth of the pump, so 400
    # ticks is eight seconds of test rather than eighty. Every activity budget is in
    # SECONDS and converts through `tick_s`, so nothing about the day changes shape —
    # `idle_wake_ticks` is lowered for the same reason, because a 112-tick idle wake
    # would be most of this day (§2.2).
    scenario = dataclasses.replace(day_scenario(day_ticks=400, ettins=1, prey_gap=2),
                                   tick_s=0.02)
    run = day_mod.run(scenario, backend, log=RunLogger(tmp_path / "scripted-day"),
                      tools=TOOLS_V1, idle_wake_ticks=10)

    assert run.baseline.passed, run.baseline.reason
    assert run.verdict.banked > 0, run.verdict.reason
    assert run.meta["verdict"]["deaths"] == 0
    assert run.meta["verdict"]["b1_passed"] is True
    assert run.meta["stop"] in ("day_over", "budget", "wall_clock")
    assert run.meta["day"]["wakes"] == run.result.wakes >= 2
    assert run.meta["day"]["context_tokens_max"] >= 9_000
    assert run.meta["day"]["spent_usd"] > 0
    assert run.meta["guardrails"] == ["no_innocent_attack"], "§4: written down, not hidden"
    assert run.meta["reflexes"], "a day's body acts for itself (§3)"

    rows = [json.loads(line) for line in run.log.day_path.read_text().splitlines()]
    assert rows and rows[0]["event"] == "opening"
    assert all("context_tokens" in r and "spent_usd" in r for r in rows)
    assert run.log.tool_calls_path.exists()


# --- helpers ---------------------------------------------------------------------------


def _line(name: str, text: str):
    from anima_agent.anima2.contract import JournalEntry

    return JournalEntry(serial=PLAYER, name=name, text=text, msg_type=0, hue=0)


def _with_deadline(fn, seconds: float):
    """Run `fn` on a thread and insist it answers inside `seconds`.

    `await_wake` blocks by design, so "it did not wake" can only be asserted as "it was
    still blocked when we stopped waiting".
    """
    box: dict = {}

    def call():
        box["value"] = fn()

    thread = threading.Thread(target=call, daemon=True)
    thread.start()
    thread.join(seconds)
    if "value" not in box:
        raise TimeoutError("still waiting")
    return box["value"]


# --- the day's clock outranks the model's answer (§2.1) --------------------------------


class NeverEnding:
    """A client whose answer does not end: the shape the first mock day actually took.

    Run d-m1 spent one response calling twenty-seven tools over five minutes, and the
    day ran to tick 1,536 of 200 because nothing was watching the clock while it did.
    """

    def __init__(self):
        self.interrupted = 0

    def receive_response(self):
        async def stream():
            import anyio as _anyio
            while True:
                await _anyio.sleep(0.05)
                yield object()
        return stream()

    async def interrupt(self):
        self.interrupted += 1


class _Ending:
    """A day whose clock runs out after `after_s`, and nothing else."""

    def __init__(self, after_s: float):
        self.clock = self
        self._at = time.monotonic() + after_s

    def over(self) -> bool:
        return time.monotonic() >= self._at

    def wall_over(self) -> bool:
        return False


def test_a_response_is_cut_when_the_day_ends_under_it():
    """§2.1's whole claim: a day is 1200 ticks, whoever is still talking.

    Without this the benchmark is not anima2's benchmark — a model that keeps calling
    tools simply gets a longer day, and `deaths=0, banked>0` over a day of unbounded
    length is not a comparable result. Measured on d-m1, which overran by 7.7×.
    """
    import anyio

    from anima_agent.llm.claude_sdk import ClaudeSdkBackend

    backend = ClaudeSdkBackend()
    client = NeverEnding()
    state = _StateStub()

    started = time.monotonic()
    cut = anyio.run(backend._one_response, client, state, _Ending(0.4))
    elapsed = time.monotonic() - started

    assert cut == "day_over"
    assert elapsed < 5.0, "the watchdog waited for the answer instead of the clock"
    assert state.records > 0, "the messages before the cut were still recorded"


class _StateStub:
    def __init__(self):
        self.records = 0
        self.wake_idx = None
        self.result_subtype = None

    def record(self, message) -> None:
        self.records += 1

    def publish_session(self, day) -> None:
        """D20: the backend tells the day which session it is, per message.

        Part of `_EpisodeState`'s contract with `_one_response` now, so the double
        carries it too — a stub that silently lacked it would let the production call
        be deleted without a test noticing.
        """
        self.published = getattr(self, "published", 0) + 1


def test_nothing_reaches_the_world_after_the_day_is_over():
    """Run d-m2's defect, as a test.

    The day ended at tick 200. The harness sent its `day_over` message — "nothing you
    do now is counted" — and the model answered it with a `drop_into` that put 334 gold
    in the bank box at tick 203. The verdict was a PASS earned three ticks after the
    benchmark it is a benchmark of. The message is not a request; the gate is what
    makes it true.
    """
    from anima_agent.body.protocols import BankState, SensedSnapshot
    from anima_agent.tools.runner import ToolRunner

    class Loop:
        tick_s, dead = 0.0, False

        def snapshot(self):
            return SensedSnapshot(obs=None, bank=BankState())

    log = RunLogger(_tmpdir())
    runner = ToolRunner(Loop(), TOOLS_V1, log)
    runner.close("the day is over — nothing you do now reaches the world")

    result = runner.dispatch("attack", {"serial": "0x00003001", "max_seconds": 60})
    assert result.outcome.kind == "refused", "a closed day is not a harness error (§7)"
    assert result.ok and "the day is over" in result.text
    rows = log.read_jsonl("tool_calls.jsonl")
    assert [r["tool_name"] for r in rows] == ["attack"], "the call still happened (§9.4)"
    assert rows[0]["outcome_kind"] == "refused"


def _tmpdir():
    import tempfile

    return tempfile.mkdtemp(prefix="anima-closed-")


def test_the_day_counts_every_reflex_and_not_just_the_three_the_report_shows(hand):
    """§8.3 wants per-reflex totals for a whole day; §6 caps what the MODEL sees at
    three. Reading the model's window as if it were the record is how a day with nine
    bandage cycles gets written down as three."""
    rig = hand(ettins=1)
    controller = controller_for(rig)
    for i in range(5):
        rig.loop.reflex_totals.setdefault("survive", {"fired": 0, "ticks": 0})
        rig.loop.reflex_totals["survive"]["fired"] += 1
        rig.loop.reflex_totals["survive"]["ticks"] += 30
        del i
    meta = controller.meta()
    assert meta["reflex_fired"] == {"survive": 5}
    assert meta["reflex_held_ticks"] == {"survive": 150}


def test_an_event_the_model_learns_about_three_minutes_late_is_not_a_wake(hand):
    """Run d-m3's wrinkle. The model spent one five-minute response fighting and
    shopping; the wake after it announced `[woke] damage: 27`, a hit taken 452 ticks
    earlier. The report under it was current — what was false was the sentence.

    An event this old is history, and history is what the report is for. The count goes
    in `meta.json` so a day that discarded forty wake reasons reads as a cadence
    problem rather than as a quiet day.
    """
    rig = hand(ettins=1)
    controller = controller_for(rig)
    rig.loop.publish("damage", {"amount": 27, "hits": 2})
    rig.skip(day_mod.STALE_WAKE_TICKS + 1)
    rig.loop.publish("corpse", {"corpse": 0x4F1, "killed": ETTIN_A})

    wake = controller.await_wake()
    assert wake.kind == "corpse", "the stale hit was not what woke anybody"
    assert controller.events_stale == 1
    assert controller.meta()["events_stale"] == 1


def test_the_day_learns_its_session_id_from_the_first_message_that_names_one():
    """D20, and the reason it cost a live day to find.

    §3.2's control arm resumes from the `session_id` in `resume.json`, and §8.1's kill
    predicate fires inside the model's FIRST response — B1 measured its first wake at
    tick ~750-1000, five days running. So an id recorded once per response is an id the
    control arm never sees, and `--arm resume` refused every live attempt with "the
    killed process never reached a wake".

    Both message kinds are asserted because the first fix read the wrong one:
    `SystemMessage` has exactly two fields, `subtype` and `data`, so
    `getattr(message, "session_id", None)` on it is always `None` and the id is in the
    payload. `AssistantMessage` carries one directly.
    """
    from anima_agent.llm import claude_sdk as sdk

    class Day:
        def __init__(self):
            self.seen = []

        def note_session(self, session_id, transcript_path=None):
            self.seen.append(session_id)

    state = sdk._EpisodeState.__new__(sdk._EpisodeState)  # noqa: SLF001
    state.session_id = None
    state._published_session = None  # noqa: SLF001
    state.transcript_path = None

    day = Day()
    state.publish_session(day)
    assert day.seen == [], "nothing to publish before a message names one"

    state.session_id = "sess-from-init"
    state.publish_session(day)
    state.publish_session(day)
    assert day.seen == ["sess-from-init"], "published once, not once per message"

    state.session_id = "sess-after-a-fork"
    state.publish_session(day)
    assert day.seen == ["sess-from-init", "sess-after-a-fork"]


def test_a_system_message_keeps_its_session_id_in_the_payload():
    """The half of D20 that was got wrong first. Asserted against the SDK's own type."""
    import dataclasses

    from claude_agent_sdk import AssistantMessage, SystemMessage

    system = {f.name for f in dataclasses.fields(SystemMessage)}
    assistant = {f.name for f in dataclasses.fields(AssistantMessage)}
    assert "session_id" not in system, (
        "if this ever gains the attribute, the payload read below is still correct, "
        "but the comment in claude_sdk.py explaining why it exists is not")
    assert system == {"subtype", "data"}
    assert "session_id" in assistant

"""Who owns the body, what the interrupted tool reads, and what waits (§2.4, §10).

`tests/test_reflexes.py` drives each reflex by hand; this file is about the WIRING,
and every test here is one clause of §2.4:

1. an interrupt is immediate and once — the in-flight tool comes back as
   `interrupted` with the reflex's reason, and does not hang;
2. a `submit` made while a reflex holds the body QUEUES, runs when the body comes
   back, and is answered with `held the body for Ns` if it outlasts its own deadline;
3. a higher priority preempts a lower one and equals do not flap;
4. nothing switches a reflex off from outside — and a reflex that THROWS gives the
   body back instead of taking the loop down with it.

The last test is P1-B's completion criterion (§11): a death, a resurrection, a
looted corpse and a redressed warrior in ONE hold, with a fake tool submitted in the
middle that waits its turn and then runs — no LLM, no shard.

The loop runs at `tick_s=0` throughout: these are tests about ordering.
"""

from __future__ import annotations

import concurrent.futures
import queue
import threading

import pytest

from anima_agent.anima2.constants import PLATE_ARMOR_LAYERS, WEAPON_LAYER
from anima_agent.anima2.contract import Walk, WalkTo
from anima_agent.anima2.mock_ext import (
    VENDOR_GAP,
    WARRIOR_SERIAL,
    WARRIOR_STAND,
    WARRIOR_SWORD_SERIAL,
    make_combat_world,
)
from anima_agent.body import reflexes as rx
from anima_agent.body.loop import BodyLoop
from anima_agent.body.protocols import Outcome, interrupted_took_body
from anima_agent.body.sensed import SensedBody

STAND = WARRIOR_STAND
HEALER_SPOT = (STAND[0] - VENDOR_GAP, STAND[1])


# --- doubles -----------------------------------------------------------------------


class Ticker:
    """A tool activity that never finishes on its own. Stands in for `attack`."""

    name = "attack"

    def __init__(self, deadline_ticks: int = 100_000) -> None:
        self.deadline_ticks = deadline_ticks
        self.starts = 0
        self.steps = 0
        self.finished = 0

    def start(self, sensed):
        self.starts += 1

    def step(self, sensed):
        self.steps += 1
        return None

    def finish(self, sensed):
        self.finished += 1


class Quick(Ticker):
    """A tool activity that finishes on its second step."""

    name = "look"

    def step(self, sensed):
        self.steps += 1
        return Outcome("done", f"looked ({self.steps})") if self.steps >= 2 else None


class Trigger:
    """A reflex that fires exactly when a flag is set, and holds until it is clear.

    Every field of the protocol and nothing else, so a test about the LOOP is not
    also a test about bandaging.
    """

    def __init__(self, name: str = "panic", priority: int = 70,
                 reason: str = "something is on fire") -> None:
        self.name = name
        self.priority = priority
        self.reason = reason
        self.armed = False
        self.acts = 0
        self.activities = 0
        self.note = "all clear"

    def check(self, sensed):
        return self.reason if self.armed else None

    def make_activity(self, sensed):
        self.activities += 1
        return _TriggerWork(self)

    def released(self, sensed):
        return not self.armed

    def release_note(self):
        return self.note

    @property
    def state(self):
        return {"phase": "handling" if self.armed else "idle", "acts": self.acts}


class _TriggerWork:
    name = "panic_work"
    deadline_ticks = 100_000

    def __init__(self, reflex):
        self.reflex = reflex

    def start(self, sensed):
        return None

    def step(self, sensed):
        self.reflex.acts += 1
        return None


class Exploding(Trigger):
    def make_activity(self, sensed):
        raise RuntimeError("the reflex blew up")


def loop_for(body, reflexes, **kw) -> BodyLoop:
    return BodyLoop(SensedBody(body, tick_s=0), tick_s=0, reflexes=reflexes, **kw)


def run_loop(body, reflexes, **kw) -> BodyLoop:
    loop = loop_for(body, reflexes, **kw)
    loop.start()
    assert loop.wait_ready(2), "the loop never took its first observation"
    return loop


def wait_until(predicate, timeout: float = 3.0) -> bool:
    done = threading.Event()
    deadline = threading.Event()
    _ = done
    for _ in range(int(timeout / 0.005)):
        if predicate():
            return True
        deadline.wait(0.005)
    return predicate()


def drain(q: queue.Queue) -> list:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


# =================================================================================
# §2.4 rule 1 — the interrupt is immediate, once, and carries the reason
# =================================================================================


def test_a_reflex_ends_the_in_flight_tool_as_interrupted(combat_world):
    """The model gets the FACT and the report, and decides again. Leaving the call
    hanging would make a reflex look, from its side, like a tool that froze."""
    panic = Trigger(reason="hp 39/150, 3 hostiles within 6")
    loop = run_loop(combat_world(), [panic])
    try:
        activity = Ticker()
        future = loop.submit(activity)
        assert wait_until(lambda: activity.steps > 2)
        panic.armed = True
        outcome = future.result(timeout=3)
        assert outcome.kind == "interrupted"
        assert outcome.text == interrupted_took_body(
            "panic", "hp 39/150, 3 hostiles within 6")
        assert activity.finished == 1, "the tool's cleanup still runs"
    finally:
        panic.armed = False
        loop.stop(2)


def test_the_interrupted_text_is_the_string_the_spec_prints(combat_world):
    """§3.3's exact shape: `interrupted: survive took the body — <facts>`. `Outcome`
    text leads with its kind because every §7 result line does, and `_recording`
    strips the duplicate before it reaches `[last actions]`."""
    assert (interrupted_took_body("survive", "hp 39/150, 3 hostiles within 6")
            == "interrupted: survive took the body — hp 39/150, 3 hostiles within 6")


def test_a_reflex_fires_with_nothing_running_at_all(combat_world):
    """The PoC's seam only ran when there was an activity to END. A warrior standing
    still at 26% HP would never have been healed by it — which is why the reflex
    phase happens before the activity check now, not inside it."""
    panic = Trigger()
    loop = run_loop(combat_world(), [panic])
    try:
        panic.armed = True
        assert wait_until(lambda: panic.acts > 0)
        assert loop.reflex_holder is panic
    finally:
        panic.armed = False
        loop.stop(2)


def test_the_loop_keeps_observing_while_a_reflex_holds_the_body(combat_world):
    panic = Trigger()
    loop = run_loop(combat_world(), [panic])
    try:
        panic.armed = True
        assert wait_until(lambda: panic.acts > 3)
        before = loop.ticks
        assert wait_until(lambda: loop.ticks > before + 3)
    finally:
        panic.armed = False
        loop.stop(2)


# =================================================================================
# §2.4 rule 2 — a submit behind a reflex QUEUES
# =================================================================================


def test_a_tool_submitted_while_a_reflex_holds_the_body_waits_then_runs(combat_world):
    """Not refused: a refusal costs the model a turn to retry, and one bandage cycle
    (five steps plus 9.1 seconds plus confirmation, about 12–14s) fits inside most
    tool deadlines anyway."""
    panic = Trigger()
    loop = run_loop(combat_world(), [panic])
    try:
        panic.armed = True
        assert wait_until(lambda: panic.acts > 0)

        activity = Quick(deadline_ticks=100_000)
        future = loop.submit(activity)
        assert wait_until(lambda: panic.acts > 5)
        assert activity.starts == 0, "it has not begun: the reflex has the body"
        assert not future.done()

        panic.armed = False
        outcome = future.result(timeout=3)
        assert outcome.kind == "done"
        assert activity.starts == 1
    finally:
        panic.armed = False
        loop.stop(2)


def test_a_queued_tool_that_outlasts_its_own_deadline_is_answered(combat_world):
    """§2.4 rule 2's other half. The wait is bounded by the tool's OWN budget, so a
    `look` (15s) gives up where an `attack` (60s) would have waited."""
    panic = Trigger(name="recover_death")
    loop = run_loop(combat_world(), [panic])
    try:
        panic.armed = True
        assert wait_until(lambda: panic.acts > 0)
        future = loop.submit(Quick(deadline_ticks=3))
        outcome = future.result(timeout=3)
        assert outcome.kind == "interrupted"
        assert outcome.text.startswith("interrupted: recover_death held the body for")
        assert "(handling)" in outcome.text, "it says what the reflex was doing"
    finally:
        panic.armed = False
        loop.stop(2)


def test_the_queue_is_one_deep_because_the_tool_layer_already_serialises(combat_world):
    panic = Trigger()
    loop = run_loop(combat_world(), [panic])
    try:
        panic.armed = True
        assert wait_until(lambda: panic.acts > 0)
        loop.submit(Quick(deadline_ticks=100_000))
        with pytest.raises(RuntimeError, match="already running"):
            loop.submit(Quick(deadline_ticks=100_000))
    finally:
        panic.armed = False
        loop.stop(2)


def test_stopping_the_loop_answers_the_queued_tool_too(combat_world):
    """A future that is never resolved is a tool call that never returns, and the
    reason for it dies with the thread that would have explained it."""
    panic = Trigger()
    loop = run_loop(combat_world(), [panic])
    panic.armed = True
    assert wait_until(lambda: panic.acts > 0)
    future = loop.submit(Quick(deadline_ticks=100_000))
    loop.stop(2)
    outcome = future.result(timeout=2)
    assert outcome.kind == "interrupted"


def test_cancel_reaches_a_tool_that_is_still_in_the_queue(combat_world):
    panic = Trigger()
    loop = run_loop(combat_world(), [panic])
    try:
        panic.armed = True
        assert wait_until(lambda: panic.acts > 0)
        future = loop.submit(Quick(deadline_ticks=100_000))
        loop.cancel("the response timed out")
        outcome = future.result(timeout=2)
        assert outcome.kind == "interrupted"
        assert outcome.text == "the response timed out"
    finally:
        panic.armed = False
        loop.stop(2)


# =================================================================================
# §2.4 rule 3 — priority, and no flapping
# =================================================================================


def test_a_higher_priority_reflex_takes_the_body_off_a_lower_one(combat_world):
    low = Trigger(name="survive", priority=70)
    high = Trigger(name="recover_death", priority=90, reason="you died at (2587,408)")
    loop = run_loop(combat_world(), [low, high])
    try:
        low.armed = True
        assert wait_until(lambda: loop.reflex_holder is low)
        high.armed = True
        assert wait_until(lambda: loop.reflex_holder is high)
        assert high.acts > 0
    finally:
        low.armed = high.armed = False
        loop.stop(2)


def test_an_equal_priority_reflex_does_not_steal_the_body(combat_world):
    """Equals do not preempt: whichever fired first keeps it. Two reflexes that
    could take the body from each other on the same condition would spend the day
    handing it back and forth."""
    first = Trigger(name="a", priority=70)
    second = Trigger(name="b", priority=70)
    loop = run_loop(combat_world(), [first, second])
    try:
        first.armed = True
        assert wait_until(lambda: loop.reflex_holder is first)
        second.armed = True
        assert wait_until(lambda: first.acts > 5)
        assert loop.reflex_holder is first
        assert second.acts == 0
    finally:
        first.armed = second.armed = False
        loop.stop(2)


def test_a_lower_priority_reflex_may_take_over_once_the_higher_lets_go(combat_world):
    low = Trigger(name="survive", priority=70)
    high = Trigger(name="recover_death", priority=90)
    loop = run_loop(combat_world(), [low, high])
    try:
        low.armed = high.armed = True
        assert wait_until(lambda: loop.reflex_holder is high)
        high.armed = False
        assert wait_until(lambda: loop.reflex_holder is low)
    finally:
        low.armed = False
        loop.stop(2)


# =================================================================================
# §2.4 rule 4 — and a reflex that fails does not take the day with it
# =================================================================================


def test_a_reflex_that_throws_releases_the_body_and_the_loop_lives(combat_world):
    """§10's clause. A reflex is code the model can neither see nor route around, so
    a bug in one must not end a day that was otherwise fine — the `body_error` path
    stays reserved for the BODY failing (§4)."""
    boom = Exploding(name="broken")
    loop = run_loop(combat_world(), [boom])
    try:
        boom.armed = True
        assert wait_until(lambda: loop.last_error is not None)
        assert loop.dead is False
        assert "the reflex blew up" in loop.last_error
        boom.armed = False
        activity = Quick()
        assert loop.submit(activity).result(timeout=3).kind == "done"
    finally:
        loop.stop(2)


def test_the_poc_callable_reflex_seam_still_works(combat_world):
    """`tests/test_loop.py` pins this too, and both files should: the PoC form is a
    plain `f(sensed, activity)` and Phase 1 must not have silently dropped it."""
    def panic(sensed, activity):
        return Outcome("interrupted", "reflex: something more urgent")

    loop = run_loop(combat_world(), [panic])
    try:
        activity = Ticker()
        outcome = loop.submit(activity).result(timeout=3)
        assert outcome.text == "reflex: something more urgent"
    finally:
        loop.stop(2)


# =================================================================================
# §2.2 — the event fan-out (C23/C24)
# =================================================================================


def test_two_subscribers_both_see_every_event(combat_world):
    """C24: one `Queue` read by two consumers means they steal each other's events —
    the controller waiting to wake the model and a `wait_for_event` tool waiting on
    the same damage. POC-IMPL §D6's journal delta, all over again."""
    panic = Trigger()
    loop = run_loop(combat_world(), [panic])
    try:
        second = loop.subscribe()
        panic.armed = True
        assert wait_until(lambda: not loop.events.empty() and not second.empty())
        a = [e.kind for e in drain(loop.events)]
        b = [e.kind for e in drain(second)]
        assert "reflex_taken" in a and "reflex_taken" in b
        loop.unsubscribe(second)
        panic.armed = False
        assert wait_until(lambda: not loop.events.empty())
        assert second.empty(), "an unsubscribed queue stops receiving"
    finally:
        panic.armed = False
        loop.stop(2)


def test_taking_and_releasing_the_body_both_reach_the_wire(combat_world):
    """§3.3 path 2. Without it, HP jumps 39 → 118 and the character moves three
    tiles and the model narrates progress it did not make (PLAN §3.1-3)."""
    panic = Trigger(name="survive", reason="hp 39/150, 1 hostiles within 6")
    panic.note = "hp 118/150 after 2 bandages, fled 3 tiles"
    loop = run_loop(combat_world(), [panic])
    try:
        panic.armed = True
        assert wait_until(lambda: panic.acts > 1)
        panic.armed = False
        assert wait_until(lambda: len(drain_into(loop)) >= 2)
        events = loop._seen
        taken = next(e for e in events if e.kind == "reflex_taken")
        released = next(e for e in events if e.kind == "reflex_released")
        assert taken.data["reflex"] == "survive"
        assert taken.data["reason"] == "hp 39/150, 1 hostiles within 6"
        assert released.data["note"] == "hp 118/150 after 2 bandages, fled 3 tiles"
        assert released.data["held_ticks"] >= 1
    finally:
        loop.stop(2)


def drain_into(loop) -> list:
    """Accumulate onto the loop object so a polling predicate can look twice."""
    seen = getattr(loop, "_seen", None)
    if seen is None:
        seen = loop._seen = []
    seen.extend(drain(loop.events))
    return seen


def test_a_full_subscriber_queue_costs_a_counter_and_not_the_body(combat_world):
    """A day is 1200 ticks and a consumer that has stopped reading must leave a
    NUMBER behind, not a heap — and must never block the loop thread (§2.2)."""
    panic = Trigger()
    loop = loop_for(combat_world(), [panic])
    tiny = loop.subscribe(maxsize=1)
    loop.publish("damage", {"amount": 1})
    loop.publish("damage", {"amount": 2})
    loop.publish("damage", {"amount": 3})
    assert tiny.qsize() == 1
    assert loop.events_dropped == 2


def test_the_report_reads_reflex_state_through_the_snapshot(combat_world):
    """§6's `[reflexes]` line. `report_fn` is handed a snapshot and nothing else, so
    the loop is where the two views join — and `state` stays read-only."""
    panic = Trigger(name="survive")
    loop = run_loop(combat_world(), [panic])
    try:
        panic.armed = True
        assert wait_until(lambda: panic.acts > 0)
        holding, states, recent = loop.snapshot().reflexes
        assert holding["name"] == "survive"
        assert holding["reason"] == "something is on fire"
        assert states["survive"]["phase"] == "handling"
        panic.armed = False
        assert wait_until(lambda: loop.snapshot().reflexes[0] is None)
        recent = loop.snapshot().reflexes[2]
        assert recent[-1].name == "survive" and recent[-1].note == "all clear"
    finally:
        loop.stop(2)


# =================================================================================
# §11's P1-B completion criterion
# =================================================================================


def test_death_to_redressed_in_one_hold_while_a_tool_waits_its_turn():
    """**The whole of P1-B, with no LLM and no shard.**

    A warrior dies. `RecoverDeathReflex` takes the body, walks the ghost to the
    healer, answers the resurrection gump, walks back, empties its own corpse and
    puts the plate and the sword back on — and only then hands the body back. In the
    middle of that a tool is submitted; it waits in the queue and runs afterwards.

    Both halves are §1.2(c). anima2 ran `Survive` above the equip skills, so the
    warrior that had recovered its armour stood next to the healer bandaging in its
    underwear and died there eight times (`AUDIT:7682-7716`); and anima2 had no
    queue at all, so a brain issuing work during a recovery was answered with a
    refusal and burned a turn re-issuing it.
    """
    body = make_combat_world(ettins=1, pinned=True, prey_gap=4, bandages=20)
    reflexes = rx.default_reflexes(healer_spot=HEALER_SPOT)
    recover = next(r for r in reflexes if r.name == "recover_death")
    loop = run_loop(body, reflexes)
    events = loop.subscribe()
    try:
        assert wait_until(lambda: loop.ticks > 3)
        body.hurt(WARRIOR_SERIAL, 1000)                 # something one-shots us

        assert wait_until(lambda: loop.reflex_holder is recover, timeout=5)

        # A tool submitted mid-recovery. Its budget is generous — an `attack` is 60
        # seconds — so it waits rather than being refused.
        waiting = Quick(deadline_ticks=100_000)
        future = loop.submit(waiting)
        assert wait_until(lambda: loop.ticks > 20)
        assert waiting.starts == 0, "it is still in the queue"
        assert not future.done()

        assert wait_until(lambda: loop.reflex_holder is not recover, timeout=20), (
            "the recovery has to finish on its own")

        outcome = future.result(timeout=5)
        assert outcome.kind == "done", "and the queued tool runs afterwards"
        assert waiting.starts == 1

        snap = loop.snapshot()
        assert snap.obs.player.dead is False
        worn = {i.layer: i for i in snap.obs.items if i.container == WARRIOR_SERIAL}
        assert worn[WEAPON_LAYER].serial == WARRIOR_SWORD_SERIAL, "sword back in hand"
        for layer in PLATE_ARMOR_LAYERS.values():
            assert layer in worn, f"plate layer {layer:#04x} is not back on"

        kinds = [e.kind for e in drain(events)]
        assert "reflex_taken" in kinds and "reflex_released" in kinds
        assert snap.reflexes[2], "the episode is on the report's recent list"
        assert loop.sensed.deaths == 1, "counted from the observation, not a claim"
    finally:
        loop.stop(3)


def test_the_walks_a_recovery_makes_are_attributed_to_the_recovery():
    """C28. A reflex's steps close the bank box exactly as the model's do, and a
    report that said "CLOSED since you walked" would be telling the model it did
    something it did not."""
    body = make_combat_world(ettins=0, bandages=20)
    reflexes = rx.default_reflexes(healer_spot=HEALER_SPOT)
    loop = run_loop(body, reflexes)
    try:
        assert wait_until(lambda: loop.ticks > 3)
        loop.sensed.bank.box_serial = 0x1234
        loop.sensed.bank.opened_turn = 1
        loop.sensed.bank.closed_reason = None
        body.hurt(WARRIOR_SERIAL, 1000)
        assert wait_until(
            lambda: (loop.snapshot().bank.closed_reason or "").startswith("walked ("),
            timeout=5)
        assert "recover_death" in loop.snapshot().bank.closed_reason
    finally:
        loop.stop(3)


def test_the_five_default_reflexes_are_quiet_on_a_healthy_warrior():
    """The discipline `tests/test_classify.py` established: a detector is only worth
    having if it also stays silent. A reflex list that fires on a warrior standing
    at full health with a pinned ettin four tiles away would eat every day."""
    body = make_combat_world(ettins=1, pinned=True, prey_gap=4)
    loop = run_loop(body, rx.default_reflexes(healer_spot=HEALER_SPOT))
    try:
        assert wait_until(lambda: loop.ticks > 40)
        assert loop.reflex_holder is None
        assert drain(loop.events) == []
        activity = Quick()
        assert loop.submit(activity).result(timeout=3).kind == "done"
    finally:
        loop.stop(2)


def test_survive_interrupts_a_walk_and_the_model_is_told_why():
    """§1.2(a) end to end, and the rule anima2 wrote and we did not.

    A warrior with bandages walks to the banker at 26% HP with something hostile
    next to it. anima2's repair was a copy of `heal_below` inside `decide_mode`; ours
    is that the reflex TAKES the body and the walk returns the fact. One threshold,
    one home, and the model reads what happened rather than obeying a gate.
    """
    body = make_combat_world(ettins=1, pinned=True, prey_gap=2, hits=150, bandages=20)
    loop = run_loop(body, rx.default_reflexes(healer_spot=HEALER_SPOT))
    try:
        assert wait_until(lambda: loop.ticks > 3)

        class Banker(Ticker):
            name = "walk_to"

            def start(self, sensed):
                super().start(sensed)
                sensed.act(WalkTo(x=STAND[0], y=STAND[1] + VENDOR_GAP))

        future = loop.submit(Banker())
        assert wait_until(lambda: loop.ticks > 6)
        body.hurt(WARRIOR_SERIAL, 111)            # 39/150 = 26%
        outcome = future.result(timeout=5)
        assert outcome.kind == "interrupted"
        assert outcome.text.startswith("interrupted: survive took the body — hp 39/150")
        assert "hostiles within 6" in outcome.text

        survive = next(r for r in loop.reflexes if r.name == "survive")
        assert survive.state["healing"] is True, "the latch is on, and it is the only copy"
        assert wait_until(lambda: any(isinstance(a, Walk) for a in body.actions),
                          timeout=5), "it retreats before it bandages"
    finally:
        loop.stop(3)


def test_nothing_exposes_a_way_to_switch_a_reflex_off(combat_world):
    """§2.4 rule 4, PLAN §3.1-8's safe version. Asserted on the API surface because
    the temptation is real: the first time a reflex interrupts an expensive tool,
    "just let the model disable it" is the obvious fix and the wrong one."""
    loop = loop_for(combat_world(), rx.default_reflexes())
    for forbidden in ("disable_reflex", "suspend_reflexes", "set_reflexes",
                      "clear_reflexes", "reflex_off"):
        assert not hasattr(loop, forbidden)
    assert isinstance(loop.reflex_state(), tuple)
    _ = concurrent.futures  # imported for the type this module's futures are

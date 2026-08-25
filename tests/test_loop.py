"""BodyLoop owns the body and nothing else may touch it (POC-IMPL §4).

The loop's contract is small and every clause of it is load-bearing:

- it keeps observing when nothing is running, so a snapshot is never stale and a
  journal line that arrives between tools is not lost;
- one activity at a time, and a second `submit` is a caller bug, not a queue;
- a body exception ends the loop and comes back as an `Outcome`, never as a raised
  exception a tool would lose the reason of;
- every exit path resolves the waiting Future, because a tool blocked on one that
  never resolves is a hung run with no error message.

`tick_s=0` throughout: these are tests about ordering, not about timing.
"""

from __future__ import annotations

import threading

import pytest

from anima_agent.anima2.contract import Walk
from anima_agent.body.loop import BodyLoop
from anima_agent.body.protocols import LoopDead, Outcome
from anima_agent.body.sensed import SensedBody


class Counter:
    """An activity that finishes after `n` steps and records how it was driven."""

    name = "counter"

    def __init__(self, n: int = 2, deadline_ticks: int = 100) -> None:
        self.n = n
        self.deadline_ticks = deadline_ticks
        self.starts = 0
        self.steps = 0
        self.finished = 0

    def start(self, sensed):
        self.starts += 1

    def step(self, sensed):
        self.steps += 1
        return Outcome("done", f"stepped {self.steps}") if self.steps >= self.n else None

    def finish(self, sensed):
        self.finished += 1


class Forever:
    name = "forever"

    def __init__(self, deadline_ticks: int = 3) -> None:
        self.deadline_ticks = deadline_ticks

    def start(self, sensed):
        pass

    def step(self, sensed):
        return None


class Exploding:
    name = "exploding"
    deadline_ticks = 100

    def start(self, sensed):
        pass

    def step(self, sensed):
        raise RuntimeError("activity blew up")


class SickBody:
    """A body that fails like a dead bridge, on command.

    Explicitly triggered rather than after N observations: the loop is running at full
    speed, so "fail on the third one" is a race against whichever line of the test
    happens to get the GIL first.
    """

    def __init__(self, inner) -> None:
        self.inner = inner
        self.explode = threading.Event()
        self.closed = False

    def observe(self):
        if self.explode.is_set():
            raise ConnectionResetError("bridge went away")
        return self.inner.observe()

    def act(self, action):
        self.inner.act(action)

    def close(self):
        self.closed = True


def loop_for(body, **kw) -> BodyLoop:
    return BodyLoop(SensedBody(body, tick_s=0), tick_s=0, **kw)


def run_loop(body, **kw) -> BodyLoop:
    loop = loop_for(body, **kw)
    loop.start()
    assert loop.wait_ready(2), "the loop never took its first observation"
    return loop


# --- the idle loop ------------------------------------------------------------------


def test_the_loop_keeps_observing_while_idle(bank_world):
    """§4: the judge may be run at any moment and the journal ring has to catch a line
    that arrives while no tool is in flight (§D6)."""
    body = bank_world()
    loop = run_loop(body)
    try:
        body.inject_journal("Bertram", "psst")
        deadline = threading.Event()
        while not deadline.wait(0.01):
            texts = [e.text for _, e in loop.snapshot().journal]
            if "psst" in texts:
                break
        assert "psst" in [e.text for _, e in loop.snapshot().journal]
        assert loop.ticks > 1
    finally:
        loop.stop(2)


def test_the_snapshot_is_fresh_without_anybody_asking_the_body(bank_world):
    body = bank_world()
    loop = run_loop(body)
    try:
        assert loop.snapshot().obs is not None
        assert loop.snapshot().player_serial == body.player.serial
    finally:
        loop.stop(2)


# --- submit -----------------------------------------------------------------------


def test_submit_returns_the_outcome_on_a_future(bank_world):
    loop = run_loop(bank_world())
    try:
        activity = Counter(n=3)
        outcome = loop.submit(activity).result(timeout=2)
        assert outcome.kind == "done" and outcome.text == "stepped 3"
        assert activity.starts == 1
        assert activity.finished == 1, "finish runs on every termination path"
    finally:
        loop.stop(2)


def test_start_and_the_first_step_share_one_observation(bank_world):
    """The contract activities are written to: the first `step` sees the world BEFORE
    `start`'s action landed, which is what lets "you are already there" answer without
    costing a tick."""
    seen = []

    class Recorder(Counter):
        def start(self, sensed):
            super().start(sensed)
            seen.append(("start", sensed.snapshot().obs.player.pos.x))

        def step(self, sensed):
            seen.append(("step", sensed.snapshot().obs.player.pos.x))
            return super().step(sensed)

    loop = run_loop(bank_world())
    try:
        loop.submit(Recorder(n=1)).result(timeout=2)
        assert [k for k, _ in seen] == ["start", "step"]
        assert seen[0][1] == seen[1][1]
    finally:
        loop.stop(2)


def test_a_second_submit_while_one_runs_is_a_caller_bug(bank_world):
    loop = run_loop(bank_world())
    try:
        loop.submit(Forever(deadline_ticks=10_000))
        with pytest.raises(RuntimeError, match="already running"):
            loop.submit(Counter())
    finally:
        loop.cancel("test over")
        loop.stop(2)


# --- deadlines and cancellation ------------------------------------------------------


def test_an_activity_that_never_finishes_times_out(bank_world):
    loop = run_loop(bank_world())
    try:
        outcome = loop.submit(Forever(deadline_ticks=3)).result(timeout=2)
        assert outcome.kind == "timeout"
    finally:
        loop.stop(2)


def test_an_activity_may_write_its_own_timeout_line(bank_world):
    class Patient(Forever):
        def on_timeout(self, sensed):
            return Outcome("timeout", "timeout: moved 0 tiles, now (100,100)")

    loop = run_loop(bank_world())
    try:
        outcome = loop.submit(Patient(deadline_ticks=2)).result(timeout=2)
        assert outcome.text == "timeout: moved 0 tiles, now (100,100)"
    finally:
        loop.stop(2)


def test_cancel_resolves_the_future_as_interrupted(bank_world):
    loop = run_loop(bank_world())
    try:
        activity = Forever(deadline_ticks=10_000)
        future = loop.submit(activity)
        loop.cancel("the wall clock ran out")
        outcome = future.result(timeout=2)
        assert outcome.kind == "interrupted"
        assert outcome.text == "the wall clock ran out"
    finally:
        loop.stop(2)


def test_cancel_still_runs_the_activitys_cleanup(bank_world):
    """`WalkToActivity` cancels its route in `finish`; an interruption that skipped it
    would leave the character walking after the tool had answered."""
    loop = run_loop(bank_world())
    try:
        activity = Counter(n=10_000, deadline_ticks=10_000)
        future = loop.submit(activity)
        loop.cancel("stop")
        future.result(timeout=2)
        assert activity.finished == 1
    finally:
        loop.stop(2)


def test_cancel_with_nothing_running_is_a_no_op(bank_world):
    loop = run_loop(bank_world())
    try:
        loop.cancel("nothing to do")
        assert loop.submit(Counter(n=1)).result(timeout=2).kind == "done"
    finally:
        loop.stop(2)


# --- failure policy ------------------------------------------------------------------


def test_a_body_exception_becomes_an_outcome_and_kills_the_loop(bank_world):
    """§4: a dead bridge is something the run records and ends on. Raising would lose
    the reason on the way up through the tool layer."""
    body = SickBody(bank_world())
    loop = run_loop(body)
    future = loop.submit(Forever(deadline_ticks=10_000))
    body.explode.set()
    outcome = future.result(timeout=2)
    assert outcome.kind == "body_error"
    assert "ConnectionResetError" in outcome.text
    assert loop.dead is True
    with pytest.raises(LoopDead):
        loop.submit(Counter())
    loop.join(2)
    assert body.closed, "the loop closes the body on its way out"


def test_an_activity_exception_is_treated_as_a_body_error(bank_world):
    loop = run_loop(bank_world())
    outcome = loop.submit(Exploding()).result(timeout=2)
    assert outcome.kind == "body_error" and "activity blew up" in outcome.text
    assert loop.dead is True
    loop.stop(2)


def test_a_dead_loop_refuses_new_work_forever(bank_world):
    body = SickBody(bank_world())
    loop = run_loop(body)
    future = loop.submit(Forever(deadline_ticks=10_000))
    body.explode.set()
    future.result(timeout=2)
    for _ in range(3):
        with pytest.raises(LoopDead):
            loop.submit(Counter())
    loop.stop(2)


# --- stopping --------------------------------------------------------------------------


def test_stop_closes_the_body_and_is_idempotent(bank_world):
    body = SickBody(bank_world())
    loop = run_loop(body)
    loop.stop(2)
    loop.stop(2)
    assert body.closed
    assert not loop.is_alive()


def test_stop_unblocks_a_tool_that_was_waiting(bank_world):
    """A Future that never resolves is a hung run with no error message, so every exit
    path has to answer whoever is waiting."""
    loop = run_loop(bank_world())
    future = loop.submit(Forever(deadline_ticks=10_000))
    loop.stop(2)
    assert future.result(timeout=2).kind == "interrupted"


def test_submit_after_stop_raises_rather_than_hanging(bank_world):
    loop = run_loop(bank_world())
    loop.stop(2)
    with pytest.raises(LoopDead):
        loop.submit(Counter())


# --- the reflex seam ---------------------------------------------------------------------


def test_a_reflex_gets_to_interrupt_before_the_activity_steps(bank_world):
    """Phase 1 puts real reflexes here. The PoC ships the seam empty, and this is the
    test that keeps it wired."""
    def panic(sensed, activity):
        return Outcome("interrupted", "reflex: something more urgent")

    loop = run_loop(bank_world(), reflexes=[panic])
    try:
        activity = Counter(n=5)
        outcome = loop.submit(activity).result(timeout=2)
        assert outcome.text == "reflex: something more urgent"
        assert activity.steps == 0
    finally:
        loop.stop(2)


def test_the_reflex_list_is_empty_by_default(bank_world):
    loop = loop_for(bank_world())
    assert loop.reflexes == []


# --- the body stays on one thread ---------------------------------------------------------


def test_only_the_loop_thread_ever_touches_the_body(bank_world):
    """§D9's whole point. A snapshot taken from another thread must not reach through
    to `body.observe()`; if it did, an `IpcBody` RPC would run inside the SDK's event
    loop and freeze the transport."""
    threads: set[int] = set()

    class Watching:
        def __init__(self, inner):
            self.inner = inner

        def observe(self):
            threads.add(threading.get_ident())
            return self.inner.observe()

        def act(self, action):
            threads.add(threading.get_ident())
            self.inner.act(action)

    body = Watching(bank_world())
    loop = run_loop(body)
    try:
        loop.submit(Counter(n=2)).result(timeout=2)
        for _ in range(20):
            loop.snapshot()
            loop.record_action("look", {}, "done", "", 0)
        assert threads == {loop.ident}
    finally:
        loop.stop(2)


def test_the_loop_paces_itself_from_the_body(bank_world):
    """`tick_s` comes from the body's pump, not from the loop's own taste (§4)."""
    sensed = SensedBody(bank_world(), tick_s=0.4)
    loop = BodyLoop(sensed)
    assert loop.tick_s == 0.4
    assert BodyLoop(sensed, tick_s=0).tick_s == 0


def test_walking_through_the_loop_still_closes_the_bank_box(bank_world):
    """The loop is not a bypass: everything still goes through `SensedBody.act`."""
    class Walker(Counter):
        def start(self, sensed):
            super().start(sensed)
            sensed.act(Walk(dir=4))

    body = bank_world(banker_at=(110, 100), wall=None)
    loop = run_loop(body)
    try:
        loop.submit(Walker(n=1)).result(timeout=2)
        assert loop.snapshot().bank.closed_reason == "walked"
    finally:
        loop.stop(2)

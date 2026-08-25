"""BodyLoop — the one thread that owns the body (POC-IMPL §4).

The rule this module exists to enforce: **the `Body` is touched by this thread and
nothing else.** `IpcBody._rpc` is a blocking read on a subprocess pipe, so calling it
from the SDK's event loop freezes the transport, and the body is not thread-safe
either way (§D9). So the body lives here, tools post an `Activity` and wait on a
`Future`, and the SDK hands that blocking wait to a worker thread.

The loop never stops observing. An idle tick still calls `SensedBody.observe()`, which
is what keeps `snapshot()` fresh enough for the judge to be run at any moment and for
the journal ring to catch a line that arrived while nothing was running (§D6).

One activity at a time, by construction: `submit` refuses a second while one is in
flight. The tool layer already serialises with its own lock, so that `RuntimeError` is
a bug in the caller rather than a race the loop is expected to arbitrate.

    tick: observe -> reflexes (Phase 1; the list is empty here) -> activity.step

Activities are driven with a contract worth stating once, because every activity in
`activities.py` is written to it:

- `start(sensed)` is called on the tick the activity begins, *after* that tick's
  observe, and `step(sensed)` is called immediately afterwards with the same
  observation. So the first `step` sees the world as it was BEFORE `start`'s action
  landed — which is what lets "you are already there" resolve without costing a tick.
- Every tick after that: observe, then `step`.
- The loop counts `step` calls against `activity.deadline_ticks` and, on reaching it,
  asks the activity for `on_timeout(sensed)` if it has one before falling back to a
  generic `Outcome("timeout", ...)`.
- `finish(sensed)` (optional) is called on every termination path — arrival, timeout,
  cancellation, deadline. `WalkToActivity` cancels its route there, so no exit leaves
  a route running.
"""

from __future__ import annotations

import concurrent.futures
import threading
import time
from typing import Any

from .protocols import Activity, LoopDead, Outcome, SensedSnapshot
from .sensed import SensedBody

#: Extra seconds the tool layer should add when waiting on a Future, so a wait always
#: outlives the loop's own deadline and a hang is reported as a timeout rather than as
#: a tool that never returned (§4).
FUTURE_GRACE_S = 5.0

#: The smallest pause a tick will take, even at `tick_s = 0`. A loop that never
#: blocks holds the GIL through every observe and starves the thread waiting on its
#: Future — which in a test reads as "the loop is slow" and in production would read
#: as a hung tool. Half a millisecond is 2000 ticks a second: still instant for a
#: test, still a yield the scheduler can act on.
MIN_YIELD_S = 0.0005


class BodyLoop(threading.Thread):
    """Observe forever; run one activity at a time; hand its Outcome back on a Future."""

    def __init__(
        self,
        sensed: SensedBody,
        tick_s: float | None = None,
        reflexes: list | None = None,
    ) -> None:
        super().__init__(name="anima-body-loop", daemon=True)
        self.sensed = sensed
        #: 0.4 on the shard (its pump), 0.2 for the mock, 0 in tests. The body decides
        #: this, not the loop: an `IpcBody.observe()` already blocks for `pump_ms`, so
        #: the sleep below is only there to pace a mock that returns instantly (§4).
        self.tick_s = sensed.tick_s if tick_s is None else tick_s
        sensed.tick_s = self.tick_s
        #: Phase 1 puts reflexes here, ahead of `activity.step`. Empty in the PoC — the
        #: seam is the point, so that adding one later is not a redesign.
        self.reflexes: list = list(reflexes or [])

        self.dead = False
        self.last_error: str | None = None
        self.ticks = 0

        self._lock = threading.Lock()
        self._activity: Activity | None = None
        self._future: concurrent.futures.Future | None = None
        self._activity_started = False
        self._steps = 0
        self._cancel_reason: str | None = None
        self._stopping = threading.Event()
        self._observed = threading.Event()
        self._closed = False

    # --- the tool-facing API (any thread) ---------------------------------------

    def submit(self, activity: Activity) -> concurrent.futures.Future:
        """Queue the one in-flight activity and return the Future its Outcome lands on."""
        with self._lock:
            if self.dead:
                raise LoopDead(self.last_error or "body loop is dead")
            if self._stopping.is_set():
                raise LoopDead("body loop is stopping")
            if self._activity is not None:
                raise RuntimeError(
                    f"activity {self._activity.name!r} is already running; "
                    "the tool layer must serialize dispatch")
            future: concurrent.futures.Future = concurrent.futures.Future()
            future.set_running_or_notify_cancel()
            self._activity = activity
            self._future = future
            self._activity_started = False
            self._steps = 0
            self._cancel_reason = None
            return future

    def cancel(self, reason: str) -> None:
        """Ask the loop to end the in-flight activity as `interrupted` on its next tick.

        A flag rather than a direct resolution: whatever the activity is in the middle
        of, ending it is the loop thread's job, because ending a `walk_to` means
        cancelling a route and that touches the body.
        """
        with self._lock:
            if self._activity is not None:
                self._cancel_reason = reason

    def snapshot(self) -> SensedSnapshot:
        return self.sensed.snapshot()

    def record_action(
        self, tool: str, args: dict, outcome_kind: str | None,
        text: str | None, tool_call_idx: int,
    ) -> Any:
        return self.sensed.record_action(tool, args, outcome_kind, text, tool_call_idx)

    def wait_ready(self, timeout: float = 5.0) -> bool:
        """Block until the first observation has landed, so a snapshot is not empty."""
        return self._observed.wait(timeout)

    def stop(self, timeout: float = 5.0) -> None:
        """Cancel, stop the thread, close the body. Idempotent."""
        self.cancel("body loop stopping")
        self._stopping.set()
        if self.is_alive():
            self.join(timeout)
        # If the thread never ran (or died before its `finally`), the body still has a
        # subprocess to reap. Safe from this thread only because the loop has exited.
        self._close_body()

    # --- the loop thread ---------------------------------------------------------

    def run(self) -> None:
        try:
            while not self._stopping.is_set():
                started_at = time.monotonic()
                try:
                    self.sensed.observe()
                except Exception as exc:  # the body itself failed: the loop is done
                    self._die(exc)
                    return
                self.ticks += 1
                self._observed.set()
                if not self._tick():
                    return
                self._pace(started_at)
        finally:
            self._drain_pending()
            self._close_body()

    def _tick(self) -> bool:
        """One activity step. Returns False when the loop must exit."""
        with self._lock:
            activity = self._activity
            reason = self._cancel_reason
            self._cancel_reason = None
        if activity is None:
            return True                      # idle, but still observing — that is §4
        if reason is not None:
            self._resolve(Outcome("interrupted", reason))
            return True
        try:
            for reflex in self.reflexes:     # Phase 1 seam; empty list in the PoC
                out = reflex(self.sensed, activity)
                if out is not None:
                    self._resolve(out)
                    return True
            if not self._activity_started:
                self._activity_started = True
                activity.start(self.sensed)
            self._steps += 1
            outcome = activity.step(self.sensed)
            if outcome is None and self._steps >= activity.deadline_ticks:
                outcome = self._timed_out(activity)
        except Exception as exc:
            self._die(exc)
            return False
        if outcome is not None:
            self._resolve(outcome)
        return True

    def _timed_out(self, activity: Activity) -> Outcome:
        """An activity that knows how far it got says so; otherwise a bare timeout."""
        on_timeout = getattr(activity, "on_timeout", None)
        if callable(on_timeout):
            return on_timeout(self.sensed)
        seconds = self._steps * self.tick_s
        return Outcome("timeout", f"{activity.name} gave up after {seconds:.0f}s")

    def _resolve(self, outcome: Outcome) -> None:
        """End the current activity and hand the Outcome to whoever is waiting."""
        with self._lock:
            activity, future = self._activity, self._future
            self._activity = self._future = None
            self._activity_started = False
            self._steps = 0
        if activity is not None:
            finish = getattr(activity, "finish", None)
            if callable(finish):
                try:
                    finish(self.sensed)
                except Exception as exc:  # a failed cleanup must not eat the Outcome
                    self.last_error = f"{activity.name}.finish: {type(exc).__name__}: {exc}"
        if future is not None and not future.done():
            future.set_result(outcome)

    def _die(self, exc: BaseException) -> None:
        """A body exception is terminal: report it as an Outcome, then refuse work.

        Not raised into the tool: a dead bridge is something the run should record and
        end on, and a tool that raised would lose the reason on its way up (§4).
        """
        detail = f"{type(exc).__name__}: {exc}"
        with self._lock:
            self.dead = True
            self.last_error = detail
        self._resolve(Outcome("body_error", detail))

    def _drain_pending(self) -> None:
        """Nobody is left to step the activity; unblock whoever is waiting on it."""
        with self._lock:
            future = self._future
            self._activity = self._future = None
        if future is not None and not future.done():
            future.set_result(Outcome("interrupted", "body loop stopped"))

    def _pace(self, started_at: float) -> None:
        """Keep the tick at `tick_s`, counting whatever `observe()` already spent.

        `IpcBody.observe()` blocks for its own pump, so on the shard this usually
        sleeps nothing. `MockBody` returns instantly and this is the entire clock.
        """
        remaining = max(self.tick_s - (time.monotonic() - started_at), MIN_YIELD_S)
        self._stopping.wait(remaining)

    def _close_body(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self.sensed.close()
        except Exception as exc:  # pragma: no cover - a close that fails is still done
            self.last_error = self.last_error or f"close: {type(exc).__name__}: {exc}"

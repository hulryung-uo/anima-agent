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

    tick: observe -> reflexes -> activity.step

Phase 1 filled the reflex slot in (PHASE1-IMPL §2.4, §3). A reflex does not merely
END the model's activity any more — it TAKES the body, runs activities of its own,
and gives it back when its condition clears. Three consequences the rest of this
module is shaped by:

- **The in-flight tool comes back as `interrupted` immediately.** Not held, not
  queued: the model is handed the fact and the report, and decides again. Leaving
  the call hanging would make a reflex look, from the model's side, like a tool that
  froze (§2.4 rule 1).
- **A `submit` made while a reflex holds the body QUEUES.** Refusing it would cost
  the model a turn to retry, so it waits — bounded by its own `deadline_ticks`, and
  answered with `interrupted: {reflex} held the body for {n}s` if it runs out
  (§2.4 rule 2). Depth one, because `ToolRunner` already serialises dispatch.
- **Nothing can turn a reflex off from outside.** There is no such method here and
  §4 defines no such tool (§2.4 rule 4).

Events are a FAN-OUT, not a queue: `subscribe()` opens a private `Queue` and
`publish()` copies each event into every one of them. Two consumers on one queue
steal each other's events — the controller waiting to wake the model, and a
`wait_for_event` tool waiting for the same damage — which is POC-IMPL §D6's journal
delta over again (C23/C24).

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
import dataclasses
import hashlib
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .protocols import (
    Activity,
    LoopDead,
    Outcome,
    SensedSnapshot,
    interrupted_held_body,
    interrupted_took_body,
)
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

#: Depth of each subscriber's event queue (§2.2). A day is 1200 ticks and a slow
#: consumer must leave a NUMBER behind rather than a heap: over the cap the event is
#: dropped and `events_dropped` counts it, so the run log can say so.
EVENT_QUEUE_MAX = 256

#: How many reflex episodes `[reflexes] recent:` can quote (§6).
REFLEX_HISTORY_MAX = 3

#: How many characters of the `obs_digest` a `reflex.jsonl` row carries (PHASE2-IMPL
#: §9.1). Twelve hex characters of a sha256 is a collision every few billion rows and
#: a line a person can still read next to a tool call's own.
OBS_DIGEST_CHARS = 12

#: The activity attributes a `reflex.jsonl` row may quote as `args`. A whitelist and
#: not "everything simple": an activity carries its own bookkeeping (`_steps`, tick
#: budgets, cursors) and a row that changed shape when a reflex gained a counter would
#: make PHASE1-IMPL §10's replay non-deterministic for a reason that has nothing to do
#: with the body.
REFLEX_ARG_KEYS = ("x", "y", "reach", "serial", "target", "container", "graphic",
                   "amount", "seconds", "direction", "steps", "button", "gump")


@dataclass(frozen=True)
class Event:
    """One wake-up reason (§2.2). `kind`, the tick it happened on, and its facts.

    The controller renders `[woke] {kind}: ...` from `data` and appends the situation
    report, so a `data` key is something a sentence will be built out of — never a
    handle to a live object, because an event may sit in a queue for many ticks and
    whatever it pointed at would have moved on.
    """

    kind: str
    tick: int
    data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ReflexEpisode:
    """One completed reflex hold, for `[reflexes] recent:` (§6)."""

    name: str
    reason: str
    note: str
    took_at: int
    released_at: int


def _is_reflex(candidate: Any) -> bool:
    """A `protocols.Reflex`, as opposed to the PoC's `f(sensed, activity)` callable.

    Duck-typed rather than `isinstance`: `@runtime_checkable` only checks method
    NAMES anyway, and the two forms are told apart by exactly those names.
    """
    return all(callable(getattr(candidate, attr, None))
               for attr in ("check", "make_activity", "released"))


def _activity_args(activity: Any) -> dict:
    """`REFLEX_ARG_KEYS` off an activity, as JSON-able scalars (§9.1).

    An activity that supplies its own `log_args()` wins — a reflex's activity knows
    which of its fields is the argument and which is a cursor, and this whitelist is
    only the answer for the ones that do not say.
    """
    if activity is None:
        return {}
    said = getattr(activity, "log_args", None)
    if callable(said):
        try:
            return {str(k): v for k, v in dict(said()).items()}
        except Exception:  # pragma: no cover - a broken hook is not a failed row
            return {}
    out: dict[str, Any] = {}
    for key in REFLEX_ARG_KEYS:
        if not hasattr(activity, key):
            continue
        value = getattr(activity, key)
        if isinstance(value, (bool, int, float, str)) or value is None:
            out[key] = value
    return out


def _doing(reflex: Any) -> str:
    """What to put in the brackets of `held the body for 12s (bandaging)`."""
    if reflex is None:
        return "busy"
    try:
        state = dict(reflex.state)
    except Exception:  # pragma: no cover - defensive
        state = {}
    return str(state.get("phase") or getattr(reflex, "name", "busy"))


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
        #: `f(snapshot, tick)` called after every observe, before the reflexes get a
        #: look. The day controller hooks it to run the watcher board and to turn what
        #: changed between two observations into events (§2.2, §5) — both of which are
        #: readings, not actions, which is why an observer belongs here and not in the
        #: reflex list. A raise is swallowed and counted: a watcher that throws must
        #: not end a day the body was surviving fine.
        self.on_tick: Any = None
        self.observer_errors = 0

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

        # --- Phase 1: reflex ownership and the queue behind it (§2.4) ----------
        #: The reflex holding the body, its firing reason, the tick it took it on,
        #: and the activity it is running right now (`None` between activities).
        self._reflex: Any = None
        self._reflex_reason: str = ""
        self._reflex_since: int = 0
        self._reflex_activity: Activity | None = None
        self._reflex_started = False
        self._reflex_steps = 0
        self._reflex_history: list[ReflexEpisode] = []
        #: `{name: {"fired": n, "ticks": n}}` for the WHOLE run. Separate from the
        #: history ring because the ring is capped at three for the report's sake
        #: (§6) and §8.3 wants per-reflex totals for a day of twelve hundred ticks.
        #: One is what the model reads; the other is what the record keeps.
        self.reflex_totals: dict[str, dict[str, int]] = {}
        #: PHASE2-IMPL §9.1: `f(row) -> None`, and every reflex ACTION goes through it.
        #: PHASE1-IMPL §10 asked for this file — "a replay is only deterministic if the
        #: reflexes' actions are recorded too" — and Phase 1 shipped without it (§13 C4),
        #: which is why `pairs.jsonl` cannot otherwise tell hp jumping 39 -> 118 because
        #: the model bandaged from hp jumping because `SurviveReflex` did. Off by
        #: default and set by whoever owns the run directory; a sink that throws is
        #: swallowed and counted, because a logger must not end a day.
        self.reflex_log: Any = None
        self.reflex_rows = 0
        self.reflex_log_errors = 0
        #: A `submit` made while a reflex holds the body: it waits here rather than
        #: being refused, and `_waited` counts it against its own deadline.
        self._pending: Activity | None = None
        self._pending_future: concurrent.futures.Future | None = None
        self._waited = 0

        # --- Phase 1: the event fan-out (§2.2, C24) ----------------------------
        self._subscribers: list[queue.Queue] = []
        self.events_dropped = 0
        #: One subscription opened up front so `loop.events.get()` reads as the
        #: controller's own queue. Every other consumer opens its own with
        #: `subscribe()`; nobody shares one, which is the whole of C24.
        self.events: queue.Queue = self.subscribe()

    # --- the tool-facing API (any thread) ---------------------------------------

    def submit(self, activity: Activity) -> concurrent.futures.Future:
        """Queue the one in-flight activity and return the Future its Outcome lands on."""
        with self._lock:
            if self.dead:
                raise LoopDead(self.last_error or "body loop is dead")
            if self._stopping.is_set():
                raise LoopDead("body loop is stopping")
            busy = self._activity or self._pending
            if busy is not None:
                raise RuntimeError(
                    f"activity {busy.name!r} is already running; "
                    "the tool layer must serialize dispatch")
            future: concurrent.futures.Future = concurrent.futures.Future()
            future.set_running_or_notify_cancel()
            if self._reflex is not None:
                # §2.4 rule 2: a reflex has the body. Wait in line rather than being
                # refused — a refusal costs the model a turn to retry, and one bandage
                # cycle (about 12s) fits inside most tool deadlines anyway.
                self._pending = activity
                self._pending_future = future
                self._waited = 0
                return future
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
                return
            pending, future = self._pending, self._pending_future
            self._pending = self._pending_future = None
        if future is not None and not future.done():
            # Still in the queue behind a reflex: nothing has been started, so there
            # is no route to cancel and no `finish` to run. Answer it here.
            _ = pending
            future.set_result(Outcome("interrupted", reason))

    def snapshot(self) -> SensedSnapshot:
        """The sensed snapshot with the reflexes' own state folded in.

        The reflexes belong to the loop, not to `SensedBody`, so this is where the
        two views join. `report_fn` is handed a snapshot and nothing else, which is
        why `[reflexes]` has to arrive by this route (§6).
        """
        return dataclasses.replace(self.sensed.snapshot(),
                                   reflexes=self.reflex_state())

    # --- events: a fan-out, never a shared queue (§2.2, C24) ---------------------

    def subscribe(self, maxsize: int = EVENT_QUEUE_MAX) -> queue.Queue:
        """Open a private event queue. Every `publish` copies into all of them."""
        q: queue.Queue = queue.Queue(maxsize=maxsize)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        """Close a subscription. A `wait_for_event` tool calls this on every exit."""
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, kind: str, data: dict | None = None) -> Event:
        """Fan one event out to every subscriber; count the ones that would not fit.

        A full queue drops rather than blocks: the loop thread is the one publishing
        and a consumer that has stopped reading must cost a counter, not the body.
        """
        event = Event(kind=kind, tick=self.ticks, data=dict(data or {}))
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(event)
            except queue.Full:
                self.events_dropped += 1
        return event

    # --- what the report and the harness read off the reflexes (§6) --------------

    def reflex_state(self) -> tuple:
        """`(holding, {name: state}, recent)` as a tuple the report renders.

        Read-only by construction: `Reflex.state` is a property and nothing here
        writes to it. §1.2(b)'s lesson is that "am I healing" must have exactly one
        home, and this is the window onto it, not a second copy.
        """
        with self._lock:
            active = self._reflex
            reason = self._reflex_reason
            since = self._reflex_since
            history = tuple(self._reflex_history[-REFLEX_HISTORY_MAX:])
        states = {}
        for reflex in self.reflexes:
            if not _is_reflex(reflex):
                continue
            try:
                states[reflex.name] = dict(reflex.state)
            except Exception:  # a broken state property must not break the report
                states[reflex.name] = {}
        holding = None
        if active is not None:
            holding = {"name": active.name, "reason": reason, "since_tick": since,
                       "ticks": max(0, self.ticks - since)}
        return (holding, states, history)

    @property
    def reflex_holder(self) -> Any:
        """The reflex that has the body, or `None`. The harness's `ready_to_fight`
        reads a reflex's own `state` through `reflex_state()`; this is for tests."""
        with self._lock:
            return self._reflex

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
                self._notify()
                if not self._tick():
                    return
                self._pace(started_at)
        finally:
            self._drain_pending()
            self._close_body()

    def _notify(self) -> None:
        """Hand this tick's snapshot to the observer, if anybody hooked one.

        Taken through `self.snapshot()` so the observer sees the same joined view the
        report does — including `[reflexes]`, which lives on the loop and not on
        `SensedBody`.
        """
        observer = self.on_tick
        if observer is None:
            return
        try:
            observer(self.snapshot(), self.ticks)
        except Exception as exc:  # noqa: BLE001 - see the attribute's comment
            self.observer_errors += 1
            self.last_error = f"on_tick: {type(exc).__name__}: {exc}"

    def _tick(self) -> bool:
        """One tick: reflexes first, then whatever the model has running.

        The order is §2.4's, and every clause of it is load-bearing. A reflex is
        checked even when nothing is running — the PoC's seam only ran when there was
        an activity to end, and a warrior standing still at 26% HP would never have
        been healed by it.
        """
        if not self._reflex_phase():
            return False
        if self._reflex is not None:
            self._age_pending()
            return True
        self._promote_pending()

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
            for reflex in self.reflexes:     # the PoC's callable seam, still honoured
                if _is_reflex(reflex):
                    continue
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

    # --- reflexes (§2.4, §3) -----------------------------------------------------

    def _reflex_phase(self) -> bool:
        """Release, preempt, fire, or step. Returns False only if the loop must exit.

        Wrapped whole in a `try`, and a failure RELEASES the body rather than killing
        the loop: a reflex that throws is a bug in code the model cannot see or route
        around, and dying on it would end a day that was otherwise fine. The body
        error path stays reserved for the BODY failing (§4).
        """
        try:
            active = self._reflex
            if active is not None:
                if active.released(self.sensed):
                    self._release_reflex("released")
                    active = None
                else:
                    fired = self._scan_reflexes(above=active.priority)
                    if fired is not None:
                        self._release_reflex(f"preempted by {fired[0].name}")
                        self._take_reflex(*fired)
                        self._step_reflex(fired[0])
                    else:
                        self._step_reflex(active)
                    return True
            fired = self._scan_reflexes(above=None)
            if fired is not None:
                self._take_reflex(*fired)
                # Step it on the tick it fired. "Immediately, once" is §2.4 rule 1,
                # and a reflex that waited a tick to start would spend that tick
                # taking whatever hit made it fire.
                self._step_reflex(fired[0])
        except Exception as exc:  # noqa: BLE001 - see the docstring
            name = getattr(self._reflex, "name", "reflex")
            self.last_error = f"{name}: {type(exc).__name__}: {exc}"
            self._release_reflex(f"failed: {type(exc).__name__}: {exc}")
        return True

    def _scan_reflexes(self, *, above: int | None) -> tuple[Any, str] | None:
        """The highest-priority reflex whose `check` fires, or `None`.

        `above` is the priority that has to be BEATEN — equal does not preempt, so a
        reflex that keeps re-firing cannot take the body back off one that already
        holds it, and a pair at the same priority cannot flap (§2.4 rule 3).
        """
        candidates = [r for r in self.reflexes if _is_reflex(r)]
        for reflex in sorted(candidates, key=lambda r: -r.priority):
            if above is not None and reflex.priority <= above:
                break
            reason = reflex.check(self.sensed)
            if reason:
                return reflex, reason
        return None

    # --- what the code did, as opposed to what the model did (§9.1) --------------

    def _note_reflex(self, reflex: Any, action: str, activity: Any = None,
                     **extra: Any) -> None:
        """One `reflex.jsonl` row: `{tick, reflex, phase, action, args, obs_digest}`.

        Three actions are written and each answers a different question a replay asks.
        `took`/`released` bound the interval the body was not the model's — which is
        the `reflex_active` label §9.2 needs and the only thing that can explain a hp
        jump the transcript has no tool call for. Between them, one row per ACTIVITY
        the reflex starts: that is the reflex's action, in the same unit a tool call is
        recorded in, so the two files interleave by tick without either being rescaled.

        Not one row per step. A reflex holds the body for hundreds of ticks and steps
        an activity on every one of them; a file of those would be a tick log wearing a
        reflex's name, and the fact worth keeping is that it walked, not that walking
        took 84 observations.
        """
        sink = self.reflex_log
        if sink is None:
            return
        row = {
            "tick": self.ticks,
            "reflex": str(getattr(reflex, "name", "reflex")),
            "phase": _doing(reflex),
            "action": action,
            "args": _activity_args(activity),
            "obs_digest": self._obs_digest(),
        }
        row.update(extra)
        try:
            sink(row)
            self.reflex_rows += 1
        except Exception:  # noqa: BLE001 - see the attribute's comment
            self.reflex_log_errors += 1

    def _obs_digest(self) -> str:
        """`sha256` of the whitelisted observation, first `OBS_DIGEST_CHARS` (§9.1).

        The SAME whitelist `tool_calls.jsonl` records as `obs_before`
        (`obs/report.whitelisted_obs`), so a replay can check that the world a reflex
        acted on is the world the row before it recorded — and an empty string when
        there is no observation, because a digest of nothing that looked like a digest
        would be the worst possible thing in this file.
        """
        obs = getattr(getattr(self.sensed, "snapshot", lambda: None)(), "obs", None)
        if obs is None:
            return ""
        from ..obs.report import whitelisted_obs
        try:
            blob = json.dumps(whitelisted_obs(obs), default=str, sort_keys=True)
        except Exception:  # pragma: no cover - defensive
            return ""
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:OBS_DIGEST_CHARS]

    def _take_reflex(self, reflex: Any, reason: str) -> None:
        """Hand the body over — and end the model's activity as `interrupted` (rule 1)."""
        with self._lock:
            self._reflex = reflex
            self._reflex_reason = reason
            self._reflex_since = self.ticks
            self._reflex_activity = None
            self._reflex_started = False
            self._waited = 0
        if self._activity is not None:
            self._resolve(Outcome("interrupted",
                                  interrupted_took_body(reflex.name, reason)))
        self.sensed.actor = reflex.name
        self._note_reflex(reflex, "took", None, reason=reason)
        self.publish("reflex_taken", {"reflex": reflex.name, "reason": reason})

    def _release_reflex(self, note: str) -> None:
        """Give the body back, remember the episode, and say so on the wire.

        The event is not politeness: HP jumped from 39 to 118 and the character moved
        three tiles, and a model that is not told will narrate progress it did not
        make (§3.3, PLAN §3.1-3).
        """
        with self._lock:
            reflex = self._reflex
            reason, since = self._reflex_reason, self._reflex_since
            activity = self._reflex_activity
            self._reflex = None
            self._reflex_reason = ""
            self._reflex_activity = None
            self._reflex_started = False
        if reflex is None:
            return
        self._finish_activity(activity)
        self.sensed.actor = None
        detail = self._reflex_note(reflex, note)
        self._reflex_history.append(ReflexEpisode(
            name=reflex.name, reason=reason, note=detail,
            took_at=since, released_at=self.ticks))
        del self._reflex_history[:-REFLEX_HISTORY_MAX]
        total = self.reflex_totals.setdefault(reflex.name, {"fired": 0, "ticks": 0})
        total["fired"] += 1
        total["ticks"] += max(0, self.ticks - since)
        self._note_reflex(reflex, "released", None, reason=reason, note=detail,
                          held_ticks=max(0, self.ticks - since))
        self.publish("reflex_released", {
            "reflex": reflex.name, "reason": reason, "note": detail,
            "held_ticks": max(0, self.ticks - since)})

    @staticmethod
    def _reflex_note(reflex: Any, fallback: str) -> str:
        """What the reflex says it accomplished, if it says anything."""
        note = getattr(reflex, "release_note", None)
        if callable(note):
            try:
                said = note()
            except Exception:  # pragma: no cover - a broken note is not a failure
                said = None
            if said:
                return str(said)
        return fallback

    def _step_reflex(self, reflex: Any) -> None:
        """Drive the reflex's own activity, asking for a new one when it finishes.

        Same `start`-then-`step`-on-one-observation contract every tool activity is
        written to, so the activities in `activities.py` can be reused verbatim.
        """
        activity = self._reflex_activity
        if activity is None:
            activity = reflex.make_activity(self.sensed)
            with self._lock:
                self._reflex_activity = activity
                self._reflex_started = False
                self._reflex_steps = 0
            self._note_reflex(reflex, str(getattr(activity, "name", "activity")),
                              activity)
        if not self._reflex_started:
            self._reflex_started = True
            activity.start(self.sensed)
        self._reflex_steps += 1
        outcome = activity.step(self.sensed)
        if outcome is None and self._reflex_steps >= activity.deadline_ticks:
            # The same deadline every tool activity is held to. A reflex stage
            # machine that stops making progress must hand the body back, not own
            # the rest of the day.
            outcome = self._timed_out(activity, self._reflex_steps)
        if outcome is None:
            return
        self._finish_activity(activity)
        with self._lock:
            self._reflex_activity = None
            self._reflex_started = False
        done = getattr(reflex, "on_activity_done", None)
        if callable(done):
            done(outcome, self.sensed)

    def _finish_activity(self, activity: Activity | None) -> None:
        """`finish` on every termination path, exactly as `_resolve` does it (§4).

        A reflex's activity walks and lifts like any other, so a route left running or
        an item left on the cursor is the same defect here as it is there — and a
        cleanup that throws must not swallow the release.
        """
        if activity is None:
            return
        finish = getattr(activity, "finish", None)
        if not callable(finish):
            return
        try:
            finish(self.sensed)
        except Exception as exc:  # noqa: BLE001 - a failed cleanup is not a failed release
            self.last_error = f"{activity.name}.finish: {type(exc).__name__}: {exc}"

    # --- the queue behind a reflex (§2.4 rule 2) ---------------------------------

    def _age_pending(self) -> None:
        """Charge a queued activity one tick, and answer it if its budget runs out."""
        with self._lock:
            activity, future = self._pending, self._pending_future
            if activity is None:
                return
            self._waited += 1
            if self._waited <= max(1, activity.deadline_ticks):
                return
            waited, self._waited = self._waited, 0
            self._pending = self._pending_future = None
            reflex = self._reflex
        if future is not None and not future.done():
            seconds = waited * max(self.tick_s, 0.0) or float(waited)
            future.set_result(Outcome("interrupted", interrupted_held_body(
                getattr(reflex, "name", "a reflex"), seconds, _doing(reflex))))

    def _promote_pending(self) -> None:
        """The reflex let go: start the tool that was waiting behind it."""
        with self._lock:
            if self._pending is None or self._activity is not None:
                return
            self._activity, self._pending = self._pending, None
            self._future, self._pending_future = self._pending_future, None
            self._activity_started = False
            self._steps = 0
            self._waited = 0
            self._cancel_reason = None

    def _timed_out(self, activity: Activity, steps: int | None = None) -> Outcome:
        """An activity that knows how far it got says so; otherwise a bare timeout."""
        on_timeout = getattr(activity, "on_timeout", None)
        if callable(on_timeout):
            return on_timeout(self.sensed)
        seconds = (self._steps if steps is None else steps) * self.tick_s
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
        """Nobody is left to step the activity; unblock whoever is waiting on it.

        Both slots: the one running and the one queued behind a reflex. A future that
        is never resolved is a tool call that never returns, and the reason for it is
        lost with the thread that would have explained it.
        """
        with self._lock:
            futures = [self._future, self._pending_future]
            self._activity = self._future = None
            self._pending = self._pending_future = None
        for future in futures:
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

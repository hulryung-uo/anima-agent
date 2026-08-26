"""The day — 1200 ticks, and the question of when to wake the model (PHASE1-IMPL §2).

Phase 0's episode was six turns: one `query`, one `receive_response`, a verdict. A day
is a different object. The model is not driving a conversation to a conclusion; it is
**living somewhere**, and the harness has to decide, hundreds of times, whether anything
has happened that is worth the price of telling it. §2.2 puts it as plainly as it can
be put: cadence is cost, and the event table is the lever.

Four things live here and nothing else does.

**`DayClock` counts ticks, not seconds.** `BodyLoop.ticks` is the clock because the loop
observes whether or not anybody is thinking, so a slow model gets FEWER chances inside
the same day rather than a longer day — which is the only way our 1200 ticks and
anima2's 1200 ticks are the same benchmark (§2.1). The wall clock is a safety net at
four times a normal day and nothing more.

**`DayController._observe` is the only per-tick reader.** It runs the watcher board and
turns the difference between two observations into events. It never acts; every action
in this project belongs to a tool or to a reflex, and §5's first principle is that an
alarm is not a repair.

**`await_wake` is the cost lever.** It blocks on this controller's OWN event
subscription — never a shared queue, because a `wait_for_event` tool is reading the same
stream and two consumers on one queue steal each other's events (C24). Damage inside one
200ms window becomes one wake. A stretch with nothing in it becomes one `idle` wake every
112 ticks. Money narrows both: past $6 the idle wake halves in frequency, past $8 only
damage and death and the end of the day get through, and at $10 the day stops (§2.7).

**`render_wake` says what happened in one line and then the report.** The report is
attached because the model has no other route to an observation — it cannot look without
spending a turn — and it is rendered through the same `report_fn` the tools use, so the
journal cursor advances in exactly one place (§2.2, C25).

What is deliberately NOT here: any decision about what to do. The controller wakes the
model and writes down what the wake cost. It does not steer, it does not summarise, and
it does not tell the model what to do about what woke it.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Any

from ..anima2 import obsview
from ..anima2.constants import (
    BANDAGE_RESOLVED_CLILOCS,
    CURE_FAILED_CLILOCS,
    GOLD_GRAPHIC,
    RESURRECTION_TITLE_CLILOC,
)
from ..body.loop import BodyLoop, Event
from ..obs.report import DayStatus
from ..tools.v0 import make_report_fn
from ..watchers import WatcherBoard

#: anima2's day, in anima2's unit (`village.py:1269-1274`). At a 400ms pump that is
#: eight minutes of shard time before anything the model does is counted.
DAY_TICKS = 1200

#: §2.2. 112 ticks ≈ 45 seconds at the shard's pump: the middle of PLAN §7's
#: 30–60s event-driven estimate, and short enough that a warrior standing in an empty
#: pocket does not sleep through the prey watcher refilling it.
IDLE_WAKE_TICKS = 112

#: §2.1's safety net: four times a normal day. Reaching it means something is wedged
#: that the tick clock cannot see, and the day stops as `wall_clock` rather than
#: running until somebody notices.
DAY_WALL_S = 3600.0

#: C17. The day is over but a reflex still has the body — it may be halfway through a
#: resurrection. Sixty seconds to finish, then the loop stops regardless, and how long
#: it actually took goes in `meta.json`.
DAY_GRACE_TICKS = 150

#: §2.2's "200ms window" for damage. Wall-clock rather than ticks because it is a
#: statement about how fast hits arrive, not about how fast we observe.
DAMAGE_COALESCE_S = 0.2

#: §2.2: at most twelve journal lines ride on one wake.
JOURNAL_WAKE_MAX = 12

#: §3.1's `SurviveReflex` threshold, read here only to name the crossing. The
#: authoritative copy is the reflex's own — this one never decides anything, it just
#: says "you went under" once per crossing, which is the difference between a fact and
#: the second copy of a threshold that §1.2(a) traces a class of anima2 deaths to.
HP_FLOOR = 0.40

#: §2.7's ladder. `BudgetWatcher` says these numbers to the model; these three
#: constants are what the CONTROLLER does about them, which is a different thing and is
#: why the watcher does not do it (§5 principle 1).
COST_SLOW_USD = 6.0
COST_NARROW_USD = 8.0
COST_CAP_USD = 10.0

#: What still wakes the model past `COST_NARROW_USD`.
NARROW_KINDS = frozenset({"damage", "death", "day_over"})

#: Everything `await_wake` will return, in the order §2.2's table gives them.
WAKE_KINDS = (
    "damage", "hp_floor", "death", "alive", "reflex_taken", "reflex_released",
    "journal", "corpse", "watcher", "idle", "day_over",
)

#: How old a queued event may be and still be a reason to WAKE (§2.2). Measured on run
#: d-m3: the model spent one five-minute response fighting and shopping, and the wake
#: after it was announced as `[woke] damage: 27` — a hit taken 452 ticks earlier. The
#: report under the wake was current, so nothing was wrong with what the model could
#: SEE; what was wrong was the sentence saying it had just been hit. An event learned
#: about three minutes late is history, and the report is where history goes. Same
#: number as the idle window because it is the same judgement: past 45 seconds, "this
#: just happened" is not true any more.
STALE_WAKE_TICKS = IDLE_WAKE_TICKS

#: How long a blocked `await_wake` waits between looks. Small enough that the day's
#: end and a cancellation are both noticed promptly; large enough that a quiet stretch
#: of a 1200-tick day is not a spin loop.
POLL_S = 0.05

#: §2.2's journal whitelist, as phrases. The clilocs are next to them because a shard
#: sends some of these localized and the mock sends them as text; matching both is what
#: keeps `test_day_loop` and a live day looking at the same rule.
JOURNAL_PHRASES: tuple[str, ...] = (
    "Bank container has",
    "You have been resurrected",
    "You are dead",
    "You have killed",
    "Your skill in",
    "I will not do business",
    "gold coins",
)
JOURNAL_CLILOCS: frozenset[int] = frozenset(
    {RESURRECTION_TITLE_CLILOC} | set(BANDAGE_RESOLVED_CLILOCS) | set(CURE_FAILED_CLILOCS)
)


# --- the clock ------------------------------------------------------------------------


@dataclass
class DayClock:
    """`loop.ticks - t0`, and the two ways a day can end without the model saying so.

    §2.1: ticks and not wall seconds. The loop observes while the model thinks, so a
    model that takes twenty seconds to answer has spent fifty ticks of its day either
    way — which is what makes our 1200 and anima2's 1200 comparable at all. Anchoring
    to wall time would hand a slow model a longer day and quietly delete the comparison.
    """

    loop: Any
    day_ticks: int = DAY_TICKS
    wall_s: float = DAY_WALL_S
    t0: int = 0
    started_at: float = 0.0

    def start(self) -> "DayClock":
        self.t0 = int(getattr(self.loop, "ticks", 0))
        self.started_at = time.monotonic()
        return self

    @property
    def tick(self) -> int:
        return int(getattr(self.loop, "ticks", 0))

    def elapsed(self) -> int:
        return max(0, self.tick - self.t0)

    def remaining(self) -> int:
        return max(0, self.day_ticks - self.elapsed())

    def over(self) -> bool:
        return self.elapsed() >= self.day_ticks

    def wall_elapsed(self) -> float:
        return 0.0 if not self.started_at else time.monotonic() - self.started_at

    def wall_over(self) -> bool:
        return self.wall_elapsed() >= self.wall_s


# --- the controller -------------------------------------------------------------------


class DayController:
    """One day: the clock, the watchers, the event fan-in, and the wake messages."""

    def __init__(
        self,
        loop: BodyLoop,
        *,
        goal: str = "",
        judge: Any = None,
        log: Any = None,
        board: WatcherBoard | None = None,
        day_ticks: int = DAY_TICKS,
        wall_s: float = DAY_WALL_S,
        idle_wake_ticks: int = IDLE_WAKE_TICKS,
        cost_cap_usd: float = COST_CAP_USD,
        grace_ticks: int = DAY_GRACE_TICKS,
        memory: Any = None,
    ) -> None:
        self.loop = loop
        self.goal = goal
        #: PHASE2-IMPL §5.2. A `memory.MemoryStore`, or `None` for a day that keeps
        #: nothing — B6's control arm and every Phase 1 regression run (§0.2), which is
        #: why `None` has to leave `opening()` and `render_wake()` byte for byte what
        #: they were. The controller calls exactly two methods on it and knows nothing
        #: else about it: what goes in the message is memory's decision, including how
        #: much of it fits (§5.2's 1,200 and 400 characters are enforced there, not
        #: here). A day that fails to read its own memory still runs — the block is
        #: dropped and the day is noted as having had none, because the alternative is
        #: a benchmark that dies on a directory permission.
        self.memory = memory
        self.judge = judge
        self.log = log
        self.board = board if board is not None else WatcherBoard()
        self.clock = DayClock(loop, day_ticks=day_ticks, wall_s=wall_s)
        self.idle_wake_ticks = idle_wake_ticks
        self.cost_cap_usd = cost_cap_usd
        self.grace_ticks = grace_ticks

        #: Our own subscription. `wait_for_event` opens its own; nobody shares (C24).
        self.events: queue.Queue = loop.subscribe()
        self.report_fn = make_report_fn(loop, watchers=self.board,
                                        day_fn=self.day_status)

        # --- the score, sampled every tick so a snapshot is never needed to ask -----
        self.banked = 0
        self.running_max = 0
        self.carried = 0
        self.looted_gold = 0

        # --- the money and the context (§2.7, §2.5) ---------------------------------
        self.spent_usd = 0.0
        self._cost_last = 0.0
        self.context_tokens = 0
        self.context_pct = 0.0
        self.max_context_tokens = 0
        self.max_context_pct = 0.0
        self.compactions = 0
        self.wakes = 0
        self.events_stale = 0
        self.stop_reason: str | None = None
        #: How many times `self.memory` raised while rendering a block. Counted rather
        #: than logged at the model: §2.5 asks whether memory REACHED the prompt, and
        #: "it threw four times" is that answer in the one place `meta.json` can read.
        self.memory_errors = 0

        # --- what `_observe` has to remember between two ticks ----------------------
        self._dmg_cursor: tuple[int, int] = (-1, -1)
        self._journal_seq = 0
        self._hp_floor_armed = True
        self._was_dead = False
        self._corpses_seen: set[int] = set()
        self._last_walk_at: int | None = None
        self._wedge_said_for: int | None = None
        self._pack_gold = 0
        self._damage_bucket: dict[str, Any] | None = None
        self._last_wake_tick = 0
        self._stopping = threading.Event()

    # --- lifecycle ---------------------------------------------------------------

    def start(self) -> "DayController":
        """Take the clock's zero and hook the loop's per-tick observer."""
        self.clock.start()
        self._last_wake_tick = self.clock.tick
        snapshot = self.loop.snapshot()
        self._pack_gold = _pack_gold(getattr(snapshot, "obs", None))
        self._sample(snapshot)
        self.loop.on_tick = self._observe
        return self

    def close(self) -> None:
        """Unhook. Idempotent, and safe to call from any thread."""
        self._stopping.set()
        if self.loop.on_tick is self._observe:
            self.loop.on_tick = None
        self.loop.unsubscribe(self.events)

    def wait_out_reflex(self) -> int:
        """C17: the day is over but a reflex has the body. Give it `grace_ticks`.

        Returns how many ticks were actually waited, which goes in `meta.json`. A day
        judged in the middle of a resurrection would report a death the harness was
        three seconds from undoing, and "we waited and it finished" and "we waited and
        it did not" are different findings that a single number can carry.
        """
        if self.loop.reflex_holder is None:
            return 0
        start = self.clock.tick
        deadline = start + self.grace_ticks
        while self.clock.tick < deadline and self.loop.reflex_holder is not None:
            if self._stopping.wait(POLL_S):
                break
        return max(0, self.clock.tick - start)

    # --- the per-tick observer (§5's hooks, §2.2's event sources) ------------------

    def _observe(self, snapshot: Any, tick: int) -> None:
        """One tick: score it, show it to the watchers, publish what changed.

        Runs on the loop thread, after `observe()` and before the reflexes get a look.
        Everything in here is a READING. The one call that looks like an action —
        `loop.publish` — only copies a sentence into some queues.
        """
        obs = getattr(snapshot, "obs", None)
        if obs is None:
            return
        self._sample(snapshot)
        self._run_board(snapshot, tick)
        self._publish_world(snapshot, obs, tick)

    def _sample(self, snapshot: Any) -> None:
        """The three numbers `[day]`, the watchers and the verdict all read."""
        obs = getattr(snapshot, "obs", None)
        if obs is None:
            return
        if self.judge is not None:
            try:
                verdict = self.judge(obs)
                self.banked = int(getattr(verdict, "banked", 0) or 0)
                self.carried = int(getattr(verdict, "carried", 0) or 0)
                self.running_max = max(self.running_max, self.banked)
            except Exception:  # a judge that throws must not stop a day
                pass
        pack = _pack_gold(obs)
        if pack > self._pack_gold:
            # A crude but honest proxy: coin that arrived in the pack. It counts a
            # vendor sale as loot, which is why `NOTHING LANDS` reads "looted" as
            # "earned" — the watcher's question is whether earnings reach the box.
            self.looted_gold += pack - self._pack_gold
        self._pack_gold = pack

    def _run_board(self, snapshot: Any, tick: int) -> list:
        """The watcher board's one per-tick call, plus the two hooks a snapshot cannot
        supply: a step was ISSUED (an action, gone by the next observation) and
        `StuckReflex` broke a wedge."""
        sensed = getattr(self.loop, "sensed", None)
        pos = _pos(snapshot)
        walk_at = getattr(sensed, "last_walk_at", None)
        if walk_at is not None and walk_at != self._last_walk_at:
            self._last_walk_at = walk_at
            self.board.note_walk(tick, pos)
        holder = self.loop.reflex_holder
        if holder is not None and getattr(holder, "name", "") == "stuck":
            since = None
            holding = (getattr(snapshot, "reflexes", ()) or (None,))[0]
            if isinstance(holding, dict):
                since = holding.get("since_tick")
            if since != self._wedge_said_for:
                self._wedge_said_for = since
                self.board.note_wedge(tick, pos)

        alarms = self.board.observe(snapshot, tick, banked=self.banked,
                                    kills=_kills(self.loop), looted_gold=self.looted_gold)
        for alarm in alarms:
            self.loop.publish("watcher", {"alarm": alarm.line(),
                                          "name": getattr(alarm, "name", "watcher")})
        return alarms

    def _publish_world(self, snapshot: Any, obs: Any, tick: int) -> None:
        """§2.2's table, minus the two the loop already publishes itself."""
        player = getattr(obs, "player", None)
        if player is None:
            return

        # --- death / alive edges. The COUNT lives on DeathWatcher; this is the wake.
        dead = bool(getattr(player, "dead", False))
        if dead != self._was_dead:
            self._was_dead = dead
            self.loop.publish("death" if dead else "alive",
                              {"pos": _pos(snapshot), "hits": getattr(player, "hits", 0)})

        # --- damage, coalesced into one wake per 200ms window (§2.2)
        self._collect_damage(snapshot, obs, player)
        self._flush_damage()

        # --- the first crossing under 40%, re-armed on the way back up
        hits, hits_max = getattr(player, "hits", 0), getattr(player, "hits_max", 0) or 0
        frac = (hits / hits_max) if hits_max else 1.0
        if frac < HP_FLOOR and self._hp_floor_armed and not dead:
            self._hp_floor_armed = False
            self.loop.publish("hp_floor", {"hits": hits, "hits_max": hits_max,
                                           "hostiles": _hostile_count(obs)})
        elif frac >= HP_FLOOR:
            self._hp_floor_armed = True

        # --- a corpse of something we hit. A kill is a decision point (§2.2).
        for link in getattr(obs, "corpse_of", ()) or ():
            corpse = getattr(link, "corpse", 0)
            killed = getattr(link, "killed", 0)
            if corpse in self._corpses_seen or killed not in (
                    getattr(snapshot, "attacked", frozenset()) or frozenset()):
                continue
            self._corpses_seen.add(corpse)
            self.loop.publish("corpse", {"corpse": corpse, "killed": killed,
                                         "name": _name_of(snapshot, killed)})

        # --- whitelisted journal
        self._publish_journal(snapshot, player)

    def _collect_damage(self, snapshot: Any, obs: Any, player: Any) -> None:
        """Fold new 0x0B events aimed at US into the open window.

        Cursor is `(observes, seq)` and not `seq` alone: a bridge restart resets the
        bridge's own counter, and `observes` is ours and never does (§6's dedupe note).
        """
        me = getattr(player, "serial", None)
        total, hits = 0, 0
        for entry in getattr(snapshot, "damage", ()) or ():
            observes, seq, serial, amount = entry
            if (observes, seq) <= self._dmg_cursor or serial != me:
                continue
            self._dmg_cursor = (observes, seq)
            total += int(amount or 0)
            hits += 1
        if not hits:
            return
        bucket = self._damage_bucket
        if bucket is None:
            self._damage_bucket = {
                "amount": total, "hits": hits, "opened": time.monotonic(),
                "from": _attacker(snapshot, obs), "hits_left": getattr(player, "hits", 0),
                "hits_max": getattr(player, "hits_max", 0),
            }
            return
        bucket["amount"] += total
        bucket["hits"] += hits
        bucket["hits_left"] = getattr(player, "hits", 0)

    def _flush_damage(self) -> None:
        """Publish the open damage window once it is 200ms old."""
        bucket = self._damage_bucket
        if bucket is None:
            return
        if time.monotonic() - bucket["opened"] < DAMAGE_COALESCE_S:
            return
        self._damage_bucket = None
        bucket.pop("opened", None)
        self.loop.publish("damage", bucket)

    def _publish_journal(self, snapshot: Any, player: Any) -> None:
        """Lines worth a wake, at most `JOURNAL_WAKE_MAX` of them, once each."""
        name = str(getattr(player, "name", "") or "")
        fresh: list[str] = []
        for item in getattr(snapshot, "journal", ()) or ():
            if not (isinstance(item, tuple) and len(item) == 2):
                continue
            seq, entry = item
            if seq <= self._journal_seq:
                continue
            self._journal_seq = seq
            line = _journal_text(entry)
            if _journal_wanted(entry, line, name):
                fresh.append(line)
        if fresh:
            self.loop.publish("journal", {"lines": fresh[:JOURNAL_WAKE_MAX],
                                          "dropped": max(0, len(fresh) - JOURNAL_WAKE_MAX)})

    # --- waking the model (§2.2) ---------------------------------------------------

    def day_status(self) -> DayStatus:
        """What `[day]` renders. Built here because the clock and the score are here."""
        return DayStatus(
            tick=self.clock.elapsed(), day_ticks=self.clock.day_ticks,
            deaths=self.board.deaths, kills=_kills(self.loop),
            banked=self.banked, running_max=self.running_max,
        )

    def report(self) -> str:
        """The situation report, through the same `report_fn` the tools use (§2.2)."""
        return self.report_fn(self.loop.snapshot())

    def opening(self) -> str:
        """The day's first message: the goal, and one report to read it against.

        With a memory, §5.2's opening block goes ABOVE the goal: who you are, the
        sentence you were in the middle of, and the three things you wrote that this
        goal reminds you of. Above rather than below because the goal is what the day
        is judged on and the last thing before the report should be the thing the
        model is about to act on — and because a reader of the transcript needs "here
        is what came with you from yesterday" to end before "here is today".
        """
        block = self._memory_block("opening_block", self.goal)
        parts = [p for p in (block, self.goal, self.report()) if p]
        return "\n\n".join(parts)

    @property
    def idle_ticks(self) -> int:
        """§2.7's first lever: past $6 a quiet stretch costs half as many wakes."""
        return (self.idle_wake_ticks * 2 if self.spent_usd >= COST_SLOW_USD
                else self.idle_wake_ticks)

    def wants(self, kind: str) -> bool:
        """§2.7's second lever: past $8 only being hit, dying, or the end gets through."""
        if kind not in WAKE_KINDS:
            return False
        if self.spent_usd >= COST_NARROW_USD:
            return kind in NARROW_KINDS
        return True

    def await_wake(self) -> Event:
        """Block until something is worth a wake, and say which thing it was.

        Called from a worker thread (`anyio.to_thread`) so the SDK's event loop keeps
        running while a day is quiet. `day_over` is returned rather than raised because
        it IS a wake — §2.3 sends it and does not wait for an answer.
        """
        while True:
            if self._stopping.is_set():
                return self._wake("day_over", {"reason": "interrupted"})
            if self.spent_usd >= self.cost_cap_usd:
                self.stop_reason = "budget"
                return self._wake("day_over", {"reason": "budget",
                                               "spent_usd": round(self.spent_usd, 4)})
            if self.clock.over():
                self.stop_reason = self.stop_reason or "day_over"
                return self._wake("day_over", {"reason": "day_over",
                                               "ticks": self.clock.elapsed()})
            if self.clock.wall_over():
                self.stop_reason = "wall_clock"
                return self._wake("day_over", {"reason": "wall_clock",
                                               "wall_s": round(self.clock.wall_elapsed(), 1)})
            try:
                event = self.events.get(timeout=POLL_S)
            except queue.Empty:
                event = None
            if event is None:
                if self.clock.tick - self._last_wake_tick >= self.idle_ticks:
                    return self._wake("idle", {"ticks": self.clock.tick - self._last_wake_tick})
                continue
            if not self.wants(event.kind):
                continue
            if self.clock.tick - event.tick > STALE_WAKE_TICKS:
                # Not dropped silently: `events_stale` goes in `meta.json`, because a
                # day that threw away forty wake reasons is a day whose cadence needs
                # reading, not a day that was quiet.
                self.events_stale += 1
                continue
            return self._merge(event)

    def _merge(self, event: Event) -> Event:
        """Take everything already queued that would only repeat this wake.

        Two damage events that arrived while we were busy are one thing that happened
        to the character, and paying for two wakes to say so is the exact cost §2.2 is
        about. Anything of a different kind is left in the queue: it is a different
        fact and it will be the next wake.
        """
        if event.kind != "damage":
            self._last_wake_tick = self.clock.tick
            return event
        data = dict(event.data)
        while True:
            try:
                nxt = self.events.get_nowait()
            except queue.Empty:
                break
            if nxt.kind != "damage" or self.clock.tick - nxt.tick > STALE_WAKE_TICKS:
                # Not ours to swallow — a different KIND is a different fact, and one
                # that is too old is not a wake reason at all. Back on the queue: the
                # next `await_wake` returns the first and counts the second as stale.
                try:
                    self.events.put_nowait(nxt)
                except queue.Full:  # pragma: no cover - the queue just gave us room
                    pass
                break
            data["amount"] = data.get("amount", 0) + nxt.data.get("amount", 0)
            data["hits"] = data.get("hits", 0) + nxt.data.get("hits", 0)
            data["hits_left"] = nxt.data.get("hits_left", data.get("hits_left"))
        self._last_wake_tick = self.clock.tick
        return Event(kind="damage", tick=event.tick, data=data)

    def _wake(self, kind: str, data: dict) -> Event:
        self._last_wake_tick = self.clock.tick
        return Event(kind=kind, tick=self.clock.tick, data=data)

    # --- the message itself (§2.2, §3.3) -------------------------------------------

    def render_wake(self, event: Event, *, reinject_goal: bool = False) -> str:
        """`[woke] {what happened}` + the report — and the goal again after a compaction.

        §2.5: the SDK's auto-compaction can summarise the goal away, and the cheapest
        insurance is to say it again on the first wake after one is detected. It is the
        same sentence, not a restatement, so a transcript reader can see that nothing
        was added.
        """
        head = f"[woke] {_wake_line(event)}"
        parts = [head]
        if reinject_goal and self.goal:
            parts.append(f"(your goal, again: {self.goal})")
        # §5.2: under the line that says what happened, above the report. Under,
        # because what you wrote is about the event and the event has to be read
        # first; above the report, because the report is the world and `[you wrote]`
        # is not — §5.2's whole argument for keeping it OUT of the report is that the
        # model must never have to work out which of the two it is reading.
        block = self._memory_block("wake_block", event)
        if block:
            parts.append(block)
        parts.append(self.report())
        return "\n".join(parts)

    def _memory_block(self, method: str, argument: Any) -> str:
        """`opening_block(goal)` / `wake_block(event)` off `self.memory`, or `""`.

        Duck-typed and swallowing: this module names two methods and imports nothing
        from `memory/`, so P2-D adding reflection behind the same store changes
        nothing here, and a store that raises costs the day one block rather than the
        day itself (the same rule `_run_board` follows for a watcher that throws).
        """
        if self.memory is None:
            return ""
        fn = getattr(self.memory, method, None)
        if not callable(fn):
            return ""
        try:
            return str(fn(argument) or "")
        except Exception:  # noqa: BLE001 - a memory that throws must not end a day
            self.memory_errors += 1
            return ""

    # --- what a wake cost (§2.7, §5, §8.3) -----------------------------------------

    def note_wake(
        self,
        *,
        event: Event | None = None,
        cost_usd: float | None = None,
        context: dict | None = None,
        turns: int = 0,
        tool_calls: int = 0,
        result_subtype: str | None = None,
        wall_s: float = 0.0,
        extra: dict | None = None,
    ) -> dict:
        """Record one wake and answer the two questions the backend has to ask.

        Returns `{"stop": str|None, "reinject_goal": bool}` — whether the day is over
        on money, and whether the next wake should carry the goal again. The controller
        answers both because both are readings of numbers it already holds; the backend
        would need a second copy of §2.7's ladder to work them out.
        """
        self.wakes += 1
        self._fold_cost(cost_usd)
        compacted = self._fold_context(context)

        alarm = self.board.note_wake(self.clock.tick, spent_usd=self.spent_usd,
                                     context_frac=self.context_pct / 100.0,
                                     ticks_left=self.clock.remaining())
        if alarm is not None:
            self.loop.publish("watcher", {"alarm": alarm.line(), "name": alarm.name})

        row = {
            "wake_idx": self.wakes - 1,
            "tick": self.clock.elapsed(),
            "wall_s": round(wall_s, 3),
            # The opening is a wake with no event: the model was not woken by
            # anything, the day started. Naming it keeps `day.jsonl` readable as a
            # sequence rather than starting with a null.
            "event": "opening" if event is None else event.kind,
            "event_data": None if event is None else event.data,
            "turns": turns,
            "tool_calls": tool_calls,
            "result_subtype": result_subtype,
            "cost_usd_reported": cost_usd,
            "spent_usd": round(self.spent_usd, 6),
            "context_tokens": self.context_tokens,
            "context_pct": self.context_pct,
            "compacted": compacted,
            "banked": self.banked,
            "running_max_banked": self.running_max,
            "carried": self.carried,
            "deaths": self.board.deaths,
            "kills": _kills(self.loop),
            "looted_gold": self.looted_gold,
            "idle_wake_ticks": self.idle_ticks,
            "alarms": [a.line() for a in self.board.alarms(self.clock.tick)],
            "reflex_holding": _holder_name(self.loop),
            "events_dropped": int(getattr(self.loop, "events_dropped", 0) or 0),
            **(extra or {}),
        }
        if self.log is not None:
            self.log.day(row)
        if self.spent_usd >= self.cost_cap_usd:
            self.stop_reason = "budget"
        return {"stop": self.stop_reason if self.spent_usd >= self.cost_cap_usd else None,
                "reinject_goal": compacted, "row": row}

    def note_cost(self, cost_usd: float | None) -> None:
        """Fold in a cost reading that arrived outside a wake (§2.3).

        The last response of a day is the one nobody waits for, and whatever it cost is
        reported after the final `note_wake`. Run d-m2 closed with `spent_usd 0.1646`
        against the SDK's own `total_cost_usd 0.2284` for exactly that reason — a third
        of the day's bill sitting outside the number the budget ladder reads.
        """
        self._fold_cost(cost_usd)

    def _fold_cost(self, cost_usd: float | None) -> None:
        """Accumulate a counter that may be cumulative OR per-response, and may reset.

        §2.6 leaves it undecided whether `ResultMessage.total_cost_usd` is the session
        total or this response's, and P1-E's own measurement is what settles it — so
        the accumulator has to be correct either way rather than assume one. A value at
        or above the last one contributes its increment (cumulative); a value below it
        contributes itself (per-response, or a reset). Both readings give the same
        answer on the same tape, which is what makes the number in `meta.json` worth
        quoting.
        """
        if cost_usd is None:
            return
        value = float(cost_usd)
        if value >= self._cost_last:
            self.spent_usd += value - self._cost_last
        else:
            self.spent_usd += value
        self._cost_last = value

    def _fold_context(self, context: dict | None) -> bool:
        """Read `get_context_usage()`; a sharp fall in percentage is a compaction.

        §2.5's detection method, and the reason it is a heuristic rather than a signal:
        the SDK reports what the window holds and never says it summarised. A drop of a
        fifth of the window is not something a conversation does by growing.
        """
        if not context:
            return False
        tokens = int(context.get("totalTokens") or 0)
        pct = float(context.get("percentage") or 0.0)
        compacted = bool(self.context_pct and pct < self.context_pct - 20.0)
        self.context_tokens = tokens
        self.context_pct = pct
        self.max_context_tokens = max(self.max_context_tokens, tokens)
        self.max_context_pct = max(self.max_context_pct, pct)
        if compacted:
            self.compactions += 1
        return compacted

    # --- the record ----------------------------------------------------------------

    def meta(self) -> dict:
        """The day's own block of `meta.json` (§8.3)."""
        holding, states, history = self.loop.reflex_state()
        reflexes = {name: dict(state) for name, state in (states or {}).items()}
        # `BodyLoop.reflex_totals` and not the history ring: the ring is capped at
        # three because that is what `[reflexes] recent:` shows the model (§6), and
        # §8.3 wants the whole day's counts. Reading the model's window as if it were
        # the record is how a day with nine bandage cycles gets written down as three.
        totals = dict(self.loop.reflex_totals)
        fired = {name: t["fired"] for name, t in totals.items()}
        held = {name: t["ticks"] for name, t in totals.items()}
        return {
            "day_ticks": self.clock.day_ticks,
            "ticks": self.clock.elapsed(),
            "wall_s": round(self.clock.wall_elapsed(), 2),
            "wakes": self.wakes,
            "banked": self.banked,
            "banked_running_max": self.running_max,
            "carried": self.carried,
            "looted_gold": self.looted_gold,
            "deaths": self.board.deaths,
            "kills": _kills(self.loop),
            "spent_usd": round(self.spent_usd, 6),
            "cost_thresholds": [COST_SLOW_USD, COST_NARROW_USD, self.cost_cap_usd],
            "context_tokens_max": self.max_context_tokens,
            "context_pct_max": self.max_context_pct,
            "compactions": self.compactions,
            "idle_wake_ticks": self.idle_wake_ticks,
            "events_dropped": int(getattr(self.loop, "events_dropped", 0) or 0),
            "events_stale": self.events_stale,
            "observer_errors": int(getattr(self.loop, "observer_errors", 0) or 0),
            "reflex_fired": fired,
            "reflex_held_ticks": held,
            "reflex_state": reflexes,
            "reflex_holding_at_end": holding,
            "reflex_recent": [
                {"name": e.name, "reason": e.reason, "note": e.note,
                 "took_at": e.took_at, "released_at": e.released_at}
                for e in (history or ())
            ],
            "watcher_alarms": [
                {"tick": a.tick, "name": a.name, "line": a.line()}
                for a in self.board.all_alarms()
            ],
        }


# --- sentences ------------------------------------------------------------------------


def _wake_line(event: Event) -> str:
    """One line saying what happened, in the shapes §2.2 and §3.3 give as examples."""
    data = event.data or {}
    kind = event.kind
    if kind == "damage":
        who = data.get("from")
        source = f" from {who}" if who else ""
        hp = ""
        if data.get("hits_max"):
            hp = f" · your hp {data.get('hits_left')}/{data.get('hits_max')}"
        blows = data.get("hits", 1)
        many = f" in {blows} blows" if blows and blows > 1 else ""
        return f"damage: {data.get('amount', 0)}{source}{many}{hp}"
    if kind == "hp_floor":
        hostiles = data.get("hostiles", 0)
        near = f", {hostiles} hostile within 6" if hostiles else ""
        return f"hp floor: {data.get('hits')}/{data.get('hits_max')}{near}"
    if kind == "death":
        return f"you died at {_xy(data.get('pos'))}"
    if kind == "alive":
        return f"you are alive again at {_xy(data.get('pos'))}"
    if kind == "reflex_taken":
        return f"reflex took the body: {data.get('reflex')} — {data.get('reason')}"
    if kind == "reflex_released":
        return (f"reflex released: {data.get('reflex')} — {data.get('note')}"
                f" (held {data.get('held_ticks')} ticks)")
    if kind == "journal":
        lines = data.get("lines") or []
        more = data.get("dropped") or 0
        tail = f" (+{more} more)" if more else ""
        return "journal: " + " / ".join(str(x) for x in lines) + tail
    if kind == "corpse":
        name = data.get("name")
        of = f" ({name})" if name else ""
        return (f"corpse 0x{int(data.get('corpse', 0)):08X} — you killed "
                f"0x{int(data.get('killed', 0)):08X}{of}")
    if kind == "watcher":
        return f"alarm: {data.get('alarm')}"
    if kind == "idle":
        return f"nothing happened for {data.get('ticks', 0)} ticks"
    if kind == "day_over":
        reason = data.get("reason", "day_over")
        if reason == "day_over":
            return ("the day is over. Nothing you do now is counted — this message is "
                    "here so the record says you were told.")
        return f"the day is being ended early: {reason}"
    return kind


def _journal_text(entry: Any) -> str:
    """What the report shows for a line: the resolved text, or the raw one."""
    display = str(getattr(entry, "display", "") or "")
    text = display or str(getattr(entry, "text", "") or "")
    name = str(getattr(entry, "name", "") or "")
    return f"{name}: {text}" if name and not display else text


def _journal_wanted(entry: Any, line: str, player_name: str) -> bool:
    """§2.2's whitelist. Everything else is in the report; this is about WAKING."""
    if getattr(entry, "cliloc", 0) in JOURNAL_CLILOCS:
        return True
    if player_name and player_name in line:
        return True
    return any(phrase in line for phrase in JOURNAL_PHRASES)


def _attacker(snapshot: Any, obs: Any) -> str | None:
    """Who most likely swung: the mobile we are locked on, else the nearest hostile.

    A guess, and labelled as one by being a name in a sentence rather than a field:
    the 0x0B packet says who was hurt and nothing about who did it (§6's dedupe note),
    and the model can read `[threats]` for the full picture.
    """
    from ..body.reflexes import hostiles_within

    candidates = hostiles_within(obs, 2) or hostiles_within(obs, 6)
    combatant = getattr(obs, "combatant", None)
    chosen = None
    if combatant:
        chosen = next((m for m in candidates if m.serial == combatant), None)
    if chosen is None and candidates:
        chosen = candidates[0]
    if chosen is None:
        return None
    name = _name_of(snapshot, chosen.serial) or getattr(chosen, "name", "") or ""
    return f"0x{chosen.serial:08X}" + (f" ({name})" if name else "")


def _name_of(snapshot: Any, serial: int) -> str:
    names = getattr(snapshot, "names", None) or {}
    return str(names.get(serial, "") or "")


def _hostile_count(obs: Any) -> int:
    from ..body.reflexes import hostiles_within

    return len(hostiles_within(obs, 6))


def _kills(loop: Any) -> int:
    return int(getattr(getattr(loop, "sensed", None), "kills", 0) or 0)


def _holder_name(loop: Any) -> str | None:
    holder = loop.reflex_holder
    return None if holder is None else getattr(holder, "name", "reflex")


def _pack_gold(obs: Any) -> int:
    if obs is None:
        return 0
    try:
        return int(obsview.pack_amount(obs, GOLD_GRAPHIC))
    except Exception:  # pragma: no cover - defensive
        return 0


def _pos(snapshot: Any) -> tuple[int, int] | None:
    player = getattr(getattr(snapshot, "obs", None), "player", None)
    pos = getattr(player, "pos", None)
    if pos is None:
        return None
    return (int(pos.x), int(pos.y))


def _xy(pos: Any) -> str:
    if not pos:
        return "somewhere"
    return f"({pos[0]},{pos[1]})"


# --- the entry point ------------------------------------------------------------------


@dataclass
class DayRun:
    """Everything one day produced. `episode.EpisodeRun`'s shape, plus the day's own."""

    result: Any
    verdict: Any
    baseline: Any
    running_max: int
    log: Any
    meta: dict
    day: dict


def run(
    scenario: Any,
    backend: Any,
    *,
    log: Any = None,
    runs_root: str = "runs",
    tools: Any = None,
    tag: str | None = None,
    extra_meta: dict | None = None,
    on_tool_call: Any = None,
    reflexes: Any = None,
    idle_wake_ticks: int = IDLE_WAKE_TICKS,
    controller_cls: Any = None,
    attach: Any = None,
    confirm: Any = None,
) -> DayRun:
    """Stage a world, live a day in it, and write down what it cost (§2, §8.3).

    `controller/episode.py`'s order of operations, unchanged where it applies: the
    baseline is asserted before the model is called at all, the verdict is taken on
    every exit path after the stream has drained, and the running maximum is recorded
    next to the final number. Three things are new, and each is a day rather than an
    episode:

    - **the loop is built with reflexes.** An episode's `BodyLoop` had an empty list;
      a day's body acts for itself, and `default_reflexes()` is what §3 put in it.
    - **the controller is hooked before the model starts.** `DayController.start()`
      takes the clock's zero and installs the per-tick observer, so that tick 0 of the
      day is the tick the opening report was rendered from.
    - **the day is given `DAY_GRACE_TICKS` to finish what it is doing** (C17). Judging
      in the middle of a resurrection would count a death the body was three seconds
      from undoing.

    `controller_cls` is for a caller that wants to watch: `scripts/run_day.py` prints a
    line per wake, and a wake is what the controller RETURNS rather than something it
    emits, so the only place to see one is inside. A second reader reconstructing wakes
    from `day.jsonl` could disagree with the file it was reading.

    Two seams exist for B1 and are inert for a mock day:

    - **`reflexes` may be a callable.** `RecoverDeathReflex` needs the healer's tile and
      nobody knows it until staging has run (§3.2), so the list has to be built after
      `make_body` rather than at the call site.
    - **`attach(loop, controller)`** runs once the day's clock has started and returns
      something with `close() -> dict`. It is how §8.2's prey watcher gets the running
      loop without a second `observe()` (C11), and its dict is merged into `meta.json`.
      It is closed on every exit path, before the loop is stopped, so a GM session never
      outlives the day that opened it.
    - **`confirm(verdict) -> dict`** is §8.4's second, independent reading, and it runs
      after the grace window and the verdict but **before** anything is closed. §8.4 asks
      for it after the body is closed; measured 2026-08-25, that is not implementable on
      this shard — a logged-out ServUO character leaves the world, and `[Get TotalGold`
      targeted at its serial answers nothing at all. So it runs one moment earlier, with
      the body still logged in and every tool already refused by `ToolRunner.close()`,
      which buys the same guarantee for the same reason: nothing but the world can move
      the gold between the two readings.
    """
    from ..body.loop import BodyLoop as _BodyLoop
    from ..body.reflexes import default_reflexes
    from ..body.sensed import SensedBody
    from ..judge import Verdict
    from ..llm.backend import EpisodeResult
    from ..tools.runner import ToolRunner
    from ..tools.v1 import TOOLS_V1
    # Deliberately the EPISODE's helpers, including the two underscored ones. A day
    # and an episode have to produce the same `meta.json` for everything they share —
    # the same `tools_sha` over the same bytes, the same staging-failure path, the same
    # vendored SHA — and a second copy of `tools_json` here would be the one that
    # eventually disagreed. `episode.py` is where they live because it had them first.
    from .episode import (  # noqa: PLC2701 - see above
        STOP_TIMEOUT_S,
        WatchingLogger,
        _make_body,
        _sha256,
        anima2_sha,
        tools_json,
    )

    tools = TOOLS_V1 if tools is None else tools
    log = log or WatchingLogger.create(runs_root, scenario.name)
    started = time.time()
    day_ticks = scenario.day_ticks or DAY_TICKS
    meta: dict[str, Any] = {
        "scenario": scenario.name,
        "goal": scenario.goal,
        "tag": tag,
        "min_gold": scenario.min_gold,
        "expected_gold": scenario.expected_gold,
        "max_turns": scenario.max_turns,
        "wall_s": scenario.wall_s,
        "tick_s": scenario.tick_s,
        "day_ticks": day_ticks,
        # Cadence is the cost lever (§2.2), so the number this run used is a fact
        # about the run and not a constant a reader should have to go and look up.
        "idle_wake_ticks": idle_wake_ticks,
        "anima2_sha": anima2_sha(),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
        **(scenario.meta or {}),
        **(extra_meta or {}),
    }

    try:
        body, staged = _make_body(scenario)
    except Exception as exc:
        meta["staging_error"] = f"{type(exc).__name__}: {exc}"
        log.meta({**meta, "stop": "fixture_failed",
                  "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "wall_elapsed_s": round(time.time() - started, 2)})
        failed = Verdict(passed=False, banked=0, carried=0, box=None,
                         reason=meta["staging_error"])
        return DayRun(result=EpisodeResult(turns=0, tool_calls=0, stop="fixture_failed"),
                      verdict=failed, baseline=failed, running_max=0, log=log,
                      meta=log.read_meta(), day={})
    meta.update(staged)

    sensed = SensedBody(body, tick_s=scenario.tick_s)
    if reflexes is None:
        built = default_reflexes()
    else:
        built = list(reflexes() if callable(reflexes) else reflexes)
    loop = _BodyLoop(sensed, tick_s=scenario.tick_s, reflexes=built)
    controller = (controller_cls or DayController)(
        loop, goal=scenario.goal, judge=scenario.verdict, log=log,
        day_ticks=day_ticks, wall_s=scenario.wall_s,
        idle_wake_ticks=idle_wake_ticks)

    if on_tool_call is not None and isinstance(log, WatchingLogger):
        log.on_tool_call = lambda row, turn: on_tool_call(
            row, turn, scenario.verdict(loop.snapshot().obs), controller)

    try:
        loop.start()
        loop.wait_ready(STOP_TIMEOUT_S)
        snapshot = loop.snapshot()
        baseline = scenario.baseline(snapshot.obs)
        if not baseline.passed:
            controller.close()
            return _finish_day(loop, controller, log, meta, started, body=body,
                               result=EpisodeResult(turns=0, tool_calls=0,
                                                    stop="fixture_failed"),
                               verdict=scenario.verdict(snapshot.obs), baseline=baseline)

        system = scenario.system_prompt(snapshot.player_serial)
        schemas = tools_json(tools)
        log.write_text("system_prompt.txt", system)
        log.write_text("tools.json", schemas)
        meta.update({
            "system_prompt_sha": _sha256(system),
            "tools_sha": _sha256(schemas),
            "tool_count": len(tools),
            "tool_names": [s.name for s in tools],
            "reflexes": [r.name for r in loop.reflexes],
        })

        runner = ToolRunner(loop, tools, log, scenario.verdict, controller.report_fn)
        runner.set_exposed([s.name for s in tools])
        controller.start()
        attached = None if attach is None else attach(loop, controller)
        try:
            result = backend.run_day(system=system, goal=scenario.goal, tools=tools,
                                     runner=runner, day=controller,
                                     max_turns=scenario.max_turns, log=log)
            waited = controller.wait_out_reflex()
            meta["grace_ticks_waited"] = waited
            verdict = scenario.verdict(loop.snapshot().obs)
            if confirm is not None:
                # Still inside the `try`: the second reading needs the body logged in and
                # the day's own GM session, and both are closed by the `finally` below.
                # A second opinion is never allowed to cost the day it was asked about.
                try:
                    meta["judge2"] = confirm(verdict)
                except Exception as exc:  # noqa: BLE001
                    meta["judge2"] = {"read": False,
                                      "reason": f"{type(exc).__name__}: {exc}"}
        finally:
            if attached is not None:
                meta.update(attached.close())
        if loop.dead and result.stop in ("done", "day_over"):
            result.stop = "body_error"
        return _finish_day(loop, controller, log, meta, started, body=body,
                           result=result, verdict=verdict, baseline=baseline)
    finally:
        controller.close()
        loop.stop(STOP_TIMEOUT_S)
        log.close()


def _finish_day(loop, controller, log, meta, started, *, result, verdict, baseline, body):
    """`meta.json` for a day: the episode's block, plus §8.3's."""
    rows = log.read_jsonl("tool_calls.jsonl")
    banked = [r.get("judge_value_after") for r in rows]
    running_max = max([v for v in banked if isinstance(v, int)]
                      + [verdict.banked, controller.running_max])
    per_tool: dict[str, dict] = {}
    for row in rows:
        name = row.get("tool_name") or "?"
        entry = per_tool.setdefault(name, {"calls": 0, "duration_ms": 0})
        entry["calls"] += 1
        entry["duration_ms"] += int(row.get("duration_ms") or 0)

    day_meta = controller.meta()
    day_meta["banked_running_max"] = running_max
    meta.update({
        "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_elapsed_s": round(time.time() - started, 2),
        "stop": result.stop,
        "turns": result.turns,
        "wakes": result.wakes,
        "tool_calls": result.tool_calls,
        "logged_tool_calls": len(rows),
        "per_tool": per_tool,
        "usage": result.usage,
        "backend": result.backend,
        "rate_limit_events": (result.backend or {}).get("rate_limit_events", []),
        "baseline": {"passed": baseline.passed, "carried": baseline.carried,
                     "banked": baseline.banked, "reason": baseline.reason},
        "verdict": {
            "passed": verdict.passed,
            "banked": verdict.banked,
            "carried": verdict.carried,
            "box": f"0x{verdict.box:08X}" if verdict.box is not None else None,
            "reason": verdict.reason,
            "running_max_banked": running_max,
            # §8.4's Phase 1 pass condition, computed here rather than by a reader:
            # `deaths` comes from the observation stream (DeathWatcher), never from
            # the model's account of itself or from a reflex's counter.
            "deaths": controller.board.deaths,
            "b1_passed": bool(controller.board.deaths == 0 and verdict.banked > 0),
        },
        "day": day_meta,
        "bridge_restarts": int(getattr(body, "restart_count", 0) or 0),
        "loop_dead": bool(loop.dead),
        "loop_error": loop.last_error,
    })
    log.meta(meta)
    return DayRun(result=result, verdict=verdict, baseline=baseline,
                  running_max=running_max, log=log, meta=log.read_meta(), day=day_meta)

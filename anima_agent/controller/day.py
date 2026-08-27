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

import json
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..anima2 import obsview
from ..anima2.constants import (
    BANDAGE_RESOLVED_CLILOCS,
    CURE_FAILED_CLILOCS,
    GOLD_GRAPHIC,
    RESURRECTION_TITLE_CLILOC,
)
from ..body.loop import BodyLoop, Event
from ..skills.steps import SKILL_STEPS_FILE
from ..obs.report import DayStatus
from ..tools.v0 import make_report_fn
from ..watchers import WatcherBoard
from . import resume as resume_mod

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

#: PHASE2-IMPL §3.3's snapshot cadence, re-exported so a reader of this file does not
#: have to go and find `resume.py` to learn how much a crash costs in accounting.
DAY_SNAPSHOT_TICKS = resume_mod.DAY_SNAPSHOT_TICKS

#: §6.4. What a wake after a compaction carries again, in the order it carries it, and
#: the exact strings `day.jsonl.reinjected` records. `lessons:3` rather than `lessons`
#: because §6.4 raises k from 2 to 3 for that one wake — a compaction is the moment the
#: model has lost the most, and the number is part of what was done about it.
REINJECTED = ("goal", "identity", "lessons:3")

#: §6.4's k, and the reason it is not §5.2's 2.
REINJECT_LESSONS_K = 3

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
    #: PHASE2-IMPL §3.3: how many ticks of this day a PREVIOUS process already lived.
    #: The restart adds them rather than shortening `day_ticks`, so the day stays the
    #: same length however many processes it takes — a restart that lengthened the day
    #: would delete the comparison with anima2's 1200 that §2.1 rests on, and a restart
    #: that shortened `day_ticks` would make `[day] tick 40/140` a lie to the model.
    offset: int = 0

    def start(self) -> "DayClock":
        self.t0 = int(getattr(self.loop, "ticks", 0))
        self.started_at = time.monotonic()
        return self

    @property
    def tick(self) -> int:
        return int(getattr(self.loop, "ticks", 0))

    def elapsed(self) -> int:
        return max(0, self.tick - self.t0) + self.offset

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
        deeds: Any = None,
        reflect: Any = None,
        resume: Any = None,
        resume_path: Any = None,
        snapshot_ticks: int = DAY_SNAPSHOT_TICKS,
        seg: int = 0,
        memory_in_report: bool = False,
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
        #: PHASE3-IMPL §1.3. A `memory.deeds.DeedsLog`, or `None`. The controller uses
        #: it in exactly ONE place — it hands it to `resume.restart_message`, which
        #: hands it to the log's own `restart_line()`. Nothing here knows what a deed
        #: is, what kinds there are or how long the line may be; that is the same line
        #: `self.memory` is on and for the same reason (§5.2's budgets live in the
        #: store). The tools write to it through `memory.deeds.set_active`, not through
        #: here, because a tool that had to reach the controller to file a deed would
        #: be a tool that cannot file one from inside a skill (§2.5).
        self.deeds = deeds
        #: PHASE2-IMPL §2, and the wiring P2-D specified but left to F: a
        #: `cognition.reflect.Reflector`, or `None` for a day that does not think about
        #: itself. Three call sites and no more — `note_wake` offers it every wake,
        #: `note_call` gets every tool-call row, and `_finish_day` waits for the last
        #: round. Duck-typed and swallowing for the same reason `self.memory` is: a
        #: reflector that raises must cost the day a reflection, never the day.
        self.reflect = reflect
        #: §R8. What L3 spent, folded into the day's own ladder rather than kept beside
        #: it — a cap that does not count reflection is a cap that lies.
        self.side_cost_usd = 0.0
        self.judge = judge
        self.log = log
        self.board = board if board is not None else WatcherBoard()
        self.clock = DayClock(loop, day_ticks=day_ticks, wall_s=wall_s)
        self.idle_wake_ticks = idle_wake_ticks
        self.cost_cap_usd = cost_cap_usd
        self.grace_ticks = grace_ticks
        #: PHASE2-IMPL §3.3. Where `resume.json` goes, how often, and which segment of
        #: the day this process is. `None` is a day that cannot be restarted, which is
        #: every Phase 1 run and every unit test that does not ask for one — the whole
        #: block below is inert then, and the day is byte for byte what it was.
        self.resume_path = None if resume_path is None else str(resume_path)
        self.snapshot_ticks = int(snapshot_ticks)
        self.seg = int(seg)
        #: The `ResumeState` this process was STARTED from, or `None`. Kept because the
        #: `[restart]` message, `restart_check` and `meta.json.b4` all read it, and a
        #: second copy read off disk could disagree with the one we restored from.
        self.resumed = resume
        #: Set by `run()` once they exist. `tool_call_idx` lives on the runner and the
        #: staged pocket lives on the scene; a snapshot needs both and owns neither.
        self.runner: Any = None
        self.scene: Any = None
        #: What the backend last reported (`note_wake(turns=…)`), so a snapshot can
        #: seed the next process's turn counter without the backend knowing about
        #: `resume.json` at all (C15).
        self.turn_count = 0
        self.snapshots = 0
        self.snapshot_errors = 0
        self._last_snapshot_tick = -10**9
        self._session_id: str | None = None
        self._transcript_path: str | None = None

        #: Our own subscription. `wait_for_event` opens its own; nobody shares (C24).
        self.events: queue.Queue = loop.subscribe()
        #: PHASE3-IMPL §1.2 (R-B), and the day's half of a switch whose other half is
        #: `make_report_fn`'s. Off by default and turned on only by `--memory-in-report`:
        #: an experiment change whose pre-registration is a commit of its own, and a
        #: default of `True` would mean the change ran before the prediction was written.
        #: The store is handed over here rather than read from `self.memory` inside the
        #: report function because the report function is built once and the two must not
        #: be able to disagree about which store they mean.
        self.memory_in_report = bool(memory_in_report)
        self.report_fn = make_report_fn(loop, watchers=self.board,
                                        day_fn=self.day_status,
                                        memory=memory,
                                        memory_in_report=self.memory_in_report)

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
        #: How many times `self.reflect` raised. Counted for the same reason
        #: `memory_errors` is: §2.5 asks whether reflection RAN, and a swallowed
        #: exception that left no number would answer that question with silence.
        self.reflect_errors = 0
        #: How many journal lines were lost. Kept apart from `memory_errors`
        #: because that number answers §2.5's question — did what the model
        #: wrote REACH the prompt — and a journal line is an input to L3, not to
        #: the model. One counter for two questions would answer neither.
        self.journal_errors = 0
        #: §6.3. The `PreCompact` hook's count, and the heuristic's, kept APART. The
        #: hook is the fact; `compactions` is what the day reports; and a day where the
        #: two disagree is a finding rather than a tie to break silently — D4 is what
        #: reading one signal and calling it the answer costs.
        self.hook_compactions = 0
        self.hook_compact_events: list[dict] = []
        self.compaction_disagreement = 0
        self._hook_compactions_seen = 0
        #: §6.4. How many wakes have carried a reinjection, and what the message that
        #: started the CURRENT wake carried — the second is popped into `day.jsonl` at
        #: `note_wake`, so the row says what the model was actually handed rather than
        #: what the harness intended to hand it next.
        self.reinjections = 0
        self._carried_reinjection: list[str] = []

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

        # Last, because it writes over the fields above and reads the board and the
        # loop, and because a half-built controller restored into is worse than one
        # that never restored at all (§3.3).
        if resume is not None:
            resume_mod.restore_counters(self, resume)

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
        # One last snapshot BEFORE unhooking. A day that ended normally leaves a
        # `resume.json` whose `ticks_done` equals the whole day, which is how a reader
        # (and `scripts/run_b4.py`'s kill thread) can tell "restartable" from "over".
        self.write_snapshot("close")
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
        self._maybe_snapshot()

    # --- the snapshot (§3.3) -------------------------------------------------------

    def _maybe_snapshot(self) -> None:
        """Every `DAY_SNAPSHOT_TICKS`, from the per-tick observer.

        §3.3's arithmetic: `resume.json` is written at every wake, and B1 measured days
        with TWO wakes in them — so wakes alone would put 750 ticks of accounting at
        risk of one `SIGKILL`. Twenty-five ticks is ten seconds of shard time and about
        a kilobyte, and what it buys is that the gap between the last snapshot and the
        kill costs us **accounting only** — the world's own state is re-read from the
        world (§8.2's `world` row asserts exactly that).
        """
        if self.resume_path is None:
            return
        tick = self.clock.tick
        if tick - self._last_snapshot_tick < self.snapshot_ticks:
            return
        self._last_snapshot_tick = tick
        self.write_snapshot("tick")

    def write_snapshot(self, reason: str = "tick") -> Any:
        """Take one and put it on disk. Returns the `ResumeState`, or `None`.

        Swallowing, and counted rather than raised: this runs on the loop thread, and
        a disk that is full must cost the day its restartability rather than its life.
        `snapshot_errors` in `meta.json` is how a run that could not have been
        restarted says so afterwards.
        """
        if self.resume_path is None:
            return None
        try:
            state = resume_mod.snapshot(
                self, reason=reason, seg=self.seg, scene=self.scene,
                runner=self.runner, session_id=self._session_id,
                transcript_path=self._transcript_path)
            resume_mod.write_resume(Path(self.resume_path).parent, state)
            self.snapshots += 1
            return state
        except Exception:  # noqa: BLE001 - a snapshot must never end a day
            self.snapshot_errors += 1
            return None

    def note_session(self, session_id: str | None,
                     transcript_path: str | None = None) -> None:
        """The backend telling us which session this segment is (§3.2's control arm).

        The files arm never reads it back; it is written to `resume.json` so that the
        `resume` arm has something to resume FROM, and so that `meta.json.segments`
        can name the transcript each segment left behind.
        """
        if session_id:
            self._session_id = session_id
        if transcript_path:
            self._transcript_path = transcript_path

    # --- §6.3: the compaction signal, as opposed to the compaction guess ------------

    def note_compaction(self, trigger: str = "auto", **extra: Any) -> None:
        """The `PreCompact` hook fired. Called from the SDK's hook thread.

        §6.3's first gain: `compacted` in `day.jsonl` stops being an inference. The
        heuristic in `_fold_context` is NOT deleted — the two are compared at the next
        wake and a disagreement is recorded, because two signals that disagree is
        itself a finding and the alternative is to pick a winner in silence, which is
        what D4 was.
        """
        self.hook_compactions += 1
        self.hook_compact_events.append(
            {"tick": self.clock.elapsed(), "trigger": trigger, **extra})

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
        # §3.2's files arm, in the order that section lists it: identity + the sentence
        # you were in the middle of + top-k (all three are `opening_block`), then the
        # `[restart]` summary, then the report. The restart block sits BELOW today's
        # goal and directly above the report because it is the most immediate thing
        # true about the world — and because a reader of the transcript should see
        # "here is the day" end before "here is what just happened to you" begins.
        restart = ("" if self.resumed is None
                   else resume_mod.restart_message(self.resumed, deeds=self.deeds))
        parts = [p for p in (block, self.goal, restart, self.report()) if p]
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
        if reinject_goal:
            # §6.4's other two. A compaction is the moment the model has lost the most,
            # so identity goes back in whole and top-k rises from 2 to 3 — and what was
            # put back is written to `day.jsonl` rather than inferred from `compacted`,
            # which is all Phase 1 could do.
            parts.extend(self._reinjection_blocks())
            self._carried_reinjection = list(REINJECTED)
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

    def _reinjection_blocks(self) -> list[str]:
        """§6.4's identity and top-3, or nothing at all when there is no memory.

        Duck-typed and swallowing for the same reason `_memory_block` is: §11's task
        contract gives P2-C `current_goal()` and nothing else, so this module names
        methods it does not import and a store that has not got them costs the wake a
        block rather than the day. `--memory none` therefore reinjects the goal alone,
        which is Phase 1's behaviour unchanged.
        """
        if self.memory is None:
            return []
        blocks: list[str] = []
        identity = self._memory_call("identity")
        if identity:
            blocks.append(identity)
        # `event=None` reads as §5.2's "opening" query — the goal — which is what a
        # post-compaction wake wants: the three things this DAY is about, not the three
        # things the event that happened to wake us is about. It also resets the
        # store's own "already shown" cursor, so the same set is allowed through again;
        # that is the point of §6.4 and not a leak of §5.2's dedupe.
        lessons = self._memory_call("topk_for", None, k=REINJECT_LESSONS_K,
                                    goal=self.goal)
        if lessons:
            from ..obs.report import render_you_wrote
            blocks.append(render_you_wrote(list(lessons)))
        self.reinjections += 1
        return blocks

    def _memory_call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        """One duck-typed call on the store, counted rather than raised."""
        fn = getattr(self.memory, method, None)
        if not callable(fn):
            return None
        try:
            return fn(*args, **kwargs)
        except Exception:  # noqa: BLE001 - a memory that throws must not end a day
            self.memory_errors += 1
            return None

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
        self.turn_count = max(self.turn_count, int(turns or 0))
        self._fold_cost(cost_usd)
        guessed = self._fold_context(context)
        compacted, hooked, disagreed = self._settle_compaction(guessed)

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
            # §6.3: the two signals side by side, never one silently winning. `hook`
            # is the fact (`PreCompact` fired); `guessed` is §2.5's 20pp fall.
            "compacted_hook": hooked,
            "compacted_guessed": guessed,
            "compaction_disagreement": disagreed,
            # §6.4: what the message that STARTED this wake carried — popped from
            # `render_wake`, so the row records what the model was handed and not what
            # the harness meant to hand it next. Phase 1 could only infer that
            # `reinject_goal` had fired at all, by looking at `compacted`.
            "reinjected": self._carried_reinjection,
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
        self._journal(_journal_wake_line(row))
        # §2.2's triggers get their look AFTER the row is on disk and BEFORE the return
        # value the backend acts on: a reflection reads the journal this wake just
        # appended to, and it must not be able to delay the answer to "is the day over".
        self.maybe_reflect(row["event"])
        if self.spent_usd >= self.cost_cap_usd:
            self.stop_reason = "budget"
        self._carried_reinjection = []
        # §3.3: every wake, and the one snapshot that can honestly say the money is
        # accounted for — the response that was just billed is the one `_fold_cost`
        # has already folded in.
        self.write_snapshot("wake")
        return {"stop": self.stop_reason if self.spent_usd >= self.cost_cap_usd else None,
                # What the NEXT message must carry. The row above says what THIS one
                # did; keeping the two apart is the difference between a record and an
                # intention.
                "reinject_goal": compacted,
                "reinject": list(REINJECTED) if compacted else [], "row": row}

    def _settle_compaction(self, guessed: bool) -> tuple[bool, bool, bool]:
        """§6.3. The hook is the fact; the heuristic is kept and compared to it.

        Returns `(compacted, hooked, disagreed)`. `compacted` is true if EITHER said so: the
        hook can fire between two wakes that the heuristic never sees (a summary that
        did not move the percentage twenty points), and the heuristic can fire on a
        session the hook is not attached to (`test_day_loop.py`'s scripted backend, and
        every Phase 1 run replayed against this code). Taking the union rather than
        picking a winner is what keeps `reinject_goal` a superset of both — and the
        disagreement is COUNTED, because two signals that differ is the finding.
        """
        fired = self.hook_compactions - self._hook_compactions_seen
        self._hook_compactions_seen = self.hook_compactions
        hooked = fired > 0
        disagreed = hooked != guessed
        if disagreed:
            self.compaction_disagreement += 1
        if hooked and not guessed:
            # `_fold_context` already counted the guessed ones; count the hook's own so
            # `compactions` is "how many times this day was summarised", once each.
            self.compactions += 1
        return (hooked or guessed), hooked, disagreed

    def note_cost(self, cost_usd: float | None) -> None:
        """Fold in a cost reading that arrived outside a wake (§2.3).

        The last response of a day is the one nobody waits for, and whatever it cost is
        reported after the final `note_wake`. Run d-m2 closed with `spent_usd 0.1646`
        against the SDK's own `total_cost_usd 0.2284` for exactly that reason — a third
        of the day's bill sitting outside the number the budget ladder reads.
        """
        self._fold_cost(cost_usd)

    def note_side_cost(self, cost_usd: float | None) -> None:
        """Money spent by something that is not the day's own session (§12 R8).

        L3 reflection runs on its own SDK client, so its bill never reaches
        `ResultMessage.total_cost_usd` for this day — and `_fold_cost` cannot be used
        for it, because that method reads its argument against `_cost_last` to decide
        whether a counter is cumulative or per-response. A reflection's cost is neither:
        it is an amount. So it is added, and kept separately as well, so `meta.json` can
        say how much of the day's spend the model itself did not choose.
        """
        if cost_usd is None:
            return
        try:
            value = float(cost_usd)
        except (TypeError, ValueError):  # pragma: no cover - defensive
            return
        if value <= 0:
            return
        self.side_cost_usd += value
        self.spent_usd += value

    def note_call(self, row: dict) -> None:
        """One `tool_calls.jsonl` row: into the journal, then at L3's two triggers.

        Called from the logger's own write hook, which is the one place a row exists
        AND has already been persisted — a trigger that fired on a call whose row never
        reached the file would be a reflection about a day the record cannot show.
        """
        self._journal(_journal_call_line(row, self.clock.elapsed()))
        if self.reflect is None:
            return
        try:
            self.reflect.note_call(row)
        except Exception:  # noqa: BLE001 - a reflector never costs the day a tool call
            self.reflect_errors += 1

    def _journal(self, line: str) -> None:
        """One line into `journal/<date>.md` — the only file L3 reads (§1.2, §2.3).

        Written HERE and not by the tools, because §2.3's reflection window is "the
        journal since the last reflection" and a journal only the memory verbs wrote to
        would contain the day's writing and not the day. A wake is two lines a day on
        B1's measured cadence; the reflection prompt in §2.5 quotes `in_journal_lines:
        31`, which is a number only the tool calls can reach.
        """
        if self.memory is None or not line:
            return
        try:
            self.memory.append_journal(line)
        except Exception:  # noqa: BLE001 - a full or unwritable journal is not a failed day
            self.journal_errors += 1

    def maybe_reflect(self, why: str) -> bool:
        """Offer L3 a trigger. Never blocks (§2.4) and never raises."""
        if self.reflect is None:
            return False
        try:
            return bool(self.reflect.maybe_reflect(why, self))
        except Exception:  # noqa: BLE001 - see `note_call`
            self.reflect_errors += 1
            return False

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
            # §6.3's second half. `compactions` is the union; these two say which
            # signal saw what, and `compaction_disagreement` is what a reader has to
            # look at before believing either.
            "compactions_hook": self.hook_compactions,
            "compact_events": self.hook_compact_events[:20],
            "compaction_disagreement": self.compaction_disagreement,
            "reinjections": self.reinjections,
            "idle_wake_ticks": self.idle_wake_ticks,
            "events_dropped": int(getattr(self.loop, "events_dropped", 0) or 0),
            "events_stale": self.events_stale,
            "observer_errors": int(getattr(self.loop, "observer_errors", 0) or 0),
            "reflex_fired": fired,
            "reflex_held_ticks": held,
            "reflex_state": reflexes,
            "reflex_holding_at_end": holding,
            # §3.3. A day that could not write its own `resume.json` is a day nobody
            # could have restarted, and that has to be visible after the fact rather
            # than only in the moment it failed.
            "seg": self.seg,
            "resumed_from_tick": None if self.resumed is None else self.resumed.ticks_done,
            "snapshots": self.snapshots,
            "snapshot_errors": self.snapshot_errors,
            # §2.5 and §12 R8. Three numbers a reader needs before believing a B6 pair:
            # how much of the day's spend the model did not choose, how many memory
            # blocks never reached a prompt, and how many journal lines L3 never saw.
            "side_cost_usd": round(self.side_cost_usd, 6),
            "memory_errors": self.memory_errors,
            "journal_errors": self.journal_errors,
            "reflect_errors": self.reflect_errors,
            "reflex_log_rows": int(getattr(self.loop, "reflex_rows", 0) or 0),
            "reflex_log_errors": int(getattr(self.loop, "reflex_log_errors", 0) or 0),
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


#: How much of a tool result one journal line quotes. The whole thing is in
#: `tool_calls.jsonl`; the journal is what L3 reads, and §1.2 caps it at 16 KB a day.
JOURNAL_RESULT_CHARS = 96


def _journal_call_line(row: dict, tick: int) -> str:
    """`t812 attack(serial=0x40001234) -> killed: …` — one tool call, for L3 only.

    Arguments are rendered rather than dropped because §2.3's whole point is that the
    reflection can tell "walked to the banker three times" from "walked three times".
    The tick comes from the day's clock and not from the row: `tool_calls.jsonl` has
    never carried one (`tools/runner.py:222-243`), and C21 says its shape does not
    change for Phase 2.
    """
    args = ", ".join(f"{k}={v}" for k, v in (row.get("tool_input") or {}).items())
    head = (row.get("result_text") or "").split("\n")[0][:JOURNAL_RESULT_CHARS]
    return (f"t{tick} {row.get('tool_name') or '?'}({args}) -> "
            f"{row.get('outcome_kind') or '?'}: {head}")


def _journal_wake_line(row: dict) -> str:
    """`t812 [wake] damage · banked 466 deaths 0 kills 4` — the shape of the day."""
    line = (f"t{row.get('tick', 0)} [wake] {row.get('event')} · "
            f"banked {row.get('banked')} deaths {row.get('deaths')} "
            f"kills {row.get('kills')} carried {row.get('carried')}")
    alarms = row.get("alarms") or []
    if alarms:
        line += " · alarms: " + "; ".join(str(a) for a in alarms)
    return line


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
    resume: Any = None,
    seg: int = 0,
    snapshot_ticks: int = DAY_SNAPSHOT_TICKS,
    memory: Any = None,
    deeds: Any = None,
    reflect: Any = None,
    precheck: Any = None,
    memory_in_report: bool = False,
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
    # D13, found by the first live B4. §3.5 rebuilds the pocket from `meta.json` —
    # account, player serial, stand, shops, reach, diagonals, bridge, data dir — and
    # `meta.json` was only written when a day FINISHED. A `SIGKILL` at tick 301 is
    # precisely the case where it never does, so the restart read a file with a `run_id`
    # and nothing else and refused with "no player_serial". The whole of B4 depends on
    # this file existing at the moment the process dies, so it is written the moment the
    # pocket exists and again at the end. `RunLogger.meta` merges, so the closing write
    # is unaffected.
    log.meta(meta)

    sensed = SensedBody(body, tick_s=scenario.tick_s)
    if reflexes is None:
        built = default_reflexes()
    else:
        built = list(reflexes() if callable(reflexes) else reflexes)
    loop = _BodyLoop(sensed, tick_s=scenario.tick_s, reflexes=built)
    if resume is not None:
        # §3.4, and BEFORE the controller: the cursor, the bank box and the popup are
        # beliefs about a socket that no longer exists, and `attacked`/`names` are the
        # two facts about the WORLD that outlive one. The reflex that was written for
        # this (`ReconnectReflex`) is left armed rather than called — there is no
        # observation yet for it to fire on, and it may still get its first live
        # evidence on the two observations after the restart (§3.4).
        resume_mod.restore_senses(loop, resume)
    controller = (controller_cls or DayController)(
        loop, goal=scenario.goal, judge=scenario.verdict, log=log,
        day_ticks=day_ticks, wall_s=scenario.wall_s,
        idle_wake_ticks=idle_wake_ticks, memory=memory, deeds=deeds, reflect=reflect,
        resume=resume, resume_path=log.path(resume_mod.RESUME_NAME),
        snapshot_ticks=snapshot_ticks, seg=seg,
        memory_in_report=memory_in_report)

    if reflect is not None and getattr(reflect, "cost_fn", None) is None:
        # §12 R8. L3 runs on its own SDK client, so its bill never reaches this day's
        # `ResultMessage.total_cost_usd`; folding it in here is what keeps the day's cap
        # honest. Assigned rather than passed to the constructor because the reflector is
        # built before the controller exists — P2-D left the field for exactly this.
        reflect.cost_fn = controller.note_side_cost

    # §9.1's `reflex.jsonl`: the file PHASE1-IMPL §10 asked for, that P2-A built into
    # `BodyLoop` and that nothing had yet given a sink. Without it §9's distillation
    # cannot tell what the body did from what the model decided, and that is the one
    # column that cannot be added afterwards.
    if isinstance(log, WatchingLogger) or hasattr(log, "append_jsonl"):
        loop.reflex_log = lambda row: log.append_jsonl("reflex.jsonl", row)

    # Every tool-call row reaches the day: the journal L3 reads is written from it, and
    # §2.2's two per-call triggers are counted off it. Chained rather than assigned, so
    # a caller's own printer (`scripts/run_day.py`) still gets its line — and the day's
    # hook runs FIRST, so a printer that raises cannot cost a reflection its trigger.
    if isinstance(log, WatchingLogger):
        printer = on_tool_call
        verdict_of = lambda: scenario.verdict(loop.snapshot().obs)  # noqa: E731

        def _row_written(row: dict, turn: int) -> None:
            controller.note_call(row)
            if printer is not None:
                printer(row, turn, verdict_of(), controller)

        log.on_tool_call = _row_written

    try:
        loop.start()
        loop.wait_ready(STOP_TIMEOUT_S)
        snapshot = loop.snapshot()
        baseline = scenario.baseline(snapshot.obs)
        if resume is not None and not baseline.passed:
            # D15, found by the second live B4. `baseline` is the PRE-EPISODE assertion
            # (`judge.py:74-82`): the gold is carried, nothing is banked, no box is
            # open. Every one of those is false halfway through a day by design — this
            # restart came back to a warrior holding 206 gold because it had looted 156
            # of it — so running it as a GATE on the resume path fails every restart
            # that had earned anything, which is every restart worth making.
            #
            # It is still COMPUTED, and it still goes in `meta.json`: what the pack held
            # at the seam is a fact worth keeping. What asserts a restart is §8.2's
            # `restart_check`, which is eight rows about continuity rather than three
            # rows about a day that has not started.
            meta["baseline_at_restart"] = {
                "passed": baseline.passed, "carried": baseline.carried,
                "banked": baseline.banked, "reason": baseline.reason,
                "note": "not a gate on a restart (D15) — restart_check is",
            }
        # D7's reading, taken before the model exists. §8.5 makes B6's D1 the control
        # for its own D2, and that is only true if the pocket started clean; the number
        # goes in the record so a reader can check the claim without having been there.
        from ..judge import leftovers as _leftovers
        meta["leftovers_at_start"] = _leftovers(snapshot.obs)
        if not baseline.passed and resume is None:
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
        if resume is not None:
            # C15: the same run directory, so the k-th `mcp__uo__*` tool use is still
            # `tool_call_idx` k after a restart and the join rule in
            # `llm/claude_sdk.py:907` holds across both segments. Seeding the counter
            # is what makes a new column on `tool_calls.jsonl` unnecessary.
            runner.tool_call_idx = int(resume.tool_call_idx)
        controller.runner = runner
        controller.start()
        attached = None if attach is None else attach(loop, controller)
        # §3.3: the snapshot needs the pocket (stand, diagonals) and the prey counters,
        # and `attach` is the only place either exists. A mock day has neither and
        # writes those keys as null, which is the honest answer for a day with no GM.
        controller.scene = attached
        try:
            # §8.2: a restart asserts what it restored BEFORE the model is called at
            # all. After `attach`, because the rows about the world need the scene;
            # before `run_day`, because a day that restored the wrong character would
            # produce a verdict that is a lie rather than a result. Inside this `try`,
            # so the failing path still closes the GM session it opened.
            failed = None
            if precheck is not None:
                checked = precheck(loop, controller, attached)
                if checked is not None:
                    meta["restart_check"] = checked
                    if not checked.get("passed", True):
                        failed = EpisodeResult(turns=0, tool_calls=0,
                                               stop="restart_failed")
            result = failed or backend.run_day(
                system=system, goal=scenario.goal, tools=tools,
                runner=runner, day=controller, max_turns=scenario.max_turns, log=log)
            waited = 0 if failed is not None else controller.wait_out_reflex()
            meta["grace_ticks_waited"] = waited
            verdict = scenario.verdict(loop.snapshot().obs)
            if confirm is not None and failed is None:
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
    _close_reflection(controller, meta, log)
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
    _fold_segments(controller, log, meta, started, result=result)
    log.meta(meta)
    return DayRun(result=result, verdict=verdict, baseline=baseline,
                  running_max=running_max, log=log, meta=log.read_meta(), day=day_meta)


def _close_reflection(controller, meta: dict, log: Any = None) -> None:
    """§2.2 trigger 1, and the one reflection a day WAITS for (§2.4).

    Before `meta.json` is written and before the run directory stops being written to,
    because what this round writes to `lessons/` is what B6 measures the next day — and
    a daemon thread that outlived neither would take it with the process. The wait is
    bounded by `REFLECT_JOIN_S` inside the reflector; `meta.reflect.joined` says whether
    it finished, which is a different fact from `fired`.

    `memory` gets its own block whether or not there is a reflector, because §12 R11
    wants the day's closing file count next to its opening one: a D2 that read a memory
    D1 never wrote is a broken pair, and the two `stat()` readings are how a reader sees
    it without opening the directory.
    """
    reflector = getattr(controller, "reflect", None)
    if reflector is not None:
        try:
            meta["reflect"] = reflector.end_of_day(controller)
        except Exception as exc:  # noqa: BLE001 - a reflection never fails a day
            meta["reflect"] = {"enabled": True,
                               "error": f"{type(exc).__name__}: {exc}"}
        meta.setdefault("reflect", {})["controller_errors"] = int(
            getattr(controller, "reflect_errors", 0) or 0)
    store = getattr(controller, "memory", None)
    if store is not None and hasattr(store, "stat"):
        try:
            # D21. The base is what is ON DISK, not what is in this dict. `run_day.py`
            # writes `memory.at_start` straight to `meta.json` before the model runs —
            # §12 R11's "assert the condition before the day starts" — and that write
            # never touched the local `meta` here. `RunLogger.meta` merges at the TOP
            # level only, so a `memory` block built from the local dict replaces the
            # one on disk wholesale and takes `at_start` with it. The first B6 pair
            # reported `memory_at_start: null` on both days, which is exactly the
            # reading R11 exists to make.
            block = dict(meta.get("memory") or {})
            if log is not None:
                on_disk = dict((log.read_meta().get("memory") or {}))
                on_disk.update(block)
                block = on_disk
            block["at_end"] = store.stat()
            block["errors"] = int(getattr(controller, "memory_errors", 0) or 0)
            # PHASE3-IMPL §1.2's measurement table, by the names that section uses.
            # `reached_messages` counts MESSAGES the day carried a `[you wrote]` block
            # into — the opening, each wake that carried one, and (with R-B on) each
            # tool result whose report a block rode behind. It is the number B6 read as
            # 2 against 53–64 tool calls, and the number R-B's pass condition is `>= 8`
            # over; `classify.py`'s check (o) reads exactly this path.
            block["reached_messages"] = int(getattr(store, "reached_messages", 0) or 0)
            block["carried_in_report"] = int(getattr(store, "carried_in_report", 0) or 0)
            block["goal_kind_disagreements"] = int(
                getattr(store, "goal_kind_disagreements", 0) or 0)
            # Which arm the day ran in. `reached_messages` alone cannot say whether a
            # low number means R-B was off or R-B was on and never fired, and those are
            # different findings — the first is Phase 2's day, the second is §1.2's
            # first failure branch.
            block["in_report_enabled"] = bool(
                getattr(controller, "memory_in_report", False))
            deeds = getattr(controller, "deeds", None)
            if deeds is not None and hasattr(deeds, "stat"):
                # PHASE3-IMPL §1.3. A surface call, like `store.stat()` above — what a
                # deed IS stays inside `memory/deeds.py`, and this block is a reading a
                # human takes next to `at_end` when a day looks like it repeated itself.
                try:
                    block["deeds"] = deeds.stat()
                except Exception:  # noqa: BLE001
                    pass
            meta["memory"] = block
        except Exception:  # noqa: BLE001
            pass
    _fold_skills(log, meta)
    meta["side_cost_usd"] = round(float(getattr(controller, "side_cost_usd", 0.0)), 6)


def _fold_skills(log, meta: dict) -> None:
    """PHASE3-IMPL §5.3's day condition, closed out at the end of the day (§12 R12).

    D21 is why this merges into what is ON DISK. `scripts/run_day.py` writes
    `skills.exposed` before the model runs — that is the day's condition, and asserting
    it before the run is the same discipline §12 R11 put on `memory.at_start` — and
    `RunLogger.meta` merges only at the top level, so a block rebuilt here would replace
    that write wholesale and take `exposed` with it. R12 names exactly this failure.

    What gets added is the reading: how many times each exposed skill was called and how
    many of those the HARNESS called `done` (§2.6 makes the runtime compute a skill's
    `outcome_kind` from its primitives, so this is not the skill's claim about itself),
    plus how many primitives ran inside skills. `library.json` is not touched — folding
    the counters into the index is a nightly step (`scripts/curriculum.py --fold`), and
    a day that wrote to a committed file while it ran would make every run dirty.
    """
    if log is None:
        return
    try:
        on_disk = dict(log.read_meta().get("skills") or {})
    except Exception:  # noqa: BLE001 - a day never fails on its own bookkeeping
        return
    if not on_disk:
        return
    block = dict(on_disk)
    block.update(meta.get("skills") or {})
    exposed = {str(ref).split("@")[0] for ref in block.get("exposed") or ()}
    calls: dict[str, dict] = {}
    try:
        for row in _read_rows(log.tool_calls_path):
            name = str(row.get("tool_name") or "")
            if name not in exposed:
                continue
            seen = calls.setdefault(name, {"calls": 0, "done": 0})
            seen["calls"] += 1
            seen["done"] += int(row.get("outcome_kind") == "done")
        steps = _read_rows(log.path(SKILL_STEPS_FILE))
    except Exception:  # noqa: BLE001
        steps = []
    block["at_end"] = {
        "calls": calls,
        # §9.1's whole point as one number a reader can check against `pairs.jsonl`:
        # this many (observation -> tool call) pairs would have been LOST had the
        # primitives inside skills gone unrecorded (§13 C11).
        "steps": len(steps),
    }
    meta["skills"] = block


def _read_rows(path) -> list[dict]:
    target = Path(path)
    if not target.exists():
        return []
    out = []
    for line in target.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


#: §3.3. Top-level fields that are the SUM over segments rather than the last
#: segment's. `prey_spawned` is the one §3.3 names, and it names it because the second
#: `PreyWatcher.close()` would otherwise overwrite the first — but the same is true of
#: every counter the backend reports per session.
SEGMENT_SUMS = ("turns", "tool_calls", "wakes", "prey_spawned", "prey_cycles",
                "prey_pinned", "prey_lost", "prey_deleted", "gm_commands")


def _fold_segments(controller, log, meta, started, *, result) -> None:
    """§3.3: `meta.json` accumulates rather than being overwritten by a restart.

    Only for a day that WAS restarted. A day that ran in one process has one segment
    and does not need a list to say so, and Phase 1's `meta.json` keeps exactly the
    keys it had — which is what makes `--tools v1 --memory none` still byte-comparable
    with the five B1 days (§0.2).

    Segment 0 is synthesised from `resume.json` rather than read from a file, because
    the process that would have written it was killed with `SIGKILL` and never reached
    its own `_finish_day`. That is not a shortcut: the numbers come from the snapshot
    the dead process took, which is the only account of itself it left.
    """
    state = getattr(controller, "resumed", None)
    if state is None:
        return
    previous = log.read_meta().get("segments") or []
    if not previous:
        previous = [{
            "seg": int(state.seg),
            "started_at": meta.get("started_at"),
            "ended_at": state.written_at,
            "ticks": int(state.ticks_done),
            "turns": int(state.turn_count),
            "tool_calls": int(state.tool_call_idx),
            "wakes": int(state.wakes),
            "spent_usd": round(float(state.spent_usd), 6),
            "spent_unaccounted": bool(state.spent_unaccounted),
            # §3.3's C9: filled in afterwards from the pre-kill transcript, and left
            # null here rather than guessed, so that "we did not recover it" and "it
            # cost nothing" are different values in the record.
            "spent_usd_recovered": None,
            "session_id": state.session_id,
            "transcript_path": state.transcript_path,
            "stop": "killed",
            **{k: v for k, v in (state.prey or {}).items() if k in SEGMENT_SUMS},
        }]
    this = {
        "seg": int(getattr(controller, "seg", 1)),
        "started_at": meta.get("started_at"),
        "ended_at": meta.get("ended_at"),
        "ticks": int(controller.clock.elapsed()) - int(state.ticks_done),
        "turns": int(result.turns or 0),
        "tool_calls": int(result.tool_calls or 0),
        "wakes": int(result.wakes or 0),
        "spent_usd": round(float(controller.spent_usd) - float(state.spent_usd), 6),
        "spent_unaccounted": False,
        "spent_usd_recovered": None,
        # The backend's own record first; the controller's copy is the fallback for a
        # segment that ended without a `ResultMessage` (a kill, an interrupt) but had
        # already been told which session it was (`note_session`).
        "session_id": ((result.backend or {}).get("session_id")
                       or controller._session_id),          # noqa: SLF001 - its own
        "transcript_path": ((result.backend or {}).get("transcript_path")
                            or controller._transcript_path),  # noqa: SLF001
        "stop": result.stop,
        **{k: meta.get(k) for k in SEGMENT_SUMS if k in meta},
    }
    segments = [*previous, this]
    meta["segments"] = segments
    for key in SEGMENT_SUMS:
        values = [seg.get(key) for seg in segments if isinstance(seg.get(key), int)]
        if values:
            meta[key] = sum(values)

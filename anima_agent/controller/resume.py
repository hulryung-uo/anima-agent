"""`runs/<run_id>/resume.json` — what a day keeps when the process does not (§3).

PHASE2-IMPL §3.2 makes one decision and everything in this file follows from it:

> B4 restores **from files**, into a **new session**. `resume=<session_id>` is the
> control arm.

The easy implementation was the other one. `resume` works — §3.1 measured it, twice,
on our exact option set — and it would have passed B4 on the first try. It would also
have proved that Anthropic's session store works, which is not the claim. The claim is
that **our** memory surface carries an intention across a crash, and the only way to
put that claim at risk is to throw the transcript away and hand the new process a
directory.

So this module is the whole of what survives, and there are exactly three kinds of
thing in it.

**Accounting, which the world cannot answer.** `spent_usd`, `deaths`, `kills`,
`looted_gold`, the reflex totals, `tool_call_idx`/`wakes`/`turn` (C15 — the restart
writes into the SAME run directory, so those three counters are seeded rather than
restarted and the join rule in `llm/claude_sdk.py:907` still holds). A new process has
no way to learn any of it by looking, and half of it is the verdict.

**The clock, which must not stretch.** `ticks_done` becomes `DayClock.offset`, so the
day is still `day_ticks` long and `[day] tick 812/1200` is still true after a restart.
A restart that lengthened the day would quietly delete the comparison with anima2's
1200 that §2.1 is built on.

**The intention, which is the benchmark.** `goal_current` is a copy of
`goals.md::current` taken at snapshot time — not because the new process cannot read
`memory/`, but because `restart_check` has to assert that what the model is handed
back is **byte-identical** to what it had, and an assertion needs both sides.

What is deliberately NOT here: the cursor, the bank box, the popup, the journal
cursor, the in-flight activity. §3.4 throws all of those away on purpose — they are
beliefs about a connection that no longer exists — and `restore_senses` is the one
place that says so. `held_at_kill` survives, but only as a **question**: C8 refused to
let us pretend we know where ServUO puts an item that was on the cursor at logout, so
the serial is written down, the `[restart]` message says it out loud, and
`restart_check` goes looking for it and records `lost_on_cursor` when it is not there.

`write_resume` is write-then-rename because the file is written every 25 ticks from
the loop thread and a `SIGKILL` between `open()` and `write()` would otherwise leave
the restart nothing to read at all.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

#: §3.3. Ten seconds at the shard's 400ms pump. A wake is the other trigger, and B1
#: measured days with **two** wakes in them — so wakes alone would lose 750 ticks of
#: accounting. Twenty-five ticks of a 1200-tick day is 2%, the file is ~1kB, and it is
#: written from the per-tick observer that already runs (`day.py:_observe`).
DAY_SNAPSHOT_TICKS = 25

#: The name, so that nothing else has to spell it.
RESUME_NAME = "resume.json"

#: Bumped when a key changes meaning. A restart that reads a file it does not
#: understand refuses rather than restoring half a day.
SCHEMA = "resume/1"

#: §3.3's C9 clause. `spent_usd` only advances at a wake, and B1 had one response
#: cover 750 ticks — so a kill mid-response loses that response's cost entirely. The
#: restarted session is given HALF the nominal remainder rather than all of it, and
#: the true total is recovered afterwards from the pre-kill transcript.
UNACCOUNTED_BUDGET_FRACTION = 0.5

#: §3.4's word. It goes in `BankState.closed_reason`, and from there into the report's
#: `[bank]` line — so the model reads why the box it opened is shut in the same place
#: it reads everything else about the world.
RESTART_REASON = "restarted"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class ResumeState:
    """§3.3's table, as a record. **This class is the spec for the key set** (§11).

    Everything is a plain JSON type on purpose: the file is read by a process that
    shares no objects with the one that wrote it, and by `scripts/run_b4.py`'s kill
    thread, which polls it from outside the day entirely (§8.1).
    """

    # --- who and where ------------------------------------------------------------
    schema: str = SCHEMA
    run_id: str = ""
    #: Which segment WROTE this. 0 is the original process; the restart writes 1.
    seg: int = 0
    written_at: str = ""
    #: Why this snapshot was taken — `tick`, `wake`, or `close`. Diagnostic only.
    reason: str = "tick"

    # --- the clock (§3.3 row 1). The day's total length is invariant. --------------
    tick: int = 0
    ticks_done: int = 0
    day_ticks: int = 0

    # --- the money (§3.3 row 2, C9) -----------------------------------------------
    spent_usd: float = 0.0
    #: True whenever a response could have been in flight — which is always, at a
    #: tick snapshot. The restart halves its budget because of it.
    spent_unaccounted: bool = True
    cost_cap_usd: float = 0.0

    # --- the score (§3.3 rows 3-4) ------------------------------------------------
    #: `banked`/`carried` are written so `restart_check` can assert the world did not
    #: change across the logout. They are NOT restored into the controller — the
    #: observation is what the score is read from, on both sides of the crash.
    banked: int = 0
    carried: int = 0
    running_max: int = 0
    looted_gold: int = 0
    kills: int = 0
    #: The `DeathWatcher` records themselves, not a count: `meta.json` keeps when each
    #: death happened, and a count would silently drop that.
    deaths: list[dict] = field(default_factory=list)

    # --- the reflexes (§3.3 row 5) ------------------------------------------------
    #: `BodyLoop.reflex_totals`. The reflex OBJECTS are new and their latches are not
    #: restored on purpose — whether a bandage is running is a question the next
    #: observation answers, and a restored latch would be a belief instead.
    reflex_totals: dict[str, dict[str, int]] = field(default_factory=dict)
    #: Which reflex has the body at this instant, or `None`. NOT restored — the next
    #: observation decides that (see `reflex_totals` above) — and written for one
    #: reader only: §8.1's `kill_when`, whose fourth clause is `reflex_holder is None`
    #: and whose thread is outside the process entirely. `day.jsonl` carries the same
    #: fact but only at a wake, and B1 measured days with two of those in them; a
    #: predicate that could only be evaluated twice a day is not a predicate.
    reflex_holding: str | None = None

    # --- what the senses keep (§3.4) ----------------------------------------------
    #: C8: written down as a QUESTION, not as a restored value.
    held_at_kill: dict | None = None
    #: "I made that corpse" outlives a socket (`sensed.py:659`).
    attacked: list[int] = field(default_factory=list)
    #: The corpses `SensedBody` has ALREADY counted as kills (`sensed.py:588-590`).
    #:
    #: Not in §3.3's table, and found by running the restart rather than by reading it.
    #: `attacked` is restored because "I killed that" outlives a socket — but the
    #: corpses it names are still lying in the pocket, and a fresh `SensedBody` with an
    #: empty `_claimed` set walks in, sees them, matches them against the restored
    #: `attacked`, and counts every one of them a second time. A day that killed two
    #: ettins before the crash came back reporting three. `kills` is an input to
    #: `kill_when` (§8.1) and to §8.2's accounting row, so the double count is not
    #: cosmetic: it would have made B4's own predicate fire on a day that had done
    #: half the work.
    claimed: list[int] = field(default_factory=list)
    #: Who a mobile is, is a fact about the world rather than about the connection.
    names: dict[str, str] = field(default_factory=dict)

    # --- the counters that make one run directory out of two processes (C15) ------
    tool_call_idx: int = 0
    wakes: int = 0
    turn_count: int = 0
    events_stale: int = 0

    # --- the context (§6.5's B4 row) ----------------------------------------------
    context_tokens: int = 0
    context_pct: float = 0.0
    max_context_tokens: int = 0
    max_context_pct: float = 0.0
    compactions: int = 0

    # --- the model's session — the control arm's whole input (§3.2) ---------------
    session_id: str | None = None
    transcript_path: str | None = None

    # --- the intention (§3.3's last row: "this is the whole of B4") ---------------
    goal_current: str | None = None
    goal_sha: str | None = None
    #: PHASE3-IMPL §1.1 (R-A), and the half of it P3-A left to F. `Goal.kind` is what
    #: the MODEL declared at `set_goal` time, and §8.3's verdict is supposed to read the
    #: declaration rather than re-derive one from the sentence. But the thread that
    #: judges lives OUTSIDE the killed process (`run_b4.py::Killer`), and the only thing
    #: it can read is this file — so a declaration that never made it into the snapshot
    #: is a declaration the verdict cannot use, however faithfully the store recorded it.
    #: `goal_kind_legacy` rides with it because a goal read out of a pre-§1.1 `goals.md`
    #: has no declaration at all: its `kind` IS the derived reading, and using that as
    #: "what the model declared" would quietly turn the repair into a no-op that looks
    #: like a pass.
    goal_kind: str | None = None
    goal_kind_legacy: bool = False
    #: NOT restored (§3.3). Written so the `[restart]` message can say what was cut.
    activity: dict | None = None

    # --- the pocket the restart has to find again (§3.5) --------------------------
    player_serial: int | None = None
    account: str | None = None
    stand: list[int] | None = None
    diagonals: list[list[int]] = field(default_factory=list)
    prey: dict = field(default_factory=dict)
    gm_commands: int = 0

    # --- serialisation ------------------------------------------------------------

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ResumeState":
        """Only keys this version knows. An unknown schema is refused."""
        schema = data.get("schema")
        if schema != SCHEMA:
            raise ResumeMismatch(
                f"{RESUME_NAME} says schema {schema!r}, this build reads {SCHEMA!r}")
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    # --- what a restart asks it ---------------------------------------------------

    @property
    def ticks_left(self) -> int:
        return max(0, self.day_ticks - self.ticks_done)

    def restart_budget(self, cap_usd: float | None = None) -> float:
        """§3.3's C9 answer: half the nominal remainder while a response is unbilled.

        Not a guess dressed as a number — the halving is written here, in one place,
        and `meta.json` records `spent_unaccounted` next to it so a reader can see
        that the day's cap was tightened rather than that the day cost less.
        """
        cap = self.cost_cap_usd if cap_usd is None else cap_usd
        left = max(0.0, cap - self.spent_usd)
        return left * UNACCOUNTED_BUDGET_FRACTION if self.spent_unaccounted else left


class ResumeMismatch(RuntimeError):
    """`resume.json` cannot be used to restart this day."""


# --- the file -------------------------------------------------------------------------


def resume_path(run_dir: str | Path) -> Path:
    return Path(run_dir) / RESUME_NAME


def write_resume(run_dir: str | Path, state: ResumeState) -> Path:
    """Atomically. Written every 25 ticks from the loop thread (§3.3).

    Write-then-rename, and the rename is the point: the process this file exists for
    is killed with `SIGKILL` at a moment nobody chose, and a torn `resume.json` would
    turn a restart into a fixture failure. `os.replace` is atomic on both platforms
    this runs on.
    """
    path = resume_path(run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    payload = json.dumps(state.to_dict(), indent=2, default=str, ensure_ascii=False)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(payload + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return path


def read_resume(run_dir: str | Path) -> ResumeState:
    path = resume_path(run_dir)
    if not path.exists():
        raise ResumeMismatch(f"no {RESUME_NAME} in {run_dir} — nothing to restart from")
    return ResumeState.from_dict(json.loads(path.read_text(encoding="utf-8")))


# --- taking one ------------------------------------------------------------------------


def snapshot(controller: Any, *, reason: str = "tick", seg: int = 0,
             scene: Any = None, runner: Any = None,
             session_id: str | None = None,
             transcript_path: str | None = None) -> ResumeState:
    """Read a live `DayController` into a `ResumeState`. Never raises.

    Duck-typed over the controller rather than importing it, for the same reason
    `day.py` duck-types the memory store: this module is read by the kill thread and
    by the restart, and neither of those should have to build a controller to parse a
    file. Every getter is defensive because this runs on the loop thread twenty-five
    times a minute and a snapshot that threw would stop the day it was recording.
    """
    loop = getattr(controller, "loop", None)
    sensed = getattr(loop, "sensed", None)
    board = getattr(controller, "board", None)
    clock = getattr(controller, "clock", None)
    memory = getattr(controller, "memory", None)

    goal_text = _current_goal_text(memory)
    goal_kind, goal_kind_legacy = _current_goal_kind(memory)
    return ResumeState(
        run_id=_run_id(controller),
        seg=seg,
        written_at=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
        reason=reason,
        tick=_int(getattr(clock, "elapsed", lambda: 0)()),
        ticks_done=_int(getattr(clock, "elapsed", lambda: 0)()),
        day_ticks=_int(getattr(clock, "day_ticks", 0)),
        spent_usd=float(getattr(controller, "spent_usd", 0.0) or 0.0),
        # A tick snapshot is always taken with a response possibly in flight, and a
        # wake snapshot is taken right after one was billed. Saying so is C9's whole
        # mitigation, and it is cheaper to be honest per-snapshot than per-day.
        spent_unaccounted=reason != "wake",
        cost_cap_usd=float(getattr(controller, "cost_cap_usd", 0.0) or 0.0),
        banked=_int(getattr(controller, "banked", 0)),
        carried=_int(getattr(controller, "carried", 0)),
        running_max=_int(getattr(controller, "running_max", 0)),
        looted_gold=_int(getattr(controller, "looted_gold", 0)),
        kills=_int(getattr(sensed, "kills", 0)),
        deaths=_deaths(board),
        reflex_totals={name: dict(total) for name, total
                       in (getattr(loop, "reflex_totals", None) or {}).items()},
        reflex_holding=_holding(loop),
        held_at_kill=_held(sensed),
        attacked=sorted(int(s) for s in (getattr(sensed, "attacked", None) or ())),
        claimed=sorted(int(s) for s in
                       (getattr(sensed, "_claimed", None) or ())),  # noqa: SLF001
        names={str(k): str(v) for k, v in (getattr(sensed, "names", None) or {}).items()},
        tool_call_idx=_int(getattr(runner, "tool_call_idx", 0)),
        wakes=_int(getattr(controller, "wakes", 0)),
        turn_count=_int(getattr(controller, "turn_count", 0)),
        events_stale=_int(getattr(controller, "events_stale", 0)),
        context_tokens=_int(getattr(controller, "context_tokens", 0)),
        context_pct=float(getattr(controller, "context_pct", 0.0) or 0.0),
        max_context_tokens=_int(getattr(controller, "max_context_tokens", 0)),
        max_context_pct=float(getattr(controller, "max_context_pct", 0.0) or 0.0),
        compactions=_int(getattr(controller, "compactions", 0)),
        session_id=session_id,
        transcript_path=transcript_path,
        goal_current=goal_text,
        goal_sha=None if goal_text is None else _sha256(goal_text),
        goal_kind=goal_kind,
        goal_kind_legacy=goal_kind_legacy,
        activity=_activity(loop),
        **{**{"player_serial": _player_serial(loop)}, **_scene_keys(scene)},
    )


def _holding(loop: Any) -> str | None:
    """`BodyLoop.reflex_holder`'s name, for §8.1's fourth clause. Never raises."""
    holder = getattr(loop, "reflex_holder", None)
    if holder is None:
        return None
    name = getattr(holder, "name", None)
    return str(name or holder)


def _player_serial(loop: Any) -> int | None:
    """Who we are, off the observation — the fallback when there is no staged scene.

    `_scene_keys` overrides it when a `StagedWarrior` exists, and on a live day the two
    are the same number by construction (`restage_warrior` refuses to continue when
    they differ). A mock day has no scene at all, and §8.2's `identity` row still has
    to be a real assertion there or the canned restart is checking seven things and
    calling it eight.
    """
    try:
        return int(loop.snapshot().obs.player.serial)
    except Exception:  # noqa: BLE001 - a snapshot must never end a day
        return None


def _scene_keys(scene: Any) -> dict:
    """§3.5: the stand, the diagonals and the prey counters the new watcher resumes on.

    `StagedWarrior` is not rebuilt from here — §3.5 rebuilds it from `meta.json`'s
    staging block, which already has every field and therefore needs no second copy.
    What is here is what a WATCHER needs and `meta.json` does not carry per-tick.
    """
    if scene is None:
        return {}
    # Accepts either a `StagedWarrior` or the `WorldKeeper` that owns one, because
    # `day.run` only ever holds the second and §8.2's prey counters live on the
    # watcher rather than on the pocket.
    staged = getattr(scene, "scene", None) or scene
    watcher = getattr(scene, "watcher", None)
    prey: dict = {}
    if watcher is not None:
        try:
            prey = {k: v for k, v in dict(watcher.meta()).items()
                    if isinstance(v, (int, float, str))}
        except Exception:  # noqa: BLE001 - a snapshot must never end a day
            prey = {}
    stand = getattr(staged, "stand", None)
    return {
        "player_serial": _int(getattr(staged, "serial", 0)) or None,
        "account": getattr(staged, "account", None),
        "stand": None if stand is None else [int(v) for v in stand],
        "diagonals": [[int(a), int(b)]
                      for a, b in (getattr(staged, "diagonals", ()) or ())],
        "prey": prey,
        "gm_commands": _int(getattr(getattr(staged, "journal", None), "count", 0)),
    }


def _run_id(controller: Any) -> str:
    log = getattr(controller, "log", None)
    return str(getattr(log, "run_id", "") or "")


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        return 0


def _deaths(board: Any) -> list[dict]:
    watcher = getattr(board, "death", None)
    out: list[dict] = []
    for death in getattr(watcher, "deaths", None) or ():
        pos = getattr(death, "pos", None)
        out.append({"tick": _int(getattr(death, "tick", 0)),
                    "pos": None if pos is None else [int(pos[0]), int(pos[1])],
                    "back_at": getattr(death, "back_at", None)})
    return out


def _held(sensed: Any) -> dict | None:
    held = getattr(sensed, "held", None)
    if held is None:
        return None
    return {"serial": _int(getattr(held, "serial", 0)),
            "graphic": _int(getattr(held, "graphic", 0)),
            "amount": _int(getattr(held, "amount", 0)),
            "from_container": getattr(held, "from_container", None)}


def _activity(loop: Any) -> dict | None:
    """What was running when the lights went out. Recorded, never restored (§3.3)."""
    activity = getattr(loop, "_activity", None)  # noqa: SLF001 - the loop's own field
    if activity is None:
        return None
    return {"name": str(getattr(activity, "name", "") or type(activity).__name__),
            "since_tick": _int(getattr(activity, "since_tick", 0)) or None}


def _current_goal_kind(memory: Any) -> tuple[str | None, bool]:
    """`(Goal.kind, Goal.legacy)`, or `(None, False)`. Never raises (§1.1).

    Two values rather than one because "no declaration" and "declared `other`" are
    different facts and the verdict treats them differently: the first falls back to the
    table, the second is a model that looked at the enum and chose the fall-through.
    """
    goal = _current_goal(memory)
    if goal is None:
        return None, False
    kind = getattr(goal, "kind", None)
    return (str(kind) if kind else None), bool(getattr(goal, "legacy", False))


def _current_goal(memory: Any) -> Any:
    """`goals.md::current` as the `Goal` object, through §11's contract method."""
    if memory is None:
        return None
    fn = getattr(memory, "current_goal", None)
    if not callable(fn):
        return None
    try:
        return fn()
    except Exception:  # noqa: BLE001 - a memory that throws must not stop a snapshot
        return None


def _current_goal_text(memory: Any) -> str | None:
    """`goals.md::current`, through §11's contract method and nothing else."""
    goal = _current_goal(memory)
    if goal is None:
        return None
    return str(getattr(goal, "text", "") or "") or None


# --- putting one back ------------------------------------------------------------------


def restore_senses(loop: Any, state: ResumeState) -> dict:
    """§3.4's invalidation list, applied by the harness rather than by a reflex.

    `ReconnectReflex` exists for exactly this and has never fired in five live days
    (`RUNS.md:1432`). A restart is a stronger form of the same event — new socket, new
    login, new `SensedBody` — but it happens BEFORE the loop starts pumping, so there
    is no observation for a reflex to fire on. So the same list is applied here, from
    the same method the reflex would have called, and the reflex is left free to fire
    on the two observations after the restart if the connection is still settling.

    Two things are kept, and both are facts about the world rather than about the
    connection: `attacked` ("I made that corpse", `sensed.py:659`) and `names`.
    """
    sensed = getattr(loop, "sensed", None)
    if sensed is None:  # pragma: no cover - defensive
        return {}
    invalidate = getattr(sensed, "invalidate_after_reconnect", None)
    if callable(invalidate):
        invalidate(RESTART_REASON)
    kept_attacked = set(sensed.attacked) | {int(s) for s in state.attacked}
    sensed.attacked = kept_attacked
    # Before `kills`, and the order matters: without the claimed set the corpses still
    # lying in the pocket are counted a second time on the next observation. See the
    # field's own comment on `ResumeState.claimed`.
    sensed._claimed = (set(getattr(sensed, "_claimed", None) or ())  # noqa: SLF001
                       | {int(s) for s in state.claimed})
    names = dict(getattr(sensed, "names", None) or {})
    for serial, name in (state.names or {}).items():
        names.setdefault(int(serial), str(name))
    sensed.names = names
    sensed.kills = max(_int(getattr(sensed, "kills", 0)), state.kills)
    return {"attacked": len(kept_attacked), "claimed": len(sensed._claimed),  # noqa: SLF001
            "names": len(names), "kills": sensed.kills}


def restore_counters(controller: Any, state: ResumeState) -> None:
    """Seed the accounting a new process cannot learn by looking (§3.3).

    `banked` and `carried` are deliberately absent: the world is the truth about
    those, and the first `_sample` reads them. Everything here is a number that only
    the dead process knew.

    `_cost_last` is reset to zero rather than to `spent_usd`, and that is measured
    rather than assumed — §3.1: `total_cost_usd` does NOT accumulate across a resume,
    the first response of the restarted session reported $0.000814 against a session
    that had ended at $0.013079. So the new session's first reading is an increment
    from zero, and `_fold_cost` adds it on top of the seed.
    """
    from ..watchers.death import Death

    controller.spent_usd = float(state.spent_usd)
    controller._cost_last = 0.0  # noqa: SLF001 - see the docstring
    controller.running_max = int(state.running_max)
    controller.looted_gold = int(state.looted_gold)
    controller.wakes = int(state.wakes)
    controller.turn_count = int(state.turn_count)
    controller.events_stale = int(state.events_stale)
    controller.context_tokens = int(state.context_tokens)
    controller.context_pct = float(state.context_pct)
    controller.max_context_tokens = int(state.max_context_tokens)
    controller.max_context_pct = float(state.max_context_pct)
    controller.compactions = int(state.compactions)

    #: The day is `day_ticks` long no matter how many processes live it (§3.3).
    controller.clock.offset = int(state.ticks_done)

    loop = getattr(controller, "loop", None)
    if loop is not None:
        loop.reflex_totals = {name: dict(total)
                              for name, total in (state.reflex_totals or {}).items()}

    watcher = getattr(getattr(controller, "board", None), "death", None)
    if watcher is not None:
        # The records, not a count: `meta.json` keeps the tick each death happened on,
        # and `deaths == 0` is half the verdict — it has to survive a restart intact.
        watcher.deaths = [Death(tick=_int(d.get("tick")),
                                pos=None if d.get("pos") is None
                                else (int(d["pos"][0]), int(d["pos"][1])),
                                back_at=d.get("back_at"))
                          for d in (state.deaths or [])]


def restart_message(state: ResumeState, *, deeds: Any = None) -> str:
    """The `[restart]` block §3.2 puts in the files arm's first message.

    Four sentences and no advice. It says what died, how far into the day it is, what
    was interrupted, and — C8 — what was on the cursor, because the one thing we
    refuse to do is let an item the model was holding disappear without saying so.

    **`deeds` adds a fifth, and it is §1.3's whole point.** b4-live-2's one real model
    failure was re-looting corpses it had already emptied, and it could not have known:
    that fact lived in the dead process's `SensedBody` and nothing in `memory/` carried
    it. A `memory.deeds.DeedsLog` passed in here answers it from a file. Duck-typed and
    swallowing for `day.py`'s reason — a restart that failed on a deeds read would be a
    day lost to bookkeeping — and `None` leaves this function byte for byte what it was.

    What the line SAYS is the deeds log's decision, not this module's: which kinds, how
    many serials, and the wording all live in `DeedsLog.restart_line`, the same way
    §5.2's character budgets live in `MemoryStore` and not in the controller.
    """
    lines = ["[restart] the process running your body was killed and started again."]
    lines.append(f"You are {state.ticks_done} ticks into a {state.day_ticks}-tick day; "
                 f"{state.ticks_left} are left. The day is not longer for it.")
    if state.activity:
        lines.append(f"You were in the middle of {state.activity.get('name')} and it "
                     f"was cut off — nothing about it completed.")
    lines.append("Your cursor is empty, your bank box is closed and any popup you had "
                 "open is gone: you logged out and back in.")
    held = state.held_at_kill
    if held:
        lines.append(f"You were holding 0x{_int(held.get('serial')):08X} on the cursor "
                     f"when it happened; look for it in your pack or at your feet.")
    said = _deeds_line(deeds)
    if said:
        lines.append(f"Since this day started, {said}.")
    if state.goal_current:
        lines.append(f"[your goal] {state.goal_current}")
    return "\n".join(lines)


def _deeds_line(deeds: Any) -> str:
    """`DeedsLog.restart_line()`, or `""`. Never raises (see `restart_message`)."""
    if deeds is None:
        return ""
    fn = getattr(deeds, "restart_line", None)
    if not callable(fn):
        return ""
    try:
        return str(fn() or "")
    except Exception:  # noqa: BLE001 - a restart is not lost to a bookkeeping read
        return ""


# --- §8.2: what the restart is allowed to assume ---------------------------------------

#: The eight rows of §8.2's table, in the order they are checked. Named so that
#: `meta.json.b4.restart_check` and this module cannot drift apart.
CHECKS = ("identity", "world", "clock", "accounting", "senses", "goal", "orphans",
          "bridge")


def restart_check(
    state: ResumeState,
    *,
    player_serial: int | None,
    banked_obs: int,
    carried_obs: int,
    controller: Any,
    sensed: Any,
    goal_current: str | None,
    orphan_pids_alive: Any = (),
    bridge_log_text: str = "",
    map_loaded_marker: str = "map data loaded",
    expect_bridge: bool = True,
    pack_serials: Any = (),
    ground_serials: Any = (),
) -> dict:
    """§8.2's table, computed before the model is called at all.

    A failure here is a HARNESS failure — the day is recorded `restart_failed` and the
    model is not woken, because a day that restored the wrong character or a shorter
    clock would produce a verdict that is a lie rather than a result. Every argument is
    a value somebody else already read; nothing in here observes anything, so the same
    function judges a live restart and a canned one.

    `lost_on_cursor` (C8) rides along and is **not** a check: whether ServUO puts a
    cursor-held item in the pack or on the ground at logout has not been measured, so
    the honest thing is to record which of the two it was — or that it was neither.
    """
    rows: dict[str, dict] = {}

    rows["identity"] = _row(
        player_serial is not None and state.player_serial is not None
        and int(player_serial) == int(state.player_serial),
        f"logged in as 0x{_int(player_serial):08X}, staged 0x"
        f"{_int(state.player_serial):08X}")

    rows["world"] = _row(
        int(banked_obs) == int(state.banked) and int(carried_obs) == int(state.carried),
        f"banked {banked_obs} (was {state.banked}), "
        f"carried {carried_obs} (was {state.carried})")

    clock = getattr(controller, "clock", None)
    day_ticks = _int(getattr(clock, "day_ticks", 0))
    remaining = _int(getattr(clock, "remaining", lambda: 0)())
    rows["clock"] = _row(
        day_ticks == state.day_ticks and 0 < remaining <= state.ticks_left,
        f"{remaining} of {day_ticks} ticks left (snapshot said {state.ticks_left} of "
        f"{state.day_ticks})")

    totals = dict(getattr(getattr(controller, "loop", None), "reflex_totals", None) or {})
    accounting = {
        "deaths": (_int(getattr(getattr(controller, "board", None), "deaths", 0)),
                   len(state.deaths)),
        "kills": (_int(getattr(sensed, "kills", 0)), state.kills),
        "looted_gold": (_int(getattr(controller, "looted_gold", 0)), state.looted_gold),
        "spent_usd": (round(float(getattr(controller, "spent_usd", 0.0)), 6),
                      round(float(state.spent_usd), 6)),
        "reflex_fired": (sum(t.get("fired", 0) for t in totals.values()),
                         sum(t.get("fired", 0) for t in state.reflex_totals.values())),
        "reflex_held_ticks": (sum(t.get("ticks", 0) for t in totals.values()),
                              sum(t.get("ticks", 0)
                                  for t in state.reflex_totals.values())),
    }
    bad = {k: v for k, v in accounting.items() if v[0] != v[1]}
    rows["accounting"] = _row(not bad, "all six continue" if not bad
                              else f"did not continue: {bad}")

    bank = getattr(sensed, "bank", None)
    senses = {
        "held": getattr(sensed, "held", None) is None,
        "bank_closed": getattr(bank, "closed_reason", None) == RESTART_REASON,
        "popup": getattr(sensed, "popup", None) is None,
    }
    rows["senses"] = _row(all(senses.values()), senses)

    rows["goal"] = _row(
        (goal_current or None) == (state.goal_current or None),
        f"{(goal_current or '')[:60]!r} vs {(state.goal_current or '')[:60]!r}")

    alive = sorted(int(p) for p in (orphan_pids_alive or ()))
    rows["orphans"] = _row(not alive, f"still alive: {alive}" if alive
                           else "no pre-restart bridge is alive")

    # D12. `expect_bridge=False` is the mock, which has no bridge at all: `mock_day`
    # rebuilds its world in-process and `restage_warrior` is never called, so there is
    # no restart bridge log for the marker to be in. Recorded as `n/a` and PASSED,
    # because a row that fails on every mock rehearsal is a row nobody reads by the
    # third time — and §8.2 declares a failure here a harness defect that stops the day
    # before the model runs. Found by the first mock B4.
    if not expect_bridge:
        rows["bridge"] = _row(True, "n/a — this scenario has no bridge")
    else:
        rows["bridge"] = _row(map_loaded_marker in (bridge_log_text or ""),
                              f"{map_loaded_marker!r} in the restart's own bridge log")

    out: dict[str, Any] = {"checks": rows,
                           "passed": all(r["ok"] for r in rows.values()),
                           "failed": [k for k, r in rows.items() if not r["ok"]]}
    out["lost_on_cursor"] = _cursor_verdict(state, pack_serials, ground_serials)
    return out


def _row(ok: bool, detail: Any) -> dict:
    return {"ok": bool(ok), "detail": detail}


def _cursor_verdict(state: ResumeState, pack_serials: Any,
                    ground_serials: Any) -> dict | None:
    """C8. Where the item that was on the cursor ended up — or that nobody knows."""
    held = state.held_at_kill
    if not held:
        return None
    serial = _int(held.get("serial"))
    where = ("pack" if serial in {int(s) for s in (pack_serials or ())}
             else "ground" if serial in {int(s) for s in (ground_serials or ())}
             else None)
    return {"serial": f"0x{serial:08X}", "found": where, "lost": where is None}

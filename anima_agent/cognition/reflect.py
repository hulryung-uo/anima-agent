"""`Reflector` — L3's reflection: triggers, a background thread, a parser, a fallback.

PHASE2-IMPL §2. What this module is for, in one sentence: a day should be able to end
having written down something it did not know at the start, and the harness should be
able to say — mechanically, on the day, not in forensics months later — **who wrote
it.**

Four decisions from §2 shape everything below.

**It is not the day's conversation** (§2.1). Reflection is a separate session with no
tools and no MCP servers, text in and a JSON array out. Three reasons: the day's single
`query`/`receive_response` round trip must not get longer; a 16 KB journal must not
enter L2's window once a day; and a separate session has its own `session_id`, which
lands in `session:` of every lesson it writes.

**It never blocks the wake path** (§2.4). `maybe_reflect` claims a non-overlap guard,
snapshots its inputs *from files*, starts a daemon thread and returns — anima2's
`ThreadedCognition` (`../anima2/anima2/cognition.py:298-388`) and
`ReflectingCognition._start_reflection` (`:722-748`), same shape, same failure modes
already paid for. A round that arrives while one is in flight is **skipped and
counted**: anima2 skipped silently and could not afterwards answer "why did reflection
run less than we thought?".

**The fallback is not silent** (§2.5). A parse failure or a dead producer falls back to
`HeuristicFallback`, and everything it writes carries `author: reflect-fallback`. That
one field is the whole structural answer to anima2 audit item 8
(`../anima2/docs/AUDIT-2026-07-29.md:119-121`), and `scripts/classify.py`'s check (m)
turns it into a day-level verdict without anybody reading a file.

**A failure costs a reflection, never a day** (§2.4 rule 4). Every exception inside the
worker is swallowed into `errors`. Reflection ending a day would be a harness defect
wearing a model result's clothes.

Wiring, for the tasks that own the files this one may not touch:

    reflector = Reflector(store, producer, log=log, run_id=log.run_id, enabled=...)
    # in the wake path, right after `day.await_wake()` returned an event:
    reflector.maybe_reflect(event.kind, snapshot_of(day))
    # per tool call, so triggers 3 and 4 see what one call did (see `note_call`):
    reflector.note_call(row)
    # at the end, and this one waits:
    meta["reflect"] = reflector.end_of_day(snapshot_of(day))
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from ..memory.store import MemoryStore

# --- §2.2's table, as constants -------------------------------------------------------

#: Trigger 3. A single tool call that raises `judge_value_after` by this much is one
#: bank round trip's worth (B1 d2's first deposit was 358, d3's lots 500-800;
#: `RUNS.md:1229-1231`). **Increases only** (§13 C10): B1 d1 pulled 1095 back OUT of the
#: box to merge it, so an absolute-value rule would have called that withdrawal a trade
#: and reflected twice on one deposit (`RUNS.md:1114-1118`).
BIG_TRADE_GOLD = 500

#: Trigger 4's threshold. B1 d5 earned 18 points in a day (`stuck` x4 + `survive` +
#: NOTHING LANDS, `RUNS.md:1330-1351`), so 12 buys one or two extra reflections on a bad
#: day and about one on a quiet one. The design intent is 2-4 a day and the ACTUAL
#: number is `meta.json`'s `reflect.fired`, not this constant.
IMPORTANCE_THRESHOLD = 12

#: §2.2's scoring table. The harness scores these; the model never sees the number.
IMPORTANCE = {
    "kill": 1,
    "reflex": 3,
    "alarm": 3,
    "bad_outcome": 2,
    "loop": 5,
    "death": 12,
}

#: Trigger 5: 150 ticks = 60s at 0.4s/tick. anima2's `min_new_episodes`
#: (`cognition.py:677`) in the unit we actually have. `day_over` ignores it — the
#: journal is only ever complete once.
MIN_GAP_TICKS = 150

#: §2.4: how long the end of a day waits for its last reflection. A daemon thread dies
#: with the process, and the lesson it was about to write is exactly what B6 measures.
REFLECT_JOIN_S = 120.0

#: The alarm name `LoopWatcher` raises (`watchers/repetition.py:40`). Worth 5 rather
#: than a watcher's 3 because it is the only alarm that says the model is not making
#: any new decision at all.
LOOP_ALARM = "!stalled"

#: §9.2's `ok`-adjacent set, but for importance: an outcome that says the world said no.
BAD_OUTCOMES = frozenset({"blocked", "timeout", "no_offer", "bounced"})

#: §2.3: 0-3 lessons, 0-3 lines in `places.md`/`people.md`.
MAX_LESSONS = 3
MAX_FACTS = 3

#: §2.3: the top-8 of `lessons/`, which `search("")` returns most-recent-first.
TOP_LESSONS = 8

#: What one reflection may read of the journal. §1.2 caps a day's journal at 16 KB and
#: this is the same number: a reflection reads *the day*, and truncating it would make
#: "the model did not mention the afternoon" ambiguous between two explanations.
JOURNAL_MAX_BYTES = 16 * 1024

#: `where` values the output contract allows, mapped onto `MemoryStore.write`'s kinds.
WHERE = {"lesson": "lesson", "lessons": "lesson", "place": "place", "places": "place",
         "person": "person", "people": "person"}


# --- what a producer is ---------------------------------------------------------------


@dataclass(frozen=True)
class ProducerReply:
    """One L3 round trip. `text` is raw — §2.5 logs it before anything parses it."""

    text: str = ""
    session_id: str = ""
    model: str = ""
    effort: str = ""
    cost_usd: float = 0.0


class ReflectionProducer(Protocol):
    """Text in, text out. Deliberately the narrowest surface that can be faked.

    `tests/test_reflect_does_not_block.py` measures the wake path against a producer
    that sleeps 200 ms; that test is only worth anything if the fake and the real one
    enter the `Reflector` through the same door, so the door is one method.
    """

    def reflect(self, system: str, user: str) -> ProducerReply | str:
        ...


@dataclass(frozen=True)
class Insight:
    """One parsed item of the output array (§2.3), before anything is written."""

    where: str
    text: str
    evidence: str


# --- what the day looks like from here ------------------------------------------------


@dataclass(frozen=True)
class ReflectSnapshot:
    """The day's counters at one instant — cumulative, so the `Reflector` diffs them.

    A frozen dataclass of plain numbers, and not the `DayController`: §2.4 rule 2 is
    that nothing living crosses into the worker thread. anima2 had to defend that with
    `replace(ctx, memory=dict(...))` (`cognition.py:342-349`); here the day hands over
    a copy by construction.
    """

    tick: int = 0
    deaths: int = 0
    kills: int = 0
    banked: int = 0
    running_max: int = 0
    carried: int = 0
    reflex_fired: int = 0
    #: Every alarm raised so far, by name, in order. Cumulative like the rest.
    alarms: tuple[str, ...] = ()
    #: What the alarms actually SAID — the meta block quotes these for the prompt.
    alarm_lines: tuple[str, ...] = ()
    #: `{reflex name: times fired}`, for the meta block's firing table.
    reflex_table: dict[str, int] = field(default_factory=dict)
    wakes: int = 0
    spent_usd: float = 0.0


def snapshot_of(day: Any) -> ReflectSnapshot:
    """Read a `DayController` into a `ReflectSnapshot`. Duck-typed, never raises.

    Duck-typed on purpose: `controller/day.py` belongs to another task, and the day
    already publishes all of this through `board`, `clock` and `loop.reflex_totals`.
    A reflector that needed a new attribute on the controller would be a reflector that
    could not be tested without one.
    """
    def _int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    board = getattr(day, "board", None)
    loop = getattr(day, "loop", None)
    clock = getattr(day, "clock", None)

    alarms = []
    lines = []
    try:
        for alarm in board.all_alarms():
            alarms.append(str(getattr(alarm, "name", "") or ""))
            line = getattr(alarm, "line", None)
            lines.append(str(line() if callable(line) else (line or "")))
    except Exception:  # noqa: BLE001 - a snapshot is a reading, never a failure
        pass

    table: dict[str, int] = {}
    try:
        for name, totals in (getattr(loop, "reflex_totals", {}) or {}).items():
            table[str(name)] = _int(totals.get("fired"))
    except Exception:  # noqa: BLE001
        table = {}

    tick = _int(getattr(clock, "tick", 0)) if clock is not None else _int(
        getattr(day, "tick", 0))
    return ReflectSnapshot(
        tick=tick,
        deaths=_int(getattr(board, "deaths", 0)),
        kills=_kills(day, loop),
        banked=_int(getattr(day, "banked", 0)),
        running_max=_int(getattr(day, "running_max", 0)),
        carried=_int(getattr(day, "carried", 0)),
        reflex_fired=sum(table.values()),
        alarms=tuple(alarms),
        alarm_lines=tuple(lines),
        reflex_table=table,
        wakes=_int(getattr(day, "wakes", 0)),
        spent_usd=float(getattr(day, "spent_usd", 0.0) or 0.0),
    )


def _kills(day: Any, loop: Any) -> int:
    """`day_status().kills` if there is one, else `loop.sensed.kills` (`day.py:952`)."""
    status = getattr(day, "day_status", None)
    if callable(status):
        try:
            return int(getattr(status(), "kills", 0) or 0)
        except Exception:  # noqa: BLE001 - a reading, never a failure
            pass
    try:
        return int(getattr(getattr(loop, "sensed", None), "kills", 0) or 0)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        return 0


@dataclass(frozen=True)
class ReflectWindow:
    """Everything one reflection reads, already copied out of the live world (§2.4 r2).

    Strings and ints, no references. The worker thread can be slow, the day can move
    under it, and nothing it holds will change while it thinks.
    """

    why: str
    tick: int
    journal: str = ""
    journal_lines: int = 0
    goals: str = ""
    lessons: tuple[str, ...] = ()
    meta: str = ""

    def in_bytes(self) -> int:
        return len(self.prompt().encode("utf-8"))

    def prompt(self) -> str:
        """§2.3's four inputs, in the order a reader would want them."""
        parts = [f"[why] {self.why} at tick {self.tick}", f"[day]\n{self.meta}"]
        if self.goals.strip():
            parts.append(f"[goals.md]\n{self.goals.strip()}")
        if self.lessons:
            parts.append("[what you have written before]\n"
                         + "\n".join(f"- {line}" for line in self.lessons))
        parts.append(f"[journal since your last reflection: {self.journal_lines} lines]\n"
                     + (self.journal.strip() or "(nothing new)"))
        return "\n\n".join(parts)


# --- the prompt (§2.3) ----------------------------------------------------------------

SYSTEM = """\
You are the part of a character that thinks after the fact.

You are shown what happened to you since you last stopped to think: the day's numbers,
the goal you set yourself, the things you have written down before, and your journal.
Write down what you now know that you did not know before.

Answer with a JSON array and nothing else. Each item is an object:

  {"where": "lesson", "text": "...", "evidence": "..."}

- "where" is "lesson" (something you learned), "place" (a location worth keeping) or
  "person" (someone worth keeping).
- "text" is ONE sentence, at most 600 characters, in your own voice.
- "evidence" is the thing you actually saw that makes it true — quote the line. An item
  with no evidence is thrown away, so do not write one.

At most three lessons and three places or people. Fewer is normal; an empty array [] is
the right answer to a day that taught you nothing. Do not repeat something already in
the list of what you have written before. Do not write down your goal — that is not
yours to set here. Do not write rules for yourself about what to do next; write what
happened and what it means.\
"""


# --- the parser (§2.3) ----------------------------------------------------------------

_ARRAY = re.compile(r"\[.*\]", re.DOTALL)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


def parse_items(text: str) -> list | None:
    """The first JSON array in the reply, or `None` when there was no array at all.

    anima2 `_parse_insights` (`../anima2/anima2/cognition.py:795-807`): same extraction
    — strip thinking, find the first `[...]`, `json.loads`, tolerate prose and code
    fences around it. The item filter differs because our contract's items are objects
    rather than strings, and §2.3 says why we parse rather than ask for structured
    output: this session has no tools and no MCP, and a parse failure has to be able to
    reach the fallback path instead of erroring inside the SDK.

    **`None` and `[]` are different answers and the caller depends on it.** anima2
    wrote `insights or self._fall_back(...)`, which makes them the same; here `[]` is
    §2.3's "a day that taught you nothing", which is a real and expected reply, and
    `None` is "the model did not answer in the contract". Merging them would make
    `reflect.fallbacks` — and therefore check (m) — fire on every quiet day, at which
    point the one signal §2.5 built to catch a heuristic writing the day's lessons
    would be firing mostly on days where nothing was wrong.
    """
    body = _THINK.sub("", str(text or "")).strip()
    match = _ARRAY.search(body)
    if not match:
        return None
    try:
        array = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return array if isinstance(array, list) else None


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _select(items: list) -> tuple[list[Insight], dict[str, int]]:
    """§2.3's contract applied to parsed items: shape, evidence, then the caps.

    Every rejection is a counter rather than a silence. §2.3 says an item with no
    evidence is thrown away and that the number thrown away lives in
    `reflection.jsonl`; the same argument covers an item with an unknown `where` and an
    item past the cap, which is why there are three counters and not one — "three items
    were dropped" and "three items had no evidence" are different findings, and only
    the second one is about §12 R1.

    A free function because it holds no state: the counts it returns belong to the
    round, and the `Reflector` adds them to its totals under its own lock.
    """
    out: list[Insight] = []
    drops = {"no_evidence": 0, "over_cap": 0, "bad_where": 0}
    lessons = facts = 0
    for item in items:
        if not isinstance(item, dict):
            drops["bad_where"] += 1
            continue
        where = WHERE.get(_clean(item.get("where")).lower())
        text = _clean(item.get("text"))
        evidence = _clean(item.get("evidence"))
        if where is None or not text:
            drops["bad_where"] += 1
            continue
        if not evidence:
            # §1.3 and §2.3, one rule and one code path: a lesson with no evidence
            # cannot be told apart from the model reinventing its own procedure
            # (§12 R1), so it does not get written and it does get counted.
            drops["no_evidence"] += 1
            continue
        if where == "lesson":
            if lessons >= MAX_LESSONS:
                drops["over_cap"] += 1
                continue
            lessons += 1
        else:
            if facts >= MAX_FACTS:
                drops["over_cap"] += 1
                continue
            facts += 1
        out.append(Insight(where, text, evidence))
    return out, drops


# --- the fallback (§2.5 (3)) ----------------------------------------------------------


class HeuristicFallback:
    """What gets written when the model did not write anything (§2.5 (3)).

    anima2's `HeuristicReflection` (`cognition.py:400-430`) is the shape: aggregate the
    numbers, name the worst thing, say something rather than nothing. The difference is
    the point of this whole module — every line it produces is stamped
    `author: reflect-fallback`, so a day that ran on this instead of on the model is
    visible in the files, in `reflection.jsonl`, and in `classify.py`'s check (m),
    without anybody diffing prose against a template.

    Its `evidence` is the harness's own reading, quoted as such. That keeps §1.3's rule
    ("evidence is what you saw") true rather than merely satisfied: a fallback lesson
    says, in its own frontmatter, that the day's counters are all it saw.
    """

    def insights(self, window: ReflectWindow, snapshot: ReflectSnapshot) -> list[Insight]:
        stamp = (f"harness counters at tick {snapshot.tick}: banked {snapshot.banked}, "
                 f"kills {snapshot.kills}, deaths {snapshot.deaths}")
        out: list[Insight] = []
        if snapshot.deaths:
            out.append(Insight(
                "lesson",
                f"I died {snapshot.deaths} time(s) today and banked {snapshot.banked} "
                f"gold; whatever I was doing when it happened is worth not repeating.",
                stamp))
        loops = [line for line in snapshot.alarm_lines if LOOP_ALARM in line]
        if loops:
            out.append(Insight(
                "lesson",
                f"I repeated myself today: {_clean(loops[-1])[:200]}",
                f"watcher alarm, {len(loops)} time(s); {stamp}"))
        stuck = [line for line in snapshot.alarm_lines
                 if "NOTHING LANDS" in line or "NO PROGRESS" in line]
        if stuck and len(out) < MAX_LESSONS:
            out.append(Insight(
                "lesson",
                f"A stretch of today went nowhere: {_clean(stuck[-1])[:200]}",
                stamp))
        if not out:
            out.append(Insight(
                "lesson",
                f"A day of {snapshot.kills} kill(s) and {snapshot.banked} gold banked "
                f"over {snapshot.tick} ticks, with nothing that stopped me.",
                stamp))
        return out[:MAX_LESSONS]


# --- the real producer (§2.1) ---------------------------------------------------------


class ClaudeReflectionProducer:
    """One `ClaudeSDKClient` session per reflection: no tools, no MCP, text in, text out.

    §2.1's three reasons for a separate session are all structural, and this class is
    where two of them become code: `tools=[]` and `mcp_servers={}` mean the 16 KB
    journal cannot enter L2's window, and a fresh client means a `session_id` of its
    own for `session:` in every lesson written from it.

    `setting_sources=[]` matches `llm/claude_sdk.py:220` — a reflection that quietly
    loaded a `CLAUDE.md` would be reading an instruction nobody registered as an input.
    """

    def __init__(self, model: str = "claude-opus-5", effort: str = "high",
                 cli_path: str | None = None, max_budget_usd: float = 0.50) -> None:
        self.model = model
        self.effort = effort
        self.cli_path = cli_path
        self.max_budget_usd = max_budget_usd

    def reflect(self, system: str, user: str) -> ProducerReply:
        import anyio

        return anyio.run(self._reflect, system, user)

    async def _reflect(self, system: str, user: str) -> ProducerReply:
        from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

        options = ClaudeAgentOptions(
            model=self.model,
            effort=self.effort,
            system_prompt=system,
            tools=[],
            mcp_servers={},
            allowed_tools=[],
            permission_mode="dontAsk",
            setting_sources=[],
            strict_mcp_config=True,
            max_turns=1,
            max_budget_usd=self.max_budget_usd,
            **({"cli_path": self.cli_path} if self.cli_path else {}),
        )
        chunks: list[str] = []
        session_id = ""
        cost = 0.0
        async with ClaudeSDKClient(options=options) as client:
            await client.query(user)
            async for message in client.receive_response():
                session_id = str(getattr(message, "session_id", "") or session_id)
                value = getattr(message, "total_cost_usd", None)
                if value is not None:
                    cost = float(value)
                for block in getattr(message, "content", None) or ():
                    text = getattr(block, "text", None)
                    if isinstance(text, str):
                        chunks.append(text)
        return ProducerReply(text="".join(chunks), session_id=session_id,
                             model=self.model, effort=self.effort, cost_usd=cost)


# --- the reflector --------------------------------------------------------------------


class Reflector:
    """§2's triggers and §2.4's execution model, around one `MemoryStore`.

    §11's contract says this task touches the store through `write(..., author=...)`
    and nothing else; `note`/`cleanup`/`search`/`journal_text` are the read and the
    bookkeeping sides of the same four surfaces, and no file under `memory/` is opened
    here directly.
    """

    def __init__(
        self,
        store: MemoryStore,
        producer: Any = None,
        *,
        log: Any = None,
        log_path: str | Path | None = None,
        run_id: str = "",
        model: str = "claude-opus-5",
        effort: str = "high",
        enabled: bool = True,
        cost_fn: Callable[[float], Any] | None = None,
        clock: Callable[[], int] | None = None,
        min_gap_ticks: int = MIN_GAP_TICKS,
        importance_threshold: int = IMPORTANCE_THRESHOLD,
        big_trade_gold: int = BIG_TRADE_GOLD,
        join_s: float = REFLECT_JOIN_S,
        fallback: Any = None,
    ) -> None:
        self.store = store
        self.producer = producer
        #: §2.4 / §13 C20. `--memory none` turns reflection off with the memory it would
        #: write to: a control arm that paid L3's bill and threw the output away would
        #: put the cost difference on the wrong side of B6.
        self.enabled = bool(enabled)
        self.run_id = run_id or getattr(store, "run_id", "")
        self.model = model
        self.effort = effort
        self.cost_fn = cost_fn
        self.min_gap_ticks = int(min_gap_ticks)
        self.importance_threshold = int(importance_threshold)
        self.big_trade_gold = int(big_trade_gold)
        self.join_s = float(join_s)
        self.fallback = fallback if fallback is not None else HeuristicFallback()
        self._clock = clock

        path = log_path
        if path is None and log is not None and hasattr(log, "path"):
            path = log.path("reflection.jsonl")
        self.log_path = Path(path) if path is not None else None
        self.rows: list[dict] = []

        # --- §2.4's non-overlap guard, anima2's `_busy`/`_idle` pair verbatim -------
        self._lock = threading.Lock()
        self._busy = False
        self._idle = threading.Event()
        self._idle.set()
        self._io_lock = threading.Lock()

        # --- what the triggers count ------------------------------------------------
        self._seen: ReflectSnapshot | None = None
        self._importance = 0
        self._big_trade = False
        self._death = False
        self._last_tick = 0
        self._last_judge: int | None = None
        self._journal_offset = 0

        # --- what `meta.json` reports (§2.2, §2.4, §2.5) ----------------------------
        self.fired = 0
        self.skipped = 0
        self.errors = 0
        self.fallbacks = 0
        self.parsed = 0
        self.written: list[dict] = []
        self.dropped_no_evidence = 0
        self.dropped_over_cap = 0
        self.dropped_bad_where = 0
        self.rejected_duplicate = 0
        self.refused: list[str] = []
        self.calls_seen = 0
        self.cost_usd = 0.0
        self.wall_s = 0.0
        self.waited_s = 0.0
        self.joined: bool | None = None
        self.reasons: dict[str, int] = {}
        self.cleanup_result: dict[str, Any] = {}

    # -- what the day feeds in ------------------------------------------------------

    def note_call(self, row: dict) -> None:
        """One `tool_calls.jsonl` row, for the two triggers a wake cannot see.

        Trigger 3 is defined per TOOL CALL (§2.2), and a wake usually contains several;
        reading the day's banked total between two wakes would merge a deposit and a
        withdrawal into one number and call the pair a trade. Trigger 4's `bad_outcome`
        term has the same problem in the other direction — it is a count of calls.

        This is the one input that needs wiring outside this module. When it is not
        wired, `meta.json`'s `reflect.calls_seen` is 0 and the two terms are visibly
        absent rather than quietly zero.
        """
        if not self.enabled or not isinstance(row, dict):
            return
        with self._lock:
            self.calls_seen += 1
            kind = str(row.get("outcome_kind") or "")
            if kind in BAD_OUTCOMES:
                self._importance += IMPORTANCE["bad_outcome"]
            value = row.get("judge_value_after")
            if isinstance(value, bool) or not isinstance(value, int):
                return
            previous = self._last_judge
            self._last_judge = value
            if previous is not None and value - previous >= self.big_trade_gold:
                self._big_trade = True

    def _fold(self, snapshot: ReflectSnapshot) -> None:
        """Diff the cumulative counters into importance. Caller holds `_lock`."""
        before = self._seen
        self._seen = snapshot
        if before is None:
            # Nothing to diff against yet. `_last_tick` stays 0 rather than taking this
            # snapshot's tick: trigger 5 measures from the last REFLECTION, and a
            # reflector built halfway through a day has not had one.
            return
        self._importance += max(0, snapshot.kills - before.kills) * IMPORTANCE["kill"]
        self._importance += (max(0, snapshot.reflex_fired - before.reflex_fired)
                             * IMPORTANCE["reflex"])
        fresh = snapshot.alarms[len(before.alarms):]
        for name in fresh:
            self._importance += (IMPORTANCE["loop"] if name == LOOP_ALARM
                                 else IMPORTANCE["alarm"])
        died = max(0, snapshot.deaths - before.deaths)
        if died:
            self._death = True
            self._importance += died * IMPORTANCE["death"]

    # -- §2.2's five triggers -------------------------------------------------------

    def _due(self, why: str, snapshot: ReflectSnapshot) -> str | None:
        """Which trigger fires, or `None`. Caller holds `_lock`.

        Order is the table's: the end of the day first because it is unconditional and
        exempt from the gap, then death, then the trade, then the accumulator. Death
        before importance is what §2.2 means by "does not fire twice with trigger 2" —
        the same event feeds both, and the one that names it wins.
        """
        if str(why) == "day_over":
            return "day_over"
        if snapshot.tick - self._last_tick < self.min_gap_ticks:
            return None
        if self._death:
            return "death"
        if self._big_trade:
            return "big_trade"
        if self._importance >= self.importance_threshold:
            return "importance"
        return None

    # -- §2.4's execution model -----------------------------------------------------

    def maybe_reflect(self, why: str, snapshot: Any = None) -> bool:
        """Called from the day's wake path. **Never blocks.** Returns whether it started.

        The order — fold, decide, claim, snapshot, spawn — is the order §2.4 gives, and
        each step is where it is for a reason. Folding first means a round that gets
        skipped still counted its events, so the next one is due sooner rather than
        having lost them. Deciding before checking the guard is what makes `skipped`
        mean "a reflection was due and did not happen" rather than "we looked".
        """
        if not self.enabled:
            return False
        snap = snapshot if isinstance(snapshot, ReflectSnapshot) else (
            snapshot_of(snapshot) if snapshot is not None else ReflectSnapshot(
                tick=self._tick()))
        with self._lock:
            self._fold(snap)
            reason = self._due(str(why or ""), snap)
            if reason is None:
                return False
            if self._busy:
                # §2.4 rule 1: skipped, and counted. anima2 skipped silently, and the
                # question "why did reflection run less than we expected?" then had no
                # answer at all.
                self.skipped += 1
                return False
            self._busy = True
            self._idle.clear()
            self.fired += 1
            self.reasons[reason] = self.reasons.get(reason, 0) + 1
            self._last_tick = snap.tick
            self._importance = 0
            self._big_trade = False
            self._death = False
        # Outside the guard, and that is deliberate. `_snapshot_inputs` reaches the
        # store, which takes `memory.store._WRITE_LOCK`; the worker thread takes that
        # lock first and this object's lock second, so holding both here in the other
        # order would be a lock-order inversion between the wake path and reflection —
        # the one deadlock this design could actually have. `_busy` is already claimed,
        # so nothing else can be inside this call anyway.
        window = self._snapshot_inputs(reason, snap)
        try:
            threading.Thread(target=self._work, args=(window, snap), daemon=True,
                             name=f"reflect-{reason}").start()
        except RuntimeError:  # spawn failed: `_work`'s release will never run.
            with self._lock:
                self._busy = False
                self._idle.set()
                self.errors += 1
            self._row(window, ProducerReply(), error="thread spawn failed")
            return False
        return True

    def _snapshot_inputs(self, why: str, snapshot: ReflectSnapshot) -> ReflectWindow:
        """§2.4 rule 2: read the files, hand over strings. Called with `_busy` claimed.

        Runs on the CALLER's thread, which is the wake path — so it is four small file
        reads and no model call, and `test_reflect_does_not_block.py` is what keeps that
        true. Journal position is advanced here rather than in the worker: a round that
        was snapshotted has consumed its lines whatever the model then does with them,
        and a worker that failed must not make the next reflection re-read the day.
        """
        lines = self.store.journal_text().splitlines()
        fresh = lines[self._journal_offset:]
        self._journal_offset = len(lines)
        journal = "\n".join(fresh)
        if len(journal.encode("utf-8")) > JOURNAL_MAX_BYTES:
            journal = journal.encode("utf-8")[-JOURNAL_MAX_BYTES:].decode(
                "utf-8", "ignore")
        goals = ""
        try:
            goals = (self.store.root / "goals.md").read_text(encoding="utf-8")
        except OSError:  # pragma: no cover - a missing goals.md is an empty one
            goals = ""
        try:
            lessons = tuple(hit.line() for hit in
                            self.store.search("", TOP_LESSONS, why="reflect"))
        except Exception:  # noqa: BLE001 - reflection reads what it can
            lessons = ()
        return ReflectWindow(why=why, tick=snapshot.tick, journal=journal,
                             journal_lines=len(fresh), goals=goals, lessons=lessons,
                             meta=_meta_block(snapshot))

    def _work(self, window: ReflectWindow, snapshot: ReflectSnapshot) -> None:
        """The daemon thread. Everything here is inside one try (§2.4 rule 4)."""
        started = time.time()
        reply = ProducerReply()
        error: str | None = None
        try:
            reply, fallback, insights, drops = self._produce(window, snapshot)
            self._commit(window, reply, insights, fallback, time.time() - started,
                         drops)
            if window.why == "day_over":
                # §2.6: tidying is the tail of the day's last reflection, on this same
                # thread, so that a merge and the write it merges cannot interleave.
                self.cleanup_result = self.store.cleanup()
        except Exception as exc:  # noqa: BLE001 - §2.4 rule 4
            error = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self.errors += 1
            self._row(window, reply, error=error, wall_s=time.time() - started)
        finally:
            with self._lock:
                self._busy = False
                self._idle.set()

    def _produce(self, window: ReflectWindow, snapshot: ReflectSnapshot
                 ) -> tuple[ProducerReply, str, list[Insight], dict[str, int]]:
        """Ask the producer; fall back on anything that means "no usable answer".

        Three ways to end up on the heuristic and all three are counted the same:
        there is no producer, it raised, or what came back did not parse into a single
        usable item. anima2's `LLMReflection.reflect` (`cognition.py:465-480`) makes
        the same three into one `_fall_back` call, and the reason to keep them merged
        is that the OUTPUT is what matters — `author: reflect-fallback` on the file.

        The drop counts belong to the ROUND and are returned rather than accumulated,
        because §2.5's row says what this reflection lost and a running total in the
        row would make every line after the first one unreadable.
        """
        if self.producer is None:
            return (ProducerReply(), "no producer",
                    self.fallback.insights(window, snapshot), {})
        try:
            raw = self.producer.reflect(SYSTEM, window.prompt())
        except Exception as exc:  # noqa: BLE001 - a flaky producer is a fallback
            return (ProducerReply(model=self.model, effort=self.effort),
                    type(exc).__name__, self.fallback.insights(window, snapshot), {})
        reply = raw if isinstance(raw, ProducerReply) else ProducerReply(
            text=str(raw or ""), model=self.model, effort=self.effort)
        array = parse_items(reply.text)
        if array is None:
            return (reply, "unparseable reply",
                    self.fallback.insights(window, snapshot), {})
        # An array that parsed is the model's answer, even when nothing in it survived
        # §2.3's rules. The drop counters say what happened to it, and falling back
        # here would put `author: reflect-fallback` on a day the model DID answer —
        # which is check (m) accusing the memory layer of a model result, the exact
        # misattribution §12's checklist exists to prevent.
        insights, drops = _select(array)
        return reply, "", insights, drops

    def _commit(self, window: ReflectWindow, reply: ProducerReply,
                insights: list[Insight], fallback: str, wall_s: float,
                drops: dict[str, int]) -> None:
        """Write what survived, through `write(..., author=...)` and nothing else."""
        author = "reflect-fallback" if fallback else "reflect"
        if fallback:
            with self._lock:
                self.fallbacks += 1
        written: list[dict] = []
        duplicates = 0
        refused: list[str] = []
        for insight in insights:
            result = self.store.write(insight.where, insight.text, insight.evidence,
                                      author=author)
            if result.ok:
                written.append({"path": result.path, "author": author,
                                "where": insight.where})
                # §9.1's `op` vocabulary: `remember` is the tool's row and
                # `reflect_write` is L3's, and `memory.jsonl` has to be able to say
                # which of the two put a file there without opening the file.
                self.store.note("reflect_write", path=result.path, author=author,
                                bytes=len(insight.text.encode("utf-8")))
            elif result.reason == "duplicate":
                duplicates += 1
            else:
                refused.append(str(result.reason or "refused"))
        with self._lock:
            self.parsed += len(insights)
            self.written.extend(written)
            self.rejected_duplicate += duplicates
            self.refused.extend(refused)
            self.dropped_no_evidence += drops.get("no_evidence", 0)
            self.dropped_over_cap += drops.get("over_cap", 0)
            self.dropped_bad_where += drops.get("bad_where", 0)
            self.cost_usd += float(reply.cost_usd or 0.0)
            self.wall_s += wall_s
        if reply.cost_usd and self.cost_fn is not None:
            # §12 R8: L3's bill belongs inside the day's ladder, or the day's cap is a
            # sentence about a number that is not the total.
            try:
                self.cost_fn(float(reply.cost_usd))
            except Exception:  # noqa: BLE001 - a cost sink must not fail a reflection
                pass
        self._row(window, reply, insights=insights, written=written,
                  duplicates=duplicates, refused=refused, fallback=fallback,
                  wall_s=wall_s, drops=drops)

    # -- §2.5 (2): one row per round trip, `out_raw` and all ------------------------

    def _row(self, window: ReflectWindow, reply: ProducerReply, *,
             insights: list[Insight] | None = None,
             written: list[dict] | None = None, duplicates: int = 0,
             refused: list[str] | None = None, fallback: str = "",
             wall_s: float = 0.0, error: str | None = None,
             drops: dict[str, int] | None = None) -> dict:
        """§2.5's row. `out_raw` is written whole and before anything interprets it.

        The reason for keeping the raw reply is stated in §2.5 and worth repeating
        where the code is: the commonest shape of "the insight never reached lessons"
        is a model that said something usable and a parser that did not take it, and
        that difference is invisible in every other file we write.
        """
        row = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
            "run_id": self.run_id,
            "tick": window.tick,
            "why": window.why,
            "session_id": reply.session_id or None,
            "model": reply.model or self.model,
            "effort": reply.effort or self.effort,
            "in_bytes": window.in_bytes(),
            "in_journal_lines": window.journal_lines,
            "out_raw": reply.text,
            "parsed": len(insights or ()),
            "dropped_no_evidence": (drops or {}).get("no_evidence", 0),
            "dropped_over_cap": (drops or {}).get("over_cap", 0),
            "dropped_bad_where": (drops or {}).get("bad_where", 0),
            "written": list(written or ()),
            "rejected_duplicate": duplicates,
            "refused": list(refused or ()),
            "fallback": bool(fallback),
            "fallback_why": fallback or None,
            "wall_s": round(wall_s, 3),
            "cost_usd": round(float(reply.cost_usd or 0.0), 6),
            "error": error,
        }
        self.rows.append(row)
        if self.log_path is not None:
            line = json.dumps(row, default=str, ensure_ascii=False)
            with self._io_lock:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        return row

    # -- joining (§2.4's last paragraph) --------------------------------------------

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Block until nothing is in flight. Never called from `maybe_reflect`."""
        return self._idle.wait(self.join_s if timeout is None else timeout)

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy

    def end_of_day(self, snapshot: Any = None) -> dict[str, Any]:
        """Trigger 1, and the one reflection the day waits for. Returns `meta.reflect`.

        §2.4: a daemon thread dies with the process, so not waiting here would throw
        away the one reflection that read the whole journal — and that lesson is
        precisely what B6 measures the next day. How long we waited goes in
        `meta.json`, because "we waited and it finished" and "we waited 120 seconds and
        it did not" are different findings and one number tells them apart.
        """
        if not self.enabled:
            return self.meta()
        started = time.time()
        # Wait for whatever is in flight BEFORE firing, which §2.4 does not spell out
        # and the two rules it does spell out require together: non-overlap would skip
        # trigger 1 outright if a mid-afternoon round were still running, and trigger 1
        # is the one reflection that must never be skipped — it is the only one that
        # reads a finished journal, and what it writes is what B6 measures tomorrow.
        # A skip here would be silent in exactly the way §2.4 rule 1 objects to.
        self.wait_idle()
        self.maybe_reflect("day_over", snapshot)
        self.joined = self.wait_idle()
        self.waited_s = round(time.time() - started, 3)
        return self.meta()

    # -- what `meta.json` gets (§2.2, §2.4, §2.5, §8.5) -----------------------------

    def meta(self) -> dict[str, Any]:
        """`meta.json`'s `reflect` block. Check (m) reads `enabled` and `fallbacks`."""
        with self._lock:
            return {
                "enabled": self.enabled,
                "model": self.model,
                "effort": self.effort,
                "producer": type(self.producer).__name__ if self.producer else None,
                "fired": self.fired,
                "skipped": self.skipped,
                "errors": self.errors,
                "fallbacks": self.fallbacks,
                "reasons": dict(self.reasons),
                "parsed": self.parsed,
                "written": len(self.written),
                "lessons_written": sum(1 for w in self.written
                                       if w.get("where") == "lesson"),
                "dropped_no_evidence": self.dropped_no_evidence,
                "dropped_over_cap": self.dropped_over_cap,
                "dropped_bad_where": self.dropped_bad_where,
                "rejected_duplicate": self.rejected_duplicate,
                "refused": list(self.refused),
                "calls_seen": self.calls_seen,
                "cost_usd": round(self.cost_usd, 6),
                "wall_s": round(self.wall_s, 3),
                "waited_s": self.waited_s,
                "joined": self.joined,
                "cleanup": dict(self.cleanup_result),
                "thresholds": {"importance": self.importance_threshold,
                               "big_trade_gold": self.big_trade_gold,
                               "min_gap_ticks": self.min_gap_ticks},
            }

    def _tick(self) -> int:
        if self._clock is None:
            return self._seen.tick if self._seen else 0
        try:
            return int(self._clock())
        except Exception:  # pragma: no cover - a broken clock is not a failed round
            return 0


def _meta_block(snapshot: ReflectSnapshot) -> str:
    """§2.3's "meta summary": ticks, banked, deaths, kills, reflexes, alarms.

    Written as sentences rather than as a dict because it goes to a model with no tools
    — there is nothing here for it to parse, and a line it can read is a line it can
    quote back as evidence.
    """
    fired = ", ".join(f"{name} x{n}" for name, n in sorted(snapshot.reflex_table.items())
                      if n) or "nothing fired"
    lines = [
        f"tick {snapshot.tick}, {snapshot.wakes} wake(s)",
        f"banked {snapshot.banked} (highest {snapshot.running_max}), "
        f"carrying {snapshot.carried}",
        f"{snapshot.kills} kill(s), {snapshot.deaths} death(s)",
        f"reflexes: {fired}",
    ]
    if snapshot.alarm_lines:
        lines.append("alarms: " + "; ".join(_clean(line) for line in
                                            snapshot.alarm_lines[-6:]))
    return "\n".join(lines)

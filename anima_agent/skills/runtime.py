"""The sandbox a skill runs in: the namespace, the caps, and the return format (§2.2-§2.6).

Everything here is about a skill that has already passed `check.py`. The threat this
module answers is not "arbitrary code on this machine" — that one belongs to authoring
time and is answered by a git worktree and the SDK's own sandbox (§2.5). The threat
here is **a registered skill acting in the world without end**, and an OS boundary does
not touch it at all. So the boundary is this: a namespace with nothing in it but the
tools, an empty `__builtins__`, and four caps checked before every primitive.

**A skill does not call `dispatch`** (§2.5, §12 R3). `ToolRunner._lock` is a plain
`threading.Lock` (`tools/runner.py:119`) wrapped around the whole of `_run_locked`, and
a skill is already inside it — the first re-entrant primitive would deadlock. It is not
an `RLock` either, and deliberately: a re-entrant dispatch would consume `tool_call_idx`
values, and the join rule that `pairs.jsonl`, the replay and check (b) all stand on is
"the k-th `mcp__uo__*` tool use is `tool_call_idx` k" (`llm/claude_sdk.py:907`). So the
runtime calls `ToolSpec.run(ctx, args)` directly and writes its own rows to
`skill_steps.jsonl` (§9.1).

**A skill cannot declare its own success** (§2.6, §12 R9). What the skill returns is a
dictionary. `kind` is computed here, from the primitives that actually ran, because
PLAN §1's failure class (c) is code that says it succeeded — "정확한 홈 타일 요구 →
904g 날이 `landed=0/6`" — and that lie is invisible until the judge disagrees with it.

**A skill cannot swallow a reflex** (§13 C13). A reflex that takes the body mid-skill
leaves a python frame with six statements still to run. The runtime ends the frame the
moment a primitive comes back `interrupted`; the skill never gets the turn back.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import jsonschema

from ..body import activities as act
from ..body.protocols import LoopDead
from ..tools.runner import _journal_since, _obs_dict   # the SAME row shape (§9.1)
from ..tools.spec import ToolCtx, ToolResult, ToolSpec
from ..tools.v3 import TOOLS_V3
from ..tools.v2 import TOOL_GROUPS_V2
# §9.1's file name and its join rule have ONE home, and it is the module that
# owns the column set (task contract 3). This module writes the rows; that one
# says what they are.
from .steps import SKILL_STEPS_FILE

__all__ = [
    "ACTION_PRIMITIVES",
    "BUILTIN_NAMES",
    "BUILTINS",
    "GUARD_LOOP",
    "READ_PRIMITIVES",
    "RESULT_FIELDS",
    "SKILL_CALL_CAP",
    "SKILL_DATA_MAX",
    "SKILL_DEPTH_MAX",
    "SKILL_LOOP_CAP",
    "SKILL_SOURCE_MAX",
    "SKILL_STATEMENT_MAX",
    "SKILL_TICK_CAP",
    "SKILL_WALL_S",
    "SkillEnv",
    "StepResult",
    "TOOL_NAMES",
    "active_env",
    "bind",
    "run_skill",
    "SKILL_STEPS_FILE",
]

# =====================================================================================
# §2.4 — the caps
# =====================================================================================

#: 150 ticks is 60s at the shard's 0.4s pump, which is `WALK_TO_DEADLINE_S`
#: (`body/activities.py:113`) — the most generous deadline any of our tools has. A
#: skill that holds the body longer than that is not a tool, it is a day.
SKILL_TICK_CAP = 150

#: 24 primitive calls. The longest measured stereotyped block is 7 (`equip`) and a
#: day averages 54 tool calls (§0.2): three times the former, under half the latter.
SKILL_CALL_CAP = 24

#: Iterations of any one `for`/`while`. Hitting it ends the skill.
SKILL_LOOP_CAP = 200

#: Wall-clock backstop for the tick cap, for the window in which the body is not
#: pumping at all (a stalled bridge) and no tick ever arrives to be counted.
SKILL_WALL_S = 90.0

# --- §2.3's four extra checks. They live here, next to the dynamic caps they mirror,
# --- because a static call cap and a dynamic call cap that disagree is a number with
# --- two homes (PHASE1-IMPL §1.2(b)).

#: Source bytes. The same 8 KB `wiki_read` caps a page at (`kb/tools.py`), for the
#: same reason: it is how much a person will actually read before promoting it (§4.4).
SKILL_SOURCE_MAX = 8192
SKILL_STATEMENT_MAX = 120
SKILL_DEPTH_MAX = 4

#: What the returned dictionary may weigh once serialized (§2.6).
SKILL_DATA_MAX = 2048

#: The three fields a skill may reach through a `.` (§2.3). `check.py` enforces the
#: whitelist; `StepResult` is what actually has them.
RESULT_FIELDS: tuple[str, ...] = ("kind", "text", "data")

#: The guard `spec.py` splices into the top of every loop body. Named with the dunder
#: prefix `check.py` forbids in a skill's own source, so it cannot be shadowed or
#: called by the thing it is guarding.
GUARD_LOOP = "__loop__"


# =====================================================================================
# §2.2 — the three name lists
# =====================================================================================

#: The six `mind` verbs, which a skill may not touch — PLAN §3.1-2's bottleneck
#: decision, restated: a skill that could `remember` would be code writing the lessons,
#: and a skill that could `set_goal` would be code setting what B4 measures.
_MIND = frozenset(TOOL_GROUPS_V2["mind"])

#: `say` is out for the same reason: "the chat module says 'I'll give you a pickaxe'
#: while the action module does something else" is the failure PLAN §3.1-2 names.
_NOT_A_PRIMITIVE = _MIND | {"say"}

#: Every tool that is NOT a mind verb and NOT `say`. Nineteen of them — eighteen from
#: `TOOLS_V2` and `gump_reply`. Derived, never listed: a second copy of this list is a
#: thing that drifts away from `TOOLS_V3` without anything failing (§D8).
ACTION_SPECS: tuple[ToolSpec, ...] = tuple(
    s for s in TOOLS_V3 if s.name not in _NOT_A_PRIMITIVE)
ACTION_PRIMITIVES: tuple[str, ...] = tuple(s.name for s in ACTION_SPECS)

#: Every name the tool surface already owns. A skill may not take one of them (§2.1:
#: a skill is a new TENANT of the dispatch path, and two tenants at one address is the
#: one way a skill could reach another skill despite §2.1's depth of 1).
TOOL_NAMES: tuple[str, ...] = tuple(s.name for s in TOOLS_V3)

#: §2.2's reading table. Each returns dictionaries and scalars and NOTHING else — an
#: observation object handed to a skill would make the AST check meaningless, because
#: one `.__class__` reaches the whole interpreter from inside the sandbox.
READ_PRIMITIVES: tuple[str, ...] = (
    "me", "pack", "worn", "nearby", "corpses", "ground", "bank", "held",
    "deeds", "alarms", "ticks_left",
)

#: The whole standard library a skill gets. Eighteen names, no `import` (§2.3).
BUILTINS: dict[str, Any] = {
    "len": len, "min": min, "max": max, "abs": abs, "sum": sum, "sorted": sorted,
    "range": range, "int": int, "str": str, "float": float, "bool": bool,
    "list": list, "dict": dict, "set": set, "any": any, "all": all,
    "enumerate": enumerate, "zip": zip,
}
BUILTIN_NAMES: tuple[str, ...] = tuple(BUILTINS)


# =====================================================================================
# what the run is bound to
# =====================================================================================

@dataclass
class SkillEnv:
    """The pieces of a run a skill needs that a `ToolCtx` does not carry.

    A module-level binding, exactly like `memory.set_active` and for the same reason:
    the day wires it once and neither `ToolSpec.run`'s signature nor `ToolCtx`'s fields
    have to grow a Phase-3-shaped hole.
    """

    #: The `ToolRunner` this skill is running inside. Needed for two facts nothing else
    #: has: whether the day is over (`_closed_reason`) and which `tool_call_idx` the
    #: skill's own row got.
    runner: Any = None
    #: A `WatcherBoard`, for `alarms()`.
    watchers: Any = None
    #: Where `skill_steps.jsonl` goes. Falls back to `ctx.log`.
    log: Any = None


_ENV: SkillEnv = SkillEnv()


def bind(env: SkillEnv | None = None, **fields: Any) -> SkillEnv:
    """Point the runtime at one run. Returns the previous binding."""
    global _ENV
    previous = _ENV
    _ENV = env if env is not None else SkillEnv(**fields)
    return previous


def active_env() -> SkillEnv:
    return _ENV


# =====================================================================================
# §2.6 — what a primitive hands back to skill code
# =====================================================================================

@dataclass(frozen=True)
class StepResult:
    """`kind`, `text`, `data` — and nothing else reachable from skill code.

    Not the `Outcome` itself. `Outcome.data` carries whatever an activity put there,
    including live objects, and §2.2's rule is that only dictionaries and scalars cross
    into the sandbox. `data` here has been through `_jsonable`.
    """

    kind: str
    text: str
    data: dict = field(default_factory=dict)


class _CapHit(Exception):
    """A cap ended the skill. Not an error — §2.4: exceeding a cap is a RESULT."""

    def __init__(self, cap: str, text: str) -> None:
        super().__init__(text)
        self.cap = cap
        self.text = text


class _Interrupted(Exception):
    """A reflex took the body. The frame ends here; the skill does not get it back."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


class _Closed(Exception):
    """The day ended while the skill was inside it (§13 C14)."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


# =====================================================================================
# the run
# =====================================================================================

@dataclass
class _Step:
    idx: int
    tool: str
    args: dict
    kind: str | None
    text: str


class SkillRun:
    """One call of one skill: the namespace it sees and the ledger it leaves behind."""

    def __init__(self, ctx: ToolCtx, name: str, version: int,
                 env: SkillEnv | None = None) -> None:
        self.ctx = ctx
        self.name = name
        self.version = version
        self.env = env if env is not None else active_env()
        self.log = self.env.log or getattr(ctx, "log", None)
        self.calls = 0
        self.steps: list[_Step] = []
        self.cap_hit: str | None = None
        self.loops: dict[int, int] = {}
        self.started = time.monotonic()
        self._observes0 = self._observes()
        # `_run_locked` bumps `tool_call_idx` and THEN calls `spec.run`
        # (`tools/runner.py`), so during this call the skill's own row index is one
        # behind the counter. That index is what joins a child step to its parent.
        runner = self.env.runner
        idx = getattr(runner, "tool_call_idx", None)
        self.skill_call_idx = None if idx is None else idx - 1
        self.report_before = getattr(runner, "last_report_text", None)

    # -- clocks ----------------------------------------------------------------

    def _observes(self) -> int:
        sensed = getattr(self.ctx.loop, "sensed", None)
        return int(getattr(sensed, "observes", 0) or 0)

    def ticks_used(self) -> int:
        """Body ticks this call has spent.

        With a clock (`tick_s > 0`) that is the observation counter, which is what a
        tick IS. Without one — every offline test — the loop free-runs at
        `MIN_YIELD_S` and its counter measures how long the jsonl writer took rather
        than any body work, so the budget falls back to one tick per second. That is
        `activities.ticks_for`'s own convention for `tick_s == 0`, quoted rather than
        re-decided ("one tick per second keeps a budget finite and deterministic").
        """
        tick_s = max(getattr(self.ctx.loop, "tick_s", 0.0) or 0.0, 0.0)
        if tick_s > 0:
            return max(0, self._observes() - self._observes0)
        return int(time.monotonic() - self.started)

    def ticks_left(self) -> int:
        return max(0, SKILL_TICK_CAP - self.ticks_used())

    # -- the four checks, in §2.4's order --------------------------------------

    def gate(self) -> None:
        # 1. Has the day ended? `ToolRunner.close()` guards the ENTRANCE to dispatch
        #    and the skill is already past it (§13 C14) — run d-m2 banked 334 gold on
        #    tick 203 of a 200-tick day through exactly this hole.
        closed = getattr(self.env.runner, "_closed_reason", None)
        if closed:
            raise _Closed(closed)
        # 2. The caps.
        if self.calls >= SKILL_CALL_CAP:
            raise _CapHit("calls", f"{SKILL_CALL_CAP} primitive calls is the cap")
        if self.ticks_used() >= SKILL_TICK_CAP:
            raise _CapHit("ticks", f"{SKILL_TICK_CAP} ticks is the cap")
        if time.monotonic() - self.started >= SKILL_WALL_S:
            raise _CapHit("wall", f"{SKILL_WALL_S:.0f}s of wall clock is the cap")
        # 3. `interrupted` is enforced where it cannot be swallowed — the moment the
        #    primitive returns, in `call_primitive` (§13 C13). By the time control is
        #    back here the frame is already gone.
        # 4. A dead loop.
        if getattr(self.ctx.loop, "dead", False):
            raise LoopDead("the body loop is dead")

    def loop_guard(self, loop_id: int) -> None:
        """One iteration of one loop. Spliced in by `spec.py`, called by nothing else."""
        count = self.loops.get(loop_id, 0) + 1
        self.loops[loop_id] = count
        if count > SKILL_LOOP_CAP:
            raise _CapHit("loop", f"{SKILL_LOOP_CAP} iterations of one loop is the cap")
        if self.ticks_used() >= SKILL_TICK_CAP:
            raise _CapHit("ticks", f"{SKILL_TICK_CAP} ticks is the cap")
        if time.monotonic() - self.started >= SKILL_WALL_S:
            raise _CapHit("wall", f"{SKILL_WALL_S:.0f}s of wall clock is the cap")
        closed = getattr(self.env.runner, "_closed_reason", None)
        if closed:
            raise _Closed(closed)

    # -- one primitive ---------------------------------------------------------

    def call_primitive(self, spec: ToolSpec, args: dict) -> StepResult:
        self.gate()
        step_idx = self.calls
        self.calls += 1

        snap_before = self.ctx.loop.snapshot()
        obs_before = _obs_dict(getattr(snap_before, "obs", None))
        journal_before = tuple(getattr(snap_before, "journal", ()) or ())

        t0 = time.time()
        try:
            jsonschema.validate(instance=args, schema=spec.input_schema)
        except jsonschema.ValidationError as e:
            text = f"Input validation error: {e.message}"
            result = ToolResult(ok=False, text=text, outcome=_outcome("schema_rejected", text))
        else:
            try:
                result = spec.run(_primitive_ctx(self.ctx), args)
            except LoopDead:
                raise
            except Exception as e:   # a blown-up tool is a row, not a dead run
                text = f"body_error: {type(e).__name__}: {e}"
                result = ToolResult(ok=False, text=text, outcome=_outcome("body_error", text))
        duration_ms = int((time.time() - t0) * 1000)

        snap_after = self.ctx.loop.snapshot()
        kind = result.outcome.kind if result.outcome is not None else None
        text = (result.text or "").split("\n", 1)[0]
        self.steps.append(_Step(step_idx, spec.name, dict(args), kind, text))
        self._write_step(
            step_idx=step_idx, spec=spec, args=args, result=result,
            obs_before=obs_before, snap_after=snap_after,
            journal_during=_journal_since(
                journal_before, tuple(getattr(snap_after, "journal", ()) or ())),
            duration_ms=duration_ms)

        if kind == "interrupted":
            # §13 C13. Not a value the skill may look at and carry on from: the body
            # belongs to a reflex now, and the six statements still in this frame were
            # written against a world that has moved.
            raise _Interrupted(text)
        return StepResult(kind=kind or "", text=result.text or "",
                          data=_jsonable(dict(result.data or {})))

    def _write_step(self, *, step_idx: int, spec: ToolSpec, args: dict,
                    result: ToolResult, obs_before: Any, snap_after: Any,
                    journal_during: list, duration_ms: int) -> None:
        """One row of `skill_steps.jsonl`, appended IMMEDIATELY (§13 C15).

        Immediately, because `tool_calls.jsonl`'s row is written after `spec.run`
        returns — so a `SIGKILL` landing inside a skill leaves no trace of it at all,
        and B4's restart could not read what the skill had half-done.

        The column set is `tool_calls.jsonl`'s plus four (§9.1, task contract 3), and
        `obs_before`/`journal_during` come from `tools/runner.py`'s own helpers rather
        than from a second implementation of the same whitelist.
        """
        if self.log is None:
            return
        judge_value, judge_passed = self._judge(getattr(snap_after, "obs", None))
        row = {
            "skill": self.name,
            "skill_version": self.version,
            "skill_call_idx": self.skill_call_idx,
            "step_idx": step_idx,
            "tool_call_idx": None,
            "tool_name": spec.name,
            "tool_input": _jsonable(dict(args)),
            "obs_before": obs_before,
            "report_before": self.report_before,
            "result_text": result.text,
            "ok": result.ok,
            "outcome_kind": result.outcome.kind if result.outcome is not None else None,
            "judge_value_after": judge_value,
            "judge_passed_after": judge_passed,
            "duration_ms": duration_ms,
            "journal_during": journal_during,
        }
        append = getattr(self.log, "append_jsonl", None)
        if callable(append):
            append(SKILL_STEPS_FILE, row)

    def _judge(self, obs: Any) -> tuple[Any, Any]:
        judge = getattr(self.ctx, "judge", None)
        if judge is None or obs is None:
            return None, None
        try:
            verdict = judge(obs)
        except Exception:   # a broken judge must not fail a step
            return None, None
        if verdict is None:
            return None, None
        return getattr(verdict, "banked", None), getattr(verdict, "passed", None)


def _outcome(kind: str, text: str) -> Any:
    from ..body.protocols import Outcome
    return Outcome(kind, text)


def _jsonable(value: Any) -> Any:
    """Dictionaries and scalars only — §2.2's rule, applied at the sandbox boundary."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    return repr(value)


class _PrimitiveLoop:
    """`ctx.loop` with `record_action` taken away, and nothing else changed (§13 C12).

    `[last actions]` is five slots and `tools/v0.py::_recording` fills one per TOOL.
    Seven `equip`s inside one `gear_up` would either push the other four out or make
    the skill's own line one of seven. §2.6's answer is that the skill contributes ONE
    line and the step-by-step trace rides in the result text instead — so the
    primitives inside it do not record, and the only way to arrange that without
    touching `v0.py` is to hand them a loop that has nothing to record with.
    """

    __slots__ = ("_loop", "record_action")

    def __init__(self, loop: Any) -> None:
        object.__setattr__(self, "_loop", loop)
        object.__setattr__(self, "record_action", None)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_loop"), name)


def _primitive_ctx(ctx: ToolCtx) -> ToolCtx:
    inner = ToolCtx(
        loop=_PrimitiveLoop(ctx.loop),
        sensed_snapshot_fn=ctx.sensed_snapshot_fn,
        # NOT `ctx.report_fn`. Rendering advances the journal cursor
        # (`tools/v0.py::make_report_fn`), and a skill that rendered once per primitive
        # would eat the lines the model is about to be shown.
        report_fn=lambda _snap: "",
        log=ctx.log,
        judge=ctx.judge,
    )
    for extra in ("memory", "watchers"):
        value = getattr(ctx, extra, None)
        if value is not None:
            setattr(inner, extra, value)
    return inner


# =====================================================================================
# §2.2 — the namespace
# =====================================================================================

def _types_of(schema: dict) -> set[str]:
    """Every JSON type this sub-schema will accept, `anyOf` branches included."""
    out: set[str] = set()
    kind = schema.get("type")
    if isinstance(kind, str):
        out.add(kind)
    elif isinstance(kind, list):
        out.update(kind)
    for branch in schema.get("anyOf", ()):
        out |= _types_of(branch)
    return out


def _coerce(value: Any, schema: dict) -> Any:
    """`item["serial"]` is an int; `equip`'s schema wants `"0x40000010"`.

    Serials travel as strings so hex and decimal both work and the model can copy one
    verbatim out of the report (POC-IMPL D19) — but the READ primitives hand a skill
    the number, because §2.2 says they return scalars. This is the one place the two
    conventions meet, and it is a type coercion driven by the tool's own schema rather
    than by a list of argument names that would have to be kept in step with it.
    """
    if value is None or isinstance(value, (bool, str)):
        return value
    accepted = _types_of(schema)
    if isinstance(value, int) and "integer" not in accepted and "string" in accepted:
        return str(value)
    return value


def _action_fn(run: SkillRun, default: ToolSpec) -> Callable[..., StepResult]:
    """One primitive, with the tool's own argument names and the tool's own schema.

    Keyword-only on purpose: `equip(serial=..., layer=None)` is what §2.6's example
    reads like, and a positional form would let an argument order be a thing a skill
    could get subtly wrong. Every property is passed through, defaulting to `None`,
    because `_schema` makes all of them required and `null` is how this repo spells
    "omitted" (`tools/v0.py::_schema`).

    The spec is resolved from the RUNNER's table at call time and not captured here:
    §2.2's rule is that a skill's primitives are the model's tools "바이트 동일", and
    the only way for that to be literally true — rather than true of a second tuple
    built at import — is to look the name up in the same dictionary `dispatch` does.
    Only §2.2's nineteen resolve that way; a skill cannot reach another skill through
    it (§2.1, depth 1), because a name that is not a primitive is not in the namespace
    at all.
    """
    name = default.name

    def spec_now() -> ToolSpec:
        table = getattr(run.env.runner, "tools", None)
        found = table.get(name) if isinstance(table, dict) else None
        return found if isinstance(found, ToolSpec) else default

    def call(**kwargs: Any) -> StepResult:
        spec = spec_now()
        properties: dict = spec.input_schema.get("properties", {})
        unknown = set(kwargs) - set(properties)
        if unknown:
            text = (f"Input validation error: {name} has no argument "
                    f"{sorted(unknown)[0]!r}")
            return StepResult("schema_rejected", text, {})
        args = {key: _coerce(kwargs.get(key), sub) for key, sub in properties.items()}
        return run.call_primitive(spec, args)

    call.__name__ = name
    return call


def _dist(player: Any, pos: Any) -> int:
    from ..anima2.geometry import chebyshev
    return chebyshev(player.pos, pos)


def _pos(pos: Any) -> dict:
    return {"x": getattr(pos, "x", 0), "y": getattr(pos, "y", 0),
            "z": getattr(pos, "z", 0)}


def _read_fns(run: SkillRun) -> dict[str, Callable[..., Any]]:
    """§2.2's eleven readers. Dictionaries and scalars, never an observation."""
    from ..anima2 import obsview
    from ..obs.labels import graphic_name

    def snap() -> Any:
        return run.ctx.loop.snapshot()

    def obs() -> Any:
        return getattr(snap(), "obs", None)

    def me() -> dict:
        o = obs()
        if o is None:
            return {}
        p = o.player
        return {"hp": p.hits, "hp_max": p.hits_max, "mana": p.mana, "stam": p.stam,
                "gold": p.gold, "weight": p.weight, "pos": _pos(p.pos),
                "dead": bool(p.dead), "war": bool(getattr(o, "war", False)),
                "poisoned": bool(p.poisoned)}

    def _item(i: Any, container: bool) -> dict:
        row = {"serial": i.serial, "graphic": i.graphic, "amount": i.amount,
               "name": graphic_name(i.graphic)}
        if container:
            # The layer a pack item would be WORN at, `None` when this harness has no
            # table for it — `activities.infer_layer`, the table `equip` itself asks.
            # Not `ItemView.layer`, which is 0 for everything inside a container and
            # would make "is this wearable" unanswerable from inside a skill.
            row["layer"] = act.infer_layer(i.graphic)
        else:
            row["layer"] = i.layer
        return row

    def pack() -> list:
        o = obs()
        bp = obsview.pack_serial(o)
        if o is None or bp is None:
            return []
        return [_item(i, True) for i in o.items if i.container == bp]

    def worn() -> list:
        from ..anima2.constants import BACKPACK_LAYER, BANKBOX_LAYER
        o = obs()
        if o is None:
            return []
        # The two container layers are worn and are not gear. Same filter
        # `CombatMockBody._settle_player_death` uses when it decides what goes onto a
        # corpse — a skill that saw the backpack here would try to equip over it.
        return [_item(i, False) for i in o.items
                if i.container == o.player.serial and i.layer
                and i.layer not in (BACKPACK_LAYER, BANKBOX_LAYER)]

    def nearby(notoriety: Any = None, max_dist: Any = None) -> list:
        o = obs()
        if o is None:
            return []
        out = []
        for m in o.mobiles:
            if m.serial == o.player.serial:
                continue
            dist = _dist(o.player, m.pos)
            if notoriety is not None and m.notoriety != notoriety:
                continue
            if max_dist is not None and dist > max_dist:
                continue
            frac = (m.hits / m.hits_max) if m.hits_max else 0.0
            out.append({"serial": m.serial, "name": m.name,
                        "notoriety": m.notoriety, "dist": dist, "hp_frac": frac})
        return sorted(out, key=lambda r: r["dist"])

    def corpses(max_dist: Any = None) -> list:
        from ..anima2.constants import CORPSE_GRAPHIC
        s = snap()
        o = getattr(s, "obs", None)
        if o is None:
            return []
        # `mine` is the half no observation carries: `SensedSnapshot.attacked` is
        # every serial we ever swung at, joined to `obs.corpse_of`'s 0xAF link.
        killed = {link.corpse: link.killed for link in (getattr(o, "corpse_of", ()) or ())}
        attacked = getattr(s, "attacked", frozenset())
        out = []
        for i in o.items:
            if i.graphic != CORPSE_GRAPHIC:
                continue
            dist = _dist(o.player, i.pos)
            if max_dist is not None and dist > max_dist:
                continue
            out.append({"serial": i.serial, "pos": _pos(i.pos), "dist": dist,
                        "mine": killed.get(i.serial) in attacked})
        return sorted(out, key=lambda r: r["dist"])

    def ground(graphic: Any = None, max_dist: Any = None) -> list:
        o = obs()
        if o is None:
            return []
        want = None if graphic is None else int(graphic)
        out = []
        for i in o.items:
            if i.container is not None:
                continue
            dist = _dist(o.player, i.pos)
            if want is not None and i.graphic != want:
                continue
            if max_dist is not None and dist > max_dist:
                continue
            out.append({"serial": i.serial, "graphic": i.graphic,
                        "amount": i.amount, "pos": _pos(i.pos), "dist": dist})
        return sorted(out, key=lambda r: r["dist"])

    def bank() -> dict | None:
        s = snap()
        state = getattr(s, "bank", None)
        o = getattr(s, "obs", None)
        serial = obsview.bank_serial(o)
        if serial is None and (state is None or state.box_serial is None):
            return None
        return {"serial": serial if serial is not None else state.box_serial,
                "open": bool(state is not None and state.closed_reason is None
                             and state.opened_turn is not None),
                "amount": obsview.banked_amount(o)}

    def held() -> dict | None:
        h = getattr(snap(), "held", None)
        if h is None:
            return None
        return {"serial": h.serial, "graphic": h.graphic, "amount": h.amount}

    def deeds(kind: Any, serial: Any) -> bool:
        """§1.3's ledger — "did I already do this to that". P3-A owns the file and the
        index (`memory/deeds.py::DeedsLog.has`); this is the read primitive over it.

        `False` when the run has no ledger at all, rather than an error: stage 1 of the
        verification ladder runs a skill against a bare `MockBody` with no day around
        it (§4.1), and a reader that raised there would make that rung untestable.
        """
        try:
            from ..memory import deeds as deeds_mod   # type: ignore
        except ImportError:
            return False
        index = getattr(deeds_mod, "active", None)
        store = index() if callable(index) else None
        if store is None:
            return False
        key: Any = serial
        if isinstance(serial, (list, tuple)):
            key = tuple(serial)
        elif serial is not None and not isinstance(serial, bool):
            try:
                key = int(serial)
            except (TypeError, ValueError):
                return False
        return bool(store.has(str(kind), key))

    def alarms() -> list:
        board = run.env.watchers
        if board is None:
            return []
        try:
            standing = board.alarms(run._observes())
        except Exception:
            return []
        return [{"name": a.name, "text": a.text} for a in standing]

    return {
        "me": me, "pack": pack, "worn": worn, "nearby": nearby, "corpses": corpses,
        "ground": ground, "bank": bank, "held": held, "deeds": deeds,
        "alarms": alarms, "ticks_left": run.ticks_left,
    }


def make_namespace(run: SkillRun) -> dict[str, Any]:
    """§2.2's three lists and nothing else. 19 + 11 + 18, and an empty `__builtins__`."""
    ns: dict[str, Any] = {"__builtins__": {}}
    ns.update(BUILTINS)
    ns.update(_read_fns(run))
    for spec in ACTION_SPECS:
        ns[spec.name] = _action_fn(run, spec)
    ns[GUARD_LOOP] = run.loop_guard
    return ns


# =====================================================================================
# §2.6 — the return format
# =====================================================================================

#: How many step lines the result text carries. Bounded by construction — a skill
#: cannot make more than `SKILL_CALL_CAP` of them (§13 C12).
TRACE_MAX = SKILL_CALL_CAP


def decide_kind(run: SkillRun) -> str:
    """§2.6's four rules, in the order §2.4 forces.

    §2.6 lists "no primitive -> `no_change`" first and "a cap -> `timeout`" third. The
    two only ever disagree in one case — a skill that spun in a loop and hit a cap
    without calling anything — and §2.4 settles that one unconditionally ("캡에 닿으면
    스킬은 그 자리에서 멈추고 `Outcome("timeout", …)` 을 돌려준다"). Reporting that as
    `no_change` would be the harness saying nothing happened about a skill that used
    its entire budget, which is the class of lie §2.6 exists to prevent.
    """
    if run.cap_hit is not None:
        return "timeout"
    if not run.steps:
        return "no_change"
    if run.steps[-1].kind == "interrupted":
        return "interrupted"
    if any(s.kind == "done" for s in run.steps):
        return "done"
    return run.steps[-1].kind or "no_change"


def _summarize_return(data: dict) -> str:
    """The skill's own dictionary, in one clause. `{"put_on": [7 serials]}` -> `put_on 7`."""
    if not data:
        return "nothing to report"
    parts = []
    for key, value in list(data.items())[:6]:
        if isinstance(value, (list, tuple, set, dict)):
            parts.append(f"{key} {len(value)}")
        elif isinstance(value, bool):
            parts.append(key if value else f"no {key}")
        elif isinstance(value, str):
            parts.append(f'{key} "{value[:60]}"')
        else:
            parts.append(f"{key} {value}")
    return ", ".join(parts)


def _summarize_steps(run: SkillRun) -> str:
    if not run.steps:
        return "no primitives"
    counts: dict[str, int] = {}
    kinds: dict[str, int] = {}
    for step in run.steps:
        counts[step.tool] = counts.get(step.tool, 0) + 1
        kinds[step.kind or "?"] = kinds.get(step.kind or "?", 0) + 1
    tools = ", ".join(f"{name} ×{n}" if n > 1 else name
                      for name, n in counts.items())
    if len(kinds) == 1:
        kind = next(iter(kinds))
        outcome = f"all {kind}"
    else:
        outcome = ", ".join(f"{n} {k}" for k, n in kinds.items())
    return f"{tools}, {outcome}"


def result_text(run: SkillRun, data: dict, note: str | None = None) -> str:
    """One line the report can quote, then the trace (§13 C12).

    `[last actions]` is a ring of five TOOLS and `_recording` keeps only the first
    line, so the head is the whole of what the ring shows. Action awareness
    (PLAN §3.1-3) is served by the result the model has just read, and that is what
    the numbered lines below the head are for.
    """
    head = (f"{_summarize_return(data)} ({_summarize_steps(run)}) "
            f"in {run.ticks_used()} ticks")
    if note:
        head = f"{head} — {note}"
    lines = [head]
    for step in run.steps[:TRACE_MAX]:
        shown = {k: v for k, v in step.args.items() if v is not None}
        rendered = ", ".join(f"{k}={v}" for k, v in shown.items())
        kind = step.kind or "?"
        text = step.text.removeprefix(f"{kind}: ")
        lines.append(f"  {step.idx + 1}. {step.tool}({rendered}) → {kind}: {text}")
    return "\n".join(lines)


def fit_data(data: dict) -> dict:
    """§2.6: JSON-serializable and at most 2 KB, and the truncation SAYS SO.

    A skill that returns half its dictionary and does not admit it is a smaller version
    of the same lie §2.6 forbids about `kind`.
    """
    try:
        encoded = json.dumps(data, default=str)
    except (TypeError, ValueError):
        data = _jsonable(data)
        encoded = json.dumps(data, default=str)
    if len(encoded.encode()) <= SKILL_DATA_MAX:
        return data
    kept = dict(data)
    dropped: list[str] = []
    while kept:
        widest = max(kept, key=lambda k: len(json.dumps(kept[k], default=str)))
        kept.pop(widest)
        dropped.append(widest)
        kept["truncated"] = {"dropped": sorted(dropped), "cap_bytes": SKILL_DATA_MAX}
        if len(json.dumps(kept, default=str).encode()) <= SKILL_DATA_MAX:
            return kept
        kept.pop("truncated")
    return {"truncated": {"dropped": sorted(dropped), "cap_bytes": SKILL_DATA_MAX}}


def run_skill(ctx: ToolCtx, args: dict, *, name: str, version: int,
              code: Any, params: tuple[str, ...]) -> ToolResult:
    """Execute one compiled skill and turn what happened into a `ToolResult`.

    `code` is the code object `spec.py` compiled from the CHECKED tree. Nothing here
    compiles a string, and nothing the skill can reach does either — `check.py` bans
    `eval`/`exec`/`compile`/`__import__` by name and `__builtins__` is empty, so the
    whitelist argument in §2.3 holds: the text on disk is the program that runs, which
    is what makes the promotion review in §4.4 a review of the thing that executes.
    """
    run = SkillRun(ctx, name, version)
    namespace = make_namespace(run)
    note: str | None = None
    returned: Any = {}
    try:
        exec(code, namespace)   # noqa: S102 - the checked tree, never a string
        fn = namespace[name]
        returned = fn(**{p: args.get(p) for p in params})
    except _CapHit as hit:
        run.cap_hit = hit.cap
        note = hit.text
    except _Interrupted as stop:
        note = f"a reflex took the body: {stop.text}"
    except _Closed as closed:
        note = closed.text
    except LoopDead as dead:
        text = f"body_error: {dead}"
        return ToolResult(ok=False, text=text, outcome=_outcome("body_error", str(dead)))
    except Exception as e:
        # A skill that raises is a `body_error` for the same reason a tool that raises
        # is (`tools/runner.py`): the harness broke, and `ok=False` stays reserved for
        # `schema_rejected`/`body_error` (POC-IMPL §7). The steps it did run are
        # already in `skill_steps.jsonl`, immediately (§13 C15).
        text = f"body_error: {type(e).__name__}: {e}"
        return ToolResult(ok=False, text=text, outcome=_outcome("body_error", text))

    data = fit_data(returned if isinstance(returned, dict) else {})
    if not isinstance(returned, dict) and returned is not None:
        note = note or (f"the skill returned {type(returned).__name__}, not a "
                        "dictionary — nothing was recorded from it")
    kind = decide_kind(run)
    text = result_text(run, data, note)
    return ToolResult(ok=True, text=text, outcome=_outcome(kind, text), data=data)

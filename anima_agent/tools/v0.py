"""TOOLS_V0 — the eleven verbs the model has, and nothing else (POC-IMPL §7).

Each tool is a thin wrapper: parse the arguments, build the `Activity` that knows how to
watch for its own result, submit it to the loop, and hand back what came out. All the
judgement lives in `body/activities.py`; all the world state lives in `body/sensed.py`.
What is left here is the seam between a JSON schema and a body, and three rules that
belong nowhere else:

**A serial the observation has never shown is refused before it is sent.** The shard
answers a bad serial with silence, so the model would learn nothing from trying. The
refusal names the tool that fixes it (`call look`) — unless the observation can say
what happened to it. A serial that has left `mobiles` and has a `corpse_of` link
naming it did not go unknown, it DIED, and `_serial` says so instead (D8, §7.6).

**`ok=False` means the harness failed, not the world.** `blocked`, `timeout`,
`bounced`, `refused` are all *information* — the run went as it went — and marking them
as errors would teach the model that a wall is a malfunction. Only a schema violation or
a dead body sets `is_error` (§7).

**The descriptions carry the interface facts a tool argument implies.** The direction
table, "omit `amount` and you lift the whole stack", "`use` is a double-click and NPCs
do not answer one" — those are properties of the verb, and a model that has to guess
them wastes turns discovering what the harness already knew (§D27).

Nothing here contains a procedure. There is no tool that banks gold; there is a tool
that opens menus and a tool that drops things, and the order is the model's problem.
"""

from __future__ import annotations

import concurrent.futures
import threading
from typing import Any

from ..anima2.geometry import chebyshev
from ..body import activities as act
from ..body.activities import (
    DropAtActivity,
    DropIntoActivity,
    LookActivity,
    PickUpActivity,
    PopupRequestActivity,
    PopupSelectActivity,
    WaitActivity,
    WalkStepsActivity,
    WalkToActivity,
    say_activity,
    use_activity,
)
from ..body.loop import FUTURE_GRACE_S
from ..body.protocols import Outcome
from ..memory import deeds as deeds_mod
from ..obs import report as report_mod
from .spec import SERIAL_SCHEMA, ToolCtx, ToolResult, ToolSpec, parse_serial

#: `Outcome.kind`s that mean the harness broke rather than the world said no (§7).
ERROR_KINDS = frozenset({"schema_rejected", "body_error"})

#: Second-budgets per §4: `walk_to` gets a minute, everything else fifteen seconds.
#: `wait` sets its own (`seconds + 2` ticks) and is left alone.
WALK_TO_BUDGET_S = 60.0
DEFAULT_BUDGET_S = 15.0

#: How many during-the-tool journal lines ride in the result text before the situation
#: report's own journal section takes over. Six is enough for a keyword exchange.
JOURNAL_IN_RESULT = 6

#: The mock and the shard both answer a `say` within two ticks or not at all (§7).
SAY_SETTLE_TICKS = 2

#: --- §1.2 (R-B): the third place a `[you wrote]` block can ride --------------------
#:
#: `cognition/reflect.py:97`'s `BAD_OUTCOMES` plus `refused` and `no_change`. §1.2's
#: first condition, and its argument in one line: something not working is the only
#: moment "I wrote this down before" is worth reading. `done`/`killed`/`arrived` are
#: the model getting what it asked for, and a lesson under those is a lesson it has no
#: reason to open.
MEMORY_IN_REPORT_KINDS = frozenset({
    "blocked", "timeout", "no_offer", "bounced", "refused", "no_change",
})

#: §1.2's third condition. B1's days had 5–15 bad outcomes; 8 is the middle of that and
#: it is what bounds the day's spend at <= 8 x 200 characters.
MEMORY_IN_REPORT_MAX = 8

#: §1.2: `k=2`, the same as a wake. The 200-character cap is `memory.REPORT_MAX_CHARS`.
MEMORY_IN_REPORT_K = 2

#: What the last tool call ended as, for `make_report_fn` to read. **Thread-local, and
#: that is the mechanism rather than an optimisation**: `ToolRunner._run_locked` calls
#: `spec.run` and then `report_fn` on ONE thread, while the day controller renders the
#: wake report on its own (`controller/day.py:639`, and §6/C25 is the note about the
#: two threads). So a value set by a tool is visible to the report that rides on that
#: tool's result and to nothing else — a wake's report cannot pick it up by accident,
#: and neither can the next tool call, because the read CLEARS it.
_LAST_OUTCOME = threading.local()


# --- assembly -------------------------------------------------------------------------

def _note_outcome(kind: str | None, text: str) -> None:
    """Called by `_recording` for every tool. Overwrites; never accumulates."""
    _LAST_OUTCOME.value = (kind, text)


def _take_outcome() -> tuple[str | None, str] | None:
    """Read and clear. Clearing is what keeps a report seeing only its OWN call."""
    value = getattr(_LAST_OUTCOME, "value", None)
    _LAST_OUTCOME.value = None
    return value


def make_report_fn(loop: Any, *, watchers: Any = None, day_fn: Any = None,
                   memory: Any = None, memory_in_report: bool = False):
    """The `report_fn` a `ToolRunner` is built with: render, then mark the journal read.

    Two jobs in one place because they are the same job. The report's
    `[journal since your last tool result]` is defined by a cursor, and §5 says every
    tool result advances it — so the advance has to happen immediately after the render
    and nowhere else. Do it earlier and a line that arrived while the loop was idle is
    lost; do it later and the model reads the same line twice.

    The previous snapshot is kept for the same reason: the report's `+`/`-` deltas are
    "since the model last looked", which is exactly one render ago.

    **Two threads call this in Phase 1** (§6, C25). The tool worker renders the report
    that rides on a tool result, and the day controller renders the one that rides on a
    wake message. Both advance the same journal cursor and both read and replace the
    same `prev`, so without the lock a wake and a tool result interleaved would show the
    same journal line twice or drop it entirely, and one of the two `+`/`-` blocks would
    be a delta against a snapshot the model never saw. Render and advance are therefore
    one critical section — not two locks, because they are not two facts.

    `watchers` (a `WatcherBoard`) and `day_fn` (`() -> DayStatus`) are the day's two
    extra sections. `day_fn` is a callable rather than a value because a `DayStatus` is
    a tick and a score, and both have moved by the time the next report renders.

    **`memory_in_report` is §1.2's R-B, and it is off by default.** It is an experiment
    change, its pre-registration is a commit of its own (§11's P3-F), and a switch that
    defaulted on would mean the change was running before the prediction was written —
    which is the one discipline B4's own amendment kept and the reason it counts.
    Turned on, this appends a `[you wrote]` block AFTER the rendered report, under the
    three mechanical conditions §1.2 fixes:

      1. the call that produced this report ended in `MEMORY_IN_REPORT_KINDS`;
      2. the top-k drawn from that result's own text is not the set carried last time
         (`MemoryStore.report_block` owns this one, sharing the wake's cursor);
      3. at most `MEMORY_IN_REPORT_MAX` blocks in a day.

    **The report itself is not touched.** `SituationReport.render` returns first and
    the block is concatenated after a blank line, so §5.2's decision — every line of a
    report is an observation — survives literally: `test_report_v2.py`'s assertion that
    `[you wrote]` never appears in a *rendered report* still holds, because it never
    does. What changes is what the tool RESULT carries, one level up.
    """
    state: dict[str, Any] = {"prev": None, "carried": 0}
    sensed = getattr(loop, "sensed", None)
    lock = threading.Lock()

    def report_fn(snapshot: Any) -> str:
        day = None
        if day_fn is not None:
            try:
                day = day_fn()
            except Exception:  # a broken [day] line must not fail a tool call
                day = None
        with lock:
            text = report_mod.SituationReport.render(
                snapshot, prev=state["prev"], watchers=watchers, day=day)
            state["prev"] = snapshot
            if sensed is not None:
                sensed.advance_cursor()
            block = _carried_block(memory, memory_in_report, state)
            return f"{text}\n\n{block}" if block else text

    return report_fn


def _carried_block(memory: Any, enabled: bool, state: dict[str, Any]) -> str:
    """§1.2's conditions 1 and 3, and nothing else. Never raises.

    The outcome slot is read — and therefore cleared — whatever the switch says, so a
    day with R-B off does not leave the last tool's kind lying around for the next
    render to find. That keeps the two arms differing in what is APPENDED and not in
    what state they accumulate, which is what makes the pair comparable at all.
    """
    taken = _take_outcome()
    if not enabled or memory is None or taken is None:
        return ""
    kind, said = taken
    if kind not in MEMORY_IN_REPORT_KINDS:
        return ""
    if state["carried"] >= MEMORY_IN_REPORT_MAX:
        return ""
    try:
        block = memory.report_block(said, k=MEMORY_IN_REPORT_K)
    except Exception:  # noqa: BLE001 - a memory read never fails a tool call (§7)
        return ""
    if block:
        state["carried"] += 1
    return block


# --- shared plumbing ---------------------------------------------------------------------

def _schema(properties: dict, required: list[str] | None = None) -> dict:
    """A strict schema: every property required, nothing extra accepted (§7).

    Optional arguments are typed nullable rather than left out of `required`, because
    "strict" on both the OpenAI and Anthropic sides means every key is present. `null`
    is the way to say "omitted", and each description says what omitting it does.
    """
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties if required is None else required),
        "additionalProperties": False,
    }


def _nullable(schema: dict) -> dict:
    """`{"type": "integer"}` -> accepts an integer or `null`."""
    out = dict(schema)
    kind = out.get("type")
    if isinstance(kind, str):
        out["type"] = [kind, "null"]
    return out


NULLABLE_SERIAL = {
    "anyOf": [SERIAL_SCHEMA, {"type": "null"}],
}


def _opt(args: dict, key: str) -> Any:
    """An argument that may be absent or explicitly null — both mean "omitted"."""
    value = args.get(key)
    return None if value is None else value


def _serial(ctx: ToolCtx, args: dict, key: str) -> tuple[int | None, ToolResult | None]:
    """Parse a serial argument and check the observation has actually shown it.

    §7's allowed set is `mobiles ∪ items ∪ {held}` — the cursor is in the set because
    what is on it appears in no observation at all (§D3). Anything else is refused here
    rather than sent, because the server's answer to a bad serial is nothing.
    """
    raw = _opt(args, key)
    if raw is None:
        return None, None
    try:
        serial = parse_serial(str(raw))
    except ValueError:
        text = f"Input validation error: {key} must be hex (0x...) or decimal"
        return None, ToolResult(ok=False, text=text,
                                outcome=Outcome("schema_rejected", text))
    snap = ctx.snapshot()
    if serial not in act.known_serials(snap):
        corpse = _corpse_of(snap, serial)
        if corpse is not None:
            # D8 (`RUNS.md:1457`, PHASE2-IMPL §7.6). The report showed this serial and
            # it died in the four hundred milliseconds since. `refused` would be a lie
            # about who said no — nothing refused anything, the thing is dead — and it
            # would send the model back to `look` for a fact the observation is already
            # carrying. `no_change` is the honest kind: `classify.py`'s check (a) fires
            # when a `REASONED_KINDS` result CONTRADICTS the report, and "it is dead and
            # its corpse is here" is newer than the report, not contrary to it.
            text = _already_dead(snap, serial, corpse)
            return None, ToolResult(ok=True, text=text,
                                    outcome=Outcome("no_change", text))
        # One phrasing, carried by both the Outcome and the result: the report quotes
        # the Outcome into `[last actions]` and the model reads the result, and the two
        # saying different things about the same refusal is how a transcript stops
        # being readable.
        text = (f"unknown serial {act.hex_serial(serial)}: "
                "not in current observation — call look")
        return None, ToolResult(ok=True, text=text, outcome=Outcome("refused", text))
    return serial, None


def _corpse_of(snap: Any, serial: int) -> Any | None:
    """The corpse item this serial left behind, or `None` (D8, §7.6).

    `obs.corpse_of` is the 0xAF link — `(corpse, killed)` — and it is the ONLY place an
    observation says a mobile that is no longer in `mobiles` was alive a moment ago. The
    link is trusted for the identity and `obs.items` for the position, because a link
    whose corpse has already decayed out of `items` is a fact about the past and not a
    tile the model can walk to.
    """
    obs = getattr(snap, "obs", None)
    if obs is None:
        return None
    for link in getattr(obs, "corpse_of", ()) or ():
        if link.killed == serial:
            item = next((i for i in obs.items if i.serial == link.corpse), None)
            if item is not None:
                return item
    return None


def _already_dead(snap: Any, serial: int, corpse: Any) -> str:
    """`0x… is already dead — its corpse 0x… is at (x,y), N tiles away`.

    The distance is here rather than left to the model because the next move after
    this sentence is `loot`, and `loot` refuses past two tiles (§4).
    """
    text = (f"no_change: {act.hex_serial(serial)} is already dead — its corpse "
            f"{act.hex_serial(corpse.serial)} is at ({corpse.pos.x},{corpse.pos.y})")
    obs = getattr(snap, "obs", None)
    player = getattr(obs, "player", None)
    if player is not None:
        dist = chebyshev(player.pos, corpse.pos)
        text += f", {dist} tile{'' if dist == 1 else 's'} away"
    return text


def _budget(ctx: ToolCtx, activity: Any, seconds: float) -> Any:
    """Give an activity a second-budget converted to this body's ticks (§4)."""
    activity.deadline_ticks = act.ticks_for(seconds, ctx.loop.tick_s)
    return activity


def _run(ctx: ToolCtx, activity: Any) -> ToolResult:
    """Submit, block on the Future, and turn the Outcome into a tool result.

    The wait always outlives the activity's own deadline by `FUTURE_GRACE_S`, so a
    hang is reported as a timeout with a reason instead of as a tool that never
    returned. If the wait does expire, the activity is cancelled — leaving one running
    would make the next `submit` a `RuntimeError` for a reason the model never saw.
    """
    before = ctx.snapshot()
    tick_s = max(getattr(ctx.loop, "tick_s", 0.0) or 0.0, 0.0)
    timeout = activity.deadline_ticks * tick_s + FUTURE_GRACE_S
    future = ctx.loop.submit(activity)
    try:
        outcome = future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        ctx.loop.cancel(f"{activity.name} exceeded {timeout:.0f}s")
        outcome = Outcome(
            "timeout", f"{activity.name} did not finish within {timeout:.0f}s")
    return _result(ctx, outcome, before)


def _result(ctx: ToolCtx, outcome: Outcome, before: Any) -> ToolResult:
    """`Outcome.text` + whatever was said while the tool ran (§7)."""
    text = outcome.text or ""
    heard = [line for line in act.journal_lines(before, ctx.snapshot())
             if line and line not in text]
    if heard:
        shown = heard[:JOURNAL_IN_RESULT]
        more = len(heard) - len(shown)
        suffix = " | ".join(shown) + (f" (+{more} more)" if more else "")
        text = f"{text}\njournal: {suffix}" if text else f"journal: {suffix}"
    return ToolResult(ok=outcome.kind not in ERROR_KINDS, text=text,
                      outcome=outcome, data=dict(outcome.data))


def _recording(name: str, fn):
    """Wrap a tool's run so it lands one line in the report's `[last actions]`.

    §5 puts this at the tool level, not the action level: one `walk_to` sends dozens of
    `Walk`s, and five slots of those would push out the line that says what the model
    actually tried. Only the FIRST line of the result is kept — the journal suffix and
    the situation report belong in the result, not in a history of five of them.

    The index is the body's own tool counter, which is the same unit
    `[bank box] ... opened N actions ago` is measured in, so the two agree.
    """

    def run(ctx: ToolCtx, args: dict) -> ToolResult:
        result = fn(ctx, args)
        kind = result.outcome.kind if result.outcome is not None else None
        head = (result.text or "").split("\n", 1)[0]
        # The report renders `tool(args) → kind: text` itself (§6), and §7's result
        # lines already lead with their kind. Strip it here so the history reads
        # `walk_to(118,104) → blocked: stopped at ...` and not `blocked: blocked:`.
        if kind:
            head = head.removeprefix(f"{kind}: ")
        # §1.2 (R-B). Here rather than in `ToolRunner` because this wrapper is already
        # the one place every tool passes through on its way back, and `runner.py`
        # belongs to the PoC's contract — the report has ridden on `report_fn(snapshot)`
        # since §9.1 and growing a second argument would change that signature for the
        # wake path too, which renders no result at all. The kind prefix is off by here
        # on purpose: the query is what went wrong, and the six kinds are the same six
        # words on every one of these, so they would be noise in every search.
        _note_outcome(kind, head)
        record = getattr(ctx.loop, "record_action", None)
        if callable(record):
            sensed = getattr(ctx.loop, "sensed", None)
            shown = {k: v for k, v in (args or {}).items() if v is not None}
            record(name, shown, kind, head, getattr(sensed, "turn", 0))
        return result

    run.__name__ = f"run_{name}"
    return run


def _nearest_mobile(snap: Any) -> tuple[int, int] | None:
    """The closest mobile and how far away it is — for a failure line, not a decision.

    Deliberately says nothing about what the mobile IS. A tool that picked out "the
    banker" would be this layer holding a rule; the model already knows what it was
    talking to, and what it lacks is the distance.
    """
    obs = getattr(snap, "obs", None)
    if obs is None or not obs.mobiles:
        return None
    best = min(obs.mobiles, key=lambda m: chebyshev(obs.player.pos, m.pos))
    return best.serial, chebyshev(obs.player.pos, best.pos)


# --- the eleven --------------------------------------------------------------------------

def _look(ctx: ToolCtx, args: dict) -> ToolResult:
    return _run(ctx, _budget(ctx, LookActivity(tick_s=ctx.loop.tick_s), DEFAULT_BUDGET_S))


LOOK = ToolSpec(
    name="look",
    description=(
        "Refresh your senses and return the situation report. Also asks any nearby "
        "person whose name you do not know for it. Costs nothing but a turn; call it "
        "whenever the last result left you unsure what is around you."
    ),
    input_schema=_schema({}),
    run=_recording("look", _look),
    read_only=True,
)


def _walk_to(ctx: ToolCtx, args: dict) -> ToolResult:
    reach = _opt(args, "reach")
    x, y = int(args["x"]), int(args["y"])
    activity = WalkToActivity(
        x, y, reach=act.ROUTE_GOAL_SLOP if reach is None else int(reach))
    result = _run(ctx, _budget(ctx, activity, WALK_TO_BUDGET_S))
    # §1.3's `blocked_tile`, keyed on the DESTINATION and not on where the route gave
    # up: "I have tried to get to this tile and could not" is the fact that stops the
    # second attempt, and the tile the wall happened to be at is a fact about the route.
    if result.outcome is not None and result.outcome.kind == "blocked":
        deeds_mod.note("blocked_tile", where=(x, y),
                       detail=(result.text or "").split("\n", 1)[0][:200])
    return result


WALK_TO = ToolSpec(
    name="walk_to",
    description=(
        "Walk to (x, y) by the shortest route, going around walls and buildings. "
        "Arrives when you are within `reach` tiles of the target (default 2, which is "
        "as close as routing gets you to a tile somebody is standing on). Reports where "
        "you actually stopped: it can arrive short, stop at a wall, or run out of time, "
        "and it tells you which. Use this for any distance; `walk` is for single steps."
    ),
    input_schema=_schema({
        "x": {"type": "integer", "description": "destination x"},
        "y": {"type": "integer", "description": "destination y"},
        "reach": _nullable({
            "type": "integer", "minimum": 0, "maximum": 12,
            "description": "how close counts as arrived; null means 2",
        }),
    }),
    run=_recording("walk_to", _walk_to),
)


def _walk(ctx: ToolCtx, args: dict) -> ToolResult:
    activity = WalkStepsActivity(int(args["dir"]), int(args["steps"]))
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


WALK = ToolSpec(
    name="walk",
    description=(
        "Step up to `steps` tiles in one direction, counted in tiles actually moved. "
        "Directions: 0=N (y-1), 1=NE, 2=E (x+1), 3=SE, 4=S (y+1), 5=SW, 6=W, 7=NW. "
        "Stops early at a wall and says which tile blocked you. This cancels any route "
        "a previous walk_to started."
    ),
    input_schema=_schema({
        "dir": {"type": "integer", "minimum": 0, "maximum": 7,
                "description": "0=N 1=NE 2=E 3=SE 4=S 5=SW 6=W 7=NW"},
        "steps": {"type": "integer", "minimum": 1, "maximum": 8,
                  "description": "how many tiles to try"},
    }),
    run=_recording("walk", _walk),
)


def _say(ctx: ToolCtx, args: dict) -> ToolResult:
    activity = say_activity(str(args["text"]), str(args.get("mode") or "normal"),
                            settle_ticks=SAY_SETTLE_TICKS, nearest=_nearest_mobile)
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


SAY = ToolSpec(
    name="say",
    description=(
        "Speak out loud. Anyone nearby hears it, and some keywords make people react. "
        "Returns whatever was said back within two ticks. Speech carries about 12 tiles."
    ),
    input_schema=_schema({
        "text": {"type": "string", "minLength": 1, "maxLength": 128},
        "mode": {"type": "string", "enum": ["normal", "whisper", "yell", "emote"],
                 "description": "normal unless you have a reason"},
    }),
    run=_recording("say", _say),
)


def _use(ctx: ToolCtx, args: dict) -> ToolResult:
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    return _run(ctx, _budget(ctx, use_activity(serial), DEFAULT_BUDGET_S))


USE = ToolSpec(
    name="use",
    description=(
        "Double-click an ITEM (a door, a tool, a container) and report what changed. "
        "People do not answer a double-click: to interact with someone, use "
        "popup_request or say."
    ),
    input_schema=_schema({"serial": SERIAL_SCHEMA}),
    run=_recording("use", _use),
)


def _popup_request(ctx: ToolCtx, args: dict) -> ToolResult:
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    activity = PopupRequestActivity(serial)
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


POPUP_REQUEST = ToolSpec(
    name="popup_request",
    description=(
        "Ask an object or a person for their context menu, and read the entries back "
        "with their numbers. A menu reaches you from about 18 tiles, but individual "
        "entries need you closer and arrive marked (disabled) when you are too far — "
        "and that marking is fixed at the moment you ask, so walking closer afterwards "
        "does not enable anything. Ask again from where you intend to click."
    ),
    input_schema=_schema({"serial": SERIAL_SCHEMA}),
    run=_recording("popup_request", _popup_request),
)


def _popup_select(ctx: ToolCtx, args: dict) -> ToolResult:
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    activity = PopupSelectActivity(serial, int(args["index"]))
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


POPUP_SELECT = ToolSpec(
    name="popup_select",
    description=(
        "Choose an entry by number from the menu you last requested. The menu closes "
        "the moment you answer, so a second attempt has nothing to click — request it "
        "again first. Reports what the choice actually did."
    ),
    input_schema=_schema({
        "serial": SERIAL_SCHEMA,
        "index": {"type": "integer", "minimum": 0, "maximum": 31,
                  "description": "the [n] from the menu"},
    }),
    run=_recording("popup_select", _popup_select),
)


def _pick_up(ctx: ToolCtx, args: dict) -> ToolResult:
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    amount = _opt(args, "amount")
    activity = PickUpActivity(serial, None if amount is None else int(amount))
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


PICK_UP = ToolSpec(
    name="pick_up",
    description=(
        "Lift an item onto your cursor. Omit amount (send null) to take the WHOLE "
        "stack; give a number to split one, and the part you leave behind gets a new "
        "serial which the result names. Your cursor holds one item at a time. Something "
        "lying on the ground has to be within 2 tiles."
    ),
    input_schema=_schema({
        "serial": SERIAL_SCHEMA,
        "amount": _nullable({
            "type": "integer", "minimum": 1,
            "description": "null takes the whole stack",
        }),
    }),
    run=_recording("pick_up", _pick_up),
)


def _drop_into(ctx: ToolCtx, args: dict) -> ToolResult:
    container, refusal = _serial(ctx, args, "container")
    if refusal is not None:
        return refusal
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    held = getattr(ctx.snapshot(), "held", None)
    activity = DropIntoActivity(container, serial)
    result = _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))
    # §1.3's `banked`. Only the bank box: a drop into your own pack is not a deed, and
    # the box is the one container the verdict is taken over (`judge.py:132-155`). The
    # serial is what LANDED, read off the cursor from BEFORE the drop, because after it
    # the cursor is empty and `serial` may have been null.
    if result.outcome is not None and result.outcome.kind == "done":
        box = getattr(getattr(ctx.snapshot(), "bank", None), "box_serial", None)
        if box is not None and container == box:
            landed = serial if serial is not None else getattr(held, "serial", None)
            deeds_mod.note("banked", serial=landed,
                           graphic=getattr(held, "graphic", None),
                           detail=(result.text or "").split("\n", 1)[0][:200])
    return result


DROP_INTO = ToolSpec(
    name="drop_into",
    description=(
        "Put what your cursor holds into a container. Give the container's serial; the "
        "item is whatever you are holding (pass serial to be explicit). If the "
        "container will not take it the item comes back to where you got it and the "
        "result says so — a bank box only accepts drops while it is open."
    ),
    input_schema=_schema({
        "container": dict(SERIAL_SCHEMA,
                          description="the container to drop into"),
        "serial": dict(NULLABLE_SERIAL,
                       description="null means whatever is on your cursor"),
    }),
    run=_recording("drop_into", _drop_into),
)


def _drop_at(ctx: ToolCtx, args: dict) -> ToolResult:
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    x, y = _opt(args, "x"), _opt(args, "y")
    activity = DropAtActivity(None if x is None else int(x),
                              None if y is None else int(y), serial)
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


DROP_AT = ToolSpec(
    name="drop_at",
    description=(
        "Put what your cursor holds on the ground. Null x and y drop it at your feet; "
        "a tile more than 2 away is out of reach."
    ),
    input_schema=_schema({
        "x": _nullable({"type": "integer", "description": "null means your own tile"}),
        "y": _nullable({"type": "integer", "description": "null means your own tile"}),
        "serial": dict(NULLABLE_SERIAL,
                       description="null means whatever is on your cursor"),
    }),
    run=_recording("drop_at", _drop_at),
)


def _wait(ctx: ToolCtx, args: dict) -> ToolResult:
    seconds = int(args["seconds"])
    return _run(ctx, WaitActivity(seconds, tick_s=ctx.loop.tick_s))


WAIT = ToolSpec(
    name="wait",
    description=(
        "Do nothing for a few seconds and report what changed while you waited. Use it "
        "when you have asked for something and the answer has not arrived yet."
    ),
    input_schema=_schema({
        "seconds": {"type": "integer", "minimum": 1, "maximum": 10},
    }),
    run=_recording("wait", _wait),
    read_only=True,
)


#: The whole vocabulary. Count it with `len(TOOLS_V0)` — never write the number down,
#: because a list and a hard-coded count drift and the SDK's `allowed_tools` assertion
#: is the thing that would then be quietly wrong (§D8).
TOOLS_V0: tuple[ToolSpec, ...] = (
    LOOK,
    WALK_TO,
    WALK,
    SAY,
    USE,
    POPUP_REQUEST,
    POPUP_SELECT,
    PICK_UP,
    DROP_INTO,
    DROP_AT,
    WAIT,
)

TOOL_NAMES: tuple[str, ...] = tuple(spec.name for spec in TOOLS_V0)


def by_name(name: str) -> ToolSpec:
    """Look one up. Raises `KeyError` — a name that is not here is a bug, not input."""
    for spec in TOOLS_V0:
        if spec.name == name:
            return spec
    raise KeyError(name)

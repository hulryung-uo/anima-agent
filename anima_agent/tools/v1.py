"""TOOLS_V1 — the eleven the PoC proved, plus the eight a day of fighting needs (§4).

Nothing in `v0.py` changes. That is the point of a second module: the bank trip
passed M 3/3, S 2/2 and P 4/4 with those eleven verbs and those exact result
phrasings, and Phase 1 has to be able to read a Phase 0 transcript next to a Phase 1
one. So the eleven are imported whole and the count is `len(TOOLS_V1)`, never a
number written down (§D8).

The eight are `war_mode`, `attack`, `loot`, `equip`, `target`, `vendor_buy`,
`vendor_sell` and `wait_for_event`, and choosing them was mostly choosing what NOT to
build:

**No `bank_gold`, no `hunt`, no `restock`.** anima2 has all three as FSMs and §1.2
declines to vendor any of them. The bank trip already works out of `popup_request` +
`pick_up` + `drop_into`; a composite tool would delete the evidence that it does.

**No tool turns a reflex off** (§2.4 rule 4), and none reports the judge. The model
can see the gold in the bank box because gold in a bank box is an observation; it
cannot see whether that counts as a pass.

**One guardrail, written down.** `attack` refuses a target whose notoriety is not in
`HOSTILE_NOTORIETY` — the innocents in this fixture are the shopkeeper, the healer
and the banker, and killing one ends the day for reasons that have nothing to do with
the experiment. It is recorded in `meta.json` as `guardrails: ["no_innocent_attack"]`
so that the single place this harness protects itself from the model is a fact in the
run log rather than a rule hidden in a tool (§4).

The split between this module and `body/activities.py` is exactly `v0.py`'s: here
lives the seam between a JSON schema and a body — parse, refuse an unknown serial
before sending it, convert a second-budget into ticks — and every judgement about
what actually happened lives in the activity.
"""

from __future__ import annotations

from typing import Any

from ..anima2.constants import HOSTILE_NOTORIETY
from ..body import activities as act
from ..memory import deeds as deeds_mod
from ..body.activities import (
    AttackActivity,
    EquipActivity,
    LootActivity,
    TargetActivity,
    VendorBuyActivity,
    VendorSellActivity,
    WaitForEventActivity,
    WarModeActivity,
)
from .spec import SERIAL_SCHEMA, ToolCtx, ToolResult, ToolSpec
from .v0 import (
    DEFAULT_BUDGET_S,
    NULLABLE_SERIAL,
    TOOLS_V0,
    _budget,
    _nullable,
    _opt,
    _recording,
    _run,
    _schema,
    _serial,
    make_report_fn,
)

__all__ = [
    "ATTACK",
    "EQUIP",
    "LOOT",
    "TARGET",
    "TOOLS_V1",
    "TOOL_GROUPS",
    "TOOL_NAMES_V1",
    "VENDOR_BUY",
    "VENDOR_SELL",
    "WAIT_FOR_EVENT",
    "WAR_MODE",
    "by_name",
    "make_report_fn",
]

#: The bounds §4 puts on what the model may ask `attack` for. The budgets themselves
#: — `ATTACK_DEADLINE_S`, `LOOT_DEADLINE_S`, `VENDOR_DEADLINE_S` — live in
#: `activities.py`, beside the machinery that spends them. A second copy here would be
#: a number with two homes, which is the shape §1.2(b) traces a class of anima2 deaths
#: to; this module reads them through `act.`.
ATTACK_MIN_S = 5
ATTACK_MAX_S = 120

#: A four-hex-digit item art, as a string for the same reason serials are (§D19):
#: the model copies `0x0E21` verbatim out of the report and never has to know
#: whether this side wanted a decimal.
GRAPHIC_SCHEMA: dict[str, Any] = {
    "type": "string",
    "pattern": "^(0x[0-9A-Fa-f]{1,4}|[0-9]{1,5})$",
}
NULLABLE_GRAPHIC: dict[str, Any] = {"anyOf": [GRAPHIC_SCHEMA, {"type": "null"}]}


def _is_self(ctx: ToolCtx, raw: Any) -> bool:
    """Is this argument our own serial?  See `_target`."""
    if raw is None:
        return False
    obs = ctx.snapshot().obs
    if obs is None:
        return False
    try:
        return int(str(raw), 0) == obs.player.serial
    except ValueError:
        return False


def _graphic(args: dict, key: str) -> tuple[int | None, ToolResult | None]:
    """Parse a graphic argument. Unlike a serial there is nothing to check it
    against — a graphic the world does not contain is a perfectly good thing to ask a
    vendor for, and the answer to that question is what `no_offer` is."""
    raw = _opt(args, key)
    if raw is None:
        return None, None
    try:
        return int(str(raw), 0), None
    except ValueError:
        text = f"Input validation error: {key} must be hex (0x...) or decimal"
        return None, ToolResult(ok=False, text=text,
                                outcome=act.Outcome("schema_rejected", text))


def _corpse_contents(ctx: ToolCtx, corpse: int) -> int:
    """How many items the corpse holds NOW, read off the observation, not off the text.

    §1.3's `emptied` is "`loot` came back `no_change`, or it took the last thing", and
    the second half is a fact about the world after the call rather than a phrase in
    the result. `LootActivity` puts `taken` in `Outcome.data` and not `left`
    (`body/activities.py:1706-1712`), and `activities.py` is not this task's file — so
    the count is taken here, from the snapshot the tool already has.
    """
    obs = getattr(ctx.snapshot(), "obs", None)
    if obs is None:
        return -1
    return sum(1 for item in (getattr(obs, "items", ()) or ())
               if getattr(item, "container", None) == corpse)


# --- fighting -------------------------------------------------------------------------

def _war_mode(ctx: ToolCtx, args: dict) -> ToolResult:
    activity = WarModeActivity(bool(args["on"]))
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


WAR_MODE = ToolSpec(
    name="war_mode",
    description=(
        "Draw or sheathe your weapon. You only land blows in war mode, and `attack` "
        "turns it on by itself — this is here for turning it OFF, because walking a "
        "town with a drawn weapon changes how people there treat you. Reports what "
        "your stance actually is afterwards, which is not always what you asked for."
    ),
    input_schema=_schema({
        "on": {"type": "boolean", "description": "true draws, false sheathes"},
    }),
    run=_recording("war_mode", _war_mode),
)


def _attack(ctx: ToolCtx, args: dict) -> ToolResult:
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    seconds = _opt(args, "max_seconds")
    seconds = act.ATTACK_DEADLINE_S if seconds is None else float(seconds)
    activity = AttackActivity(serial, act.ticks_for(seconds, ctx.loop.tick_s))
    return _run(ctx, activity)


ATTACK = ToolSpec(
    name="attack",
    description=(
        "Fight one creature until it dies or your time runs out. Draws your weapon if "
        "it is sheathed, walks you into reach — the server will NOT close the distance "
        "for you — and then keeps swinging. Blocks for up to max_seconds, so pick a "
        "number you are willing to be unable to react for; you will still be "
        "interrupted if something needs your body sooner. Comes back with one of: it "
        "died and here is its corpse, time ran out and here are both health bars, or "
        "the way is blocked and here is the tile. Someone who is not an enemy is "
        "refused, with their standing in the reason."
    ),
    input_schema=_schema({
        "serial": SERIAL_SCHEMA,
        "max_seconds": _nullable({
            "type": "integer", "minimum": ATTACK_MIN_S, "maximum": ATTACK_MAX_S,
            "description": f"null means {act.ATTACK_DEADLINE_S:g}",
        }),
    }),
    run=_recording("attack", _attack),
)


def _loot(ctx: ToolCtx, args: dict) -> ToolResult:
    corpse, refusal = _serial(ctx, args, "corpse")
    if refusal is not None:
        return refusal
    what = _opt(args, "what") or "valuables"
    activity = LootActivity(corpse, what)
    result = _run(ctx, _budget(ctx, activity, act.LOOT_DEADLINE_S))
    # §1.3's `emptied`, both halves of the row: `no_change` (it opened and there was
    # nothing in it worth taking) or a `done` that left the corpse holding nothing.
    kind = result.outcome.kind if result.outcome is not None else None
    if kind == "no_change" or (kind == "done" and _corpse_contents(ctx, corpse) == 0):
        deeds_mod.note("emptied", serial=corpse,
                       where=_item_pos(ctx, corpse),
                       detail=(result.text or "").split("\n", 1)[0][:200])
    return result


LOOT = ToolSpec(
    name="loot",
    description=(
        "Open a corpse within 2 tiles and move what is inside it into your backpack. "
        "\"valuables\" takes coin and gems and leaves the rest; \"all\" takes "
        "everything. One call moves a limited number of things — if it stops early it "
        "says how many are left, and calling it again picks up where it stopped. It "
        "does not walk: a corpse further off comes back with the distance."
    ),
    input_schema=_schema({
        "corpse": dict(SERIAL_SCHEMA, description="the corpse's serial"),
        "what": {
            "anyOf": [{"type": "string", "enum": ["all", "valuables"]},
                      {"type": "null"}],
            "description": 'null means "valuables"',
        },
    }),
    run=_recording("loot", _loot),
)


def _equip(ctx: ToolCtx, args: dict) -> ToolResult:
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    layer = _opt(args, "layer")
    activity = EquipActivity(serial, None if layer is None else int(layer))
    result = _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))
    # §1.3's `worn`. `b4.py:314-315`'s `equip_worn` redo is exactly this set, and the
    # seven identical `equip` calls that open all fourteen recorded days (§0.2) are
    # what it is for.
    if result.outcome is not None and result.outcome.kind == "done":
        deeds_mod.note("worn", serial=serial,
                       detail=(result.text or "").split("\n", 1)[0][:200])
    return result


EQUIP = ToolSpec(
    name="equip",
    description=(
        "Wear or wield something out of your backpack. The layer it goes on is worked "
        "out from what it is, so leave layer null unless you are wearing something "
        "this harness has no table for. If clothing is already on that layer it is "
        "moved to your backpack first and the equip retried; if the server keeps "
        "refusing, the result names the layer and what was in the way."
    ),
    input_schema=_schema({
        "serial": SERIAL_SCHEMA,
        "layer": _nullable({
            "type": "integer", "minimum": 1, "maximum": 29,
            "description": "null infers it; 1 is a one-handed weapon",
        }),
    }),
    run=_recording("equip", _equip),
)


def _target(ctx: ToolCtx, args: dict) -> ToolResult:
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None and not _is_self(ctx, args.get("serial")):
        return refusal
    if serial is None and _is_self(ctx, args.get("serial")):
        # YOU are the one serial `known_serials` cannot contain: the player is
        # `obs.player`, never a row in `obs.mobiles`, so §7's allowed set has a hole
        # exactly where a self-targeted bandage aims. Widening `known_serials` would
        # open the same hole in `drop_into` and `pick_up`, so the exception lives
        # here, in the one tool whose whole job is answering a cursor.
        serial = ctx.snapshot().obs.player.serial
    x, y = _opt(args, "x"), _opt(args, "y")
    activity = TargetActivity(serial, None if x is None else int(x),
                              None if y is None else int(y))
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


TARGET = ToolSpec(
    name="target",
    description=(
        "Answer a target cursor — the state where the game is waiting for you to point "
        "at something. The report says when one is open. Give a serial to pick a "
        "person or an item, or an x and y to pick a spot on the ground. Refused when "
        "nothing is asking, because a cursor that is not open swallows the answer "
        "without a word."
    ),
    input_schema=_schema({
        "serial": dict(NULLABLE_SERIAL, description="what to point at"),
        "x": _nullable({"type": "integer", "description": "ground target x"}),
        "y": _nullable({"type": "integer", "description": "ground target y"}),
    }),
    run=_recording("target", _target),
)


def _item_pos(ctx: ToolCtx, serial: int) -> tuple[int, int] | None:
    obs = getattr(ctx.snapshot(), "obs", None)
    for item in (getattr(obs, "items", ()) or ()):
        if getattr(item, "serial", None) == serial:
            pos = getattr(item, "pos", None)
            if pos is not None:
                return (int(pos.x), int(pos.y))
    return None


def _note_no_offer(result: ToolResult, vendor: int | None, graphic: int | None) -> None:
    """§1.3's `no_offer`, keyed on `(vendor, graphic)` — `b4.py:317-321`'s pair.

    The pair and not the vendor alone: the redo B4 counts is "asking the same
    shopkeeper for the same art it already refused", and an armourer that has no
    bandages today still sells plate.
    """
    if result.outcome is None or result.outcome.kind != "no_offer":
        return
    if vendor is None or graphic is None:
        return
    deeds_mod.note("no_offer", serial=vendor, graphic=graphic,
                   detail=(result.text or "").split("\n", 1)[0][:200])


# --- shops ------------------------------------------------------------------------------

def _vendor_buy(ctx: ToolCtx, args: dict) -> ToolResult:
    vendor, refusal = _serial(ctx, args, "vendor")
    if refusal is not None:
        return refusal
    graphic, rejected = _graphic(args, "graphic")
    if rejected is not None:
        return rejected
    max_price = _opt(args, "max_price")
    activity = VendorBuyActivity(vendor, graphic, int(args["amount"]),
                                 None if max_price is None else int(max_price))
    result = _run(ctx, _budget(ctx, activity, act.VENDOR_DEADLINE_S))
    _note_no_offer(result, vendor, graphic)
    return result


VENDOR_BUY = ToolSpec(
    name="vendor_buy",
    description=(
        "Buy from a shopkeeper standing within 2 tiles. Name the item by its graphic "
        "— the number the report shows for an item art — and how many you want. A "
        "shop window only ever shows part of what the vendor stocks and shows a "
        "different part each time it opens, so this closes and reopens it several "
        "times before believing the vendor does not have it; if it still does not, the "
        "result says how many entries it saw across how many openings. max_price is "
        "per unit and refuses the purchase rather than overpaying."
    ),
    input_schema=_schema({
        "vendor": dict(SERIAL_SCHEMA, description="the shopkeeper"),
        "graphic": dict(GRAPHIC_SCHEMA, description="item art, e.g. 0x0E21"),
        "amount": {"type": "integer", "minimum": 1, "maximum": 100},
        "max_price": _nullable({
            "type": "integer", "minimum": 1,
            "description": "gold per unit you will not exceed; null accepts any price",
        }),
    }),
    run=_recording("vendor_buy", _vendor_buy),
)


def _vendor_sell(ctx: ToolCtx, args: dict) -> ToolResult:
    vendor, refusal = _serial(ctx, args, "vendor")
    if refusal is not None:
        return refusal
    serial, refusal = _serial(ctx, args, "serial")
    if refusal is not None:
        return refusal
    graphic, rejected = _graphic(args, "graphic")
    if rejected is not None:
        return rejected
    amount = _opt(args, "amount")
    activity = VendorSellActivity(vendor, serial, graphic,
                                  None if amount is None else int(amount))
    result = _run(ctx, _budget(ctx, activity, act.VENDOR_DEADLINE_S))
    _note_no_offer(result, vendor, graphic)
    return result


VENDOR_SELL = ToolSpec(
    name="vendor_sell",
    description=(
        "Sell to a shopkeeper standing within 2 tiles. Name one thing out of your "
        "backpack by serial, or a whole kind of thing by graphic. A shopkeeper only "
        "buys what it deals in, and its window is built out of your pack every time it "
        "opens — so reopening it changes nothing, and a refusal here means this "
        "shopkeeper genuinely does not want it. Omit amount to sell the whole stack."
    ),
    input_schema=_schema({
        "vendor": dict(SERIAL_SCHEMA, description="the shopkeeper"),
        "serial": dict(NULLABLE_SERIAL, description="one item out of your pack"),
        "graphic": dict(NULLABLE_GRAPHIC,
                        description="or a kind of item, e.g. 0x0F52"),
        "amount": _nullable({
            "type": "integer", "minimum": 1, "maximum": 60000,
            "description": "null sells the whole stack",
        }),
    }),
    run=_recording("vendor_sell", _vendor_sell),
)


# --- waiting -------------------------------------------------------------------------

def _wait_for_event(ctx: ToolCtx, args: dict) -> ToolResult:
    seconds = int(args["seconds"])
    kinds = _opt(args, "kinds") or ["any"]
    loop = ctx.loop
    activity = WaitForEventActivity(
        seconds, kinds, tick_s=loop.tick_s,
        subscribe=getattr(loop, "subscribe", None),
        unsubscribe=getattr(loop, "unsubscribe", None))
    return _run(ctx, activity)


WAIT_FOR_EVENT = ToolSpec(
    name="wait_for_event",
    description=(
        "Do nothing until something happens, and be told what it was. Cheaper than "
        "asking again and again: use it when you have nothing to do but something is "
        "coming — waiting for prey, for a wound to close, for someone to answer. Wakes "
        "on the first thing that matches kinds (damage taken or dealt, something said, "
        "a creature dying), on your own body reacting to something without you, or "
        "when the seconds run out. Says which."
    ),
    input_schema=_schema({
        "seconds": {"type": "integer", "minimum": 1, "maximum": 300},
        "kinds": {
            "anyOf": [
                {"type": "array", "minItems": 1,
                 "maxItems": len(act.WAIT_EVENT_KINDS),
                 "items": {"type": "string",
                           "enum": list(act.WAIT_EVENT_KINDS)}},
                {"type": "null"},
            ],
            "description": 'null means ["any"]',
        },
    }),
    run=_recording("wait_for_event", _wait_for_event),
    read_only=True,
)


#: The whole Phase 1 vocabulary: the PoC's eleven, unchanged, plus eight. Count it
#: with `len(TOOLS_V1)` — a list and a hard-coded number drift, and the SDK's
#: `allowed_tools` assertion would be the thing that then lied (§D8).
TOOLS_V1: tuple[ToolSpec, ...] = TOOLS_V0 + (
    WAR_MODE,
    ATTACK,
    LOOT,
    EQUIP,
    TARGET,
    VENDOR_BUY,
    VENDOR_SELL,
    WAIT_FOR_EVENT,
)

TOOL_NAMES_V1: tuple[str, ...] = tuple(spec.name for spec in TOOLS_V1)

#: §4's staged-unlock groups, DEFINED and not used. Phase 1 exposes everything —
#: PLAN §13.4's "≤8 tools a turn" is a local-model rule and Opus 5 is not one — and
#: `ToolRunner.set_exposed` has been ready since the PoC. Writing the groups down now
#: is so that switching them on in Phase 2 is visibly an EXPERIMENT CHANGE and not a
#: tidy-up somebody did on the way past.
TOOL_GROUPS: dict[str, tuple[str, ...]] = {
    "core": ("look", "walk_to", "walk", "wait", "wait_for_event", "say"),
    "fight": ("attack", "war_mode", "target", "loot", "equip"),
    "trade": ("popup_request", "popup_select", "pick_up", "drop_into", "drop_at",
              "use", "vendor_buy", "vendor_sell"),
}


def by_name(name: str) -> ToolSpec:
    """Look one up. Raises `KeyError` — a name that is not here is a bug, not input."""
    for spec in TOOLS_V1:
        if spec.name == name:
            return spec
    raise KeyError(name)


#: Re-exported so a reader of `attack`'s refusal can find the set it is checked
#: against without leaving this module (§4). Not a copy — the frozenset itself.
ATTACKABLE_NOTORIETY = HOSTILE_NOTORIETY

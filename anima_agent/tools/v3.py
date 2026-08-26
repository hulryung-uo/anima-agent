"""TOOLS_V3 — TOOLS_V2 plus the one verb crafting needs (§0.3, §2.2).

Exactly one tool is added, and §0.3 is the whole argument for why it is one and not
three. Mining is `Use` + `TargetGround` and smelting is `Use` + `TargetObject`, and
this repo has had both since the PoC (`use`, `tools/v0.py:418`; `target(x, y)`,
`tools/v1.py:258-273`). What it has never had is a way to answer a server gump: a
repo-wide grep for `GumpResponse` found the contract definition
(`anima2/contract.py:728`) and the mock's resurrection reply (`anima2/mock_ext.py`)
and nothing in between. So `gump_reply` is the hole, all of it.

**Why the activity lives here and not in `body/activities.py`.** Every other tool's
judgement lives in that module and that split is right. This one is in `v3.py` because
`v3.py` is what Phase 3 adds and `activities.py` is Phase 1's frozen surface — the
same reason `mock_ext.py` exists rather than edits to `mock_body.py`. The class below
is a `BaseActivity` like any other and moving it costs nothing but a diff.

**What `gump_reply` refuses, and the sentence it refuses with.** A `GumpResponse` sent
at no open gump is dropped by the server without a word — the same silence `target`
refuses for (`tools/v1.py:265-268`) and `popup_select` refuses for (§D16). But the
situation report renders open gumps by SERIAL only (`obs/report.py:767-769`), so a
model that has to name a `gump_id` cannot read one off the report. The refusal
therefore carries the ids that ARE open, which is this repo's idiom for a refusal: the
sentence contains the fact that fixes it (`_serial`'s "call look", `_already_dead`'s
distance). One turn, not two, and no change to a report snapshot Phase 2 pinned.
"""

from __future__ import annotations

from typing import Any

from ..anima2.contract import GumpResponse
from ..body import activities as act
from ..body.activities import BaseActivity, hex_serial
from ..body.protocols import Outcome
from .spec import SERIAL_SCHEMA, ToolCtx, ToolResult, ToolSpec, parse_serial
from .v0 import DEFAULT_BUDGET_S, _budget, _recording, _run, make_report_fn
from .v2 import TOOLS_V2, TOOL_GROUPS_V2

__all__ = [
    "GUMP_REPLY",
    "TOOLS_V3",
    "TOOL_GROUPS_V3",
    "TOOL_NAMES_V3",
    "GumpReplyActivity",
    "by_name",
    "make_report_fn",
]

#: How many switch ids one answer may carry. ServUO's `RelayGump` accepts an arbitrary
#: list; eight is the largest a craft/quest gump in this world asks for, and a bound is
#: what keeps a malformed answer a schema rejection instead of a packet.
SWITCHES_MAX = 8

#: `Button 0` is CLOSE on every ServUO gump — `MockBody.act` models it and the anima2
#: craft FSM sends it. Named here because the tool's description tells the model so.
GUMP_CLOSE_BUTTON = 0


def _gumps(snap: Any) -> list[Any]:
    obs = getattr(snap, "obs", None)
    return list(getattr(obs, "gumps", ()) or ())


def _signature(gumps: list[Any]) -> tuple:
    """What "the gump list changed" is measured on.

    Serial, id, layout and element count — because a craft gump that has just made
    something is RE-SHOWN with the same serial and the same id (anima2
    `skills/craft.py`'s MAKE-LAST loop lives on exactly that), and a reply that
    produced a dagger must not read as a reply that did nothing.
    """
    return tuple(sorted(
        (getattr(g, "serial", 0), getattr(g, "gump_id", 0), getattr(g, "layout", ""),
         len(getattr(g, "elements", ()) or ()))
        for g in gumps))


def _describe(gumps: list[Any]) -> str:
    return ", ".join(f"{hex_serial(getattr(g, 'serial', 0))} id {getattr(g, 'gump_id', 0)}"
                     for g in gumps)


class GumpReplyActivity(BaseActivity):
    """Press one button on an open gump and read the gump list back (§2.2).

    Three outcomes, and the observation decides all three. The gump this answered is
    gone -> `done`, the window closed. The list changed some other way -> `done`, the
    window changed (a craft gump re-shown after a successful make is exactly this).
    Nothing changed after the settle window -> `no_change`, and the journal lines the
    reply produced ride along on the result the way every other tool's do.
    """

    name = "gump_reply"

    def __init__(self, serial: int, gump_id: int, button: int,
                 switches: list[int] | None = None,
                 wait_ticks: int = act.POPUP_WAIT_TICKS,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(deadline_ticks=deadline_ticks or (wait_ticks + 2))
        self.serial = serial
        self.gump_id = gump_id
        self.button = button
        self.switches = list(switches or ())
        self.wait_ticks = wait_ticks
        self._before: tuple = ()

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        gumps = _gumps(snap)
        if not gumps:
            self.refuse("no gump is open — nothing is asking you anything")
            return
        match = next((g for g in gumps
                      if getattr(g, "gump_id", None) == self.gump_id
                      and getattr(g, "serial", None) == self.serial), None)
        if match is None:
            self.refuse(f"no gump {hex_serial(self.serial)} id {self.gump_id} is open "
                        f"— what is open is: {_describe(gumps)}")
            return
        self._before = _signature(gumps)
        sensed.act(GumpResponse(serial=self.serial, gump_id=self.gump_id,
                                button=self.button, switches=list(self.switches)))

    def _step(self, sensed: Any) -> Outcome | None:
        gumps = _gumps(sensed.snapshot())
        still = any(getattr(g, "gump_id", None) == self.gump_id
                    and getattr(g, "serial", None) == self.serial for g in gumps)
        now = _signature(gumps)
        if not still:
            return Outcome("done", f"gump {hex_serial(self.serial)} answered with "
                                   f"button {self.button} — the window closed",
                           {"button": self.button, "closed": True})
        if now != self._before:
            return Outcome("done", f"gump {hex_serial(self.serial)} answered with "
                                   f"button {self.button} — the window changed",
                           {"button": self.button, "closed": False})
        if self.elapsed < self.wait_ticks:
            return None
        return self._nothing()

    def on_timeout(self, sensed: Any) -> Outcome:
        return self._nothing()

    def _nothing(self) -> Outcome:
        return Outcome("no_change",
                       f"gump {hex_serial(self.serial)} is still open and unchanged "
                       f"after {self.wait_ticks} observes",
                       {"button": self.button, "closed": False})


def _gump_reply(ctx: ToolCtx, args: dict) -> ToolResult:
    # NOT `_serial`. A gump's serial is not an item and not a mobile — the
    # resurrection gump's is the PLAYER's — so §7's `known_serials` set has the same
    # hole here that it has under a self-targeted bandage (`_target`'s note). The set
    # this argument is checked against is the open gump list, and the check is in the
    # activity, where the observation is.
    try:
        serial = parse_serial(str(args["serial"]))
    except ValueError:
        text = "Input validation error: serial must be hex (0x...) or decimal"
        return ToolResult(ok=False, text=text,
                          outcome=Outcome("schema_rejected", text))
    switches = args.get("switches") or []
    activity = GumpReplyActivity(serial, int(args["gump_id"]), int(args["button"]),
                                 [int(s) for s in switches])
    return _run(ctx, _budget(ctx, activity, DEFAULT_BUDGET_S))


GUMP_REPLY = ToolSpec(
    name="gump_reply",
    description=(
        "Answer an open window the game has put in front of you — a craft menu, a "
        "quest offer, a resurrection prompt — by pressing one of its buttons. The "
        "report says which windows are open; give the serial and the id of the one you "
        "mean and the number of the button on it. Button 0 always closes a window "
        "without choosing anything. Refused when nothing is open, because a button "
        "pressed on no window is swallowed without a word; the refusal names what IS "
        "open. Some windows close when you answer and some come straight back with new "
        "contents, so the result says which of the two happened."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "serial": dict(SERIAL_SCHEMA, description="whose window it is"),
            "gump_id": {"type": "integer", "minimum": 0, "maximum": 0xFFFFFFFF,
                        "description": "the window's id, from the report or a refusal"},
            "button": {"type": "integer", "minimum": 0, "maximum": 255,
                       "description": f"{GUMP_CLOSE_BUTTON} closes it"},
            "switches": {
                "anyOf": [{"type": "array", "maxItems": SWITCHES_MAX,
                           "items": {"type": "integer", "minimum": 0}},
                          {"type": "null"}],
                "description": "checkbox/radio ids ticked on the way out; null means none",
            },
        },
        "required": ["serial", "gump_id", "button", "switches"],
        "additionalProperties": False,
    },
    run=_recording("gump_reply", _gump_reply),
)


#: Phase 3's vocabulary. `len(TOOLS_V3)`, never a literal — `v1.py:396-398`'s rule, and
#: the SDK's `allowed_tools` assertion (`llm/claude_sdk.py:862-882`) is what would lie
#: if a hard-coded count drifted. Authored skills are NOT here: they arrive per-run
#: from the library (§5.3) and are exposed the day AFTER they are registered.
TOOLS_V3: tuple[ToolSpec, ...] = TOOLS_V2 + (GUMP_REPLY,)

TOOL_NAMES_V3: tuple[str, ...] = tuple(spec.name for spec in TOOLS_V3)

#: §1.5's groups, still DEFINED and not switched on. `gump_reply` joins `trade`
#: because the windows this world puts in front of a character are a vendor's and a
#: craftsman's; the `skill` group belongs to the library (§5.3) and is not invented here.
TOOL_GROUPS_V3: dict[str, tuple[str, ...]] = dict(
    TOOL_GROUPS_V2,
    trade=TOOL_GROUPS_V2["trade"] + ("gump_reply",),
)


def by_name(name: str) -> ToolSpec:
    """Look one up. Raises `KeyError` — a name that is not here is a bug, not input."""
    for spec in TOOLS_V3:
        if spec.name == name:
            return spec
    raise KeyError(name)

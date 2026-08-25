"""The activities the tools are made of (POC-IMPL §7).

An `Activity` is one unit of body work that the loop drives an observe at a time. The
tools in `tools/v0.py` are thin wrappers: they parse arguments, submit one of these,
and attach the report. Everything that decides *what actually happened* lives here.

That split is the point of the whole design. The shard answers almost nothing: a
`WalkTo` has no reply, a `PopupSelect` outside range is dropped in silence, a `Drop`
into a closed bank box bounces with no journal line, a lift beyond two tiles simply
does not happen (§D17). So an activity never trusts that it worked — it acts, watches
the next few observations, and reports what it *saw*. When it failed, it reports the
fact that explains why (the distance, the range, the tile that is blocked) and lets
the model decide what to do about it. No activity contains a procedure.

The phrasing of every `Outcome.text` is fixed by §7's table: the report renderer and
the tool layer quote these strings, so changing one is a change to what the model
reads. Serials always render `0x%08X` (§6).

Names come from `obs/labels.py` — the same table the situation report reads, so a lift
that says `0x00000800 gold x250` and a report line that says `gold` cannot disagree.
That module depends on nothing but the vendored constants, so there is no layering
problem in reaching for it and no reason for an indirection. Popup entries need no
table at all: `anima2.cliloc` resolves them from the shard's own string file.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from ..anima2 import cliloc, obsview
from ..anima2.constants import (
    BANK_CLILOC,
    BUY_CLILOC,
    BUY_REACH,
    CORPSE_REACH,
    GOLD_GRAPHIC,
    HOSTILE_NOTORIETY,
    LOOT_GRAPHICS,
    MELEE_REACH,
    PAPERDOLL_CLILOC,
    PLATE_ARMOR_LAYERS,
    SELL_CLILOC,
    SELL_REACH,
    SWORD_GRAPHICS,
    WEAPON_LAYER,
)
from ..anima2.contract import (
    Attack,
    BuyItems,
    Click,
    Drop,
    Equip,
    ItemView,
    PickUp,
    PopupRequest,
    PopupSelect,
    Position,
    Say,
    SellItems,
    TargetGround,
    TargetObject,
    Use,
    Walk,
    WalkTo,
    WarMode,
)
from ..anima2.geometry import DIRECTION_DELTAS, chebyshev, direction_toward
from ..obs.labels import graphic_name, layer_name, notoriety_name
from .protocols import Outcome, SensedSnapshot
from .sensed import BANK_OPEN_PREFIX, bank_is_open, entry_text

#: UO's direction table, as the model is told it in the system prompt (§8).
DIR_NAMES = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

#: `anima-core::path::ROUTE_GOAL_SLOP`. A route stops this far out because the
#: destination tile is usually occupied by whatever we walked over to (§D13).
ROUTE_GOAL_SLOP = 2

#: anima2 `GoTo`'s live-calibrated stall/retry pair (§7). Six ticks with no tile
#: change is a stall; three re-issues before falling back to greedy steps.
STALL_TICKS = 6
ROUTE_RETRIES = 3
#: How many greedy `Walk`s may finish a route the slop left short.
GREEDY_STEPS = 3
#: Consecutive no-move ticks that end a greedy run.
GREEDY_GIVE_UP = 2

#: ServUO's lift/drop range (`Mobile.CheckLift`). Used only to EXPLAIN a failure —
#: the action is always sent and the observation decides (§D17).
LIFT_RADIUS = 2
#: Context menus arrive within update range but each entry has its own, much shorter,
#: usable range (§D16). Facts for the failure text, not gates.
MENU_RANGE = 18
ENTRY_REACH: dict[int, int] = {
    PAPERDOLL_CLILOC: 18,
    BANK_CLILOC: 12,
    BUY_CLILOC: 8,
    SELL_CLILOC: 8,
}

#: anima2's `BANK_SETTLE_TICKS`: how long a menu selection is given to take effect.
BANK_SETTLE_TICKS = 3
#: A lift shows up fast or not at all.
LIFT_SETTLE_TICKS = 2
#: How long `popup_request` waits for the menu packet.
POPUP_WAIT_TICKS = 5
#: `walk`'s no-move budget before it stops trying.
WALK_NO_MOVE_TICKS = 3

#: Second-budgets from §7/§4. The tool layer converts them with `ticks_for`, because
#: a tick is 0.2s against the mock and 0.4s against the shard.
WALK_TO_DEADLINE_S = 60.0
DEFAULT_DEADLINE_S = 15.0
LOOK_SETTLE_S = 0.3


def ticks_for(seconds: float, tick_s: float, *, minimum: int = 1) -> int:
    """Convert a second-budget into loop ticks.

    With `tick_s == 0` (tests) there is no clock to convert against, so one tick per
    second keeps a budget finite and deterministic rather than unbounded.
    """
    if tick_s <= 0:
        return max(minimum, int(math.ceil(seconds)))
    return max(minimum, int(math.ceil(seconds / tick_s)))


# --- naming ---------------------------------------------------------------------

def hex_serial(serial: int | None) -> str:
    """§6: serials are always `0x%08X`, so the model can copy one verbatim."""
    return "0x????????" if serial is None else f"0x{serial & 0xFFFFFFFF:08X}"


def describe_item(item: Any, amount: int | None = None) -> str:
    """`0x00000800 gold x250` — serial, name if we have one, amount if it stacks."""
    count = item.amount if amount is None else amount
    label = graphic_name(item.graphic)
    parts = [hex_serial(item.serial)]
    if label:
        parts.append(label)
    if count and count > 1:
        parts.append(f"x{count}")
    return " ".join(parts)


def describe_container(snap: SensedSnapshot, serial: int | None) -> str:
    """Name a drop target the way the report does, so both agree."""
    if serial is None:
        return "the ground"
    obs = snap.obs
    if obs is not None and serial == obs.player.serial:
        return "you"
    if obs is not None and serial == obsview.pack_serial(obs):
        return f"backpack {hex_serial(serial)}"
    if snap.bank is not None and serial == snap.bank.box_serial:
        return f"bank box {hex_serial(serial)}"
    return hex_serial(serial)


def entry_label(entry: Any) -> str:
    """A popup entry's text, resolved from the shard's own string table.

    The id arrives already offset by +3,000,000 and is used verbatim (§D16). A `#`
    prefix in a report means the Cliloc table is missing, which the run checklist
    classifies as a fixture problem rather than a model one.
    """
    text = cliloc.resolve(entry.cliloc)
    if text.startswith("[cliloc "):
        return f"#{entry.cliloc}"
    return text


# --- observation helpers ---------------------------------------------------------

def known_serials(snap: SensedSnapshot) -> set[int]:
    """§7: what a serial argument is allowed to name — plus whatever is on the cursor,
    which is in no observation at all (§D3)."""
    obs = snap.obs
    serials: set[int] = set()
    if obs is not None:
        serials |= {m.serial for m in obs.mobiles}
        serials |= {i.serial for i in obs.items}
    if snap.held is not None:
        serials.add(snap.held.serial)
    return serials


def find_item(snap: SensedSnapshot, serial: int) -> Any | None:
    obs = snap.obs
    if obs is None:
        return None
    return next((i for i in obs.items if i.serial == serial), None)


def find_mobile(snap: SensedSnapshot, serial: int) -> Any | None:
    obs = snap.obs
    if obs is None:
        return None
    return next((m for m in obs.mobiles if m.serial == serial), None)


def ground_position(snap: SensedSnapshot, item: Any) -> Any | None:
    """Where an item really is, by walking its container chain to the ground.

    **Never use `ItemView.distance` for a range check.** For anything inside a
    container it is computed from gump coordinates and means nothing (§D18); a tool
    that trusted it would refuse a lift from its own backpack and allow one from
    across the street.
    """
    obs = snap.obs
    if obs is None:
        return None
    seen: set[int] = set()
    current = item
    while True:
        if current.container is None:
            return current.pos
        if current.container == obs.player.serial:
            return obs.player.pos
        mobile = next((m for m in obs.mobiles if m.serial == current.container), None)
        if mobile is not None:
            return mobile.pos
        parent = next((i for i in obs.items if i.serial == current.container), None)
        if parent is None or parent.serial in seen:
            return None
        seen.add(parent.serial)
        current = parent


def reach_distance(snap: SensedSnapshot, item: Any) -> int | None:
    pos = ground_position(snap, item)
    if pos is None or snap.obs is None:
        return None
    return chebyshev(snap.obs.player.pos, pos)


def totals_by_container(snap: SensedSnapshot, graphic: int) -> dict[int | None, int]:
    """Per-container totals of one graphic — the unit in which a merge is visible."""
    totals: dict[int | None, int] = {}
    obs = snap.obs
    for item in (obs.items if obs is not None else ()):
        if item.graphic == graphic:
            totals[item.container] = totals.get(item.container, 0) + item.amount
    return totals


def drop_target_kind(snap: SensedSnapshot, container: int) -> str:
    """`pack` / `bank` / `container` / `mobile` / `unknown`.

    Acceptance is by container CHAIN, not by one serial: a bag inside the pack is a
    legal target and so is a bag inside the bank box. Whether the box is *open* is
    deliberately not checked here — the server answers that by bouncing, and the
    activity reports what it observed rather than predicting it (§7).
    """
    obs = snap.obs
    if obs is None:
        return "unknown"
    if container == obsview.pack_serial(obs):
        return "pack"
    if container == obsview.bank_serial(obs) or container == (
            snap.bank.box_serial if snap.bank else None):
        return "bank"
    if any(m.serial == container for m in obs.mobiles):
        return "mobile"
    item = find_item(snap, container)
    if item is None:
        return "unknown"
    seen: set[int] = set()
    current = item
    while True:
        if current.container == obs.player.serial:
            return "container"
        if current.container is None:
            return "unknown"          # a chest on the floor: not ours to reason about
        parent = find_item(snap, current.container)
        if parent is None or parent.serial in seen:
            return "unknown"
        seen.add(parent.serial)
        current = parent


def terrain_blocked(terrain: Any, x: int, y: int) -> bool | None:
    """`True`/`False` inside the window, `None` outside it or with no terrain at all.

    `None` matters: "I cannot see that tile" is a different answer from "that tile is
    walkable", and a result line that conflated them would be inventing a fact.
    """
    if not isinstance(terrain, dict):
        return None
    try:
        ox, oy = terrain["origin"]
        side = int(terrain["side"])
        walk = terrain["walk"]
    except (KeyError, TypeError, ValueError):
        return None
    # `origin` is the window's TOP-LEFT corner (anima-core `TerrainView`), so there is
    # no radius in this arithmetic. Adding one shifts the whole map by six tiles, which
    # is self-consistent against a mock that makes the same mistake and wrong against
    # every shard — found live on Day 4.
    ix, iy = x - ox, y - oy
    if not (0 <= ix < side and 0 <= iy < side):
        return None
    index = iy * side + ix
    if index >= len(walk):
        return None
    return walk[index] == "#"


def wall_run(terrain: Any, x: int, y: int) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """The straight blocked run through `(x, y)`, if there is one worth naming.

    A blocked tile on its own tells the model to step around it; a run of nine tells
    it which way round. Reported only when it is at least two long and only from what
    the terrain window actually shows.
    """
    if terrain_blocked(terrain, x, y) is not True:
        return None
    best: tuple[tuple[int, int], tuple[int, int]] | None = None
    for dx, dy in ((0, 1), (1, 0)):
        x0, y0 = x, y
        while terrain_blocked(terrain, x0 - dx, y0 - dy) is True:
            x0, y0 = x0 - dx, y0 - dy
        x1, y1 = x, y
        while terrain_blocked(terrain, x1 + dx, y1 + dy) is True:
            x1, y1 = x1 + dx, y1 + dy
        length = max(abs(x1 - x0), abs(y1 - y0)) + 1
        if length < 2:
            continue
        if best is None or length > max(abs(best[1][0] - best[0][0]),
                                        abs(best[1][1] - best[0][1])) + 1:
            best = ((x0, y0), (x1, y1))
    return best


def describe_changes(before: SensedSnapshot, after: SensedSnapshot) -> list[str]:
    """A short `+`/`-` diff of two snapshots — what `wait` and `use` report.

    Deliberately structural (serials, amounts, position, cursor, menus) rather than
    interpreted. `wait` exists so the model can see whether anything moved; telling it
    what the movement *meant* would be this layer deciding.
    """
    lines: list[str] = []
    b, a = before.obs, after.obs
    if b is None or a is None:
        return lines
    if (b.player.pos.x, b.player.pos.y) != (a.player.pos.x, a.player.pos.y):
        lines.append(f"moved ({b.player.pos.x},{b.player.pos.y})"
                     f"→({a.player.pos.x},{a.player.pos.y})")
    was = {i.serial: i for i in b.items}
    now = {i.serial: i for i in a.items}
    bank_serial = after.bank.box_serial if after.bank else None
    for serial in now.keys() - was.keys():
        item = now[serial]
        if serial == bank_serial:
            lines.append(f"+bank box {hex_serial(serial)} visible")
        else:
            lines.append(f"+{describe_item(item)} in {describe_container(after, item.container)}")
    for serial in was.keys() - now.keys():
        lines.append(f"-{hex_serial(serial)}")
    for serial in was.keys() & now.keys():
        if was[serial].amount != now[serial].amount:
            lines.append(f"{hex_serial(serial)} x{was[serial].amount}→x{now[serial].amount}")
        elif was[serial].container != now[serial].container:
            lines.append(f"{hex_serial(serial)} → {describe_container(after, now[serial].container)}")
    if (before.held is None) != (after.held is None):
        lines.append("cursor empty" if after.held is None
                     else f"cursor holds {hex_serial(after.held.serial)}")
    if (b.popup is None) != (a.popup is None):
        lines.append("popup closed" if a.popup is None else "popup opened")
    return lines


def journal_lines(before: SensedSnapshot, after: SensedSnapshot) -> list[str]:
    """Journal text that arrived between two snapshots."""
    seen = {seq for seq, _ in before.journal}
    return [f"{entry.name}: {entry_text(entry)}".strip(": ")
            for seq, entry in after.journal if seq not in seen]


# --- the activity base ------------------------------------------------------------

class BaseActivity:
    """Shared plumbing: the call counter, the deadline, and an early refusal.

    `step` is called once on the tick `start` ran — with the observation `start` saw,
    before its action could land — and once per observe after that. `elapsed` is
    therefore "observations since my action", which is what every settle budget below
    is counted in.
    """

    name = "activity"

    def __init__(self, *, deadline_ticks: int) -> None:
        self.deadline_ticks = deadline_ticks
        self._calls = 0
        self._refusal: Outcome | None = None

    @property
    def elapsed(self) -> int:
        return max(0, self._calls - 1)

    def refuse(self, text: str) -> None:
        """Decline before acting. Delivered on the first `step`, so it costs no tick."""
        self._refusal = Outcome("refused", text)

    def start(self, sensed: Any) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def step(self, sensed: Any) -> Outcome | None:
        self._calls += 1
        if self._refusal is not None:
            return self._refusal
        return self._step(sensed)

    def _step(self, sensed: Any) -> Outcome | None:  # pragma: no cover - overridden
        raise NotImplementedError


class _SettleActivity(BaseActivity):
    """An activity that sends one action and reads the world `settle_ticks` later."""

    def __init__(self, *, settle_ticks: int, deadline_ticks: int) -> None:
        super().__init__(deadline_ticks=deadline_ticks)
        self.settle_ticks = settle_ticks
        self.before: SensedSnapshot | None = None

    def settled(self) -> bool:
        return self.elapsed >= self.settle_ticks

    def settle_window(self, sensed: Any) -> str:
        """How long we waited, in whatever unit is honest here.

        Seconds when the loop has a clock (`1s`, as §7's examples read); ticks when it
        does not, which is the test harness at `tick_s=0` — reporting "0s" there would
        be a number that means nothing.
        """
        tick_s = max(getattr(sensed, "tick_s", 0.0) or 0.0, 0.0)
        seconds = self.settle_ticks * tick_s
        if seconds >= 0.5:
            return f"{seconds:.0f}s"
        return f"{self.settle_ticks} ticks"


# --- walking -----------------------------------------------------------------------

class WalkToActivity(BaseActivity):
    """Route to `(x, y)` and report where it actually got to (§7, §D11, §D13).

    The shard's `WalkTo` starts a route and then says nothing at all: no "arrived", no
    "blocked", no "there is no path" (`contract.WalkTo`'s own docstring says so). Every
    line below is therefore inferred from position deltas — a stall is six ticks with
    no tile change, and what to do about one depends on how far out we are.

    Arrival is `chebyshev <= reach` with `reach` defaulting to the route's own slop,
    because the tile you asked for usually has the banker standing on it.
    """

    name = "walk_to"

    def __init__(self, x: int, y: int, reach: int = ROUTE_GOAL_SLOP,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(deadline_ticks=deadline_ticks
                         or ticks_for(WALK_TO_DEADLINE_S, 0.2))
        self.goal = (x, y)
        self.reach = reach
        self._last: tuple[int, int] | None = None
        self._still = 0
        self._tiles = 0
        self._issues = 0
        self._greedy_left = 0
        self._greedy = False

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        pos = self._pos(snap)
        self._last = pos
        if self._dist(pos) <= self.reach:
            return                      # already there; `step` says so this same tick
        sensed.act(WalkTo(x=self.goal[0], y=self.goal[1]))
        self._issues = 1

    def finish(self, sensed: Any) -> None:
        """Every exit cancels the route — arrival, block, timeout, interruption alike.

        A route left running keeps walking after the tool has answered, so the next
        report describes a position the model was never told about (§7).
        """
        sensed.cancel_route()

    def _step(self, sensed: Any) -> Outcome | None:
        snap = sensed.snapshot()
        pos = self._pos(snap)
        if self._last is not None and pos != self._last:
            self._tiles += chebyshev(Position(*self._last), Position(*pos))
            self._still = 0
        elif self.elapsed >= 1:
            self._still += 1
        self._last = pos

        if self._dist(pos) <= self.reach:
            return self._arrived(snap, pos)
        if self._greedy:
            return self._greedy_step(sensed, snap, pos)
        if self._still < STALL_TICKS:
            return None
        if self._dist(pos) <= ROUTE_GOAL_SLOP:
            # The route did its job and stopped at its own slop; the caller wanted
            # closer. A few greedy steps finish what A* deliberately left short.
            self._enter_greedy(GREEDY_STEPS)
            return None
        if self._issues < ROUTE_RETRIES:
            sensed.act(WalkTo(x=self.goal[0], y=self.goal[1]))
            self._issues += 1
            self._still = 0
            return None
        self._enter_greedy(max(GREEDY_STEPS, min(self._dist(pos), 8)))
        return None

    def on_timeout(self, sensed: Any) -> Outcome:
        pos = self._pos(sensed.snapshot())
        return Outcome("timeout", f"timeout: moved {self._tiles} tiles, now ({pos[0]},{pos[1]})",
                       {"tiles": self._tiles, "pos": pos})

    # -- internals --

    def _pos(self, snap: SensedSnapshot) -> tuple[int, int]:
        p = snap.obs.player.pos
        return (p.x, p.y)

    def _dist(self, pos: tuple[int, int]) -> int:
        return chebyshev(Position(*pos), Position(*self.goal))

    def _enter_greedy(self, budget: int) -> None:
        self._greedy = True
        self._greedy_left = budget
        self._still = 0

    def _greedy_step(self, sensed: Any, snap: SensedSnapshot,
                     pos: tuple[int, int]) -> Outcome | None:
        if self._still >= GREEDY_GIVE_UP or self._greedy_left <= 0:
            return self._blocked(snap, pos)
        sensed.act(Walk(dir=direction_toward(Position(*pos), Position(*self.goal))))
        self._greedy_left -= 1
        return None

    def _arrived(self, snap: SensedSnapshot, pos: tuple[int, int]) -> Outcome:
        dist = self._dist(pos)
        if dist == 0:
            text = f"arrived: at ({pos[0]},{pos[1]})"
        else:
            text = (f"arrived: at ({pos[0]},{pos[1]}), {dist} tiles "
                    f"from ({self.goal[0]},{self.goal[1]})")
            occupant = next(
                (m for m in snap.obs.mobiles if (m.pos.x, m.pos.y) == self.goal), None)
            if occupant is not None:
                text += f" (that tile is occupied by {hex_serial(occupant.serial)})"
        return Outcome("arrived", text, {"pos": pos, "dist": dist, "tiles": self._tiles})

    def _blocked(self, snap: SensedSnapshot, pos: tuple[int, int]) -> Outcome:
        direction = direction_toward(Position(*pos), Position(*self.goal))
        dx, dy = DIRECTION_DELTAS[direction]
        nxt = (pos[0] + dx, pos[1] + dy)
        text = (f"blocked: stopped at ({pos[0]},{pos[1]}) after {self._tiles} steps; "
                f"next step {DIR_NAMES[direction]} → ({nxt[0]},{nxt[1]})")
        if terrain_blocked(snap.terrain, *nxt) is True:
            text += " is blocked"
            run = wall_run(snap.terrain, *nxt)
            if run is not None:
                (x0, y0), (x1, y1) = run
                text += f"; wall runs ({x0},{y0})–({x1},{y1}) — see [map]"
        else:
            text += " did not move"
        return Outcome("blocked", text, {"pos": pos, "tiles": self._tiles, "next": nxt})


class WalkStepsActivity(BaseActivity):
    """`steps` tiles in one direction, counted in TILES rather than packets (§D14).

    The shard turns to face a new direction on the first `Walk` and only moves on the
    second, so a naive loop reports eight steps and moves seven tiles. This one re-issues
    when a `Walk` produced a turn instead of a move, and gives up after three ticks with
    nothing happening.
    """

    name = "walk"

    def __init__(self, direction: int, steps: int, deadline_ticks: int | None = None) -> None:
        super().__init__(deadline_ticks=deadline_ticks
                         or ticks_for(DEFAULT_DEADLINE_S, 0.2))
        self.dir = direction & 0x07
        self.steps = steps
        self._start: tuple[int, int] | None = None
        self._last: tuple[int, int] | None = None
        self._tiles = 0
        self._nomove = 0

    def start(self, sensed: Any) -> None:
        pos = self._pos(sensed.snapshot())
        self._start = self._last = pos
        sensed.act(Walk(dir=self.dir))

    def _step(self, sensed: Any) -> Outcome | None:
        snap = sensed.snapshot()
        pos = self._pos(snap)
        if pos != self._last:
            self._tiles += 1
            self._nomove = 0
            self._last = pos
            if self._tiles >= self.steps:
                return self._done(pos)
            sensed.act(Walk(dir=self.dir))
            return None
        if self.elapsed < 1:
            return None                       # the action has not been observed yet
        self._nomove += 1
        if self._nomove >= WALK_NO_MOVE_TICKS:
            return self._blocked(snap, pos)
        # One retry covers the turn: the first packet in a new direction only rotates.
        sensed.act(Walk(dir=self.dir))
        return None

    def on_timeout(self, sensed: Any) -> Outcome:
        snap = sensed.snapshot()
        return self._blocked(snap, self._pos(snap))

    def _pos(self, snap: SensedSnapshot) -> tuple[int, int]:
        p = snap.obs.player.pos
        return (p.x, p.y)

    def _tile_word(self) -> str:
        return "tile" if self._tiles == 1 else "tiles"

    def _done(self, pos: tuple[int, int]) -> Outcome:
        return Outcome("done",
                       f"moved {self._tiles} {self._tile_word()} {DIR_NAMES[self.dir]}: "
                       f"({self._start[0]},{self._start[1]})→({pos[0]},{pos[1]})",
                       {"tiles": self._tiles})

    def _blocked(self, snap: SensedSnapshot, pos: tuple[int, int]) -> Outcome:
        dx, dy = DIRECTION_DELTAS[self.dir]
        nxt = (pos[0] + dx, pos[1] + dy)
        if self._tiles == 0:
            text = (f"moved 0: step {DIR_NAMES[self.dir]} "
                    f"from ({pos[0]},{pos[1]}) is blocked")
        else:
            text = (f"moved {self._tiles} {self._tile_word()} {DIR_NAMES[self.dir]}: "
                    f"({self._start[0]},{self._start[1]})→({pos[0]},{pos[1]}); "
                    f"next step {DIR_NAMES[self.dir]} → ({nxt[0]},{nxt[1]}) is blocked")
        return Outcome("blocked", text, {"tiles": self._tiles})


# --- one action, then look ---------------------------------------------------------

class OneShot(_SettleActivity):
    """Send one action, wait `settle_ticks`, describe what changed.

    `say` and `use` are this. Neither has a reply on the wire, so "did it work" is
    answered the same way everything else is: by comparing two observations.
    """

    def __init__(self, action: Any, settle_ticks: int = BANK_SETTLE_TICKS,
                 describe: Callable[[SensedSnapshot, SensedSnapshot],
                                    "str | Outcome"] | None = None,
                 *, name: str = "one_shot", kind: str = "done",
                 deadline_ticks: int | None = None) -> None:
        super().__init__(settle_ticks=settle_ticks,
                         deadline_ticks=deadline_ticks
                         or ticks_for(DEFAULT_DEADLINE_S, 0.2))
        self.name = name
        self.action = action
        self.kind = kind
        self.describe = describe

    def start(self, sensed: Any) -> None:
        self.before = sensed.snapshot()
        sensed.act(self.action)

    def _step(self, sensed: Any) -> Outcome | None:
        if not self.settled():
            return None
        after = sensed.snapshot()
        if self.describe is not None:
            described = self.describe(self.before, after)
            # A hook that knows whether the action WORKED returns the whole Outcome;
            # `say` does, because "nobody answered" is not a success however much
            # observable state happened to change meanwhile.
            if isinstance(described, Outcome):
                return described
            text = described
        else:
            changes = describe_changes(self.before, after)
            text = ", ".join(changes) if changes else "nothing observable changed"
        kind = self.kind if text != "nothing observable changed" else "no_change"
        return Outcome(kind, text)


def say_activity(text: str, mode: str = "normal", settle_ticks: int = 2,
                 *, nearest: Callable[[SensedSnapshot], tuple[int, int] | None] | None = None
                 ) -> OneShot:
    """`say`: speak, then collect two ticks of journal (§7).

    The failure line names a distance because keyword speech has a range and the shard
    never says so — "nothing answered" and "you are too far away" look identical from
    here unless the tool supplies the fact (§D17).

    `nearest` returns `(serial, distance)` for the closest mobile, or `None`. It says
    nothing about WHAT that mobile is: deciding that some NPC is a banker would be this
    layer knowing a rule, and the useful facts — who is nearest, how far, what the range
    is — need no such claim.
    """

    def describe(before: SensedSnapshot, after: SensedSnapshot) -> Outcome:
        heard = [line for line in journal_lines(before, after) if line]
        # Our own speech echoes back; the interesting part is what it provoked.
        heard = [line for line in heard if not line.endswith(f": {text}")]
        if heard:
            return Outcome("done",
                           f'said "{text}". journal: ' + " | ".join(heard))
        detail = ""
        if nearest is not None:
            found = nearest(after)
            if found is not None:
                serial, dist = found
                detail = (f" (nearest mobile {hex_serial(serial)} is {dist} tiles away; "
                          f"keywords need ≤{ENTRY_REACH[BANK_CLILOC]})")
        return Outcome(
            "no_change",
            f'said "{text}". no keyword response within {settle_ticks} ticks{detail}')

    return OneShot(Say(text=text, mode=mode), settle_ticks=settle_ticks,
                   describe=describe, name="say")


def use_activity(serial: int, settle_ticks: int = BANK_SETTLE_TICKS) -> OneShot:
    """`use`: double-click something and report the diff. NPCs do not answer a
    double-click at all, which is why the tool description sends the model to
    `popup_request`/`say` for those (§7)."""
    return OneShot(Use(serial=serial), settle_ticks=settle_ticks, name="use")


def click_activity(serial: int, settle_ticks: int = 1) -> OneShot:
    """A bare name request. `look` batches these through `SensedBody.request_names`;
    this exists for a caller that wants one on purpose."""
    return OneShot(Click(serial=serial), settle_ticks=settle_ticks, name="click")


# --- context menus ------------------------------------------------------------------

class PopupRequestActivity(BaseActivity):
    """Ask for a context menu and wait for the packet (§7, §D16)."""

    name = "popup_request"

    def __init__(self, serial: int, wait_ticks: int = POPUP_WAIT_TICKS,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(deadline_ticks=deadline_ticks or (wait_ticks + 2))
        self.serial = serial
        self.wait_ticks = wait_ticks
        self._dist: int | None = None

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        if self.serial not in known_serials(snap):
            self.refuse(f"unknown serial {hex_serial(self.serial)}: "
                        "not in current observation — call look")
            return
        self._dist = self._distance(snap)
        sensed.act(PopupRequest(serial=self.serial))

    def _step(self, sensed: Any) -> Outcome | None:
        snap = sensed.snapshot()
        menu = snap.obs.popup if snap.obs is not None else None
        if menu is not None and menu.serial == self.serial:
            return self._menu(snap, menu)
        if self.elapsed < self.wait_ticks:
            return None
        return self._no_menu()

    def on_timeout(self, sensed: Any) -> Outcome:
        return self._no_menu()

    def _distance(self, snap: SensedSnapshot) -> int | None:
        mobile = find_mobile(snap, self.serial)
        if mobile is not None and snap.obs is not None:
            return chebyshev(snap.obs.player.pos, mobile.pos)
        item = find_item(snap, self.serial)
        return reach_distance(snap, item) if item is not None else None

    def _menu(self, snap: SensedSnapshot, menu: Any) -> Outcome:
        dist = snap.popup.fetched_at_dist if snap.popup is not None else self._dist
        entries = " ".join(
            f"[{e.index}] {entry_label(e)}" + (" (disabled)" if e.flags & 1 else "")
            for e in menu.entries)
        return Outcome("done",
                       f"menu for {hex_serial(self.serial)} (dist {dist}): {entries}",
                       {"entries": len(menu.entries)})

    def _no_menu(self) -> Outcome:
        if self._dist is not None and self._dist > MENU_RANGE:
            text = (f"no menu within {self.wait_ticks} ticks "
                    f"(target {self._dist} tiles away; menus arrive only within "
                    f"~{MENU_RANGE})")
        else:
            text = (f"no menu within {self.wait_ticks} ticks: "
                    f"{hex_serial(self.serial)} offers no context menu")
        return Outcome("no_change", text)


class PopupSelectActivity(_SettleActivity):
    """Answer an open menu by index, then find out whether it did anything (§7).

    Three things make this the most failure-prone tool in the set, and all three are
    silent: the client forgets the menu the moment it answers (`lib.rs:843`), so a
    retry has nothing to click; each entry has its own range and one outside it is
    dropped without a word; and the flags were fixed where the menu was REQUESTED, so
    walking closer does not enable anything. Every refusal below names which of those
    it is, because the shard never will.
    """

    name = "popup_select"

    def __init__(self, serial: int, index: int, settle_ticks: int = BANK_SETTLE_TICKS,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(settle_ticks=settle_ticks,
                         deadline_ticks=deadline_ticks or (settle_ticks + 3))
        self.serial = serial
        self.index = index
        self.entry: Any = None

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        popup = snap.popup
        if popup is None or popup.menu.serial != self.serial:
            self.refuse("refused: no open menu")
            return
        entry = next((e for e in popup.menu.entries if e.index == self.index), None)
        if entry is None:
            self.refuse(f"refused: no entry [{self.index}] in this menu")
            return
        if entry.flags & 1:
            if popup.stale:
                self.refuse(
                    f"refused: this menu was fetched at dist {popup.fetched_at_dist} "
                    f"where [{self.index}] was disabled — you moved; "
                    "call popup_request again")
            else:
                self.refuse(f"refused: entry [{self.index}] is disabled (out of range)")
            return
        self.entry = entry
        self.before = sensed.snapshot()
        sensed.act(PopupSelect(serial=self.serial, index=self.index))

    def _step(self, sensed: Any) -> Outcome | None:
        if not self.settled():
            return None
        after = sensed.snapshot()
        label = entry_label(self.entry)
        head = f"selected [{self.index}] {label} on {hex_serial(self.serial)}"
        if self.entry.cliloc == BANK_CLILOC:
            return self._bank_result(sensed, after, head)
        # Every selection consumes the menu, so "popup closed" is true of the hit and
        # the miss alike and tells the model nothing about which it got.
        changes = [c for c in describe_changes(self.before, after)
                   if c != "popup closed"]
        if changes:
            return Outcome("done", f"{head}. " + ", ".join(changes))
        return Outcome("no_change", f"{head}. nothing observable changed")

    def _bank_result(self, sensed: Any, after: SensedSnapshot, head: str) -> Outcome:
        confirmed = any(entry_text(e).startswith(BANK_OPEN_PREFIX)
                        for _, e in after.journal)
        if confirmed and bank_is_open(after.bank):
            count = after.bank.item_count
            count_text = f" ({count} items)" if count is not None else ""
            return Outcome(
                "done",
                f"{head}. bank box {hex_serial(after.bank.box_serial)} open{count_text}"
                " — container worn on you; drop target ok",
                {"box": after.bank.box_serial, "items": count})
        dist = self._distance(after)
        reach = ENTRY_REACH.get(self.entry.cliloc, MENU_RANGE)
        detail = f" (dist {dist}; this entry needs ≤{reach})" if dist is not None else ""
        return Outcome(
            "no_change",
            f"selected [{self.index}] but no bank confirmation within "
            f"{self.settle_ticks} ticks{detail}")

    def _distance(self, snap: SensedSnapshot) -> int | None:
        mobile = find_mobile(snap, self.serial)
        if mobile is None or snap.obs is None:
            return None
        return chebyshev(snap.obs.player.pos, mobile.pos)


# --- carrying things -----------------------------------------------------------------

class PickUpActivity(_SettleActivity):
    """Lift a stack onto the cursor and confirm it left the world (§D2, §D3).

    `amount` omitted means the whole observed stack, because the contract's default of
    1 combined with the bridge's `unwrap_or(1)` meant an omitted amount lifted a single
    coin — a deposit that looked like it worked and moved one gold (§D2).

    The action is always sent, even when the item is plainly out of reach. The server
    is the authority on its own range check, and a tool that pre-refused would be
    asserting a rule this project does not own; what the tool owes the model is the
    DISTANCE, which the failure line carries.
    """

    name = "pick_up"

    def __init__(self, serial: int, amount: int | None = None,
                 settle_ticks: int = LIFT_SETTLE_TICKS,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(settle_ticks=settle_ticks,
                         deadline_ticks=deadline_ticks or (settle_ticks + 3))
        self.serial = serial
        self.amount = amount
        self.item: Any = None
        self.want = 0

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        if snap.held is not None:
            self.refuse(f"cursor already holds {hex_serial(snap.held.serial)} — "
                        "drop_into or drop_at it first")
            return
        if self.serial not in known_serials(snap):
            self.refuse(f"unknown serial {hex_serial(self.serial)}: "
                        "not in current observation — call look")
            return
        item = find_item(snap, self.serial)
        if item is None:
            self.refuse(f"refused: {hex_serial(self.serial)} is a mobile, not an item")
            return
        self.item = item
        self.want = item.amount if self.amount is None else min(self.amount, item.amount)
        self.before = snap
        sensed.act(PickUp(serial=self.serial, amount=self.want))

    def _step(self, sensed: Any) -> Outcome | None:
        snap = sensed.snapshot()
        if find_item(snap, self.serial) is None and snap.obs is not None:
            return self._lifted(sensed, snap)
        if not self.settled():
            return None
        return self._nothing(sensed, snap)

    def on_timeout(self, sensed: Any) -> Outcome:
        return self._nothing(sensed, sensed.snapshot())

    def _lifted(self, sensed: Any, snap: SensedSnapshot) -> Outcome:
        lifted = ItemView(serial=self.serial, graphic=self.item.graphic, amount=self.want,
                          pos=self.item.pos, container=self.item.container,
                          layer=self.item.layer, distance=0)
        sensed.note_lift(lifted)
        if self.want >= self.item.amount:
            return Outcome("done",
                           f"lifted {describe_item(lifted)} onto your cursor",
                           {"serial": self.serial, "amount": self.want})
        # A partial lift SPLITS: ServUO leaves the remainder behind under a NEW serial
        # and lifts the original (§D2's `LiftItemDupe` note). Naming that serial is the
        # only way the model can act on the half it did not take.
        before = {i.serial for i in self.before.obs.items}
        rest = next((i for i in snap.obs.items
                     if i.serial not in before and i.graphic == self.item.graphic
                     and i.container == self.item.container), None)
        remainder = self.item.amount - self.want
        if rest is None:
            return Outcome("done",
                           f"lifted {self.want} of {self.item.amount}: "
                           f"{remainder} left behind", {"amount": self.want})
        label = graphic_name(rest.graphic)
        return Outcome(
            "done",
            f"lifted {self.want} of {self.item.amount}: remaining {rest.amount} "
            f"{label + ' ' if label else ''}is now {hex_serial(rest.serial)} "
            f"in {describe_container(snap, rest.container)}",
            {"amount": self.want, "remainder": rest.serial})

    def _nothing(self, sensed: Any, snap: SensedSnapshot) -> Outcome:
        """It did not lift. Say why, with the number that explains it.

        The distance is measured from the container CHAIN's ground position, never
        from `ItemView.distance`, which is gump coordinates for anything in a bag
        (§D18) and would report a coin in our own pack as being streets away.
        """
        item = find_item(snap, self.serial)
        detail = ""
        if item is not None:
            if item.container is None:
                dist = reach_distance(snap, item)
                if dist is not None and dist > LIFT_RADIUS:
                    detail = (f": {hex_serial(self.serial)} is {dist} tiles away "
                              f"(lifting needs ≤{LIFT_RADIUS})")
            if not detail:
                detail = (f": {hex_serial(self.serial)} is still in "
                          f"{describe_container(snap, item.container)}")
        return Outcome(
            "no_change",
            f"nothing happened within {self.settle_window(sensed)}{detail}")


class DropIntoActivity(_SettleActivity):
    """Put the held item into a container and judge the result from the OBSERVATION.

    Not from the acknowledgement — there is none — and not from whether the bank box
    looked open beforehand. A box closes on every step you take and its contents stay
    visible, so the only honest answer to "did it go in" is to look afterwards and see
    where the gold is (§D4). When it came back, the line says so and says why.
    """

    name = "drop_into"

    def __init__(self, container: int, serial: int | None = None,
                 settle_ticks: int = BANK_SETTLE_TICKS,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(settle_ticks=settle_ticks,
                         deadline_ticks=deadline_ticks or (settle_ticks + 3))
        self.container = container
        self.serial = serial
        self.held: Any = None
        self.baseline: dict[int | None, int] = {}
        self.target_kind = "unknown"

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        held = snap.held
        if held is None:
            self.refuse("refused: your cursor is empty — pick_up something first")
            return
        if self.serial is not None and self.serial != held.serial:
            self.refuse(f"refused: cursor holds {hex_serial(held.serial)}, "
                        f"not {hex_serial(self.serial)}")
            return
        self.target_kind = drop_target_kind(snap, self.container)
        if self.target_kind == "mobile":
            self.refuse(f"refused: {hex_serial(self.container)} is a mobile, "
                        "not a container")
            return
        if self.target_kind == "unknown":
            self.refuse(f"refused: unknown serial {hex_serial(self.container)}: "
                        "not in current observation — call look")
            return
        self.held = held
        self.before = snap
        self.baseline = totals_by_container(snap, held.graphic)
        # x=y=65535 is "no position": the server stacks it wherever the container
        # already keeps that graphic, which is what makes a merge possible.
        sensed.act(Drop(serial=held.serial, x=65535, y=65535, container=self.container))

    def _step(self, sensed: Any) -> Outcome | None:
        if not self.settled():
            return None
        after = sensed.snapshot()
        totals = totals_by_container(after, self.held.graphic)
        landed = find_item(after, self.held.serial)
        arrived = (landed is not None and landed.container == self.container) or (
            totals.get(self.container, 0) - self.baseline.get(self.container, 0)
            >= self.held.amount)
        if arrived:
            return Outcome(
                "done",
                f"{describe_item(self.held, self.held.amount)} is now in "
                f"{describe_container(after, self.container)}",
                {"container": self.container})
        origin = self.held.from_container
        back = (landed is not None and landed.container == origin) or (
            totals.get(origin, 0) - self.baseline.get(origin, 0) >= self.held.amount)
        if back:
            text = (f"bounced: {hex_serial(self.held.serial)} is back in "
                    f"{describe_container(after, origin)}")
            if self.target_kind == "bank" and not bank_is_open(after.bank):
                text += (" (bank box was closed — you walked after opening it; "
                         "re-open it)")
            return Outcome("bounced", text, {"container": origin})
        return Outcome("no_change",
                       f"nothing happened within {self.settle_window(sensed)}: "
                       f"{hex_serial(self.held.serial)} is still on your cursor")


class DropAtActivity(_SettleActivity):
    """Put the held item on the ground. Defaults to the tile you are standing on."""

    name = "drop_at"

    def __init__(self, x: int | None = None, y: int | None = None,
                 serial: int | None = None, settle_ticks: int = BANK_SETTLE_TICKS,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(settle_ticks=settle_ticks,
                         deadline_ticks=deadline_ticks or (settle_ticks + 3))
        self.x = x
        self.y = y
        self.serial = serial
        self.held: Any = None
        self.baseline = 0

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        held = snap.held
        if held is None:
            self.refuse("refused: your cursor is empty — pick_up something first")
            return
        if self.serial is not None and self.serial != held.serial:
            self.refuse(f"refused: cursor holds {hex_serial(held.serial)}, "
                        f"not {hex_serial(self.serial)}")
            return
        pos = snap.obs.player.pos
        self.x = pos.x if self.x is None else self.x
        self.y = pos.y if self.y is None else self.y
        dist = chebyshev(pos, Position(self.x, self.y))
        if dist > LIFT_RADIUS:
            self.refuse(f"refused: ({self.x},{self.y}) is {dist} tiles away "
                        f"(ground drops need ≤{LIFT_RADIUS})")
            return
        self.held = held
        self.before = snap
        self.baseline = self._on_tile(snap, held.graphic)
        sensed.act(Drop(serial=held.serial, x=self.x, y=self.y, z=pos.z,
                        container=0xFFFFFFFF))

    def _step(self, sensed: Any) -> Outcome | None:
        if not self.settled():
            return None
        after = sensed.snapshot()
        if self._on_tile(after, self.held.graphic) - self.baseline >= self.held.amount:
            return Outcome(
                "done",
                f"{describe_item(self.held, self.held.amount)} is now on the ground "
                f"at ({self.x},{self.y})",
                {"pos": (self.x, self.y)})
        return Outcome("no_change",
                       f"nothing happened within {self.settle_window(sensed)}: "
                       f"{hex_serial(self.held.serial)} is still on your cursor")

    def _on_tile(self, snap: SensedSnapshot, graphic: int) -> int:
        obs = snap.obs
        if obs is None:
            return 0
        return sum(i.amount for i in obs.items
                   if i.container is None and i.graphic == graphic
                   and (i.pos.x, i.pos.y) == (self.x, self.y))


# --- waiting and looking ---------------------------------------------------------------

class WaitActivity(BaseActivity):
    """Do nothing for a while and report what changed anyway (§7).

    A 200ms observe loop rather than a sleep, so a journal line that arrives mid-wait
    lands in the ring instead of being lost — and so the wait cannot outlive the
    transport's own eight-second timeout.
    """

    name = "wait"

    def __init__(self, seconds: float, tick_s: float = 0.2,
                 ticks: int | None = None) -> None:
        wait_ticks = ticks if ticks is not None else ticks_for(seconds, tick_s)
        super().__init__(deadline_ticks=wait_ticks + 2)
        self.seconds = seconds
        self.ticks = wait_ticks
        self.before: SensedSnapshot | None = None

    def start(self, sensed: Any) -> None:
        self.before = sensed.snapshot()

    def _step(self, sensed: Any) -> Outcome | None:
        if self.elapsed < self.ticks:
            return None
        return self._report(sensed)

    def on_timeout(self, sensed: Any) -> Outcome:
        return self._report(sensed)

    def _report(self, sensed: Any) -> Outcome:
        changes = describe_changes(self.before, sensed.snapshot())
        seconds = f"{self.seconds:g}s"
        if changes:
            return Outcome("done", f"waited {seconds}. changes: " + ", ".join(changes))
        return Outcome("no_change", f"waited {seconds}. no observable change")


class LookActivity(BaseActivity):
    """Refresh, and ask nameless neighbours who they are (§7, §D15).

    The result text is empty on purpose: `look`'s answer IS the situation report the
    tool layer appends, and a summary line above it would only be a worse copy.
    """

    name = "look"

    def __init__(self, tick_s: float = 0.2, settle_ticks: int | None = None) -> None:
        wait = settle_ticks if settle_ticks is not None else ticks_for(
            LOOK_SETTLE_S, tick_s)
        super().__init__(deadline_ticks=wait + 2)
        self.settle_ticks = wait
        self.clicked: list[int] = []

    def start(self, sensed: Any) -> None:
        self.clicked = sensed.request_names()

    def _step(self, sensed: Any) -> Outcome | None:
        if self.clicked and self.elapsed < self.settle_ticks:
            return None                      # give the name packets time to arrive
        return Outcome("done", "", {"named": list(self.clicked)})

    def on_timeout(self, sensed: Any) -> Outcome:
        return Outcome("done", "", {"named": list(self.clicked)})


# --- Phase 1: fighting, looting, wearing, trading, waiting (PHASE1-IMPL §4) ---------
#
# Eight more activities, and one line of policy running through all of them: **the
# tool's return IS the reset** (§1.2(d)). anima2's approach budget, flee budget and
# prey budget were all lifetime caps because they reset only on succeeding, and a
# warrior that could neither arrive nor move spent its whole day inside six blocked
# steps. Every budget below lives inside one call: it is spent, the tool comes back
# with what it saw, and the next decision is the model's. That is why none of these
# classes carries a cooldown across calls, and why `hunt.py:214`'s
# `giveup_cooldown_ticks 30` and `market.py:212`'s `VENDOR_DRY_BACKOFF 180` are the
# two upstream constants deliberately NOT carried over — a backoff the model cannot
# see is a rule, and §1.2 puts "shall I go back to that vendor" on the model's side.
#
# `hunt.py:196`'s `stall_limit` and `market.py:176,179`'s `MOBILE_SEARCH_RADIUS` /
# `FIND_MOBILE_TIMEOUT` are absent for a different reason: they belong to walking to
# a corpse and to finding a vendor mobile after a route, and neither activity does
# that. `loot` and `vendor_buy` are handed a serial the model read off the report and
# refuse out of reach with the distance in the line — the walk is `walk_to`'s job and
# saying so is what keeps these from becoming the composite FSMs §1.2 declines to
# vendor.

#: `skills/combat.py:38` — a sword reaches one tile, and the server will not walk you
#: into that tile (§1.2(e)). `MELEE_REACH` is the constant; these are the budgets the
#: approach spends getting there.
#: `skills/combat.py:44`: consecutive ticks with no tile change before the approach is
#: abandoned for a while.
APPROACH_STALL_LIMIT = 6
#: `skills/combat.py:54`: how long the abandoned approach stands down before it is
#: tried again. Upstream this was a per-tick memory value; here it is a countdown
#: inside one `attack` call, and the swings keep going out while it runs.
APPROACH_RETRY_TICKS = 30
#: How many walk-in attempts one `attack` call makes before it comes back `blocked`.
#: Two: the first stall may be a neighbour crossing the tile, the second is a wall.
APPROACH_ATTEMPTS = 2
#: How often `Attack` is re-issued while in reach. The server keeps swinging on its
#: own; the re-issue exists for the tick the target changed under us.
ATTACK_REISSUE_TICKS = 8
#: `WarMode` lands or does not within a couple of observes — there is no reply.
WAR_SETTLE_TICKS = 2

#: `skills/hunt.py:203`: how long a `Use`d corpse is given before its contents are
#: trusted to be visible. ServUO sends 0x3C on open, not on sight.
CORPSE_OPEN_SETTLE_TICKS = 3
#: `skills/hunt.py:207`: how many times a corpse showing nothing at all is re-`Use`d
#: before "nothing here" is accepted as the answer.
CORPSE_OPEN_ATTEMPTS = 2
#: `skills/hunt.py:210`: lift-then-place attempts one `loot` call spends.
LOOT_ATTEMPTS = 6
#: `skills/recovery.py:57`: the cap on how many items one pass moves.
MAX_LOOTED_ITEMS = 64
#: `skills/recovery.py:56`: ticks a moved item gets to land before the move is judged
#: failed — exact landing OR a same-graphic total that rose, because a stack merges
#: and never comes back under its own serial (`recovery.py:533-605`).
ITEM_VERIFY_TICKS = 4

#: `skills/warrior.py:322`'s `_MAX_EQUIP_TRIES`. A layer the server will not fill —
#: an undroppable starter garment — must not wedge anything, so the piece is
#: abandoned and the reason is reported.
MAX_EQUIP_TRIES = 3
#: How long an `Equip` is given to show up as `container == you and layer == L`.
EQUIP_SETTLE_TICKS = 2

#: `skills/market.py:270`: ticks between re-asking for a menu or a window.
ASK_RETRY = 10
#: `skills/market.py:280`: total ticks the menu/window ladder stays in play.
POPUP_TIMEOUT = 50
#: `skills/market.py:193`: how many times a BUY window that lacks the offer is closed
#: and re-opened. ServUO pairs the 0x74 price list with the 0x3C contents by arrival
#: order and shows a ~15-entry SUBSET whose membership changes every opening, so a
#: vendor that genuinely stocks a thing shows it only some of the time. A BODY defect
#: the model cannot see, which is why this one is code and the dry-vendor backoff is
#: not (§1.2).
OFFER_REOPEN_ATTEMPTS = 4
#: `skills/market.py:334`: ticks to wait for the pack to confirm a purchase.
BUY_CONFIRM_TIMEOUT = 10
#: `skills/market.py:284`: ticks to wait for the pack/purse to confirm a sale.
SELL_CONFIRM_TIMEOUT = 10

#: §2.4 rule 1: a reflex taking the body resolves the tool in flight as `interrupted`,
#: and `wait_for_event` is the one tool in this module that reads that event itself and
#: has to phrase it. The sentence is §3.3's, and the name is §2.4's.
#:
#: **A temporary home.** P1-B owns `body/protocols.py` and has the same constant there
#: as `INTERRUPTED_TOOK_BODY` / `interrupted_took_body()`; the moment that commit
#: lands, this becomes an import and the function below one line shorter. It is a copy
#: today only because a commit of this module that imported a symbol nobody has pushed
#: yet would leave `main` unimportable for everyone else in the worktree.
INTERRUPTED_TOOK_BODY = "interrupted: {reflex} took the body — {reason}"


def interrupted_took_body(reflex: str, reason: str) -> str:
    """`interrupted: survive took the body — hp 39/150, 3 hostiles within 6`."""
    return INTERRUPTED_TOOK_BODY.format(reflex=reflex, reason=reason)


#: Second-budgets §4 gives the new tools. `attack` takes its own from the model.
ATTACK_DEADLINE_S = 60.0
LOOT_DEADLINE_S = 30.0
VENDOR_DEADLINE_S = 60.0

#: What `wait_for_event` will wake for, plus the two it always wakes for whatever the
#: caller asked (a reflex taking the body ends the wait; so does the day).
WAIT_EVENT_KINDS = ("damage", "journal", "corpse", "any")


def span_words(sensed: Any, ticks: int) -> str:
    """`12s` when the loop has a clock, `12 ticks` when it does not — see
    `_SettleActivity.settle_window`, which this is the free-function twin of. Reporting
    "0s" at `tick_s = 0` would be a number that means nothing."""
    tick_s = max(getattr(sensed, "tick_s", 0.0) or 0.0, 0.0)
    seconds = ticks * tick_s
    if seconds >= 0.5:
        return f"{seconds:.0f}s"
    return f"{ticks} tick" + ("" if ticks == 1 else "s")


def describe_mobile(snap: SensedSnapshot, serial: int) -> str:
    """`0x40001234 "an ettin"` — the same two facts the report's mobile lines carry."""
    mobile = find_mobile(snap, serial)
    name = ((mobile.name if mobile is not None else "") or "").strip()
    if not name:
        name = (snap.names.get(serial, "") or "").strip()
    return f'{hex_serial(serial)} "{name}"' if name else hex_serial(serial)


def pack_total(snap: SensedSnapshot, graphic: int) -> int:
    """How many of one graphic are in our own backpack, by container chain."""
    pack = obsview.pack_serial(snap.obs)
    if pack is None:
        return 0
    return totals_by_container(snap, graphic).get(pack, 0)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


# --- war mode ----------------------------------------------------------------------

class WarModeActivity(_SettleActivity):
    """Toggle war mode and read `obs.war` back (patch 8) rather than assume it.

    `attack` turns war on by itself, so this tool exists for the other direction:
    walking a town in war mode changes how NPCs answer, and that is a world fact the
    model is entitled to control. The "you were already" line costs no packet — there
    is nothing to observe about a toggle that was already where you wanted it.
    """

    name = "war_mode"

    def __init__(self, on: bool, settle_ticks: int = WAR_SETTLE_TICKS,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(settle_ticks=settle_ticks,
                         deadline_ticks=deadline_ticks or (settle_ticks + 3))
        self.on = bool(on)
        self._already = False

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        if self._war(snap) == self.on:
            self._already = True
            return
        sensed.act(WarMode(on=self.on))

    def _step(self, sensed: Any) -> Outcome | None:
        if self._already:
            return Outcome("no_change",
                           f"no change: you were already {self._words(self.on)}")
        if not self.settled():
            return None
        if self._war(sensed.snapshot()) == self.on:
            return Outcome("done", f"war mode {'on' if self.on else 'off'}")
        return Outcome("no_change",
                       f"no_change: you are still {self._words(not self.on)} after "
                       f"{self.settle_window(sensed)}")

    def on_timeout(self, sensed: Any) -> Outcome:
        return Outcome("no_change",
                       f"no_change: you are still {self._words(not self.on)}")

    @staticmethod
    def _war(snap: SensedSnapshot) -> bool:
        return bool(getattr(snap.obs, "war", False))

    @staticmethod
    def _words(on: bool) -> str:
        return "in war mode" if on else "out of war mode"


# --- fighting ------------------------------------------------------------------------

class AttackActivity(BaseActivity):
    """War mode, close to melee reach, then hold the swing until something ends it.

    This is §1.2(e) written as code. anima2's `Combat` sent `Attack` packets and
    nothing else for 831 consecutive ticks, because the server does not walk you into
    range and never says so; the bug survived fifteen days only because the village
    spawned its prey adjacent. So the approach is here, and it is *execution* — which
    tile to step on to close one tile of distance is not a decision anybody would want
    an LLM 1.5–3 seconds away to make (PLAN §7). WHICH creature, and whether to fight
    at all, stays with the model: this activity is handed a serial.

    Four exits, and each one is a fact rather than a verdict: the target died, the
    budget the model set ran out, the way is blocked, or a reflex took the body. The
    budget is the model's own `max_seconds`, and when it runs out the tool comes back
    with both health bars so the next call is an informed one.
    """

    name = "attack"

    def __init__(self, serial: int, deadline_ticks: int) -> None:
        super().__init__(deadline_ticks=deadline_ticks)
        self.serial = serial
        self._label = hex_serial(serial)
        self._swings = 0
        self._steps = 0
        self._stall = 0
        self._attempts = 0
        self._cooldown = 0
        self._last_pos: tuple[int, int] | None = None
        self._last_attack: int | None = None
        self._start_hits: tuple[int, int] | None = None

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        target = find_mobile(snap, self.serial)
        if target is None:
            self.refuse(f"refused: {hex_serial(self.serial)} is not a mobile in your "
                        "observation — call look")
            return
        self._label = describe_mobile(snap, self.serial)
        if target.notoriety not in HOSTILE_NOTORIETY:
            # A fact, not a rule the model may not question: the line says what the
            # notoriety IS and what attacking it would cost. `meta.json` records this
            # one refusal as `guardrails: ["no_innocent_attack"]` (§4) so that the
            # single place this harness protects itself is written down rather than
            # hidden in a tool.
            self.refuse(f"refused: {self._label} is notoriety {target.notoriety} "
                        f"({notoriety_name(target.notoriety)}) — attacking it makes "
                        "you a criminal")
            return
        self._start_hits = (target.hits, target.hits_max)
        if not bool(getattr(snap.obs, "war", False)):
            sensed.act(WarMode(on=True))

    def _step(self, sensed: Any) -> Outcome | None:
        snap = sensed.snapshot()
        target = find_mobile(snap, self.serial)
        if target is None or (target.hits_max > 0 and target.hits <= 0):
            return self._killed(snap)
        dist = chebyshev(snap.obs.player.pos, target.pos)
        if dist <= MELEE_REACH:
            self._stall = 0
            self._cooldown = 0
            self._swing(sensed)
            return None
        if self._cooldown > 0:
            # The approach stood down; the swing does not. A creature that wanders
            # back into reach on its own is still engaged (`combat.py:75-107`).
            self._cooldown -= 1
            if self._cooldown == 0:
                self._stall = 0
                self._last_pos = None
            self._swing(sensed)
            return None
        pos = (snap.obs.player.pos.x, snap.obs.player.pos.y)
        if self._last_pos is not None and pos != self._last_pos:
            self._steps += 1
            self._stall = 0
        elif self._last_pos is not None:
            self._stall += 1
        self._last_pos = pos
        if self._stall >= APPROACH_STALL_LIMIT:
            self._attempts += 1
            if self._attempts >= APPROACH_ATTEMPTS:
                return self._blocked(snap, target, dist)
            self._cooldown = APPROACH_RETRY_TICKS
            return None
        sensed.act(Walk(dir=direction_toward(snap.obs.player.pos, target.pos)))
        return None

    def on_timeout(self, sensed: Any) -> Outcome:
        snap = sensed.snapshot()
        target = find_mobile(snap, self.serial)
        if target is None:
            return self._killed(snap)
        me = snap.obs.player
        return Outcome(
            "timeout",
            f"timeout: still fighting after {span_words(sensed, self.deadline_ticks)} — "
            f"target {target.hits}/{target.hits_max} hp, you {me.hits}/{me.hits_max}",
            {"swings": self._swings, "target_hits": target.hits})

    # -- internals --

    def _swing(self, sensed: Any) -> None:
        if (self._last_attack is not None
                and self.elapsed - self._last_attack < ATTACK_REISSUE_TICKS):
            return
        sensed.act(Attack(serial=self.serial))
        self._last_attack = self.elapsed
        self._swings += 1

    def _killed(self, snap: SensedSnapshot) -> Outcome:
        """Dead, and where the corpse is — which is the next decision's whole input.

        The corpse comes off `obs.corpse_of`, never off a scan for graphic 0x2006:
        the link says WHICH creature this corpse was, and a pocket with two dead
        ettins in it has two corpses that look identical otherwise.
        """
        corpse = self._corpse(snap)
        if corpse is None:
            return Outcome("killed", f"killed: {self._label} is dead — no corpse in "
                                     "sight yet", {"serial": self.serial})
        dist = reach_distance(snap, corpse)
        where = f"at ({corpse.pos.x},{corpse.pos.y})"
        near = f", {_plural(dist, 'tile')} away" if dist is not None else ""
        return Outcome(
            "killed",
            f"killed: {self._label} is dead — corpse {hex_serial(corpse.serial)} "
            f"{where}{near}",
            {"serial": self.serial, "corpse": corpse.serial, "swings": self._swings})

    def _corpse(self, snap: SensedSnapshot) -> Any | None:
        obs = snap.obs
        if obs is None:
            return None
        for link in obs.corpse_of or ():
            if link.killed == self.serial:
                item = find_item(snap, link.corpse)
                if item is not None:
                    return item
        return None

    def _blocked(self, snap: SensedSnapshot, target: Any, dist: int) -> Outcome:
        direction = direction_toward(snap.obs.player.pos, target.pos)
        dx, dy = DIRECTION_DELTAS[direction]
        pos = snap.obs.player.pos
        nxt = (pos.x + dx, pos.y + dy)
        text = (f"blocked: cannot close on {self._label} — {_plural(dist, 'tile')} "
                f"away, next step {DIR_NAMES[direction]} → ({nxt[0]},{nxt[1]})")
        if terrain_blocked(snap.terrain, *nxt) is True:
            text += " is blocked — see [map]"
        else:
            text += " did not move"
        text += f"; I swung {self._swings} times from here"
        return Outcome("blocked", text,
                       {"dist": dist, "swings": self._swings, "next": nxt})


# --- looting -------------------------------------------------------------------------

class LootActivity(BaseActivity):
    """Open a corpse and move what is in it into the backpack, one item at a time.

    Two things this does NOT do, both on purpose. It does not walk: a corpse out of
    reach comes back with the distance in the line, because the walk is `walk_to`'s
    and a tool that did both would be the composite §1.2 declines to build. And it
    does not remember a corpse it gave up on — when the budget is spent it says
    **call loot again**, which is §1.2(d)'s lifetime-cap fix expressed as a sentence:
    the return is the reset.

    Every placement is confirmed the way `recovery.py:533-605` confirms one — exact
    landing OR a same-graphic total that rose — because gold merges into the pile
    already in the pack and never reappears under the serial it was lifted with.
    """

    name = "loot"

    def __init__(self, corpse: int, what: str = "valuables",
                 deadline_ticks: int | None = None) -> None:
        super().__init__(deadline_ticks=deadline_ticks
                         or ticks_for(LOOT_DEADLINE_S, 0.2))
        self.corpse = corpse
        self.what = what if what in ("all", "valuables") else "valuables"
        self._phase = "open"
        self._mark = 0
        self._opens = 0
        self._attempts = 0
        self._taken: list[Any] = []
        self._pending: Any = None
        self._baseline: dict[int | None, int] = {}

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        item = find_item(snap, self.corpse)
        if item is None:
            self.refuse(f"refused: {hex_serial(self.corpse)} is not an item in your "
                        "observation — call look")
            return
        dist = reach_distance(snap, item)
        if dist is not None and dist > CORPSE_REACH:
            self.refuse(f"refused: {hex_serial(self.corpse)} is "
                        f"{_plural(dist, 'tile')} away (looting needs "
                        f"≤{CORPSE_REACH})")
            return
        self._open(sensed)

    def _step(self, sensed: Any) -> Outcome | None:
        snap = sensed.snapshot()
        if self._phase == "open":
            outcome = self._open_step(sensed, snap)
            if outcome is not None or self._phase == "open":
                return outcome
        if self._phase == "lift":
            return self._lift_step(sensed, snap)
        if self._phase == "place":
            return self._place_step(sensed, snap)
        return self._pick_step(sensed, snap)

    def on_timeout(self, sensed: Any) -> Outcome:
        snap = sensed.snapshot()
        left = self._contents(snap)
        text = (f"timeout: {self._loot_phrase()} from {hex_serial(self.corpse)}"
                if self._taken else
                f"timeout: took nothing from {hex_serial(self.corpse)}")
        if left:
            text += f"; {_plural(len(left), 'item')} left"
        return Outcome("timeout", text, {"taken": len(self._taken)})

    # -- phases --

    def _open(self, sensed: Any) -> None:
        sensed.act(Use(serial=self.corpse))
        self._opens += 1
        self._mark = self.elapsed

    def _open_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        if self._contents(snap):
            self._phase = "pick"
            return None
        if self.elapsed - self._mark < CORPSE_OPEN_SETTLE_TICKS:
            return None
        if self._opens < CORPSE_OPEN_ATTEMPTS:
            self._open(sensed)
            return None
        return Outcome("no_change",
                       f"no_change: {hex_serial(self.corpse)} opened but held nothing")

    def _pick_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        wanted = [i for i in self._contents(snap) if self._is_wanted(i)]
        if not wanted:
            return self._finished(snap)
        if self._attempts >= LOOT_ATTEMPTS or len(self._taken) >= MAX_LOOTED_ITEMS:
            return self._spent(snap)
        item = wanted[0]
        self._pending = item
        self._attempts += 1
        self._phase = "lift"
        self._mark = self.elapsed
        sensed.act(PickUp(serial=item.serial, amount=item.amount))
        return None

    def _lift_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        if find_item(snap, self._pending.serial) is None:
            # §4's third design note: every activity that fills the cursor goes
            # through `note_lift`, or `[in hand]` lies and `pick_up` allows a second
            # lift onto a cursor that is already full.
            sensed.note_lift(self._pending)
            self._baseline = totals_by_container(snap, self._pending.graphic)
            self._phase = "place"
            self._mark = self.elapsed
            sensed.act(Drop(serial=self._pending.serial, x=65535, y=65535,
                            container=obsview.pack_serial(snap.obs)))
            return None
        if self.elapsed - self._mark < ITEM_VERIFY_TICKS:
            return None
        return Outcome(
            "blocked",
            f"blocked: {describe_item(self._pending)} would not lift out of "
            f"{hex_serial(self.corpse)} within {span_words(sensed, ITEM_VERIFY_TICKS)}"
            + (f"; {self._loot_phrase()} is already in your pack" if self._taken else ""),
            {"taken": len(self._taken)})

    def _place_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        pending = self._pending
        pack = obsview.pack_serial(snap.obs)
        landed = find_item(snap, pending.serial)
        totals = totals_by_container(snap, pending.graphic)
        arrived = (landed is not None and landed.container == pack) or (
            totals.get(pack, 0) - self._baseline.get(pack, 0) >= pending.amount)
        if arrived:
            self._taken.append(pending)
            self._pending = None
            self._phase = "pick"
            return None
        if self.elapsed - self._mark < ITEM_VERIFY_TICKS:
            return None
        return Outcome(
            "blocked",
            f"blocked: {describe_item(pending)} is on your cursor and did not land in "
            f"your backpack within {span_words(sensed, ITEM_VERIFY_TICKS)}",
            {"taken": len(self._taken)})

    # -- endings --

    def _finished(self, snap: SensedSnapshot) -> Outcome:
        left = self._contents(snap)
        if not self._taken:
            if not left:
                return Outcome(
                    "no_change",
                    f"no_change: {hex_serial(self.corpse)} opened but held nothing")
            return Outcome(
                "no_change",
                f"no_change: {hex_serial(self.corpse)} holds {_plural(len(left), 'item')}"
                f" and none of them are valuables — call loot with what=\"all\" to take "
                "them")
        head = f"looted {self._loot_phrase()} from {hex_serial(self.corpse)}"
        if not left:
            return Outcome("done", f"{head}; corpse is now empty",
                           {"taken": len(self._taken)})
        return Outcome(
            "done",
            f"{head}; {_plural(len(left), 'item')} left that loot(what=\"valuables\") "
            "does not take",
            {"taken": len(self._taken)})

    def _spent(self, snap: SensedSnapshot) -> Outcome:
        left = [i for i in self._contents(snap) if self._is_wanted(i)]
        return Outcome(
            "done",
            f"looted {self._loot_phrase()} from {hex_serial(self.corpse)}; "
            f"{_plural(len(left), 'item')} left (loot budget spent — call loot again)",
            {"taken": len(self._taken), "left": len(left)})

    # -- helpers --

    def _contents(self, snap: SensedSnapshot) -> list[Any]:
        obs = snap.obs
        if obs is None:
            return []
        return [i for i in obs.items if i.container == self.corpse]

    def _is_wanted(self, item: Any) -> bool:
        return self.what == "all" or item.graphic in LOOT_GRAPHICS

    def _loot_phrase(self) -> str:
        """`143 gold and 1 other item` — named where the report can name it, counted
        where it cannot, because a list of six raw graphics is not a sentence."""
        named: list[str] = []
        others = 0
        for item in self._taken:
            label = graphic_name(item.graphic)
            if label.startswith("item 0x"):
                others += 1
            elif item.amount > 1:
                named.append(f"{item.amount} {label}")
            else:
                named.append(label)
        if others:
            named.append(_plural(others, "other item"))
        if not named:
            return "nothing"
        if len(named) == 1:
            return named[0]
        return ", ".join(named[:-1]) + f" and {named[-1]}"


# --- wearing --------------------------------------------------------------------------

class EquipActivity(BaseActivity):
    """`PickUp` then `Equip`, and the layer-stripping dance when something is in the way.

    The two-packet idiom is `warrior.py:199-290`'s, including the rule that made it
    work: once the item is on the cursor the target is the REMEMBERED serial and is
    never re-derived. Upstream, re-deriving "the best sword" mid-equip flipped the
    choice to the still-worn weaker blade and stranded the lifted one on the cursor
    forever.

    ServUO puts each piece at its own tiledata layer and refuses the equip when that
    layer is occupied, and a fresh character wears clothing at exactly the layers plate
    wants (`warrior.py:323-389`). So a blocked layer is stowed first and the equip
    retried — and if the server keeps refusing, the piece is abandoned after
    `MAX_EQUIP_TRIES` and the RESULT says which layer, what was in the way, and how
    many tries it got. Deciding what to do about that is the model's (§1.1).
    """

    name = "equip"

    def __init__(self, serial: int, layer: int | None = None,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(deadline_ticks=deadline_ticks
                         or ticks_for(DEFAULT_DEADLINE_S, 0.2))
        self.serial = serial
        self.layer = layer
        self._item: Any = None
        self._blocker: Any = None
        self._stowed: Any = None
        self._phase = "lift"
        self._mark = 0
        self._tries = 0
        self._already = False

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        item = find_item(snap, self.serial)
        if item is None:
            self.refuse(f"refused: {hex_serial(self.serial)} is not an item in your "
                        "observation — call look")
            return
        layer = self.layer if self.layer is not None else infer_layer(item.graphic)
        if layer is None:
            self.refuse(f"refused: {hex_serial(self.serial)} is not a known equipment "
                        "graphic — pass layer explicitly")
            return
        self.layer = layer
        self._item = item
        if self._worn_here(snap, self.serial):
            self._already = True
            return
        self._begin(sensed, snap)

    def _step(self, sensed: Any) -> Outcome | None:
        if self._already:
            return Outcome("no_change",
                           f"no change: you are already wearing "
                           f"{describe_item(self._item)} on your "
                           f"{layer_name(self.layer)}")
        snap = sensed.snapshot()
        if self._phase == "stow_lift":
            return self._stow_lift(sensed, snap)
        if self._phase == "stow_drop":
            return self._stow_drop(sensed, snap)
        if self._phase == "lift":
            return self._lift(sensed, snap)
        return self._verify(sensed, snap)

    def finish(self, sensed: Any) -> None:
        """A failed equip must not leave the piece stranded on the cursor.

        Not claimed in the result text — `finish` runs on the way out and has no
        observe left to prove anything with. The next report says where the item
        actually is, which is the same rule every other line in this module follows.
        """
        snap = sensed.snapshot()
        held = snap.held
        if held is None or held.serial != self.serial:
            return
        pack = obsview.pack_serial(snap.obs)
        if pack is not None:
            sensed.act(Drop(serial=held.serial, x=65535, y=65535, container=pack))

    def on_timeout(self, sensed: Any) -> Outcome:
        return self._refused(sensed)

    # -- phases --

    def _begin(self, sensed: Any, snap: SensedSnapshot) -> None:
        self._tries += 1
        self._mark = self.elapsed
        held = snap.held
        if held is not None and held.serial == self.serial:
            # Already on the cursor from a refused try: send the second packet again
            # rather than a `PickUp` the server would deny for a full cursor.
            self._phase = "verify"
            sensed.act(Equip(serial=self.serial, layer=self.layer))
            return
        blocker = self._occupant(snap)
        if blocker is not None:
            self._blocker = blocker
            self._phase = "stow_lift"
            sensed.act(PickUp(serial=blocker.serial, amount=1))
            return
        self._phase = "lift"
        sensed.act(PickUp(serial=self.serial, amount=1))

    def _stow_lift(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        if find_item(snap, self._blocker.serial) is None:
            sensed.note_lift(self._blocker)
            self._phase = "stow_drop"
            self._mark = self.elapsed
            sensed.act(Drop(serial=self._blocker.serial, x=65535, y=65535,
                            container=obsview.pack_serial(snap.obs)))
            return None
        if self.elapsed - self._mark < EQUIP_SETTLE_TICKS:
            return None
        return self._retry(sensed, snap)

    def _stow_drop(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        pack = obsview.pack_serial(snap.obs)
        moved = find_item(snap, self._blocker.serial)
        if moved is not None and moved.container == pack:
            self._stowed = self._blocker
            self._phase = "lift"
            self._mark = self.elapsed
            sensed.act(PickUp(serial=self.serial, amount=1))
            return None
        if self.elapsed - self._mark < EQUIP_SETTLE_TICKS:
            return None
        return self._retry(sensed, snap)

    def _lift(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        if find_item(snap, self.serial) is None:
            sensed.note_lift(self._item)
            self._phase = "verify"
            self._mark = self.elapsed
            sensed.act(Equip(serial=self.serial, layer=self.layer))
            return None
        if self.elapsed - self._mark < EQUIP_SETTLE_TICKS:
            return None
        return self._retry(sensed, snap)

    def _verify(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        if self._worn_here(snap, self.serial):
            worn = find_item(snap, self.serial)
            text = (f"wearing {describe_item(worn, 1)} on your "
                    f"{layer_name(self.layer)}")
            if self._stowed is not None:
                text += (f"; {describe_item(self._stowed, 1)} was in the way and is "
                         "now in your backpack")
            return Outcome("done", text, {"serial": self.serial, "layer": self.layer})
        if self.elapsed - self._mark < EQUIP_SETTLE_TICKS:
            return None
        return self._retry(sensed, snap)

    def _retry(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        if self._tries >= MAX_EQUIP_TRIES:
            return self._refused(sensed)
        self._begin(sensed, snap)
        return None

    def _refused(self, sensed: Any) -> Outcome:
        tries = f"{self._tries} tr" + ("y" if self._tries == 1 else "ies")
        blocker = self._blocker
        if blocker is not None:
            return Outcome(
                "refused",
                f"refused: layer 0x{self.layer:02X} ({layer_name(self.layer)}) is worn "
                f"by {describe_item(blocker, 1)} — I stowed it and retried, and the "
                f"server refused again ({tries})",
                {"layer": self.layer, "blocker": blocker.serial})
        return Outcome(
            "refused",
            f"refused: the server would not put {describe_item(self._item, 1)} on your "
            f"{layer_name(self.layer)} ({tries})",
            {"layer": self.layer})

    # -- helpers --

    def _worn_here(self, snap: SensedSnapshot, serial: int) -> bool:
        item = find_item(snap, serial)
        if item is None or snap.obs is None:
            return False
        return item.container == snap.obs.player.serial and item.layer == self.layer

    def _occupant(self, snap: SensedSnapshot) -> Any | None:
        obs = snap.obs
        if obs is None:
            return None
        return next((i for i in obs.items
                     if i.container == obs.player.serial and i.layer == self.layer
                     and i.serial != self.serial), None)


def infer_layer(graphic: int) -> int | None:
    """Which layer a graphic is worn at, from the two tables `constants.py` carries.

    A table, not a rule: it says where a katana goes if you wear one, and nothing
    about whether you should. Anything not in it comes back `None` and the tool asks
    the model for a layer rather than guessing (§4).
    """
    if graphic in SWORD_GRAPHICS:
        return WEAPON_LAYER
    return PLATE_ARMOR_LAYERS.get(graphic)


# --- answering a target cursor ---------------------------------------------------------

class TargetActivity(_SettleActivity):
    """Answer a pending cursor with an object or a tile, and read the cursor back.

    Refuses when nothing is asking, because a `TargetObject` sent into no cursor is
    dropped in silence and the model would have learned nothing from the attempt —
    the same reason `popup_select` refuses a menu that is not open (§D16).
    """

    name = "target"

    def __init__(self, serial: int | None = None, x: int | None = None,
                 y: int | None = None, settle_ticks: int = WAR_SETTLE_TICKS,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(settle_ticks=settle_ticks,
                         deadline_ticks=deadline_ticks or (settle_ticks + 3))
        self.serial = serial
        self.x = x
        self.y = y

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        cursor = getattr(snap.obs, "pending_target", None) if snap.obs else None
        if cursor is None:
            self.refuse("refused: nothing is asking you to pick a target")
            return
        if self.serial is None and (self.x is None or self.y is None):
            self.refuse("refused: give a serial, or an x and a y")
            return
        self.before = snap
        if self.serial is not None:
            sensed.act(TargetObject(serial=self.serial))
        else:
            sensed.act(TargetGround(x=self.x, y=self.y, z=snap.obs.player.pos.z))

    def _step(self, sensed: Any) -> Outcome | None:
        if not self.settled():
            return None
        after = sensed.snapshot()
        if getattr(after.obs, "pending_target", None) is None:
            changes = describe_changes(self.before, after)
            tail = (". " + ", ".join(changes)) if changes else ""
            return Outcome("done", f"answered the target cursor with {self._what()}{tail}")
        return Outcome("no_change",
                       f"no_change: the target cursor is still open "
                       f"{self.settle_window(sensed)} after you answered it")

    def on_timeout(self, sensed: Any) -> Outcome:
        return Outcome("no_change",
                       "no_change: the target cursor is still open after you "
                       "answered it")

    def _what(self) -> str:
        if self.serial is not None:
            return hex_serial(self.serial)
        return f"the ground at ({self.x},{self.y})"


# --- vendors ---------------------------------------------------------------------------

class _VendorActivity(BaseActivity):
    """The ladder both shop tools climb: menu → window → order → confirm.

    Four packets and not one of them is acknowledged. The menu may never arrive; the
    window may arrive holding a random 15 of the vendor's 45 lines
    (`market.py:193`); the order may be refused whole for want of gold and say
    nothing. So each stage watches for its own evidence, re-asks on `ASK_RETRY`, and
    the whole ladder is bounded by `POPUP_TIMEOUT`.

    Whatever ends it, `finish` closes the window. A shop window left open on the
    server is the state anima2's own sell trips wedged in, and closing it is not a
    decision anybody needs to make.
    """

    name = "vendor"
    #: Which context-menu entry this side of the shop clicks.
    entry_cliloc = BUY_CLILOC
    #: How close the entry needs you (`market.py:149-150,330`).
    reach = BUY_REACH

    def __init__(self, vendor: int, deadline_ticks: int | None = None) -> None:
        super().__init__(deadline_ticks=deadline_ticks
                         or ticks_for(VENDOR_DEADLINE_S, 0.2))
        self.vendor = vendor
        self._phase = "menu"
        self._mark = 0
        self._ladder = 0
        self._asked = 0
        self._opens = 0
        self._entries_seen = 0

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        mobile = find_mobile(snap, self.vendor)
        if mobile is None:
            self.refuse(f"refused: {hex_serial(self.vendor)} is not a mobile in your "
                        "observation — call look")
            return
        dist = chebyshev(snap.obs.player.pos, mobile.pos)
        if dist > self.reach:
            self.refuse(f"refused: {hex_serial(self.vendor)} is "
                        f"{_plural(dist, 'tile')} away (a vendor window needs "
                        f"≤{self.reach})")
            return
        self._ask(sensed)

    def _step(self, sensed: Any) -> Outcome | None:
        snap = sensed.snapshot()
        if self._phase in ("menu", "window"):
            self._ladder += 1
            if self._ladder > POPUP_TIMEOUT:
                return self._ladder_timeout(sensed)
        if self._phase == "menu":
            return self._menu_step(sensed, snap)
        if self._phase == "window":
            return self._window_step(sensed, snap)
        return self._order_step(sensed, snap)

    def finish(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        obs = snap.obs
        if obs is None:
            return
        if obs.shop_buy is not None and obs.shop_buy.vendor == self.vendor:
            sensed.act(BuyItems(vendor=self.vendor, items=[]))
        if obs.shop_sell is not None and obs.shop_sell.vendor == self.vendor:
            sensed.act(SellItems(vendor=self.vendor, items=[]))

    # -- the shared half --

    def _ask(self, sensed: Any) -> None:
        sensed.act(PopupRequest(serial=self.vendor))
        self._asked += 1
        self._mark = self.elapsed
        self._phase = "menu"

    def _menu_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        menu = snap.obs.popup if snap.obs is not None else None
        if menu is not None and menu.serial == self.vendor:
            entry = next((e for e in menu.entries
                          if e.cliloc == self.entry_cliloc), None)
            if entry is None:
                return self._no_entry(menu)
            sensed.act(PopupSelect(serial=self.vendor, index=entry.index))
            self._phase = "window"
            self._mark = self.elapsed
            return None
        if self.elapsed - self._mark >= ASK_RETRY:
            self._ask(sensed)
        return None

    def _no_entry(self, menu: Any) -> Outcome:
        offered = ", ".join(entry_label(e) for e in menu.entries) or "nothing"
        return Outcome(
            "no_offer",
            f"no_offer: {hex_serial(self.vendor)}'s menu has no "
            f"{entry_label_for(self.entry_cliloc)} entry — it offers {offered}")

    # -- subclass hooks --

    def _window_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        raise NotImplementedError

    def _order_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        raise NotImplementedError

    def _ladder_timeout(self, sensed: Any) -> Outcome:
        raise NotImplementedError


def entry_label_for(cliloc_id: int) -> str:
    """`Buy` / `Sell`, resolved from the shard's own string table like every other
    popup entry (§D16) — never a literal, so a shard with a different table still
    prints what its menu prints."""
    text = cliloc.resolve(cliloc_id)
    return f"#{cliloc_id}" if text.startswith("[cliloc ") else text


class VendorBuyActivity(_VendorActivity):
    """Buy `amount` of one graphic, re-rolling the partial window up to four times.

    The re-roll is the one piece of vendor behaviour that is code rather than model:
    a window showing a random subset is a body defect the model has no way to see, so
    §1.2 puts it here. What the model DOES see is the count in the `no_offer` line —
    "15 entries across 4 openings and never a 0x0E21" — and whether to come back to
    this vendor is then its call, which is why `market.py:212`'s 180-tick dry backoff
    is not vendored.
    """

    name = "vendor_buy"
    entry_cliloc = BUY_CLILOC
    reach = BUY_REACH

    def __init__(self, vendor: int, graphic: int, amount: int,
                 max_price: int | None = None,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(vendor, deadline_ticks=deadline_ticks)
        self.graphic = graphic
        self.amount = amount
        self.max_price = max_price
        self._offer: Any = None
        self._gold_before = 0
        self._had = 0

    def _window_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        window = snap.obs.shop_buy if snap.obs is not None else None
        if window is None or window.vendor != self.vendor:
            if self.elapsed - self._mark >= ASK_RETRY:
                self._ask(sensed)
            return None
        self._opens += 1
        self._entries_seen += len(window.entries)
        offer = next((e for e in window.entries if e.graphic == self.graphic), None)
        if offer is None:
            if self._opens >= OFFER_REOPEN_ATTEMPTS:
                return Outcome(
                    "no_offer",
                    f"no_offer: this vendor's window showed {self._entries_seen} "
                    f"entries across {self._opens} openings and never a "
                    f"0x{self.graphic:04X} — it may not stock it",
                    {"openings": self._opens, "entries": self._entries_seen})
            sensed.act(BuyItems(vendor=self.vendor, items=[]))
            self._ask(sensed)
            return None
        if self.max_price is not None and offer.price > self.max_price:
            return Outcome(
                "refused",
                f"refused: this vendor wants {offer.price} gold each for "
                f"0x{self.graphic:04X} and your max_price is {self.max_price}",
                {"price": offer.price})
        self._offer = offer
        self._gold_before = obsview.pack_amount(snap.obs, GOLD_GRAPHIC)
        self._had = pack_total(snap, self.graphic)
        self._phase = "order"
        self._mark = self.elapsed
        sensed.act(BuyItems(vendor=self.vendor, items=[(offer.serial, self.amount)]))
        return None

    def _order_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        have = pack_total(snap, self.graphic)
        if have - self._had >= self.amount:
            gold = obsview.pack_amount(snap.obs, GOLD_GRAPHIC)
            label = graphic_name(self.graphic)
            return Outcome(
                "done",
                f"bought {self.amount} × {label} for {self._gold_before - gold} gold "
                f"(gold {self._gold_before} → {gold}); they are in your backpack",
                {"amount": self.amount, "spent": self._gold_before - gold})
        if self.elapsed - self._mark < BUY_CONFIRM_TIMEOUT:
            return None
        owed = self._offer.price * self.amount
        return Outcome(
            "no_change",
            f"no_change: the order for {self.amount} × {graphic_name(self.graphic)} at "
            f"{self._offer.price} gold each ({owed} in all) changed nothing — you have "
            f"{obsview.pack_amount(snap.obs, GOLD_GRAPHIC)} gold in your pack",
            {"owed": owed})

    def _ladder_timeout(self, sensed: Any) -> Outcome:
        return Outcome(
            "timeout",
            f"timeout: bought nothing — the window never opened (asked "
            f"{self._asked} times over {span_words(sensed, self._ladder)})",
            {"asked": self._asked})

    def on_timeout(self, sensed: Any) -> Outcome:
        if self._phase == "order":
            return Outcome("timeout", "timeout: the order was sent and nothing arrived")
        return self._ladder_timeout(sensed)


class VendorSellActivity(_VendorActivity):
    """The mirror, with one asymmetry that is the protocol's rather than a shortcut.

    A BUY window is the vendor's own stock, shown in a subset that changes every
    opening — hence four re-rolls. A SELL window (0x9E `SellList`) is a list of OUR
    PACK ITEMS the vendor recognises, rebuilt from the pack each time it opens, so
    re-opening it cannot change the answer: an item missing from the first window is
    an item this vendor does not buy, and saying so once is the honest reply.
    """

    name = "vendor_sell"
    entry_cliloc = SELL_CLILOC
    reach = SELL_REACH

    def __init__(self, vendor: int, serial: int | None = None,
                 graphic: int | None = None, amount: int | None = None,
                 deadline_ticks: int | None = None) -> None:
        super().__init__(vendor, deadline_ticks=deadline_ticks)
        self.serial = serial
        self.graphic = graphic
        self.amount = amount
        self._sold: Any = None
        self._count = 0
        self._gold_before = 0

    def start(self, sensed: Any) -> None:
        if self.serial is None and self.graphic is None:
            self.refuse("refused: name what to sell — a serial, or a graphic")
            return
        super().start(sensed)

    def _window_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        window = snap.obs.shop_sell if snap.obs is not None else None
        if window is None or window.vendor != self.vendor:
            if self.elapsed - self._mark >= ASK_RETRY:
                self._ask(sensed)
            return None
        self._opens += 1
        self._entries_seen += len(window.items)
        match = next((i for i in window.items
                      if (self.serial is not None and i.serial == self.serial)
                      or (self.serial is None and i.graphic == self.graphic)), None)
        if match is None:
            what = (hex_serial(self.serial) if self.serial is not None
                    else f"0x{self.graphic:04X}")
            return Outcome(
                "no_offer",
                f"no_offer: this vendor does not buy {what} — its window listed "
                f"{_plural(len(window.items), 'thing')} out of your pack",
                {"entries": len(window.items)})
        self._sold = match
        self._count = min(self.amount or match.amount, match.amount)
        self._gold_before = obsview.pack_amount(snap.obs, GOLD_GRAPHIC)
        self._phase = "order"
        self._mark = self.elapsed
        sensed.act(SellItems(vendor=self.vendor,
                             items=[(match.serial, self._count)]))
        return None

    def _order_step(self, sensed: Any, snap: SensedSnapshot) -> Outcome | None:
        gold = obsview.pack_amount(snap.obs, GOLD_GRAPHIC)
        if gold > self._gold_before:
            label = graphic_name(self._sold.graphic)
            return Outcome(
                "done",
                f"sold {self._count} × {label} for {gold - self._gold_before} gold "
                f"(gold {self._gold_before} → {gold})",
                {"amount": self._count, "paid": gold - self._gold_before})
        if self.elapsed - self._mark < SELL_CONFIRM_TIMEOUT:
            return None
        return Outcome(
            "no_change",
            f"no_change: the vendor took {self._count} × "
            f"{graphic_name(self._sold.graphic)} off your hands and paid nothing "
            f"within {span_words(sensed, SELL_CONFIRM_TIMEOUT)}")

    def _ladder_timeout(self, sensed: Any) -> Outcome:
        return Outcome(
            "timeout",
            f"timeout: sold nothing — the window never opened (asked {self._asked} "
            f"times over {span_words(sensed, self._ladder)})",
            {"asked": self._asked})

    def on_timeout(self, sensed: Any) -> Outcome:
        if self._phase == "order":
            return Outcome("timeout", "timeout: the sale was sent and nothing arrived")
        return self._ladder_timeout(sensed)


# --- waiting for something to happen -----------------------------------------------------

def event_kind(event: Any) -> str:
    """The `kind` out of §2.2's `Event = (kind, tick, data)`, or off an object."""
    if isinstance(event, tuple) and event:
        return str(event[0])
    return str(getattr(event, "kind", "") or "")


def event_data(event: Any) -> dict:
    if isinstance(event, tuple) and len(event) >= 3 and isinstance(event[2], dict):
        return event[2]
    data = getattr(event, "data", None)
    return data if isinstance(data, dict) else {}


class WaitForEventActivity(BaseActivity):
    """Sleep until something happens, and say what it was.

    This is the cost lever §2.2 is about. A model that must poll `look` to find out
    whether anything changed pays for a wake every few seconds all day; one that can
    say "wake me when I am hit" pays for the hits. So the tool blocks in the body and
    the body decides when it is over.

    Two sources, one meaning. When the loop offers `subscribe()` (P1-B's fan-out —
    a per-consumer queue, because one shared queue would let the controller and this
    activity steal each other's events, §2.2), events arrive from it. Until then the
    same three kinds are read straight off the observations this activity is already
    being handed: a new `recent_damage` seq or a drop in `player.hits`, a new journal
    line, a new `corpse_of` link. The second path is a stand-in and is documented as
    one — when the queue exists it is authoritative, because only the queue can carry
    the coalescing rules and the watcher and reflex events.
    """

    name = "wait_for_event"

    def __init__(self, seconds: float, kinds: Any = None, tick_s: float = 0.2,
                 subscribe: Any = None, unsubscribe: Any = None,
                 ticks: int | None = None) -> None:
        wait_ticks = ticks if ticks is not None else ticks_for(seconds, tick_s)
        super().__init__(deadline_ticks=wait_ticks + 2)
        self.seconds = seconds
        self.ticks = wait_ticks
        self.kinds = tuple(kinds) if kinds else ("any",)
        self.subscribe = subscribe
        self.unsubscribe = unsubscribe
        self.before: SensedSnapshot | None = None
        self._queue: Any = None
        self._damage_seq = 0
        self._hits = 0
        self._journal = 0
        self._corpses: set[int] = set()

    def start(self, sensed: Any) -> None:
        snap = sensed.snapshot()
        self.before = snap
        obs = snap.obs
        if obs is not None:
            self._damage_seq = max((d.seq for d in obs.recent_damage or ()), default=0)
            self._hits = obs.player.hits
            self._corpses = {c.corpse for c in obs.corpse_of or ()}
        self._journal = getattr(sensed, "cursor", 0)
        if callable(self.subscribe):
            self._queue = self.subscribe()

    def _step(self, sensed: Any) -> Outcome | None:
        outcome = self._from_queue(sensed) if self._queue is not None else None
        if outcome is None:
            outcome = self._from_observation(sensed)
        if outcome is not None:
            return outcome
        if self.elapsed >= self.ticks:
            return self._nothing(sensed)
        return None

    def on_timeout(self, sensed: Any) -> Outcome:
        return self._nothing(sensed)

    def finish(self, sensed: Any) -> None:
        """Every exit closes the subscription. A queue left registered would go on
        collecting a day's worth of events for a tool that answered long ago, and
        §2.2's fan-out copies into every one of them."""
        if self._queue is not None and callable(self.unsubscribe):
            self.unsubscribe(self._queue)
        self._queue = None

    # -- the two sources --

    def _from_queue(self, sensed: Any) -> Outcome | None:
        while True:
            try:
                event = self._queue.get_nowait()
            except Exception:
                return None
            kind = event_kind(event)
            data = event_data(event)
            if kind == "reflex_taken":
                # §2.4 rule 1: a reflex firing ends the wait whatever `kinds` said —
                # the model is about to be handed a body it did not move.
                return Outcome("interrupted", interrupted_took_body(
                    data.get("reflex", "a reflex"),
                    data.get("reason", "it has the body")))
            if not self._wants(kind):
                continue
            detail = data.get("text") or self._detail(sensed, kind)
            return self._woke(sensed, kind, detail)

    def _from_observation(self, sensed: Any) -> Outcome | None:
        snap = sensed.snapshot()
        obs = snap.obs
        if obs is None:
            return None
        if self._wants("damage"):
            newest = max((d.seq for d in obs.recent_damage or ()), default=0)
            if newest > self._damage_seq or obs.player.hits < self._hits:
                return self._woke(sensed, "damage", self._damage_detail(snap))
        if self._wants("corpse"):
            fresh = {c.corpse for c in obs.corpse_of or ()} - self._corpses
            if fresh:
                return self._woke(sensed, "corpse", self._corpse_detail(obs, fresh))
        if self._wants("journal"):
            lines = journal_lines(self.before, snap)
            if lines:
                return self._woke(sensed, "journal", lines[-1])
        return None

    # -- rendering --

    def _wants(self, kind: str) -> bool:
        return "any" in self.kinds or kind in self.kinds

    def _woke(self, sensed: Any, kind: str, detail: str) -> Outcome:
        span = span_words(sensed, self.elapsed)
        text = f"woke after {span}: {kind}"
        if detail:
            text += f" — {detail}"
        return Outcome("done", text, {"kind": kind, "waited": self.elapsed})

    def _detail(self, sensed: Any, kind: str) -> str:
        snap = sensed.snapshot()
        if kind == "damage":
            return self._damage_detail(snap)
        if kind == "journal":
            lines = journal_lines(self.before, snap)
            return lines[-1] if lines else ""
        return ""

    def _damage_detail(self, snap: SensedSnapshot) -> str:
        """`you took 15 (hp 96/150)` — and note WHOSE serial a damage event carries.

        `anima_core::World::push_damage` writes the serial of whoever was HURT, not
        of whoever swung (`mock_ext.CombatMockBody.hurt` documents the same). So a
        line saying "15 from 0x…" would be reading the field backwards; who is
        hitting you is `obs.combatant` and the report's `[threats]`.
        """
        obs = snap.obs
        me = obs.player
        fresh = [d for d in obs.recent_damage or () if d.seq > self._damage_seq]
        mine = sum(d.amount for d in fresh if d.serial == me.serial)
        if not mine and me.hits < self._hits:
            mine = self._hits - me.hits
        if mine:
            return f"you took {mine} (hp {me.hits}/{me.hits_max})"
        theirs = fresh[-1] if fresh else None
        if theirs is not None:
            return f"{describe_mobile(snap, theirs.serial)} took {theirs.amount}"
        return f"hp {me.hits}/{me.hits_max}"

    def _corpse_detail(self, obs: Any, fresh: set[int]) -> str:
        link = next((c for c in obs.corpse_of or () if c.corpse in fresh), None)
        if link is None:
            return ""
        return (f"{hex_serial(link.corpse)} is the corpse of "
                f"{hex_serial(link.killed)}")

    def _nothing(self, sensed: Any) -> Outcome:
        changes = describe_changes(self.before, sensed.snapshot())
        span = f"{self.seconds:g}s"
        return Outcome(
            "no_change",
            f"waited {span}. nothing happened. changes: "
            + (", ".join(changes) if changes else "none"),
            {"waited": self.elapsed})

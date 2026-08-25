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
    PAPERDOLL_CLILOC,
    SELL_CLILOC,
)
from ..anima2.contract import (
    Click,
    Drop,
    ItemView,
    PickUp,
    PopupRequest,
    PopupSelect,
    Position,
    Say,
    Use,
    Walk,
    WalkTo,
)
from ..anima2.geometry import DIRECTION_DELTAS, chebyshev, direction_toward
from ..obs.labels import graphic_name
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

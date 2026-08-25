"""`RoutedMockBody` — the mock world scenario M runs in (POC-IMPL §10.2).

A separate file, not edits to `mock_body.py`, so `scripts/sync_anima2.py --check` can
keep proving the vendored copy is byte-identical to upstream + a listed patch. This is
vendoring patch 6: everything the agent needs the mock to do that anima2's mock does
not, expressed as a subclass.

What it adds, and why each one is a *body* concern rather than a tool concern:

- **Routes.** anima2's mock ignores `WalkTo` entirely, so `walk_to` would have had to
  branch on the body type — mock walks greedily, shard routes — and scenario M's wall
  would then be exercising a code path the shard never takes (§D11). Here `WalkTo`
  stores a BFS path and each `observe()` advances it one tile, which is the shape
  `anima-net::Session::advance_route` has.
- **A bank box that closes when you walk.** ServUO closes the box on every `Mobile.Move`
  but leaves its contents visible, so an order that worked in the mock could silently
  bounce on the shard (§D4). Reproducing that offline is the entire point.
- **A four-entry banker menu with range flags.** The real menu is Paperdoll/Bankbox/
  Buy/Sell with per-entry ranges, and a selection outside an entry's range fails
  *silently* (§D16, §D17). A one-entry always-works menu teaches the wrong lesson.
- **Lift and drop that can fail.** Lift range 2, drops that bounce back to where the
  item came from, stacks that merge — the three ways a deposit goes wrong without a
  single line of journal to say so.

Nothing here decides anything. It is world physics: the tools observe their own
outcomes against it, exactly as they will against the shard.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from .constants import (
    BACKPACK_LAYER,
    BANK_CLILOC,
    BANKBOX_LAYER,
    BUY_CLILOC,
    PAPERDOLL_CLILOC,
    SELL_CLILOC,
)
from .contract import (
    Action,
    Drop,
    ItemView,
    JournalEntry,
    PickUp,
    PopupEntry,
    PopupMenu,
    PopupRequest,
    PopupSelect,
    Position,
    Say,
    Walk,
    WalkTo,
)
from .geometry import DIRECTION_DELTAS, chebyshev, direction_toward
from .mock_body import MockBanker, MockBody

#: `anima-core::path`'s `ROUTE_GOAL_SLOP`: a route is done when it is within this many
#: tiles of the destination. The shard stops there because the destination tile is
#: often occupied (a banker is standing on it), so a mock that insisted on the exact
#: tile would make every `walk_to` to a mobile look like a failure (§D13).
ROUTE_GOAL_SLOP = 2

#: How far a BFS will look before giving up. The mock's `bounds` span UO's whole map,
#: so an unreachable destination without this would walk the entire facet. The shard
#: has its own path budget; the number here only has to be larger than any route a
#: scenario asks for.
ROUTE_MAX_NODES = 20_000

#: Radius of the terrain window `observe()` synthesises — the same 6 the tools ask the
#: bridge for (`IpcBody.observe(terrain_radius=6)`), so both bodies render one map.
TERRAIN_RADIUS = 6

#: ServUO's lift range (`Mobile.CheckLift`). A `PickUp` further out is refused with no
#: journal line at all, which is why the tools must report the distance themselves.
LIFT_RADIUS = 2

#: How far a context menu can be *requested* from — ServUO builds the menu for anything
#: inside update range. Note this is much further than any entry can be *used* from.
MENU_RANGE = 18

#: The banker's menu, in ServUO's order: `Mobile.PaperdollEntry` first, then
#: `Banker.OpenBankEntry`, then `BaseVendor`'s Buy/Sell falling through (§D16). Each
#: entry carries the range at which selecting it actually does something; outside that
#: the server drops the selection silently, which is the failure this models.
BANKER_MENU: tuple[tuple[int, int], ...] = (
    (PAPERDOLL_CLILOC, 18),
    (BANK_CLILOC, 12),
    (BUY_CLILOC, 8),
    (SELL_CLILOC, 8),
)

#: The bank box item's graphic, matching anima2's `MockBody._vendor_act`.
BANKBOX_GRAPHIC = 0x0E7C

#: What the shard says when a bank box opens (`Containers.cs:46-51`), and the ONLY
#: evidence either body gives that the box is open rather than merely visible (§D4).
BANK_OPEN_LINE = "Bank container has {items} items, {stones} stones"


@dataclass
class RoutedMockBody(MockBody):
    """`MockBody` plus routes, a closing bank box, a real banker menu, and lift/drop
    physics that can fail. Every anima2 `MockBody` fixture still behaves as it did."""

    #: Tiles still to walk for the current `WalkTo`, nearest first. Empty means no
    #: route — which is also what "arrived" and "no path exists" look like, because
    #: on the wire they are indistinguishable: `WalkTo` has no reply (§10.2).
    _route: list[tuple[int, int]] = field(default_factory=list)
    _route_goal: tuple[int, int] | None = None
    #: Where the held item came from, so a refused `Drop` can put it back exactly
    #: there. `(container, pos)` — `container is None` means it was on the ground.
    _lift_origin: tuple[int | None, Position] | None = None

    # --- Body protocol ---------------------------------------------------------

    def observe(self):
        """Advance any route by one tile, then snapshot — with terrain attached.

        The order matters: the route step happens *before* the snapshot, so an
        observation always reports the position the walk just reached rather than the
        one before it. That is what makes `walk_to`'s progress/stall detection read
        the same numbers here as it does against the bridge, whose `pump` advances
        the route and whose `observe` then reports it.
        """
        self._advance_route()
        obs = super().observe()
        obs.terrain = self._terrain()
        return obs

    def act(self, action: Action) -> None:
        if isinstance(action, WalkTo):
            self.actions.append(action)
            self._start_route(action.x, action.y)
            return
        if isinstance(action, Walk):
            # A `Walk` cancels an in-flight route — `contract.py:494`, and
            # `Session::apply_action` on the other side.
            self.cancel_route()
            super().act(action)
            return
        super().act(action)
        if isinstance(action, Say):
            self._say_bank(action)

    # --- routes ----------------------------------------------------------------

    def cancel_route(self) -> None:
        """Throw away the current route. The tool layer calls this when it interrupts
        a `walk_to`; against the shard the equivalent is a fresh `WalkTo` to the tile
        we are already standing on."""
        self._route.clear()
        self._route_goal = None

    def _start_route(self, x: int, y: int) -> None:
        """Replace any route with a BFS path to `(x, y)`.

        No path means no route and therefore no movement, which is deliberately the
        same observable state as "arrived": the shard's `WalkTo` has no reply either,
        so a brain that cannot tell them apart offline cannot tell them apart live.
        """
        self.cancel_route()
        self._route_goal = (x, y)
        start = (self.player.pos.x, self.player.pos.y)
        if chebyshev(self.player.pos, Position(x, y)) <= ROUTE_GOAL_SLOP:
            return  # already there by the shard's own definition of arrival
        self._route = self._bfs(start, (x, y))

    def _bfs(self, start: tuple[int, int], goal: tuple[int, int]) -> list[tuple[int, int]]:
        """Eight-direction breadth-first search to within `ROUTE_GOAL_SLOP` of `goal`.

        Neighbours are visited in `DIRECTION_DELTAS` order (N, NE, E, ...) so the path
        for a given world is always the same one — a route that varied between runs
        would make every walking test flaky for a reason no failure message would name.
        """
        goal_pos = Position(goal[0], goal[1])
        prev: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
        frontier = deque([start])
        visited = 0
        while frontier and visited < ROUTE_MAX_NODES:
            tile = frontier.popleft()
            visited += 1
            if tile != start and chebyshev(Position(*tile), goal_pos) <= ROUTE_GOAL_SLOP:
                path = []
                cur: tuple[int, int] | None = tile
                while cur is not None and cur != start:
                    path.append(cur)
                    cur = prev[cur]
                path.reverse()
                return path
            for dx, dy in DIRECTION_DELTAS:
                nxt = (tile[0] + dx, tile[1] + dy)
                if nxt in prev or self._is_blocked(nxt):
                    continue
                prev[nxt] = tile
                frontier.append(nxt)
        return []

    def _advance_route(self) -> None:
        """One tile per observation, the cadence `advance_route` runs at live."""
        if not self._route:
            return
        step = self._route[0]
        self._walk(direction_toward(self.player.pos, Position(*step)))
        if (self.player.pos.x, self.player.pos.y) != step:
            # The world moved under the route (something stepped into it). The shard
            # would re-path; the mock drops the route, so the tool layer sees a stall
            # and has to notice it rather than being carried through.
            self.cancel_route()
            return
        self._route.pop(0)
        if not self._route:
            self.cancel_route()

    def _is_blocked(self, tile: tuple[int, int]) -> bool:
        """A tile the player cannot enter: wall, edge, or somebody standing there.

        Mobiles block here and do not on the shard (`Mobile.CheckShove` lets a mobile
        with stamina push past), so this is the *pessimistic* reading — see §D13. The
        cost of being wrong this way is a longer route; the other way it is a brain
        that learns to walk through people.
        """
        x, y = tile
        x0, y0, x1, y1 = self.bounds
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return True
        if tile in self.blocked:
            return True
        return any((m.pos.x, m.pos.y) == tile for m in self.mobiles.values())

    def _walk(self, direction: int) -> None:
        """Step one tile — and close the bank box whether or not the step lands.

        ServUO closes the box in `Mobile.Move`, which runs before the walk is accepted
        or refused, so bumping a wall closes it exactly like walking does. That is the
        version that surprises people, so it is the version modelled (§D4).
        """
        self._close_bank_boxes()
        self.player.direction = direction & 0x07
        dx, dy = DIRECTION_DELTAS[direction & 0x07]
        target = (self.player.pos.x + dx, self.player.pos.y + dy)
        if self._is_blocked(target):
            return  # a turn, not a move — mirrors a server deny
        self.player.pos = Position(target[0], target[1], self.player.pos.z)

    # --- the banker ------------------------------------------------------------

    def _vendor_act(self, action: Action) -> bool:
        """Intercept banker popups; leave `MockVendor` entirely alone.

        anima2's own banker branch answers with a single Bank entry that always works.
        Overriding rather than patching keeps every `MockVendor` test passing on the
        vendored file while this class serves the real four-entry menu.
        """
        if isinstance(action, PopupRequest) and action.serial in self.bankers:
            self._banker_menu(action.serial)
            return True
        if isinstance(action, PopupSelect) and action.serial in self.bankers:
            self._banker_select(action)
            return True
        return super()._vendor_act(action)

    def _banker_menu(self, serial: int) -> None:
        """Build the menu, with each entry's `flags` fixed at REQUEST time.

        ServUO computes `Disabled` while serialising the packet, so the flags describe
        where we were standing when we asked — walk closer afterwards and the entry is
        still flagged, walk away and it still isn't. The tools' "stale popup" rule
        exists because of this, and it can only be tested against a mock that has it.
        """
        mobile = self.mobiles.get(serial)
        if mobile is None:
            return
        dist = chebyshev(self.player.pos, mobile.pos)
        if dist > MENU_RANGE:
            return  # out of update range: the server sends nothing at all
        self.popup = PopupMenu(
            serial=serial,
            entries=[
                PopupEntry(index=i, cliloc=cliloc, flags=1 if dist > reach else 0)
                for i, (cliloc, reach) in enumerate(BANKER_MENU)
            ],
        )

    def _banker_select(self, action: PopupSelect) -> None:
        """Consume the menu, then decide whether the click did anything.

        The menu is consumed FIRST and unconditionally (`lib.rs:843` — the client
        forgets it the moment it answers), so a second `PopupSelect` has no menu to
        act on regardless of what the first one achieved. Everything after that is a
        silent no-op on the wire: an entry flagged disabled, or an entry whose range
        we have since walked out of, produces no packet, no journal line, nothing.
        """
        menu = self.popup if isinstance(self.popup, PopupMenu) else None
        self.popup = None
        if menu is None or menu.serial != action.serial:
            return
        entry = next((e for e in menu.entries if e.index == action.index), None)
        if entry is None or entry.flags & 1:
            return
        reach = dict(BANKER_MENU).get(entry.cliloc)
        mobile = self.mobiles.get(action.serial)
        if reach is None or mobile is None:
            return
        if chebyshev(self.player.pos, mobile.pos) > reach:
            return
        if entry.cliloc == BANK_CLILOC:
            self._open_bank_box(self.bankers[action.serial])
        # Paperdoll opens a gump this world does not model; Buy/Sell on a banker want a
        # `MockVendor` and there isn't one. Both are accepted and do nothing, which is
        # the honest answer: the brain learns which entry banks gold by trying.

    def _say_bank(self, action: Say) -> None:
        """The second way to open a box: say "bank" near a banker.

        Modelled because it exists on the shard and a brain will find it — an offline
        world where only the popup works would make the `say` route look broken here
        and work live, which is the worst direction for a difference to run.
        """
        if action.text.strip().lower() != "bank":
            return
        for serial, banker in self.bankers.items():
            mobile = self.mobiles.get(serial)
            if mobile is None:
                continue
            if chebyshev(self.player.pos, mobile.pos) <= dict(BANKER_MENU)[BANK_CLILOC]:
                self._open_bank_box(banker)
                return
        # Out of earshot of any banker: no reply. Speech that nobody answers is not an
        # error, and the brain has to read the absence of the journal line to know.

    def _open_bank_box(self, banker: MockBanker) -> None:
        """Make the box visible, mark it open, and say so in the journal.

        The journal line is the whole mechanism: an item worn at `BANKBOX_LAYER` stays
        visible after the box closes, so "I can see the box" proves nothing and this
        line is the only proof of `opened` either body offers (§D4). It is spoken by
        the PLAYER, because that is who ServUO addresses it to — a report that filtered
        out its own serial would filter out the one line that matters.
        """
        banker.opened = True
        if banker.box_serial not in self.items:
            self.items[banker.box_serial] = ItemView(
                serial=banker.box_serial, graphic=BANKBOX_GRAPHIC, amount=1,
                pos=Position(), container=self.player.serial, layer=BANKBOX_LAYER,
                distance=0)
        count = sum(1 for i in self.items.values() if i.container == banker.box_serial)
        # `stones` is always 0: mock items carry no weight. The line's shape is what
        # the brain reads; the number is not something this world can honestly report.
        self._journal.append(JournalEntry(
            self.player.serial, self.player.name,
            BANK_OPEN_LINE.format(items=count, stones=0), 0, 0))

    def _close_bank_boxes(self) -> None:
        """Every open box shuts; the items in it stay visible. Both halves are the
        point — the visible-but-closed box is what makes a walked-then-dropped deposit
        bounce with nothing in the observation to explain it."""
        for banker in self.bankers.values():
            banker.opened = False

    # --- lift and drop ---------------------------------------------------------

    def _pick_up(self, action: PickUp) -> None:
        """Lift, but only within `LIFT_RADIUS` of a ground item — and remember where
        it came from, because a refused `Drop` has to put it back exactly there."""
        item = self.items.get(action.serial)
        if item is None or self.held is not None:
            return
        if item.container is None and chebyshev(self.player.pos, item.pos) > LIFT_RADIUS:
            return  # out of reach: no journal line, no packet, nothing (§D17)
        origin = (item.container, item.pos)
        super()._pick_up(action)
        if self.held is not None:
            self._lift_origin = origin

    def _drop(self, action: Drop) -> None:
        """Place the held item — into somewhere that accepts it, or back where it came
        from.

        The bounce is the behaviour worth having: the server refuses a drop into a
        container it will not let us reach and says nothing, and the item reappears in
        the pack a moment later. A mock that either accepted everything or dropped the
        item on the floor would both be wrong, and wrong in ways that make a working
        deposit look broken and a broken one look fine.
        """
        held = self.held
        if held is None:
            return
        container = getattr(action, "container", 0xFFFFFFFF)
        if container in (0xFFFFFFFF, None, 0):
            super()._drop(action)          # onto the ground, where anything may go
            self._merge_stacks(held)
            return
        if not self._accepts_drop(container):
            self._bounce(held)
            return
        super()._drop(action)
        self._merge_stacks(held)

    def _accepts_drop(self, container: int) -> bool:
        """Whether `container` is somewhere this player may put things.

        Walks the container chain rather than comparing one serial, so a bag inside the
        pack works and so does a bag inside an open bank box. A serial this world has
        never seen — a mobile, a typo, another player's box — ends the walk and is
        refused, which is the case that must not silently succeed.
        """
        pack = self._pack_serial()
        open_boxes = {b.box_serial for b in self.bankers.values() if b.opened}
        seen: set[int] = set()
        current: int | None = container
        while current is not None and current not in seen:
            if current == pack or current in open_boxes:
                return True
            seen.add(current)
            item = self.items.get(current)
            if item is None:
                return False
            current = item.container
        return False

    def _bounce(self, held: ItemView) -> None:
        """Put a refused item back at its recorded origin — merging if a remainder is
        waiting there, so the bounced serial can vanish exactly as it does live."""
        container, pos = self._lift_origin or (None, self.player.pos)
        held.container = container
        held.pos = pos if container is None else Position()
        self.items[held.serial] = held
        self.held = None
        self._merge_stacks(held)

    def _merge_stacks(self, placed: ItemView) -> None:
        """Fold `placed` into an identical stack already in the same place.

        ServUO merges into the RESTING stack, so the resting serial survives and the
        dropped one disappears. That direction is what makes a deposit's proof have to
        be "the container's total went up" rather than "my serial is in there" — the
        `held` release rule the tool layer is built around (§5).
        """
        if placed.serial not in self.items:
            return
        for other in list(self.items.values()):
            if other.serial == placed.serial or other.graphic != placed.graphic:
                continue
            if other.container != placed.container:
                continue
            if placed.container is None and (other.pos.x, other.pos.y) != (placed.pos.x,
                                                                          placed.pos.y):
                continue
            other.amount += placed.amount
            self.items.pop(placed.serial, None)
            return

    def _pack_serial(self) -> int | None:
        return next((i.serial for i in self.items.values()
                     if i.container == self.player.serial and i.layer == BACKPACK_LAYER),
                    None)

    # --- terrain ---------------------------------------------------------------

    def _terrain(self) -> dict:
        """The walkability window, in the bridge's own wire format (patch 4).

        Same dict shape, same indexing, same `'.'`/`'#'` alphabet as `agent.rs` sends,
        so `obs/terrain.py` renders one map for both bodies and the ASCII the model
        reads offline is the ASCII it reads live. `z` is flat (the mock has one
        elevation) and `doors` is empty (it has no doors) — both honest, both the shape
        a reader expects.
        """
        r = TERRAIN_RADIUS
        side = 2 * r + 1
        # The wire's `origin` is the window's TOP-LEFT corner — the player minus the
        # radius — not the player. `anima-core`'s `TerrainView` says so, and a mock that
        # sent the centre instead would agree with a reader that made the same mistake
        # and disagree with every shard.
        ox, oy = self.player.pos.x - r, self.player.pos.y - r
        walk = []
        for dy in range(side):
            for dx in range(side):
                walk.append("#" if self._is_blocked((ox + dx, oy + dy)) else ".")
        return {
            "origin": [ox, oy],
            "radius": r,
            "side": side,
            "walk": "".join(walk),
            "z": [self.player.pos.z] * (side * side),
            "doors": [],
        }

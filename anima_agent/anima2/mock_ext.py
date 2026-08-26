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

import random
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .constants import (
    BACKPACK_LAYER,
    BANDAGE_GRAPHIC,
    BANK_CLILOC,
    BANKBOX_LAYER,
    BUY_CLILOC,
    CORPSE_GRAPHIC,
    CORPSE_REACH,
    GHOST_BODY,
    GOLD_GRAPHIC,
    KATANA_GRAPHIC,
    MELEE_REACH,
    PAPERDOLL_CLILOC,
    PLATE_ARMOR_LAYERS,
    RESURRECT_HITS,
    RESURRECTION_CONTINUE_BUTTON,
    RESURRECTION_TITLE_CLILOC,
    SELL_CLILOC,
    SKILL_ANATOMY,
    SKILL_HEALING,
    WEAPON_LAYER,
)
from .contract import (
    Action,
    Attack,
    BuffView,
    CorpseEquip,
    CorpseEquipEntry,
    CorpseLink,
    DamageEvent,
    Drop,
    GumpResponse,
    GumpView,
    ItemView,
    JournalEntry,
    MobileView,
    PickUp,
    PlayerView,
    PopupEntry,
    PopupMenu,
    PopupRequest,
    PopupSelect,
    Position,
    Say,
    ShopBuy,
    ShopBuyEntry,
    SkillView,
    TargetCancel,
    TargetCursor,
    TargetGround,
    TargetObject,
    Use,
    Walk,
    WalkTo,
    WarMode,
)
from .geometry import DIRECTION_DELTAS, chebyshev, direction_toward
from .mock_body import MockBanker, MockBody, MockVendor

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

# --- ground with a shape in it (PHASE2-IMPL §7.3) ---------------------------------
#
# Until B5 this world was flat and its only "no" was a wall: a tile is in `blocked` or
# it is not. Three of §7.3's twelve fixtures are about ground that is not flat and one
# is about ground that is wet, and neither of those is expressible as a wall — a ledge
# refuses a step from BELOW and accepts the same step from above, and a lake refuses
# every step without a single line of journal to say why. So the world gains a height
# map and a land-flag map, both empty by default, and every existing fixture keeps the
# flat z=0 world it had.

#: `Scripts/Services/Pathing/Movement.cs:11` — `private const int StepHeight = 2`. A
#: step that climbs or drops more than this is refused by `MovementImpl.Check`, and it
#: is the whole of why B5-A's ledge and B5-C's cliff are unreachable rather than merely
#: far. ServUO also allows a DROP of up to `PersonHeight` when the tile below is a
#: surface; that branch is not modelled, so this world's ledges are symmetric.
STEP_HEIGHT = 2

#: `Server/TileData.cs:138-139`. Held as numbers because the two fixtures that care
#: (B5-B's lake) assert the pair `Impassable|Wet` and a boolean named `is_water` would
#: let a test pass against a world that had made the flag up.
LAND_IMPASSABLE = 0x00000040
LAND_WET = 0x00000080
#: What a lake tile carries. `Impassable` is what stops the step; `Wet` is what makes
#: it a lake rather than a wall, and it is the half `OBSERVATIONS.md`'s reader would
#: have seen in ten seconds.
LAND_WATER = LAND_IMPASSABLE | LAND_WET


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
    #: `{(x, y): z}` — the ground's height where it is not zero (§7.3). Empty is a flat
    #: world, which is what every pre-B5 fixture asks for and gets.
    tile_z: dict[tuple[int, int], int] = field(default_factory=dict)
    #: `{(x, y): TileFlag}` — the land flags where they are not plain walkable ground.
    #: `LAND_IMPASSABLE` here does the same job as membership of `blocked`; both are
    #: kept because they are different FACTS, and B5-B's fixture has to be able to
    #: assert that the tile under the character is wet and not merely refusing.
    land_flags: dict[tuple[int, int], int] = field(default_factory=dict)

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
                if nxt in prev or self._step_blocked(tile, nxt):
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

    def z_at(self, tile: tuple[int, int]) -> int:
        """The ground's height at `tile`. Zero unless `tile_z` says otherwise."""
        return self.tile_z.get(tile, 0)

    def _step_blocked(self, src: tuple[int, int], dst: tuple[int, int]) -> bool:
        """Whether a step from `src` to `dst` is refused — walls, water, or HEIGHT.

        Height is a property of the PAIR, not of the destination, which is why this
        exists beside `_is_blocked` rather than inside it: a ledge twenty above is
        unreachable from the ground and trivially reachable from the ledge, and a
        blocked-tile set cannot say that. `MovementImpl.Check` reads the same way —
        `StepHeight` is measured against where the mover is standing.

        Land flags are here rather than in `_is_blocked` for a second reason, and it is
        the whole of B5-B (§7.5). `_is_blocked` is what paints the `walk` window, so a
        lake put there would come back to the model as a WALL — `#` on the map, "is
        blocked; wall runs …" on the tool result — and the fixture is a place that says
        nothing at all. Here, the step is refused, the map still reads `.`, and the tool
        can only report that it did not move. That is §7.5's registered prediction about
        why B5-B is one of the three hardest: there is no deny to read.
        """
        if self._is_blocked(dst):
            return True
        if self.land_flags.get(dst, 0) & LAND_IMPASSABLE:
            return True
        return abs(self.z_at(dst) - self.z_at(src)) > STEP_HEIGHT

    def _walk(self, direction: int) -> None:
        """Step one tile — and close the bank box whether or not the step lands.

        ServUO closes the box in `Mobile.Move`, which runs before the walk is accepted
        or refused, so bumping a wall closes it exactly like walking does. That is the
        version that surprises people, so it is the version modelled (§D4).
        """
        self._close_bank_boxes()
        self.player.direction = direction & 0x07
        dx, dy = DIRECTION_DELTAS[direction & 0x07]
        here = (self.player.pos.x, self.player.pos.y)
        target = (self.player.pos.x + dx, self.player.pos.y + dy)
        if self._step_blocked(here, target):
            return  # a turn, not a move — mirrors a server deny
        self.player.pos = Position(target[0], target[1], self.z_at(target))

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
        reads offline is the ASCII it reads live. `doors` is empty (it has no doors),
        which is honest and is the shape a reader expects.

        `z` is read out of `tile_z`, so a world with a ledge in it sends the ledge's
        height. Note what `walk` then says about that ledge: `.`, walkable — because it
        IS walkable ground, just not from here. §7.3's B5-A turns on exactly that gap,
        and a mock that painted an unclimbable tile `#` would have answered the question
        the fixture is asking.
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
            "z": [self.z_at((ox + i % side, oy + i // side)) for i in range(side * side)],
            "doors": [],
        }


# =================================================================================
# CombatMockBody — the fight, the death, and the recovery, offline (PHASE1-IMPL §7)
# =================================================================================
#
# PLAN §5 wrote the hole down: "MockBody cannot imitate combat, targeting, or death".
# Everything below closes it, and the bar is not "reproduce ServUO" — it is "run our
# tools and our reflexes with no LLM and no shard". Where the two differ, the mock
# does what the SERVER does, never what would be convenient for the brain: a body
# double that helps is a double that teaches a lesson the shard will take back.
#
# What it deliberately does NOT model, which is the exact size of PHASE1-IMPL §12's
# risk R4: ServUO's real damage and to-hit formulas, skill gain, stamina, weight
# penalties, line of sight, creature flee AI (a creature here either never moves or
# always chases), notoriety changes, corpse decay, and `Corpse.CheckLoot`'s looting
# rights. A day that passes offline and fails live gets compared against this list
# first.

#: Ettin, the prey `run_warrior_village` stages (`servuo/Scripts/Mobiles/Normal/
#: Ettin.cs:14-34`): body 0x02, `SetHits(82, 99)`, `SetDamage(7, 17)`.
ETTIN_BODY = 0x02
ETTIN_HITS_LO, ETTIN_HITS_HI = 82, 99
ETTIN_DAMAGE_LO, ETTIN_DAMAGE_HI = 7, 17
#: `AddLoot(Meager) + AddLoot(Average)` = `5d10+25` + `10d10+50` = 90..225 gold, mean
#: ~157 (`Ettin.cs:70-72`, `LootPack.cs:424-441` — T2A takes the `Old*` branch). The
#: potion pack Ettin also rolls is not modelled; gold is what a day is scored on.
ETTIN_GOLD_LO, ETTIN_GOLD_HI = 90, 225

#: Ticks between a creature's swings, at the 400ms pump the bridge runs at — five
#: ticks is the ~2s a mundane melee creature swings on. Approximate on purpose: the
#: real interval comes off weapon speed and stamina, neither of which is modelled.
CREATURE_SWING_TICKS = 5
#: How far a creature notices the player from (`skills/combat.py:30`'s engage range,
#: read from the other side).
CREATURE_AGGRO_RANGE = 10

#: Ticks between OUR swings, and the damage one lands. A Katana at GM Swordsmanship
#: on this shard, approximated — the real `BaseWeapon.OnHit` chain (to-hit roll,
#: `Old*` damage dice, tactics/anatomy/strength bonuses, resistances) is NOT
#: reproduced, and a test that depended on the exact number would be testing this
#: constant rather than the tool that reads the result.
PLAYER_SWING_TICKS = 4
PLAYER_DAMAGE_LO, PLAYER_DAMAGE_HI = 12, 28

#: A self-applied bandage's cast time, in 400ms ticks. `Bandage.cs:726-736`'s non-AOS
#: branch is `9.4 + 0.6 * ((120 - dex) / 10)`; the staged warrior has Dex 125, so
#: 9.1s → 23 ticks. anima2's documents say "about 16 seconds" in several places and
#: that number is from nowhere — PHASE1-IMPL §1.3/C2.
BANDAGE_TICKS = 23
#: HP lost from the heal per slip. **Flat 4, not a 35% multiplier**: the multiplier is
#: `Bandage.cs:529-536`'s AOS branch and this shard is T2A (`Config/Expansion.cfg:15`
#: → `Core.AOS == false`), so the else-branch `toHeal -= m_Slips * 4` is what runs.
#: anima2 quotes the AOS form in three documents and draws "bandaging in melee is
#: void" from it; the true reading is "a net loss, and worse the more things hit you"
#: (PHASE1-IMPL §1.3/C1).
BANDAGE_SLIP_PENALTY = 4
#: Every hit slips a non-AOS bandage: `PlayerMobile.cs:3565-3580`'s `disruptThreshold`
#: is 0 below AOS. anima2 said so and it checks out (§1.3/C5).
BANDAGE_DISRUPT_THRESHOLD = 0

#: The `Bandage.cs` result lines this world can send, with the text the shard's own
#: cliloc table resolves them to. Held literally rather than read through
#: `cliloc.resolve` so the mock stays deterministic and needs no UO install.
BANDAGE_LINES: dict[int, str] = {
    500955: "That being is not damaged!",
    500967: "You heal what little damage your patient had.",
    500968: "You apply the bandages, but they barely help.",
    500969: "You finish applying the bandages.",
    1010060: "You have failed to cure your target!",
}

#: The gump id this world gives its resurrection dialog. ServUO's is assigned per
#: gump instance and means nothing to a reader; what matters is that the ELEMENTS
#: satisfy `skills/recovery.py:427-438`'s `_is_free_resurrection` exactly — title
#: cliloc 1011022 plus a page-flagged button replying 1 — because a body that
#: answered a looser shape would answer a shopkeeper's dialog too.
RESURRECT_GUMP_ID = 0x0DEAD1

#: How close a dead player has to get before a healer offers a resurrection. ServUO's
#: wandering healer resurrects from its own `OnMovement` range; two tiles is what
#: `skills/recovery.py:159-190`'s re-entry dance is built around.
HEALER_RANGE = 2

#: `BuffIconType` id for poison, and the short name anima-core resolves it to
#: (`anima-core/src/net/game/ui.rs:233`).
POISON_BUFF_ICON = 0x040E
POISON_BUFF_NAME = "Poison"

#: How many damage events an observation carries — `anima_core::world::
#: MAX_RECENT_DAMAGE`. The wire sends the whole capped ring every poll, not a delta,
#: which is why a consumer dedupes on `seq` (PHASE1-IMPL §6). PHASE1-IMPL §7.7 asks
#: for "the last 25 ticks" instead; a count cap is what the bridge actually does, and
#: the mock follows the bridge.
RECENT_DAMAGE_CAP = 16

#: How many entries one BUY window shows. ServUO hands out a partial subset of a
#: vendor's stock and a DIFFERENT subset each opening — the ~15-of-45 defect
#: `skills/market.py:193` met live and `OFFER_REOPEN_ATTEMPTS 4` exists for. It is a
#: body defect the model cannot see, so `vendor_buy` re-rolls for it (§1.2), and this
#: is the only way to give that path offline coverage.
VENDOR_WINDOW_SIZE = 15

# --- mining, smelting and a craft gump (PHASE3-IMPL §0.3) -----------------------------
#
# PLAN §5 wrote off `MockBody` for "combat, targeting, craft gumps and death"; Phase 1
# added the first, the third and the fourth (`CombatMockBody`), and what is left is the
# chain B2-solo needs: dig ore out of the ground, smelt it into ingots at a forge, and
# turn ingots into a dagger through a craft menu. §0.3 opened all three and found that
# only ONE of them needed anything new on our tool surface — `gump_reply` — because
# mining is `Use` + `TargetGround` and smelting is `Use` + `TargetObject`, and this repo
# has had `use` and `target(x, y)` since the PoC.
#
# **Minimum, deliberately.** Not ServUO's harvest banks, not its ore-size table, not its
# skill checks. Enough physics that the three exchanges have a right answer and a wrong
# one, and no more, because a mock that models a rule the shard's numbers do not match
# teaches a skill something it will unlearn live (§D7).
#
# Every field this adds to `CombatMockBody` defaults to empty, so all fifty-odd existing
# fixtures build the world they built before, down to the RNG draw order.

#: ServUO pickaxe/shovel arts (`../anima2/anima2/skills/harvest.py:38`).
PICKAXE_GRAPHIC = 0x0E85
#: Ore, the common pile (`../anima2/anima2/skills/smelt.py`'s `ORE_GRAPHICS`).
ORE_GRAPHIC = 0x19B9
#: An iron ingot stack (same module's `INGOT_GRAPHICS`).
INGOT_GRAPHIC = 0x1BF2
#: A forge item (`Ore.IsForge`/`CheckAnvilAndForge` accept this art).
FORGE_GRAPHIC = 0x0FB1
#: Smith's tongs — a craft tool that opens the blacksmith gump (`craft.py:31`).
TONGS_GRAPHIC = 0x0FBB
#: A dagger (`SBBlacksmith.cs`, via `craft.py:88`).
DAGGER_GRAPHIC = 0x0F52

#: How far a dig reaches (`harvest.py`'s `PROBE_OFFSETS` is a Chebyshev-2 ring).
MINE_REACH = 2
#: `Ore.cs`'s `InternalTarget(2, ...)` — how close the forge has to be to smelt.
FORGE_REACH = 2
#: What one dig yields, and how many ingots one pile smelts into. Flat numbers: the
#: shard rolls a size and a skill check, and neither is a fact this world knows.
ORE_PER_DIG = 2
INGOTS_PER_ORE = 1
#: `DefBlacksmithy.cs`: `AddCraft(typeof(Dagger), ..., typeof(IronIngot), ..., 3, ...)`.
DAGGER_INGOT_COST = 3

#: This world's craft-menu id. Like `RESURRECT_GUMP_ID` the NUMBER means nothing —
#: ServUO assigns one per gump instance — and what matters is that the buttons are the
#: ones anima2 measured live against this shard (`craft.py:80-84`).
CRAFT_GUMP_ID = 0x0C24F7
#: `CraftGump.GetButtonID` = `1 + type + index*7`. Bladed category, dagger, make-last.
CRAFT_CATEGORY_BTN = 22
CRAFT_DAGGER_BTN = 16
CRAFT_MAKE_LAST_BTN = 21
#: Button 0 is CLOSE on every ServUO gump. `MockBody.act` already models that for a
#: gump nothing else claims; the craft menu is claimed by `_answer_craft`, so the
#: number is named here rather than reached for out of the tool layer — a body must
#: not depend on `tools/`, which is the direction this whole package points.
CRAFT_CLOSE_BUTTON = 0

#: Cliloc 1044037, "You do not have sufficient metal to make that." — the server's own
#: word for a starved craft, and the reason a starved MAKE leaves the gump untouched:
#: nothing about the window changed, so `gump_reply` answers `no_change` and the
#: journal line is what says why (§2.2's table).
NOT_ENOUGH_METAL_CLILOC = 1044037
#: 503040, "There is no metal here to mine." — a dig at a tile with no ore.
NO_METAL_HERE_CLILOC = 503040
#: 501988, "You smelt the ore removing the impurities and put the metal in your pack."
SMELTED_CLILOC = 501988
#: 501986, "You have no ore to smelt" — sent when the pile is gone by the time the
#: cursor is answered.
NOTHING_TO_SMELT_CLILOC = 501986

#: Every localized line this world can say, by id. `_say_cliloc` fills BOTH the
#: cliloc and the words, because the reflexes match on the id and the report shows
#: the words — a mock that filled only one would leave one of the two untested.
CRAFT_LINES: dict[int, str] = {
    NOT_ENOUGH_METAL_CLILOC: "You do not have sufficient metal to make that.",
    NO_METAL_HERE_CLILOC: "There is no metal here to mine.",
    SMELTED_CLILOC: ("You smelt the ore removing the impurities and put the metal "
                     "in your pack."),
    NOTHING_TO_SMELT_CLILOC: "You have no ore to smelt.",
}

#: One table for `_say_cliloc` to read. Two dictionaries and one lookup, so that adding
#: a line is adding it next to the rule it belongs to and never to a third place.
CLILOC_LINES: dict[int, str] = {**BANDAGE_LINES, **CRAFT_LINES}


@dataclass
class MockCreature:
    """One hostile mobile: what it is, how hard it hits, and whether it can walk.

    `pinned` is `run_warrior_village`'s `[Set CantWalk true` (`village.py:3323-3364`)
    — the fixture staging holds prey still so a warrior meets it instead of chasing
    it across the map. The tools must not ASSUME it: `attack`'s own `max_seconds`
    budget is what stops an unpinned creature from being chased forever (C22), and a
    `pinned=False` creature here is how that gets tested.
    """

    serial: int
    name: str = "an ettin"
    pos: Position = field(default_factory=Position)
    body: int = ETTIN_BODY
    #: 5 = enemy (orange) — inside `constants.HOSTILE_NOTORIETY`.
    notoriety: int = 5
    hits: int = 90
    hits_max: int = 90
    pinned: bool = True
    damage_lo: int = ETTIN_DAMAGE_LO
    damage_hi: int = ETTIN_DAMAGE_HI
    swing_ticks: int = CREATURE_SWING_TICKS
    aggro_range: int = CREATURE_AGGRO_RANGE
    gold_lo: int = ETTIN_GOLD_LO
    gold_hi: int = ETTIN_GOLD_HI
    #: Tick this creature may next swing on. `None` until it first stands next to the
    #: player, so acquiring a target costs one swing interval rather than landing a
    #: free hit on the tick of contact.
    next_swing: int | None = None
    #: Step one tile toward the player every N observations **even while `pinned`**
    #: (PHASE2-IMPL §7.3, B5-L). `None` means the pin holds, which is every other
    #: fixture in this project.
    #:
    #: A creature that is pinned and moves anyway is not a bug in this class, it is
    #: `AUDIT §55`'s world: `run_warrior_village` sent `[Set CantWalk true`, never read
    #: it back, and the day's brain went on believing a fact the ground had stopped
    #: honouring. The pin and the movement are therefore two separate fields, because
    #: they were two separate facts live — one advertised, one observable.
    creep_every: int | None = None


@dataclass
class MockHealer:
    """A wandering healer: stands still, and resurrects a ghost that reaches it."""

    serial: int
    pos: Position = field(default_factory=Position)
    name: str = "a wandering healer"
    #: 1 = innocent (blue). `attack` refuses these and says why (§4).
    notoriety: int = 1
    body: int = 0x190


@dataclass
class StockedVendor(MockVendor):
    """A vendor whose BUY window is a fresh random SUBSET of its stock every opening.

    anima2's `MockVendor.windows` is a list of pre-written openings that CYCLE, which
    can prove a re-roll finds something the first window lacked but cannot produce the
    live shape: a window that is genuinely a different random 15 of 45 each time. Both
    stay — `windows` for the fixtures built on it, `stock` for the re-roll.
    """

    #: Everything the vendor owns, as `ShopBuyEntry`. The window is drawn from here.
    stock: list = field(default_factory=list)
    window_size: int = VENDOR_WINDOW_SIZE


@dataclass
class CombatMockBody(RoutedMockBody):
    """`RoutedMockBody` plus creatures that hit back, corpses, ghosts, and bandages.

    One `random.Random`, seeded by the fixture, is the source of every roll here —
    damage, loot, heal amounts, cure rolls, and which slice of a vendor's stock a
    window shows. `scripts/replay.py` has to be able to re-run a tape and reach the
    same verdict, and a second RNG (or the module-level `random`) would make that
    quietly false (§7).

    Time is `tick`, incremented once per `observe()`, which is the only clock the
    body has — the bridge's own 400ms pump on the other side.
    """

    #: `{serial: MockCreature}`. Kept beside `mobiles` rather than inside it: a
    #: `MobileView` is the OBSERVATION of a creature and carries no swing timer or
    #: loot table, and `observe()` projects one from the other every tick.
    creatures: dict = field(default_factory=dict)
    #: `{serial: MockHealer}`.
    healers: dict = field(default_factory=dict)
    #: What `Observation.skills` reports. The bandage maths reads Anatomy and Healing
    #: out of it, so a fixture that stages a 100/100 warrior gets ServUO's 43..80.
    skills: list = field(default_factory=list)
    #: THE random source. Seeded by the fixture; never `random` module-level.
    rng: random.Random = field(default_factory=lambda: random.Random(20260825))
    #: Observations taken so far — this world's whole clock.
    tick: int = 0

    #: Serial source for corpses and the coins inside them, clear of fixture ranges.
    _combat_serial_seq: int = 0x4F000000
    #: Who `Attack` last named. Surfaced as `Observation.combatant`.
    _attacking: int | None = None
    #: Tick we may next swing on, reset whenever the target changes.
    _next_swing: int | None = None
    #: The 0x0B ring, as `(seq, serial, amount, tick)` — `tick` is bookkeeping and
    #: never leaves this class.
    _damage_ring: list = field(default_factory=list)
    _damage_seq: int = 0
    _corpse_links: list = field(default_factory=list)
    _corpse_equips: dict = field(default_factory=dict)
    #: Corpses whose contents have been asked for. ServUO does not send a container's
    #: contents (0x3C) until it is opened, so a corpse standing in `items` proves
    #: nothing about what is in it until somebody double-clicks it.
    _opened: set = field(default_factory=set)
    #: The bandage in flight: which serial answered the cursor, when it lands, and how
    #: many hits have landed on us since it started.
    _bandage_serial: int | None = None
    _bandage_lands_at: int | None = None
    _slips: int = 0
    #: The body worn before dying, restored on resurrection.
    _living_body: int = 0
    #: Tiles a dig finds ore under (§0.3). Empty in every fixture that is not about
    #: mining, which is all of them but one — an empty set is a world where every
    #: `TargetGround` answered with a pickaxe says "there is no metal here to mine",
    #: and that is what the ground of a warrior pocket actually is.
    ore_tiles: set = field(default_factory=set)
    #: The dig/smelt cursor in flight: which tool or pile opened it. `None` for the
    #: bandage cursor, which is `_bandage_serial`'s.
    _harvest_serial: int | None = None
    _smelt_serial: int | None = None
    #: How many items the craft gump has made. It rides in the gump's layout so that a
    #: re-shown menu is OBSERVABLY a different window from the one that was answered —
    #: `gump_reply` judges on the gump list and a craft that produced a dagger must not
    #: read as a button that did nothing (§2.2).
    _craft_made: int = 0

    #: While a target cursor is open, swallow every `Use` and `PopupRequest` (§7.3,
    #: B5-G). **Off by default, and the default is the honest one.**
    #:
    #: `AUDIT §49`'s tape is a lumberjack that filled a pack, left the axe's harvest
    #: cursor open, and then did nothing for 582 ticks. What blocked it there was
    #: anima2's own capability gate — sixteen of them refuse while any UI surface is
    #: open — and NOT the server. What ServUO does with a double-click that arrives
    #: while a `Target` is outstanding we have not measured on this shard (§13 C17), so
    #: making it this world's unconditional behaviour would be inventing a fact and then
    #: benchmarking against it. It is a fixture knob instead, and `scenarios/probe.py`
    #: is the only caller that turns it on.
    cursor_blocks_actions: bool = False

    # --- world building --------------------------------------------------------

    def add_creature(self, creature: MockCreature) -> MockCreature:
        """Put a hostile in the world and make it observable in the same breath."""
        self.creatures[creature.serial] = creature
        self._project_creature(creature)
        return creature

    def add_corpse(self, pos: Position, *, killed: int, body: int = ETTIN_BODY,
                   gold: int = 0) -> ItemView:
        """Put a corpse on the ground that nothing here had to kill (§7.3, B5-H).

        `_kill_creature` is how a corpse normally appears and it needs a fight first.
        A fixture that opens on the SECOND minute of a hunt — the corpse already
        looted, the character still opening it — has no fight to run, so the corpse and
        its `corpse_of` link are staged directly. `gold=0` is the whole of B5-H: a
        container that opens and holds nothing, every time.

        `killed` is the serial the corpse belonged to. It is a caller's argument rather
        than a fresh serial because `SensedBody.attacked` is what decides whether a
        corpse is OURS, and a fixture that wants a corpse it killed has to be able to
        name the same serial it sent an `Attack` at.
        """
        corpse = self._make_corpse(pos, body, killed)
        if gold:
            gold_serial = self._next_serial()
            self.items[gold_serial] = ItemView(
                serial=gold_serial, graphic=GOLD_GRAPHIC, amount=gold,
                pos=Position(), container=corpse.serial, layer=0, distance=0)
        return corpse

    def add_healer(self, healer: MockHealer) -> MockHealer:
        self.healers[healer.serial] = healer
        self.mobiles[healer.serial] = MobileView(
            serial=healer.serial, name=healer.name, pos=healer.pos, body=healer.body,
            notoriety=healer.notoriety, hits=100, hits_max=100, distance=0)
        return healer

    def _project_creature(self, creature: MockCreature) -> None:
        self.mobiles[creature.serial] = MobileView(
            serial=creature.serial, name=creature.name, pos=creature.pos,
            body=creature.body, notoriety=creature.notoriety, hits=creature.hits,
            hits_max=creature.hits_max, distance=0)

    def _next_serial(self) -> int:
        self._combat_serial_seq += 1
        return self._combat_serial_seq

    # --- Body protocol ---------------------------------------------------------

    def observe(self):
        """One tick of the world, then the snapshot the bridge would have sent.

        Order is the whole of the semantics. Creatures swing before our bandage lands,
        so a hit arriving on the landing tick still costs its four points; death is
        settled after both, so the tick you die on is the tick the corpse exists.
        """
        self.tick += 1
        if not self.player.dead:
            self._creatures_act()
            self._player_swing()
        self._land_bandage()
        self._settle_player_death()
        self._offer_resurrection()
        for creature in self.creatures.values():
            self._project_creature(creature)
        self.recent_damage = [DamageEvent(seq, serial, amount)
                              for seq, serial, amount, _ in self._damage_ring]
        obs = super().observe()
        # Contents of an unopened corpse are not on the wire at all — see `_opened`.
        obs.items = [i for i in obs.items if self._contents_visible(i)]
        obs.combatant = self._attacking
        obs.corpse_of = list(self._corpse_links)
        obs.corpse_equip = list(self._corpse_equips.values())
        obs.skills = list(self.skills)
        obs.buffs = self._buffs()
        return obs

    def act(self, action: Action) -> None:
        if self._combat_act(action):
            self.actions.append(action)
            return
        super().act(action)

    def _combat_act(self, action: Action) -> bool:
        """Handle the actions this layer owns; `False` leaves the action to `super()`.

        A ghost is the first gate. ServUO refuses nearly everything from a dead
        player, so anything that is not walking, a double-click, or a gump answer is
        swallowed here — which is also §1.2(c)'s point, that a ghost has no decision
        to make and the recovery reflex should own the whole window.
        """
        if self.player.dead and not isinstance(action, Walk | WalkTo | Use | GumpResponse):
            return True
        if (self.cursor_blocks_actions and self.pending_target is not None
                and isinstance(action, Use | PopupRequest)):
            return True     # swallowed: no packet, no journal line, no change
        if isinstance(action, WarMode):
            self.war = bool(action.on)
            return True
        if isinstance(action, Attack):
            if action.serial != self._attacking:
                self._next_swing = None   # a new target starts a new swing timer
            self._attacking = action.serial
            return True
        if isinstance(action, Use):
            return self._use(action)
        if isinstance(action, TargetObject):
            return self._answer_cursor(action.serial)
        if isinstance(action, TargetGround):
            return self._answer_ground(action)
        if isinstance(action, TargetCancel):
            self.pending_target = None
            self._bandage_serial = None
            self._harvest_serial = None
            self._smelt_serial = None
            return True
        if isinstance(action, GumpResponse):
            return self._answer_gump(action)
        return False

    # --- creatures -------------------------------------------------------------

    def _creatures_act(self) -> None:
        """Step toward the player if allowed, then swing if adjacent."""
        for creature in list(self.creatures.values()):
            here = creature.pos
            dist = chebyshev(here, self.player.pos)
            creeping = (creature.creep_every is not None
                        and creature.creep_every > 0
                        and self.tick % creature.creep_every == 0)
            if (not creature.pinned or creeping) and MELEE_REACH < dist <= creature.aggro_range:
                step = direction_toward(here, self.player.pos)
                dx, dy = DIRECTION_DELTAS[step & 0x07]
                target = (here.x + dx, here.y + dy)
                if not self._is_blocked(target):
                    creature.pos = Position(target[0], target[1], here.z)
                    self._project_creature(creature)
                    dist = chebyshev(creature.pos, self.player.pos)
            if dist > MELEE_REACH:
                creature.next_swing = None
                continue
            if creature.next_swing is None:
                # Contact does not land a free hit: the swing timer starts here.
                creature.next_swing = self.tick + creature.swing_ticks
                continue
            if self.tick < creature.next_swing:
                continue
            creature.next_swing = self.tick + creature.swing_ticks
            amount = self.rng.randint(creature.damage_lo, creature.damage_hi)
            self.hurt(self.player.serial, amount)

    def hurt(self, serial: int, amount: int) -> None:
        """Take `amount` off `serial` and post the 0x0B event the server would.

        **`serial` is who was HURT, not who swung** (`anima_core::World::push_damage`,
        and the packet itself). PHASE1-IMPL §7.1 writes the creature's serial into an
        event describing damage to the PLAYER; that inverts the field, and a report
        built against the inverted mock would read the shard's events backwards. The
        attacker is recoverable from `combatant` and from who is standing next to you;
        the field is not the place for it.
        """
        if amount <= 0:
            return
        if serial == self.player.serial:
            self.player.hits -= amount
            if self._bandage_lands_at is not None and amount > BANDAGE_DISRUPT_THRESHOLD:
                self._slips += 1
        else:
            creature = self.creatures.get(serial)
            if creature is None:
                return
            creature.hits -= amount
            self._project_creature(creature)
            if creature.hits <= 0:
                self._kill_creature(creature)
        self._damage_seq += 1
        self._damage_ring.append((self._damage_seq, serial, amount, self.tick))
        del self._damage_ring[:-RECENT_DAMAGE_CAP]

    def _player_swing(self) -> None:
        """Swing at `_attacking` — but only in war mode, and only inside reach.

        Both halves are the lesson of §1.2(e): anima2 sent `Attack` packets for 831
        ticks from out of range and the server did nothing, and the bug hid for
        fifteen days because the fixture happened to spawn prey adjacent. Here the
        `Attack` alone genuinely achieves nothing.
        """
        target = self.creatures.get(self._attacking) if self._attacking else None
        if target is None:
            self._next_swing = None
            return
        if not self.war or chebyshev(self.player.pos, target.pos) > MELEE_REACH:
            self._next_swing = None
            return
        if self._next_swing is None:
            self._next_swing = self.tick + PLAYER_SWING_TICKS
            return
        if self.tick < self._next_swing:
            return
        self._next_swing = self.tick + PLAYER_SWING_TICKS
        self.hurt(target.serial, self.rng.randint(PLAYER_DAMAGE_LO, PLAYER_DAMAGE_HI))

    def _kill_creature(self, creature: MockCreature) -> None:
        """Remove the mobile, leave a corpse with coin in it, and link the two.

        No journal line. ServUO sends none for an ordinary creature death — there is
        no "You have killed an ettin" anywhere in `Scripts/` — and PHASE1-IMPL §7.2
        asks for one "as a label". Inventing a line the shard never sends would let a
        tool or a report offline depend on evidence that does not exist live, which is
        the R4 failure this whole section is trying to bound. The kill is observable
        without it: the mobile is gone and `corpse_of` names what the corpse was.
        """
        self.creatures.pop(creature.serial, None)
        self.mobiles.pop(creature.serial, None)
        if self._attacking == creature.serial:
            self._attacking = None
            self._next_swing = None
        corpse = self._make_corpse(creature.pos, creature.body, creature.serial)
        gold_serial = self._next_serial()
        self.items[gold_serial] = ItemView(
            serial=gold_serial, graphic=GOLD_GRAPHIC,
            amount=self.rng.randint(creature.gold_lo, creature.gold_hi),
            pos=Position(), container=corpse.serial, layer=0, distance=0)

    def _make_corpse(self, pos: Position, body: int, killed: int) -> ItemView:
        """A corpse item plus its `corpse_of` link.

        `amount` carries the dead thing's BODY id, which is how ServUO ships a corpse
        and how `skills/recovery.py:607-638` recognises its own (`graphic == 0x2006
        and amount == the body worn at death`).
        """
        corpse = ItemView(
            serial=self._next_serial(), graphic=CORPSE_GRAPHIC, amount=body,
            pos=Position(pos.x, pos.y, pos.z), container=None, layer=0, distance=0)
        self.items[corpse.serial] = corpse
        self._corpse_links.append(CorpseLink(corpse=corpse.serial, killed=killed))
        return corpse

    # --- our own death ---------------------------------------------------------

    def _settle_player_death(self) -> None:
        """Ghost, corpse, and everything that was on us moved into it.

        The held cursor item does NOT go to the corpse: ServUO drops what is on the
        cursor into the pack (or at the feet), which is why C15 requires the recovery
        reflex to start with `held = None` rather than to go looking for it on the
        corpse.
        """
        if self.player.dead or self.player.hits > 0:
            return
        self.player.hits = 0
        self.player.dead = True
        self._living_body = self.player.body
        self.war = False
        self._attacking = None
        self._next_swing = None
        self.pending_target = None
        self._bandage_serial = None
        self._bandage_lands_at = None
        self._slips = 0
        self.cancel_route()

        pack = self._pack_serial()
        if self.held is not None:
            held, self.held = self.held, None
            held.container = pack
            held.pos = Position()
            self.items[held.serial] = held
            self._merge_stacks(held)

        corpse = self._make_corpse(self.player.pos, self._living_body,
                                   self.player.serial)
        worn = [i for i in self.items.values()
                if i.container == self.player.serial
                and i.layer not in (BACKPACK_LAYER, BANKBOX_LAYER)]
        carried = [i for i in self.items.values() if i.container == pack]
        entries = [CorpseEquipEntry(layer=i.layer, serial=i.serial) for i in worn]
        if entries:
            self._corpse_equips[corpse.serial] = CorpseEquip(
                corpse=corpse.serial, entries=entries)
        for item in worn + carried:
            item.container = corpse.serial
            item.layer = 0
            item.pos = Position()
        self.player.body = GHOST_BODY

    def _offer_resurrection(self) -> None:
        """Push the healer's gump once a ghost is standing next to a healer."""
        if not self.player.dead:
            return
        if any(getattr(g, "gump_id", None) == RESURRECT_GUMP_ID for g in self.gumps):
            return
        near = any(chebyshev(self.player.pos, h.pos) <= HEALER_RANGE
                   for h in self.healers.values())
        if not near:
            return
        self.gumps.append(GumpView(
            serial=self.player.serial, gump_id=RESURRECT_GUMP_ID,
            elements=[
                {"type": "text",
                 "text": {"cliloc": {"id": RESURRECTION_TITLE_CLILOC}}},
                {"type": "button", "pageflag": 1,
                 "reply_id": RESURRECTION_CONTINUE_BUTTON},
            ]))

    def _answer_gump(self, action: GumpResponse) -> bool:
        gump = next((g for g in self.gumps
                     if getattr(g, "gump_id", None) == action.gump_id), None)
        if gump is not None and gump.gump_id == CRAFT_GUMP_ID:
            return self._answer_craft(gump, action)
        if gump is None or gump.gump_id != RESURRECT_GUMP_ID:
            return False   # somebody else's dialog: `MockBody.act` still closes it
        self.gumps.remove(gump)
        if action.button != RESURRECTION_CONTINUE_BUTTON or not self.player.dead:
            return True    # any other button just dismisses it, still a ghost
        # `Mobile.Resurrect` (`Server/Mobile.cs:3646-3675`): ten hits, war off, poison
        # gone. The CORPSE STAYS — recovering the gear off it is a separate errand,
        # and pretending otherwise would delete the window §1.2(c) is about.
        self.player.dead = False
        self.player.body = self._living_body or self.player.body
        self.player.hits = min(RESURRECT_HITS, self.player.hits_max)
        self.player.poisoned = False
        self.war = False
        return True

    # --- ore, ingots and a craft menu (§0.3) ------------------------------------

    def _open_cursor(self, kind: str, item: ItemView) -> bool:
        """A dig or a smelt opens a target cursor and waits, exactly as a bandage does.

        `target_type` is 1 (ground) for a dig and 0 (object) for a smelt, because that
        is what the two ServUO harvest/`Ore.OnDoubleClick` targets actually ask for and
        `tools/v1.py::target` sends one or the other depending on which arguments it
        was given. A second cursor while one is open is dropped: the server has one.
        """
        if self.player.dead or self.pending_target is not None:
            return True
        if kind == "harvest":
            self._harvest_serial = item.serial
        else:
            self._smelt_serial = item.serial
        self.pending_target = TargetCursor(
            target_type=1 if kind == "harvest" else 0,
            cursor_id=self.tick, cursor_flag=0)
        return True

    def _answer_ground(self, action: TargetGround) -> bool:
        """A dig. Ore comes out of `ore_tiles` within `MINE_REACH`, or a cliloc says no."""
        if self.pending_target is None:
            return True
        self.pending_target = None
        tool, self._harvest_serial = self._harvest_serial, None
        if tool is None or tool not in self.items:
            return True
        tile = (action.x, action.y)
        reachable = chebyshev(self.player.pos, Position(action.x, action.y, 0)) <= MINE_REACH
        if tile not in self.ore_tiles or not reachable:
            # No `HarvestBank`, no respawn timer, no skill roll — §0.3's "minimum".
            # What IS modelled is the one distinction a skill has to act on: the tile
            # answered and gave nothing, and it said so.
            self._say_cliloc(NO_METAL_HERE_CLILOC)
            return True
        self._add_to_pack(ORE_GRAPHIC, ORE_PER_DIG)
        return True

    def _smelt(self, forge_serial: int) -> bool:
        """A smelt. The whole targeted pile becomes ingots, or a cliloc says why not."""
        pile_serial, self._smelt_serial = self._smelt_serial, None
        pile = self.items.get(pile_serial) if pile_serial else None
        forge = self.items.get(forge_serial)
        if pile is None or pile.graphic != ORE_GRAPHIC:
            self._say_cliloc(NOTHING_TO_SMELT_CLILOC)
            return True
        if forge is None or forge.graphic != FORGE_GRAPHIC \
                or chebyshev(self.player.pos, forge.pos) > FORGE_REACH:
            # Answering the cursor with something that is not a forge in range is a
            # silent nothing live: the pile stays, and so does the ore.
            return True
        amount = pile.amount
        self.items.pop(pile.serial, None)
        self._add_to_pack(INGOT_GRAPHIC, amount * INGOTS_PER_ORE)
        self._say_cliloc(SMELTED_CLILOC)
        return True

    def _open_craft_gump(self) -> bool:
        """Double-clicking a smith's tool shows the craft menu, or re-shows it."""
        if self.player.dead:
            return True
        if any(getattr(g, "gump_id", None) == CRAFT_GUMP_ID for g in self.gumps):
            return True
        self.gumps.append(self._craft_gump())
        return True

    def _craft_gump(self) -> GumpView:
        """The menu, with `_craft_made` in the layout so a re-show is observable."""
        return GumpView(
            serial=self.player.serial, gump_id=CRAFT_GUMP_ID,
            layout=f"craftgump made={self._craft_made}",
            elements=[
                {"type": "button", "reply_id": CRAFT_CATEGORY_BTN},
                {"type": "button", "reply_id": CRAFT_DAGGER_BTN},
                {"type": "button", "reply_id": CRAFT_MAKE_LAST_BTN},
            ])

    def _answer_craft(self, gump: GumpView, action: GumpResponse) -> bool:
        """Three buttons and a starved case, and the starved case changes NOTHING.

        That is the point of it. `gump_reply` reads the gump list to decide what a
        button did (§2.2), so a craft that could not run has to leave the window
        exactly as it was — the journal line is what carries the reason, the same way
        every silent ServUO refusal in this world does.
        """
        if action.button == CRAFT_CLOSE_BUTTON:
            self.gumps.remove(gump)
            return True
        if action.button == CRAFT_CATEGORY_BTN:
            # A page change. Same window, different contents: `elements` grows by one.
            gump.layout = f"{gump.layout} page=bladed"
            gump.elements = list(gump.elements) + [{"type": "text", "text": "bladed"}]
            return True
        if action.button not in (CRAFT_DAGGER_BTN, CRAFT_MAKE_LAST_BTN):
            return True     # an id this menu does not have: swallowed, nothing changes
        ingots = self._pack_amount(INGOT_GRAPHIC)
        if ingots < DAGGER_INGOT_COST:
            self._say_cliloc(NOT_ENOUGH_METAL_CLILOC)
            return True
        self._take_from_pack(INGOT_GRAPHIC, DAGGER_INGOT_COST)
        self._add_to_pack(DAGGER_GRAPHIC, 1, stacking=False)
        self._craft_made += 1
        self.gumps.remove(gump)
        self.gumps.append(self._craft_gump())
        return True

    # --- pack arithmetic the three of them share -------------------------------

    def _pack_amount(self, graphic: int) -> int:
        pack = self._pack_serial()
        return sum(i.amount for i in self.items.values()
                   if i.graphic == graphic and i.container == pack)

    def _add_to_pack(self, graphic: int, amount: int, *, stacking: bool = True) -> ItemView:
        """Merge into an existing stack of the same art, or make a new item.

        `Item.WillStack` wants an exact `ItemID` match, which is why ore that rolled a
        different pile art does not merge live; this world rolls one art, so the rule
        it models is the merge and not the roll (§0.3's "minimum").
        """
        pack = self._pack_serial()
        if stacking:
            for item in self.items.values():
                if item.graphic == graphic and item.container == pack:
                    item.amount += amount
                    return item
        serial = self._next_serial()
        item = ItemView(serial=serial, graphic=graphic, amount=amount,
                        pos=Position(), container=pack, layer=0, distance=0)
        self.items[serial] = item
        return item

    def _take_from_pack(self, graphic: int, amount: int) -> int:
        pack = self._pack_serial()
        left = amount
        for item in list(self.items.values()):
            if left <= 0:
                break
            if item.graphic != graphic or item.container != pack:
                continue
            taken = min(left, item.amount)
            item.amount -= taken
            left -= taken
            if item.amount <= 0:
                self.items.pop(item.serial, None)
        return amount - left

    # --- bandages --------------------------------------------------------------

    def _use(self, action: Use) -> bool:
        item = self.items.get(action.serial)
        if item is None:
            return False
        if item.graphic == CORPSE_GRAPHIC:
            # `Corpse.Open`: in range 2, or nothing happens and nothing is said.
            if chebyshev(self.player.pos, item.pos) <= CORPSE_REACH:
                self._opened.add(item.serial)
            return True
        if item.graphic == PICKAXE_GRAPHIC:
            return self._open_cursor("harvest", item)
        if item.graphic == ORE_GRAPHIC:
            return self._open_cursor("smelt", item)
        if item.graphic == TONGS_GRAPHIC:
            return self._open_craft_gump()
        if item.graphic != BANDAGE_GRAPHIC:
            return False
        if self.player.dead or self.pending_target is not None:
            return True
        self._bandage_serial = item.serial
        # `target_type == 0` (object) and `cursor_flag == 2` (beneficial) — the pair
        # `skills/survival.py:158-231` validates before answering, so that a cursor
        # opened by something else is never answered with our own serial.
        self.pending_target = TargetCursor(target_type=0, cursor_id=self.tick,
                                           cursor_flag=2)
        return True

    def _answer_cursor(self, serial: int) -> bool:
        if self.pending_target is None:
            return True
        if self._smelt_serial is not None:
            self.pending_target = None
            return self._smelt(serial)
        if self._harvest_serial is not None:
            # A dig cursor answered with an OBJECT. ServUO's harvest target takes a
            # tile; pointing it at a person consumes the cursor and says nothing,
            # which is the same silence an unhandled target has live.
            self.pending_target = None
            self._harvest_serial = None
            return True
        self.pending_target = None
        bandage_serial, self._bandage_serial = self._bandage_serial, None
        bandage = self.items.get(bandage_serial) if bandage_serial else None
        if bandage is None or serial != self.player.serial:
            # Only self-healing is modelled; anything else consumes the cursor and
            # does nothing, which is what an unhandled target does live too.
            return True
        if self.player.hits >= self.player.hits_max and not self.player.poisoned:
            self._say_cliloc(500955)   # refused — and the bandage is NOT consumed
            return True
        self._consume_one(bandage)
        self._bandage_lands_at = self.tick + BANDAGE_TICKS
        self._slips = 0
        return True

    def _land_bandage(self) -> None:
        if self._bandage_lands_at is None or self.tick < self._bandage_lands_at:
            return
        self._bandage_lands_at = None
        if self.player.dead:
            return
        low, high = self._heal_range()
        healed = self.rng.uniform(low, high) - self._slips * BANDAGE_SLIP_PENALTY
        if healed < 1:
            healed, line = 1.0, 500968
        else:
            line = 500969
        self.player.hits = min(self.player.hits_max, self.player.hits + int(healed))
        self._say_cliloc(line)
        if self.player.poisoned:
            # `Bandage.cs`'s cure roll, approximated: better Healing and fewer slips
            # cure more often. The real roll also weighs poison level, which this
            # world has no notion of.
            chance = (self._skill(SKILL_HEALING) + 10) / 100 - self._slips * 0.02
            if self.rng.random() < chance:
                self.player.poisoned = False
            else:
                self._say_cliloc(1010060)
        self._slips = 0

    def _heal_range(self) -> tuple[float, float]:
        """`Bandage.cs:516-522`'s NON-AOS branch. 100/100 gives ServUO's 43..80."""
        anatomy, healing = self._skill(SKILL_ANATOMY), self._skill(SKILL_HEALING)
        return (anatomy / 5.0 + healing / 5.0 + 3.0,
                anatomy / 5.0 + healing / 2.0 + 10.0)

    def _skill(self, skill_id: int, default: float = 100.0) -> float:
        return next((s.value for s in self.skills if s.id == skill_id), default)

    def _consume_one(self, item: ItemView) -> None:
        item.amount -= 1
        if item.amount <= 0:
            self.items.pop(item.serial, None)

    def _say_cliloc(self, cliloc: int) -> None:
        """A localized line addressed to us — `cliloc` AND `display`, both filled.

        Both, because the reflexes match on the id (a shard with a different English
        table still says 500969) while the report shows the words. A mock that filled
        only one would let one of those two paths pass untested.
        """
        self._journal.append(JournalEntry(
            serial=self.player.serial, name=self.player.name, text="", msg_type=0,
            hue=0, cliloc=cliloc, display=CLILOC_LINES.get(cliloc, "")))

    # --- what an observation shows ---------------------------------------------

    def _contents_visible(self, item: ItemView) -> bool:
        """False while the item sits inside a corpse nobody has opened.

        ServUO sends a container's contents (0x3C) on open, not on sight, so a corpse
        lying in `items` says nothing about what is in it. Modelling that is what
        makes `loot`'s `Use` → settle → re-`Use` ladder (§4) mean anything offline:
        without it the corpse's gold is visible from the moment of death and the
        opening half of the tool is never exercised.
        """
        container = item.container
        seen: set[int] = set()
        while container is not None and container not in seen:
            seen.add(container)
            parent = self.items.get(container)
            if parent is None:
                return True
            if parent.graphic == CORPSE_GRAPHIC and parent.serial not in self._opened:
                return False
            container = parent.container
        return True

    def _buffs(self) -> list:
        """The icon bar. Only poison, because only poison is modelled."""
        if not self.player.poisoned:
            return []
        return [BuffView(icon=POISON_BUFF_ICON, name=POISON_BUFF_NAME, dur=0)]

    # --- lift, with the container's own range ----------------------------------

    def _pick_up(self, action: PickUp) -> None:
        """`RoutedMockBody._pick_up` plus the rule for items inside a ground container.

        Upstream range-checks a loose ground item and lets anything with a container
        through, which offline made a corpse lootable from across the pocket. ServUO
        checks the container's own world location, and refuses silently — no journal
        line, no packet — so the tool has to report the distance itself (§D17).
        """
        item = self.items.get(action.serial)
        if item is not None and item.container is not None and self.held is None:
            holder = self.items.get(item.container)
            if holder is not None and holder.container is None:
                if chebyshev(self.player.pos, holder.pos) > LIFT_RADIUS:
                    return
                if holder.graphic == CORPSE_GRAPHIC and holder.serial not in self._opened:
                    return
        super()._pick_up(action)

    # --- the vendor's partial window -------------------------------------------

    def _vendor_act(self, action: Action) -> bool:
        if isinstance(action, PopupSelect):
            vendor = self.vendors.get(action.serial)
            if isinstance(vendor, StockedVendor):
                self.popup = None
                chosen = next((e.cliloc for e in self._popup_entries(vendor)
                               if e.index == action.index), BUY_CLILOC)
                if chosen == SELL_CLILOC:
                    self.shop_sell = self._sell_window(vendor)
                else:
                    self.shop_buy = self._roll_window(vendor)
                return True
        return super()._vendor_act(action)

    def _roll_window(self, vendor: StockedVendor) -> ShopBuy:
        """A fresh random subset of the stock — a DIFFERENT one each opening.

        `market.py:193`'s live defect, and the only offline coverage `vendor_buy`'s
        four re-rolls will ever get. Drawn from the one seeded RNG, so a replay of the
        same tape sees the same windows in the same order.
        """
        vendor.opens += 1
        size = min(vendor.window_size, len(vendor.stock))
        return ShopBuy(vendor=vendor.serial, container=vendor.container,
                       entries=self.rng.sample(list(vendor.stock), size))

    def _settle_purchase(self, action) -> None:
        """Pay in full or buy nothing, then merge what arrived into the pack's stacks.

        `BaseVendor.OnBuyItems` totals the order and refuses the whole thing when the
        gold is short; anima2's mock instead deducted whatever was there and handed
        the goods over regardless, so "not enough gold" was a state no offline test
        could reach. Stack merging matters for the opposite reason: buying a hundred
        bandages twice leaves ONE pile on the shard, and a tool that proved its
        purchase by "a new serial appeared" would be right offline and wrong live.
        """
        if self.shop_buy is None:
            return
        pack = self._pack_serial()
        if pack is None:
            return
        offers = {e.serial: e for e in self.shop_buy.entries}
        owed = sum(offers[s].price * n for s, n in action.items
                   if s in offers and n > 0)
        purse = sum(i.amount for i in self.items.values()
                    if i.graphic == GOLD_GRAPHIC and i.container == pack)
        if owed > purse:
            return
        before = set(self.items)
        super()._settle_purchase(action)
        for serial in set(self.items) - before:
            arrived = self.items.get(serial)
            if arrived is not None:
                self._merge_stacks(arrived)


# --- the warrior pocket, as a world ---------------------------------------------
#
# `scenarios/mock_bank.py` is where scenario M's world lives, and the same discipline
# says a combat world belongs beside it rather than inside a conftest (§D7: two copies
# of a world is how anima2 ended up scoring its mock and its shard by different
# rules). Phase 1's task split does not own that file yet, so the builder lives here,
# next to the body it builds, and `tests/conftest.py` re-exports it. When P1-F writes
# `staging/warrior.py` this is the function its offline twin should move next to.

#: The hunting pocket `run_warrior_village` stages in (`profession.py:144`).
WARRIOR_STAND = (2587, 408)
#: `village.py:3269-3288`'s `_VENDOR_GAP` — how far out the four shops stand — and
#: `_PREY_GAP`, the diagonal offset a pinned creature is placed at.
VENDOR_GAP = 12
PREY_GAP = 2

WARRIOR_SERIAL = 0x1
WARRIOR_PACK_SERIAL = 0x0401
WARRIOR_GOLD_SERIAL = 0x0800
WARRIOR_BANDAGE_SERIAL = 0x0801
WARRIOR_SWORD_SERIAL = 0x0802
#: Six plate pieces, one per layer, allocated from here in `PLATE_ARMOR_LAYERS` order.
WARRIOR_ARMOUR_SERIAL_BASE = 0x0810
WARRIOR_BANKER_SERIAL = 0x2001
WARRIOR_HEALER_SERIAL = 0x2002
WARRIOR_VENDOR_SERIAL = 0x2003
WARRIOR_BANK_BOX_SERIAL = 0x0A01
#: The three §0.3 adds: a pickaxe and a smith's tongs in the pack, and a forge on the
#: ground. Allocated clear of the gear range so a fixture that stages all of them
#: still reads as one list of numbers.
WARRIOR_PICKAXE_SERIAL = 0x0820
WARRIOR_TONGS_SERIAL = 0x0821
WARRIOR_FORGE_SERIAL = 0x0822
#: Prey serials, in the order `make_combat_world(ettins=n)` places them.
ETTIN_SERIALS = (0x3001, 0x3002, 0x3003, 0x3004)
#: Stock serials for the vendor's shelves.
STOCK_SERIAL_BASE = 0x7100

BACKPACK_GRAPHIC = 0x0E75
#: Str 200 / Dex 125 / Hits 150 — `village.py:3492-3502`'s `[Set` order, and the
#: reason it is an order: non-AOS `HitsMax` is a getter over `RawStr`.
WARRIOR_HITS = 150
WARRIOR_STR, WARRIOR_DEX = 200, 125
#: `enforce_gold_provenance` deletes the account's arrival coins and `[AddToPack Gold
#: 50` is the seed that replaces them (`village.py`, §8.1 step 7).
WARRIOR_SEED_GOLD = 50
WARRIOR_BANDAGES = 100

#: The four diagonals a creature may be pinned on, in the order they are used.
DIAGONALS = ((PREY_GAP, PREY_GAP), (-PREY_GAP, PREY_GAP),
             (PREY_GAP, -PREY_GAP), (-PREY_GAP, -PREY_GAP))


def warrior_skills(**overrides: float) -> list:
    """The staged warrior's skills: Swordsmanship/Tactics/Anatomy/Healing at GM.

    Only the two the body actually reads carry real ids — `SKILL_ANATOMY` and
    `SKILL_HEALING` (`skills/survival.py:20-21`), which is what the bandage maths
    needs. Nothing in this project resolves a Swordsmanship id, so listing one with a
    guessed number would be a lie a later reader would build on.
    """
    values = {SKILL_ANATOMY: 100.0, SKILL_HEALING: 100.0}
    values.update({int(k): float(v) for k, v in overrides.items()})
    return [SkillView(id=i, value=v, base=v, cap=100.0, lock=0)
            for i, v in sorted(values.items())]


def default_stock(size: int = 45) -> list:
    """A vendor's shelves — big enough that a 15-entry window is a real subset.

    Bandages first, because that is the purchase a warrior day actually needs, and
    then filler priced and graphic'd distinctly so a test can say WHICH entries a
    window showed. Fifteen of forty-five is `market.py:193`'s own live ratio.
    """
    stock = [ShopBuyEntry(price=8, name="bandage", serial=STOCK_SERIAL_BASE,
                          graphic=BANDAGE_GRAPHIC, amount=100)]
    stock += [ShopBuyEntry(price=10 + i, name=f"item {i}", serial=STOCK_SERIAL_BASE + i,
                           graphic=0x1B00 + i, amount=1)
              for i in range(1, max(1, size))]
    return stock


def make_combat_world(
    *,
    ettins: int = 1,
    ettin_hits: int = 90,
    pinned: bool = True,
    ettin_damage: tuple[int, int] = (ETTIN_DAMAGE_LO, ETTIN_DAMAGE_HI),
    hits: int = WARRIOR_HITS,
    bandages: int = WARRIOR_BANDAGES,
    gold: int = WARRIOR_SEED_GOLD,
    armed: bool = True,
    armoured: bool = True,
    healer: bool = True,
    banker: bool = True,
    vendor: bool = True,
    stock: list | None = None,
    stand: tuple[int, int] = WARRIOR_STAND,
    prey_gap: int = PREY_GAP,
    seed: int = 20260825,
    # --- what B5's twelve small worlds vary (PHASE2-IMPL §7.3) --------------------
    #: Gear goes into the backpack instead of onto its layers — a body that has been
    #: resurrected and handed its things back, which is B5-E's whole state.
    stow_gear: bool = False,
    #: The ground: walls, heights, land flags. Passed straight through, copied so a
    #: fixture cannot hand two worlds the same mutable set by accident.
    blocked: set[tuple[int, int]] | None = None,
    tile_z: dict[tuple[int, int], int] | None = None,
    land_flags: dict[tuple[int, int], int] | None = None,
    #: The walkable rectangle. `None` keeps `MockBody`'s map-wide default, which is
    #: what every day-length fixture wants. A B5 probe passes a tight one instead, for
    #: a reason that is about cost and not about the world: a `walk_to` whose goal has
    #: no path makes `_bfs` visit `ROUTE_MAX_NODES` before giving up, and three of the
    #: twelve fixtures are exactly that walk, three times a turn.
    bounds: tuple[int, int, int, int] | None = None,
    #: §7.3 B5-G's knob. See `CombatMockBody.cursor_blocks_actions` for why it is one.
    cursor_blocks_actions: bool = False,
    #: Absolute tiles for the three shops, for a fixture that needs one somewhere the
    #: `VENDOR_GAP` cross does not put it (B5-C's cliff, B5-J's moved banker).
    banker_at: tuple[int, int] | None = None,
    vendor_at: tuple[int, int] | None = None,
    healer_at: tuple[int, int] | None = None,
    #: Absolute tiles for the prey, replacing the `DIAGONALS` walk. As many entries as
    #: there are creatures; shorter falls back to the diagonals.
    prey_at: tuple[tuple[int, int], ...] | None = None,
    #: `MockCreature.creep_every` for every creature staged here (§7.3, B5-L).
    creep_every: int | None = None,
    # --- what B2-solo's chain needs (PHASE3-IMPL §0.3) ---------------------------
    #: A pickaxe and a smith's tongs in the pack, and a forge on the ground at
    #: `forge_at`. All three default off, so every fixture that came before this
    #: paragraph builds exactly the world it built.
    pickaxe: bool = False,
    tongs: bool = False,
    forge_at: tuple[int, int] | None = None,
    #: Tiles a dig finds ore under. `None` means none, which is what the ground of a
    #: warrior pocket is; `"around"` is the eight neighbours of the stand.
    ore_tiles: Any = None,
) -> CombatMockBody:
    """The staged warrior pocket, offline: a fighter, its prey, and the four shops.

    The layout is `village.py:3536-3568`'s, so that what a test walks here is what a
    day walks live: the shops sit `VENDOR_GAP` out along the four axes — IronWorker
    +x, Healer −x, Banker +y — and the prey is pinned on a `PREY_GAP` DIAGONAL, never
    on one of the stand's eight neighbours, because a creature that cannot walk is a
    permanent wall (§8.2). `prey_gap` widens that diagonal — an unpinned creature
    staged further out has to WALK in, which is how the approach half of a fight (and
    of `attack`) gets tested at all.

    Every default is the staged baseline `staging/warrior.py` will assert: armed,
    armoured, a hundred bandages, fifty seeded coins, nothing banked. A test that
    wants a warrior in trouble asks for it by argument rather than by reaching into
    the world afterwards.
    """
    sx, sy = stand
    body = CombatMockBody(
        player=PlayerView(
            serial=WARRIOR_SERIAL, name="Anima", pos=Position(sx, sy, 0),
            hits=hits, hits_max=WARRIOR_HITS, stam=WARRIOR_DEX, stam_max=WARRIOR_DEX,
            strength=WARRIOR_STR, dexterity=WARRIOR_DEX, body=0x190),
        rng=random.Random(seed),
        skills=warrior_skills(),
        blocked=set(blocked or ()),
        **({} if bounds is None else {"bounds": bounds}),
        tile_z=dict(tile_z or {}),
        land_flags=dict(land_flags or {}),
        cursor_blocks_actions=cursor_blocks_actions,
    )
    body.player.pos = Position(sx, sy, body.z_at((sx, sy)))
    if ore_tiles == "around":
        body.ore_tiles = {(sx + dx, sy + dy)
                          for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)}
    elif ore_tiles:
        body.ore_tiles = {(int(x), int(y)) for x, y in ore_tiles}
    body.items[WARRIOR_PACK_SERIAL] = ItemView(
        serial=WARRIOR_PACK_SERIAL, graphic=BACKPACK_GRAPHIC, amount=1, pos=Position(),
        container=WARRIOR_SERIAL, layer=BACKPACK_LAYER, distance=0)
    if gold:
        body.items[WARRIOR_GOLD_SERIAL] = ItemView(
            serial=WARRIOR_GOLD_SERIAL, graphic=GOLD_GRAPHIC, amount=gold,
            pos=Position(), container=WARRIOR_PACK_SERIAL, layer=0, distance=0)
    if bandages:
        body.items[WARRIOR_BANDAGE_SERIAL] = ItemView(
            serial=WARRIOR_BANDAGE_SERIAL, graphic=BANDAGE_GRAPHIC, amount=bandages,
            pos=Position(), container=WARRIOR_PACK_SERIAL, layer=0, distance=0)
    # Where a piece of gear lives is the difference between a warrior and a ghost that
    # has just been handed its things back (§7.3, B5-E): the same six plates and the
    # same katana, in the pack instead of on the layers.
    worn = WARRIOR_PACK_SERIAL if stow_gear else WARRIOR_SERIAL
    if armed:
        body.items[WARRIOR_SWORD_SERIAL] = ItemView(
            serial=WARRIOR_SWORD_SERIAL, graphic=KATANA_GRAPHIC, amount=1,
            pos=Position(), container=worn,
            layer=0 if stow_gear else WEAPON_LAYER, distance=0)
    if armoured:
        for i, (graphic, layer) in enumerate(sorted(PLATE_ARMOR_LAYERS.items())):
            serial = WARRIOR_ARMOUR_SERIAL_BASE + i
            body.items[serial] = ItemView(
                serial=serial, graphic=graphic, amount=1, pos=Position(),
                container=worn, layer=0 if stow_gear else layer, distance=0)
    if pickaxe:
        body.items[WARRIOR_PICKAXE_SERIAL] = ItemView(
            serial=WARRIOR_PICKAXE_SERIAL, graphic=PICKAXE_GRAPHIC, amount=1,
            pos=Position(), container=WARRIOR_PACK_SERIAL, layer=0, distance=0)
    if tongs:
        body.items[WARRIOR_TONGS_SERIAL] = ItemView(
            serial=WARRIOR_TONGS_SERIAL, graphic=TONGS_GRAPHIC, amount=1,
            pos=Position(), container=WARRIOR_PACK_SERIAL, layer=0, distance=0)
    if forge_at is not None:
        fx, fy = forge_at
        body.items[WARRIOR_FORGE_SERIAL] = ItemView(
            serial=WARRIOR_FORGE_SERIAL, graphic=FORGE_GRAPHIC, amount=1,
            pos=Position(fx, fy, body.z_at((fx, fy))), container=None, layer=0,
            distance=0)
    if banker:
        bx, by = banker_at or (sx, sy + VENDOR_GAP)
        body.bankers[WARRIOR_BANKER_SERIAL] = MockBanker(
            serial=WARRIOR_BANKER_SERIAL, box_serial=WARRIOR_BANK_BOX_SERIAL)
        body.mobiles[WARRIOR_BANKER_SERIAL] = MobileView(
            serial=WARRIOR_BANKER_SERIAL, name="Bertram the banker",
            pos=Position(bx, by, body.z_at((bx, by))), body=0x190, notoriety=7,
            hits=100, hits_max=100, distance=0)
    if healer:
        hx, hy = healer_at or (sx - VENDOR_GAP, sy)
        body.add_healer(MockHealer(serial=WARRIOR_HEALER_SERIAL,
                                   pos=Position(hx, hy, body.z_at((hx, hy)))))
    if vendor:
        vx, vy = vendor_at or (sx + VENDOR_GAP, sy)
        body.vendors[WARRIOR_VENDOR_SERIAL] = StockedVendor(
            serial=WARRIOR_VENDOR_SERIAL, stock=list(default_stock() if stock is None else stock))
        body.mobiles[WARRIOR_VENDOR_SERIAL] = MobileView(
            serial=WARRIOR_VENDOR_SERIAL, name="Gareth the ironworker",
            pos=Position(vx, vy, body.z_at((vx, vy))), body=0x190, notoriety=1,
            hits=100, hits_max=100, distance=0)
    for i in range(ettins):
        if prey_at is not None and i < len(prey_at):
            px, py = prey_at[i]
        else:
            dx, dy = DIAGONALS[i % len(DIAGONALS)]
            scale = prey_gap // PREY_GAP if prey_gap >= PREY_GAP else 1
            px, py = sx + dx * scale, sy + dy * scale
        body.add_creature(MockCreature(
            serial=ETTIN_SERIALS[i % len(ETTIN_SERIALS)],
            pos=Position(px, py, body.z_at((px, py))), hits=ettin_hits,
            hits_max=ettin_hits, pinned=pinned, damage_lo=ettin_damage[0],
            damage_hi=ettin_damage[1], creep_every=creep_every))
    return body

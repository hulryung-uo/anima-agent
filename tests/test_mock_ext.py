"""`RoutedMockBody` must fail the same ways the shard fails.

Every test here is a *silent* server behaviour: a route that stops, a box that closed
when you walked, a menu entry that was out of range when you asked, a drop that
bounced. None of them produce an error on the wire, which is why a mock that got them
wrong would be worse than no mock — the tools would be validated against a world that
forgives what ServUO does not.

The numbers (18 tiles, 12, 8, 2) come from POC-IMPL §D16/§D17 and are asserted here
rather than in the tool layer, because they are properties of the world.
"""

from __future__ import annotations

import pytest

from anima_agent.anima2.constants import (
    BANK_CLILOC,
    BANKBOX_LAYER,
    BUY_CLILOC,
    GOLD_GRAPHIC,
    PAPERDOLL_CLILOC,
    SELL_CLILOC,
)
from anima_agent.anima2.contract import (
    Drop,
    ItemView,
    PickUp,
    PopupRequest,
    PopupSelect,
    Position,
    Say,
    Walk,
    WalkTo,
)
from anima_agent.anima2.geometry import chebyshev
from anima_agent.anima2.mock_ext import ROUTE_GOAL_SLOP, TERRAIN_RADIUS, RoutedMockBody
from conftest import BANKER_SERIAL, BOX_SERIAL, GOLD_SERIAL, PACK_SERIAL, PLAYER_SERIAL

BANK_OPEN_PREFIX = "Bank container has"


def _run_route(body: RoutedMockBody, limit: int = 60) -> int:
    """Observe until the route empties, returning how many observations it took."""
    for step in range(1, limit + 1):
        body.observe()
        if not body._route:
            return step
    raise AssertionError(f"route did not finish in {limit} observations")


def _open_box(body: RoutedMockBody) -> None:
    """Get the bank box open the short way, for tests about something else."""
    body.act(PopupRequest(serial=BANKER_SERIAL))
    body.act(PopupSelect(serial=BANKER_SERIAL, index=1))
    assert body.bankers[BANKER_SERIAL].opened


def _journal_texts(body: RoutedMockBody) -> list[str]:
    return [e.text for e in body.observe().new_journal]


# --- routes --------------------------------------------------------------------


def test_walk_to_routes_around_the_wall_and_stops_at_slop_two(bank_world):
    """The detour has to be found, not hinted at — and it has to STOP short.

    Arrival is chebyshev <= 2, matching `anima-core`'s `ROUTE_GOAL_SLOP`, because the
    destination tile has a banker standing on it. A body that demanded the exact tile
    would report every walk to a mobile as a failure (§D13).
    """
    body = bank_world()
    body.act(WalkTo(x=118, y=104))
    steps = _run_route(body)

    banker = Position(118, 104)
    assert chebyshev(body.player.pos, banker) <= ROUTE_GOAL_SLOP
    assert steps == 16, "the north detour is 16 steps; the south one is 18"
    # It went AROUND, not through: no tile of the wall was ever occupied, and the
    # crossing happened north of the wall's tip.
    assert (body.player.pos.x, body.player.pos.y) not in body.blocked


def test_a_route_never_crosses_the_wall(bank_world):
    body = bank_world()
    body.act(WalkTo(x=118, y=104))
    seen = []
    while body._route:
        body.observe()
        seen.append((body.player.pos.x, body.player.pos.y))
    assert not (set(seen) & body.blocked)
    # The tip it rounded is the north one (y < 98), which is what makes 16 < 18.
    assert min(y for _, y in seen) < 98


def test_no_path_means_no_movement_at_all(bank_world):
    """A walled-in destination is indistinguishable on the wire from an arrival —
    `WalkTo` has no reply. The body must simply not move, so the tool layer has to
    detect the stall itself rather than being told."""
    # A ring at chebyshev 3, so nothing reachable is even within the slop — a wall
    # one tile out would leave the goal "arrived at" from outside it.
    walls = {(x, y) for x in range(107, 114) for y in range(97, 104)
             if max(abs(x - 110), abs(y - 100)) == 3}
    body = bank_world(wall=walls)
    start = (body.player.pos.x, body.player.pos.y)
    body.act(WalkTo(x=110, y=100))
    for _ in range(10):
        body.observe()
    assert (body.player.pos.x, body.player.pos.y) == start
    assert body._route == []


def test_walk_cancels_an_in_flight_route(bank_world):
    body = bank_world()
    body.act(WalkTo(x=118, y=104))
    body.observe()
    assert body._route
    body.act(Walk(dir=4))
    assert body._route == []
    here = (body.player.pos.x, body.player.pos.y)
    body.observe()
    assert (body.player.pos.x, body.player.pos.y) == here


def test_a_new_walk_to_replaces_the_old_route(bank_world):
    body = bank_world()
    body.act(WalkTo(x=118, y=104))
    body.observe()
    body.act(WalkTo(x=100, y=110))
    _run_route(body)
    assert chebyshev(body.player.pos, Position(100, 110)) <= ROUTE_GOAL_SLOP


def test_a_mobile_is_a_wall_to_walk(bank_world):
    """`Mobile.CheckShove` lets a rested mobile push past on the shard; the mock takes
    the pessimistic reading (§D13). The cost of being wrong this way is a longer
    route — the other way is a brain that learns to walk through people."""
    body = bank_world(banker_at=(101, 100), wall=None)
    body.act(Walk(dir=2))  # east, straight into the banker
    assert (body.player.pos.x, body.player.pos.y) == (100, 100)
    assert body.player.direction == 2, "a blocked step still turns you"


# --- the bank box ---------------------------------------------------------------


def test_every_walk_closes_an_open_box_but_leaves_its_items(bank_world):
    """ServUO closes the box in `Mobile.Move`; `SendDeleteOnClose` is false, so the
    contents stay visible. Both halves matter: an order that worked in the mock could
    otherwise bounce silently on the shard (§D4)."""
    body = bank_world(banker_at=(110, 100), wall=None)
    _open_box(body)
    body.items[0x0B01] = ItemView(serial=0x0B01, graphic=GOLD_GRAPHIC, amount=5,
                                  pos=Position(), container=BOX_SERIAL, layer=0, distance=0)

    body.act(Walk(dir=4))  # south, into open ground
    assert body.bankers[BANKER_SERIAL].opened is False
    assert BOX_SERIAL in body.items, "the box item stays visible"
    assert 0x0B01 in body.items, "and so does what is inside it"


def test_a_blocked_walk_closes_the_box_too(bank_world):
    """The surprising half: `Mobile.Move` closes the box before the step is accepted
    or refused, so bumping a wall costs you the box exactly like walking does."""
    body = bank_world(banker_at=(110, 100), wall={(100, 99)})
    _open_box(body)
    body.act(Walk(dir=0))  # north, into the wall — no movement
    assert (body.player.pos.x, body.player.pos.y) == (100, 100)
    assert body.bankers[BANKER_SERIAL].opened is False


def test_route_steps_close_the_box_as_well(bank_world):
    body = bank_world(banker_at=(110, 100), wall=None)
    _open_box(body)
    body.act(WalkTo(x=104, y=100))
    body.observe()
    assert body.bankers[BANKER_SERIAL].opened is False


# --- the banker's context menu ---------------------------------------------------


def test_the_menu_has_four_entries_in_servuo_order(bank_world):
    body = bank_world()
    body.act(PopupRequest(serial=BANKER_SERIAL))
    entries = body.popup.entries
    assert [e.cliloc for e in entries] == [
        PAPERDOLL_CLILOC, BANK_CLILOC, BUY_CLILOC, SELL_CLILOC]
    assert [e.index for e in entries] == [0, 1, 2, 3]


def test_entry_flags_are_fixed_at_request_distance(bank_world):
    """ServUO computes `Disabled` while serialising the packet, so the flags describe
    where we stood when we ASKED. At the fixture's 18 tiles only Paperdoll (r18) is
    live; Bankbox (r12) and Buy/Sell (r8) all arrive flagged."""
    body = bank_world()
    assert chebyshev(body.player.pos, body.mobiles[BANKER_SERIAL].pos) == 18
    body.act(PopupRequest(serial=BANKER_SERIAL))
    assert [e.flags for e in body.popup.entries] == [0, 1, 1, 1]

    close = bank_world(banker_at=(106, 100), wall=None)
    close.act(PopupRequest(serial=BANKER_SERIAL))
    assert [e.flags for e in close.popup.entries] == [0, 0, 0, 0]


def test_no_menu_arrives_from_beyond_update_range(bank_world):
    body = bank_world(banker_at=(140, 100), wall=None)
    body.act(PopupRequest(serial=BANKER_SERIAL))
    assert body.popup is None, "past 18 tiles the server sends nothing at all"


def test_selecting_a_flagged_entry_does_nothing_and_says_nothing(bank_world):
    body = bank_world()
    body.act(PopupRequest(serial=BANKER_SERIAL))
    body.act(PopupSelect(serial=BANKER_SERIAL, index=1))
    assert body.bankers[BANKER_SERIAL].opened is False
    assert BOX_SERIAL not in body.items
    assert not [t for t in _journal_texts(body) if t.startswith(BANK_OPEN_PREFIX)]


def test_a_selection_is_consumed_even_when_it_achieves_nothing(bank_world):
    """`lib.rs:843`: the client forgets the menu the moment it answers. So the second
    `PopupSelect` has no menu to act on, whatever the first one did — which is why the
    tool layer must re-request rather than retry."""
    body = bank_world(banker_at=(110, 100), wall=None)
    body.act(PopupRequest(serial=BANKER_SERIAL))
    body.act(PopupSelect(serial=BANKER_SERIAL, index=0))  # paperdoll: no effect
    assert body.popup is None
    body.act(PopupSelect(serial=BANKER_SERIAL, index=1))  # no menu is open now
    assert body.bankers[BANKER_SERIAL].opened is False


def test_walking_out_of_range_after_asking_invalidates_the_click(bank_world):
    """The stale-popup case: the entry arrived enabled from 12 tiles, and by the time
    we click we are at 13. ServUO re-checks range at selection and drops it."""
    body = bank_world(banker_at=(112, 100), wall=None)
    body.act(PopupRequest(serial=BANKER_SERIAL))
    assert body.popup.entries[1].flags == 0
    body.act(Walk(dir=6))  # west: now 13 tiles away
    body.act(PopupSelect(serial=BANKER_SERIAL, index=1))
    assert body.bankers[BANKER_SERIAL].opened is False


def test_selecting_bankbox_in_range_opens_the_box_and_journals_it(bank_world):
    body = bank_world(banker_at=(110, 100), wall=None)
    body.act(PopupRequest(serial=BANKER_SERIAL))
    body.act(PopupSelect(serial=BANKER_SERIAL, index=1))

    box = body.items[BOX_SERIAL]
    assert box.container == PLAYER_SERIAL and box.layer == BANKBOX_LAYER
    assert [t for t in _journal_texts(body) if t.startswith(BANK_OPEN_PREFIX)]


def test_the_bank_line_is_spoken_by_the_player(bank_world):
    """ServUO addresses it to the box's OWNER, so it arrives under our own serial. A
    report that filtered out its own serial would filter out the one line that proves
    the box is open rather than merely visible (§D4)."""
    body = bank_world(banker_at=(110, 100), wall=None)
    _open_box(body)
    entry = next(e for e in body.observe().new_journal
                 if e.text.startswith(BANK_OPEN_PREFIX))
    assert entry.serial == PLAYER_SERIAL
    assert entry.name == "Anima"
    assert entry.text == "Bank container has 0 items, 0 stones"


def test_the_item_count_in_the_line_tracks_the_box(bank_world):
    body = bank_world(banker_at=(110, 100), wall=None)
    _open_box(body)
    body.observe()
    body.items[0x0B01] = ItemView(serial=0x0B01, graphic=GOLD_GRAPHIC, amount=5,
                                  pos=Position(), container=BOX_SERIAL, layer=0, distance=0)
    body.act(Walk(dir=4))
    _open_box(body)
    assert "Bank container has 1 items, 0 stones" in _journal_texts(body)


# --- say "bank" ------------------------------------------------------------------


def test_saying_bank_within_twelve_tiles_opens_the_box(bank_world):
    """The second route to a box, and one a model will find. Modelling only the popup
    would make `say` look broken offline and work live — the worst direction for a
    difference to run."""
    body = bank_world(banker_at=(110, 100), wall=None)
    body.act(Say(text="bank"))
    assert body.bankers[BANKER_SERIAL].opened is True
    assert [t for t in _journal_texts(body) if t.startswith(BANK_OPEN_PREFIX)]


def test_saying_bank_out_of_earshot_gets_no_reply(bank_world):
    body = bank_world()  # 18 tiles away
    body.act(Say(text="bank"))
    assert body.bankers[BANKER_SERIAL].opened is False
    assert BOX_SERIAL not in body.items
    # The speech itself is still journalled — that is us talking, not the banker.
    assert "bank" in _journal_texts(body)


# --- lift and drop ---------------------------------------------------------------


def test_a_ground_item_beyond_two_tiles_cannot_be_lifted(bank_world):
    body = bank_world(wall=None)
    body.items[0x0C01] = ItemView(serial=0x0C01, graphic=GOLD_GRAPHIC, amount=7,
                                  pos=Position(103, 100, 0), container=None, layer=0,
                                  distance=0)
    body.act(PickUp(serial=0x0C01, amount=7))
    assert body.held is None, "3 tiles is out of ServUO's lift range"
    body.items[0x0C01].pos = Position(102, 100, 0)
    body.act(PickUp(serial=0x0C01, amount=7))
    assert body.held is not None and body.held.serial == 0x0C01


def test_an_item_in_a_container_ignores_the_lift_radius(bank_world):
    """Distance for a contained item is gump-relative nonsense (§D18); the server does
    not range-check it either, so neither does this."""
    body = bank_world()
    body.act(PickUp(serial=GOLD_SERIAL, amount=250))
    assert body.held is not None and body.held.amount == 250


def test_a_drop_into_a_closed_box_bounces_back_to_the_pack(bank_world):
    """The order that works in a naive mock and loses the gold on a shard: open the
    box, walk (which closes it), drop. No journal line explains any of it."""
    body = bank_world(banker_at=(110, 100), wall=None)
    _open_box(body)
    body.act(Walk(dir=4))  # closes the box; the box item stays visible
    body.act(PickUp(serial=GOLD_SERIAL, amount=250))
    body.act(Drop(serial=GOLD_SERIAL, container=BOX_SERIAL))

    assert body.held is None
    gold = next(i for i in body.items.values() if i.graphic == GOLD_GRAPHIC)
    assert gold.container == PACK_SERIAL, "bounced back to where it was lifted from"
    assert gold.amount == 250


def test_a_drop_into_an_open_box_lands(bank_world):
    body = bank_world(banker_at=(110, 100), wall=None)
    _open_box(body)
    body.act(PickUp(serial=GOLD_SERIAL, amount=250))
    body.act(Drop(serial=GOLD_SERIAL, container=BOX_SERIAL))
    assert body.items[GOLD_SERIAL].container == BOX_SERIAL


def test_a_drop_onto_a_mobile_or_an_unknown_serial_bounces(bank_world):
    for target in (BANKER_SERIAL, 0xDEAD_BEEF):
        body = bank_world()
        body.act(PickUp(serial=GOLD_SERIAL, amount=250))
        body.act(Drop(serial=GOLD_SERIAL, container=target))
        assert body.held is None
        assert body.items[GOLD_SERIAL].container == PACK_SERIAL


def test_a_bounce_returns_a_ground_item_to_its_tile(bank_world):
    body = bank_world(wall=None)
    body.items[0x0C01] = ItemView(serial=0x0C01, graphic=0x1BD7, amount=3,
                                  pos=Position(101, 100, 0), container=None, layer=0,
                                  distance=0)
    body.act(PickUp(serial=0x0C01, amount=3))
    body.act(Drop(serial=0x0C01, container=BANKER_SERIAL))
    back = body.items[0x0C01]
    assert back.container is None
    assert (back.pos.x, back.pos.y) == (101, 100)


def test_a_bag_inside_the_pack_accepts_drops(bank_world):
    """Acceptance walks the container chain, so nesting works — and so does a serial
    this world has never seen being refused, which is the case that must not pass."""
    body = bank_world()
    body.items[0x0D01] = ItemView(serial=0x0D01, graphic=0x0E76, amount=1, pos=Position(),
                                  container=PACK_SERIAL, layer=0, distance=0)
    body.act(PickUp(serial=GOLD_SERIAL, amount=250))
    body.act(Drop(serial=GOLD_SERIAL, container=0x0D01))
    assert body.items[GOLD_SERIAL].container == 0x0D01


def test_dropping_onto_a_matching_stack_merges_into_the_resting_one(bank_world):
    """ServUO merges into the stack that was already there, so the RESTING serial
    survives and the dropped one disappears. That direction is why a deposit's proof
    has to be "the container's total went up" and not "my serial is in there" (§5)."""
    body = bank_world(banker_at=(110, 100), wall=None)
    _open_box(body)
    body.items[0x0B01] = ItemView(serial=0x0B01, graphic=GOLD_GRAPHIC, amount=40,
                                  pos=Position(), container=BOX_SERIAL, layer=0, distance=0)
    body.act(PickUp(serial=GOLD_SERIAL, amount=250))
    body.act(Drop(serial=GOLD_SERIAL, container=BOX_SERIAL))

    assert GOLD_SERIAL not in body.items, "the dropped serial is gone"
    assert body.items[0x0B01].amount == 290
    assert body.held is None


def test_a_partial_lift_leaves_a_remainder_the_bounce_merges_back(bank_world):
    """The split half of the same rule: lift 100 of 250, get refused, and the 100 folds
    back into the 150 that stayed behind. The serial is absent afterwards, which is
    exactly release rule (c) — serial gone AND the source total restored."""
    body = bank_world()
    body.act(PickUp(serial=GOLD_SERIAL, amount=100))
    assert body.held.amount == 100
    body.act(Drop(serial=GOLD_SERIAL, container=BANKER_SERIAL))
    pack_gold = [i for i in body.items.values()
                 if i.graphic == GOLD_GRAPHIC and i.container == PACK_SERIAL]
    assert len(pack_gold) == 1 and pack_gold[0].amount == 250


def test_a_drop_with_the_wrong_serial_is_still_honoured(bank_world):
    """Real callers reuse the ORIGINAL serial across the two-packet boundary even when
    a split gave the lifted half a new one; the server goes by what is on the cursor."""
    body = bank_world(banker_at=(110, 100), wall=None)
    _open_box(body)
    body.act(PickUp(serial=GOLD_SERIAL, amount=100))
    body.act(Drop(serial=0x1234, container=BOX_SERIAL))
    assert body.held is None
    assert body.items[GOLD_SERIAL].container == BOX_SERIAL


# --- terrain ---------------------------------------------------------------------


def test_terrain_is_the_bridges_own_wire_shape(bank_world):
    """Same dict, same indexing, same alphabet as `agent.rs` sends (patch 4), so one
    renderer serves both bodies and the map the model reads offline is the map it
    reads live."""
    body = bank_world()
    terrain = body.observe().terrain
    side = 2 * TERRAIN_RADIUS + 1
    # The TOP-LEFT corner of the window, not the player: `anima-core`'s `TerrainView`
    # defines `origin` as "the player minus radius on both axes, clamped at the map
    # origin", and a mock that sent the centre would agree only with a reader making the
    # same mistake (found live on Day 4 — the shard's maps were off by six tiles).
    assert terrain["origin"] == [100 - TERRAIN_RADIUS, 100 - TERRAIN_RADIUS]
    assert terrain["radius"] == TERRAIN_RADIUS
    assert terrain["side"] == side
    assert len(terrain["walk"]) == side * side
    assert len(terrain["z"]) == side * side
    assert terrain["doors"] == []
    assert set(terrain["walk"]) <= {".", "#"}


def test_terrain_marks_walls_mobiles_and_the_map_edge(bank_world):
    body = bank_world(banker_at=(103, 100))
    terrain = body.observe().terrain
    side = terrain["side"]
    ox, oy = terrain["origin"]

    def at(x: int, y: int) -> str:
        return terrain["walk"][(y - oy) * side + (x - ox)]

    assert at(105, 100) == "#", "the wall"
    assert at(105, 97) == ".", "and the gap north of its tip"
    assert at(103, 100) == "#", "a mobile occupies its tile"
    assert at(100, 100) == ".", "we are standing here, so it is walkable"


def test_terrain_marks_tiles_outside_bounds_as_blocked(bank_world):
    body = bank_world(player_at=(2, 2), wall=None, banker_at=(40, 40))
    terrain = body.observe().terrain
    side = terrain["side"]
    ox, oy = terrain["origin"]
    assert terrain["walk"][(-1 - oy) * side + (2 - ox)] == "#"


# --- the fixture itself -----------------------------------------------------------


def test_the_fixture_starts_at_the_judges_baseline(bank_world):
    """§10.1's pre-episode assertion. A run that starts anywhere else is a broken
    fixture, not a failed model, and this is where that is pinned."""
    body = bank_world()
    obs = body.observe()
    gold = [i for i in obs.items if i.graphic == GOLD_GRAPHIC]
    assert len(gold) == 1 and gold[0].amount == 250 and gold[0].container == PACK_SERIAL
    assert not [i for i in obs.items if i.layer == BANKBOX_LAYER]
    assert chebyshev(obs.player.pos, body.mobiles[BANKER_SERIAL].pos) == 18


def test_mock_vendor_behaviour_is_untouched():
    """The vendored `MockBody` still answers a vendor exactly as it did — the subclass
    intercepts bankers only, so anima2's own vendor tests remain evidence."""
    from anima_agent.anima2.contract import ShopBuyEntry
    from anima_agent.anima2.mock_body import MockVendor

    body = RoutedMockBody(vendors={0x3001: MockVendor(
        serial=0x3001,
        windows=[[ShopBuyEntry(serial=0x9001, graphic=0x1BD7, amount=5, hue=0, price=3,
                               name="ingot")]],
        buys={0x1BD7: 2})})
    body.act(PopupRequest(serial=0x3001))
    assert [e.cliloc for e in body.popup.entries] == [BUY_CLILOC, SELL_CLILOC]
    body.act(PopupSelect(serial=0x3001, index=0))
    assert body.shop_buy is not None and body.shop_buy.vendor == 0x3001


@pytest.mark.parametrize("gold", [0, 1, 250])
def test_the_gold_argument_is_the_only_thing_it_changes(bank_world, gold):
    body = bank_world(gold=gold)
    piles = [i for i in body.items.values() if i.graphic == GOLD_GRAPHIC]
    assert sum(i.amount for i in piles) == gold

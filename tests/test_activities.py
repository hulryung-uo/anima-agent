"""Every activity, driven by a real BodyLoop against the mock world (POC-IMPL §7, §11).

These are the tests that decide whether a bank trip is possible, because every one of
them is a way the shard fails *silently*: a route that stops two tiles short, a menu
entry that was disabled when you asked, a box that closed when you walked, a lift from
three tiles away. The server says nothing about any of it. What the activity reports is
all the model will ever know, so the assertions are on the exact wording as much as on
the outcome kind — `tools/v0.py` and `obs/report.py` quote these strings.

The loop is real (`tick_s=0`) rather than a stub: `start` and the first `step` sharing
one observation is load-bearing behaviour, and a test that called `step` by hand would
be testing a driver that does not exist.
"""

from __future__ import annotations

import pytest

from anima_agent.anima2.constants import GOLD_GRAPHIC
from anima_agent.anima2.contract import ItemView, JournalEntry, Position
from anima_agent.body import activities as act
from anima_agent.body.activities import (
    DropAtActivity,
    DropIntoActivity,
    LookActivity,
    OneShot,
    PickUpActivity,
    PopupRequestActivity,
    PopupSelectActivity,
    WaitActivity,
    WalkStepsActivity,
    WalkToActivity,
    say_activity,
    use_activity,
)
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from conftest import BANKER_SERIAL, BOX_SERIAL, GOLD_SERIAL, PACK_SERIAL

BANKER = "0x00002001"
GOLD = "0x00000800"
PACK = "0x00000401"
BOX = "0x00000A01"


class Scripted:
    """A body wrapper that makes something happen on a chosen observation.

    The loop runs flat out, so "change the world while the activity is running" from
    the test thread is a race. Hooking the observation count makes it a fact.
    """

    def __init__(self, inner, on: dict) -> None:
        self.inner = inner
        self.on = on
        self.observes = 0

    def observe(self):
        self.observes += 1
        hook = self.on.get(self.observes)
        if hook is not None:
            hook(self.inner)
        return self.inner.observe()

    def __getattr__(self, name):
        return getattr(self.inner, name)


class TurnsFirst:
    """A body where the first `Walk` in a new direction only rotates (§D14).

    The shard does this and the mock does not, so without it the retry that exists for
    exactly this reason has no test — and a `walk 8` would quietly move seven tiles.
    """

    def __init__(self, inner) -> None:
        self.inner = inner
        self.facing: int | None = None
        inner.walk_packets = 0

    def act(self, action):
        if type(action).__name__ == "Walk":
            self.inner.walk_packets += 1
            if self.facing != action.dir:
                self.facing = action.dir
                self.inner.player.direction = action.dir
                return                       # a turn, not a step
        self.inner.act(action)

    def __getattr__(self, name):
        return getattr(self.inner, name)


class Nameless:
    """Strips every mobile's name before the loop ever observes, the way the shard
    delivers them (§D15). Applied as a wrapper so it lands before the first frame."""

    def __init__(self, inner) -> None:
        for mobile in inner.mobiles.values():
            mobile.name = ""
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)


@pytest.fixture
def world(bank_world):
    """`body, loop = world(...)` — the scenario-M world with a running loop on top."""
    loops: list[BodyLoop] = []

    def make(wrap=None, **kw):
        body = bank_world(**kw)
        driven = wrap(body) if wrap is not None else body
        loop = BodyLoop(SensedBody(driven, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(2)
        loops.append(loop)
        return body, loop

    yield make
    for loop in loops:
        loop.stop(2)


def run(loop, activity, timeout=10):
    return loop.submit(activity).result(timeout=timeout)


def bank(loop) -> None:
    """Open the box the short way, for tests that are about something else."""
    assert run(loop, PopupRequestActivity(BANKER_SERIAL)).kind == "done"
    assert run(loop, PopupSelectActivity(BANKER_SERIAL, 1)).kind == "done"


# --- walk_to -------------------------------------------------------------------------


def test_walk_to_finds_the_way_round_the_wall(world):
    """§D11/§D12: the wall is the test. A greedy walk stops dead at (105,100); the
    route goes round its north tip, and the model never had to know that."""
    _, loop = world()
    outcome = run(loop, WalkToActivity(118, 104))
    assert outcome.kind == "arrived"
    assert outcome.text.startswith("arrived: at (")
    assert "2 tiles from (118,104)" in outcome.text
    assert f"(that tile is occupied by {BANKER})" in outcome.text


def test_arrival_is_the_route_slop_not_the_exact_tile(world):
    """The tile you asked for has the banker standing on it. `reach` defaults to the
    route's own slop for that reason (§D13)."""
    _, loop = world()
    outcome = run(loop, WalkToActivity(118, 104))
    assert outcome.data["dist"] == 2


def test_reach_one_finishes_the_last_tile_greedily(world):
    """A* deliberately stops at slop 2. Asking for closer is what the greedy tail is
    for — and it has to be entered from a STALL, since a stopped route says nothing."""
    _, loop = world()
    outcome = run(loop, WalkToActivity(118, 104, reach=1))
    assert outcome.kind == "arrived"
    assert outcome.data["dist"] <= 1


def test_already_there_arrives_without_walking(world):
    body, loop = world()
    outcome = run(loop, WalkToActivity(100, 100))
    assert outcome.kind == "arrived"
    assert outcome.text == "arrived: at (100,100)"
    assert not [a for a in body.actions if type(a).__name__ == "WalkTo"]


def test_no_path_stalls_retries_then_reports_the_wall(world):
    """The mock's no-path case is the shard's dropped route: nothing moves and nothing
    is said. The activity has to notice, retry, fall back, and then explain."""
    walls = {(x, y) for x in range(107, 114) for y in range(97, 104)
             if max(abs(x - 110), abs(y - 100)) == 3}
    body, loop = world(wall=walls)
    outcome = run(loop, WalkToActivity(110, 100))

    assert outcome.kind == "blocked"
    assert outcome.text.startswith("blocked: stopped at (")
    assert "is blocked" in outcome.text
    assert "wall runs" in outcome.text and "see [map]" in outcome.text
    walk_tos = [a for a in body.actions if type(a).__name__ == "WalkTo"]
    assert len(walk_tos) >= act.ROUTE_RETRIES, "it re-issued before giving up"


def test_walk_to_can_run_out_of_time(world):
    """The 60s budget, in ticks. A route that is merely slow must end as `timeout` with
    how far it got, not as a tool that never returns."""
    walls = {(x, y) for x in range(107, 114) for y in range(97, 104)
             if max(abs(x - 110), abs(y - 100)) == 3}
    _, loop = world(wall=walls)
    outcome = run(loop, WalkToActivity(110, 100, deadline_ticks=4))
    assert outcome.kind == "timeout"
    assert outcome.text == "timeout: moved 0 tiles, now (100,100)"


def test_every_exit_cancels_the_route(world):
    """A route left running keeps walking after the tool has answered, so the next
    report describes a position the model was never told about (§7)."""
    body, loop = world()
    run(loop, WalkToActivity(118, 104))
    assert body._route == []


def test_a_journal_line_that_arrives_mid_walk_is_still_there_afterwards(world):
    """The loop observes throughout, so nothing said during a long tool is lost (§D6)."""
    def shout(body):
        body.inject_journal("Bertram", "over here")

    _, loop = world(wrap=lambda b: Scripted(b, {4: shout}))
    run(loop, WalkToActivity(118, 104))
    assert "over here" in [e.text for _, e in loop.snapshot().journal]


# --- walk ------------------------------------------------------------------------------


def test_walk_counts_tiles_and_names_both_ends(world):
    _, loop = world(wall=None)
    outcome = run(loop, WalkStepsActivity(2, 3))
    assert outcome.kind == "done"
    assert outcome.text == "moved 3 tiles E: (100,100)→(103,100)"


def test_walk_into_the_wall_moves_nothing_and_says_so(world):
    _, loop = world(wall={(101, 100)})
    outcome = run(loop, WalkStepsActivity(2, 3))
    assert outcome.kind == "blocked"
    assert outcome.text == "moved 0: step E from (100,100) is blocked"


def test_a_partial_walk_reports_where_it_stopped(world):
    _, loop = world(wall={(103, 100)})
    outcome = run(loop, WalkStepsActivity(2, 5))
    assert outcome.kind == "blocked"
    assert outcome.text == ("moved 2 tiles E: (100,100)→(102,100); "
                            "next step E → (103,100) is blocked")


def test_walk_re_issues_when_the_first_packet_only_turned(world):
    """§D14: on the shard the first `Walk` in a new direction rotates and does not
    move. Counting packets would report eight steps for seven tiles."""
    _, loop = world(wall=None, wrap=TurnsFirst)
    outcome = run(loop, WalkStepsActivity(2, 3))
    assert outcome.kind == "done"
    assert outcome.text == "moved 3 tiles E: (100,100)→(103,100)"


def test_walking_counts_in_tiles_not_packets(world):
    body, loop = world(wall=None, wrap=TurnsFirst)
    run(loop, WalkStepsActivity(4, 2))
    assert body.walk_packets > 2, "the turn cost a packet"
    assert (body.player.pos.x, body.player.pos.y) == (100, 102)


# --- popup_request -----------------------------------------------------------------------


def test_the_menu_lists_four_entries_with_their_range_flags(world):
    """§D16: Paperdoll/Bankbox/Buy/Sell, and at 18 tiles only the first is usable. The
    labels come from the shard's own Cliloc table, id used verbatim."""
    _, loop = world()
    outcome = run(loop, PopupRequestActivity(BANKER_SERIAL))
    assert outcome.kind == "done"
    assert outcome.text == (
        f"menu for {BANKER} (dist 18): [0] Open Paperdoll [1] Open Bankbox (disabled) "
        "[2] Buy (disabled) [3] Sell (disabled)")


def test_close_up_every_entry_is_live(world):
    _, loop = world(banker_at=(106, 100), wall=None)
    outcome = run(loop, PopupRequestActivity(BANKER_SERIAL))
    assert "(disabled)" not in outcome.text
    assert "dist 6" in outcome.text


def test_a_target_beyond_update_range_gets_no_menu_and_is_told_why(world):
    _, loop = world(banker_at=(125, 100), wall=None)
    outcome = run(loop, PopupRequestActivity(BANKER_SERIAL))
    assert outcome.kind == "no_change"
    assert outcome.text == (f"no menu within {act.POPUP_WAIT_TICKS} ticks "
                            "(target 25 tiles away; menus arrive only within ~18)")


def test_something_with_no_menu_at_all_reads_differently(world):
    """In range and still nothing: that is "this object has no menu", which is a
    different thing for the model to learn than "you are too far away"."""
    _, loop = world()
    outcome = run(loop, PopupRequestActivity(PACK_SERIAL))
    assert outcome.text.endswith(f"{PACK} offers no context menu")


def test_popup_request_refuses_a_serial_nobody_has_seen(world):
    _, loop = world()
    outcome = run(loop, PopupRequestActivity(0xDEADBEEF))
    assert outcome.kind == "refused"
    assert outcome.text == ("unknown serial 0xDEADBEEF: "
                            "not in current observation — call look")


# --- popup_select --------------------------------------------------------------------------


def test_selecting_a_disabled_entry_is_refused_before_it_is_sent(world):
    """The shard would drop it in silence and the menu would be gone. Refusing keeps
    the menu and tells the model the one fact that explains it (§D17)."""
    body, loop = world()
    run(loop, PopupRequestActivity(BANKER_SERIAL))
    outcome = run(loop, PopupSelectActivity(BANKER_SERIAL, 1))
    assert outcome.kind == "refused"
    assert outcome.text == "refused: entry [1] is disabled (out of range)"
    assert not [a for a in body.actions if type(a).__name__ == "PopupSelect"]


def test_a_menu_fetched_somewhere_else_is_refused_as_stale(world):
    """The flags were fixed where the menu was REQUESTED, so walking closer does not
    enable anything. Saying that is the difference between one wasted call and a loop
    of them."""
    _, loop = world()
    run(loop, PopupRequestActivity(BANKER_SERIAL))
    run(loop, WalkStepsActivity(2, 3))
    outcome = run(loop, PopupSelectActivity(BANKER_SERIAL, 1))
    assert outcome.kind == "refused"
    assert outcome.text == ("refused: this menu was fetched at dist 18 where [1] was "
                            "disabled — you moved; call popup_request again")


def test_selecting_without_a_menu_is_refused(world):
    _, loop = world(banker_at=(110, 100), wall=None)
    outcome = run(loop, PopupSelectActivity(BANKER_SERIAL, 1))
    assert outcome.kind == "refused" and outcome.text == "refused: no open menu"


def test_a_selection_consumes_the_menu_so_a_second_one_has_nothing_to_click(world):
    """`lib.rs:843`. Retrying a `popup_select` cannot work, and a model that is not
    told that will retry."""
    _, loop = world(banker_at=(110, 100), wall=None)
    run(loop, PopupRequestActivity(BANKER_SERIAL))
    run(loop, PopupSelectActivity(BANKER_SERIAL, 1))
    outcome = run(loop, PopupSelectActivity(BANKER_SERIAL, 1))
    assert outcome.text == "refused: no open menu"


def test_an_index_the_menu_does_not_have(world):
    _, loop = world(banker_at=(110, 100), wall=None)
    run(loop, PopupRequestActivity(BANKER_SERIAL))
    outcome = run(loop, PopupSelectActivity(BANKER_SERIAL, 9))
    assert outcome.text == "refused: no entry [9] in this menu"


def test_opening_the_box_is_confirmed_by_the_journal_not_by_the_click(world):
    """§D4: the box item is visible either way. The confirmation line is the only
    evidence, and the result says what it means for the next tool."""
    _, loop = world(banker_at=(110, 100), wall=None)
    run(loop, PopupRequestActivity(BANKER_SERIAL))
    outcome = run(loop, PopupSelectActivity(BANKER_SERIAL, 1))
    assert outcome.kind == "done"
    assert outcome.text == (
        f"selected [1] Open Bankbox on {BANKER}. bank box {BOX} open (0 items)"
        " — container worn on you; drop target ok")


def test_an_enabled_entry_clicked_out_of_range_fails_silently_and_is_reported(world):
    """The nastiest one: the entry was live at 12 tiles, we stepped back to 13, and
    ServUO drops the selection with no reply at all."""
    _, loop = world(banker_at=(112, 100), wall=None)
    run(loop, PopupRequestActivity(BANKER_SERIAL))
    run(loop, WalkStepsActivity(6, 1))            # west: now 13 tiles out
    outcome = run(loop, PopupSelectActivity(BANKER_SERIAL, 1))
    assert outcome.kind == "no_change"
    assert outcome.text == ("selected [1] but no bank confirmation within 3 ticks "
                            "(dist 13; this entry needs ≤12)")


def test_a_harmless_entry_reports_that_nothing_changed(world):
    _, loop = world(banker_at=(110, 100), wall=None)
    run(loop, PopupRequestActivity(BANKER_SERIAL))
    outcome = run(loop, PopupSelectActivity(BANKER_SERIAL, 0))
    assert outcome.kind == "no_change"
    assert outcome.text == (f"selected [0] Open Paperdoll on {BANKER}. "
                            "nothing observable changed")


# --- pick_up -------------------------------------------------------------------------------


def test_an_omitted_amount_lifts_the_whole_stack(world):
    """§D2: the contract's default of 1 plus the bridge's `unwrap_or(1)` meant an
    omitted amount deposited a single coin and looked like it had worked."""
    _, loop = world()
    outcome = run(loop, PickUpActivity(GOLD_SERIAL))
    assert outcome.kind == "done"
    assert outcome.text == f"lifted {GOLD} gold x250 onto your cursor"
    assert loop.snapshot().held.amount == 250


def test_a_partial_lift_names_the_serial_of_what_was_left(world):
    """ServUO's `LiftItemDupe` leaves the remainder under a NEW serial. Naming it is
    the only way the model can act on the half it did not take."""
    _, loop = world()
    outcome = run(loop, PickUpActivity(GOLD_SERIAL, 100))
    assert outcome.text.startswith("lifted 100 of 250: remaining 150 gold is now 0x")
    assert outcome.text.endswith(f"in backpack {PACK}")
    assert loop.snapshot().held.amount == 100


def test_an_amount_larger_than_the_stack_is_clamped(world):
    _, loop = world()
    outcome = run(loop, PickUpActivity(GOLD_SERIAL, 9999))
    assert outcome.text == f"lifted {GOLD} gold x250 onto your cursor"


def test_a_full_cursor_refuses_a_second_lift(world):
    body, loop = world()
    body.items[0x0C01] = ItemView(serial=0x0C01, graphic=GOLD_GRAPHIC, amount=5,
                                  pos=Position(101, 100, 0), container=None, layer=0,
                                  distance=0)
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, PickUpActivity(0x0C01))
    assert outcome.kind == "refused"
    assert outcome.text == (f"cursor already holds {GOLD} — "
                            "drop_into or drop_at it first")


def test_a_ground_item_out_of_reach_reports_the_distance(world):
    """The server refuses with no journal line, so the tool owes the model the number
    that explains it (§D17)."""
    body, loop = world(wall=None)
    body.items[0x0C01] = ItemView(serial=0x0C01, graphic=GOLD_GRAPHIC, amount=5,
                                  pos=Position(105, 100, 0), container=None, layer=0,
                                  distance=0)
    outcome = run(loop, PickUpActivity(0x0C01))
    assert outcome.kind == "no_change"
    assert outcome.text.endswith("0x00000C01 is 5 tiles away (lifting needs ≤2)")


def test_range_is_measured_from_the_ground_not_from_the_gump(world):
    """§D18: an item inside a container carries gump coordinates in `distance`. A tool
    that trusted it would refuse a lift from its own backpack."""
    _, loop = world()
    body_item = next(i for i in loop.snapshot().obs.items if i.serial == GOLD_SERIAL)
    body_item.distance = 999
    assert run(loop, PickUpActivity(GOLD_SERIAL)).kind == "done"


def test_pick_up_refuses_an_unseen_serial(world):
    _, loop = world()
    outcome = run(loop, PickUpActivity(0xDEADBEEF))
    assert outcome.kind == "refused"
    assert outcome.text == ("unknown serial 0xDEADBEEF: "
                            "not in current observation — call look")


def test_pick_up_refuses_a_mobile(world):
    _, loop = world()
    outcome = run(loop, PickUpActivity(BANKER_SERIAL))
    assert outcome.text == f"refused: {BANKER} is a mobile, not an item"


# --- drop_into ------------------------------------------------------------------------------


def test_gold_lands_in_an_open_box(world):
    _, loop = world(banker_at=(110, 100), wall=None)
    bank(loop)
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropIntoActivity(BOX_SERIAL))
    assert outcome.kind == "done"
    assert outcome.text == f"{GOLD} gold x250 is now in bank box {BOX}"
    assert loop.snapshot().held is None


def test_a_drop_into_a_closed_box_bounces_and_says_why(world):
    """The order that works in a naive mock and loses the gold live: open, walk, drop.
    Nothing on the wire explains it — this line is the whole explanation (§D4)."""
    _, loop = world(banker_at=(110, 100), wall=None)
    bank(loop)
    run(loop, WalkStepsActivity(4, 1))            # the box shuts on the first step
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropIntoActivity(BOX_SERIAL))

    assert outcome.kind == "bounced"
    assert outcome.text == (f"bounced: {GOLD} is back in backpack {PACK} "
                            "(bank box was closed — you walked after opening it; "
                            "re-open it)")
    assert loop.snapshot().held is None


def test_a_merge_still_counts_as_arrival(world):
    """ServUO merges into the RESTING stack, so our serial never arrives anywhere. The
    proof has to be the container's total (§5 rule b)."""
    body, loop = world(banker_at=(110, 100), wall=None)
    bank(loop)
    body.items[0x0B01] = ItemView(serial=0x0B01, graphic=GOLD_GRAPHIC, amount=40,
                                  pos=Position(), container=BOX_SERIAL, layer=0,
                                  distance=0)
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropIntoActivity(BOX_SERIAL))

    assert outcome.kind == "done"
    assert outcome.text == f"{GOLD} gold x250 is now in bank box {BOX}"
    assert loop.snapshot().held is None, "the cursor clears on the total, not the serial"
    assert next(i for i in loop.snapshot().obs.items if i.serial == 0x0B01).amount == 290


def test_drop_into_a_mobile_is_refused(world):
    _, loop = world()
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropIntoActivity(BANKER_SERIAL))
    assert outcome.kind == "refused"
    assert outcome.text == f"refused: {BANKER} is a mobile, not a container"


def test_drop_into_an_unseen_serial_is_refused(world):
    _, loop = world()
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropIntoActivity(0xDEADBEEF))
    assert outcome.kind == "refused"
    assert "unknown serial 0xDEADBEEF" in outcome.text


def test_drop_into_with_an_empty_cursor_is_refused(world):
    _, loop = world()
    outcome = run(loop, DropIntoActivity(PACK_SERIAL))
    assert outcome.text == "refused: your cursor is empty — pick_up something first"


def test_naming_the_wrong_serial_is_refused(world):
    _, loop = world()
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropIntoActivity(PACK_SERIAL, serial=0x0401))
    assert outcome.text == f"refused: cursor holds {GOLD}, not {PACK}"


def test_the_lifted_serial_is_accepted_explicitly(world):
    _, loop = world(banker_at=(110, 100), wall=None)
    bank(loop)
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropIntoActivity(BOX_SERIAL, serial=GOLD_SERIAL))
    assert outcome.kind == "done"


def test_a_bag_inside_the_pack_is_a_legal_target(world):
    """Acceptance is by container CHAIN, so nesting works — and a chest on the floor
    still does not, which is the case that must not quietly succeed."""
    body, loop = world()
    body.items[0x0D01] = ItemView(serial=0x0D01, graphic=0x0E76, amount=1,
                                  pos=Position(), container=PACK_SERIAL, layer=0,
                                  distance=0)
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropIntoActivity(0x0D01))
    assert outcome.kind == "done"
    assert outcome.text == f"{GOLD} gold x250 is now in 0x00000D01"


# --- drop_at ----------------------------------------------------------------------------------


def test_drop_at_defaults_to_your_own_tile(world):
    _, loop = world()
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropAtActivity())
    assert outcome.kind == "done"
    assert outcome.text == f"{GOLD} gold x250 is now on the ground at (100,100)"


def test_drop_at_refuses_a_tile_out_of_reach(world):
    _, loop = world()
    run(loop, PickUpActivity(GOLD_SERIAL))
    outcome = run(loop, DropAtActivity(105, 100))
    assert outcome.kind == "refused"
    assert outcome.text == "refused: (105,100) is 5 tiles away (ground drops need ≤2)"


# --- say, use, wait, look ------------------------------------------------------------------------


def test_say_bank_near_a_banker_reports_the_journal_it_provoked(world):
    """The second route to an open box (§7 minor). Our own echo is filtered out —
    what matters is what the speech provoked."""
    _, loop = world(banker_at=(110, 100), wall=None)
    outcome = run(loop, say_activity("bank"))
    assert outcome.kind == "done"
    assert outcome.text == ('said "bank". journal: '
                            "Anima: Bank container has 0 items, 0 stones")


def test_say_bank_out_of_earshot_names_the_distance(world):
    def nearest(snap):
        mobile = next(m for m in snap.obs.mobiles if m.serial == BANKER_SERIAL)
        from anima_agent.anima2.geometry import chebyshev
        return (BANKER_SERIAL, chebyshev(snap.obs.player.pos, mobile.pos))

    _, loop = world()
    outcome = run(loop, say_activity("bank", nearest=nearest))
    assert outcome.kind == "no_change"
    assert outcome.text == ('said "bank". no keyword response within 2 ticks '
                            f"(nearest mobile {BANKER} is 18 tiles away; "
                            "keywords need ≤12)")


def test_use_on_something_inert_reports_nothing_changed(world):
    _, loop = world()
    outcome = run(loop, use_activity(PACK_SERIAL))
    assert outcome.kind == "no_change"
    assert outcome.text == "nothing observable changed"


def test_wait_summarises_what_happened_while_it_waited(world):
    """`wait` is a 200ms observe loop, not a sleep, so a change that lands mid-wait is
    both caught and reported."""
    def open_box(body):
        body.items[BOX_SERIAL] = ItemView(
            serial=BOX_SERIAL, graphic=0x0E7C, amount=1, pos=Position(),
            container=body.player.serial, layer=0x1D, distance=0)

    _, loop = world(wrap=lambda b: Scripted(b, {3: open_box}))
    outcome = run(loop, WaitActivity(2, ticks=4))
    assert outcome.kind == "done"
    assert outcome.text == f"waited 2s. changes: +bank box {BOX} visible"


def test_a_quiet_wait_says_so(world):
    _, loop = world()
    outcome = run(loop, WaitActivity(1, ticks=2))
    assert outcome.kind == "no_change"
    assert outcome.text == "waited 1s. no observable change"


def test_look_clicks_a_nameless_neighbour_exactly_once(world):
    """§D15: on this shard a mobile arrives with no name and stays that way until
    something asks. A click is a packet, so once per serial per episode."""
    body, loop = world(banker_at=(105, 100), wall=None, wrap=Nameless)
    first = run(loop, LookActivity())
    assert first.data["named"] == [BANKER_SERIAL]
    second = run(loop, LookActivity())
    assert second.data["named"] == []
    clicks = [a for a in body.actions if type(a).__name__ == "Click"]
    assert len(clicks) == 1


def test_looks_result_is_the_report_and_nothing_else(world):
    _, loop = world()
    outcome = run(loop, LookActivity())
    assert outcome.kind == "done" and outcome.text == ""


# --- the shared helpers ---------------------------------------------------------------------------


def test_items_are_named_from_the_reports_own_table(world):
    """One table, so a lift that says `gold` and a report line that says `gold` cannot
    disagree — and an art nobody named keeps its number rather than vanishing."""
    body, loop = world()
    body.items[0x0C01] = ItemView(serial=0x0C01, graphic=0x1BF2, amount=3,
                                  pos=Position(100, 100, 0), container=None, layer=0,
                                  distance=0)
    outcome = run(loop, PickUpActivity(0x0C01))
    assert outcome.text == "lifted 0x00000C01 item 0x1BF2 x3 onto your cursor"


def test_ticks_for_converts_a_second_budget_to_the_bodys_clock():
    assert act.ticks_for(60, 0.2) == 300
    assert act.ticks_for(60, 0.4) == 150
    assert act.ticks_for(0.3, 0.4) == 1
    assert act.ticks_for(2, 0) == 2, "no clock: one tick a second keeps it finite"


def test_a_wall_run_is_derived_from_the_terrain_window(world):
    _, loop = world()
    terrain = loop.snapshot().terrain
    assert act.terrain_blocked(terrain, 105, 100) is True
    assert act.terrain_blocked(terrain, 104, 100) is False
    assert act.terrain_blocked(terrain, 200, 200) is None, "outside the window is unknown"
    # The wall is (105,98)-(105,106) and the window reaches y=106 from here, so the
    # whole run is visible. It could not report more than the window shows.
    assert act.wall_run(terrain, 105, 100) == ((105, 98), (105, 106))


def test_one_shot_carries_a_caller_supplied_summary(world):
    _, loop = world()
    shot = OneShot(JournalEntry(0, "", "", 0, 0), settle_ticks=1,
                   describe=lambda b, a: "custom line", name="probe")
    # A JournalEntry is not an Action; the mock accepts anything and does nothing,
    # which is exactly what this needs — the point is the describe hook.
    assert run(loop, shot).text == "custom line"

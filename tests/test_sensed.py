"""SensedBody remembers what an observation cannot say (POC-IMPL §5).

Each test here is a question with no answer in any single frame: is the box open, what
is on my cursor, what was said while I was busy, who is that. Getting one of them wrong
does not raise — it produces a report that is confidently wrong, which is the failure
mode this whole layer exists to prevent.
"""

from __future__ import annotations

from anima_agent.anima2.constants import GOLD_GRAPHIC
from anima_agent.anima2.contract import (
    ItemView,
    JournalEntry,
    PickUp,
    PopupRequest,
    PopupSelect,
    Position,
    Say,
    Walk,
    WalkTo,
)
from anima_agent.body.sensed import (
    NAME_FORGET_AFTER,
    SensedBody,
    bank_is_open,
    entry_text,
)
from conftest import BANKER_SERIAL, BOX_SERIAL, GOLD_SERIAL, PACK_SERIAL, PLAYER_SERIAL


def sensed(body) -> SensedBody:
    s = SensedBody(body, tick_s=0)
    s.observe()
    return s


def open_the_box(s: SensedBody) -> None:
    s.act(PopupRequest(serial=BANKER_SERIAL))
    s.observe()
    s.act(PopupSelect(serial=BANKER_SERIAL, index=1))
    s.observe()


# --- the journal ring -------------------------------------------------------------


def test_the_ring_keeps_lines_the_cursor_has_not_reached(bank_world):
    """§D6: anima2's journal delta is consumed by whoever observes first. Without a
    ring, a tool polling in a loop would eat the line the next report had to show."""
    s = sensed(bank_world())
    s.body.inject_journal("Someone", "hello")
    s.observe()
    s.observe()          # the delta is gone from the body by now
    texts = [entry_text(e) for _, e in s.snapshot().journal]
    assert "hello" in texts


def test_advance_cursor_shows_each_line_exactly_once(bank_world):
    s = sensed(bank_world())
    s.body.inject_journal("Someone", "first")
    s.observe()
    assert [entry_text(e) for _, e in s.snapshot().journal] == ["first"]
    s.advance_cursor()
    assert s.snapshot().journal == ()
    s.body.inject_journal("Someone", "second")
    s.observe()
    assert [entry_text(e) for _, e in s.snapshot().journal] == ["second"]
    # ...and the whole ring still has both, for anything that wants history.
    assert [entry_text(e) for _, e in s.journal_all()] == ["first", "second"]


def test_a_line_that_arrives_mid_activity_survives_to_the_snapshot(bank_world):
    """The loop keeps observing while an activity runs; anything said meanwhile has to
    still be there when the tool finally answers."""
    s = sensed(bank_world())
    s.act(WalkTo(x=118, y=104))
    s.observe()
    s.body.inject_journal("Bertram", "you there")
    for _ in range(4):
        s.observe()
    assert "you there" in [entry_text(e) for _, e in s.snapshot().journal]


def test_display_wins_over_raw_cliloc_args(bank_world):
    """Patch 3's whole point: `text` for a localized line is tab-separated argument
    soup, and `display` is what the bridge already resolved (§D5)."""
    s = sensed(bank_world())
    s.body._journal.append(JournalEntry(
        PLAYER_SERIAL, "Anima", "3006105\t0", 0, 0, cliloc=1042990,
        display="Bank container has 0 items, 0 stones"))
    s.observe()
    assert entry_text(s.snapshot().journal[-1][1]).startswith("Bank container has")


# --- the bank box ------------------------------------------------------------------


def test_the_box_being_visible_is_not_the_box_being_open(bank_world):
    """§D4, and the reason this class exists at all. `SendDeleteOnClose` is false, so
    the box item stays in the observation long after ServUO shut it."""
    body = bank_world(banker_at=(110, 100), wall=None)
    s = sensed(body)
    open_the_box(s)
    assert bank_is_open(s.snapshot().bank)

    s.act(Walk(dir=4))
    s.observe()
    snap = s.snapshot()
    assert snap.bank.box_serial == BOX_SERIAL, "still visible"
    assert snap.bank.closed_reason == "walked"
    assert not bank_is_open(snap.bank)


def test_open_is_confirmed_by_the_journal_line_and_its_count(bank_world):
    s = sensed(bank_world(banker_at=(110, 100), wall=None))
    open_the_box(s)
    bank = s.snapshot().bank
    assert bank.box_serial == BOX_SERIAL
    assert bank.item_count == 0
    assert bank.opened_turn is not None


def test_the_line_counts_whoever_the_server_addressed_it_to(bank_world):
    """ServUO sends it under the box owner's serial — ours. A filter that dropped our
    own lines would drop the only proof the box is open."""
    s = sensed(bank_world())
    s.body._journal.append(JournalEntry(
        0x9999, "Somebody Else", "Bank container has 4 items, 12 stones", 0, 0))
    s.observe()
    assert s.snapshot().bank.item_count == 4


def test_walking_closes_the_box_the_moment_the_walk_is_SENT(bank_world):
    """`Mobile.Move` closes it before the step is accepted or refused, so a walk into a
    wall costs the box exactly like a walk that lands."""
    s = sensed(bank_world(banker_at=(110, 100), wall={(100, 99)}))
    open_the_box(s)
    s.act(Walk(dir=0))          # north, into the wall: no movement at all
    assert s.snapshot().bank.closed_reason == "walked"


def test_a_walk_to_closes_it_too(bank_world):
    s = sensed(bank_world(banker_at=(110, 100), wall=None))
    open_the_box(s)
    s.act(WalkTo(x=104, y=100))
    assert not bank_is_open(s.snapshot().bank)


def test_a_box_seen_but_never_opened_reads_as_never_opened(bank_world):
    body = bank_world()
    body.items[BOX_SERIAL] = ItemView(
        serial=BOX_SERIAL, graphic=0x0E7C, amount=1, pos=Position(),
        container=PLAYER_SERIAL, layer=0x1D, distance=0)
    s = sensed(body)
    bank = s.snapshot().bank
    assert bank.box_serial == BOX_SERIAL
    assert bank.opened_turn is None and not bank_is_open(bank)


# --- the cursor ---------------------------------------------------------------------


def test_a_lift_is_remembered_with_where_it_came_from(bank_world):
    """The cursor is invisible — ServUO internalizes the item and the mock pops it out
    of `items` — so `held` is the only record that it exists (§D3)."""
    s = sensed(bank_world())
    item = s.obs.items[[i.serial for i in s.obs.items].index(GOLD_SERIAL)]
    s.act(PickUp(serial=GOLD_SERIAL, amount=250))
    s.observe()
    held = s.note_lift(item)
    assert held.from_container == PACK_SERIAL
    assert s.snapshot().held.amount == 250


def test_rule_a_the_serial_reappearing_clears_the_cursor(bank_world):
    from anima_agent.anima2.contract import Drop

    s = sensed(bank_world())
    item = next(i for i in s.obs.items if i.serial == GOLD_SERIAL)
    s.act(PickUp(serial=GOLD_SERIAL, amount=100))
    s.observe()
    s.note_lift(_lifted(item, 100))
    s.act(Drop(serial=GOLD_SERIAL, x=100, y=100, container=0xFFFFFFFF))
    s.observe()
    assert s.snapshot().held is None


def test_rule_b_a_merge_clears_the_cursor_even_though_the_serial_is_gone(bank_world):
    """The case a serial check alone cannot see: ServUO merges into the RESTING stack,
    so the gold arrives and our serial never comes back (§5 rule b)."""
    from anima_agent.anima2.contract import Drop

    body = bank_world(banker_at=(110, 100), wall=None)
    s = sensed(body)
    open_the_box(s)
    body.items[0x0B01] = ItemView(serial=0x0B01, graphic=GOLD_GRAPHIC, amount=40,
                                  pos=Position(), container=BOX_SERIAL, layer=0,
                                  distance=0)
    s.observe()
    item = next(i for i in s.obs.items if i.serial == GOLD_SERIAL)
    s.act(PickUp(serial=GOLD_SERIAL, amount=250))
    s.observe()
    s.note_lift(_lifted(item, 250))
    s.act(Drop(serial=GOLD_SERIAL, x=65535, y=65535, container=BOX_SERIAL))
    s.observe()

    assert s.snapshot().held is None
    assert GOLD_SERIAL not in {i.serial for i in s.obs.items}
    assert next(i for i in s.obs.items if i.serial == 0x0B01).amount == 290


def test_rule_c_a_bounce_back_into_the_source_clears_the_cursor(bank_world):
    """Refused drop, merged back into the remainder it was split from: the serial is
    gone and the source total is whole again (§5 rule c)."""
    from anima_agent.anima2.contract import Drop

    s = sensed(bank_world())
    item = next(i for i in s.obs.items if i.serial == GOLD_SERIAL)
    s.act(PickUp(serial=GOLD_SERIAL, amount=100))
    s.observe()
    s.note_lift(_lifted(item, 100))
    assert s.snapshot().held is not None
    s.act(Drop(serial=GOLD_SERIAL, x=65535, y=65535, container=BANKER_SERIAL))
    s.observe()
    assert s.snapshot().held is None


def test_an_unresolved_lift_stays_held(bank_world):
    """Nothing came back anywhere: the item is still on the cursor and saying otherwise
    would make the next `pick_up` look legal when the server will refuse it."""
    s = sensed(bank_world())
    item = next(i for i in s.obs.items if i.serial == GOLD_SERIAL)
    s.act(PickUp(serial=GOLD_SERIAL, amount=250))
    s.observe()
    s.note_lift(item)
    for _ in range(3):
        s.observe()
    assert s.snapshot().held is not None


def _lifted(item, amount):
    return ItemView(serial=item.serial, graphic=item.graphic, amount=amount,
                    pos=item.pos, container=item.container, layer=item.layer, distance=0)


# --- popups -------------------------------------------------------------------------


def test_a_menu_records_the_distance_it_was_fetched_at(bank_world):
    s = sensed(bank_world())
    s.act(PopupRequest(serial=BANKER_SERIAL))
    s.observe()
    popup = s.snapshot().popup
    assert popup is not None and popup.fetched_at_dist == 18
    assert popup.stale is False


def test_moving_makes_a_menu_stale(bank_world):
    """The flags were fixed where the menu was requested (§D16), so a menu fetched
    somewhere else describes a range check that no longer holds."""
    s = sensed(bank_world())
    s.act(PopupRequest(serial=BANKER_SERIAL))
    s.observe()
    s.act(Walk(dir=2))
    s.observe()
    assert s.snapshot().popup.stale is True


def test_a_consumed_menu_disappears(bank_world):
    s = sensed(bank_world(banker_at=(110, 100), wall=None))
    s.act(PopupRequest(serial=BANKER_SERIAL))
    s.observe()
    s.act(PopupSelect(serial=BANKER_SERIAL, index=1))
    s.observe()
    assert s.snapshot().popup is None


# --- names ----------------------------------------------------------------------------


def test_look_clicks_a_nameless_neighbour_once_per_episode(bank_world):
    """§D15: `MobileIncoming` carries no name on this shard, so a report without this
    calls the banker `""`. A click is a packet, so exactly one per serial."""
    body = bank_world(banker_at=(105, 100), wall=None)
    body.mobiles[BANKER_SERIAL].name = ""
    s = sensed(body)

    assert s.request_names() == [BANKER_SERIAL]
    assert s.request_names() == [], "asked once, never again"
    clicks = [a for a in body.actions if type(a).__name__ == "Click"]
    assert len(clicks) == 1


def test_a_nameless_mobile_beyond_twelve_tiles_is_not_clicked(bank_world):
    body = bank_world()          # banker is 18 tiles away
    body.mobiles[BANKER_SERIAL].name = ""
    s = sensed(body)
    assert s.request_names() == []


def test_the_name_reply_feeds_the_cache_and_leaves_the_journal_alone(bank_world):
    """The click's answer is a line whose whole content is the name. It is an answer to
    the report, not something that happened, so the journal must not show it."""
    body = bank_world(banker_at=(105, 100), wall=None)
    body.mobiles[BANKER_SERIAL].name = ""
    s = sensed(body)
    s.request_names()
    body._journal.append(JournalEntry(
        BANKER_SERIAL, "Bertram the banker", "Bertram the banker", 0, 0))
    s.observe()

    assert s.snapshot().names[BANKER_SERIAL] == "Bertram the banker"
    assert "Bertram the banker" not in [entry_text(e) for _, e in s.snapshot().journal]


def test_a_name_survives_a_flicker_and_is_dropped_after_three(bank_world):
    body = bank_world(banker_at=(105, 100), wall=None)
    s = sensed(body)
    assert s.snapshot().names[BANKER_SERIAL] == "Bertram the banker"

    gone = body.mobiles.pop(BANKER_SERIAL)
    for _ in range(NAME_FORGET_AFTER - 1):
        s.observe()
    assert BANKER_SERIAL in s.snapshot().names, "one missing frame is a flicker"
    s.observe()
    assert BANKER_SERIAL not in s.snapshot().names
    body.mobiles[BANKER_SERIAL] = gone


# --- the rest of the snapshot ------------------------------------------------------


def test_terrain_rides_through_untouched(bank_world):
    s = sensed(bank_world())
    terrain = s.snapshot().terrain
    # `origin` is the window's top-left corner, so the player at (100,100) with r=6
    # puts it at (94,94) — see `obs/terrain.py`.
    assert terrain["side"] == 13 and terrain["origin"] == [94, 94]


def test_pos_history_records_every_observation(bank_world):
    s = sensed(bank_world(wall=None))
    s.act(Walk(dir=2))
    s.observe()
    s.act(Walk(dir=2))
    s.observe()
    assert s.snapshot().pos_history[-3:] == ((100, 100), (101, 100), (102, 100))


def test_last_actions_is_per_TOOL_not_per_action(bank_world):
    """Five slots (§5). A single `walk_to` sends dozens of `Walk`s, and recording those
    would push out the one line that says what the model actually tried."""
    s = sensed(bank_world())
    for i in range(7):
        s.act(Walk(dir=2))
        s.record_action("walk", {"dir": 2}, "done", f"moved {i}", i)
    records = s.snapshot().last_actions
    assert len(records) == 5
    assert [r.tool_call_idx for r in records] == [2, 3, 4, 5, 6]


def test_snapshot_is_detached_from_the_live_world(bank_world):
    """`MockBody` hands back the very objects its world is made of and rewrites their
    `distance` on the next call. A snapshot that kept them would change underneath
    whoever was reading it."""
    body = bank_world()
    s = sensed(body)
    snap = s.snapshot()
    body.items[GOLD_SERIAL].amount = 1
    s.observe()
    assert next(i for i in snap.obs.items if i.serial == GOLD_SERIAL).amount == 250


def test_speech_goes_out_through_act_and_comes_back_in_the_ring(bank_world):
    s = sensed(bank_world())
    s.act(Say(text="bank"))
    s.observe()
    assert "bank" in [entry_text(e) for _, e in s.snapshot().journal]


def test_turn_counts_tool_calls_so_opened_N_actions_ago_can_be_rendered(bank_world):
    s = sensed(bank_world(banker_at=(110, 100), wall=None))
    open_the_box(s)
    opened = s.snapshot().bank.opened_turn
    s.record_action("popup_select", {}, "done", "ok", 0)
    assert s.turn - opened == 1


def test_cancel_route_uses_the_mocks_own_hook(bank_world):
    body = bank_world()
    s = sensed(body)
    s.act(WalkTo(x=118, y=104))
    s.observe()
    assert body._route
    s.cancel_route()
    assert body._route == []


def test_a_mobile_named_by_the_observation_needs_no_click(bank_world):
    s = sensed(bank_world(banker_at=(105, 100), wall=None))
    assert s.snapshot().names == {BANKER_SERIAL: "Bertram the banker"}
    assert s.request_names() == []

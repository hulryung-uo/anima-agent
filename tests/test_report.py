"""The situation report is the model's whole view of the world, so these tests read it.

Two of them compare a full rendered report against a file in `tests/snapshots/`. That is
not a golden-file habit for its own sake: the report's *layout* is the interface — which
section a fact lands in, what a serial looks like, whether a truncation announces itself —
and a diff on the whole block is the only test that notices when a change quietly moves a
fact somewhere the model will not look. The files are generated from the fixture, never
typed by hand::

    ANIMA_UPDATE_SNAPSHOTS=1 uv run pytest -q tests/test_report.py

Read the diff before you accept it. A snapshot that changed because the report got better
is the point; one that changed because gold moved from `[your backpack]` to `[other]` is
scenario M failing in a way no other test in the suite would catch.

The rest are single-fact tests for the rules §6 states explicitly: classification by
container chain (never by `ItemView.distance`), hex serials, the bank box's four states,
popup labels resolved from the real `Cliloc.enu`, and the map.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from anima_agent.anima2.constants import BANKBOX_LAYER, GOLD_GRAPHIC
from anima_agent.anima2.contract import (
    ItemView,
    JournalEntry,
    PopupEntry,
    PopupMenu,
    Position,
)
from anima_agent.anima2.mock_ext import BANK_OPEN_LINE, BANKBOX_GRAPHIC, BANKER_MENU
from anima_agent.body.protocols import (
    ActionRecord,
    BankState,
    HeldItem,
    PopupState,
    SensedSnapshot,
)
from anima_agent.obs.labels import cliloc_name, notoriety_name
from anima_agent.obs.report import OBS_KEYS, SituationReport, whitelisted_obs
from anima_agent.obs.terrain import describe_blocked_run, render_map

from conftest import (
    BANKER_SERIAL,
    BOX_SERIAL,
    GOLD_SERIAL,
    PACK_SERIAL,
    PLAYER_SERIAL,
    make_bank_world,
)

SNAPSHOT_DIR = Path(__file__).parent / "snapshots"

#: `Banker.OpenBankEntry`'s cliloc, as it arrives from a legacy-layout shard (§D16).
BANK_CLILOC = BANKER_MENU[1][0]


def snapshot_of(body, **state) -> SensedSnapshot:
    """A `SensedSnapshot` the way `BodyLoop.snapshot()` will build one, from a mock body."""
    obs = body.observe()
    state.setdefault("journal", tuple(obs.new_journal))
    state.setdefault("terrain", obs.terrain)
    state.setdefault("player_serial", obs.player.serial)
    return SensedSnapshot(obs=obs, **state)


def assert_snapshot(name: str, text: str) -> None:
    path = SNAPSHOT_DIR / name
    if os.environ.get("ANIMA_UPDATE_SNAPSHOTS"):
        path.write_text(text + "\n", encoding="utf-8")
    assert path.exists(), f"missing snapshot {path}; regenerate with ANIMA_UPDATE_SNAPSHOTS=1"
    assert text + "\n" == path.read_text(encoding="utf-8")


def open_bank_snapshot() -> SensedSnapshot:
    """The world one action after `popup_select(1)`: box open, gold on the cursor.

    Hand-assembled rather than driven through the tools, because the tools do not exist
    yet (T3/T5) and the report must be pinned before they arrive — this is the state §6's
    example renders, so it is the state the example is checked against.
    """
    body = make_bank_world(gold=0, banker_at=(112, 102))
    body.items[BOX_SERIAL] = ItemView(
        serial=BOX_SERIAL, graphic=BANKBOX_GRAPHIC, amount=1, pos=Position(),
        container=PLAYER_SERIAL, layer=BANKBOX_LAYER, distance=0)
    menu = PopupMenu(
        serial=BANKER_SERIAL,
        entries=[PopupEntry(index=i, cliloc=cliloc, flags=0 if rng >= 10 else 1)
                 for i, (cliloc, rng) in enumerate(BANKER_MENU)],
    )
    return snapshot_of(
        body,
        held=HeldItem(serial=GOLD_SERIAL, graphic=GOLD_GRAPHIC, amount=250,
                      from_container=PACK_SERIAL, from_pos=Position(100, 100, 0)),
        bank=BankState(box_serial=BOX_SERIAL, opened_turn=3, item_count=0),
        journal=(JournalEntry(serial=PLAYER_SERIAL, name="Anima",
                              text=BANK_OPEN_LINE.format(items=0, stones=0), msg_type=0, hue=0),),
        popup=PopupState(menu=menu, fetched_at_dist=12, fetched_turn=2),
        last_actions=(
            ActionRecord("walk_to", {"x": 112, "y": 102}, "arrived",
                         "at (111,102), 1 tile from (112,102)", 2),
            ActionRecord("popup_select", {"serial": BANKER_SERIAL, "index": 1}, "done",
                         "selected [1] Open Bankbox on 0x2001. bank box 0x0A01 open (0 items)", 3),
            ActionRecord("pick_up", {"serial": GOLD_SERIAL}, "done",
                         "lifted 0x00000800 gold x250 onto your cursor", 4),
        ),
    )


# --- whole-report snapshots ------------------------------------------------------


def test_bank_world_report_snapshot(bank_world):
    """Scenario M's opening state, rendered in full. This is what the model wakes up to."""
    assert_snapshot("bank_world_report.txt", SituationReport.render(snapshot_of(bank_world())))


def test_open_bank_report_snapshot():
    """Mid-trip: box open, gold on the cursor, a menu fetched at range, a journal line."""
    assert_snapshot("bank_open_report.txt", SituationReport.render(open_bank_snapshot()))


# --- classification by container chain (§6, §D18) --------------------------------


def test_gold_is_classified_by_container_not_distance(bank_world):
    """A container's item carries gump coordinates in `distance` — the report must ignore it.

    `ItemView.distance` for something inside a backpack is not a distance at all
    (`agent.rs:1127-1140`), and a report that ranged off it would put the gold you are
    carrying "12 tiles away". Chain says backpack; nothing else gets a say.
    """
    body = bank_world()
    body.items[GOLD_SERIAL].distance = 99
    text = SituationReport.render(snapshot_of(body))
    assert f"[your backpack 0x{PACK_SERIAL:08X}] (container, worn on you)" in text
    backpack_line = text.split("\n")[text.split("\n").index(
        f"[your backpack 0x{PACK_SERIAL:08X}] (container, worn on you)") + 1]
    assert backpack_line == f"  0x{GOLD_SERIAL:08X} gold x250"
    assert "dist 99" not in text and "99" not in backpack_line


def test_ground_item_within_three_is_ground_and_carries_distance(bank_world):
    body = bank_world()
    body.items[0x0900] = ItemView(serial=0x0900, graphic=GOLD_GRAPHIC, amount=5,
                                  pos=Position(102, 100, 0), container=None, distance=0, layer=0)
    text = SituationReport.render(snapshot_of(body))
    assert "[ground within 3]\n  0x00000900 gold x5  at (102,100)  dist 2" in text


def test_loose_item_beyond_three_falls_to_other(bank_world):
    """Not on the ground list, not silently dropped — counted where a reader can see it."""
    body = bank_world()
    body.items[0x0901] = ItemView(serial=0x0901, graphic=GOLD_GRAPHIC, amount=5,
                                  pos=Position(108, 100, 0), container=None, distance=0, layer=0)
    text = SituationReport.render(snapshot_of(body))
    assert "[ground within 3] (none)" in text
    assert "  1 item loose further than 3 tiles" in text


def test_someone_elses_equipment_is_counted_under_other(bank_world):
    """A neighbour's backpack shares our layer and must never join our sections (§D18)."""
    body = bank_world()
    body.items[0x0501] = ItemView(serial=0x0501, graphic=0x0E75, amount=1, pos=Position(),
                                  container=BANKER_SERIAL, layer=0x15, distance=0)
    body.items[0x0502] = ItemView(serial=0x0502, graphic=GOLD_GRAPHIC, amount=9999,
                                  pos=Position(), container=0x0501, layer=0, distance=0)
    text = SituationReport.render(snapshot_of(body))
    assert f"  2 items inside/worn by 0x{BANKER_SERIAL:08X}" in text
    assert "9999" not in text
    assert f"[your backpack 0x{PACK_SERIAL:08X}]" in text


def test_worn_item_and_its_contents_render_under_worn(bank_world):
    body = bank_world()
    body.items[0x0601] = ItemView(serial=0x0601, graphic=0x0E76, amount=1, pos=Position(),
                                  container=PLAYER_SERIAL, layer=0x0C, distance=0)
    body.items[0x0602] = ItemView(serial=0x0602, graphic=GOLD_GRAPHIC, amount=3, pos=Position(),
                                  container=0x0601, layer=0, distance=0)
    text = SituationReport.render(snapshot_of(body))
    assert "[worn]\n  0x00000601 bag (container) (worn on waist)\n    0x00000602 gold x3" in text
    assert "[other]" not in text


def test_container_cap_collapses_same_graphic_and_says_how_much_it_hid(bank_world):
    """Over the cap, stacks merge by graphic; the total survives and the count is stated."""
    body = bank_world(gold=0)
    for n in range(20):
        body.items[0x1000 + n] = ItemView(serial=0x1000 + n, graphic=GOLD_GRAPHIC, amount=10,
                                          pos=Position(), container=PACK_SERIAL, layer=0,
                                          distance=0)
    text = SituationReport.render(snapshot_of(body))
    assert "  0x00001000 gold x200 (20 stacks)" in text


# --- serials, notoriety, labels ---------------------------------------------------


def test_serials_are_fixed_width_hex(bank_world):
    text = SituationReport.render(snapshot_of(bank_world()))
    assert "(0x00000001)" in text and "0x00000800 gold x250" in text
    assert "0x2001 " not in text  # short forms belong in the map legend, not in item lines


def test_banker_notoriety_seven_reads_invulnerable(bank_world):
    assert notoriety_name(7) == "invulnerable"
    assert "invulnerable" in SituationReport.render(snapshot_of(bank_world()))


def test_popup_labels_resolve_from_the_real_cliloc_table():
    """`Cliloc.enu` is read with the id **exactly as it arrived** — no +3,000,000 (§D16)."""
    pytest.importorskip("pathlib")
    if cliloc_name(BANK_CLILOC).startswith("#"):
        pytest.skip("Cliloc.enu not installed on this machine")
    assert cliloc_name(BANK_CLILOC) == "Open Bankbox"
    text = SituationReport.render(open_bank_snapshot())
    assert "[0] Open Paperdoll  [1] Open Bankbox  [2] Buy (disabled)  [3] Sell (disabled)" in text


def test_missing_cliloc_table_falls_back_to_the_raw_id():
    """RUNS.md checklist (f): a `#3006105` in a report means a missing table, not a bad model."""
    assert cliloc_name(BANK_CLILOC, path="/nonexistent/Cliloc.enu") == f"#{BANK_CLILOC}"


# --- bank box states, cursor, journal, actions ------------------------------------


def test_bank_box_not_visible_before_any_banker_opened_it(bank_world):
    assert "[bank box] not visible" in SituationReport.render(snapshot_of(bank_world()))


def test_bank_box_visible_but_never_opened(bank_world):
    body = bank_world()
    body.items[BOX_SERIAL] = ItemView(serial=BOX_SERIAL, graphic=BANKBOX_GRAPHIC, amount=1,
                                      pos=Position(), container=PLAYER_SERIAL,
                                      layer=BANKBOX_LAYER, distance=0)
    text = SituationReport.render(snapshot_of(body))
    assert f"[bank box] 0x{BOX_SERIAL:08X} visible but never opened" in text


def test_bank_box_closed_by_walking_says_drops_will_bounce(bank_world):
    """§D4: the box stays in the observation after it closes, so only this line tells you."""
    body = bank_world()
    body.items[BOX_SERIAL] = ItemView(serial=BOX_SERIAL, graphic=BANKBOX_GRAPHIC, amount=1,
                                      pos=Position(), container=PLAYER_SERIAL,
                                      layer=BANKBOX_LAYER, distance=0)
    snap = snapshot_of(body, bank=BankState(box_serial=BOX_SERIAL, opened_turn=3, item_count=0,
                                            closed_reason="walked"))
    text = SituationReport.render(snap)
    assert "visible but CLOSED since you walked (drops will bounce; re-open it)" in text


def test_open_bank_box_reports_item_count_and_how_long_ago(bank_world):
    text = SituationReport.render(open_bank_snapshot())
    assert "open (0 items), opened 1 action ago, you have not moved since" in text


def test_held_item_line_names_the_ways_out_of_the_cursor():
    text = SituationReport.render(open_bank_snapshot())
    assert ("[in hand] 0x00000800 gold x250 (lifted; drop_into <container> or drop_at x,y)"
            in text)


def test_journal_and_last_actions_render():
    text = SituationReport.render(open_bank_snapshot())
    assert "[journal since your last tool result]\n  Anima: Bank container has 0 items, 0 stones" in text
    assert "  pick_up(0x800) → lifted 0x00000800 gold x250 onto your cursor" in text


def test_journal_over_the_cap_says_how_many_it_hid(bank_world):
    entries = tuple(JournalEntry(serial=1, name="Anima", text=f"line {i}", msg_type=0, hue=0)
                    for i in range(20))
    text = SituationReport.render(snapshot_of(bank_world(), journal=entries))
    assert "  Anima: line 11" in text and "  Anima: line 12" not in text
    assert "  (+8 more)" in text


# --- deltas ----------------------------------------------------------------------


def test_new_and_gone_items_get_delta_lead_ins(bank_world):
    """`+ `/`- ` occupy the same two columns as the indent, so a delta never reflows a line."""
    before_body = bank_world()
    before = snapshot_of(before_body)
    after_body = bank_world(gold=0)
    after_body.items[0x0810] = ItemView(serial=0x0810, graphic=GOLD_GRAPHIC, amount=100,
                                        pos=Position(), container=PACK_SERIAL, layer=0,
                                        distance=0)
    text = SituationReport.render(snapshot_of(after_body), prev=before)
    assert "+ 0x00000810 gold x100" in text
    assert "- 0x00000800 gold x250 (no longer here)" in text
    assert "  0x00002001" in text  # unchanged lines keep the plain indent


def test_no_prev_snapshot_means_no_delta_marks(bank_world):
    text = SituationReport.render(snapshot_of(bank_world()))
    assert "+ " not in text and "- 0x" not in text


# --- map -------------------------------------------------------------------------


def test_map_shows_the_wall_the_player_and_a_mobile():
    """The r=6 window around (100,100): the wall at x=105 is 5 columns right of centre."""
    body = make_bank_world(banker_at=(103, 103))
    obs = body.observe()
    block = render_map(obs.terrain, obs.player.pos, obs.mobiles).split("\n")
    assert block[0] == "[map r=6] (@=you  #=blocked  .=open  B=0x2001)"
    rows = [line[2:] for line in block[1:]]
    assert len(rows) == 13 and all(len(r) == 13 for r in rows)
    assert rows[6][6] == "@"                       # centre tile is the player
    assert rows[9][9] == "B"                       # (103,103): 3 right, 3 down
    for y in range(98, 107):                       # the wall, y 98..106 at x=105
        assert rows[y - 94][11] == "#", y
    assert rows[3][11] == "."                      # y=97, just north of the wall's tip


def test_map_says_so_when_there_is_no_terrain():
    """No terrain is not no walls (§D20) — the line has to admit which one this is."""
    body = make_bank_world()
    obs = body.observe()
    text = render_map(None, obs.player.pos, obs.mobiles)
    assert text.startswith("[map] not available")


def test_describe_blocked_run_names_the_whole_wall():
    """Interior view: the whole run is inside the window, so its ends are known."""
    body = make_bank_world(player_at=(102, 102))
    obs = body.observe()
    assert describe_blocked_run(obs.terrain, (105, 100)) == "wall runs (105,98)–(105,106)"


def test_describe_blocked_run_admits_when_the_wall_leaves_the_window():
    """From (100,100) the wall's south end sits on the window edge — we cannot see it end."""
    body = make_bank_world()
    obs = body.observe()
    assert describe_blocked_run(obs.terrain, (105, 100)) == (
        "wall runs (105,98)–(105,106) and continues past the edge of the map")


def test_describe_blocked_run_is_empty_for_an_open_tile():
    body = make_bank_world()
    obs = body.observe()
    assert describe_blocked_run(obs.terrain, (104, 100)) == ""


def test_empty_container_says_it_is_empty():
    """An empty backpack must say so: a heading with nothing under it reads as truncation."""
    text = SituationReport.render(open_bank_snapshot())
    assert "[your backpack 0x00000401] (container, worn on you)\n  (empty)" in text


def test_whitelisted_obs_is_exactly_the_keys_the_report_reads(bank_world):
    """§6's whitelist, machine-readable: what the log keeps is what the model was shown."""
    obs = bank_world().observe()
    kept = whitelisted_obs(obs)
    assert set(kept) == set(OBS_KEYS)
    assert "skills" not in kept and "waypoints" not in kept
    assert kept["items"] is obs.items and kept["terrain"] is obs.terrain

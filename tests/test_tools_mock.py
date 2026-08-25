"""The eleven tools, through the real ToolRunner, against the real mock (POC-IMPL §11).

`tests/test_activities.py` proves the body layer reads the world correctly. This file
proves the *tool* layer: the schemas the model is handed, the serial check that happens
before anything is sent, the `ok` flag, and the exact result text — assembled the way a
run assembles them, with the real judge and the real situation report attached.

The distinction that matters most here is `ok`. A wall, a bounce, a timeout and a
refusal are all things that *happened*; only a schema violation or a dead body is an
error. Get that wrong and the model learns that the world malfunctioning and the world
saying no are the same event (§7).
"""

from __future__ import annotations

import functools
import json

import jsonschema
import pytest

from anima_agent import judge
from anima_agent.anima2.constants import GOLD_GRAPHIC
from anima_agent.anima2.contract import ItemView, Position
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.scenarios.mock_bank import (
    BANKER_SERIAL,
    BOX_SERIAL,
    GOLD_SERIAL,
    STARTING_GOLD,
    make_world,
)
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.spec import to_anthropic_tool, to_openai_tool
from anima_agent.tools.v0 import TOOL_NAMES, TOOLS_V0, by_name, make_report_fn

BANKER = "0x00002001"
GOLD = "0x00000800"
PACK = "0x00000401"
BOX = "0x00000A01"


@pytest.fixture
def bench(tmp_path):
    """`runner, loop, body, log = bench(...)` — one assembled tool layer per test.

    `setup=fn` runs against the body BEFORE the loop starts, and may return a wrapper
    to drive it with. Anything staged after that is a race: the loop observes flat out
    at `tick_s=0`, so a test that adds an item and dispatches on the next line may
    dispatch against a snapshot that predates it.
    """
    loops: list[BodyLoop] = []

    def make(setup=None, **world):
        body = make_world(**world)
        driven = body
        if setup is not None:
            driven = setup(body) or body
        loop = BodyLoop(SensedBody(driven, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"mock_bank-{len(loops):02d}")
        runner = ToolRunner(
            loop, TOOLS_V0, log,
            functools.partial(judge.bank_deposit, min_gold=STARTING_GOLD),
            make_report_fn(loop))
        return runner, loop, body, log

    yield make
    for loop in loops:
        loop.stop(5)


def head(result) -> str:
    """The tool's own line — everything before the situation report."""
    return (result.text or "").split("\n\n")[0]


def first_line(result) -> str:
    return head(result).split("\n")[0]


def report(result) -> str:
    parts = (result.text or "").split("\n\n", 1)
    return parts[1] if len(parts) == 2 else ""


def open_the_box(runner) -> None:
    runner.dispatch("popup_request", {"serial": BANKER})
    assert runner.dispatch("popup_select", {"serial": BANKER, "index": 1}).ok


# --- the vocabulary itself ---------------------------------------------------------


def test_there_are_eleven_and_the_count_is_never_written_down():
    """§D8: the SDK's `allowed_tools` is asserted against `len(TOOLS_V0)`. A hard-coded
    count would drift from the list and the assertion would be the thing that lied."""
    assert len(TOOLS_V0) == 11
    assert TOOL_NAMES == (
        "look", "walk_to", "walk", "say", "use", "popup_request", "popup_select",
        "pick_up", "drop_into", "drop_at", "wait")
    assert len(set(TOOL_NAMES)) == len(TOOL_NAMES)


@pytest.mark.parametrize("spec", TOOLS_V0, ids=lambda s: s.name)
def test_every_schema_is_valid_and_strict(spec):
    """Strict on both provider paths: every property required, nothing extra taken."""
    jsonschema.Draft202012Validator.check_schema(spec.input_schema)
    schema = spec.input_schema
    assert schema["additionalProperties"] is False
    assert sorted(schema["required"]) == sorted(schema["properties"])
    assert spec.description and len(spec.description) > 40
    # Both adapters must accept it without a per-tool wrapper.
    assert to_openai_tool(spec)["function"]["parameters"] is schema
    assert to_anthropic_tool(spec)["input_schema"] is schema


def test_the_descriptions_carry_the_interface_facts_the_arguments_imply():
    """§D27: the model wastes turns rediscovering what the harness already knew."""
    walk = by_name("walk").description
    assert "0=N" in walk and "2=E (x+1)" in walk and "7=NW" in walk
    assert "WHOLE" in by_name("pick_up").description
    use = by_name("use").description
    assert "Double-click an ITEM" in use
    assert "popup_request or say" in use, "NPCs do not answer a double-click"
    assert "12 tiles" in by_name("say").description


def test_serials_travel_as_strings_so_hex_and_decimal_both_work(bench):
    """§D19: the report prints `0x00000800` and the model copies it verbatim. Decimal
    still parses, because refusing it would be a trap with no upside."""
    runner, _, _, _ = bench()
    assert runner.dispatch("pick_up", {"serial": GOLD, "amount": None}).ok
    runner.dispatch("drop_at", {"x": None, "y": None, "serial": None})
    decimal = runner.dispatch("pick_up", {"serial": str(GOLD_SERIAL), "amount": None})
    assert decimal.ok and "lifted" in first_line(decimal)


# --- look -----------------------------------------------------------------------------


def test_look_returns_the_report_and_nothing_above_it(bench):
    runner, _, _, _ = bench()
    result = runner.dispatch("look", {})
    assert result.ok and result.outcome.kind == "done"
    assert result.text.startswith("[you] Anima (0x00000001)")
    assert "[bank box] not visible" in result.text


def test_look_names_a_stranger_once(bench):
    """§D15: `MobileIncoming` carries no name on this shard. A click is a packet, so
    exactly one per serial per episode."""
    def strip_names(body):
        body.mobiles[BANKER_SERIAL].name = ""

    runner, _, _, _ = bench(setup=strip_names, banker_at=(105, 100), wall=None)
    first = runner.dispatch("look", {})
    assert first.data["named"] == [BANKER_SERIAL]
    assert runner.dispatch("look", {}).data["named"] == []


# --- walk_to ---------------------------------------------------------------------------


def test_walk_to_goes_round_the_wall(bench):
    runner, _, _, _ = bench()
    result = runner.dispatch("walk_to", {"x": 118, "y": 104, "reach": None})
    assert result.ok and result.outcome.kind == "arrived"
    assert first_line(result) == (
        f"arrived: at (116,102), 2 tiles from (118,104) "
        f"(that tile is occupied by {BANKER})")


def test_reach_one_walks_the_last_tile(bench):
    runner, _, _, _ = bench()
    result = runner.dispatch("walk_to", {"x": 118, "y": 104, "reach": 1})
    assert result.outcome.kind == "arrived" and result.data["dist"] <= 1


def test_a_walled_in_destination_is_information_not_an_error(bench):
    """The whole `ok` rule in one test: nothing malfunctioned, there is just a wall."""
    walls = {(x, y) for x in range(107, 114) for y in range(97, 104)
             if max(abs(x - 110), abs(y - 100)) == 3}
    runner, _, _, _ = bench(wall=walls)
    result = runner.dispatch("walk_to", {"x": 110, "y": 100, "reach": None})
    assert result.ok is True, "blocked is a fact about the world, not a failure"
    assert result.outcome.kind == "blocked"
    assert "is blocked" in first_line(result) and "wall runs" in first_line(result)
    assert "see [map]" in first_line(result)
    assert "[map r=6]" in report(result), "and the map it points at is right there"


def test_a_journal_line_from_the_walk_reaches_the_next_report(bench):
    """§D6: the loop observes throughout, so nothing said during a long tool is lost."""
    runner, _, body, _ = bench()
    runner.dispatch("look", {})
    body.inject_journal("Bertram", "over here")
    result = runner.dispatch("walk_to", {"x": 118, "y": 104, "reach": None})
    assert "Bertram: over here" in report(result)


# --- walk -------------------------------------------------------------------------------


def test_walk_counts_tiles(bench):
    runner, _, _, _ = bench(wall=None)
    result = runner.dispatch("walk", {"dir": 2, "steps": 3})
    assert result.ok and first_line(result) == "moved 3 tiles E: (100,100)→(103,100)"


def test_walk_into_a_wall_reports_the_tile(bench):
    runner, _, _, _ = bench(wall={(101, 100)})
    result = runner.dispatch("walk", {"dir": 2, "steps": 3})
    assert result.ok and result.outcome.kind == "blocked"
    assert first_line(result) == "moved 0: step E from (100,100) is blocked"


def test_a_direction_outside_the_table_is_a_schema_error(bench):
    """The one place `is_error` is right: the call was malformed, not answered."""
    runner, _, _, _ = bench()
    result = runner.dispatch("walk", {"dir": 9, "steps": 1})
    assert result.ok is False and result.outcome.kind == "schema_rejected"
    assert result.text.startswith("Input validation error")


def test_walking_closes_an_open_bank_box(bench):
    """§D4, from the model's side: the report says the box shut, so a later drop that
    bounces is something it was warned about."""
    runner, loop, _, _ = bench(banker_at=(110, 100), wall=None)
    open_the_box(runner)
    result = runner.dispatch("walk", {"dir": 4, "steps": 1})
    assert "CLOSED since you walked" in report(result)
    assert loop.snapshot().bank.closed_reason == "walked"


# --- say ----------------------------------------------------------------------------------


def test_say_bank_within_earshot_quotes_what_it_provoked(bench):
    runner, _, _, _ = bench(banker_at=(110, 100), wall=None)
    result = runner.dispatch("say", {"text": "bank", "mode": "normal"})
    assert result.ok and result.outcome.kind == "done"
    assert first_line(result) == ('said "bank". journal: '
                                  "Anima: Bank container has 0 items, 0 stones")


def test_say_out_of_earshot_names_a_distance_and_a_range(bench):
    """§D17: "nobody answered" and "you are too far away" are identical on the wire.
    The tool supplies the distance; it does not claim to know what a banker is."""
    runner, _, _, _ = bench()
    result = runner.dispatch("say", {"text": "bank", "mode": "normal"})
    assert result.ok and result.outcome.kind == "no_change"
    assert first_line(result) == (
        'said "bank". no keyword response within 2 ticks '
        f"(nearest mobile {BANKER} is 18 tiles away; keywords need ≤12)")


def test_say_mode_is_an_enum(bench):
    runner, _, _, _ = bench()
    assert runner.dispatch("say", {"text": "psst", "mode": "whisper"}).ok
    bad = runner.dispatch("say", {"text": "psst", "mode": "shout"})
    assert bad.ok is False and bad.outcome.kind == "schema_rejected"


# --- use -------------------------------------------------------------------------------------


def test_use_on_something_inert_says_nothing_changed(bench):
    runner, _, _, _ = bench()
    result = runner.dispatch("use", {"serial": PACK})
    assert result.ok and result.outcome.kind == "no_change"
    assert first_line(result) == "nothing observable changed"


# --- popup_request / popup_select ---------------------------------------------------------------


def test_the_menu_arrives_at_eighteen_tiles_with_three_entries_disabled(bench):
    """§D16: the menu reaches update range but the entries have their own, shorter
    ranges — which is the single most likely way a bank trip fails."""
    runner, _, _, _ = bench()
    result = runner.dispatch("popup_request", {"serial": BANKER})
    assert result.ok
    assert first_line(result) == (
        f"menu for {BANKER} (dist 18): [0] Open Paperdoll [1] Open Bankbox (disabled) "
        "[2] Buy (disabled) [3] Sell (disabled)")


def test_a_menu_beyond_update_range_says_how_far(bench):
    runner, _, _, _ = bench(banker_at=(125, 100), wall=None)
    result = runner.dispatch("popup_request", {"serial": BANKER})
    assert result.ok and result.outcome.kind == "no_change"
    assert first_line(result) == ("no menu within 5 ticks (target 25 tiles away; "
                                  "menus arrive only within ~18)")


def test_selecting_a_disabled_entry_is_refused_without_sending_it(bench):
    runner, _, body, _ = bench()
    runner.dispatch("popup_request", {"serial": BANKER})
    result = runner.dispatch("popup_select", {"serial": BANKER, "index": 1})
    assert result.ok, "a refusal is information, not an error"
    assert result.outcome.kind == "refused"
    assert first_line(result) == "refused: entry [1] is disabled (out of range)"
    assert not [a for a in body.actions if type(a).__name__ == "PopupSelect"]


def test_a_menu_fetched_before_you_moved_is_refused_as_stale(bench):
    runner, _, _, _ = bench()
    runner.dispatch("popup_request", {"serial": BANKER})
    runner.dispatch("walk", {"dir": 2, "steps": 3})
    result = runner.dispatch("popup_select", {"serial": BANKER, "index": 1})
    assert first_line(result) == (
        "refused: this menu was fetched at dist 18 where [1] was disabled — "
        "you moved; call popup_request again")


def test_a_second_select_has_no_menu_to_click(bench):
    """`lib.rs:843`: the client forgets the menu the moment it answers, so a retry
    cannot work and a model that is not told that will retry."""
    runner, _, _, _ = bench(banker_at=(110, 100), wall=None)
    runner.dispatch("popup_request", {"serial": BANKER})
    assert runner.dispatch("popup_select", {"serial": BANKER, "index": 1}).ok
    again = runner.dispatch("popup_select", {"serial": BANKER, "index": 1})
    assert first_line(again) == "refused: no open menu"


def test_an_enabled_entry_clicked_from_one_tile_too_far_fails_silently(bench):
    runner, _, _, _ = bench(banker_at=(112, 100), wall=None)
    runner.dispatch("popup_request", {"serial": BANKER})
    runner.dispatch("walk", {"dir": 6, "steps": 1})
    result = runner.dispatch("popup_select", {"serial": BANKER, "index": 1})
    assert result.ok and result.outcome.kind == "no_change"
    assert first_line(result) == ("selected [1] but no bank confirmation within "
                                  "3 ticks (dist 13; this entry needs ≤12)")


def test_opening_the_box_reports_that_it_is_now_a_drop_target(bench):
    runner, _, _, _ = bench(banker_at=(110, 100), wall=None)
    runner.dispatch("popup_request", {"serial": BANKER})
    result = runner.dispatch("popup_select", {"serial": BANKER, "index": 1})
    assert first_line(result) == (
        f"selected [1] Open Bankbox on {BANKER}. bank box {BOX} open (0 items)"
        " — container worn on you; drop target ok")
    assert "Bank container has 0 items" in head(result), "the journal rides along"


# --- pick_up ------------------------------------------------------------------------------------


def test_an_omitted_amount_lifts_the_whole_stack(bench):
    """§D2: the contract's default of 1 plus the bridge's `unwrap_or(1)` meant an
    omitted amount banked a single coin and looked like it had worked."""
    runner, loop, _, _ = bench()
    result = runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    assert first_line(result) == f"lifted {GOLD} gold x250 onto your cursor"
    assert loop.snapshot().held.amount == 250
    assert "[in hand] 0x00000800 gold x250" in report(result)


def test_a_split_names_the_serial_of_the_remainder(bench):
    runner, _, _, _ = bench()
    result = runner.dispatch("pick_up", {"serial": GOLD, "amount": 100})
    line = first_line(result)
    assert line.startswith("lifted 100 of 250: remaining 150 gold is now 0x")
    assert line.endswith(f"in backpack {PACK}")


def test_a_full_cursor_refuses_the_next_lift(bench):
    def spare_pile(body):
        body.items[0x0C01] = ItemView(serial=0x0C01, graphic=GOLD_GRAPHIC, amount=5,
                                      pos=Position(101, 100, 0), container=None,
                                      layer=0, distance=0)

    runner, _, _, _ = bench(setup=spare_pile)
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    result = runner.dispatch("pick_up", {"serial": "0x0C01", "amount": None})
    assert result.ok and result.outcome.kind == "refused"
    assert first_line(result) == (f"cursor already holds {GOLD} — "
                                  "drop_into or drop_at it first")


def test_a_pile_out_of_reach_reports_the_distance_and_the_range(bench):
    def far_pile(body):
        body.items[0x0C01] = ItemView(serial=0x0C01, graphic=GOLD_GRAPHIC, amount=5,
                                      pos=Position(105, 100, 0), container=None,
                                      layer=0, distance=0)

    runner, _, _, _ = bench(setup=far_pile, wall=None)
    result = runner.dispatch("pick_up", {"serial": "0x0C01", "amount": None})
    assert result.ok and result.outcome.kind == "no_change"
    assert first_line(result).endswith(
        "0x00000C01 is 5 tiles away (lifting needs ≤2)")


def test_an_unseen_serial_is_refused_before_anything_is_sent(bench):
    """The shard's answer to a bad serial is silence, so the model would learn nothing
    from trying. The refusal names the tool that fixes it (§7)."""
    runner, _, body, _ = bench()
    before = len(body.actions)
    result = runner.dispatch("pick_up", {"serial": "0xDEADBEEF", "amount": None})
    assert result.ok and result.outcome.kind == "refused"
    assert first_line(result) == ("unknown serial 0xDEADBEEF: "
                                  "not in current observation — call look")
    assert len(body.actions) == before


# --- drop_into ------------------------------------------------------------------------------------


def test_gold_lands_in_an_open_box_and_the_judge_agrees(bench):
    runner, loop, _, _ = bench(banker_at=(110, 100), wall=None)
    open_the_box(runner)
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    result = runner.dispatch("drop_into", {"container": BOX, "serial": None})
    assert first_line(result) == f"{GOLD} gold x250 is now in bank box {BOX}"
    assert judge.bank_deposit(loop.snapshot().obs, min_gold=250).passed


def test_a_drop_into_a_closed_box_bounces_and_explains(bench):
    """Open, walk, drop: the order that works in a naive mock and loses the gold live.
    Nothing on the wire explains it — this line is the whole explanation (§D4)."""
    runner, loop, _, _ = bench(banker_at=(110, 100), wall=None)
    open_the_box(runner)
    runner.dispatch("walk", {"dir": 4, "steps": 1})
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    result = runner.dispatch("drop_into", {"container": BOX, "serial": None})
    assert result.ok, "a bounce is information"
    assert result.outcome.kind == "bounced"
    assert first_line(result) == (
        f"bounced: {GOLD} is back in backpack {PACK} "
        "(bank box was closed — you walked after opening it; re-open it)")
    assert judge.bank_deposit(loop.snapshot().obs, min_gold=250).carried == 250


def test_a_merge_still_counts_and_clears_the_cursor(bench):
    """ServUO merges into the RESTING stack, so our serial never arrives anywhere and
    the proof has to be the container's total (§5 rule b)."""
    runner, loop, body, _ = bench(banker_at=(110, 100), wall=None)
    open_the_box(runner)
    body.items[0x0B01] = ItemView(serial=0x0B01, graphic=GOLD_GRAPHIC, amount=40,
                                  pos=Position(), container=BOX_SERIAL, layer=0,
                                  distance=0)
    # `pick_up` is several ticks of its own, so the loop has seen the resting stack
    # long before `drop_into` samples the baseline it is measured against.
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    result = runner.dispatch("drop_into", {"container": BOX, "serial": None})
    assert first_line(result) == f"{GOLD} gold x250 is now in bank box {BOX}"
    assert loop.snapshot().held is None
    assert judge.bank_deposit(loop.snapshot().obs, min_gold=290).passed


def test_drop_into_a_person_is_refused(bench):
    runner, _, _, _ = bench()
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    result = runner.dispatch("drop_into", {"container": BANKER, "serial": None})
    assert result.ok and result.outcome.kind == "refused"
    assert first_line(result) == f"refused: {BANKER} is a mobile, not a container"


def test_drop_into_accepts_the_lifted_serial_explicitly(bench):
    """The serial is still valid after the lift even though it is in no observation —
    the allowed set includes whatever is on the cursor (§D3)."""
    runner, _, _, _ = bench(banker_at=(110, 100), wall=None)
    open_the_box(runner)
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    result = runner.dispatch("drop_into", {"container": BOX, "serial": GOLD})
    assert result.ok and result.outcome.kind == "done"


def test_drop_into_with_an_empty_cursor_is_refused(bench):
    runner, _, _, _ = bench()
    result = runner.dispatch("drop_into", {"container": PACK, "serial": None})
    assert first_line(result) == "refused: your cursor is empty — pick_up something first"


# --- drop_at ------------------------------------------------------------------------------------


def test_drop_at_defaults_to_your_own_tile(bench):
    runner, _, _, _ = bench()
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    result = runner.dispatch("drop_at", {"x": None, "y": None, "serial": None})
    assert first_line(result) == f"{GOLD} gold x250 is now on the ground at (100,100)"
    assert "[ground within 3]" in report(result)


def test_drop_at_out_of_reach_is_refused_with_the_range(bench):
    runner, _, _, _ = bench()
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    result = runner.dispatch("drop_at", {"x": 105, "y": 100, "serial": None})
    assert result.ok and result.outcome.kind == "refused"
    assert first_line(result) == ("refused: (105,100) is 5 tiles away "
                                  "(ground drops need ≤2)")


# --- wait ------------------------------------------------------------------------------------------


class Late:
    """Makes the bank box appear on the Nth observation.

    Hooked to the observation count rather than to a timer: the loop runs flat out, so
    "change the world while the tool is waiting" from the test thread is a race, and
    counting frames makes it a fact.
    """

    def __init__(self, inner, on: int = 3):
        self.inner = inner
        self.on = on
        self.n = 0

    def observe(self):
        self.n += 1
        if self.n == self.on:
            self.inner.items[BOX_SERIAL] = ItemView(
                serial=BOX_SERIAL, graphic=0x0E7C, amount=1, pos=Position(),
                container=self.inner.player.serial, layer=0x1D, distance=0)
        return self.inner.observe()

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_wait_summarises_what_arrived_while_it_waited(bench):
    runner, _, _, _ = bench(setup=Late)
    result = runner.dispatch("wait", {"seconds": 2})
    assert result.ok
    assert first_line(result) == f"waited 2s. changes: +bank box {BOX} visible"


def test_a_quiet_wait_says_so(bench):
    runner, _, _, _ = bench()
    result = runner.dispatch("wait", {"seconds": 1})
    assert result.outcome.kind == "no_change"
    assert first_line(result) == "waited 1s. no observable change"


def test_seconds_is_bounded(bench):
    runner, _, _, _ = bench()
    assert runner.dispatch("wait", {"seconds": 99}).outcome.kind == "schema_rejected"


# --- the run log -------------------------------------------------------------------------------------


def test_every_call_writes_one_row_with_the_judge_and_the_report(bench):
    """§9.4: the row holds what the model was shown and what the world was worth after,
    so a run can be read back without re-deriving either."""
    runner, _, _, log = bench(banker_at=(110, 100), wall=None)
    open_the_box(runner)
    runner.dispatch("pick_up", {"serial": GOLD, "amount": None})
    runner.dispatch("drop_into", {"container": BOX, "serial": None})

    rows = [json.loads(line) for line in log.tool_calls_path.read_text().splitlines()]
    assert [r["tool_name"] for r in rows] == [
        "popup_request", "popup_select", "pick_up", "drop_into"]
    assert [r["tool_call_idx"] for r in rows] == [0, 1, 2, 3]
    assert rows[-1]["judge_value_after"] == 250
    assert rows[-1]["judge_passed_after"] is True
    assert rows[0]["judge_passed_after"] is False
    assert rows[-1]["report_before"].startswith("[you] Anima")
    assert any("Bank container has" in json.dumps(r["journal_during"]) for r in rows)


def test_the_last_actions_section_reads_back_what_was_tried(bench):
    """§6: five slots, per TOOL. A `walk_to` sends dozens of `Walk`s and recording those
    would push out the line that says what the model actually asked for."""
    runner, _, _, _ = bench(banker_at=(110, 100), wall=None)
    runner.dispatch("look", {})
    runner.dispatch("popup_request", {"serial": BANKER})
    result = runner.dispatch("popup_select", {"serial": BANKER, "index": 1})
    actions = report(result).split("[last actions]")[1]
    assert "look() → done" in actions
    assert f"popup_request({BANKER}) → menu for {BANKER}" in actions
    assert "→ done: " not in actions, "a plain success needs no kind prefix"
    assert "arrived: arrived" not in actions, "the kind is never printed twice"


def test_an_unknown_tool_is_refused_the_way_the_sdk_refuses_it(bench):
    runner, _, _, _ = bench()
    result = runner.dispatch("teleport", {})
    assert result.ok is False and result.text == "Tool 'teleport' not found"

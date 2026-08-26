"""The eight new tools, through the real ToolRunner, against the real combat mock (§10).

`tests/test_tools_mock.py` did this for the PoC's eleven and the discipline is the
same one: every tool gets a normal path and at least two named failures, and the exact
result phrasing is asserted because the phrasing IS the interface — a model that reads
"nothing happened" where it should read "it is five tiles away" has been told a
different fact.

Two things this file exists to pin that the PoC's did not have to:

**`ok` still means the harness broke, not the world.** `killed`, `no_offer`,
`blocked`, `refused` and `timeout` are all outcomes of a day going as it went. Only a
schema violation or a dead body sets `is_error` (§7), and the parametrised test at the
bottom holds every new tool to it.

**The budget is inside the call.** Every give-up here — the approach that cannot
close, the loot run that spends its attempts, the vendor window opened four times —
comes back with a sentence and leaves nothing behind, because §1.2(d)'s lifetime-cap
defect is structurally impossible once the tool's RETURN is the reset. The tests that
matter most are therefore the ones that call the same tool twice and get further.
"""

from __future__ import annotations

import functools
import queue
import time

import jsonschema
import pytest

from anima_agent import judge
from anima_agent.anima2.constants import (
    CORPSE_GRAPHIC,
    GOLD_GRAPHIC,
    KATANA_GRAPHIC,
    PLATE_ARMOR_LAYERS,
    PLATE_LEGS_GRAPHIC,
    WEAPON_LAYER,
)
from anima_agent.anima2.contract import (
    ItemView,
    Position,
    ShopBuyEntry,
)
from anima_agent.anima2.geometry import chebyshev
from anima_agent.anima2.mock_ext import (
    ETTIN_SERIALS,
    STOCK_SERIAL_BASE,
    VENDOR_GAP,
    WARRIOR_BANDAGE_SERIAL,
    WARRIOR_GOLD_SERIAL,
    WARRIOR_HEALER_SERIAL,
    WARRIOR_PACK_SERIAL,
    WARRIOR_SERIAL,
    WARRIOR_STAND,
    WARRIOR_SWORD_SERIAL,
    WARRIOR_VENDOR_SERIAL,
)
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.spec import to_anthropic_tool, to_openai_tool
from anima_agent.tools.v1 import (
    TOOL_GROUPS,
    TOOL_NAMES_V1,
    TOOLS_V1,
    by_name,
    make_report_fn,
)
from anima_agent.tools.v0 import TOOLS_V0

ETTIN = f"0x{ETTIN_SERIALS[0]:08X}"
ETTIN2 = f"0x{ETTIN_SERIALS[1]:08X}"
VENDOR = f"0x{WARRIOR_VENDOR_SERIAL:08X}"
HEALER = f"0x{WARRIOR_HEALER_SERIAL:08X}"
SWORD = f"0x{WARRIOR_SWORD_SERIAL:08X}"
PACK = f"0x{WARRIOR_PACK_SERIAL:08X}"
BANDAGES = f"0x{WARRIOR_BANDAGE_SERIAL:08X}"

#: The eight this file is about — `TOOLS_V1` minus the PoC's eleven.
NEW_TOOLS = tuple(s for s in TOOLS_V1 if s not in TOOLS_V0)


@pytest.fixture
def bench(tmp_path, combat_world):
    """`runner, loop, body = bench(...)` — one assembled tool layer over one world.

    Same shape and same warning as `test_tools_mock.py`'s: `setup=fn` runs against the
    body BEFORE the loop starts, because the loop observes flat out at `tick_s=0` and
    anything staged afterwards is a race.
    """
    loops: list[BodyLoop] = []

    def make(setup=None, **world):
        body = combat_world(**world)
        if setup is not None:
            setup(body)
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"combat-{len(loops):02d}")
        runner = ToolRunner(
            loop, TOOLS_V1, log,
            functools.partial(judge.bank_deposit, min_gold=1),
            make_report_fn(loop))
        return runner, loop, body

    yield make
    for loop in loops:
        loop.stop(5)


def head(result) -> str:
    """The tool's own line — everything before the situation report."""
    return (result.text or "").split("\n\n")[0].split("\n")[0]


def corpse_serial(loop) -> int:
    obs = loop.snapshot().obs
    return next(i.serial for i in obs.items if i.graphic == CORPSE_GRAPHIC)


def kill_the_ettin(runner, loop, serial=ETTIN) -> str:
    """Fight one to death and hand back its corpse's serial as a hex string."""
    result = runner.dispatch("attack", {"serial": serial, "max_seconds": 120})
    assert result.outcome.kind == "killed", head(result)
    return f"0x{result.outcome.data['corpse']:08X}"


# --- the vocabulary ------------------------------------------------------------------


def test_v1_is_v0_plus_eight_and_the_count_is_never_written_down():
    """§4: nineteen, and `len(TOOLS_V1)` is the only place that number exists —
    the SDK asserts `allowed_tools` against it, so a hard-coded copy would make the
    assertion the thing that lied (§D8)."""
    assert len(TOOLS_V1) == len(TOOLS_V0) + len(NEW_TOOLS)
    assert TOOLS_V1[:len(TOOLS_V0)] == TOOLS_V0, "the eleven are untouched and first"
    assert len(set(TOOL_NAMES_V1)) == len(TOOL_NAMES_V1)
    assert tuple(s.name for s in NEW_TOOLS) == (
        "war_mode", "attack", "loot", "equip", "target", "vendor_buy", "vendor_sell",
        "wait_for_event")
    assert by_name("attack") is next(s for s in TOOLS_V1 if s.name == "attack")


@pytest.mark.parametrize("spec", NEW_TOOLS, ids=lambda s: s.name)
def test_every_new_schema_is_valid_and_strict(spec):
    jsonschema.Draft202012Validator.check_schema(spec.input_schema)
    schema = spec.input_schema
    assert schema["additionalProperties"] is False
    assert sorted(schema["required"]) == sorted(schema["properties"])
    assert spec.description and len(spec.description) > 40
    assert to_openai_tool(spec)["function"]["parameters"] is schema
    assert to_anthropic_tool(spec)["input_schema"] is schema


def test_the_staged_groups_name_real_tools_and_cover_all_of_them():
    """§4 defines the unlock groups and Phase 1 exposes everything. They are written
    down now so that turning them on later is visibly an experiment change."""
    named = [n for group in TOOL_GROUPS.values() for n in group]
    assert sorted(named) == sorted(TOOL_NAMES_V1)
    assert len(named) == len(set(named)), "a tool in two groups has no group"


# --- war_mode --------------------------------------------------------------------------


def test_war_mode_on_is_read_back_off_the_observation(bench):
    runner, loop, body = bench()
    result = runner.dispatch("war_mode", {"on": True})
    assert result.ok and result.outcome.kind == "done"
    assert head(result) == "war mode on"
    assert loop.snapshot().obs.war is True


def test_war_mode_that_changes_nothing_says_so_and_sends_nothing(bench):
    """A toggle already where you wanted it has nothing to observe, so it costs no
    packet — and the line says which of the two it was."""
    runner, loop, body = bench()
    runner.dispatch("war_mode", {"on": True})
    before = len(body.actions)
    result = runner.dispatch("war_mode", {"on": True})
    assert result.outcome.kind == "no_change"
    assert head(result) == "no change: you were already in war mode"
    assert len(body.actions) == before


def test_war_mode_off_again(bench):
    runner, loop, body = bench()
    runner.dispatch("war_mode", {"on": True})
    result = runner.dispatch("war_mode", {"on": False})
    assert head(result) == "war mode off"
    assert loop.snapshot().obs.war is False


# --- attack ----------------------------------------------------------------------------


def test_attack_draws_the_weapon_itself_and_kills_what_it_is_pointed_at(bench):
    """§1.2(e): the server does not walk you into reach and does not swing for you.
    One tool call has to do war mode, the approach and the swing, or the model spends
    its turns on a sequence whose timing is measured in seconds."""
    runner, loop, body = bench(ettins=1, pinned=True)
    assert loop.snapshot().obs.war is False
    result = runner.dispatch("attack", {"serial": ETTIN, "max_seconds": 120})
    assert result.ok, head(result)
    assert result.outcome.kind == "killed"
    assert head(result).startswith('killed: 0x00003001 "an ettin" is dead — corpse 0x')
    assert loop.snapshot().obs.war is True, "it drew the weapon on its own"


def test_attack_walks_into_reach_before_swinging(bench):
    """The prey is pinned four tiles out, so the only way this ends is on foot."""
    runner, loop, body = bench(ettins=1, pinned=True, prey_gap=4)
    start = loop.snapshot().obs.player.pos
    result = runner.dispatch("attack", {"serial": ETTIN, "max_seconds": 120})
    assert result.outcome.kind == "killed", head(result)
    now = loop.snapshot().obs.player.pos
    assert (now.x, now.y) != (start.x, start.y), "it never left the stand"


def test_attack_that_cannot_close_comes_back_blocked_with_the_tile(bench):
    """§1.2(d): the approach budget lives in the call. It says how far, which way,
    and how many times it swung from where it got stuck — and then it RETURNS, which
    is the reset anima2's lifetime cap never had."""
    def wall(body):
        x, y = WARRIOR_STAND
        for dy in (-1, 0, 1):
            body.blocked.add((x + 1, y + dy))

    runner, loop, body = bench(setup=wall, ettins=1, pinned=True, prey_gap=6)
    body.creatures[ETTIN_SERIALS[0]].pos = Position(WARRIOR_STAND[0] + 6,
                                                    WARRIOR_STAND[1], 0)
    result = runner.dispatch("attack", {"serial": ETTIN, "max_seconds": 60})
    assert result.ok and result.outcome.kind == "blocked", head(result)
    line = head(result)
    assert line.startswith('blocked: cannot close on 0x00003001 "an ettin" —')
    assert "tiles away, next step E →" in line
    assert "I swung" in line and "times from here" in line


def test_attack_refuses_an_innocent_and_names_the_standing(bench):
    """The one guardrail (§4). It is a refusal that carries the FACT — notoriety 1,
    innocent, and what attacking would make of you — and it is recorded in
    `meta.json` rather than hidden here."""
    runner, loop, body = bench()
    body.mobiles[WARRIOR_HEALER_SERIAL].pos = Position(*WARRIOR_STAND, 0)
    result = runner.dispatch("attack", {"serial": HEALER, "max_seconds": None})
    assert result.ok, "a refusal is information, not an error"
    assert result.outcome.kind == "refused"
    assert head(result) == (
        'refused: 0x00002002 "a wandering healer" is notoriety 1 (innocent) — '
        "attacking it makes you a criminal")
    assert loop.snapshot().obs.war is False, "and it did not even draw"


def test_attack_on_an_unknown_serial_is_refused_before_anything_is_sent(bench):
    runner, loop, body = bench()
    before = len(body.actions)
    result = runner.dispatch("attack", {"serial": "0x0BADBEEF", "max_seconds": None})
    assert result.ok and result.outcome.kind == "refused"
    assert head(result) == ("unknown serial 0x0BADBEEF: not in current observation — "
                            "call look")
    assert len(body.actions) == before


def test_attack_that_runs_out_of_time_reports_both_health_bars(bench):
    """A budget the model set, spent, with the two numbers the next decision needs."""
    runner, loop, body = bench(ettins=1, pinned=True, ettin_hits=4000)
    result = runner.dispatch("attack", {"serial": ETTIN, "max_seconds": 10})
    assert result.ok and result.outcome.kind == "timeout", head(result)
    line = head(result)
    assert line.startswith("timeout: still fighting after")
    assert " — target " in line and " hp, you " in line


# --- loot -------------------------------------------------------------------------------


def test_loot_opens_the_corpse_and_moves_the_gold_into_the_pack(bench):
    runner, loop, body = bench(ettins=1, pinned=True)
    corpse = kill_the_ettin(runner, loop)
    before = loop.snapshot().obs
    carried = sum(i.amount for i in before.items
                  if i.graphic == GOLD_GRAPHIC and i.container == WARRIOR_PACK_SERIAL)
    result = runner.dispatch("loot", {"corpse": corpse, "what": None})
    assert result.ok and result.outcome.kind == "done", head(result)
    assert head(result).startswith("looted ")
    assert head(result).endswith("; corpse is now empty")
    after = loop.snapshot().obs
    now = sum(i.amount for i in after.items
              if i.graphic == GOLD_GRAPHIC and i.container == WARRIOR_PACK_SERIAL)
    assert now > carried, "the coin merged into the pile the pack already had"
    assert loop.snapshot().held is None, "and the cursor is empty afterwards"


def test_loot_out_of_reach_is_refused_with_the_distance(bench):
    """It does not walk. `walk_to` does, and a tool that did both would be the
    composite §1.2 declines to build — so what it owes the model is the number."""
    runner, loop, body = bench(ettins=1, pinned=True, prey_gap=6)
    body.creatures[ETTIN_SERIALS[0]].pos = Position(WARRIOR_STAND[0] + 6,
                                                    WARRIOR_STAND[1], 0)
    corpse = kill_the_ettin(runner, loop)
    # Walk back out to where the corpse is not reachable.
    runner.dispatch("walk_to", {"x": WARRIOR_STAND[0], "y": WARRIOR_STAND[1],
                                "reach": 0})
    result = runner.dispatch("loot", {"corpse": corpse, "what": None})
    assert result.ok and result.outcome.kind == "refused", head(result)
    assert "tiles away (looting needs ≤2)" in head(result)


def test_looting_an_empty_container_says_it_opened_and_held_nothing(bench):
    """A corpse whose coin somebody already took. Not an error, and not silence."""
    runner, loop, body = bench(ettins=1, pinned=True)
    corpse = kill_the_ettin(runner, loop)
    runner.dispatch("loot", {"corpse": corpse, "what": "all"})
    result = runner.dispatch("loot", {"corpse": corpse, "what": "all"})
    assert result.ok and result.outcome.kind == "no_change"
    assert head(result) == f"no_change: {corpse} opened but held nothing"


def test_loot_that_spends_its_budget_says_call_loot_again(bench):
    """§1.2(d) as a sentence. Seven separate stacks, six attempts a call: the first
    call takes six and SAYS one is left, the second takes it. Nothing is remembered
    between them — the return is the reset."""
    def stuff(body):
        body.items[0x5100] = ItemView(serial=0x5100, graphic=CORPSE_GRAPHIC, amount=0x02,
                                      pos=Position(*WARRIOR_STAND, 0), container=None,
                                      layer=0, distance=0)
        body._opened.add(0x5100)
        for i in range(7):
            body.items[0x5200 + i] = ItemView(
                serial=0x5200 + i, graphic=GOLD_GRAPHIC, amount=10 + i,
                pos=Position(), container=0x5100, layer=0, distance=0)

    runner, loop, body = bench(setup=stuff, ettins=0)
    first = runner.dispatch("loot", {"corpse": "0x00005100", "what": "valuables"})
    assert first.ok and first.outcome.kind == "done", head(first)
    assert first.outcome.data["taken"] == 6
    assert head(first).endswith("1 item left (loot budget spent — call loot again)")

    second = runner.dispatch("loot", {"corpse": "0x00005100", "what": "valuables"})
    assert second.outcome.kind == "done", head(second)
    assert head(second).endswith("; corpse is now empty")


def test_valuables_leaves_what_it_does_not_want_and_says_which_call_takes_it(bench):
    def stuff(body):
        body.items[0x5300] = ItemView(serial=0x5300, graphic=CORPSE_GRAPHIC, amount=0x02,
                                      pos=Position(*WARRIOR_STAND, 0), container=None,
                                      layer=0, distance=0)
        body._opened.add(0x5300)
        body.items[0x5301] = ItemView(serial=0x5301, graphic=GOLD_GRAPHIC, amount=42,
                                      pos=Position(), container=0x5300, layer=0,
                                      distance=0)
        body.items[0x5302] = ItemView(serial=0x5302, graphic=0x1B76, amount=1,
                                      pos=Position(), container=0x5300, layer=0,
                                      distance=0)

    runner, loop, body = bench(setup=stuff, ettins=0)
    result = runner.dispatch("loot", {"corpse": "0x00005300", "what": "valuables"})
    assert head(result) == ('looted 42 gold from 0x00005300; 1 item left that '
                            'loot(what="valuables") does not take')
    everything = runner.dispatch("loot", {"corpse": "0x00005300", "what": "all"})
    assert head(everything).endswith("; corpse is now empty")


# --- equip -------------------------------------------------------------------------------


def test_equip_wields_a_sword_out_of_the_pack(bench):
    def stow(body):
        body.items[WARRIOR_SWORD_SERIAL].container = WARRIOR_PACK_SERIAL
        body.items[WARRIOR_SWORD_SERIAL].layer = 0

    runner, loop, body = bench(setup=stow)
    result = runner.dispatch("equip", {"serial": SWORD, "layer": None})
    assert result.ok and result.outcome.kind == "done", head(result)
    assert head(result) == "wearing 0x00000802 a katana on your right hand"
    worn = body.items[WARRIOR_SWORD_SERIAL]
    assert worn.container == WARRIOR_SERIAL and worn.layer == WEAPON_LAYER


def test_equip_stows_the_clothing_that_was_on_the_layer_and_says_so(bench):
    """`warrior.py:323-389`: a fresh character wears pants exactly where plate legs
    go, and ServUO refuses the equip rather than swapping. So the tool strips first."""
    def dress(body):
        body.items[0x5400] = ItemView(serial=0x5400, graphic=0x152E, amount=1,
                                      pos=Position(), container=WARRIOR_SERIAL,
                                      layer=PLATE_ARMOR_LAYERS[PLATE_LEGS_GRAPHIC],
                                      distance=0)
        body.items[0x5401] = ItemView(serial=0x5401, graphic=PLATE_LEGS_GRAPHIC,
                                      amount=1, pos=Position(),
                                      container=WARRIOR_PACK_SERIAL, layer=0,
                                      distance=0)

    runner, loop, body = bench(setup=dress, armoured=False)
    result = runner.dispatch("equip", {"serial": "0x00005401", "layer": None})
    assert result.ok and result.outcome.kind == "done", head(result)
    assert head(result) == (
        "wearing 0x00005401 platemail legs on your pants; 0x00005400 item 0x152E was "
        "in the way and is now in your backpack")
    assert body.items[0x5400].container == WARRIOR_PACK_SERIAL


def test_a_layer_the_server_keeps_refusing_is_abandoned_after_three_tries(bench):
    """`_MAX_EQUIP_TRIES 3` (`warrior.py:322`): an undroppable garment must not wedge
    anything. The result names the layer, what is on it, and how many tries it got —
    what to do about it is the model's."""
    def stubborn(body):
        body.items[0x5500] = ItemView(serial=0x5500, graphic=0x152E, amount=1,
                                      pos=Position(), container=WARRIOR_SERIAL,
                                      layer=PLATE_ARMOR_LAYERS[PLATE_LEGS_GRAPHIC],
                                      distance=0)
        body.items[0x5501] = ItemView(serial=0x5501, graphic=PLATE_LEGS_GRAPHIC,
                                      amount=1, pos=Position(),
                                      container=WARRIOR_PACK_SERIAL, layer=0,
                                      distance=0)
        body._equip = lambda action: None      # the server refuses this layer

    runner, loop, body = bench(setup=stubborn, armoured=False)
    result = runner.dispatch("equip", {"serial": "0x00005501", "layer": None})
    assert result.ok and result.outcome.kind == "refused", head(result)
    assert head(result) == (
        "refused: layer 0x04 (pants) is worn by 0x00005500 item 0x152E — I stowed it "
        "and retried, and the server refused again (3 tries)")
    # The body's own cursor, for the same reason the vendor tests read `body.shop_buy`:
    # `finish` stows it on the way out and there is no observe left to see that in.
    assert body.held is None, "and the piece is not stranded on the cursor"
    assert body.items[0x5501].container == WARRIOR_PACK_SERIAL


def test_equip_of_something_with_no_layer_table_asks_for_a_layer(bench):
    runner, loop, body = bench()
    result = runner.dispatch("equip", {"serial": BANDAGES, "layer": None})
    assert result.ok and result.outcome.kind == "refused"
    assert head(result) == ("refused: 0x00000801 is not a known equipment graphic — "
                            "pass layer explicitly")


def test_equipping_what_is_already_worn_changes_nothing(bench):
    runner, loop, body = bench()
    result = runner.dispatch("equip", {"serial": SWORD, "layer": None})
    assert result.outcome.kind == "no_change"
    assert head(result) == ("no change: you are already wearing 0x00000802 a katana "
                            "on your right hand")


# --- target ------------------------------------------------------------------------------


def test_target_answers_an_open_cursor(bench):
    """A bandage opens a beneficial object cursor; answering it with our own serial
    is the whole of a self-heal, and the reflexes do it the same way (§3.2)."""
    runner, loop, body = bench(hits=60)
    runner.dispatch("use", {"serial": BANDAGES})
    assert loop.snapshot().obs.pending_target is not None
    result = runner.dispatch("target", {"serial": f"0x{WARRIOR_SERIAL:08X}",
                                        "x": None, "y": None})
    assert result.ok and result.outcome.kind == "done", head(result)
    assert head(result).startswith("answered the target cursor with 0x00000001")
    assert loop.snapshot().obs.pending_target is None


def test_target_with_no_cursor_open_is_refused(bench):
    """A `TargetObject` sent into no cursor is swallowed without a word, so the model
    would have learned nothing from the attempt (§D16's rule, other packet)."""
    runner, loop, body = bench()
    before = len(body.actions)
    result = runner.dispatch("target", {"serial": SWORD, "x": None, "y": None})
    assert result.ok and result.outcome.kind == "refused"
    assert head(result) == "refused: nothing is asking you to pick a target"
    assert len(body.actions) == before


def test_target_with_neither_a_serial_nor_a_tile_is_refused(bench):
    runner, loop, body = bench(hits=60)
    runner.dispatch("use", {"serial": BANDAGES})
    result = runner.dispatch("target", {"serial": None, "x": None, "y": None})
    assert result.outcome.kind == "refused"
    assert head(result) == "refused: give a serial, or an x and a y"


# --- vendor_buy --------------------------------------------------------------------------


def at_the_shop(body):
    """Stand one tile short of the ironworker — inside `BUY_REACH`."""
    body.player.pos = Position(WARRIOR_STAND[0] + VENDOR_GAP - 1, WARRIOR_STAND[1], 0)


def test_vendor_buy_pays_for_the_goods_and_reports_the_gold_delta(bench):
    """The price comes off the OBSERVED purse, not off the entry's own number: the
    server totals the order its own way and what the model needs is what it cost."""
    runner, loop, body = bench(setup=at_the_shop, gold=1000, ettins=0)
    result = runner.dispatch("vendor_buy", {"vendor": VENDOR, "graphic": "0x0E21",
                                            "amount": 10, "max_price": None})
    assert result.ok and result.outcome.kind == "done", head(result)
    assert head(result) == ("bought 10 × bandages for 80 gold (gold 1000 → 920); "
                            "they are in your backpack")
    assert body.items[WARRIOR_BANDAGE_SERIAL].amount == 110, "one pile, not two"


def test_vendor_buy_rerolls_the_partial_window_and_finds_the_offer(bench):
    """`market.py:193`'s live defect: ~15 of 45 entries, a different 15 each opening.
    A body defect the model cannot see, so the re-roll is code (§1.2)."""
    runner, loop, body = bench(setup=at_the_shop, gold=1000, ettins=0)
    runner.dispatch("vendor_buy", {"vendor": VENDOR, "graphic": "0x0E21",
                                   "amount": 1, "max_price": None})
    assert body.vendors[WARRIOR_VENDOR_SERIAL].opens >= 1
    # Read the body's own field, not the observation: `finish` sends the close on the
    # way out of the activity and the loop has not observed again by the time the
    # tool result is in our hands.
    assert body.shop_buy is None, "every path closes the window"


def test_a_vendor_that_never_shows_the_offer_says_how_hard_it_looked(bench):
    """Four openings and the count of entries seen — which is exactly the evidence
    the model needs to decide whether to come back. `VENDOR_DRY_BACKOFF` is NOT
    vendored (§1.2): the standing-down is the model's decision, not a rule."""
    stock = [ShopBuyEntry(price=10 + i, name=f"item {i}",
                          serial=STOCK_SERIAL_BASE + i, graphic=0x1B00 + i, amount=1)
             for i in range(45)]
    runner, loop, body = bench(setup=at_the_shop, gold=1000, ettins=0, stock=stock)
    result = runner.dispatch("vendor_buy", {"vendor": VENDOR, "graphic": "0x0E21",
                                            "amount": 1, "max_price": None})
    assert result.ok and result.outcome.kind == "no_offer", head(result)
    assert head(result) == (
        "no_offer: this vendor's window showed 60 entries across 4 openings and never "
        "a 0x0E21 — it may not stock it")
    assert body.vendors[WARRIOR_VENDOR_SERIAL].opens == 4
    assert body.shop_buy is None, "even the give-up path closes the window"


def test_vendor_buy_out_of_reach_is_refused_with_the_distance(bench):
    runner, loop, body = bench(ettins=0)
    result = runner.dispatch("vendor_buy", {"vendor": VENDOR, "graphic": "0x0E21",
                                            "amount": 1, "max_price": None})
    assert result.ok and result.outcome.kind == "refused"
    assert head(result) == ("refused: 0x00002003 is 12 tiles away (a vendor window "
                            "needs ≤2)")


def test_an_order_it_cannot_pay_for_changes_nothing_and_says_the_purse(bench):
    """`BaseVendor.OnBuyItems` refuses the whole order and sends nothing back. Without
    the purse in the line, "not enough gold" and "the vendor is broken" read alike."""
    runner, loop, body = bench(setup=at_the_shop, gold=5, ettins=0)
    result = runner.dispatch("vendor_buy", {"vendor": VENDOR, "graphic": "0x0E21",
                                            "amount": 50, "max_price": None})
    assert result.ok and result.outcome.kind == "no_change", head(result)
    assert head(result) == (
        "no_change: the order for 50 × bandages at 8 gold each (400 in all) changed "
        "nothing — you have 5 gold in your pack")
    assert body.items[WARRIOR_GOLD_SERIAL].amount == 5


def test_max_price_refuses_rather_than_overpaying(bench):
    runner, loop, body = bench(setup=at_the_shop, gold=1000, ettins=0)
    result = runner.dispatch("vendor_buy", {"vendor": VENDOR, "graphic": "0x0E21",
                                            "amount": 1, "max_price": 2})
    assert result.ok and result.outcome.kind == "refused", head(result)
    assert head(result) == ("refused: this vendor wants 8 gold each for 0x0E21 and "
                            "your max_price is 2")
    assert body.items[WARRIOR_GOLD_SERIAL].amount == 1000


# --- vendor_sell -------------------------------------------------------------------------


def buying_ironworker(body):
    """Give the shop a buy list and stand next to it."""
    at_the_shop(body)
    body.vendors[WARRIOR_VENDOR_SERIAL].buys = {KATANA_GRAPHIC: 30}


def test_vendor_sell_hands_over_the_goods_and_reports_the_gold_delta(bench):
    def stage(body):
        buying_ironworker(body)
        body.items[WARRIOR_SWORD_SERIAL].container = WARRIOR_PACK_SERIAL
        body.items[WARRIOR_SWORD_SERIAL].layer = 0

    runner, loop, body = bench(setup=stage, gold=50, ettins=0)
    result = runner.dispatch("vendor_sell", {"vendor": VENDOR, "serial": SWORD,
                                             "graphic": None, "amount": None})
    assert result.ok and result.outcome.kind == "done", head(result)
    assert head(result) == "sold 1 × a katana for 30 gold (gold 50 → 80)"
    assert WARRIOR_SWORD_SERIAL not in body.items


def test_a_vendor_that_does_not_deal_in_it_says_no_offer_once(bench):
    """A SELL window is rebuilt from the pack every opening (`mock_body.MockVendor`),
    so re-opening it cannot change the answer — which is why this side does not
    re-roll and the BUY side does."""
    runner, loop, body = bench(setup=buying_ironworker, gold=50, ettins=0)
    result = runner.dispatch("vendor_sell", {"vendor": VENDOR, "serial": BANDAGES,
                                             "graphic": None, "amount": None})
    assert result.ok and result.outcome.kind == "no_offer", head(result)
    assert head(result).startswith("no_offer: this vendor does not buy 0x00000801")
    assert body.vendors[WARRIOR_VENDOR_SERIAL].opens == 0, "no BUY window was rolled"


def test_a_vendor_with_no_sell_entry_at_all_says_it_buys_nothing(bench):
    """`BaseVendor.AddCustomContextEntries` only adds Sell for a vendor with an
    active buy list, so a shop that buys nothing genuinely has no entry to click."""
    runner, loop, body = bench(setup=at_the_shop, gold=50, ettins=0)
    result = runner.dispatch("vendor_sell", {"vendor": VENDOR, "serial": BANDAGES,
                                             "graphic": None, "amount": None})
    assert result.ok and result.outcome.kind == "no_offer", head(result)
    assert "menu has no" in head(result) and "entry" in head(result)


def test_vendor_sell_with_nothing_named_is_refused(bench):
    runner, loop, body = bench(setup=buying_ironworker, ettins=0)
    result = runner.dispatch("vendor_sell", {"vendor": VENDOR, "serial": None,
                                             "graphic": None, "amount": None})
    assert result.outcome.kind == "refused"
    assert head(result) == "refused: name what to sell — a serial, or a graphic"


# --- wait_for_event ----------------------------------------------------------------------


def test_wait_for_event_that_times_out_says_nothing_happened(bench):
    runner, loop, body = bench(ettins=0)
    result = runner.dispatch("wait_for_event", {"seconds": 3, "kinds": None})
    assert result.ok and result.outcome.kind == "no_change", head(result)
    assert head(result).startswith("waited 3s. nothing happened. changes:")


def test_wait_for_event_comes_back_early_when_the_ettin_lands_a_blow(bench):
    """The cost lever (§2.2). An unpinned creature closes and swings; the wait ends on
    the blow rather than on the clock, and the line carries the two numbers that
    decide what happens next."""
    runner, loop, body = bench(ettins=1, pinned=False)
    result = runner.dispatch("wait_for_event", {"seconds": 60, "kinds": ["damage"]})
    assert result.ok and result.outcome.kind == "done", head(result)
    line = head(result)
    assert line.startswith("woke after ") and ": damage — you took " in line
    assert result.outcome.data["waited"] < 150, "it waited the whole minute out"


def test_wait_for_event_wakes_on_a_journal_line(bench):
    """A bandage takes nine seconds and then SAYS something (`Bandage.cs`'s result
    cliloc). Waiting for the line is the cheap way to find out it landed, and it is
    why the tool exists: the alternative is `look` every second for nine seconds.

    The line has to arrive DURING the wait. Injecting one beforehand is a race the
    loop wins — it observes flat out at `tick_s=0`, so the line is already in the
    journal ring before the wait starts and there is no delta to wake on.
    """
    runner, loop, body = bench(ettins=0, hits=60)
    runner.dispatch("use", {"serial": BANDAGES})
    runner.dispatch("target", {"serial": f"0x{WARRIOR_SERIAL:08X}", "x": None,
                               "y": None})
    result = runner.dispatch("wait_for_event", {"seconds": 60, "kinds": ["journal"]})
    assert result.outcome.kind == "done", head(result)
    assert head(result).startswith("woke after ")
    assert ": journal — Anima: You finish applying the bandages." in head(result)
    assert loop.snapshot().obs.player.hits > 60, "and the wound actually closed"


def test_a_kind_it_was_not_asked_for_does_not_wake_it(bench):
    """`kinds` is a filter, not a hint. A wait for `corpse` that woke on a journal
    line would make the argument a lie and the cost model with it."""
    runner, loop, body = bench(ettins=0)
    body.inject_journal("Bertram", "good day to you")
    result = runner.dispatch("wait_for_event", {"seconds": 2, "kinds": ["corpse"]})
    assert result.outcome.kind == "no_change", head(result)


def test_a_reflex_taking_the_body_ends_the_wait_whatever_kinds_said(bench):
    """§2.4 rule 1, through P1-B's fan-out. The model is about to be handed a body it
    did not move, and `wait_for_event` is the one tool that would otherwise sit
    through the whole of it."""
    runner, loop, body = bench(ettins=0)
    published = queue.Queue()

    real_subscribe = loop.subscribe

    def subscribe(*a, **kw):
        q = real_subscribe(*a, **kw)
        published.put(q)
        return q

    loop.subscribe = subscribe
    import threading

    def fire():
        q = published.get(timeout=5)
        loop.publish("reflex_taken", {"reflex": "survive",
                                      "reason": "hp 39/150, 3 hostiles within 6"})
        assert q is not None

    threading.Thread(target=fire, daemon=True).start()
    result = runner.dispatch("wait_for_event", {"seconds": 60, "kinds": ["corpse"]})
    assert result.ok, "an interruption is information, not an error"
    assert result.outcome.kind == "interrupted"
    assert head(result) == ("interrupted: survive took the body — hp 39/150, "
                            "3 hostiles within 6")


def test_the_subscription_is_closed_on_the_way_out(bench):
    """A queue left registered goes on collecting a day's events for a tool that
    answered long ago, and `publish` copies into every one of them (§2.2).

    Counted as a DELTA against whatever the loop already had open, because the
    controller holds a subscription of its own for the whole run and this test is not
    about that one.
    """
    runner, loop, body = bench(ettins=0)
    baseline = len(loop._subscribers)
    for _ in range(3):
        runner.dispatch("wait_for_event", {"seconds": 1, "kinds": None})
        assert len(loop._subscribers) == baseline


# --- the rule that runs through all of them ------------------------------------------------


@pytest.mark.parametrize("name,args", [
    ("war_mode", {"on": "yes"}),
    ("attack", {"serial": "not-a-serial", "max_seconds": None}),
    ("attack", {"serial": ETTIN, "max_seconds": 900}),
    ("loot", {"corpse": ETTIN, "what": "some"}),
    ("equip", {"serial": SWORD}),
    ("vendor_buy", {"vendor": VENDOR, "graphic": "bandages", "amount": 1,
                    "max_price": None}),
    ("wait_for_event", {"seconds": 0, "kinds": None}),
    ("wait_for_event", {"seconds": 5, "kinds": ["everything"]}),
])
def test_a_schema_violation_is_the_only_thing_that_sets_is_error(bench, name, args):
    """§7: `blocked`, `refused`, `timeout`, `no_offer` and `killed` are all things
    that HAPPENED. Marking one as an error would teach the model that a wall and a
    malfunction are the same event."""
    runner, loop, body = bench(ettins=1)
    result = runner.dispatch(name, args)
    assert not result.ok
    assert result.outcome.kind == "schema_rejected"


def test_no_world_outcome_is_ever_an_error(bench):
    """The other half: a whole run of things going wrong, and not one `is_error`."""
    runner, loop, body = bench(ettins=1, pinned=True)
    results = [
        runner.dispatch("attack", {"serial": HEALER, "max_seconds": None}),
        runner.dispatch("loot", {"corpse": "0x0BADBEEF", "what": None}),
        runner.dispatch("equip", {"serial": BANDAGES, "layer": None}),
        runner.dispatch("target", {"serial": SWORD, "x": None, "y": None}),
        runner.dispatch("vendor_buy", {"vendor": VENDOR, "graphic": "0x0E21",
                                       "amount": 1, "max_price": None}),
    ]
    assert all(r.ok for r in results), [head(r) for r in results]
    assert {r.outcome.kind for r in results} == {"refused"}


# --- D8: the serial the report showed died in the four hundred milliseconds since ---------
#
# `RUNS.md:1457`, registered on B1 day 2 and left alone until the benchmark was over.
# PHASE2-IMPL §7.6 is where it gets paid, and the fix is in the shared helper
# (`tools/v0.py::_serial`) rather than in `attack`, because every tool that takes a
# serial has the same hole.


def test_attacking_something_that_just_died_says_so_and_names_its_corpse(bench):
    """D8. `mobiles` no longer has it and `corpse_of` does — that is not "unknown".

    `no_change` rather than `refused`, and the distinction is not cosmetic. `refused`
    means the world said no and sends the model back to `look` for a fact the
    observation is already carrying; `no_change` means it is already so. It also keeps
    `scripts/classify.py`'s check (a) quiet, correctly: (a) fires when a
    `REASONED_KINDS` result contradicts the report, and "it is dead and here is its
    corpse" is NEWER than the report rather than contrary to it (§7.6).
    """
    runner, loop, body = bench(ettins=1, pinned=True)
    corpse = kill_the_ettin(runner, loop)
    obs = loop.snapshot().obs
    assert not any(m.serial == ETTIN_SERIALS[0] for m in obs.mobiles), (
        "the premise: the thing is out of the observation")
    assert any(link.killed == ETTIN_SERIALS[0] for link in obs.corpse_of)

    result = runner.dispatch("attack", {"serial": ETTIN, "max_seconds": None})
    assert result.ok, "a fact about the world is not a harness error"
    assert result.outcome.kind == "no_change"
    item = next(i for i in obs.items if i.serial == int(corpse, 16))
    dist = chebyshev(obs.player.pos, item.pos)
    assert head(result) == (
        f"no_change: {ETTIN} is already dead — its corpse {corpse} is at "
        f"({item.pos.x},{item.pos.y}), {dist} tile{'' if dist == 1 else 's'} away")


def test_a_serial_with_no_corpse_behind_it_is_still_refused(bench):
    """The other half of D8, and the reason the repair is narrow: only a serial the
    observation can account for gets the new sentence. Everything else is what it
    always was — unknown, and `look` is the tool that fixes it."""
    runner, loop, body = bench(ettins=1, pinned=True)
    result = runner.dispatch("attack", {"serial": "0x0BADBEEF", "max_seconds": None})
    assert result.ok and result.outcome.kind == "refused"
    assert head(result) == ("unknown serial 0x0BADBEEF: not in current observation — "
                            "call look")


def test_the_corpse_has_to_still_be_there_for_the_new_sentence(bench):
    """A `corpse_of` link whose corpse has decayed out of `items` is a fact about the
    past, not a tile to walk to — so it falls back to the refusal rather than naming a
    position nobody can reach."""
    runner, loop, body = bench(ettins=1, pinned=True)
    corpse = kill_the_ettin(runner, loop)
    body.items.pop(int(corpse, 16), None)          # decayed; the link stays behind
    for _ in range(200):                           # ...and the loop has seen it go
        if not any(i.serial == int(corpse, 16) for i in loop.snapshot().obs.items):
            break
        time.sleep(0.01)
    result = runner.dispatch("attack", {"serial": ETTIN, "max_seconds": None})
    assert result.ok and result.outcome.kind == "refused"
    assert head(result).startswith(f"unknown serial {ETTIN}:")


def test_every_tool_that_takes_a_serial_gets_the_same_answer(bench):
    """The repair is in `_serial`, so `loot` and `use` say it too. That is the point of
    fixing the helper: §7.6's tape was `attack`, but nothing about the hole was."""
    runner, loop, body = bench(ettins=1, pinned=True)
    kill_the_ettin(runner, loop)
    for name, args in (("loot", {"corpse": ETTIN, "what": None}),
                       ("use", {"serial": ETTIN}),
                       ("equip", {"serial": ETTIN, "layer": None})):
        result = runner.dispatch(name, args)
        assert result.outcome.kind == "no_change", (name, head(result))
        assert "is already dead — its corpse" in head(result), name

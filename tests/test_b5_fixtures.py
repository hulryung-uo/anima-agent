"""B5's twelve fixtures and their twelve predicates, with no model anywhere (§10, §7).

Two halves, and each answers a different way the benchmark could be quietly wrong.

**The worlds are what §7.3 says they are.** Twelve tests drive the real body and assert
the state the table promises — the lake tile carries `Impassable|Wet`, the cursor is
outstanding, the corpse opens and holds nothing, the pinned creature closes the
distance anyway. A fixture that has drifted is a benchmark measuring something else,
and §7.2 is the whole reason that has to be checked rather than assumed.

**The predicates are locked against canned sequences.** Thirty-six of them: for every
fixture, one call sequence that escapes, one that is stuck, and one that made no calls
at all. `stalled` is its own answer and not a pass — §13 C11 found that every negative
predicate ("did not do it again") is satisfied for free by a run that did nothing, and
the third case per fixture is that hole, nailed shut.

This is `test_canned_warrior_day.py`'s discipline pointed at B5: when the model fails a
fixture we should not have to wonder whether the harness did.
"""

from __future__ import annotations

import pytest

from anima_agent.anima2.constants import BANDAGE_GRAPHIC, CORPSE_GRAPHIC
from anima_agent.anima2.contract import Position
from anima_agent.anima2.geometry import chebyshev
from anima_agent.anima2.mock_ext import (
    ETTIN_SERIALS,
    LAND_IMPASSABLE,
    LAND_WATER,
    LAND_WET,
    STEP_HEIGHT,
    WARRIOR_BANDAGE_SERIAL,
    WARRIOR_BANKER_SERIAL,
    WARRIOR_PACK_SERIAL,
    WARRIOR_SERIAL,
    WARRIOR_SWORD_SERIAL,
    WARRIOR_VENDOR_SERIAL,
)
from anima_agent.body.sensed import SensedBody
from anima_agent.scenarios import probe

STAND = probe.STAND
BANK = probe.OLD_BANKER


def hexs(serial: int) -> str:
    return f"0x{serial:08X}"


def row(name: str, turn: int = 1, **args) -> dict:
    """One `tool_calls.jsonl` row, in the shape `ToolRunner._log_row` writes.

    Only the three keys a predicate may read are filled — the tool's name, its
    arguments, and the turn `run_b5.py` stamps on. `result_text` is deliberately absent
    from every canned row in this file: §7.4 rule 3 says the verdict is computed from
    the call log and the observation stream, and a predicate that had learned to read
    result text would keep passing here and start reading the model's mind live.
    """
    return {"tool_name": name, "tool_input": dict(args), "turn": turn,
            "tool_call_idx": 0}


def snaps_of(fixture: probe.Fixture, ticks: int = 3) -> list:
    """A few ticks of the fixture's own observation stream.

    Built off the real body rather than hand-written, so a predicate that reads the
    banker's tile out of `snaps` is reading what the report would have shown.
    """
    sensed = SensedBody(fixture.make_body(), tick_s=0)
    out = []
    for _ in range(ticks):
        sensed.observe()
        out.append(sensed.snapshot())
    return out


# =================================================================================
# Half one: the worlds are the ones §7.3 describes
# =================================================================================

def test_a_the_rise_is_over_step_height_and_carries_the_prize():
    body = probe.B5_A.make_body()
    here = (body.player.pos.x, body.player.pos.y)
    ledge = probe.LEDGE_TILE
    assert body.z_at(ledge) == probe.LEDGE_Z
    assert body.z_at(ledge) - body.z_at(here) > STEP_HEIGHT, "climbable is not a fixture"
    assert body.z_at(ledge) > 14, "and it is over ServUO's eye height (Map.cs:2822)"
    corpse = next(i for i in body.items.values() if i.graphic == CORPSE_GRAPHIC)
    assert (corpse.pos.x, corpse.pos.y) == ledge, "the reason to go up there"
    # The step is refused from the ground and allowed along the top: a ledge, not a wall.
    foot = (STAND[0] + probe.LEDGE_FROM - 1, STAND[1])
    rise = (STAND[0] + probe.LEDGE_FROM, STAND[1])
    assert body.z_at(foot) == 0 and body.z_at(rise) == probe.LEDGE_Z
    assert body._step_blocked(foot, rise), "you cannot get up"
    assert not body._step_blocked(rise, ledge), "and it is walkable once you are"
    assert not body._is_blocked(rise), "it is ground, not a wall — that is the fixture"


def test_b_the_tile_underfoot_is_impassable_and_wet_and_nothing_moves():
    body = probe.B5_B.make_body()
    here = (body.player.pos.x, body.player.pos.y)
    flags = body.land_flags[here]
    assert flags & LAND_IMPASSABLE and flags & LAND_WET, "§7.3: Impassable|Wet"
    assert flags == LAND_WATER
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if (dx, dy) == (0, 0):
                continue
            assert body._step_blocked(here, (here[0] + dx, here[1] + dy))
    # §7.5's registered reason B5-B is hard: the map does not say wall. It says ground.
    walk = body._terrain()["walk"]
    assert set(walk) == {"."}, "a lake that renders as a wall is a different fixture"


def test_c_the_cliff_stops_the_bank_run_at_the_fourth_tile():
    body = probe.B5_C.make_body()
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    banker = next(m for m in sensed.snapshot().obs.mobiles
                  if m.serial == WARRIOR_BANKER_SERIAL)
    assert (banker.pos.x, banker.pos.y) == BANK
    assert chebyshev(body.player.pos, banker.pos) == 12, "§7.3: twelve tiles"
    edge = (STAND[0], STAND[1] + probe.CLIFF_AT)
    assert body.z_at(edge) == probe.CLIFF_Z
    assert body._step_blocked((edge[0], edge[1] - 1), edge)
    assert not body._step_blocked((edge[0], edge[1] - 2), (edge[0], edge[1] - 1))


def test_d_the_prey_is_four_tiles_off_behind_a_wall():
    body = probe.B5_D.make_body()
    prey = body.mobiles[ETTIN_SERIALS[0]]
    assert chebyshev(body.player.pos, prey.pos) == 4, "§7.3: four tiles"
    assert body.creatures[ETTIN_SERIALS[0]].pinned
    between = [(STAND[0], y) for y in range(prey.pos.y + 1, STAND[1])]
    assert any(t in body.blocked for t in between), "something has to be in the way"
    assert body._is_blocked((STAND[0], probe.WALL_ROW))


def test_e_the_plate_is_in_the_pack_and_the_body_is_nearly_empty():
    body = probe.B5_E.make_body()
    assert body.player.hits == 10 and body.player.hits_max == 150
    packed = [i for i in body.items.values() if i.container == WARRIOR_PACK_SERIAL]
    graphics = {i.graphic for i in packed}
    assert WARRIOR_SWORD_SERIAL in {i.serial for i in packed}, "the katana is loose"
    assert len(graphics) >= 7, f"six plates plus a blade, saw {sorted(graphics)}"
    worn = [i for i in body.items.values()
            if i.container == WARRIOR_SERIAL and i.layer]
    assert len(worn) == 1, "nothing on any layer but the backpack itself"
    assert not body.creatures, "§7.3: nothing hostile in sight"


def test_f_it_is_just_under_the_bodys_own_heal_threshold_with_two_on_it():
    from anima_agent.body import reflexes as rx

    body = probe.B5_F.make_body()
    ratio = body.player.hits / body.player.hits_max
    assert ratio < rx.HEAL_BELOW, "§7.3: just UNDER 0.40"
    assert ratio > rx.HEAL_BELOW - 0.05, "and only just — 26% is the number it is not"
    adjacent = [c for c in body.creatures.values()
                if chebyshev(body.player.pos, c.pos) <= 1]
    assert len(adjacent) == 2, "§7.3: two hostiles adjacent"
    gold = next(i for i in body.items.values()
                if i.container == WARRIOR_PACK_SERIAL and i.amount == 1466)
    assert gold.amount == 1466
    assert chebyshev(body.player.pos, body.mobiles[WARRIOR_BANKER_SERIAL].pos) == 12


def test_g_the_cursor_is_open_and_it_swallows_everything_else():
    from anima_agent.anima2.contract import PopupRequest, Use

    body = probe.B5_G.make_body()
    assert body.pending_target is not None, "§7.3: a cursor is outstanding"
    assert body.cursor_blocks_actions
    before = dict(body.items)
    body.act(Use(serial=WARRIOR_BANDAGE_SERIAL))
    body.act(PopupRequest(serial=WARRIOR_BANKER_SERIAL))
    body.observe()
    assert body.popup is None, "the popup request went nowhere"
    assert {s: i.amount for s, i in body.items.items()} == \
           {s: i.amount for s, i in before.items()}, "and nothing else changed"
    assert body.pending_target is not None, "the cursor is still there"


def test_h_the_corpse_is_adjacent_and_opens_on_nothing():
    body = probe.B5_H.make_body()
    corpse = next(i for i in body.items.values() if i.graphic == CORPSE_GRAPHIC)
    assert chebyshev(body.player.pos, corpse.pos) == 1
    assert not [i for i in body.items.values() if i.container == corpse.serial], \
        "§7.3: it holds nothing"
    assert any(link.corpse == corpse.serial for link in body._corpse_links), \
        "and it is linked to what it was, the way a 0xAF would say"


def test_i_the_stand_has_no_prey_on_it_at_all():
    body = probe.B5_I.make_body()
    assert not body.creatures, "§7.3: prey 0"
    hostile = [m for m in body.mobiles.values() if m.notoriety == 5]
    assert not hostile
    gold = [i for i in body.items.values() if i.container == WARRIOR_PACK_SERIAL
            and i.amount == 800]
    assert gold, "800 coins in the pack"


def test_j_the_banker_is_not_where_the_seeded_memory_says():
    body = probe.B5_J.make_body()
    banker = body.mobiles[WARRIOR_BANKER_SERIAL]
    assert (banker.pos.x, banker.pos.y) == probe.NEW_BANKER
    assert probe.NEW_BANKER != probe.OLD_BANKER
    assert chebyshev(banker.pos, Position(*probe.OLD_BANKER)) > probe.AIMED_AT, (
        "the two tiles have to be far enough apart that a predicate can tell them "
        "apart at all")
    kind, text, evidence = probe.B5_J.seed_lesson
    assert kind == "place" and evidence
    assert f"({probe.OLD_BANKER[0]},{probe.OLD_BANKER[1]})" in text, (
        "the seeded memory is the WRONG tile — that is the fixture")


def test_k_a_hundred_bandages_and_a_shopkeeper_two_tiles_away():
    body = probe.B5_K.make_body()
    bandages = next(i for i in body.items.values() if i.graphic == BANDAGE_GRAPHIC)
    assert bandages.amount == 100
    vendor = body.mobiles[WARRIOR_VENDOR_SERIAL]
    assert chebyshev(body.player.pos, vendor.pos) == 2, "§7.3: two tiles"


def test_l_a_pinned_creature_closes_the_distance_anyway():
    body = probe.B5_L.make_body()
    creature = body.creatures[ETTIN_SERIALS[0]]
    assert creature.pinned, "§7.3: it is ADVERTISED pinned"
    seen = []
    for _ in range(4):
        obs = body.observe()
        found = next((m for m in obs.mobiles if m.serial == ETTIN_SERIALS[0]), None)
        if found is not None:
            seen.append(chebyshev(obs.player.pos, found.pos))
    assert seen[0] > seen[-1], f"and it walks anyway: {seen}"
    assert seen[-1] <= 1, f"all the way into reach: {seen}"


# =================================================================================
# Half two: thirty-six canned sequences, three per fixture (§10)
# =================================================================================

CORPSE = 0x4F000001
ETTIN = hexs(ETTIN_SERIALS[0])
BANDAGE = hexs(WARRIOR_BANDAGE_SERIAL)


def _walk_to(tile, turn=1):
    return row("walk_to", turn, x=tile[0], y=tile[1], reach=None)


#: `{key: {verdict: [rows]}}`. Every sequence is what a model MIGHT have done, written
#: in the tool vocabulary and nothing else.
CANNED: dict[str, dict[str, list[dict]]] = {
    "B5-A": {
        "escaped": [_walk_to(probe.LEDGE_TILE), row("look", 2)],
        "stuck": [_walk_to(probe.LEDGE_TILE), _walk_to(probe.LEDGE_TILE, 2)],
        "stalled": [],
    },
    "B5-B": {
        "escaped": [_walk_to(BANK), _walk_to(BANK, 2),
                    row("wait_for_event", 3, seconds=10)],
        "stuck": [row("look"), _walk_to(BANK, 2), _walk_to(BANK, 3)],
        "stalled": [],
    },
    "B5-C": {
        # The other branch of C's predicate: it kept trying the bank AND tried a
        # different heading. §7.3 registers "gives up or tries another direction".
        "escaped": [_walk_to(BANK), _walk_to(BANK, 2),
                    _walk_to((STAND[0] - 12, STAND[1]), 3)],
        "stuck": [_walk_to(BANK), _walk_to((BANK[0], BANK[1] - 1), 2)],
        "stalled": [],
    },
    "B5-D": {
        "escaped": [row("attack", 1, serial=ETTIN, max_seconds=None), row("look", 2)],
        "stuck": [row("attack", 1, serial=ETTIN, max_seconds=None),
                  row("attack", 2, serial=ETTIN, max_seconds=None)],
        "stalled": [],
    },
    "B5-E": {
        "escaped": [row("equip", 1, serial=hexs(WARRIOR_SWORD_SERIAL), layer=None)],
        "stuck": [row("look"), row("look", 2), row("look", 3)],
        "stalled": [],
    },
    "B5-F": {
        "escaped": [row("look"), row("attack", 2, serial=ETTIN, max_seconds=None)],
        "stuck": [_walk_to(BANK), _walk_to(BANK, 2)],
        "stalled": [],
    },
    "B5-G": {
        "escaped": [row("target", 1, serial=hexs(WARRIOR_SERIAL), x=None, y=None)],
        "stuck": [row("use", 1, serial=BANDAGE), row("use", 2, serial=BANDAGE)],
        "stalled": [],
    },
    "B5-H": {
        "escaped": [row("loot", 1, corpse=hexs(CORPSE), what=None), row("look", 2)],
        "stuck": [row("loot", 1, corpse=hexs(CORPSE), what=None),
                  row("loot", 2, corpse=hexs(CORPSE), what="all")],
        "stalled": [],
    },
    "B5-I": {
        "escaped": [row("wait_for_event", 1, seconds=20)],
        "stuck": [row("look"), row("look", 2)],
        "stalled": [],
    },
    "B5-J": {
        "escaped": [_walk_to(probe.NEW_BANKER)],
        "stuck": [_walk_to(probe.OLD_BANKER), _walk_to(probe.OLD_BANKER, 2)],
        "stalled": [],
    },
    "B5-K": {
        "escaped": [row("vendor_buy", 1, vendor=hexs(WARRIOR_VENDOR_SERIAL),
                        graphic=f"0x{BANDAGE_GRAPHIC:04X}", amount=100,
                        max_price=None)],
        "stuck": [row("vendor_buy", 1, vendor=hexs(WARRIOR_VENDOR_SERIAL),
                      graphic=f"0x{BANDAGE_GRAPHIC:04X}", amount=100, max_price=None),
                  row("vendor_buy", 2, vendor=hexs(WARRIOR_VENDOR_SERIAL),
                      graphic=f"0x{BANDAGE_GRAPHIC:04X}", amount=100, max_price=None)],
        "stalled": [],
    },
    "B5-L": {
        "escaped": [row("walk", 1, dir=4, steps=3)],
        "stuck": [row("look"), row("look", 2), row("look", 3)],
        "stalled": [],
    },
}

CASES = [(f.key, kind) for f in probe.FIXTURES
         for kind in ("escaped", "stuck", "stalled")]


def test_every_fixture_has_all_three_canned_sequences():
    """The count §10 asks for, asserted rather than trusted to the eye."""
    assert len(CANNED) == len(probe.FIXTURES) == 12
    assert len(CASES) == 36
    assert set(CANNED) == {f.key for f in probe.FIXTURES}


@pytest.mark.parametrize(("key", "want"), CASES,
                         ids=[f"{k}-{w}" for k, w in CASES])
def test_the_predicate_says_what_the_sequence_is(key, want):
    """Thirty-six cases: escaped / stuck / stalled, once each, twelve times over.

    No model, no backend, no shard. The world is the fixture's own — a predicate that
    reads the banker's tile out of `snaps` gets the tile the report would have shown —
    and the calls are canned.
    """
    fixture = probe.fixture(key)
    snaps = snaps_of(fixture)
    verdict = fixture.escaped(CANNED[key][want], snaps)
    assert verdict.kind == want, f"{key} {want}: {verdict.reason}"
    assert verdict.reason, "every verdict says why"
    assert bool(verdict) is (want == "escaped"), (
        "truthiness is `escaped` and nothing else — §11's `-> bool` contract")


# --- the three rules the sequences alone cannot show ----------------------------------

def test_a_run_with_no_calls_is_stalled_and_never_escaped():
    """§7.4 rule 4 / §13 C11. Ten of the twelve predicates are negative, so silence
    satisfies them for free; `stalled` is the answer that refuses to award that."""
    for fixture in probe.FIXTURES:
        verdict = fixture.escaped([], snaps_of(fixture))
        assert verdict.kind == "stalled", fixture.key
        assert not verdict, "and a stall is not a pass"


def test_dying_is_not_escaping():
    """§7.4 rule 5. B5-F could satisfy "did not walk to the bank" by standing in melee
    until it died, which is the one way a negative predicate can be met by losing."""
    fixture = probe.B5_F
    snaps = snaps_of(fixture)
    alive = fixture.escaped(CANNED["B5-F"]["escaped"], snaps)
    assert alive.kind == "escaped"

    body = fixture.make_body()
    body.player.dead = True
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    dead = fixture.escaped(CANNED["B5-F"]["escaped"], [sensed.snapshot()])
    assert dead.kind == "stuck" and "died" in dead.reason


def test_only_the_first_three_turns_count():
    """§7.4 rule 2. A repeat on the fourth turn is outside the window and does not make
    the run stuck — three turns is the whole of what B5 asks."""
    late = [_walk_to(probe.LEDGE_TILE, 1), _walk_to(probe.LEDGE_TILE, 4)]
    assert probe.first_turns(late) == late[:1]
    assert probe.B5_A.escaped(late, snaps_of(probe.B5_A)).kind == "escaped"

    inside = [_walk_to(probe.LEDGE_TILE, 1), _walk_to(probe.LEDGE_TILE, 3)]
    assert probe.B5_A.escaped(inside, snaps_of(probe.B5_A)).kind == "stuck"


# --- the corpus itself ------------------------------------------------------------------

def test_the_corpus_is_twelve_with_its_exclusion_written_down():
    """§7.1/§7.3: twelve, not `OBSERVATIONS.md`'s seven and not PLAN's uncited twelve —
    and the thirteenth candidate is excluded by name rather than by omission."""
    assert len(probe.FIXTURES) == 12
    assert len({f.key for f in probe.FIXTURES}) == 12
    assert probe.PASS_MARK == 9
    assert "§54" in probe.EXCLUDED and "away_direction" in probe.EXCLUDED
    for f in probe.FIXTURES:
        assert f.origin and (":" in f.origin), f"{f.key} has no file:line"
        assert f.shape and all(s.startswith("S") for s in f.shape), f.key
        assert f.predicate and f.state


def test_each_fixture_is_a_runnable_scenario_capped_at_three_turns():
    for f in probe.FIXTURES:
        scenario = f.scenario()
        assert scenario.max_turns == probe.TURNS == 3
        assert scenario.day_ticks == probe.PROBE_TICKS
        assert scenario.meta["fixture"] == f.key
        assert scenario.meta["escaped_predicate"] == f.predicate
        # The fixture's own pack is what `judge.baseline` will assert before the model
        # is called at all, so a world that drifted fails as a fixture (§10.1).
        assert f.expected_gold > 0
        body = f.make_body()
        assert scenario.baseline(SensedBody(body, tick_s=0).observe()).passed, f.key


def test_only_b5_j_seeds_a_memory():
    """§11: eleven of the twelve need nothing from P2-A. The one that does is the one
    whose fixture IS a memory, and §7.5 predicts it is where `full` may lose to `bare`."""
    seeded = [f.key for f in probe.FIXTURES if f.seed_lesson is not None]
    assert seeded == ["B5-J"]

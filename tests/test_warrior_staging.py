"""The B1 fixture's own guarantees, tested with no shard (PHASE1-IMPL §8.1, §8.2).

Everything in `staging/warrior.py` that a live run cannot afford to discover: that the
day's GM physically cannot touch the character, that every command it does issue reaches
`gm_commands.jsonl`, that the prey watcher waits for the blade, and that §8.5's six new
classification checks fire on the shapes they are for and stay silent on a clean day.

The GM itself is a fake here, because the thing under test is the *guard*, not ServUO.
"""

from __future__ import annotations

import json

import pytest

from anima_agent.anima2.constants import KATANA_GRAPHIC, WEAPON_LAYER
from anima_agent.staging import warrior as staging


class FakeGm:
    """Records what it was asked to do and answers yes."""

    def __init__(self, pin: str = "True"):
        self.calls: list[tuple] = []
        self.pin = pin
        self.mobile = None

    def hide(self):
        self.calls.append(("hide",))

    def command_on(self, command, serial):
        self.calls.append(("on", command, serial))
        return True

    def command_at(self, command, x, y, z):
        self.calls.append(("at", command, x, y, z))
        return True

    def command_area(self, command, *bounds):
        self.calls.append(("area", command, *bounds))
        return True

    def get_property_value(self, prop, serial, **kw):
        self.calls.append(("get", prop, serial))
        return self.pin

    def go(self, x, y):
        self.calls.append(("go", x, y))
        return (x, y, 15)

    def find_mobile_near(self, x, y, **kw):
        self.calls.append(("find", x, y))
        return self.mobile

    def close(self):
        self.calls.append(("close",))


class FakeMobile:
    def __init__(self, serial=0x9001):
        self.serial = serial


PLAYER = 0x4001A3F7


def guarded(tmp_path, **kw):
    gm = FakeGm(**{k: v for k, v in kw.items() if k == "pin"})
    journal = staging.GmJournal(tmp_path / "gm_commands.jsonl",
                                tick=kw.get("tick", lambda: 42))
    return gm, journal, staging.GuardedGm(gm, journal, player_serial=PLAYER)


def rows(tmp_path):
    path = tmp_path / "gm_commands.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# --- the trust boundary (C30) ----------------------------------------------------------

def test_the_days_gm_cannot_touch_the_character(tmp_path):
    """§8.2's whole point: a live GM session must not be able to move the gold."""
    _gm, _journal, gm = guarded(tmp_path)
    with pytest.raises(staging.ForbiddenGmCommand) as exc:
        gm.command_on("[AddToPack Gold 5000", PLAYER)
    assert "may not target the character" in str(exc.value)
    assert not (tmp_path / "gm_commands.jsonl").exists()


def test_the_days_gm_cannot_issue_a_command_outside_the_three(tmp_path):
    _gm, _journal, gm = guarded(tmp_path)
    with pytest.raises(staging.ForbiddenGmCommand):
        gm.command_at("[Set Hits 150", 1, 2, 3)
    with pytest.raises(staging.ForbiddenGmCommand):
        gm.command_area("[WipeNPCs", 1, 1, 2, 2, 0)


def test_the_three_prey_commands_are_allowed_and_recorded(tmp_path):
    fake, _journal, gm = guarded(tmp_path)
    fake.mobile = FakeMobile()
    outcome = staging.stage_pinned_prey(gm, "Ettin", 2589, 410, 15, exclude={PLAYER})
    assert outcome == "pinned"
    recorded = [r["command"] for r in rows(tmp_path)]
    assert recorded == ["[Add Ettin", "[Set CantWalk true", "[Get CantWalk"]
    assert {r["tick"] for r in rows(tmp_path)} == {42}
    assert {r["phase"] for r in rows(tmp_path)} == {"day"}


def test_staging_may_target_the_character_and_still_records_it(tmp_path):
    """The unrestricted half is unrestricted, not unrecorded — that is the distinction."""
    fake = FakeGm()
    journal = staging.GmJournal(tmp_path / "gm_commands.jsonl")
    gm = staging.GuardedGm(fake, journal, player_serial=PLAYER, phase="staging",
                           guard=False)
    assert gm.command_on("[Set Str 200", PLAYER)
    row = rows(tmp_path)[0]
    assert row["phase"] == "staging" and row["tick"] is None
    assert row["command"] == "[Set Str 200" and row["target"] == f"0x{PLAYER:08X}"


# --- stage_pinned_prey reads the pin back ----------------------------------------------

def test_a_creature_that_will_not_pin_is_deleted(tmp_path):
    """`village.py:3323-3364`: never infer staging from the fact a command was sent."""
    fake, _journal, gm = guarded(tmp_path, pin="False")
    fake.mobile = FakeMobile()
    assert staging.stage_pinned_prey(gm, "Ettin", 1, 2, 3) == "deleted"
    assert ("on", "[Delete", 0x9001) in fake.calls


def test_a_creature_that_was_never_found_is_lost(tmp_path):
    fake, _journal, gm = guarded(tmp_path)
    fake.mobile = None
    assert staging.stage_pinned_prey(gm, "Ettin", 1, 2, 3) == "lost"
    assert not any(c[0] == "on" for c in fake.calls)


# --- ready_to_fight (§8.2) --------------------------------------------------------------

def _observed():
    from anima_agent.anima2.mock_ext import make_combat_world

    return make_combat_world().observe()


def _wield(obs):
    """The blade on the weapon layer, which is exactly what the watcher's bar is.

    `gm.stage` puts the katana in the PACK and only a running body can put it on, so
    this is the transition `ready_to_fight` exists to wait for: anima2 lost three
    consecutive live days to staging prey before the warrior could dress.
    """
    for item in obs.items:
        if item.graphic == KATANA_GRAPHIC:
            item.container = obs.player.serial
            item.layer = WEAPON_LAYER
    return obs


def _unarm(obs):
    """The blade still in the pack — the state `gm.stage` leaves behind."""
    for item in obs.items:
        if item.graphic == KATANA_GRAPHIC:
            item.layer = 0
    return obs


def test_an_unarmed_character_is_not_fed():
    assert not staging.ready_to_fight(_unarm(_observed()), (None, {}, ()))


def test_an_armed_character_that_is_not_healing_is_fed():
    obs = _wield(_observed())
    assert staging.ready_to_fight(obs, (None, {"survive": {"healing": False}}, ()))


def test_an_armed_character_that_is_already_healing_is_not_fed():
    """§1.2(b): ask the latch, not the fraction. Feeding a retreating warrior makes
    retreat futile by construction — anima2 measured it dying FASTER (t=461 -> t=217)."""
    obs = _wield(_observed())
    assert not staging.ready_to_fight(obs, (None, {"survive": {"healing": True}}, ()))


def test_an_unknown_or_dead_character_is_never_fed():
    assert not staging.ready_to_fight(None, (None, {}, ()))
    obs = _wield(_observed())
    obs.player.dead = True
    assert not staging.ready_to_fight(obs, (None, {"survive": {"healing": False}}, ()))


# --- §8.5's six checks ------------------------------------------------------------------

def _classify_day(meta, judge2=None):
    import sys
    from pathlib import Path

    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    from scripts.classify import classify_day

    return {f.check for f in classify_day(meta, judge2)}


CLEAN_DAY = {"day": {"deaths": 0, "reflex_fired": {"survive": 4}, "spent_usd": 1.2},
             "stop": "day_over", "bridge_restarts": 0}


def test_a_clean_day_fires_none_of_the_six():
    assert _classify_day(CLEAN_DAY, {"read": True, "disagreement": None}) == set()


def test_g_fires_when_a_reflex_fired_and_the_character_died_anyway():
    meta = {**CLEAN_DAY, "day": {**CLEAN_DAY["day"], "deaths": 1}}
    assert _classify_day(meta) == {"g"}


def test_h_fires_when_nothing_protective_fired_and_the_character_died():
    """`recover_death` fires BECAUSE of a death, so it must not make (g) fire instead."""
    meta = {**CLEAN_DAY,
            "day": {**CLEAN_DAY["day"], "deaths": 1,
                    "reflex_fired": {"recover_death": 1, "reconnect": 2}}}
    assert _classify_day(meta) == {"h"}


def test_i_fires_on_a_roamer_the_spawner_could_not_pin():
    assert _classify_day({**CLEAN_DAY, "prey_lost": 2}) == {"i"}
    assert _classify_day({**CLEAN_DAY, "prey_deleted": 1}) == {"i"}


def test_j_fires_when_the_day_stopped_on_the_budget():
    assert _classify_day({**CLEAN_DAY, "stop": "budget"}) == {"j"}


def test_k_fires_when_the_two_verdicts_disagree():
    assert _classify_day(CLEAN_DAY, {"read": True, "disagreement": "GM 5 vs obs 7"}) == {"k"}
    assert _classify_day(CLEAN_DAY, {"read": False, "reason": "no reply"}) == {"k"}


def test_l_fires_on_a_bridge_restart():
    assert _classify_day({**CLEAN_DAY, "bridge_restarts": 1}) == {"l"}


def test_an_episode_is_not_classified_as_a_day():
    """(g)-(l) read `meta['day']`; a PoC episode has none and must stay silent."""
    assert _classify_day({"stop": "done", "verdict": {"passed": True}}) == set()


# --- the fixture's own constants --------------------------------------------------------

def test_the_kit_is_anima2s_kit():
    assert staging.warrior_kit(100) == [
        "Bandage 100", "Katana", "PlateChest", "PlateLegs", "PlateArms",
        "PlateGloves", "PlateGorget", "PlateHelm"]


def test_str_is_raised_before_hits():
    """Non-AOS `HitsMax` is a getter over `RawStr / 2 + 50` — order, not taste."""
    order = list(staging.STAT_COMMANDS)
    assert order.index("[Set Str 200") < order.index("[Set Hits 150")


def test_the_shops_are_the_ones_servuo_stocks_unconditionally():
    """IronWorker not Weaponsmith, Blacksmith not Armorer — `Utility.Random`, not taste."""
    adds = {role: add for role, add, _ray in staging.SHOPS}
    assert adds == {"weapon": "IronWorker", "healer": "Healer",
                    "banker": "Banker", "armorer": "Blacksmith"}


# --- §8.4's second verdict, and the citation it was built on ---------------------------

def test_the_bank_is_read_from_the_box_and_not_from_the_mobile():
    """`Mobile.TotalGold` is the PACK. The spec said pack + bank; ServUO disagrees.

    `Mobile.UpdateTotals` skips every item whose `IsVirtualItem` is true
    (`Server/Mobile.cs:6754-6758`) and `BankBox` is exactly that
    (`Server/Items/Containers.cs:22`). B1 day 1 ended with 1561 in the box and
    `[Get TotalGold` answered 0.0 — a check (k) fired against a citation. This locks the
    two property names so the correction cannot quietly regress to the old one.
    """
    assert staging.BANK_GOLD_PROPERTY == "BankBox.TotalGold"
    assert staging.PACK_GOLD_PROPERTY == "TotalGold"


class GoldGm(FakeGm):
    def __init__(self, bank, pack):
        super().__init__()
        self.values = {"BankBox.TotalGold": bank, "TotalGold": pack}

    def get_property_value(self, prop, serial, **kw):
        self.calls.append(("get", prop, serial))
        return self.values[prop]


def _b1(tmp_path, bank, pack):
    from anima_agent.scenarios import warrior_day

    b1 = warrior_day.B1(run_dir=tmp_path)
    b1.scene = type("Scene", (), {"serial": PLAYER})()
    journal = staging.GmJournal(tmp_path / "gm_commands.jsonl")
    gm = staging.GuardedGm(GoldGm(bank, pack), journal, player_serial=PLAYER)
    b1.keeper = type("Keeper", (), {"gm": gm})()
    return b1


class FakeVerdict:
    def __init__(self, banked, carried):
        self.banked, self.carried = banked, carried


def test_two_readings_that_agree_are_not_a_disagreement(tmp_path):
    out = _b1(tmp_path, 1561, 0).confirm(FakeVerdict(1561, 0))
    assert out["disagreement"] is None
    assert (out["banked_gm"], out["carried_gm"]) == (1561, 0)


def test_a_box_the_server_does_not_agree_about_is_check_k(tmp_path):
    out = _b1(tmp_path, 0, 0).confirm(FakeVerdict(1561, 0))
    assert "box: GM says 0" in out["disagreement"]
    assert _classify_day({**CLEAN_DAY}, out) == {"k"}


def test_the_pack_half_is_cross_checked_too(tmp_path):
    """With the box excluded, `Mobile.TotalGold` IS the carried gold — so both halves of
    the verdict get a second source instead of one."""
    out = _b1(tmp_path, 1561, 99).confirm(FakeVerdict(1561, 0))
    assert "pack: GM says 99" in out["disagreement"]


def test_a_second_opinion_that_raises_never_costs_the_day(tmp_path):
    b1 = _b1(tmp_path, 0, 0)

    def boom(*_a, **_k):
        raise RuntimeError("bridge process is not running")

    b1.keeper.gm.get_property_value = boom
    out = b1.confirm(FakeVerdict(1561, 0))
    assert out["read"] is False and "bridge process" in out["reason"]
    assert _classify_day({**CLEAN_DAY}, out) == {"k"}


def test_the_pocket_is_cleared_of_items_as_well_as_mobiles():
    """B1 day 5 opened day 4's corpses and banked 496 gold it had not earned.

    `village.py` wipes only NPCs, and within one anima2 run that is enough. Across days
    it is not: a corpse is an ITEM, it outlives the mobile, and `enforce_gold_provenance`
    cannot see gold that is lying on the ground when the character logs in.
    """
    assert staging.WIPE_COMMANDS == ("[WipeItems", "[WipeNPCs")


def test_every_wipe_radius_issues_every_wipe_command(tmp_path):
    fake = FakeGm()
    journal = staging.GmJournal(tmp_path / "gm_commands.jsonl")
    gm = staging.GuardedGm(fake, journal, player_serial=PLAYER, phase="staging",
                           guard=False)
    for radius in staging.WIPE_RADII:
        for command in staging.WIPE_COMMANDS:
            gm.command_area(command, -radius, -radius, radius, radius, staging.WIPE_Z)
    issued = [r["command"] for r in rows(tmp_path)]
    assert len(issued) == len(staging.WIPE_RADII) * len(staging.WIPE_COMMANDS)
    assert set(issued) == set(staging.WIPE_COMMANDS)

"""Patches 8-11 and the constants Phase 1 promoted — PHASE1-IMPL §1.1, §10.

`test_vendored.py` already owns the three layers this file rides on: `--check`
re-derives the whole tree from the anima2 checkout, the patch assertions read the
installed package with no checkout anywhere, and the copied anima2 tests lock the
schema. This module is the same discipline for the four Phase 1 patches, plus one
thing those layers cannot express: that the numbers promoted into `constants.py`
still equal the numbers in the `skills/*` modules they were lifted out of. A
constant that drifts from its source is exactly the defect PHASE1-IMPL §12/R5 opened
after finding one in anima2's own citations.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from anima_agent.anima2 import constants, live_common, mock_body, uomap
from anima_agent.anima2.contract import BuffView, DamageEvent, Observation
from anima_agent.anima2.mock_body import MockBody

REPO = Path(__file__).resolve().parents[1]
VENDORED_JSON = REPO / "anima_agent" / "anima2" / "VENDORED.json"
SYNC_SCRIPT = REPO / "scripts" / "sync_anima2.py"
ANIMA2 = REPO.parent / "anima2"


@pytest.fixture(scope="module")
def manifest() -> dict:
    return json.loads(VENDORED_JSON.read_text(encoding="utf-8"))


def _requires_anima2() -> None:
    if not (ANIMA2 / "anima2" / "contract.py").exists():
        pytest.skip(f"no anima2 checkout at {ANIMA2}")


def _upstream(module: str) -> str:
    return (ANIMA2 / "anima2" / module).read_text(encoding="utf-8")


def _assign(source: str, name: str):
    """The value of a top-level `name = <literal>` in `source`, by AST.

    Reading the number out of the upstream file rather than retyping it here is the
    whole point: a test that repeats the constant proves the tester can copy, not
    that the copy still matches.
    """
    for node in ast.parse(source).body:
        targets = getattr(node, "targets", []) or ([node.target] if isinstance(
            node, ast.AnnAssign) else [])
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"no top-level `{name}` upstream")


# --- the manifest and the re-derivation ------------------------------------------


def test_the_manifest_records_the_four_new_patches(manifest):
    ids = {p["id"]: p for p in manifest["patches"]}
    # Phase 2 added 12 (PHASE2-IMPL §4.4, `anima_agent/kb/`). This test owns
    # 8-11, so it asserts those are still here, not that nothing came after.
    assert set(ids) >= {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11}
    assert ids[8]["files"] == ["contract.py"]
    assert ids[9]["files"] == ["uomap.py"]
    assert ids[10]["files"] == ["live_common.py"]
    assert ids[11]["files"] == ["mock_body.py"]
    assert "uomap.py" in manifest["files"]
    assert "mock_ext.py" in manifest["hand_written"], (
        "CombatMockBody is patch 6's territory — it must never be written into the "
        "vendored mock_body.py, or `--check` stops being able to prove that file is "
        "upstream plus a listed patch")


def test_sync_check_still_agrees_after_the_phase_one_patches():
    """The strong guard, re-run here because patches 8-11 are the new way to break it."""
    _requires_anima2()
    done = subprocess.run([sys.executable, str(SYNC_SCRIPT), "--check"],
                          capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 0, done.stdout + done.stderr


# --- patch 8: the combat half of an observation ----------------------------------


def test_patch8_observations_carry_war_combatant_damage_and_buffs():
    fields = Observation.__dataclass_fields__
    assert fields["war"].default is False
    assert fields["combatant"].default is None
    assert Observation().recent_damage == [] and Observation().buffs == []


def test_patch8_the_four_keys_round_trip_from_the_wire():
    """The exact shapes `anima-contract-json` sends (`lib.rs:604-608,650,670-672`)."""
    obs = Observation.from_dict({
        "war": True,
        "combatant": 0x40001234,
        "recent_damage": [{"seq": 7, "serial": 0x1, "amount": 15},
                          {"seq": 8, "serial": 0x40001234, "amount": 22}],
        "buffs": [{"icon": 0x040E, "name": "Poison", "dur": 30}],
    })
    assert obs.war is True and obs.combatant == 0x40001234
    assert obs.recent_damage == [DamageEvent(7, 0x1, 15),
                                 DamageEvent(8, 0x40001234, 22)]
    assert obs.buffs == [BuffView(icon=0x040E, name="Poison", dur=30)]


def test_patch8_an_old_shaped_payload_still_parses():
    """Additive, like patches 3 and 4: a bridge or a tape that predates the keys must
    still deserialize, or every recorded PoC observation stops replaying."""
    obs = Observation.from_dict({"player": {"serial": 1}})
    assert (obs.war, obs.combatant, obs.recent_damage, obs.buffs) == (False, None, [], [])


def test_patch8_a_damage_event_names_who_was_hurt_not_who_swung():
    """The direction, asserted because it is the one that can be got backwards.

    `anima_core::World::push_damage` documents 0x0B as "`serial` took `amount` HP",
    so a hit the player TAKES arrives carrying the player's own serial. PHASE1-IMPL
    §7.1 writes the attacker's serial into that field; the mock follows the packet
    instead, and this is where the two are reconciled in one place a reader can find.
    """
    doc = DamageEvent.__doc__ or ""
    assert "took" in doc
    obs = Observation.from_dict(
        {"recent_damage": [{"seq": 1, "serial": 0x1, "amount": 9}]})
    assert obs.recent_damage[0].serial == 0x1


# --- patch 9: the static map reader ----------------------------------------------


def test_patch9_uomap_came_across_with_the_four_functions_the_staging_needs():
    for name in ("land_flags", "land_walkable", "walkable_run", "find_warrior_stand"):
        assert callable(getattr(uomap, name)), name


def test_patch9_the_data_root_honours_the_env_var():
    """Read at import, so the assertion is on the source — the same shape
    `test_vendored.py` uses for the bridge path's `parents[3]`."""
    import inspect
    source = inspect.getsource(uomap)
    assert 'os.environ.get("ANIMA_UO_DATA")' in source
    assert isinstance(uomap.UO_DATA, Path)


def test_patch9_walkable_run_skips_rather_than_lies_without_client_data(monkeypatch,
                                                                       tmp_path):
    """No `.mul` files means no answer, not a wrong one.

    `land_walkable` is what stops the warrior staging putting a shop leg in a lake
    (audit §64.4: two of three warriors teleported into water and frozen for 1200
    ticks). A run without the client data has to fail loudly at the read, so that a
    caller cannot mistake a silent zero for "the ground is fine".
    """
    monkeypatch.setattr(uomap, "UO_DATA", tmp_path)
    monkeypatch.setattr(uomap, "_tiledata_raw", None)
    monkeypatch.setattr(uomap, "_land_flags_cache", {})
    with pytest.raises(OSError):
        uomap.land_flags(6)


def test_patch9_the_uomap_module_reaches_into_no_rule_engine():
    import inspect
    source = inspect.getsource(uomap)
    assert "from .skills." not in source and "import anima2" not in source


# --- patch 10: starter-gold provenance -------------------------------------------


def test_patch10_live_common_carries_enforce_gold_provenance():
    assert callable(live_common.enforce_gold_provenance)
    import inspect
    assert list(inspect.signature(live_common.enforce_gold_provenance).parameters) == [
        "gm", "body", "serial"]


def test_patch10_the_body_is_upstreams_verbatim():
    """Patch 10's whole claim is "verbatim", so the copy is compared to the source.

    `life_runner.py` itself is not vendorable — it imports `capabilities`, `obsview`
    and the `LifeRunner` harness, which is the brain this project replaces — so only
    these twelve lines come across, and drift in them is a defect rather than a
    detail: they are what makes a day's banked gold EARNED rather than the account's
    arrival money (`life_runner.py:151-162`).
    """
    _requires_anima2()
    import inspect
    ours = inspect.getsource(live_common.enforce_gold_provenance).rstrip()
    upstream = _upstream("life_runner.py")
    node = next(n for n in ast.parse(upstream).body
                if isinstance(n, ast.FunctionDef) and n.name == "enforce_gold_provenance")
    theirs = "\n".join(upstream.splitlines()[node.lineno - 1:node.end_lineno]).rstrip()
    assert ours == theirs


def test_patch10_it_deletes_every_coin_in_the_pack_and_touches_nothing_else(combat_world):
    """Driven, not just imported: a `[Delete` per coin serial, addressed to the coins.

    The stand-in GM records rather than acts. What matters is WHICH serials it was
    asked to delete — the fifty seeded coins in the pack and nothing worn, because a
    provenance step that also deleted the warrior's sword would be a very quiet way
    to lose a day.
    """
    body = combat_world()
    from anima_agent.anima2.mock_ext import WARRIOR_GOLD_SERIAL, WARRIOR_SERIAL

    class RecordingGm:
        def __init__(self) -> None:
            self.commands: list[tuple[str, int]] = []

        def command_on(self, command: str, serial: int) -> bool:
            self.commands.append((command, serial))
            return True

    gm = RecordingGm()
    live_common.enforce_gold_provenance(gm, body, WARRIOR_SERIAL)
    assert gm.commands == [("[Delete", WARRIOR_GOLD_SERIAL)]


# --- patch 11: the mock's three new slots ----------------------------------------


def test_patch11_mockbody_owns_war_recent_damage_and_the_cursor():
    fields = MockBody.__dataclass_fields__
    assert fields["war"].default is False
    assert fields["pending_target"].default is None
    body = MockBody()
    assert body.recent_damage == [] and body.observe().recent_damage == []


def test_patch11_the_three_slots_reach_the_observation():
    from anima_agent.anima2.contract import DamageEvent as DE
    from anima_agent.anima2.contract import TargetCursor

    body = MockBody()
    body.war = True
    body.pending_target = TargetCursor(target_type=0, cursor_id=9, cursor_flag=2)
    body.recent_damage = [DE(1, 0x1, 12)]
    obs = body.observe()
    assert obs.war is True
    assert obs.pending_target == TargetCursor(0, 9, 2)
    assert obs.recent_damage == [DE(1, 0x1, 12)]


def test_patch11_is_inert_by_default_so_every_old_fixture_sees_what_it_saw():
    """Additive or it is a regression: `test_mock_body.py` is anima2's own suite and
    it runs against this file unchanged."""
    obs = MockBody().observe()
    assert (obs.war, obs.pending_target, obs.recent_damage) == (False, None, [])


def test_patch11_the_combat_extension_is_not_in_the_vendored_file():
    """Everything above the three slots lives in `mock_ext.py` under patch 6."""
    import inspect
    source = inspect.getsource(mock_body)
    for name in ("CombatMockBody", "MockCreature", "MockHealer", "StockedVendor"):
        assert f"class {name}" not in source, f"{name} must stay in mock_ext.py"


# --- the promoted constants ------------------------------------------------------


@pytest.mark.parametrize("name,module", [
    ("HOSTILE_NOTORIETY", "skills/combat.py"),
    ("CORPSE_GRAPHIC", "skills/hunt.py"),
    ("CORPSE_REACH", "skills/hunt.py"),
    ("LOOT_GRAPHICS", "skills/hunt.py"),
    ("RUBY_GRAPHIC", "skills/hunt.py"),
    ("DIAMOND_GRAPHIC", "skills/hunt.py"),
    ("SKILL_ANATOMY", "skills/survival.py"),
    ("SKILL_HEALING", "skills/survival.py"),
    ("RESURRECTION_TITLE_CLILOC", "skills/recovery.py"),
    ("RESURRECTION_CONTINUE_BUTTON", "skills/recovery.py"),
    ("WEAPON_LAYER", "skills/warrior.py"),
    ("SWORD_GRAPHICS", "skills/warrior.py"),
    ("SWORD_RANK", "skills/warrior.py"),
    ("PLATE_ARMOR_LAYERS", "skills/warrior.py"),
    ("ARMOR_GRAPHICS", "skills/warrior.py"),
    ("KATANA_GRAPHIC", "skills/warrior.py"),
    ("SELL_REACH", "skills/market.py"),
    ("BANK_REACH", "skills/market.py"),
])
def test_a_promoted_constant_still_equals_its_source(name, module):
    """One assertion, eighteen constants, read out of anima2 rather than retyped."""
    _requires_anima2()
    upstream = _module_constants((ANIMA2 / "anima2" / module).read_text(encoding="utf-8"))
    assert name in upstream, f"{name} is no longer a plain assignment in {module}"
    assert getattr(constants, name) == upstream[name], f"{name} drifted from {module}"


def _module_constants(source: str) -> dict:
    """Every top-level assignment in `source` that can be evaluated on its own.

    Executing `skills/warrior.py` outright would import the rule engine, which is the
    one thing this package refuses to do — and `ast.literal_eval` is too narrow, since
    half the constants that matter are `frozenset({...})` or a dict built from earlier
    names. So each assignment runs alone against the names already gathered, and one
    that reaches for anything else is skipped rather than fatal.
    """
    scope: dict = {}
    for node in ast.parse(source).body:
        if not isinstance(node, ast.Assign | ast.AnnAssign):
            continue
        try:
            exec(compile(ast.Module(body=[node], type_ignores=[]),  # noqa: S102
                         "<upstream>", "exec"), scope)
        except Exception:  # noqa: BLE001 — a name we did not gather is not our business
            continue
    return scope


def test_the_bandage_clilocs_are_survivals_three_sets():
    """`skills/survival.py:28-33` splits them into resolved / refused / cure-failed,
    and the split is the meaning: a resolved line only says the attempt FINISHED."""
    assert constants.BANDAGE_GRAPHIC == 0x0E21
    assert constants.BANDAGE_RESOLVED_CLILOCS == {500967, 500968, 500969}
    assert constants.BANDAGE_REFUSED_CLILOCS == {500955}
    assert constants.CURE_FAILED_CLILOCS == {1010060}


def test_the_servuo_facts_phase_one_re_derived():
    """The four numbers PHASE1-IMPL §1.3 read out of `../servuo` itself, because
    anima2's own documents quote at least one of them wrong (C1).

    `Mobile.cs:4240` for the ghost body, `Mobile.cs:3646-3675` for the ten hits a
    resurrection gives back, `skills/combat.py:38` for a sword's one tile.
    """
    assert constants.GHOST_BODY == 0x192
    assert constants.RESURRECT_HITS == 10
    assert constants.MELEE_REACH == 1
    assert constants.HOSTILE_NOTORIETY == {3, 4, 5, 6}


def test_no_threshold_was_promoted_alongside_the_protocol_facts():
    """The line §1.2(b) draws: graphics, layers, clilocs and reaches are protocol and
    live here; `heal_below`, `flee_hostile_count` and the stall budgets are policy and
    live with the module that acts on them. A second copy of a threshold is how anima2
    got a warrior that healed below 0.40 and a feeder that fed above 0.75, with a dead
    band covering most of the day."""
    import inspect
    source = inspect.getsource(constants)
    for policy in ("HEAL_BELOW", "HEAL_UNTIL", "FLEE_HOSTILE", "STALL_LIMIT",
                   "VENDOR_DRY_BACKOFF", "MAX_FLEE_STEPS"):
        assert policy not in source, f"{policy} is a decision, not a protocol constant"

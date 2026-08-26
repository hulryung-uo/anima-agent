"""The vendored anima2 tree is derived, so drift in it is a defect a test can catch.

Three layers, and each catches something the others cannot:

1. `scripts/sync_anima2.py --check` re-derives every file from the anima2 checkout and
   compares. This is the strongest check and the only one that notices an edit made by
   hand to a generated file — but it needs the sibling repo, so it skips without one.
2. The patch assertions below read the *installed* package. They hold with no anima2
   checkout anywhere, which is the state a fresh clone or CI runner is in, and they are
   what stops a re-sync from silently dropping a patch.
3. The copied anima2 tests (`test_contract.py`, `test_mock_body.py`,
   `test_ipc_body_protocol.py`) are the schema-31 lock. A constant comparison would
   only prove the number matches; those tests prove the shapes do (POC-IMPL §3).
"""

from __future__ import annotations

import ast
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from anima_agent.anima2 import contract, control, mock_body, obsview
from anima_agent.anima2.contract import JournalEntry, Observation, Say
from anima_agent.anima2.ipc_body import (
    SUPPORTED_SCHEMA_VERSION,
    IpcBody,
    ResilientIpcBody,
    default_bridge_path,
)
from anima_agent.anima2.mock_body import MockBody
from anima_agent.anima2.mock_ext import RoutedMockBody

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


# --- the manifest ---------------------------------------------------------------


def test_vendored_json_records_a_real_anima2_commit(manifest):
    """The SHA is provenance, not a version pin.

    Asserting it equals anima2's HEAD would fail every time that repo commits something
    unrelated to these nine files — churn with no signal, and it would break the other
    workers' test runs for a reason none of them caused. What has to be true is that the
    SHA names a commit that actually exists, and that the *contents* still derive from
    it, which is `--check`'s job below.
    """
    sha = manifest["anima2_sha"]
    assert len(sha) == 40 and all(c in "0123456789abcdef" for c in sha)
    _requires_anima2()
    found = subprocess.run(["git", "-C", str(ANIMA2), "cat-file", "-e", f"{sha}^{{commit}}"],
                           capture_output=True)
    assert found.returncode == 0, f"{sha} is not a commit in {ANIMA2}"


def test_the_manifest_lists_every_file_and_every_patch(manifest):
    assert manifest["files"] == sorted([
        "body.py", "cliloc.py", "contract.py", "control.py", "geometry.py",
        "ipc_body.py", "live_common.py", "mock_body.py", "obsview.py",
        # Phase 1's addition (PHASE1-IMPL §1.1 patch 9): the static-map reader the
        # warrior staging asks whether the ground under a shop leg is ground.
        "uomap.py"])
    # 12 is Phase 2's (PHASE2-IMPL §4.4) and it lands in `anima_agent/kb/`, not
    # here — `kb_files` below, and tests/test_kb_index.py for what it changed. 13 is
    # Phase 3's (PHASE3-IMPL §4.3) and lands in a third package, `anima_agent/foundry/`.
    assert manifest["kb_files"] == ["_textindex.py", "circuit_breaker.py", "wiki.py"]
    # PHASE3-IMPL §4.3's third destination, and the reason it is a third key rather than
    # more entries in `files`: `files` means `anima_agent/anima2/` to the assertion above.
    assert manifest["foundry_source"] == "anima_agent/foundry"
    assert manifest["foundry_files"] == ["eval.py", "fitness.py", "trajectory.py",
                                         "uoconst.py"]
    assert "__init__.py" in manifest["foundry_hand_written"], (
        "anima2's foundry __init__ describes anima2's own module map, not ours")
    assert "__init__.py" in manifest["hand_written"], (
        "anima2's own __init__ imports agent/cognition — it must never be copied")


def test_the_manifest_and_the_patch_registry_agree_in_BOTH_directions(manifest):
    """The patch list is derived from `sync_anima2.py::PATCHES`, not retyped here.

    It used to be the literal `[1, 2, ..., 12]`, and every task that added a patch had to
    edit this line — which meant this test was measuring whether somebody remembered to
    edit it, not whether the manifest matched the script. Both directions are asserted,
    because the two failures are different: a patch in the registry and missing from the
    manifest means `VENDORED.json` is stale, and a patch in the manifest with nothing in
    the registry means a patch was deleted from the script without re-syncing.

    Reading the script needs no anima2 checkout — `PATCHES` is a literal in
    `sync_anima2.py` and importing it touches no sibling repo — so this holds in the
    same fresh-clone state the assertions above are written for.
    """
    sys.path.insert(0, str(REPO / "scripts"))
    import sync_anima2

    registry = {p.id: p for p in sync_anima2.PATCHES}
    recorded = {p["id"]: p for p in manifest["patches"]}
    assert sorted(recorded) == sorted(registry), (
        "VENDORED.json and sync_anima2.py::PATCHES disagree about which patches exist")
    assert sorted(registry) == list(range(1, len(registry) + 1)), (
        "patch ids are a dense sequence from 1 — a gap means one was deleted rather "
        "than superseded, and the manifest would no longer say what happened to it")
    for pid, patch in registry.items():
        assert recorded[pid]["files"] == patch.files
        assert recorded[pid]["summary"] == patch.summary


def test_the_vendored_init_imports_nothing():
    """The one file that must NOT come across. anima2's own `__init__.py` imports
    `agent` and `cognition` — the whole rule engine this project replaces — so this
    package keeps a docstring-only one, and `sync_anima2.py` never writes to it."""
    init = REPO / "anima_agent" / "anima2" / "__init__.py"
    tree = ast.parse(init.read_text(encoding="utf-8"))
    statements = [n for n in tree.body if not (isinstance(n, ast.Expr)
                                               and isinstance(n.value, ast.Constant))]
    assert statements == [], "the vendored __init__ must stay import-free"


def test_sync_check_agrees_the_tree_derives_from_source_plus_patches():
    """The real guard: re-derive everything and compare byte for byte."""
    _requires_anima2()
    done = subprocess.run([sys.executable, str(SYNC_SCRIPT), "--check"],
                          capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 0, done.stdout + done.stderr


def test_sync_is_idempotent():
    """Running it twice must change nothing — otherwise `--check` is only ever true
    immediately after a run, and the check is worthless.

    The manifest is restored afterwards. Running the script rewrites `anima2_sha` to
    whatever anima2's HEAD is right now, and a test that leaves the working tree dirty
    is a landmine: the next person to stage their own work picks up a re-vendor they
    never asked for.
    """
    _requires_anima2()
    sources = sorted((REPO / "anima_agent" / "anima2").glob("*.py"))
    before = {p: p.read_bytes() for p in sources}
    manifest_before = VENDORED_JSON.read_bytes()
    try:
        subprocess.run([sys.executable, str(SYNC_SCRIPT)], check=True,
                       capture_output=True, cwd=REPO)
        assert {p: p.read_bytes() for p in sources} == before
    finally:
        VENDORED_JSON.write_bytes(manifest_before)


# --- patch 1: the skills imports ------------------------------------------------


@pytest.mark.parametrize("module", [mock_body, obsview])
def test_patch1_no_module_still_reaches_into_skills(module):
    """`skills/*` is the rule engine. Vendoring anything that imports it would drag in
    the FSMs this project exists to replace (§D10)."""
    source = inspect.getsource(module)
    assert "from .skills." not in source
    assert "from .constants import" in source


def test_patch1_the_constants_carry_the_upstream_values():
    from anima_agent.anima2 import constants

    assert constants.BACKPACK_LAYER == 0x15
    assert constants.BANKBOX_LAYER == 0x1D
    assert constants.GOLD_GRAPHIC == 0x0EED
    assert (constants.BUY_CLILOC, constants.SELL_CLILOC) == (3_006_103, 3_006_104)
    assert constants.BANK_CLILOC == 3_006_105
    assert constants.PAPERDOLL_CLILOC == 3_006_123
    assert constants.PICKUP_RADIUS == 6


def test_patch1_the_spots_are_the_ones_probed_live():
    from anima_agent.anima2 import spots

    assert spots.TRADE_SMITH_SPOT == (2609, 474)
    assert spots.TRADE_HUB == (2610, 474)
    assert spots.BANKER_SPOT == [(2610, 474), (2610, 475)]


# --- patch 2: the bridge ---------------------------------------------------------


def test_patch2_bridge_path_prefers_the_env_var(monkeypatch, tmp_path):
    """§D1: stop guessing. An explicit path beats a path derived from `__file__`, which
    is exactly what broke when these modules were copied."""
    fake = tmp_path / "anima-agent"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setenv("ANIMA_BRIDGE", str(fake))
    assert default_bridge_path() == fake


def test_patch2_bridge_path_counts_parents_from_the_new_depth():
    """`parents[2]` was right one package shallower. The source is asserted rather than
    the behaviour because the fallback only fires with no env var and a built bridge."""
    source = inspect.getsource(default_bridge_path)
    assert "parents[3]" in source
    assert "ANIMA_BRIDGE" in source


def test_patch2_the_default_bridge_path_exists(monkeypatch):
    monkeypatch.delenv("ANIMA_BRIDGE", raising=False)
    try:
        path = default_bridge_path()
    except FileNotFoundError:
        pytest.skip("anima-agent bridge not built — `cargo build -p anima-net`")
    assert path.exists() and os.access(path, os.X_OK)


def test_patch2_ipc_spawn_takes_data_dir_and_stderr():
    params = inspect.signature(IpcBody.spawn).parameters
    assert "data_dir" in params and params["data_dir"].default is None
    assert "stderr" in params and params["stderr"].default is None


def test_patch2_data_dir_rides_as_argv5():
    """§D23: without map data the bridge accepts a `WalkTo` and silently never moves.
    The position in argv is the contract with `agent.rs`, so it is asserted."""
    source = inspect.getsource(IpcBody.spawn)
    assert 'cmd = [str(bridge or default_bridge_path()), host, str(port), username, password]' \
        in source
    assert "cmd.append(str(data_dir))" in source


def test_patch2_stderr_reaches_popen_and_pipe_is_documented_as_forbidden():
    """A `PIPE` nobody drains deadlocks the child once the OS buffer fills. The
    prohibition lives in the docstring because the signature cannot express it."""
    source = inspect.getsource(IpcBody.spawn)
    assert "stderr=stderr," in source
    assert "subprocess.PIPE" in (IpcBody.spawn.__doc__ or "")


def test_patch2_resilient_spawn_forwards_both_to_both_factories():
    """`timed_factory` is the path a RECOVERY takes. A version that only wired the
    cold-start factory would lose the bridge log at the moment it matters most."""
    params = inspect.signature(ResilientIpcBody.spawn).parameters
    assert "data_dir" in params and "stderr" in params
    source = inspect.getsource(ResilientIpcBody.spawn)
    assert source.count("data_dir=data_dir,") == 2
    assert source.count("stderr=stderr,") == 2
    assert "def factory()" in source and "def timed_factory(" in source


def test_patch2_gm_control_spawn_takes_stderr():
    params = inspect.signature(control.GmControl.spawn).parameters
    assert "stderr" in params and params["stderr"].default is None
    assert "stderr=stderr" in inspect.getsource(control.GmControl.spawn)


def test_patch2_resilient_set_deadline_passes_through_and_is_remembered():
    """An episode's wall clock has to survive a reconnect (§D21): a replacement bridge
    that forgot the deadline would go back to blocking forever mid-episode."""
    assert hasattr(ResilientIpcBody, "set_deadline")

    class _Inner:
        def __init__(self):
            self.deadline = "unset"

        def set_deadline(self, deadline):
            self.deadline = deadline

    body = ResilientIpcBody.__new__(ResilientIpcBody)
    body._inner = _Inner()
    body.set_deadline(1234.5)
    assert body._deadline == 1234.5
    assert body._inner.deadline == 1234.5
    # ...and a recovery re-applies the remembered value rather than clearing it.
    assert "candidate.set_deadline(self._deadline)" in inspect.getsource(
        ResilientIpcBody._recover)


def test_patch2_observe_asks_for_a_terrain_window():
    """`agent.rs` only surveys terrain when the observe RPC names a radius, so an
    unpatched `observe` leaves `Observation.terrain` null and the brain blind (§D20)."""
    params = inspect.signature(IpcBody.observe).parameters
    assert params["terrain_radius"].default == 6
    assert '"terrain_radius": terrain_radius' in inspect.getsource(IpcBody.observe)


def test_the_schema_version_is_still_thirty_one():
    """The number the copied `test_ipc_body_protocol.py` tests actually lock."""
    assert SUPPORTED_SCHEMA_VERSION == 31


# --- patches 3, 4, 5: the contract ------------------------------------------------


def test_patch3_journal_entries_keep_the_bridges_resolved_text():
    """§D5: the bridge resolves clilocs for us and anima2 dropped the answer, so every
    localized line reached the brain as tab-separated argument soup."""
    fields = contract.JournalEntry.__dataclass_fields__
    assert fields["display"].default == ""
    assert fields["affix"].default == ""
    assert fields["affix_prepend"].default is False

    entry = JournalEntry.from_dict({
        "serial": 1, "name": "Anima", "text": "3006105\t0", "cliloc": 1042990,
        "display": "Bank container has 0 items, 0 stones", "affix": " *",
        "affix_prepend": True})
    assert entry.display == "Bank container has 0 items, 0 stones"
    assert entry.affix == " *" and entry.affix_prepend is True
    # And an old-shaped payload still parses — the fields are additive.
    assert JournalEntry.from_dict({"serial": 1}).display == ""


def test_patch4_observations_carry_terrain_as_it_arrives():
    assert contract.Observation.__dataclass_fields__["terrain"].default is None
    assert Observation.from_dict({}).terrain is None

    wire = {"origin": [100, 100], "radius": 1, "side": 3, "walk": ".#.......",
            "z": [0] * 9, "doors": [[4, 0x4001]]}
    obs = Observation.from_dict({"terrain": wire})
    assert obs.terrain == wire, "kept verbatim; only the renderer ever reads it"


def test_patch4_the_mock_synthesises_exactly_that_shape():
    """One wire format, two bodies — otherwise the ASCII map the model reads offline is
    not the map it reads live, and scenario M stops being evidence about scenario S."""
    terrain = RoutedMockBody().observe().terrain
    assert set(terrain) == {"origin", "radius", "side", "walk", "z", "doors"}
    assert terrain["radius"] == 6 and terrain["side"] == 13
    assert len(terrain["walk"]) == 13 * 13 == len(terrain["z"])


def test_patch5_say_carries_a_mode_and_omits_it_when_normal():
    """Emitted only when it is not "normal", so a bridge that predates the field still
    accepts everything this brain says — no schema bump implied."""
    assert contract.Say.__dataclass_fields__["mode"].default == "normal"
    assert Say(text="bank").to_dict() == {"type": "Say", "text": "bank"}
    assert Say(text="psst", mode="whisper").to_dict() == {
        "type": "Say", "text": "psst", "mode": "whisper"}


# --- patch 6: the mock extension --------------------------------------------------


def test_patch6_the_mock_extension_is_a_subclass_not_an_edit():
    """Kept out of `mock_body.py` so `--check` can keep proving that file is upstream
    plus a listed patch and nothing else."""
    assert issubclass(RoutedMockBody, MockBody)
    assert "RoutedMockBody" not in inspect.getsource(mock_body)
    assert RoutedMockBody.__module__ == "anima_agent.anima2.mock_ext"


# --- patch 7: the copied tests ----------------------------------------------------


@pytest.mark.parametrize("name", [
    "test_contract.py", "test_mock_body.py", "test_ipc_body_protocol.py", "fake_agent.py"])
def test_patch7_copied_tests_import_the_vendored_package(name):
    source = (REPO / "tests" / name).read_text(encoding="utf-8")
    assert "anima_agent.anima2" in source
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith(("import anima2", "from anima2")):
            raise AssertionError(f"{name}: unrewritten absolute import: {stripped}")


def test_patch7_the_filtered_ipc_tests_dropped_the_rule_engine():
    """The filter is structural, not a hand-picked list of names: anything reaching
    `Agent`/`Persona`/`Planner`/`Skill` goes, everything else stays. What survives is
    ready/spawn/timeout/restart/recovery — the transport and schema lock (§3)."""
    source = (REPO / "tests" / "test_ipc_body_protocol.py").read_text(encoding="utf-8")
    for gone in ("anima2.agent", "anima2.persona", "anima2.planner", "anima2.skills"):
        assert gone not in source
    assert "def test_ready_and_observe" in source
    assert "def test_observe_replaces_dead_subprocess" in source
    assert "def test_agent_drives_ipc_body" not in source

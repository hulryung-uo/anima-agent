#!/usr/bin/env python3
"""Vendor the ten anima2 modules this project builds on, patched, deterministically.

POC-IMPL §3. The alternative — importing `anima2` as a dependency — was rejected in
§D10: the modules we want (`contract`, `mock_body`, `obsview`, ...) drag in
`skills/*`, `agent`, `cognition` and the whole rule engine this project exists to
replace. So we copy ten files, rewrite the handful of lines that reach into
`skills`, and apply ten more patches that the agent needs and anima2 does not.

Patches 8-11 are Phase 1's (PHASE1-IMPL §1.1): the combat half of the observation
that the bridge has always sent and this contract never parsed, the static-map
reader the warrior staging needs, the starter-gold provenance rule, and the three
`MockBody` fields `CombatMockBody` builds a fight on top of.

Patch 12 is Phase 2's (PHASE2-IMPL §4.4) and it lands in a SECOND destination
package, `anima_agent/kb/`: the local keyword index (`wiki.py` + `_textindex.py` +
`circuit_breaker.py`) that `wiki_search`/`wiki_read` read the world-KB pages with.
It is the reason `MODULES` is no longer the whole story — see `KB_MODULES`.

The point of a *script* rather than a one-time copy is `--check`: the vendored tree
is derived, so drift between it and the upstream source is a defect a test can catch
rather than something a reader has to notice. Run it two ways:

    python scripts/sync_anima2.py            # copy + patch + rewrite VENDORED.json
    python scripts/sync_anima2.py --check    # verify only; exit 1 on any difference

Both are idempotent and neither ever writes to the anima2 checkout, which is
read-only as far as this repo is concerned.

Every patch is a literal string substitution with an asserted occurrence count. A
silent no-op patch is the failure mode this design exists to prevent: if upstream
reflows one of these blocks the substitution raises `PatchError` naming the patch,
instead of producing a copy that quietly lacks the change.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEST_PKG = REPO_ROOT / "anima_agent" / "anima2"
#: Patch 12's destination (PHASE2-IMPL §4.4). A second package, not a subdirectory of
#: the first, because what lands here is not part of the body contract: it is the
#: read-only text index the world KB is searched with, and `anima_agent/kb/pages/` —
#: which `scripts/extract_world_kb.py` writes and this script never touches — sits
#: next to it.
DEST_KB = REPO_ROOT / "anima_agent" / "kb"
#: Patch 13's destination (PHASE3-IMPL §4.3). A THIRD package, and the only one nothing
#: in `anima_agent/` may import: it is the ruler, not the agent. `skills/`, `cognition/`
#: and `memory/` are forbidden from reaching it by `tests/test_kernel_guard.py`, and the
#: one module that does import it is `scripts/skill_gate.py`.
DEST_FOUNDRY = REPO_ROOT / "anima_agent" / "foundry"
DEST_TESTS = REPO_ROOT / "tests"
VENDORED_JSON = DEST_PKG / "VENDORED.json"

#: The modules copied verbatim-except-for-patches. `__init__.py` is deliberately NOT
#: here: anima2's own one imports `agent`/`cognition`, so the vendored package keeps
#: the empty file this repo created (POC-IMPL §2).
MODULES = [
    "contract.py",
    "body.py",
    "ipc_body.py",
    "mock_body.py",
    "geometry.py",
    "obsview.py",
    "control.py",
    "live_common.py",
    "cliloc.py",
    # PATCH 9. Phase 1's staging needs `land_walkable`/`walkable_run`/
    # `find_warrior_stand` to ask whether the ground under a shop leg is ground at
    # all (PHASE1-IMPL §1.1, §8.1). The module imports nothing from `skills`, so it
    # comes across whole; only its data root is patched.
    "uomap.py",
]

#: PATCH 12 (PHASE2-IMPL §4.4). The three modules that become `anima_agent/kb/`.
#: `_textindex.py` and `circuit_breaker.py` come across untouched — the first is the
#: scoring `recall` and `wiki_search` share (one place where a ranking is decided,
#: §4.3), the second is a dependency-free utility Phase 2's reflection wants. Only
#: `wiki.py` is patched, and only to remove things: see `patch_kb_wiki`.
KB_MODULES = [
    "wiki.py",
    "_textindex.py",
    "circuit_breaker.py",
]

#: PATCH 13 (PHASE3-IMPL §4.3). The fitness kernel — the third verification stage, and
#: the one the agent may not touch. Four modules of anima2's own `foundry/`, and the
#: list is as short as it is on purpose: §4.3 refuses `archive.py`/`evolve.py`/
#: `descriptor.py`/`life_eval.py` because evolution is Phase 5 and vendoring code
#: nothing calls would make `--check` guard it forever.
#:
#: `fitness.py` and `uoconst.py` come across VERBATIM — the locked weights are "facts
#: of the ruler, not of the agent" (`fitness.py`'s own docstring) and re-deciding them
#: here would be this repo's agent editing its own scorer at vendoring time.
#: `trajectory.py` gets its signal source swapped (see `patch_foundry_trajectory`) and
#: `eval.py` is reduced to its kernel-integrity half (see `patch_foundry_eval`).
FOUNDRY_MODULES = [
    "uoconst.py",
    "trajectory.py",
    "fitness.py",
    "eval.py",
]

#: anima2 tests that come along, because the schema-31 lock is these tests rather
#: than a constant comparison (POC-IMPL §3). `test_ipc_body.py` is filtered down to
#: its protocol half — see `filter_ipc_body_tests`.
TEST_FILES = {
    "tests/test_contract.py": "test_contract.py",
    "tests/test_mock_body.py": "test_mock_body.py",
    "tests/fake_agent.py": "fake_agent.py",
}
IPC_TEST_SOURCE = "tests/test_ipc_body.py"
IPC_TEST_DEST = "test_ipc_body_protocol.py"

#: Names in `test_ipc_body.py` that pull in the anima2 rule engine. Any test or
#: helper that touches one is dropped rather than stubbed: the point of copying
#: these tests is the wire protocol, and `Agent`/`Planner`/`Skill` are exactly the
#: layer this project replaces.
RULE_ENGINE_MODULES = (
    "anima2.agent",
    "anima2.persona",
    "anima2.planner",
    "anima2.skills",
    "anima2.cognition",
)

BANNER = (
    "# GENERATED by scripts/sync_anima2.py — DO NOT EDIT BY HAND.\n"
    "# Vendored from anima2 `{name}` (SHA in VENDORED.json), patches: {patches}.\n"
    "# Change the upstream file or the patch in the script, then re-run the script.\n"
)


class PatchError(RuntimeError):
    """A patch did not apply the expected number of times — upstream moved."""


@dataclass
class Patch:
    """One numbered patch from POC-IMPL §3, and which files it touches."""

    id: int
    summary: str
    files: list[str] = field(default_factory=list)


PATCHES = [
    Patch(1, "skills.{market,harvest,hunt,craft} imports rewritten to .constants",
          ["mock_body.py", "obsview.py"]),
    Patch(2, "ipc_body: bridge path (ANIMA_BRIDGE + parents[3]), spawn(data_dir=, "
             "stderr=) on IpcBody/ResilientIpcBody/GmControl, ResilientIpcBody."
             "set_deadline passthrough, observe(terrain_radius=6)",
          ["ipc_body.py", "control.py"]),
    Patch(3, "contract.JournalEntry gains display/affix/affix_prepend", ["contract.py"]),
    Patch(4, "contract.Observation gains terrain", ["contract.py"]),
    Patch(5, "contract.Say gains mode (omitted from to_dict when normal)", ["contract.py"]),
    Patch(6, "mock extensions live in the hand-written mock_ext.py (RoutedMockBody), "
             "not in the vendored mock_body.py", []),
    Patch(7, "copied tests: absolute anima2.* imports rewritten to anima_agent.anima2.*",
          ["tests"]),
    Patch(8, "contract: DamageEvent/BuffView, and Observation gains war/combatant/"
             "recent_damage/buffs", ["contract.py"]),
    Patch(9, "uomap: the client-data root honours ANIMA_UO_DATA", ["uomap.py"]),
    Patch(10, "live_common gains life_runner.enforce_gold_provenance, verbatim",
          ["live_common.py"]),
    Patch(11, "mock_body.MockBody exposes war/recent_damage/pending_target",
          ["mock_body.py"]),
    Patch(12, "wiki.py + _textindex.py + circuit_breaker.py vendored to anima_agent/kb/; "
              "wiki root is anima_agent/kb/pages (ANIMA_KB_ROOT), the git-writing "
              "file_report half is removed, _EXCLUDED_TOP_DIRS kept",
          ["kb/wiki.py", "kb/_textindex.py", "kb/circuit_breaker.py"]),
    Patch(13, "foundry/{uoconst,fitness}.py vendored verbatim to anima_agent/foundry/; "
              "trajectory.py's signal source swapped to our SensedSnapshot/SensedBody "
              "(TappedSensed, tap_snapshot) with the delta rules untouched and channel "
              "(a)'s gold read as pack + BankBox (§8.4); eval.py reduced to "
              "KernelTamperedError + assert_kernel_clean(kernel_path=anima_agent/foundry)",
          ["foundry/uoconst.py", "foundry/trajectory.py", "foundry/fitness.py",
           "foundry/eval.py"]),
]


def sub(text: str, old: str, new: str, *, where: str, patch: int, count: int = 1) -> str:
    """Replace `old` with `new`, asserting it occurred exactly `count` times."""
    found = text.count(old)
    if found != count:
        raise PatchError(
            f"patch {patch} on {where}: expected {count} occurrence(s) of\n"
            f"---\n{old}\n---\nbut found {found}. Upstream anima2 moved; "
            f"update scripts/sync_anima2.py."
        )
    return text.replace(old, new)


# --- patch 1 -------------------------------------------------------------------

_SKILLS_IMPORT = re.compile(r"from \.skills\.(?:market|harvest|hunt|craft) import ")


def patch_skills_imports(text: str, where: str) -> str:
    patched, n = _SKILLS_IMPORT.subn("from .constants import ", text)
    if n == 0:
        raise PatchError(f"patch 1 on {where}: no `.skills.*` imports found")
    return patched


# --- patch 2 -------------------------------------------------------------------


def patch_ipc_body(text: str) -> str:
    where = "ipc_body.py"

    # (a) The bridge path. `parents[2]` was right in anima2, where this module sits at
    # `anima2/anima2/ipc_body.py`; here it sits one package deeper. An explicit
    # `ANIMA_BRIDGE` wins over both, because §D1 is really "stop guessing".
    text = sub(
        text,
        '''def default_bridge_path() -> Path:
    """Locate the built `anima-agent` binary in the sibling anima-client repo."""
    root = Path(__file__).resolve().parents[2] / "anima-client" / "target"''',
        '''def default_bridge_path() -> Path:
    """Locate the built `anima-agent` binary — `ANIMA_BRIDGE` first, then the sibling repo.

    VENDORED PATCH 2. Two changes, one cause (POC-IMPL §D1): a path derived from
    `__file__` breaks the moment the module is copied, and this copy is one package
    deeper than the original, so the sibling-repo root is `parents[3]`. The env
    override exists so nobody has to count parents again.
    """
    override = os.environ.get("ANIMA_BRIDGE")
    if override:
        return Path(override)
    root = Path(__file__).resolve().parents[3] / "anima-client" / "target"''',
        where=where,
        patch=2,
    )

    # (b) IpcBody.spawn gains data_dir (argv[5]) and stderr.
    text = sub(
        text,
        """        pump_ms: int = 200,
        response_timeout_s: float = 30.0,
        monitor_port: int | None = None,
    ) -> IpcBody:
        cmd = [str(bridge or default_bridge_path()), host, str(port), username, password]""",
        '''        pump_ms: int = 200,
        response_timeout_s: float = 30.0,
        monitor_port: int | None = None,
        data_dir: str | Path | None = None,
        stderr: IO[str] | int | None = None,
    ) -> IpcBody:
        """VENDORED PATCH 2 adds `data_dir` and `stderr` (POC-IMPL §D23).

        `data_dir` rides as argv[5]: it is the bridge's map/speech/cliloc root, and
        without map data a `WalkTo` is silently a no-op — the failure looks like a
        model that will not walk.

        `stderr` is handed straight to `Popen`. **Never pass `subprocess.PIPE`**:
        nothing in this class drains that pipe, so a bridge that logs enough fills
        the OS buffer and deadlocks the child. Pass an open file (the run's
        `bridge.log`) or leave it inherited.
        """
        cmd = [str(bridge or default_bridge_path()), host, str(port), username, password]
        if data_dir is not None:
            cmd.append(str(data_dir))''',
        where=where,
        patch=2,
    )
    text = sub(
        text,
        """        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,  # line-buffered
            env=env,
        )""",
        """        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            bufsize=1,  # line-buffered
            env=env,
        )""",
        where=where,
        patch=2,
    )

    # (c) observe() asks for the terrain window (POC-IMPL §D20). The bridge treats a
    # missing `terrain_radius` as its own default and a radius of 0 as "no terrain",
    # so naming it here is the difference between a map and a blind brain.
    text = sub(
        text,
        """    def observe(self) -> Observation:
        # Ingest whatever the server has sent since last time, then snapshot.
        self._rpc({"cmd": "pump", "ms": self._pump_ms})
        reply = self._rpc({"cmd": "observe"})""",
        """    def observe(self, terrain_radius: int = 6) -> Observation:
        # Ingest whatever the server has sent since last time, then snapshot.
        # VENDORED PATCH 2: request the walkability window too. `agent.rs` only
        # surveys terrain when the observe RPC names a radius, so omitting this
        # leaves `Observation.terrain` null and the brain cannot tell a wall from
        # open ground (POC-IMPL §D20).
        self._rpc({"cmd": "pump", "ms": self._pump_ms})
        reply = self._rpc({"cmd": "observe", "terrain_radius": terrain_radius})""",
        where=where,
        patch=2,
    )

    # (d) ResilientIpcBody remembers a caller's deadline so a replacement bridge gets
    # it too — an episode wall-clock must survive a reconnect (POC-IMPL §D21).
    text = sub(
        text,
        """        self._lease = lease
        self._timed_factory = timed_factory""",
        """        self._lease = lease
        self._timed_factory = timed_factory
        # VENDORED PATCH 2: the caller's own deadline, re-applied to every
        # replacement body. `None` until someone sets one.
        self._deadline: float | None = None""",
        where=where,
        patch=2,
    )
    text = sub(
        text,
        """    def abort_current_bridge(self) -> None:""",
        '''    def set_deadline(self, deadline: float | None) -> None:
        """VENDORED PATCH 2: pass an absolute monotonic deadline through to the
        current bridge, and remember it so a bridge installed by a later recovery
        inherits it. Without the memory, a reconnect silently returns the body to
        "block forever" in the middle of a deadline-bounded episode."""
        self._deadline = deadline
        self._inner.set_deadline(deadline)

    def abort_current_bridge(self) -> None:''',
        where=where,
        patch=2,
    )
    text = sub(
        text,
        """            if hasattr(candidate, "set_deadline"):
                candidate.set_deadline(None)
            self._inner = candidate""",
        """            if hasattr(candidate, "set_deadline"):
                # VENDORED PATCH 2: the OUTAGE deadline is done with, but the
                # caller's own deadline (if any) still applies to the new bridge.
                candidate.set_deadline(self._deadline)
            self._inner = candidate""",
        where=where,
        patch=2,
    )

    # (e) ResilientIpcBody.spawn forwards data_dir/stderr to BOTH factories — the
    # timed one is the path a recovery takes, so omitting it there would lose the
    # bridge log exactly when it is most wanted.
    text = sub(
        text,
        """        sleeper: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        monitor_port: int | None = None,
    ) -> ResilientIpcBody:
        lease = _AccountLease(host, port, username)

        def factory() -> IpcBody:
            return IpcBody.spawn(
                host,
                port,
                username,
                password,
                bridge=bridge,
                pump_ms=pump_ms,
                response_timeout_s=response_timeout_s,
                monitor_port=monitor_port,
            )

        def timed_factory(remaining_s: float) -> IpcBody:
            return IpcBody.spawn(
                host,
                port,
                username,
                password,
                bridge=bridge,
                pump_ms=pump_ms,
                response_timeout_s=min(response_timeout_s, max(0.001, remaining_s)),
                monitor_port=monitor_port,
            )""",
        '''        sleeper: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        monitor_port: int | None = None,
        data_dir: str | Path | None = None,
        stderr: IO[str] | int | None = None,
    ) -> ResilientIpcBody:
        """VENDORED PATCH 2 adds `data_dir`/`stderr`, forwarded to BOTH factories.

        `timed_factory` is the one a recovery uses, so a version that only wired the
        cold-start path would drop the bridge log at the exact moment the run needs
        it: the reconnect. Same `subprocess.PIPE` prohibition as `IpcBody.spawn`.
        """
        lease = _AccountLease(host, port, username)

        def factory() -> IpcBody:
            return IpcBody.spawn(
                host,
                port,
                username,
                password,
                bridge=bridge,
                pump_ms=pump_ms,
                response_timeout_s=response_timeout_s,
                monitor_port=monitor_port,
                data_dir=data_dir,
                stderr=stderr,
            )

        def timed_factory(remaining_s: float) -> IpcBody:
            return IpcBody.spawn(
                host,
                port,
                username,
                password,
                bridge=bridge,
                pump_ms=pump_ms,
                response_timeout_s=min(response_timeout_s, max(0.001, remaining_s)),
                monitor_port=monitor_port,
                data_dir=data_dir,
                stderr=stderr,
            )''',
        where=where,
        patch=2,
    )
    return text


def patch_control(text: str) -> str:
    """GmControl.spawn gains `stderr` — the staging bridge needs its own log too."""
    return sub(
        text,
        """        bridge: str | None = None,
    ) -> GmControl:
        return cls(IpcBody.spawn(host, port, username, password, bridge=bridge, pump_ms=400))""",
        '''        bridge: str | None = None,
        stderr: object | None = None,
    ) -> GmControl:
        """VENDORED PATCH 2: `stderr` for the GM bridge's own log file.

        The staging bridge fails in ways only its stderr explains (a `[` command the
        account may not run, a missing map). Same `subprocess.PIPE` prohibition as
        `IpcBody.spawn` — pass a file.
        """
        return cls(IpcBody.spawn(host, port, username, password, bridge=bridge,
                                 pump_ms=400, stderr=stderr))''',
        where="control.py",
        patch=2,
    )


# --- patches 3, 4, 5 -----------------------------------------------------------


def patch_contract(text: str) -> str:
    where = "contract.py"

    # (3) The bridge already resolves clilocs and this dataclass threw the answer
    # away (POC-IMPL §D5). `text` for a localized line is raw tab-separated args, so
    # without `display` the report shows "3006105\t0\t0" where the shard shows words.
    text = sub(
        text,
        '''    cliloc: int = 0

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> JournalEntry:
        return cls(
            serial=d.get("serial", 0),
            name=d.get("name", ""),
            text=d.get("text", ""),
            msg_type=d.get("msg_type", 0),
            hue=d.get("hue", 0),
            cliloc=d.get("cliloc", 0),
        )''',
        '''    cliloc: int = 0
    # VENDORED PATCH 3 (POC-IMPL §D5). The bridge resolves clilocs for us and sends
    # the result as `display`; anima2's parser dropped it, so every localized line
    # reached the brain as tab-separated argument soup. `affix`/`affix_prepend` are
    # the 0xCC variant's extra text and which side of `display` it belongs on.
    display: str = ""
    affix: str = ""
    affix_prepend: bool = False

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> JournalEntry:
        return cls(
            serial=d.get("serial", 0),
            name=d.get("name", ""),
            text=d.get("text", ""),
            msg_type=d.get("msg_type", 0),
            hue=d.get("hue", 0),
            cliloc=d.get("cliloc", 0),
            display=d.get("display", ""),
            affix=d.get("affix", ""),
            affix_prepend=bool(d.get("affix_prepend", False)),
        )''',
        where=where,
        patch=3,
    )

    # (4) Terrain. Kept as the raw wire dict on purpose: this is the largest field in
    # an observation and only `obs/terrain.py` ever reads it, so parsing it into
    # objects here would cost every observation to serve one renderer.
    text = sub(
        text,
        """    # Current facet: 0=Felucca, 1=Trammel, ... Mirrors anima-core `map_index`.
    map_index: int = 0""",
        """    # Current facet: 0=Felucca, 1=Trammel, ... Mirrors anima-core `map_index`.
    map_index: int = 0
    # VENDORED PATCH 4 (POC-IMPL §D20): the local walkability window, as it arrives
    # on the wire and no further —
    #   {"origin": [ox, oy], "radius": r, "side": 2r+1,
    #    "walk": "..#..", "z": [...], "doors": [[index, serial], ...]}
    # with tile (x, y) at index `(y - oy) * side + (x - ox)` and '#' meaning not
    # walkable. `origin` is the window's TOP-LEFT CORNER — `anima-core`'s
    # `TerrainView` documents it as "the player minus `radius` on both axes, clamped
    # at the map origin". POC-IMPL §3 wrote the index as `(y-oy+r)*side + (x-ox+r)`,
    # which double-counts the radius; that was corrected on Day 4 after the shard's
    # maps came back offset by six tiles in both axes. The clamp is the second reason
    # not to assume the centre: near a map edge the window stops moving and the player
    # sits off-centre inside it.
    # `None` when the bridge has no map data loaded or the caller did not ask
    # (`IpcBody.observe(terrain_radius=0)`), which is a real state the brain must be
    # able to see: no terrain is not the same as no walls.
    terrain: dict | None = None""",
        where=where,
        patch=4,
    )
    text = sub(
        text,
        """            map_index=int(d.get("map_index", 0)),
        )""",
        """            map_index=int(d.get("map_index", 0)),
            terrain=d.get("terrain"),
        )""",
        where=where,
        patch=4,
    )

    # (5) `Say.mode`. Omitted from the wire when normal, so a bridge that predates
    # the field still accepts everything this brain says.
    text = sub(
        text,
        '''@dataclass
class Say(Action):
    text: str
    type: str = field(default="Say", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {"type": "Say", "text": self.text}''',
        '''@dataclass
class Say(Action):
    """Speak. VENDORED PATCH 5 adds `mode` — anima-client's optional speech mode
    ("whisper"/"yell"/"emote"), added in schema 17 and never surfaced here.

    `to_dict` emits the key ONLY when it is not "normal": the bridge's own
    deserializer treats an absent `mode` as plain speech, so the default path stays
    byte-identical to what anima2 sends and no schema bump is implied.
    """

    text: str
    mode: str = "normal"
    type: str = field(default="Say", init=False)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"type": "Say", "text": self.text}
        if self.mode != "normal":
            d["mode"] = self.mode
        return d''',
        where=where,
        patch=5,
    )
    return patch_contract_combat(text)


# --- patch 8: the combat half of an observation ---------------------------------


def patch_contract_combat(text: str) -> str:
    """`war` / `combatant` / `recent_damage` / `buffs` on `Observation`.

    The bridge has been sending all four since schema 17 or earlier
    (`anima-contract-json/src/lib.rs:650,669,671,683`) and this dataclass has never
    parsed them, so a brain reading only `Observation` could not tell whether it was
    in war mode, who it was swinging at, or that anything had hit it. Nothing on the
    Rust side changes for Phase 1 — this patch is the whole of it (PHASE1-IMPL §0).

    `recent_damage` is a list of `DamageEvent(seq, serial, amount)` meaning **`serial`
    took `amount` HP** — the 0x0B packet's own sense, per `anima_core::World::
    push_damage`. It is NOT "who hit me": a hit on us arrives with OUR serial. The
    buffer is the full capped ring every poll, not a delta, so a consumer dedupes on
    the monotonic `seq`.
    """
    where = "contract.py"
    text = sub(
        text,
        '''@dataclass
class Observation:
    """A perception snapshot. ``mobiles`` and ``items`` are sorted by distance."""''',
        '''@dataclass
class DamageEvent:
    """One 0x0B damage event: **`serial` took `amount` HP** at monotonic `seq`.

    VENDORED PATCH 8. The direction is the trap: the packet names the mobile that was
    HURT, not the one that swung, so a hit taken by the player arrives as
    `(seq, player_serial, amount)`. Attribution to an attacker is the reader's job
    (`Observation.combatant` and who is standing next to you), not this field's.

    `seq` comes from `anima_core::World::damage_seq` and only ever grows within one
    bridge process; every observation carries the whole capped ring rather than a
    delta, so a consumer accumulates by `seq` and resets the cursor on a reconnect.
    """

    seq: int
    serial: int
    amount: int

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DamageEvent:
        return cls(
            seq=int(d.get("seq", 0)),
            serial=int(d.get("serial", 0)),
            amount=int(d.get("amount", 0)),
        )


@dataclass
class BuffView:
    """One buff/debuff icon, exactly the three keys `lib.rs::buff_json` sends.

    VENDORED PATCH 8. `icon` is the `BuffIconType` id off the wire and the upsert
    key; `name` is anima-core's short English fallback (the real name lives in a
    cliloc this side would have to resolve); `dur` is the server's duration in
    seconds, `0` meaning no timer. The richer cliloc fields on the Rust struct are
    deliberately not mirrored — nothing here reads them, and a field this side never
    fills is a field that will one day be believed.
    """

    icon: int = 0
    name: str = ""
    dur: int = 0

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BuffView:
        return cls(
            icon=int(d.get("icon", 0)),
            name=d.get("name", ""),
            dur=int(d.get("dur", 0)),
        )


@dataclass
class Observation:
    """A perception snapshot. ``mobiles`` and ``items`` are sorted by distance."""''',
        where=where,
        patch=8,
    )
    text = sub(
        text,
        """    terrain: dict | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Observation:""",
        """    terrain: dict | None = None
    # VENDORED PATCH 8 (PHASE1-IMPL §1.1). Four keys the bridge has always sent and
    # this contract dropped on the floor.
    # `war`: our own war mode — the server only swings while it is on, so a brain
    # that cannot see it cannot explain why its `Attack` did nothing (`lib.rs:670`).
    # `combatant`: the serial we are currently fighting, `None` when not fighting
    # (`lib.rs:672`).
    # `recent_damage`: the capped 0x0B ring, oldest first — `serial` TOOK `amount`
    # (`lib.rs:604-608`). Dedupe on `seq`; this is the whole buffer, not a delta.
    # `buffs`: the buff/debuff icon bar (`lib.rs:650`), which is how poison is
    # visible at all — `PlayerView.poisoned` is a coarse boolean.
    war: bool = False
    combatant: int | None = None
    recent_damage: list[DamageEvent] = field(default_factory=list)
    buffs: list[BuffView] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Observation:""",
        where=where,
        patch=8,
    )
    text = sub(
        text,
        """            terrain=d.get("terrain"),
        )""",
        """            terrain=d.get("terrain"),
            war=bool(d.get("war", False)),
            combatant=d.get("combatant"),
            recent_damage=[DamageEvent.from_dict(x) for x in d.get("recent_damage", [])],
            buffs=[BuffView.from_dict(b) for b in d.get("buffs", [])],
        )""",
        where=where,
        patch=8,
    )
    return text


# --- patch 9: the static map reader --------------------------------------------


def patch_uomap(text: str) -> str:
    """One line: where the client data lives.

    anima2 hardcodes `~/dev/uo/uo-resource`, which is right on the one machine that
    repo has ever run on and wrong everywhere else — and this module is the only
    vendored file that reads the UO install at all, so a missing directory here is a
    `FileNotFoundError` from deep inside a staging call rather than a legible skip.
    `ANIMA_UO_DATA` is the same escape hatch patch 2 gave the bridge path: stop
    guessing, and let a test or a CI runner say where the `.mul` files are.

    Read once at import, and the module-level name stays the only reference, so a
    test that wants a different root sets `uomap.UO_DATA` (and clears
    `uomap._tiledata_raw`, which is a cache of one file's bytes).
    """
    return sub(
        text,
        '''import struct
from dataclasses import dataclass
from pathlib import Path

UO_DATA = Path.home() / "dev" / "uo" / "uo-resource"''',
        """import os
import struct
from dataclasses import dataclass
from pathlib import Path

# VENDORED PATCH 9 (PHASE1-IMPL §1.1): `ANIMA_UO_DATA` first, then anima2's own
# default. `tiledata.mul`, `map0LegacyMUL.uop` and `staidx0/statics0.mul` are all
# read from here, and `land_walkable` is load-bearing — it is what stops the warrior
# staging from putting a shop leg in a lake (`uomap.land_walkable`'s own docstring).
UO_DATA = Path(os.environ.get("ANIMA_UO_DATA")
               or Path.home() / "dev" / "uo" / "uo-resource")""",
        where="uomap.py",
        patch=9,
    )


# --- patch 10: starter-gold provenance -----------------------------------------


def extract_function(text: str, name: str, *, where: str, patch: int) -> str:
    """The exact source lines of a top-level `def name`, docstring and all.

    Read out of the file rather than retyped, because patch 10's whole claim is
    "verbatim": a hand-copied body would drift from `life_runner.py` silently and
    `--check` would keep saying the tree is clean.
    """
    tree = ast.parse(text)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            lines = text.splitlines()
            return "\n".join(lines[node.lineno - 1:node.end_lineno])
    raise PatchError(f"patch {patch}: {where} has no top-level `def {name}`")


def patch_live_common(text: str, source_root: Path) -> str:
    """Bring `life_runner.enforce_gold_provenance` across, next to `wipe_area`.

    PHASE1-IMPL §1.1 patch 10. `life_runner.py` itself is NOT vendorable — it imports
    `capabilities`, `obsview`, and the whole `LifeSpec`/`LifeRunner` harness, which is
    the brain this project replaces — but the twelve lines that delete a fresh
    account's starter coins are a staging step, not a rule, and §8.1 step 7 runs them
    before any seed is granted. Without it a day that banks the account's own arrival
    gold reports it as earned; anima2 shipped exactly that readout once (a carpenter
    "earned" 940) and it is the reason the function exists at all.

    It lands beside `wipe_area` because that is the other thing every staged scenario
    does to the world before an agent sees it, and because `live_common` is already
    the module holding the shared staging conventions.
    """
    where = "live_common.py"
    body = extract_function(
        (source_root / "anima2" / "life_runner.py").read_text(encoding="utf-8"),
        "enforce_gold_provenance", where="life_runner.py", patch=10)
    text = sub(
        text,
        """from .contract import Action, Observation
from .control import GmControl""",
        """from .constants import BACKPACK_LAYER, GOLD_GRAPHIC
from .contract import Action, Observation
from .control import GmControl""",
        where=where,
        patch=10,
    )
    return sub(
        text,
        """    wipe_bounds(gm, cx - radius, cy - radius, cx + radius, cy + radius, z)


def print_gate_verdict(""",
        """    wipe_bounds(gm, cx - radius, cy - radius, cx + radius, cy + radius, z)


# VENDORED PATCH 10: copied verbatim from anima2 `life_runner.py` by
# `scripts/sync_anima2.py::patch_live_common`, which reads the source rather than
# retyping it. `BACKPACK_LAYER`/`GOLD_GRAPHIC` come from `.constants` here, the same
# rewrite patch 1 makes everywhere else.
""" + body + """


def print_gate_verdict(""",
        where=where,
        patch=10,
    )


# --- patch 11: the mock's combat surface ---------------------------------------


def patch_mock_body(text: str) -> str:
    """Three fields `CombatMockBody` needs `MockBody` to own.

    PHASE1-IMPL §1.1 patch 11. They go in the vendored file rather than the subclass
    because `observe()` is where they have to reach the `Observation`, and overriding
    `observe()` to re-do the whole snapshot in `mock_ext.py` would fork the one method
    every existing `MockBody` fixture depends on. Everything ABOVE these three — the
    creatures, the corpses, the bandage timer — stays in `mock_ext.py` under patch 6.

    All three are inert by default, so every anima2 `MockBody` fixture observes
    exactly what it observed before.
    """
    where = "mock_body.py"
    text = sub(
        text,
        """    #: Every action the agent asked for, in order — the mock's only way to prove a
    #: repair was actually ATTEMPTED rather than merely decided.
    actions: list = field(default_factory=list)""",
        """    #: Every action the agent asked for, in order — the mock's only way to prove a
    #: repair was actually ATTEMPTED rather than merely decided.
    actions: list = field(default_factory=list)
    # VENDORED PATCH 11 (PHASE1-IMPL §1.1, §7). The three observation slots a fight
    # needs, owned here because `observe()` below is the only place they can be put
    # on an `Observation`. `CombatMockBody` in `mock_ext.py` drives them; on their
    # own they are inert and every existing fixture sees what it saw before.
    #: War mode. The server only swings while this is on, so `attack` has to be able
    #: to turn it on and read back that it did.
    war: bool = False
    #: The 0xB damage ring, as `contract.DamageEvent` — `serial` TOOK `amount`.
    recent_damage: list = field(default_factory=list)
    #: An outstanding target cursor (`contract.TargetCursor`), `None` when the server
    #: is not waiting on one. A bandage is a two-packet move and the second packet
    #: has nothing to answer without this.
    pending_target: object | None = None""",
        where=where,
        patch=11,
    )
    return sub(
        text,
        """        return Observation(player=self.player, mobiles=mobiles, items=items,
                           new_journal=new, gumps=list(self.gumps),
                           shop_buy=self.shop_buy, shop_sell=self.shop_sell,
                           popup=self.popup)""",
        """        return Observation(player=self.player, mobiles=mobiles, items=items,
                           new_journal=new, gumps=list(self.gumps),
                           shop_buy=self.shop_buy, shop_sell=self.shop_sell,
                           popup=self.popup,
                           # VENDORED PATCH 11.
                           war=self.war, pending_target=self.pending_target,
                           recent_damage=list(self.recent_damage))""",
        where=where,
        patch=11,
    )


# --- patch 12 ------------------------------------------------------------------


def patch_kb_wiki(text: str) -> str:
    """`anima2/wiki.py` -> `anima_agent/kb/wiki.py`: same index, no write half.

    PHASE2-IMPL §4.4 asks for three edits and every one of them is a DELETION or a
    default change; nothing is added, because the value of this module is that its
    ranking is the one anima2 measured against 2,412 real pages and the one `recall`
    will share (§4.3).

    (a) The root becomes `anima_agent/kb/pages`, overridable with `ANIMA_KB_ROOT`.
        Upstream's `parents[2] / "uowiki" / "src" / "content" / "docs"` would resolve
        to a sibling checkout whose git state a day loop must not depend on.
    (b) `file_report` and everything only it uses — `repo_root`, `_default_repo_root`,
        `_claim_fingerprint`, the `CircuitBreaker` dedup gate, and the `datetime`/
        `hashlib`/`subprocess` imports — are removed. §4.3 reason 2: a tool that
        `git commit`s is not a permission a character being played gets, and
        vendoring it unused would leave a `git` subprocess one typo away from a live
        day. `_resolve_page` STAYS: it is a pure read (`root/<slug>.md`), it is what
        `wiki_read` resolves a slug with, and rewriting it one layer up would be the
        same three lines with none of the history. The assertion at the end of this
        function is what makes "no git path survived" checkable rather than believed.
    (c) `_EXCLUDED_TOP_DIRS` stays exactly as upstream has it. Our tree has no `ko/`
        or `ja/` today; the day this root is pointed at `../uowiki` it does, and
        §4.3 reason 3 is that the MCP server's search — which lacks this — can rank
        a Korean page first for an English query.
    """
    where = "kb/wiki.py"

    # (a) The module docstring's read/write-roots note goes with the write half.
    text = sub(
        text,
        '''- **Read root and write root are two independent knobs (PHASE4.md item 1).**
  `search()`/`excerpt()` read from `self.root` (`root=`/`ANIMA2_WIKI_ROOT`, the
  *docs* tree). `file_report()`'s git operations — new in this item, closing
  DESIGN.md §6 item 1's write half — run against a separate `repo_root`
  (`repo_root=`/`ANIMA2_WIKI_REPO_ROOT`, falling back to `self.root.parents[2]`,
  the repo root implied by the standard `<repo>/src/content/docs` layout,
  guarded against a short/relative `self.root`). Neither implies the other —
  a test or a live script can point reads and writes at two independently
  chosen fixture trees.''',
        '''- **VENDORED PATCH 12 (PHASE2-IMPL §4.4): read-only, and the root is ours.**
  The tree this indexes is `anima_agent/kb/pages/` — twelve generated pages
  extracted from `../servuo` by `scripts/extract_world_kb.py`, not a sibling
  checkout — and the write half (`file_report`, which `git commit`s a discrepancy
  report) is removed rather than merely left uncalled. A day loop must not depend
  on another repo's git state, and a character being played does not get a tool
  that commits.''',
        where=where,
        patch=12,
    )

    text = sub(
        text,
        "import datetime as dt\nimport hashlib\nimport os\nimport re\nimport subprocess\n"
        "import threading",
        "import os\nimport re\nimport threading",
        where=where,
        patch=12,
    )

    text = sub(text, "from .circuit_breaker import CircuitBreaker\n", "",
               where=where, patch=12)

    text = sub(
        text,
        '''#: Default root resolves `../uowiki/src/content/docs` relative to this repo
#: (`anima2/anima2/wiki.py` → `anima2/` (repo root) → its sibling `uowiki/`);
#: override with the `ANIMA2_WIKI_ROOT` env var or the `root=` constructor arg
#: (tests point this at a small fixture tree under `tests/fixtures/wiki`).
_DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "uowiki" / "src" / "content" / "docs"''',
        '''#: VENDORED PATCH 12: the world-KB pages that live beside this module. Twelve files,
#: so the index build is milliseconds and may happen on any thread; override with
#: `ANIMA_KB_ROOT` or the `root=` constructor arg (tests point it at a fixture tree,
#: and pointing it at `../uowiki/src/content/docs` is what `_EXCLUDED_TOP_DIRS` is
#: still here for).
_DEFAULT_ROOT = Path(__file__).resolve().parent / "pages"''',
        where=where,
        patch=12,
    )

    text = sub(
        text,
        '''#: `file_report`'s duplicate-filing cooldown default — PHASE4.md item 1's own
#: "(e.g. 24h wall-clock)" figure. Tests override via `report_cooldown_s=`.
_REPORT_COOLDOWN_S = 86400.0

''',
        "",
        where=where,
        patch=12,
    )

    text = sub(
        text,
        '''def _default_repo_root(root: Path) -> Path:
    """`root.parents[2]` — the wiki repo root implied by the standard
    `<repo>/src/content/docs` layout `root` normally points at — guarded
    against a short/relative `root` (e.g. a two-level-deep `tmp_path`
    fixture) that doesn't have 3 parents: degrades to `root` itself rather
    than raising `IndexError`. `ANIMA2_WIKI_REPO_ROOT`/`repo_root=` exist
    precisely so a test or script can sidestep this default outright when
    the fixture layout doesn't match the real depth."""
    resolved = root.expanduser().resolve()
    parents = resolved.parents
    return parents[2] if len(parents) > 2 else resolved


''',
        "",
        where=where,
        patch=12,
    )

    text = sub(
        text,
        '''def _claim_fingerprint(claim: str) -> str:
    """A stable hash of the normalized claim text — half of `_report_breaker`'s
    `(page, claim_fingerprint)` key, so two different phrasings of the exact
    same underlying claim aren't required to match verbatim... within reason:
    this only normalizes case/whitespace (not a paraphrase detector), matching
    the deliberately narrow "only exact repeats are suppressed" design note in
    PHASE4.md item 1."""
    normalized = " ".join(claim.lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


''',
        "",
        where=where,
        patch=12,
    )

    # (b) The constructor loses every knob the write half needed.
    text = sub(
        text,
        '''    def __init__(
        self,
        root: str | Path | None = None,
        *,
        repo_root: str | Path | None = None,
        report_cooldown_s: float = _REPORT_COOLDOWN_S,
    ) -> None:
        if root is None:
            root = os.environ.get("ANIMA2_WIKI_ROOT") or _DEFAULT_ROOT
        self.root = Path(root).expanduser()
        if repo_root is None:
            repo_root = os.environ.get("ANIMA2_WIKI_REPO_ROOT")
        #: `file_report()`'s git-operations root — independent of `self.root`
        #: (the *read* docs tree). See module docstring "Read root and write
        #: root are two independent knobs."
        self.repo_root = Path(repo_root).expanduser() if repo_root else _default_repo_root(self.root)
        self._lock = threading.Lock()''',
        '''    def __init__(self, root: str | Path | None = None) -> None:
        # VENDORED PATCH 12: `ANIMA_KB_ROOT`, not `ANIMA2_WIKI_ROOT` — this index is
        # over our own generated pages, and a stray anima2 env var pointing it at a
        # 2,412-page checkout would change what every run retrieves.
        if root is None:
            root = os.environ.get("ANIMA_KB_ROOT") or _DEFAULT_ROOT
        self.root = Path(root).expanduser()
        self._lock = threading.Lock()''',
        where=where,
        patch=12,
    )

    text = sub(
        text,
        '''        self.files_read = 0
        #: Filing circuit breaker, keyed on `(page, claim_fingerprint)` — see
        #: `file_report`. `max_failures=1`: this breaker isn't a reliability
        #: retry-backoff (the usual `CircuitBreaker` use, PHASE4.md item 1's own
        #: `circuit_breaker.py` docstring example); it's a dedup/cooldown gate —
        #: a *single* successful filing (via `trip()`, not the failure-counting
        #: path) immediately opens it for `report_cooldown_s`, suppressing any
        #: repeat of that exact `(page, claim)` until the cooldown lapses.
        self._report_breaker = CircuitBreaker(max_failures=1, cooldown_s=report_cooldown_s)''',
        "        self.files_read = 0",
        where=where,
        patch=12,
    )

    # (b) The write half itself. `_resolve_page` survives it — see this function's
    # docstring — so the cut runs from the section banner to that method.
    start = "    # -- write half: filing a discrepancy report (PHASE4.md item 1) ---------"
    end = "    def _resolve_page(self, page: str) -> Path | None:"
    if text.count(start) != 1 or text.count(end) != 1:
        raise PatchError("patch 12 on kb/wiki.py: the write half is not where it was")
    text = text[: text.index(start)] + text[text.index(end):]

    # Names, not prose. `_unique_path`'s docstring still cites
    # `mcp_server.py::file_report` as the algorithm it ports, and that citation is
    # true — patch 7 keeps prose saying "anima2" for the same reason. What must not
    # survive is anything CALLABLE.
    leftover = [name for name in ("def file_report", "subprocess", "repo_root",
                                  "hashlib.", "CircuitBreaker") if name in text]
    if leftover:
        raise PatchError(
            "patch 12 on kb/wiki.py: the write half left "
            f"{', '.join(leftover)} behind — the point of this patch is that no git "
            "path survives it")
    return text


# --- patch 13: the fitness kernel ------------------------------------------------


def extract_node(text: str, name: str, *, where: str, patch: int) -> str:
    """The exact source lines of a top-level `def`/`class` named `name`.

    `extract_function`'s sibling, and it exists for the same reason patch 10 needed
    that one: patch 13 claims two of `eval.py`'s definitions come across VERBATIM, and
    a hand-copied `assert_kernel_clean` would drift from anima2 silently while
    `--check` kept calling the tree clean.
    """
    tree = ast.parse(text)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == name:
            lines = text.splitlines()
            return "\n".join(lines[node.lineno - 1:node.end_lineno])
    raise PatchError(f"patch {patch}: {where} has no top-level `{name}`")


#: What §4.3 keeps of anima2's `eval.py`. NOT `run_eval`/`EvalConfig`/`Scenario`: those
#: drive anima2's own `Agent`/`Planner`/`Skill` — the rule engine this project exists
#: to replace — and the eval harness we need is `scripts/skill_gate.py`, which is ours.
#: What we do need is the half v1 called kernel integrity: refuse to score if the ruler
#: has uncommitted changes.
FOUNDRY_EVAL_KEEP = ("KernelTamperedError", "assert_kernel_clean")

FOUNDRY_EVAL_HEADER = '''"""Kernel integrity — the half of anima2 `foundry/eval.py` this repo keeps.

**VENDORED PATCH 13 (PHASE3-IMPL §4.3).** anima2's `eval.py` is an eval *harness*: it
builds an `Agent` with a `Planner` and anima2 `Skill`s, ticks a fixed window and scores
it. That harness is the rule engine this project replaces, and our equivalent is
`scripts/skill_gate.py`. So what comes across is the two definitions the gate needs
from it and nothing else — `KernelTamperedError` and `assert_kernel_clean`, both read
out of the source by `scripts/sync_anima2.py::extract_node` rather than retyped.

`assert_kernel_clean` is the SECOND of §4.3's two layers of inviolability. The first is
static: `tests/test_kernel_guard.py` proves by AST that no module under
`anima_agent/skills/`, `anima_agent/cognition/` or `anima_agent/memory/` imports
`anima_agent.foundry` at all. This one is dynamic and runs immediately before a
promotion is scored — if the kernel tree has so much as one uncommitted line the
harness **refuses to score**, rather than trusting a ruler that may have been edited
mid-run. anima2's own docstring calls that "defense-in-depth, not load-bearing this
phase"; for us it is load-bearing from the start, and for exactly the reason anima2
wrote down next to it: "it becomes load-bearing the moment a future skill-DSL (Phase 6)
makes mutations touch code." That phase is this one.

The default `kernel_path` is `anima_agent/foundry`, and it is the only line of the two
definitions this repo chose (anima2's own default is `anima2/foundry`).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

__all__ = ["KERNEL_PATH", "KernelTamperedError", "assert_kernel_clean"]

#: PHASE3-IMPL §4.3. Where the ruler lives in THIS repo.
KERNEL_PATH = "anima_agent/foundry"


'''


def patch_foundry_eval(source_root: Path) -> str:
    """`eval.py` reduced to its kernel-integrity half, with our own path as the default."""
    where = "foundry/eval.py"
    text = (source_root / "anima2" / "foundry" / "eval.py").read_text(encoding="utf-8")
    parts = [extract_node(text, name, where=where, patch=13) for name in FOUNDRY_EVAL_KEEP]
    body = "\n\n\n".join(parts)
    body = sub(
        body,
        'def assert_kernel_clean(repo_root: str | Path = ".", '
        'kernel_path: str = "anima2/foundry") -> None:',
        'def assert_kernel_clean(repo_root: str | Path = ".",\n'
        '                        kernel_path: str = KERNEL_PATH) -> None:',
        where=where, patch=13)
    return FOUNDRY_EVAL_HEADER + body + "\n"


#: The class anima2's `trajectory.py` ends with, which patch 13 replaces wholesale.
#: Matched on its opening two lines so the cut is anchored rather than positional.
FOUNDRY_TAPPED_HEAD = (
    'class TappedBody:\n'
    '    """Kernel-owned `Body` wrapper — the mechanism channel (b) taps through.'
)

FOUNDRY_TAP = '''class TappedSensed:
    """Kernel-owned `SensedBody` wrapper — the mechanism channel (b) taps through.

    **VENDORED PATCH 13 (PHASE3-IMPL §4.3).** anima2's `TappedBody` wraps a raw `Body`
    and taps the `Observation`/`Action` pair flowing through it. This wraps the
    `SensedBody` that `BodyLoop` drives, which is the same seam one layer up: still
    `observe()` in and `act()` out, so both tap points are the ones upstream documents,
    but what flows through them is the observation stream our senses are built on —
    what §4.3 means by "신호원을 우리 `SensedSnapshot` 으로". A caller that already
    holds a snapshot rather than a body uses `TrajectoryRecorder.tap_snapshot` instead,
    and that is the entry point `scripts/skill_gate.py` uses: our gate drives the skill
    itself rather than ticking an `Agent`, so it samples one snapshot a tick.

    **None of that touches the delta rules** (§12 R2). `tap_observation` and
    `tap_action` above are byte-identical to anima2's, `items_into_pack`'s baseline fix
    included — that comment is this risk's documentation and re-deriving it here would
    be repeating the mistake it records.

    Everything else forwards to `inner`, reads AND writes: `BodyLoop` sets
    `sensed.tick_s` and `sensed.actor` through this object, and a wrapper that swallowed
    one of those writes would change the behavior of the agent it claims to observe
    passively. Upstream's contract — "byte-for-byte identical to running undecorated" —
    is the whole point of the class, and forwarding `__setattr__` is what it costs here.
    """

    #: The three names that belong to the wrapper rather than to the body it wraps.
    _OWN = ("_inner", "_recorder", "_last_obs")

    def __init__(self, inner: Any, recorder: "TrajectoryRecorder") -> None:
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_recorder", recorder)
        object.__setattr__(self, "_last_obs", None)

    def observe(self) -> Observation:
        obs = self._inner.observe()
        self._recorder.tap_observation(obs)
        object.__setattr__(self, "_last_obs", obs)
        return obs

    def act(self, action: Action, **kwargs: Any) -> None:
        # `SensedBody.act` takes a `by=` keyword our activities pass and anima2's
        # `Body.act` does not have. Forwarded, not dropped.
        if self._last_obs is not None:
            self._recorder.tap_action(action, self._last_obs)
        self._inner.act(action, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_inner"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in TappedSensed._OWN:
            object.__setattr__(self, name, value)
        else:
            setattr(object.__getattribute__(self, "_inner"), name, value)
'''

FOUNDRY_TAP_SNAPSHOT = '''    def tap_snapshot(self, snap: Any, ts: float | None = None) -> None:
        """**VENDORED PATCH 13.** One `SensedSnapshot`, folded through `tap_observation`.

        The signal-source swap §4.3 asks for, and one line on purpose: a second
        implementation of the fold would be a second place the delta rules live, which
        is precisely what §12 R2 forbids. A snapshot taken before the body has observed
        anything carries no observation and is skipped rather than folded as an empty
        world — an empty world would mint a `positions` entry at (0, 0) and a dead
        `hp_samples` reading, and `alive_fraction` would then report a death that never
        happened.
        """
        obs = getattr(snap, "obs", None)
        if obs is None:
            return
        self.tap_observation(obs, ts)

'''


def patch_foundry_trajectory(text: str) -> str:
    """Four changes, one cause: the signal source is ours, the delta rules are theirs.

    PHASE3-IMPL §4.3's table says of `trajectory.py`: "신호원을 우리 `SensedSnapshot`
    으로. **델타 규칙은 한 글자도 안 바꾼다**". Every substitution below is about where
    a number COMES FROM, and none is about what happens to it once it has arrived.
    """
    where = "foundry/trajectory.py"

    # 1. The contract and the GM live in the vendored package here, not beside us.
    text = sub(text,
               "from ..contract import Action, Observation, Walk\nfrom . import uoconst",
               "from ..anima2.contract import Action, Observation, Walk\n"
               "from . import uoconst",
               where=where, patch=13)
    text = sub(text, "    from ..control import GmControl",
               "    from ..anima2.control import GmControl", where=where, patch=13)
    text = sub(text, "from typing import TYPE_CHECKING",
               "from typing import TYPE_CHECKING, Any", where=where, patch=13)

    # 2. Channel (a) may be absent. anima2's recorder always had a GM; stage 1 of our
    #    ladder (§4.1) and every offline test of stage 3 have none, and a kernel that
    #    could only exist beside a live shard would be a kernel nothing can check.
    text = sub(
        text,
        '        self, gm: "GmControl", subject_serial: int, *, '
        'skill_names: Sequence[str] = ("Mining",),',
        '        self, gm: "GmControl | None", subject_serial: int, *,\n'
        '        skill_names: Sequence[str] = (),',
        where=where, patch=13)

    text = sub(
        text,
        '''    def _read_skill_base(self, name: str) -> float:
        val = self.gm.get_property_value(f"Skills.{name}.Base", self.subject_serial)''',
        '''    def _read_skill_base(self, name: str) -> float:
        val = self._get(f"Skills.{name}.Base")''',
        where=where, patch=13)

    # 3. The gold read. `Mobile.TotalGold` is the PACK, not pack + bank.
    text = sub(
        text,
        '''    def _read_gold(self) -> int:
        val = self.gm.get_property_value("TotalGold", self.subject_serial)
        return int(val) if isinstance(val, float) else 0

    def _read_alive(self) -> bool:
        # `None` (no reply / inaccessible property) defaults to alive,
        # matching v1's own "no evidence of death -> assume alive".
        val = self.gm.get_property_value("Hits", self.subject_serial)
        return not (isinstance(val, float) and val <= 0)''',
        '''    def _read_gold(self) -> int:
        """VENDORED PATCH 13: the pack AND the box, because here they are two reads.

        `Mobile.TotalGold` sums the pack only — `BankBox.IsVirtualItem` is true
        (`Server/Items/Containers.cs:22`) and `Mobile.UpdateTotals` skips virtual items
        (`Server/Mobile.cs:6754-6758`). This repo measured that on B1 day 1 and wrote it
        down as `staging/warrior.py::BANK_GOLD_PROPERTY`. anima2 mines and never banks,
        so one read is right for anima2; a warrior who banks would read as a NEGATIVE
        `gold_delta` on exactly the window where the work happened, and §4.3's
        comparison against a do-nothing control would rank the control higher. Two
        `[Get`s, summed. The delta rule that consumes the number is unchanged.
        """
        total = 0
        for prop in ("TotalGold", "BankBox.TotalGold"):
            val = self._get(prop)
            if isinstance(val, (int, float)):
                total += int(val)
        return total

    def _read_alive(self) -> bool:
        # `None` (no reply / inaccessible property) defaults to alive,
        # matching v1's own "no evidence of death -> assume alive".
        val = self._get("Hits")
        return not (isinstance(val, float) and val <= 0)

    def _get(self, prop: str) -> Any:
        """VENDORED PATCH 13: one `[Get`, or `None` when there is no GM to ask.

        A recorder with `gm=None` has no channel (a) at all, and every reading then
        defaults the way an unanswered `[Get` already did upstream — `0.0` of a skill,
        `0` gold, alive. `compute_fitness` still runs and reports the channel (b) terms,
        which is what makes stage 3 computable offline and therefore testable.
        """
        if self.gm is None:
            return None
        return self.gm.get_property_value(prop, self.subject_serial)''',
        where=where, patch=13)

    # 4. The tap itself: a snapshot entry point, and a `SensedBody` wrapper.
    text = sub(
        text,
        "    def tap_action(self, action: Action, pre_obs: Observation) -> None:",
        FOUNDRY_TAP_SNAPSHOT
        + "    def tap_action(self, action: Action, pre_obs: Observation) -> None:",
        where=where, patch=13)

    head = text.find(FOUNDRY_TAPPED_HEAD)
    if head < 0:
        raise PatchError(
            f"patch 13 on {where}: no `TappedBody` class to replace — upstream moved")
    return text[:head] + FOUNDRY_TAP



# --- patch 7 + the AST filter --------------------------------------------------

_ABS_IMPORT = re.compile(r"^(\s*)(from|import) anima2(\.|\b)", re.MULTILINE)


def patch_test_imports(text: str) -> str:
    """Rewrite `anima2.*` imports to `anima_agent.anima2.*` (patch 7).

    Anchored to import statements rather than applied to the whole file, so prose in
    a docstring that happens to say "anima2" keeps saying it — these tests' comments
    cite upstream files by name and rewriting those would make them lie.
    """
    patched, n = _ABS_IMPORT.subn(r"\1\2 anima_agent.anima2\3", text)
    if n == 0:
        raise PatchError("patch 7: no absolute `anima2` imports found")
    return patched


def _bound_names(node: ast.stmt) -> set[str]:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return {node.name}
    if isinstance(node, ast.Assign):
        return {t.id for t in node.targets if isinstance(t, ast.Name)}
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return {node.target.id}
    return set()


def _used_names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def filter_ipc_body_tests(text: str) -> str:
    """Keep only the IpcBody wire-protocol half of anima2's `test_ipc_body.py`.

    A hand-picked list of test names would be a lie waiting to happen — upstream adds
    a test, nobody notices, the copy silently misses it. So the rule is structural:
    anything that reaches the anima2 rule engine (`Agent`, `Persona`, `Planner`,
    `Skill`) is dropped, everything else is kept, and reachability decides which
    helpers come along. What survives is ready/spawn/timeout/restart/recovery — the
    tests that actually lock schema 31 and the transport (POC-IMPL §3).
    """
    tree = ast.parse(text)
    lines = text.splitlines()

    imports = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]
    others = [n for n in tree.body if not isinstance(n, ast.Import | ast.ImportFrom)]

    tainted: set[str] = set()
    for node in imports:
        module = node.module if isinstance(node, ast.ImportFrom) else None
        for alias in node.names:
            name = (alias.asname or alias.name).split(".")[0]
            target = module or alias.name
            if any(target == m or target.startswith(m + ".") for m in RULE_ENGINE_MODULES):
                tainted.add(name)

    defs = {name: node for node in others for name in _bound_names(node)}
    uses = {node: _used_names(node) for node in others}

    # Taint spreads: a helper that builds a `Skill` is as unusable as the import.
    changed = True
    while changed:
        changed = False
        for node in others:
            names = _bound_names(node)
            if names & tainted:
                continue
            if uses[node] & tainted:
                tainted |= names
                changed = bool(names)

    roots = [
        n for n in others
        if isinstance(n, ast.FunctionDef)
        and n.name.startswith("test_")
        and not (_bound_names(n) & tainted)
    ]
    if not roots:
        raise PatchError("ipc_body test filter kept no tests — the filter is wrong")

    keep: set[int] = set()
    frontier = list(roots)
    while frontier:
        node = frontier.pop()
        if id(node) in keep:
            continue
        keep.add(id(node))
        for name in uses[node]:
            dep = defs.get(name)
            if dep is not None and id(dep) not in keep and not (_bound_names(dep) & tainted):
                frontier.append(dep)

    kept = [n for n in others if id(n) in keep]
    # The module docstring rides along regardless — it says what these tests are.
    doc = tree.body[0] if (tree.body and isinstance(tree.body[0], ast.Expr)
                           and isinstance(tree.body[0].value, ast.Constant)
                           and isinstance(tree.body[0].value.value, str)) else None

    live = set()
    for node in kept:
        live |= uses[node]

    def render(node: ast.stmt) -> str:
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        # Walk back over the comment block that introduces the node: in these files
        # the comment IS the explanation, and orphaning it would be the worst kind of
        # lossy copy.
        while start > 1 and lines[start - 2].lstrip().startswith("#"):
            start -= 1
        return "\n".join(lines[start - 1:node.end_lineno]).rstrip()

    out: list[str] = []
    if doc is not None:
        out.append(render(doc))
    for node in imports:
        names = [a for a in node.names if (a.asname or a.name).split(".")[0] in live]
        if not names:
            continue
        kept_node = ast.Import(names=names) if isinstance(node, ast.Import) else ast.ImportFrom(
            module=node.module, names=names, level=node.level)
        out.append(ast.unparse(ast.fix_missing_locations(kept_node)))
    body = "\n\n\n".join(render(n) for n in kept)
    return "\n".join(out) + "\n\n\n" + body + "\n"


# --- assembling the tree -------------------------------------------------------


def _patches_for(name: str) -> list[int]:
    return [p.id for p in PATCHES if name in p.files]


def build(source_root: Path) -> dict[Path, str]:
    """Every generated file, as {absolute path: content}. Pure; touches no disk state."""
    pkg_src = source_root / "anima2"
    out: dict[Path, str] = {}

    for name in MODULES:
        text = (pkg_src / name).read_text(encoding="utf-8")
        if name in ("mock_body.py", "obsview.py"):
            text = patch_skills_imports(text, name)
        if name == "ipc_body.py":
            text = patch_ipc_body(text)
        if name == "control.py":
            text = patch_control(text)
        if name == "contract.py":
            text = patch_contract(text)
        if name == "uomap.py":
            text = patch_uomap(text)
        if name == "live_common.py":
            text = patch_live_common(text, source_root)
        if name == "mock_body.py":
            text = patch_mock_body(text)
        applied = _patches_for(name)
        banner = BANNER.format(
            name=name, patches=", ".join(str(i) for i in applied) if applied else "none")
        out[DEST_PKG / name] = banner + text

    # PATCH 12 (PHASE2-IMPL §4.4). A second destination package. Only `wiki.py` is
    # patched; the other two come across untouched, which is why they are worth
    # vendoring by script at all — `--check` is the thing that notices a hand edit.
    for name in KB_MODULES:
        text = (pkg_src / name).read_text(encoding="utf-8")
        if name == "wiki.py":
            text = patch_kb_wiki(text)
        out[DEST_KB / name] = BANNER.format(name=name, patches="12") + text

    # PATCH 13 (PHASE3-IMPL §4.3). The third destination, and the one with a rule of its
    # own: nothing under `anima_agent/` may import it. `eval.py` is not copied but
    # EXTRACTED — two definitions out of a 656-line harness — so it is built from the
    # source path rather than from `text`.
    foundry_src = pkg_src / "foundry"
    for name in FOUNDRY_MODULES:
        if name == "eval.py":
            text = patch_foundry_eval(source_root)
        else:
            text = (foundry_src / name).read_text(encoding="utf-8")
            if name == "trajectory.py":
                text = patch_foundry_trajectory(text)
        out[DEST_FOUNDRY / name] = (
            BANNER.format(name=f"foundry/{name}", patches="13") + text)

    for rel, dest in TEST_FILES.items():
        text = patch_test_imports((source_root / rel).read_text(encoding="utf-8"))
        out[DEST_TESTS / dest] = BANNER.format(name=rel, patches="7") + text

    ipc_tests = filter_ipc_body_tests(
        (source_root / IPC_TEST_SOURCE).read_text(encoding="utf-8"))
    out[DEST_TESTS / IPC_TEST_DEST] = (
        BANNER.format(name=IPC_TEST_SOURCE, patches="7, AST filter") + patch_test_imports(ipc_tests)
    )
    return out


def manifest(sha: str) -> str:
    doc = {
        "anima2_sha": sha,
        "source": "anima2/anima2",
        "generator": "scripts/sync_anima2.py",
        "files": sorted(MODULES),
        # PATCH 12's second destination. A separate key rather than more entries in
        # `files`, because `files` means "anima_agent/anima2/" everywhere it is read
        # (tests/test_vendored.py asserts its exact contents) and one list holding two
        # destinations would need every reader to know which is which.
        "kb_source": "anima_agent/kb",
        "kb_files": sorted(KB_MODULES),
        "kb_hand_written": ["__init__.py", "pages/ (scripts/extract_world_kb.py)"],
        # PATCH 13's third destination, and a third key for the same reason patch 12
        # needed a second one: `files` means `anima_agent/anima2/` to every reader of
        # this manifest (`tests/test_vendored_phase1.py` asserts its exact contents).
        "foundry_source": "anima_agent/foundry",
        "foundry_files": sorted(FOUNDRY_MODULES),
        "foundry_hand_written": ["__init__.py"],
        "test_files": sorted([*TEST_FILES.values(), IPC_TEST_DEST]),
        "hand_written": ["__init__.py", "constants.py", "spots.py", "mock_ext.py"],
        "patches": [{"id": p.id, "summary": p.summary, "files": p.files} for p in PATCHES],
    }
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def anima2_sha(source_root: Path) -> str:
    out = subprocess.run(
        ["git", "-C", str(source_root), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True)
    return out.stdout.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=REPO_ROOT.parent / "anima2",
                        help="the anima2 checkout to vendor from (read-only)")
    parser.add_argument("--check", action="store_true",
                        help="verify the vendored tree matches source+patches; exit 1 if not")
    args = parser.parse_args(argv)

    source = args.source.resolve()
    if not (source / "anima2" / "contract.py").exists():
        print(f"error: {source} is not an anima2 checkout", file=sys.stderr)
        return 2

    try:
        files = build(source)
    except PatchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    sha = anima2_sha(source)

    if args.check:
        stale = []
        for path, content in files.items():
            if not path.exists():
                stale.append(f"{path.relative_to(REPO_ROOT)}: missing")
            elif path.read_text(encoding="utf-8") != content:
                stale.append(f"{path.relative_to(REPO_ROOT)}: differs from source+patches")
        if not VENDORED_JSON.exists():
            stale.append("anima_agent/anima2/VENDORED.json: missing")
        else:
            recorded = json.loads(VENDORED_JSON.read_text(encoding="utf-8"))
            expected = json.loads(manifest(recorded.get("anima2_sha", "")))
            if recorded != expected:
                stale.append("anima_agent/anima2/VENDORED.json: manifest differs")
            elif recorded.get("anima2_sha") != sha:
                # Not a failure: anima2's HEAD moves for reasons that never touch
                # these nine files, and the content comparison above is the real
                # guard. Worth saying out loud, though.
                print(f"note: vendored at {recorded.get('anima2_sha')[:12]}, "
                      f"anima2 HEAD is now {sha[:12]} (contents still match)")
        if stale:
            print("vendored tree is stale — run `python scripts/sync_anima2.py`:",
                  file=sys.stderr)
            for line in stale:
                print(f"  {line}", file=sys.stderr)
            return 1
        print(f"vendored tree matches anima2 {sha[:12]} + {len(PATCHES)} patches")
        return 0

    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    VENDORED_JSON.write_text(manifest(sha), encoding="utf-8")
    print(f"vendored {len(files)} files from anima2 {sha[:12]} "
          f"with {len(PATCHES)} patches -> {DEST_PKG.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

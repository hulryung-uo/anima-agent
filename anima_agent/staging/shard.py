"""Put a character, a pile of gold and a banker on a real shard (POC-IMPL §10.3).

This is `anima2/live_bank_goal.py:263-319` lifted into a function, with its constants
kept verbatim. That is deliberate and it is the whole value of the file: every number
here — the 15-second GM relogin cooldown, the 400ms pump, the radius-10 wipe, the
observe-3-then-observe-4 rhythm, the detour inside `GmControl.stage` — was paid for
live, usually by a run that failed silently first. Re-deriving them would mean paying
again.

Two things this adds over the original, both from §10.3:

* **Every `command_on` result is checked.** A `[Set X Y Z` that a GM issues from too
  far away replies "That is too far away" and returns False, and the original ignored
  the return value: the skills landed, the items landed, and the character never moved.
  A staging step that quietly did nothing produces an episode that reads as a model
  failure, so anything False here raises `StagingFailed` and the controller records
  `stop="fixture_failed"` (§10.1).

* **The bridge's own stderr is checked for its map data.** Without map data the bridge
  accepts a `WalkTo`, queues a route, and never advances it — a whole episode of a
  model that will not walk (§D23). POC-IMPL §3 wanted `ready.map_loaded` on the wire
  for this; that bridge patch was skipped for this run, so §10.3's stated fallback
  applies and we grep `bridge.log` for the line `agent.rs` prints.

The GM connection is closed before the agent is allowed to start. That is a trust
boundary, not tidiness: anything the GM does is a fact about the fixture, and an open
GM session during an episode would make it impossible to say afterwards which of the
two moved the gold.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from ..anima2 import obsview
from ..anima2.constants import GOLD_GRAPHIC
from ..anima2.control import GmControl
from ..anima2.ipc_body import ResilientIpcBody, default_bridge_path
from ..anima2.live_common import GM_RELOGIN_COOLDOWN_S, fresh_suffix, login_throttle
from ..anima2.spots import BANKER_SPOT
from ..judge import baseline

#: Where the banker is staged. `BANKER_SPOT` is a *route* through the hub and its last
#: waypoint is the tile itself (see `spots.py` on why the hub is a route and not a
#: point).
BANKER_TILE: tuple[int, int] = BANKER_SPOT[-1]

#: Where the character starts: six tiles down the corridor that runs south from the
#: banker. §10.3 asked for 6–8 tiles from the hub "on the east-west line", but the east-
#: west line does not have six connected tiles — the hub sits in a three-tile-wide
#: corridor walled at x=2608 and x=2612 (verified with anima2's `uomap`, see RUNS.md).
#: The corridor that DOES run is north-south at x=2608–2610, flat z=20 for twelve tiles.
#: This tile is on it, six from the banker, so the trip is a real route through a
#: corridor with walls on both sides rather than a step.
START_TILE: tuple[int, int] = (2609, 481)

#: The shard's own data. The bridge defaults to the same path; passing it makes the
#: run record say which files it was.
DEFAULT_DATA_DIR = str(Path.home() / "dev" / "uo" / "uo-resource")

#: Verbatim from `../anima-client/crates/anima-net/src/bin/agent.rs`. The line is
#: `"map data {loaded|not loaded at …}"`, so the space is load-bearing.
MAP_LOADED = "map data loaded"
SPEECH_LOADED = "speech.mul loaded"

#: How long to wait for the bridge's stderr to reach the file before reading it back.
#: stderr is a different pipe from the NDJSON stdout, so the ready event can arrive
#: first.
LOG_SETTLE_S = 2.0

#: anima2's own numbers, unchanged.
PUMP_MS = 400
RESPONSE_TIMEOUT_S = 8.0
WIPE_RADIUS = 10
WIPE_Z = 20
#: Observations between staging and reading the pack, and again after the GM leaves.
SETTLE_AFTER_STAGE = 3
SETTLE_AFTER_GM = 4


class StagingFailed(RuntimeError):
    """The fixture did not come up. Never a model failure — §10.1's `fixture_failed`."""


@dataclass
class StagedScene:
    """A shard, staged and handed over. The GM is already gone."""

    ipc: Any
    serial: int
    account: str
    banker_serial: int | None
    banker_pos: tuple[int, int, int]
    start_pos: tuple[int, int, int]
    bridge_log: Path
    gm_bridge_log: Path
    meta: dict = field(default_factory=dict)


def _pack_gold(obs: Any) -> list:
    """Gold stacks in OUR backpack — owner-filtered, like `obsview` does everywhere.

    A fresh ServUO character carries starting gold, and standing at a bank means every
    neighbour's is in the observation too. Deleting by graphic alone would reach into
    somebody else's pack.
    """
    pack = obsview.pack_serial(obs)
    if pack is None:
        return []
    return [i for i in obs.items if i.graphic == GOLD_GRAPHIC and i.container == pack]


def _require(ok: bool, what: str) -> None:
    if not ok:
        raise StagingFailed(f"staging step failed: {what}")


def stage_bank_scene(
    host: str = "127.0.0.1",
    port: int = 2594,
    *,
    bridge: str | None = None,
    data_dir: str | None = None,
    run_dir: str | Path,
    gold: int = 100,
    suffix: str | None = None,
    start: tuple[int, int] = START_TILE,
    banker_tile: tuple[int, int] = BANKER_TILE,
) -> StagedScene:
    """Log a fresh character in, stage it, put a banker at the bank spot, and leave.

    Returns with the GM disconnected and the character standing on `start` with exactly
    `gold` in its pack and nothing in a bank box — the state `judge.baseline` asserts,
    checked here before the caller ever sees the scene.
    """
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    bridge = bridge or str(default_bridge_path())
    data_dir = data_dir or DEFAULT_DATA_DIR
    account = f"animapoc{suffix or fresh_suffix()}"
    bridge_log = run_dir / "bridge.log"
    gm_bridge_log = run_dir / "gm_bridge.log"
    sx, sy = start
    bx, by = banker_tile

    stderr: IO[Any] = open(bridge_log, "ab", buffering=0)
    ipc = ResilientIpcBody.spawn(
        host, port, account, account,
        bridge=bridge,
        pump_ms=PUMP_MS,
        response_timeout_s=RESPONSE_TIMEOUT_S,
        data_dir=data_dir,
        stderr=stderr,
    )
    try:
        serial = ipc.ready["player"]["serial"]
        _check_bridge_data(bridge_log)
        # ServUO refuses a second login from the same GM account for ~15s after the
        # last one closed. Every live script in anima2 learned this the same way.
        login_throttle(GM_RELOGIN_COOLDOWN_S)

        meta = _stage_with_gm(
            host, port, bridge, gm_bridge_log, ipc, serial, gold,
            sx=sx, sy=sy, bx=bx, by=by)

        # The GM is closed. Everything below this line is the world as the agent will
        # find it — which is the only reason the baseline assertion means anything.
        obs = None
        for _ in range(SETTLE_AFTER_GM):
            obs = ipc.observe()
        settled = baseline(obs, gold)
        if not settled.passed:
            raise StagingFailed(f"baseline after staging: {settled.reason}")

        # Where the banker ACTUALLY stands. `stage_npc` returns the mobile as it was
        # found — before it corrects a drifted `[Add` back onto the requested tile — so
        # the value it hands back can be a tile stale. The run record has to say where
        # the agent will find it, not where it landed first.
        banker_serial = meta.pop("banker_serial_int", None)
        found = next((m for m in obs.mobiles if m.serial == banker_serial), None)
        if found is not None:
            meta["banker_pos"] = [found.pos.x, found.pos.y, found.pos.z]
        meta["banker_serial_int"] = banker_serial

        player = obs.player.pos
        meta.update({
            "account": account,
            "player_serial": f"0x{serial:08X}",
            "start_pos": [player.x, player.y, player.z],
            "requested_start": [sx, sy],
            "data_dir": data_dir,
            "bridge": bridge,
            "shard": f"{host}:{port}",
            "staged_gold": gold,
        })
        return StagedScene(
            ipc=ipc,
            serial=serial,
            account=account,
            banker_serial=meta.get("banker_serial_int"),
            banker_pos=tuple(meta["banker_pos"]),
            start_pos=(player.x, player.y, player.z),
            bridge_log=bridge_log,
            gm_bridge_log=gm_bridge_log,
            meta={k: v for k, v in meta.items() if k != "banker_serial_int"},
        )
    except BaseException:
        # A half-staged scene must not leave a character logged in: ServUO holds the
        # session and the next login for that account is refused.
        try:
            ipc.close()
        finally:
            stderr.close()
        raise


def _check_bridge_data(bridge_log: Path) -> None:
    """§10.3's explicit fallback for the un-patched bridge: read its stderr.

    `ready.map_loaded` would be a machine check on stdout; the bridge patch that adds
    it was skipped for this run (§3), so this greps for the line `agent.rs` prints.
    Loud on purpose — the alternative is an episode that looks like a model refusing to
    walk (§D23).
    """
    deadline = time.monotonic() + LOG_SETTLE_S
    text = ""
    while time.monotonic() < deadline:
        text = bridge_log.read_text(errors="replace")
        if MAP_LOADED in text:
            return
        time.sleep(0.1)
    raise StagingFailed(
        f"map data not loaded — WalkTo would queue routes and never advance them. "
        f"bridge.log tail: {text[-400:]!r}")


def _stage_with_gm(
    host: str, port: int, bridge: str, gm_bridge_log: Path,
    ipc: Any, serial: int, gold: int, *, sx: int, sy: int, bx: int, by: int,
) -> dict:
    """The GM half, `live_bank_goal.py:279-311` with every return value checked."""
    gm_stderr: IO[Any] = open(gm_bridge_log, "ab", buffering=0)
    try:
        with GmControl.spawn(host, port, bridge=bridge, stderr=gm_stderr) as gm:
            gm.hide()
            # A previous run's debris — dropped gold, a banker still standing — would
            # be indistinguishable from this run's staging.
            from ..anima2.live_common import wipe_area

            wipe_area(gm, sx, sy, radius=WIPE_RADIUS, z=WIPE_Z)
            # No skills and no items: this scenario needs neither, but `stage` is still
            # the call that teleports, and its GM detour is what makes a teleport work
            # for an account that has never been staged before (§10.3).
            gx, gy, gz = gm.stage(serial, sx, sy)

            staged = None
            for _ in range(SETTLE_AFTER_STAGE):
                staged = ipc.observe()

            existing = _pack_gold(staged)
            for item in existing:
                _require(gm.command_on("[Delete", item.serial),
                         f"[Delete on gold 0x{item.serial:08X}")
            _require(gm.command_on(f"[AddToPack Gold {gold}", serial),
                     f"[AddToPack Gold {gold}")

            # The banker's tile z has to come from the server, not from the map files:
            # `[Add` at the wrong z drops the NPC through the floor or onto a roof.
            _, _, bz = gm.go(bx, by)
            banker = gm.stage_npc("Banker", bx, by, bz, exclude=serial)
            if banker is None:
                raise StagingFailed(
                    f"no banker settled at ({bx},{by},{bz}) — [Add Banker found nothing")

            return {
                "banker_serial": f"0x{banker.serial:08X}",
                "banker_serial_int": banker.serial,
                "banker_pos": [banker.pos.x, banker.pos.y, banker.pos.z],
                "banker_requested": [bx, by, bz],
                "staged_pos": [gx, gy, gz],
                "starting_gold_deleted": len(existing),
                "gm_account": "hulryung",
            }
    finally:
        gm_stderr.close()

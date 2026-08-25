"""The bridge came up, and it came up with its game data (POC-IMPL §11, §D23).

Day 4's first command. Everything else that day rests on three facts, and two of them
fail *silently*:

* **schema 31.** A version mismatch is loud, so this is the cheap one.
* **map data loaded.** Without it the bridge accepts a `WalkTo`, queues a route, and
  never advances it (`agent.rs`: "WalkTo actions will be accepted but won't path").
  A whole scenario-S episode would read as a model that will not walk.
* **speech.mul loaded.** Without it `say("bank")` reaches nobody, which reads as a
  banker that ignores keywords.

POC-IMPL §3 wanted `ready.map_loaded` on the wire for this, and this run does not have
it: the bridge patch was deliberately skipped (`../anima-client` is another agent's
worktree today), so this uses §10.3's stated fallback and greps the bridge's own stderr
for the two lines `agent.rs` prints. The strings below are copied from that source, not
guessed, and this test is what would notice if they moved.

Marked `live`: needs a running ServUO on 127.0.0.1:2594 and a built bridge.

    uv run pytest -q -m live tests/test_live_handshake.py
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from anima_agent.anima2.ipc_body import SUPPORTED_SCHEMA_VERSION, IpcBody, default_bridge_path
from anima_agent.anima2.live_common import fresh_suffix

pytestmark = pytest.mark.live

HOST = os.environ.get("ANIMA_HOST", "127.0.0.1")
PORT = int(os.environ.get("ANIMA_PORT", "2594"))
DATA_DIR = os.environ.get("ANIMA_DATA_DIR", str(Path.home() / "dev" / "uo" / "uo-resource"))

#: Verbatim from `../anima-client/crates/anima-net/src/bin/agent.rs`. The map line is
#: `"map data {loaded|not loaded at …}"`, so the space matters: `"map data loaded"`
#: matches only the good case.
MAP_LOADED = "map data loaded"
SPEECH_LOADED = "speech.mul loaded"


@pytest.fixture(scope="module")
def handshake(tmp_path_factory):
    """One login, shared by every assertion — a shard login is not free (§10.3)."""
    log_path = tmp_path_factory.mktemp("handshake") / "bridge.log"
    account = f"animahs{fresh_suffix()}"
    with open(log_path, "ab", buffering=0) as stderr:
        body = IpcBody.spawn(
            HOST, PORT, account, account,
            bridge=str(default_bridge_path()),
            pump_ms=400,
            response_timeout_s=8.0,
            data_dir=DATA_DIR,
            stderr=stderr,
        )
        try:
            obs = body.observe()
            # The data lines are printed before the ready event, but stderr is a
            # separate pipe from stdout — give the write a moment to land.
            for _ in range(10):
                if MAP_LOADED in log_path.read_text(errors="replace"):
                    break
                time.sleep(0.2)
            yield body, obs, log_path.read_text(errors="replace")
        finally:
            body.close()


def test_the_bridge_speaks_schema_31(handshake):
    body, _, _ = handshake
    assert body.ready["event"] == "ready"
    assert body.ready["schema_version"] == SUPPORTED_SCHEMA_VERSION == 31


def test_the_login_produced_a_character(handshake):
    body, obs, _ = handshake
    serial = body.ready["player"]["serial"]
    assert isinstance(serial, int) and serial > 0
    assert obs.player.serial == serial
    assert (obs.player.pos.x, obs.player.pos.y) != (0, 0), "a real spawn point"


def test_map_data_is_loaded_or_walk_to_is_a_silent_no_op(handshake):
    """§D23. The failure this catches is the expensive one: a whole episode of a model
    asking to walk and a bridge that queues routes it will never advance."""
    _, _, log = handshake
    assert MAP_LOADED in log, f"bridge.log has no {MAP_LOADED!r}:\n{log[-2000:]}"
    assert "not loaded at" not in log, f"the bridge could not find its data:\n{log[-2000:]}"


def test_speech_data_is_loaded_or_keywords_reach_nobody(handshake):
    """Without this, `say("bank")` reads as a banker that ignores keywords."""
    _, _, log = handshake
    assert SPEECH_LOADED in log, f"bridge.log has no {SPEECH_LOADED!r}:\n{log[-2000:]}"


def test_the_terrain_window_arrives_with_the_observation(handshake):
    """Vendoring patch 2 asks for `terrain_radius=6`; if the RPC ever stopped carrying
    it the map would go blank and only the report would notice."""
    _, obs, _ = handshake
    assert obs.terrain is not None, "no terrain in the observation"
    assert obs.terrain["radius"] == 6
    side = obs.terrain["side"]
    assert side == 13
    assert len(obs.terrain["walk"]) == side * side
    assert set(obs.terrain["walk"]) <= {".", "#"}


def test_the_windows_origin_is_its_top_left_corner(handshake):
    """The Day 4 regression, asserted against the wire rather than against our mock.

    `anima-core`'s `TerrainView` defines `origin` as the player minus `radius` on both
    axes. POC-IMPL §3 wrote the index with the radius added a second time, and because
    `RoutedMockBody` sent the player's own tile as `origin` the two mistakes agreed and
    the whole offline suite passed while every shard map was six tiles out of place.
    Only a real bridge can settle this, so it is settled here.
    """
    _, obs, _ = handshake
    ox, oy = obs.terrain["origin"]
    radius = obs.terrain["radius"]
    assert (ox, oy) == (obs.player.pos.x - radius, obs.player.pos.y - radius)

"""Scenario S — the same bank trip, on a real ServUO shard (POC-IMPL §10.3).

Everything the model sees is the same as scenario M: the same eleven tools, the same
situation report, the same goal sentence, the same judge. What changes is underneath —
a bridge subprocess instead of a dict of `ItemView`s, 400ms per observe instead of
200ms, and a world that answers a bad move with silence rather than with a mock's
convenient nothing.

Which is the point. M proved the harness can express the trip; S is the only thing that
can prove the harness expressed the *shard's* trip. Three differences are the ones worth
watching:

* **The geometry is real.** The banker stands at the top of a three-tile-wide corridor
  and the character starts six tiles down it, so `walk_to` has to route rather than
  step — and if the bridge has no map data it will queue a route and never advance it,
  which `staging/shard.py` refuses to hand over (§D23).
* **The banker is a `BaseVendor`.** Its context menu really is the four entries with
  their own ranges, and a selection outside one really is dropped in silence (§D16).
* **`min_gold` is 100, not 250,** because that is what `[AddToPack Gold 100` puts in
  the pack. The rule is unchanged: box exists, holds it all, pack holds none.

The scenario is built per run rather than imported as a constant, because staging needs
somewhere to put `bridge.log` and that is the run directory.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..staging.shard import (
    BANKER_TILE,
    DEFAULT_DATA_DIR,
    START_TILE,
    stage_bank_scene,
)
from .base import Scenario

#: What the GM puts in the pack, and therefore what a pass requires all of.
STARTING_GOLD = 100

#: The same sentence scenario M is given. Not "go to the bank and deposit": the goal
#: states the outcome and the model works out the procedure, which is the thing the
#: whole PoC is trying to find out (§8).
GOAL = "Deposit all the gold you carry into the bank."

#: The bridge's pump. Every activity budget converts through this, so a tool means the
#: same thing here as it does at the mock's 0.2 (§4).
TICK_S = 0.4
MAX_TURNS = 40
WALL_S = 600.0


def scenario(
    *,
    run_dir: str | Path,
    host: str = "127.0.0.1",
    port: int = 2594,
    bridge: str | None = None,
    data_dir: str | None = None,
    gold: int = STARTING_GOLD,
    suffix: str | None = None,
    start: tuple[int, int] = START_TILE,
    banker_tile: tuple[int, int] = BANKER_TILE,
) -> Scenario:
    """Scenario S, staged into `run_dir`.

    `make_body` returns `(body, meta)`: staging learns things the run record needs — the
    account it made, where the banker actually settled, which data directory the bridge
    read — and none of them exist until it has run.
    """
    staged: dict[str, Any] = {}

    def make_body():
        scene = stage_bank_scene(
            host, port,
            bridge=bridge,
            data_dir=data_dir or DEFAULT_DATA_DIR,
            run_dir=run_dir,
            gold=gold,
            suffix=suffix,
            start=start,
            banker_tile=banker_tile,
        )
        staged["scene"] = scene
        return scene.ipc, dict(scene.meta)

    return Scenario(
        name="shard_bank",
        make_body=make_body,
        goal=GOAL,
        min_gold=gold,
        expected_gold=gold,
        max_turns=MAX_TURNS,
        wall_s=WALL_S,
        tick_s=TICK_S,
        meta={
            "shard": f"{host}:{port}",
            "banker_tile": list(banker_tile),
            "start_tile": list(start),
        },
    )

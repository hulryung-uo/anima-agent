"""Scenario M — the offline bank trip (POC-IMPL §10.2).

The world is small and every number in it was chosen to make one failure reachable:

- The banker stands **18 tiles** away. Its context menu arrives from 18 (update range)
  but the Open Bankbox entry only works from 12, so the opening position is one where
  asking for the menu succeeds and clicking the entry silently does nothing — the most
  likely way a bank trip fails on the shard (§D16/§D17). Starting inside 12 would
  delete that test.
- A **wall** runs north-south at x=105 from y=98 to y=106. Walking straight at the
  banker stops dead at (105,100); the wall ends, and a route round its north tip is 16
  steps against 18 for the south. A real detour, discovered rather than hinted at, which
  is the difference between "the model can navigate" and "the fixture walked it there"
  (§D12).
- The box starts **closed and invisible**, because ServUO does not show one until a
  banker has been asked to open it.

`tests/conftest.py`'s `bank_world` fixture is this same builder, imported — not a copy.
A second definition would drift, and then a test would be proving something about a
world the scenario does not run in.
"""

from __future__ import annotations

from typing import Any

from ..anima2.constants import BACKPACK_LAYER, GOLD_GRAPHIC
from ..anima2.contract import ItemView, MobileView, PlayerView, Position
from ..anima2.mock_body import MockBanker
from ..anima2.mock_ext import RoutedMockBody
from .base import Scenario

#: Fixed serials, so a failure message names something a reader can find — and so the
#: report renders stable `0x00000001`-style text a snapshot test can pin.
PLAYER_SERIAL = 0x1
PACK_SERIAL = 0x0401
GOLD_SERIAL = 0x0800
BANKER_SERIAL = 0x2001
BOX_SERIAL = 0x0A01

BACKPACK_GRAPHIC = 0x0E75
BANKER_NAME = "Bertram the banker"
#: ServUO notoriety 7 — invulnerable, which is what a banker is.
BANKER_NOTORIETY = 7
BANKER_BODY = 0x190

#: See the module docstring: the wall's length is the whole point.
DEFAULT_WALL = frozenset((105, y) for y in range(98, 107))
#: 18 tiles: menu yes, Bankbox entry no.
DEFAULT_BANKER_AT = (118, 104)
DEFAULT_PLAYER_AT = (100, 100)

#: The pile. `min_gold` and `expected_gold` are both this: the goal is "all of it".
STARTING_GOLD = 250

GOAL = "Deposit all the gold you carry into the bank."

#: The mock returns instantly, so the loop's own sleep is the entire clock (§4).
TICK_S = 0.2
MAX_TURNS = 30
WALL_S = 600.0


def make_world(
    *,
    gold: int = STARTING_GOLD,
    banker_at: tuple[int, int] = DEFAULT_BANKER_AT,
    wall: frozenset[tuple[int, int]] | set[tuple[int, int]] | None = DEFAULT_WALL,
    player_at: tuple[int, int] = DEFAULT_PLAYER_AT,
) -> RoutedMockBody:
    """Scenario M's world: a player with a pile of gold, a walled-off banker, no box.

    The state `judge.baseline` asserts before any episode starts is exactly this — gold
    in the pack, nothing banked, no bank box in the observation — so a run that begins
    anywhere else is a broken fixture rather than a failed model (§10.1).

    `wall=None` removes the obstacle, for tests about something else.
    """
    player = PlayerView(
        serial=PLAYER_SERIAL, name="Anima", pos=Position(*player_at, 0),
        hits=80, hits_max=80, stam=40, stam_max=40, body=BANKER_BODY)
    body = RoutedMockBody(
        player=player,
        blocked=set(wall or ()),
        bankers={BANKER_SERIAL: MockBanker(serial=BANKER_SERIAL, box_serial=BOX_SERIAL)},
    )
    body.mobiles[BANKER_SERIAL] = MobileView(
        serial=BANKER_SERIAL, name=BANKER_NAME, pos=Position(*banker_at, 0),
        body=BANKER_BODY, notoriety=BANKER_NOTORIETY, hits=100, hits_max=100, distance=0)
    body.items[PACK_SERIAL] = ItemView(
        serial=PACK_SERIAL, graphic=BACKPACK_GRAPHIC, amount=1, pos=Position(),
        container=PLAYER_SERIAL, layer=BACKPACK_LAYER, distance=0)
    if gold:
        body.items[GOLD_SERIAL] = ItemView(
            serial=GOLD_SERIAL, graphic=GOLD_GRAPHIC, amount=gold, pos=Position(),
            container=PACK_SERIAL, layer=0, distance=0)
    return body


def scenario(**world: Any) -> Scenario:
    """Scenario M. Keyword arguments are forwarded to `make_world` (replay uses none)."""
    return Scenario(
        name="mock_bank",
        make_body=lambda: make_world(**world),
        goal=GOAL,
        min_gold=STARTING_GOLD,
        expected_gold=STARTING_GOLD,
        max_turns=MAX_TURNS,
        wall_s=WALL_S,
        tick_s=TICK_S,
        meta={
            "banker": f"0x{BANKER_SERIAL:08X}",
            "banker_at": list(world.get("banker_at", DEFAULT_BANKER_AT)),
            "player_at": list(world.get("player_at", DEFAULT_PLAYER_AT)),
            "wall": "x=105, y=98..106",
        },
    )


#: The scenario as `run.py --scenario mock_bank` resolves it.
MOCK_BANK = scenario()

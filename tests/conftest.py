"""Shared fixtures. `bank_world` is scenario M's world and every test's starting point.

`bank_world` is a **factory** fixture: ask for it, then call it.

    def test_something(bank_world):
        body = bank_world()                       # the scenario-M fixture, verbatim
        body = bank_world(gold=1)                 # ...with a different pile
        body = bank_world(banker_at=(110, 100))   # ...with the banker in reach

The defaults are not arbitrary and changing them changes what a test proves — see
`make_bank_world` for what each one was chosen to make possible. Everything the
scenario needs is in one place so `tests/test_report.py`, `tests/test_tools_mock.py`
and `tests/test_canned_bank_trip.py` all describe the same world; a test that needs a
different world should pass an argument rather than build its own, so that a change to
the fixture is visibly a change to all of them.
"""

from __future__ import annotations

import pytest

from anima_agent.anima2.constants import BACKPACK_LAYER, GOLD_GRAPHIC
from anima_agent.anima2.contract import ItemView, MobileView, PlayerView, Position
from anima_agent.anima2.mock_body import MockBanker
from anima_agent.anima2.mock_ext import RoutedMockBody

#: Fixed serials, so a failure message names something a reader can find. They are
#: also what the situation report renders as `0x00000001` etc., which is what makes a
#: report snapshot test readable at all.
PLAYER_SERIAL = 0x1
PACK_SERIAL = 0x0401
GOLD_SERIAL = 0x0800
BANKER_SERIAL = 0x2001
BOX_SERIAL = 0x0A01

#: A backpack's graphic. Nothing reads it; the report shows it.
BACKPACK_GRAPHIC = 0x0E75

BANKER_NAME = "Bertram the banker"
#: ServUO notoriety 7 — invulnerable, which is what a banker is.
BANKER_NOTORIETY = 7
#: A human body.
BANKER_BODY = 0x190

#: The wall: a north-south run at x=105, from y=98 to y=106 inclusive.
#:
#: Its length is the whole point. The banker sits east of it and the player west, so
#: walking straight at the banker stops dead at (105, 100) — but the wall ENDS, and a
#: BFS finds the way round its north tip in 16 steps against 18 for the south. A real
#: detour, discovered rather than hinted at, which is what distinguishes "the model can
#: navigate" from "the fixture walked it there" (POC-IMPL §10.2).
DEFAULT_WALL = frozenset((105, y) for y in range(98, 107))

#: 18 tiles from the player. Deliberately: the context menu arrives from 18 (update
#: range) but the Bankbox entry only works from 12, so the world's opening state is one
#: where asking for the menu succeeds and clicking the entry silently does nothing.
#: That gap is the single most likely way a bank trip fails on the shard (§D16/§D17),
#: and starting inside it would delete the test.
DEFAULT_BANKER_AT = (118, 104)


def make_bank_world(
    *,
    gold: int = 250,
    banker_at: tuple[int, int] = DEFAULT_BANKER_AT,
    wall: frozenset[tuple[int, int]] | set[tuple[int, int]] | None = DEFAULT_WALL,
    player_at: tuple[int, int] = (100, 100),
) -> RoutedMockBody:
    """Scenario M's world: a player with a pile of gold, a walled-off banker, no box.

    The baseline the judge asserts before any episode starts is exactly this — gold in
    the pack, nothing banked, no bank box in the observation — so a run that begins
    anywhere else is a broken fixture rather than a failed model (§10.1).

    `wall=None` removes the obstacle entirely, for tests about something else.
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


@pytest.fixture
def bank_world():
    """Scenario M's world, as a factory — see `make_bank_world` for the arguments."""
    return make_bank_world

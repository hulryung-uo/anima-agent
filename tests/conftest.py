"""Shared fixtures. `bank_world` is scenario M's world and every test's starting point.

`bank_world` is a **factory** fixture: ask for it, then call it.

    def test_something(bank_world):
        body = bank_world()                       # the scenario-M world, verbatim
        body = bank_world(gold=1)                 # ...with a different pile
        body = bank_world(banker_at=(110, 100))   # ...with the banker in reach

The world itself lives in `anima_agent/scenarios/mock_bank.py`, not here, and this
module only re-exports it. That direction matters: the scenario is what actually runs,
so a fixture that built its own copy would let the tests and the run drift apart —
which is precisely how anima2 ended up scoring its mock and its shard by two different
rules (§D7). A test that needs a different world passes an argument; a change to the
world is then visibly a change to the scenario too.
"""

from __future__ import annotations

import pytest

from anima_agent.anima2.mock_ext import (  # noqa: F401 - re-exported for tests
    ETTIN_SERIALS,
    VENDOR_GAP,
    WARRIOR_BANDAGE_SERIAL,
    WARRIOR_BANK_BOX_SERIAL,
    WARRIOR_BANKER_SERIAL,
    WARRIOR_GOLD_SERIAL,
    WARRIOR_HEALER_SERIAL,
    WARRIOR_PACK_SERIAL,
    WARRIOR_SERIAL,
    WARRIOR_STAND,
    WARRIOR_SWORD_SERIAL,
    WARRIOR_VENDOR_SERIAL,
    make_combat_world,
)
from anima_agent.scenarios.mock_bank import (  # noqa: F401 - re-exported for tests
    BACKPACK_GRAPHIC,
    BANKER_BODY,
    BANKER_NAME,
    BANKER_NOTORIETY,
    BANKER_SERIAL,
    BOX_SERIAL,
    DEFAULT_BANKER_AT,
    DEFAULT_WALL,
    GOLD_SERIAL,
    PACK_SERIAL,
    PLAYER_SERIAL,
    STARTING_GOLD,
    make_world,
)

#: The name the tests have always called it. `make_world` is the scenario's own name
#: for the same function; both stay, because renaming across six test modules would be
#: churn with no reader benefit.
make_bank_world = make_world


@pytest.fixture
def bank_world():
    """Scenario M's world, as a factory — see `mock_bank.make_world` for the arguments."""
    return make_world


@pytest.fixture
def combat_world():
    """The staged warrior pocket, as a factory — Phase 1's `bank_world` (PHASE1-IMPL §7).

        def test_something(combat_world):
            body = combat_world()                       # armed, armoured, one pinned ettin
            body = combat_world(ettins=2, pinned=False) # ...that walks at you
            body = combat_world(hits=20, bandages=0)    # ...a warrior in trouble

    Same rule as `bank_world`: the world lives with the body it builds
    (`anima2.mock_ext.make_combat_world`) and this only re-exports it, so a test and a
    run can never be looking at two different worlds (§D7). Every keyword is listed on
    `make_combat_world` itself.
    """
    return make_combat_world

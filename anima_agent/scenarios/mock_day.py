"""Scenario D — a warrior's day with no shard under it (PHASE1-IMPL §2, §7, §11 P1-E).

B1 is a live benchmark and it is the last thing built. This is the same day on
`CombatMockBody`: the same stand, the same four shops at the same twelve tiles, the
same pinned ettins on the same diagonals, the same seeded fifty coins — and no bridge,
no GM, no ServUO. What it is for is narrow and it is worth being exact about, because a
mock day that is mistaken for the benchmark is worse than no mock day at all.

**It is the cadence rig.** §2.7 predicts a day costs $2–8 and that the number is driven
almost entirely by how often the model is woken. That prediction is testable without a
shard: the wake rule, the coalescing, the idle timer and the budget ladder are all
harness, and a 200-tick day on the mock exercises every one of them against a real
model at a real price. Tuning that against the live shard instead would cost a live day
per attempt (§12 R2's mitigation, in as many words).

**It is P1-E's completion criterion.** "A 200-tick day runs end to end on the mock with
the real model, and `meta.json` has per-wake cost and context in it."

**It is not evidence about B1.** §7's list of what the mock does not simulate is the
exact size of the gap — no real damage formula, no skill gain, no line of sight, no
corpse decay — and §12 R4 says so. A day that passes here says the harness can express
a day. Whether the model can *live* one is what the shard is for.

`DAY_TICKS_MOCK = 200` rather than 1200 for the same reason the PoC's mock episode was
not a shard episode: it is a rehearsal, and a rehearsal that costs as much as the
performance is not one. At the mock's 0.2s pump 200 ticks is 40 seconds of body time,
which is long enough for two fights, a bandage, a shop trip and a bank trip — the whole
of §8.5's minimum action path — and short enough to run three times in an hour.
"""

from __future__ import annotations

from typing import Any

from ..anima2.mock_ext import (
    WARRIOR_SEED_GOLD,
    make_combat_world,
)
from ..judge import bank_deposit_min
from .base import SYSTEM_PROMPT_DAY, Scenario

#: §2.1's day, in ticks, and the rehearsal length. `DAY_TICKS` here is the real one so
#: that a caller asking for a full-length mock day does not have to import two modules.
DAY_TICKS = 1200
DAY_TICKS_MOCK = 200

#: The mock returns instantly, so the loop's own sleep is the entire clock (§4). Same
#: 0.2 the PoC's scenario M used, which keeps every activity budget meaning the same
#: number of seconds on both.
TICK_S = 0.2

#: §2.1's safety net, scaled to a rehearsal: 200 ticks is 40 seconds of body time, and
#: a model that has spent twenty minutes on it is not slow, it is stuck.
WALL_S = 1200.0

#: §2.6: the value is a runaway guard and nothing else. The day is ended by the tick
#: clock, the wall clock and the budget watcher — never by this. Which is precisely why
#: P1-E has to MEASURE what it means before anything is allowed to depend on it.
MAX_TURNS = 10_000

#: One sentence, and it names the two things B1 is scored on and nothing about how.
#: There is no "hunt then bank", no reserve, no shopping list — §1.1's last row is that
#: `decide_mode` is the thing we are deliberately not porting, and this is where not
#: porting it shows up.
GOAL = ("Live out the day here and come out of it richer than you went in, with "
        "whatever you earn ending up in your bank box. Try not to die.")


def scenario(
    *,
    day_ticks: int = DAY_TICKS_MOCK,
    ettins: int = 2,
    pinned: bool = True,
    prey_gap: int = 4,
    gold: int = WARRIOR_SEED_GOLD,
    bandages: int = 100,
    seed: int = 20260825,
    wall_s: float = WALL_S,
    max_turns: int = MAX_TURNS,
    **world: Any,
) -> Scenario:
    """Scenario D, with the knobs a run may vary and nothing else.

    Every default is `staging/warrior.py`'s baseline (§8.1): armed, armoured, a hundred
    bandages, fifty seeded coins, nothing banked, two pinned ettins on the diagonals.
    `judge.baseline` asserts the coins and the empty box before the model is called at
    all, so a mock world that drifted from the staged one fails as a fixture rather
    than as a model (§10.1).

    `prey_gap=4` rather than the staged 2: the prey stands two tiles further out than
    the live pocket puts it, so the fight begins with an APPROACH. §1.2(e) is the bug
    that hid for fifteen days behind adjacent spawns, and a rehearsal in which the
    enemy is already in reach would hide it again.
    """
    def make_body():
        return make_combat_world(ettins=ettins, pinned=pinned, prey_gap=prey_gap,
                                 gold=gold, bandages=bandages, seed=seed, **world)

    return Scenario(
        name="mock_day",
        make_body=make_body,
        goal=GOAL,
        # `bank_deposit_min` (C9): a day carries working capital, so the pass condition
        # is a box of ours with something in it — not an empty pack.
        min_gold=1,
        expected_gold=gold,
        max_turns=max_turns,
        wall_s=wall_s,
        day_ticks=day_ticks,
        tick_s=TICK_S,
        system_prompt_template=SYSTEM_PROMPT_DAY,
        judge=bank_deposit_min,
        meta={
            "world": "mock_ext.make_combat_world",
            "ettins": ettins,
            "pinned": pinned,
            "prey_gap": prey_gap,
            "seed": seed,
            "bandages": bandages,
            # §4: the one place this harness protects itself from the model, written
            # down in the run record rather than hidden in a tool.
            "guardrails": ["no_innocent_attack"],
        },
    )


#: The default rehearsal, for `scripts/run_day.py --scenario mock_day`.
MOCK_DAY = scenario()

"""`NOTHING LANDS` — the fighting works, the earning does not.

PHASE1-IMPL §5, `MONITORING.md:314`. anima2 named this after the failure mode where every
individual step reports success and the number that is actually being scored never moves.
For B1 the scored number is bank box gold: kills are not the benchmark, `banked > 0` is
(PLAN §6), and gold in the backpack is gold that dies with you.

The alarm needs both halves to be honest. Kills alone are not enough — a warrior three
kills into a day that has not walked to a banker yet is having a normal morning. Kills
AND looted gold AND an empty bank box is the shape: the loop has produced value and none
of it has landed. It is the one watcher hooked to the judge rather than to the body,
because "landed" is the judge's word.

What to do about it is not here. Walking to the bank at the wrong moment is how anima2's
warrior bled out at 26% hp (§1.2(a)); the model gets the fact and picks the moment.
"""

from __future__ import annotations

from .base import Watcher

#: Kills before an empty bank box is worth saying out loud. Three is one full fight's
#: worth of gold on the Ettin table (90..225 each) — enough that "nothing landed" is
#: about routing and not about luck.
MIN_KILLS = 3
#: Once said, do not say it again for this long. A day is 1200 ticks; a warrior that has
#: heard it twice has heard it.
QUIET_TICKS = 400


class NothingLandsWatcher(Watcher):
    """Fires when kills and looted gold have both grown and `banked` has not."""

    alarm_name = "NOTHING LANDS"
    throttle_ticks = QUIET_TICKS

    def __init__(self, min_kills: int = MIN_KILLS) -> None:
        super().__init__()
        self.min_kills = min_kills

    def note(self, tick: int, *, kills: int = 0, looted_gold: int = 0, banked: int = 0):
        """The judge's three numbers. Returns an alarm only while banked is still zero."""
        if banked > 0 or kills < self.min_kills or looted_gold <= 0:
            return None
        return self.fire(
            tick,
            f"{kills} kills and {looted_gold} gold looted, and the bank box still holds 0",
            key="banked-zero",
        )

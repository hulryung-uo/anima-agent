"""Money and context — the two budgets a day can run out of that the world cannot show.

PHASE1-IMPL §5 and §2.7. Every other watcher here reads the observation; this one reads
the harness, because a model that has spent $8 of $10 has no way to notice. It is the
only watcher whose facts come from outside the game at all, and the reason it is a
watcher rather than a controller decision is §5's first principle: it says the number and
does nothing. Ending a day early is the harness's call, not something an alarm smuggles
in by phrasing.

Both thresholds are *ladders*. Firing once per dollar would put a budget line in the
report more often than a combat line, and the useful moments are the crossings: $6 is
"more than half of a normal day's cost with most of the day left", $10 is the cap. The
same for context (§12 R3): 80% is where the SDK's auto-compaction becomes likely, and the
model knowing the compaction is coming is the difference between losing the goal and
restating it.

`ticks_left` is on the line for one reason: $6 with 900 ticks left and $6 with 100 ticks
left are opposite situations, and neither number means anything alone.
"""

from __future__ import annotations

from .base import Watcher

#: §2.7's ladder, in dollars.
COST_THRESHOLDS: tuple[float, ...] = (6.0, 8.0, 10.0)
#: Fraction of the context window (§12 R3).
CONTEXT_THRESHOLD = 0.80
#: The alarm should ride the wake it fired on and the next one, then go.
ACTIVE_TICKS = 240


class BudgetWatcher(Watcher):
    """Fires once per crossed dollar threshold, and once at 80% context."""

    alarm_name = "budget"
    #: Each threshold is its own key and each fires once, so the throttle is belt and
    #: braces; keeping it short means a re-crossing after a compaction is still reported.
    throttle_ticks = ACTIVE_TICKS

    def __init__(self, thresholds: tuple[float, ...] = COST_THRESHOLDS,
                 context_threshold: float = CONTEXT_THRESHOLD) -> None:
        super().__init__()
        self.thresholds = tuple(sorted(thresholds))
        self.context_threshold = context_threshold
        self._crossed: set[float] = set()
        self._context_said = False
        self.spent_usd = 0.0
        self.context_frac = 0.0

    def note_wake(self, tick: int, *, spent_usd: float = 0.0, context_frac: float = 0.0,
                  ticks_left: int | None = None):
        """One wake's cost and context reading. Returns at most one alarm.

        Cost is checked first: running out of money ends the run and running out of
        context degrades it, so when both cross on the same wake the harder one is said.
        """
        self.spent_usd = spent_usd
        self.context_frac = context_frac
        cap = self.thresholds[-1] if self.thresholds else 0.0
        for threshold in self.thresholds:
            if spent_usd >= threshold and threshold not in self._crossed:
                self._crossed.add(threshold)
                left = "" if ticks_left is None else f", {ticks_left} ticks left"
                return self.fire(tick, f"${spent_usd:.2f} of ${cap:.0f} spent{left}",
                                 key=f"cost:{threshold}", active_ticks=ACTIVE_TICKS)
        if context_frac >= self.context_threshold and not self._context_said:
            self._context_said = True
            return self.fire(
                tick,
                f"the conversation is {context_frac * 100:.0f}% of the context window;"
                " older turns may be summarised away",
                key="context", name="context", active_ticks=ACTIVE_TICKS,
            )
        return None

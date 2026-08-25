"""`NO PROGRESS` — the day is running and nothing about it is moving.

PHASE1-IMPL §5, from `village.py:1001,1152`: anima2 called a run quiet when reward,
steps, speech and position had all been flat for `_QUIET_TICKS 40` across six checks,
i.e. 240 ticks ≈ 96 seconds at the 400ms pump. The four signals together are the point.
Any one of them alone is a normal state — a warrior mid-bandage does not move, a warrior
between kills earns nothing — and a watcher that fired on each would be noise inside a
minute. All four at once is the shape of a stuck day, and it fired on real ones.

What the model does with the alarm is the model's business. The line states four facts
and stops; there is no "try walking somewhere else" in it, because the fix for a quiet
day depends on why it is quiet and this watcher does not know why.
"""

from __future__ import annotations

from .base import Watcher

#: `village.py:1001` — the quiet window, six checks of forty ticks.
QUIET_TICKS = 240


class ProgressWatcher(Watcher):
    """Fires when banked gold, position, kills and acting have ALL been flat."""

    alarm_name = "NO PROGRESS"
    throttle_ticks = QUIET_TICKS

    def __init__(self, quiet_ticks: int = QUIET_TICKS) -> None:
        super().__init__()
        self.quiet_ticks = quiet_ticks
        self._since = 0
        self._started = False
        self._last: tuple = ()

    def note(self, tick: int, *, pos: tuple[int, int] | None, banked: int = 0,
             kills: int = 0, acted: bool = False):
        """One tick of the day. `acted` is "a tool finished since the last note".

        Returns the alarm, or `None` — including on every tick something DID move, which
        is almost all of them.
        """
        state = (pos, banked, kills)
        if not self._started:
            self._started, self._last, self._since = True, state, tick
            return None
        if acted or state != self._last:
            self._last, self._since = state, tick
            return None
        quiet = tick - self._since
        if quiet < self.quiet_ticks:
            return None
        return self.fire(
            tick,
            f"{quiet} ticks with nothing moving — banked {banked}, kills {kills},"
            f" position {_pos(pos)}, and no tool has finished",
            key="quiet",
            active_ticks=self.quiet_ticks,
        )

    def quiet_for(self, tick: int) -> int:
        """How many ticks anything last changed ago. Zero before the first note."""
        return tick - self._since if self._started else 0


def _pos(pos: tuple[int, int] | None) -> str:
    return "unknown" if pos is None else f"({pos[0]},{pos[1]})"

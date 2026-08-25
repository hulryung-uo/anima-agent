"""`DIED` / `BACK ALIVE` — counted from the observation, never from what anyone claims.

PHASE1-IMPL §5 and `MONITORING.md:228-229`. B1's pass condition is `deaths == 0 and
banked > 0` over three consecutive days, so `deaths` is not diagnostics — it is half the
verdict. That is why this reads `PlayerView.dead` edges and nothing else: not the model's
account of its day, not a tool result, not a journal line. A run that scores itself on
what the agent says it did has scored the agent's narration (PLAN §3.1-3), and Phase 1's
whole thesis is that the two can differ.

`BACK ALIVE` is a separate name because the gap between the two is the interesting
number. A death that costs 63 ticks is a wandering healer doing its job; a death that
costs 400 is `RecoverDeathReflex` failing to find a corpse, and only the second one
threatens the day.
"""

from __future__ import annotations

from dataclasses import dataclass

from .base import Watcher


@dataclass(frozen=True)
class Death:
    """One death, with what `[day]` says about it."""

    tick: int
    pos: tuple[int, int] | None
    back_at: int | None = None

    @property
    def ticks_dead(self) -> int | None:
        return None if self.back_at is None else self.back_at - self.tick


class DeathWatcher(Watcher):
    """Edge-triggered on `player.dead`. Owns the day's death count."""

    alarm_name = "DIED"
    #: A death is never throttled away — every one of them is on the record. The key
    #: carries the tick, so a second death cannot collide with the first.
    throttle_ticks = 0

    def __init__(self) -> None:
        super().__init__()
        self.deaths: list[Death] = []
        self._dead = False
        self._seen = False

    def note(self, tick: int, *, dead: bool, pos: tuple[int, int] | None = None):
        """One observation. Returns an alarm on an edge, `None` on every other tick."""
        if not self._seen:
            # A day that starts on a ghost counts as a death. It is a staging failure
            # rather than something the agent did, but `deaths == 0` is half of B1's
            # verdict (PLAN §6) and it has to mean what it says — so the first
            # observation is left to the edge below rather than swallowed as a baseline.
            self._seen, self._dead = True, False
        if dead and not self._dead:
            self._dead = True
            self.deaths.append(Death(tick=tick, pos=pos))
            return self.fire(tick, f"you died at {_pos(pos)} on tick {tick}",
                             key=f"died:{tick}", active_ticks=240)
        if not dead and self._dead:
            self._dead = False
            if self.deaths:
                last = self.deaths[-1]
                self.deaths[-1] = Death(tick=last.tick, pos=last.pos, back_at=tick)
                gap = tick - last.tick
            else:
                gap = 0
            return self.fire(tick, f"you are alive again, {gap} ticks after dying",
                             key=f"alive:{tick}", name="BACK ALIVE", active_ticks=240)
        return None

    # --- what `[day]` reads --------------------------------------------------------

    @property
    def count(self) -> int:
        return len(self.deaths)

    @property
    def last(self) -> Death | None:
        return self.deaths[-1] if self.deaths else None

    @property
    def dead(self) -> bool:
        return self._dead


def _pos(pos: tuple[int, int] | None) -> str:
    return "an unknown tile" if pos is None else f"({pos[0]},{pos[1]})"

"""`WEDGED WALK` — we keep issuing steps and the tile under us keeps not changing.

PHASE1-IMPL §5 and §3.2. `StuckReflex` handles ONE wedge: it cancels the route, steps
sideways and lets go, all inside 60 ticks. This watcher exists for the case the reflex
cannot fix — the wedge that comes back. anima2's own window was `_WEDGE_TICKS = 240`
(`village.py:1066,1480`), which is the operator-facing period, and that is the right
length here precisely because the short window already belongs to the reflex.

So the two are not duplicates: the reflex acts on the first wedge, and this fires on the
SECOND one at the same tile inside 240 ticks, which is the evidence that stepping
sideways is not going to be enough. The line says how many times and where. Whether to
stop trying to reach that destination is a decision, and decisions are the model's
(§1.2) — encoding "do not path there again" as a rule is exactly the class of fix
PHASE1-IMPL refuses.

`note_walk` is the `SensedBody.act` hook: every `Walk`/`WalkTo` the body issues, from a
tool or from a reflex. `note_wedge` is the direct report, for `StuckReflex` to call when
it fires; a wedge is then counted once whether it was detected here or there.
"""

from __future__ import annotations

from .base import Watcher, Window

#: `village.py:1066` — the operator-facing wedge window.
WEDGE_WINDOW_TICKS = 240
#: How long steps must go nowhere before this watcher calls it a wedge on its own.
#: `StuckReflex`'s own 60 (§3.2); the same number for the same reason, and the two are
#: allowed to see the same wedge — one acts, one counts.
WEDGE_TICKS = 60
#: Wedges at one tile inside the window before the alarm. Two, not one: the first is
#: what the reflex is for.
WEDGE_REPEATS = 2


class WedgeWatcher(Watcher):
    """Counts wedges per tile in a trailing window and names the repeat offender."""

    alarm_name = "WEDGED WALK"
    throttle_ticks = WEDGE_WINDOW_TICKS

    def __init__(self, window_ticks: int = WEDGE_WINDOW_TICKS,
                 wedge_ticks: int = WEDGE_TICKS, repeats: int = WEDGE_REPEATS) -> None:
        super().__init__()
        self.wedge_ticks = wedge_ticks
        self.repeats = repeats
        self._wedges = Window(window_ticks)
        self._walking_since: int | None = None
        self._walking_at: tuple[int, int] | None = None
        self._counted_at: int | None = None

    # --- hooks -------------------------------------------------------------------

    def note_walk(self, tick: int, pos: tuple[int, int] | None):
        """A step was issued from `pos`. Detects the wedge and may raise.

        The clock starts at the first step from a tile and is thrown away the moment the
        tile changes — a walk that is working never reaches `wedge_ticks`.
        """
        if pos is None:
            return None
        if pos != self._walking_at:
            self._walking_at, self._walking_since, self._counted_at = pos, tick, None
            return None
        if self._walking_since is None:
            self._walking_since = tick
            return None
        stuck = tick - self._walking_since
        if stuck < self.wedge_ticks:
            return None
        if self._counted_at is not None and tick - self._counted_at < self.wedge_ticks:
            return None
        self._counted_at = tick
        return self.note_wedge(tick, pos)

    def note_move(self, tick: int, pos: tuple[int, int] | None) -> None:
        """Position observed. A tile that changed clears the wedge clock."""
        if pos is not None and pos != self._walking_at:
            self._walking_at, self._walking_since, self._counted_at = None, None, None

    def note_wedge(self, tick: int, pos: tuple[int, int] | None):
        """A wedge happened at `pos` — from here or from `StuckReflex`."""
        key = _pos(pos)
        self._wedges.note(tick, key)
        n = self._wedges.count(tick, key)
        if n < self.repeats:
            return None
        return self.fire(
            tick,
            f"x{n} at {key} — a step was issued from that tile and it did not change,"
            f" {n} times inside {self._wedges.ticks} ticks",
            key=key,
        )


def _pos(pos) -> str:
    """A tile as a throttle key. Accepts the string form so a caller that already
    formatted one (a reflex quoting its own alarm text) is not re-bracketed into
    nonsense."""
    if pos is None:
        return "unknown"
    if isinstance(pos, str):
        return pos
    return f"({pos[0]},{pos[1]})"

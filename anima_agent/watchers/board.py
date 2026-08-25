"""The six watchers as one object, so the loop has one call to make and not six.

PHASE1-IMPL §5 gives each watcher a different hook point — the body tick, `SensedBody.act`,
`ToolRunner.dispatch`, the wake, the judge. Wiring five call sites into four modules owned
by four different tasks is how a watcher ends up half-connected and silently never firing,
which is worse than not having it: `[watchers]` says nothing and a reader concludes there
was nothing to say.

So the board takes the widest hook — one `observe()` per body tick — and derives from the
snapshot everything a snapshot can carry: position, `player.dead`, and the finished tool
calls sitting in the report's own `[last actions]` ring. That leaves exactly two things a
snapshot genuinely cannot know, and they stay explicit:

- `note_walk` / `note_wedge`, because a step is an ACTION and actions do not survive into
  the next observation. `SensedBody.act` calls the first; `StuckReflex` calls the second.
- `note_wake`, because dollars and context are the harness's facts, not the world's.

The board holds no state of its own beyond the last tool call it has seen. It never
decides; it collects sentences and hands them to the report (§5, principle 1).
"""

from __future__ import annotations

from .base import Alarm
from .budget import BudgetWatcher
from .death import DeathWatcher
from .nothing_lands import NothingLandsWatcher
from .progress import ProgressWatcher
from .repetition import LoopWatcher
from .wedge import WedgeWatcher

#: `[watchers]` shows at most three lines (§5). The board still keeps every alarm for the
#: run log — the cap is about the model's attention, not about the record.
REPORT_CAP = 3


class WatcherBoard:
    """All six watchers, one `observe` per tick, and the alarms currently standing."""

    def __init__(self) -> None:
        self.progress = ProgressWatcher()
        self.wedge = WedgeWatcher()
        self.loop = LoopWatcher()
        self.budget = BudgetWatcher()
        self.death = DeathWatcher()
        self.nothing_lands = NothingLandsWatcher()
        self._tool_cursor: int | None = None
        self._tool_hook_used = False
        self._acted = False

    @property
    def watchers(self) -> tuple:
        return (self.progress, self.wedge, self.loop, self.budget, self.death,
                self.nothing_lands)

    # --- the body-tick hook --------------------------------------------------------

    def observe(self, snapshot, tick: int, *, banked: int = 0, kills: int = 0,
                looted_gold: int = 0) -> list[Alarm]:
        """One observation. Returns whatever fired on THIS tick, usually nothing."""
        obs = getattr(snapshot, "obs", None)
        player = getattr(obs, "player", None)
        pos = _pos(getattr(player, "pos", None))
        dead = bool(getattr(player, "dead", False))

        fired = [self.death.note(tick, dead=dead, pos=pos)]
        self.wedge.note_move(tick, pos)
        fired += self._drain_tools(snapshot, tick)
        fired.append(self.progress.note(tick, pos=pos, banked=banked, kills=kills,
                                        acted=self._acted))
        self._acted = False
        fired.append(self.nothing_lands.note(tick, kills=kills, looted_gold=looted_gold,
                                             banked=banked))
        return [a for a in fired if a is not None]

    def _drain_tools(self, snapshot, tick: int) -> list[Alarm]:
        """Feed `LoopWatcher` the tool calls that finished since the last observe.

        `[last actions]` is a short ring keyed by `tool_call_idx`, which is monotonic, so
        "since last time" is a cursor comparison and a report the tools rendered twice
        cannot make a call count twice. Skipped entirely once somebody has hooked
        `ToolRunner.dispatch` directly — the same call must not arrive by both roads.
        """
        if self._tool_hook_used:
            return []
        out = []
        for rec in getattr(snapshot, "last_actions", ()) or ():
            idx = getattr(rec, "tool_call_idx", None)
            if idx is None or (self._tool_cursor is not None and idx <= self._tool_cursor):
                continue
            self._tool_cursor = idx
            self._acted = True
            alarm = self.loop.note_tool(tick, getattr(rec, "tool", ""),
                                        getattr(rec, "args", None),
                                        getattr(rec, "outcome_kind", None),
                                        getattr(rec, "text", None))
            if alarm is not None:
                out.append(alarm)
        return out

    # --- the hooks a snapshot cannot supply -----------------------------------------

    def note_tool(self, tick: int, tool: str, args: dict | None = None,
                  outcome_kind: str | None = None, text: str | None = None):
        """`ToolRunner.dispatch` hook. Using it turns the derived path off for good."""
        self._tool_hook_used = True
        self._acted = True
        return self.loop.note_tool(tick, tool, args, outcome_kind, text)

    def note_walk(self, tick: int, pos):
        """`SensedBody.act` hook: a `Walk`/`WalkTo` was issued from `pos`."""
        return self.wedge.note_walk(tick, _pos(pos))

    def note_wedge(self, tick: int, pos):
        """`StuckReflex` hook: it fired at `pos`."""
        return self.wedge.note_wedge(tick, _pos(pos))

    def note_wake(self, tick: int, **kwargs):
        """The controller's per-wake hook: `spent_usd`, `context_frac`, `ticks_left`."""
        return self.budget.note_wake(tick, **kwargs)

    # --- reading --------------------------------------------------------------------

    def alarms(self, tick: int, cap: int = REPORT_CAP) -> list[Alarm]:
        """The alarms `[watchers]` shows: still inside their window, newest first."""
        active: list[Alarm] = []
        for watcher in self.watchers:
            active += watcher.active(tick)
        active.sort(key=lambda a: a.tick, reverse=True)
        return active[:cap]

    def all_alarms(self) -> list[Alarm]:
        """Every alarm ever raised, oldest first — the run log's copy."""
        out: list[Alarm] = []
        for watcher in self.watchers:
            out += watcher.raised
        out.sort(key=lambda a: a.tick)
        return out

    @property
    def deaths(self) -> int:
        """What `[day]` counts, straight off `DeathWatcher` (§5)."""
        return self.death.count


def _pos(pos) -> tuple[int, int] | None:
    """A `Position`, a pair, or nothing -> a comparable `(x, y)` or `None`."""
    if pos is None:
        return None
    if isinstance(pos, tuple):
        return (int(pos[0]), int(pos[1]))
    x, y = getattr(pos, "x", None), getattr(pos, "y", None)
    return None if x is None or y is None else (int(x), int(y))

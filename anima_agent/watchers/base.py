"""What a watcher is, and the one thing every watcher shares: a throttle.

PHASE1-IMPL §5. A watcher notices a shape in the run and says its name. It does not
fix anything, does not touch the body, and holds no authority over the loop — that is
the whole distinction from a reflex (§3), and it is not a stylistic one. anima2 put the
alarm and the repair in the same function in several places, which is how "the alarm
fired exactly on time and the warrior died anyway" (`AUDIT §56.1`) became possible: once
a function can act, whether it *also* reported becomes an afterthought.

The vocabulary is `anima2/docs/MONITORING.md`'s, unchanged — `NO PROGRESS`,
`WEDGED WALK`, `NOTHING LANDS`, `DIED`, `BACK ALIVE`. Two projects that name the same
phenomenon differently cannot have their logs read side by side, and reading them side
by side is the entire point of running B1 against anima2's 2446.

**Throttling is structural, not polish.** `FRAME OVERDUE` once printed 3,881 lines in a
single run (`village.py:1379-1382`); here an alarm is a line in the model's report, so
the same failure would spend the context window on one repeated sentence. Every watcher
fires at most once per window per key, and every alarm expires — `[watchers]` shows what
is true NOW, not a log.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: How long a fired alarm stays on the report before it falls off by itself, when a
#: watcher does not say otherwise. Two of anima2's quiet windows: long enough that the
#: model sees the alarm on the wake it caused *and* on the next one, short enough that a
#: fixed problem stops being talked about.
DEFAULT_ACTIVE_TICKS = 120


@dataclass(frozen=True)
class Alarm:
    """One line of `[watchers]`: a MONITORING.md name and the facts behind it.

    `text` is the whole sentence after the name and is written for the model, not for an
    operator — it says what was observed and never what to do about it. `key` is what the
    throttle counts against, so `WEDGED WALK` at two different tiles is two alarms and
    the same tile twice inside one window is one.
    """

    name: str
    text: str
    tick: int
    key: str = ""
    active_ticks: int = DEFAULT_ACTIVE_TICKS

    def alive_at(self, tick: int) -> bool:
        return tick - self.tick < self.active_ticks

    def line(self) -> str:
        return f"{self.name} — {self.text}" if self.text else self.name


class Watcher:
    """Base class: a name, a throttle, and the alarms currently standing.

    Subclasses implement whatever `note_*` the hook point can call and use `fire()` to
    raise. They never return an action and never receive the body.
    """

    #: MONITORING.md's name for what this watcher watches for.
    alarm_name = ""
    #: How long the same `key` stays silent after firing.
    throttle_ticks = DEFAULT_ACTIVE_TICKS

    def __init__(self) -> None:
        self._alarms: list[Alarm] = []
        self._fired_at: dict[str, int] = {}

    # --- raising -----------------------------------------------------------------

    def fire(self, tick: int, text: str, *, key: str = "", name: str | None = None,
             active_ticks: int = DEFAULT_ACTIVE_TICKS) -> Alarm | None:
        """Raise an alarm unless this `key` already fired inside the throttle window.

        Returns the alarm so a caller can log it, or `None` when the throttle swallowed
        it — a swallowed alarm is not an error and callers are not expected to check.
        """
        last = self._fired_at.get(key)
        if last is not None and tick - last < self.throttle_ticks:
            return None
        alarm = Alarm(name=name or self.alarm_name, text=text, tick=tick, key=key,
                      active_ticks=active_ticks)
        self._fired_at[key] = tick
        self._alarms.append(alarm)
        del self._alarms[:-8]  # a watcher's own backlog is bounded too
        return alarm

    # --- reading -----------------------------------------------------------------

    def active(self, tick: int) -> list[Alarm]:
        """Alarms still inside their window, oldest first."""
        return [a for a in self._alarms if a.alive_at(tick)]

    @property
    def raised(self) -> tuple[Alarm, ...]:
        """Everything this watcher has ever raised (capped), for the run log.

        Not called `alarms`: `WatcherBoard.alarms(tick)` is a METHOD taking a tick, and a
        report that duck-types "does this have alarms" has to be able to tell the two
        apart without calling the wrong one.
        """
        return tuple(self._alarms)


#: "count everything in the window", distinguishable from a caller who genuinely wants
#: to count `None`s.
_ANY = object()


@dataclass
class Window:
    """Events with ticks, pruned to a trailing window. `[WEDGED WALK ×3]` is this."""

    ticks: int
    events: list = field(default_factory=list)

    def note(self, tick: int, value: object = None) -> int:
        self.events.append((tick, value))
        self.prune(tick)
        return len(self.events)

    def prune(self, tick: int) -> None:
        cutoff = tick - self.ticks
        self.events = [e for e in self.events if e[0] > cutoff]

    def count(self, tick: int, value: object = _ANY) -> int:
        self.prune(tick)
        if value is _ANY:
            return len(self.events)
        return sum(1 for _, v in self.events if v == value)

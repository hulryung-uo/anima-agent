"""Watchers — code that names a shape in the run and never acts on it (PHASE1-IMPL §5).

Six of them, in `MONITORING.md`'s vocabulary so that an anima2 log and an anima-agent log
can be read side by side:

| watcher | name it raises | hook |
|---|---|---|
| `ProgressWatcher` | `NO PROGRESS` | body tick |
| `WedgeWatcher` | `WEDGED WALK` | `SensedBody.act` |
| `LoopWatcher` | `!stalled` | `ToolRunner.dispatch` |
| `BudgetWatcher` | `budget` / `context` | each wake |
| `DeathWatcher` | `DIED` / `BACK ALIVE` | body tick |
| `NothingLandsWatcher` | `NOTHING LANDS` | the judge |

`WatcherBoard` wires all six to one `observe()` per tick plus three explicit hooks; the
report's `[watchers]` line reads `board.alarms(tick)` and `[day]` reads `board.deaths`.
"""

from .base import Alarm, Watcher, Window
from .board import REPORT_CAP, WatcherBoard
from .budget import COST_THRESHOLDS, BudgetWatcher
from .death import Death, DeathWatcher
from .nothing_lands import NothingLandsWatcher
from .progress import QUIET_TICKS, ProgressWatcher
from .repetition import LoopWatcher
from .wedge import WEDGE_TICKS, WEDGE_WINDOW_TICKS, WedgeWatcher

__all__ = [
    "COST_THRESHOLDS",
    "QUIET_TICKS",
    "REPORT_CAP",
    "WEDGE_TICKS",
    "WEDGE_WINDOW_TICKS",
    "Alarm",
    "BudgetWatcher",
    "Death",
    "DeathWatcher",
    "LoopWatcher",
    "NothingLandsWatcher",
    "ProgressWatcher",
    "Watcher",
    "WatcherBoard",
    "WedgeWatcher",
    "Window",
]

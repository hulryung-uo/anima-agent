"""`!stalled` — the model is calling the same thing again and it is not working.

PHASE1-IMPL §5, two shapes in one watcher because they are the same failure told from
two sides.

**The same call three times running.** This is the PoC's own classification checklist (b)
(`docs/RUNS.md:58`), which exists because a model that repeats a call verbatim has
stopped reading the result. Three, not two: two is a legitimate retry, and the PoC saw
plenty of those succeed.

**Three interrupted attempts at the same tool.** This one is Phase 1's, and it is risk R1
(§12): the model calls `attack`, `SurviveReflex` takes the body at 39% hp, the tool comes
back `interrupted`, the model calls `attack` again. Nothing here is a bug — every part
behaves as designed — and the day still fills with interrupts. The alarm names the loop
and, uniquely among these watchers, names the mechanism: `survive` will keep doing that
while hp is under its threshold. That is not advice, it is the causal fact the model
cannot see, because the threshold lives in the reflex and nowhere else (§1.2(a)).

The hook point is `ToolRunner.dispatch`, but nothing is hooked from here: `note_tool` is
called with what a dispatch knows, and `WatcherBoard` can drive it from the report's own
`[last actions]` ring instead, which is the same data one tick later.
"""

from __future__ import annotations

from .base import Watcher

#: Identical calls in a row before the alarm (`docs/RUNS.md:58`).
REPEAT_LIMIT = 3
#: Interrupted attempts at the same tool in a row before the alarm (§12 R1).
INTERRUPT_LIMIT = 3
#: An alarm about a call the model just made should be on the very next report and gone
#: soon after — the model reads it, does something else, and the count resets anyway.
REPEAT_ACTIVE_TICKS = 60


class LoopWatcher(Watcher):
    """Counts consecutive identical calls, and consecutive interrupts of one tool."""

    alarm_name = "!stalled"
    throttle_ticks = REPEAT_ACTIVE_TICKS

    def __init__(self, repeat_limit: int = REPEAT_LIMIT,
                 interrupt_limit: int = INTERRUPT_LIMIT) -> None:
        super().__init__()
        self.repeat_limit = repeat_limit
        self.interrupt_limit = interrupt_limit
        self._call: tuple | None = None
        self._call_run = 0
        self._interrupt_tool: str | None = None
        self._interrupt_run = 0
        self._interrupt_reason = ""

    def note_tool(self, tick: int, tool: str, args: dict | None = None,
                  outcome_kind: str | None = None, text: str | None = None):
        """One finished tool call. Returns an alarm at the moment a run reaches a limit."""
        call = (tool, tuple(sorted((args or {}).items(), key=lambda kv: kv[0])))
        self._call_run = self._call_run + 1 if call == self._call else 1
        self._call = call

        if outcome_kind == "interrupted":
            self._interrupt_run = self._interrupt_run + 1 if tool == self._interrupt_tool else 1
            self._interrupt_tool = tool
            self._interrupt_reason = _reason(text)
        elif tool == self._interrupt_tool:
            self._interrupt_run, self._interrupt_tool = 0, None

        if self._interrupt_run >= self.interrupt_limit:
            return self.fire(
                tick,
                f"{tool}({_args(args)}) has been interrupted {self._interrupt_run} times"
                f" running{self._because()} — it will keep happening while that holds",
                key=f"interrupt:{tool}", active_ticks=REPEAT_ACTIVE_TICKS,
            )
        if self._call_run >= self.repeat_limit:
            return self.fire(
                tick,
                f"you have called {tool}({_args(args)}) {self._call_run} times running"
                " with the same arguments",
                key=f"repeat:{tool}:{_args(args)}", active_ticks=REPEAT_ACTIVE_TICKS,
            )
        return None

    def _because(self) -> str:
        return f", the last time by {self._interrupt_reason}" if self._interrupt_reason else ""


def _reason(text: str | None) -> str:
    """Which reflex did it — `"survive took the body — hp 39/150"` -> `"survive"`.

    Parses `protocols.INTERRUPTED_TOOK_BODY`/`INTERRUPTED_HELD_BODY`, whose shared shape
    is `<reflex> (took|held) the body`, and falls back to the `<name>: ...` form any other
    interrupt uses. An unparseable text costs the clause, not the alarm — the count is
    the finding and the attribution is the courtesy.
    """
    if not text:
        return ""
    body = text.split(":", 1)[-1].strip() if text.startswith("interrupted:") else text.strip()
    for verb in (" took the body", " held the body"):
        if verb in body:
            return body.split(verb, 1)[0].strip()
    head = text.split(":", 1)[0].strip()
    return head if head and " " not in head else ""


def _args(args: dict | None) -> str:
    out = []
    for key, value in (args or {}).items():
        out.append(f"0x{value:08X}" if key in _SERIAL_ARGS and isinstance(value, int)
                   and not isinstance(value, bool) else str(value))
    return ",".join(out)


_SERIAL_ARGS = frozenset({"serial", "container", "target", "corpse", "vendor"})

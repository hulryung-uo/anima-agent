"""L3 — the slow layer that reads a day back and writes down what it learned (§2).

PLAN §3.2's L3 is "minutes · opus-5 high · event/importance triggers · memory file
CRUD". Phase 2 builds the reflection half only; curriculum and skill authoring are
Phase 3, and this package is deliberately one module wide so that stays visible.

    from anima_agent.cognition import Reflector
    reflector = Reflector(store, producer, log=log, run_id=log.run_id)
    reflector.maybe_reflect("damage", snapshot_of(day))   # never blocks
    reflector.end_of_day(snapshot_of(day))                # this one waits (§2.4)

The one thing worth knowing before reading `reflect.py`: reflection is NOT the day's
conversation (§2.1). It is a separate session with no tools, its own `session_id`, and
a text-in/JSON-out contract — and every one of those three is there so that the
question anima2 could not answer after the fact ("did the model write this, or did a
heuristic?") is answered in the file itself, on the day, by `author:`.
"""

from __future__ import annotations

from .reflect import (
    BIG_TRADE_GOLD,
    IMPORTANCE,
    IMPORTANCE_THRESHOLD,
    MIN_GAP_TICKS,
    REFLECT_JOIN_S,
    SYSTEM,
    ClaudeReflectionProducer,
    HeuristicFallback,
    Insight,
    ProducerReply,
    ReflectSnapshot,
    ReflectWindow,
    Reflector,
    parse_items,
    snapshot_of,
)

__all__ = [
    "BIG_TRADE_GOLD",
    "ClaudeReflectionProducer",
    "HeuristicFallback",
    "IMPORTANCE",
    "IMPORTANCE_THRESHOLD",
    "Insight",
    "MIN_GAP_TICKS",
    "ProducerReply",
    "REFLECT_JOIN_S",
    "ReflectSnapshot",
    "ReflectWindow",
    "Reflector",
    "SYSTEM",
    "parse_items",
    "snapshot_of",
]

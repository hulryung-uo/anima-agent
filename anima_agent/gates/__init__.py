"""PHASE3-IMPL §8.1 and §8.2 — the forced-state gates, and nothing that grades a day.

A gate is not a benchmark and this package is where that distinction is kept honest.
`runs/gate-*` directories, `phase: "gate"` on every GM row, and no number produced here
reaches a pass line.
"""

from .forced import GateResult, Forcer, run_gate

__all__ = ["Forcer", "GateResult", "run_gate"]

"""`skill_steps.jsonl` and how it joins back onto `tool_calls.jsonl` (§9.1).

**The problem this file is the answer to** (§13 C11). `pairs.jsonl` is built out of
`tool_calls.jsonl` (`scripts/distill.py`) and a skill call is ONE row. A day in which
`gear_up`, `bank_all` and `hunt_one` run loses about 24 of its 48 (observation → tool
call) pairs — and collecting those pairs is the entire purpose of §9. **A successful
skill library erases its own distillation data.**

The answer is a second file with the same columns plus four, written a primitive at a
time, and one function — `interleave` — that puts the two back into a single
chronological list. Task contract 3 (§11) makes this module the owner of that column
set: `scripts/distill.py` depends on this shape and on nothing else in `skills/`.

Two columns carry the whole of what a reader needs:

- **`by`** — `"model"` or `"skill:<name>@<v>"`. The same distinction, for the same
  reason, that `reflex.jsonl` exists to make: what the code did and what the model did
  are two different training signals, and §9.3's fifth selector rule drops the first
  from L2's set while keeping the PARENT row, which IS a model decision.
- **`skill_call_idx`** — which skill call a primitive was inside, and `null` when the
  model called the tool itself. It is the parent's own `tool_call_idx`, so the join is
  an equality and not a reconstruction.

`pairs/1` rows stay readable: `by` is `"model"` and `skill_call_idx` is `null` for
every one of them, which is what they already meant. Phase 2's 1,200–1,800 pairs do not
die, and that is the value of this arrangement over a new schema.
"""

from __future__ import annotations

from typing import Any, Iterable

__all__ = ["SKILL_STEPS_FILE", "STEP_ONLY_COLUMNS", "by_of", "interleave"]

#: Where the rows go, inside the run directory.
SKILL_STEPS_FILE = "skill_steps.jsonl"

#: The four columns a step row has and a tool-call row does not (§9.1).
STEP_ONLY_COLUMNS: tuple[str, ...] = (
    "skill", "skill_version", "skill_call_idx", "step_idx")


def by_of(row: dict) -> str:
    """`"model"`, or `"skill:<name>@<v>"` for a row a skill produced."""
    name = row.get("skill")
    if not name:
        return "model"
    return f"skill:{name}@{row.get('skill_version', 1)}"


def interleave(tool_calls: Iterable[dict], skill_steps: Iterable[dict]) -> list[dict]:
    """One chronological list of rows, each tagged with `by` and `skill_call_idx`.

    Ordered by `(tool_call_idx of the owning call, step position)` rather than by the
    clock: `ts` has one-second resolution (`runlog._now_iso`) and seven `equip`s inside
    one skill land inside one second, so a timestamp sort would shuffle them. The
    parent row sorts before its own children because a step is given `-1`.

    A step whose `skill_call_idx` is `None` — a skill that ran with no `ToolRunner`
    bound, which is stage 1 of the verification ladder (§4.1) — keeps its order at the
    end rather than being dropped: it is still a real primitive that really ran.
    """
    rows: list[tuple[int, int, int, dict]] = []
    for order, row in enumerate(tool_calls):
        out = dict(row)
        out["by"] = "model"
        out["skill_call_idx"] = None
        idx = out.get("tool_call_idx")
        rows.append((_key(idx), -1, order, out))
    for order, row in enumerate(skill_steps):
        out = dict(row)
        out["by"] = by_of(row)
        idx = out.get("skill_call_idx")
        rows.append((_key(idx), int(out.get("step_idx") or 0), order, out))
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    return [r[3] for r in rows]


def _key(idx: Any) -> int:
    """A missing index sorts last, and never in the middle of somebody else's call."""
    return (1 << 30) if idx is None else int(idx)

"""The skill DSL — a restricted Python the model may write, over the tools it already has.

Three modules and one rule between them (PHASE3-IMPL §2):

- `check.py` decides whether a source is a skill at all, and says WHICH RULE it broke.
- `runtime.py` owns the namespace, the caps and the return format — everything that is
  true while a skill runs.
- `spec.py` turns a checked source into a `ToolSpec`, which is the only shape the rest
  of this repo knows about (§2.1: a skill is a new tenant of the existing path, not a
  new path).

`limits`-style constants live in `runtime.py` rather than in a fourth module, because
every one of them is a fact about execution and `check.py` reads them from there — a
static call cap and a dynamic call cap that are two different numbers is the defect
PHASE1-IMPL §1.2(b) traces a class of anima2 deaths to.
"""

from __future__ import annotations

from .check import CheckError, CheckOk, CheckResult, RULES, check
from .runtime import (
    ACTION_PRIMITIVES,
    BUILTIN_NAMES,
    READ_PRIMITIVES,
    SKILL_CALL_CAP,
    SKILL_LOOP_CAP,
    SKILL_TICK_CAP,
    SKILL_WALL_S,
    SkillEnv,
    active_env,
    bind,
)
from .spec import SkillMeta, compile_skill
from .steps import SKILL_STEPS_FILE, interleave

__all__ = [
    "ACTION_PRIMITIVES",
    "BUILTIN_NAMES",
    "CheckError",
    "CheckOk",
    "CheckResult",
    "READ_PRIMITIVES",
    "RULES",
    "SKILL_CALL_CAP",
    "SKILL_LOOP_CAP",
    "SKILL_STEPS_FILE",
    "SKILL_TICK_CAP",
    "SKILL_WALL_S",
    "SkillEnv",
    "SkillMeta",
    "active_env",
    "bind",
    "check",
    "compile_skill",
    "interleave",
]

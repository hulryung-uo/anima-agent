"""The skill DSL — a restricted Python the model may write, over the tools it already has.

Three modules and one rule between them (PHASE3-IMPL §2):

- `check.py` decides whether a source is a skill at all, and says WHICH RULE it broke.
- `runtime.py` owns the namespace, the caps and the return format — everything that is
  true while a skill runs.
- `spec.py` turns a checked source into a `ToolSpec`, which is the only shape the rest
  of this repo knows about (§2.1: a skill is a new tenant of the existing path, not a
  new path).

Phase 3 added three more, and they sit ON TOP of those three rather than beside them:
`tasks.py` says what a skill is FOR (§4.1) and `verify.py` is stage 1 of the ladder that
decides whether it did it, and `library.py` (§5) is the index of the ones that passed —
registration, keyword search, exposure, versioning and retirement. They are exported
here because P3-D left them unexported and every caller then reached past this module
into the file, which is how two callers end up disagreeing about which name is public.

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
from .library import (
    Entry,
    Exposure,
    GENERATED_ROOT,
    LIBRARY_PATH,
    Library,
    SKILL_EXPOSED_MAX,
    SKILL_GROUP,
    TOOL_TOTAL_MAX,
    read_skill_md,
    skill_dir,
    tool_groups,
)
from .spec import SkillArg, SkillMeta, compile_skill
from .steps import SKILL_STEPS_FILE, interleave
from .tasks import HAND_SOURCES, TASKS, Task, by_name, hand_metas
from .verify import Stage1, UnitRun, unit_verify

__all__ = [
    "ACTION_PRIMITIVES",
    "BUILTIN_NAMES",
    "CheckError",
    "CheckOk",
    "CheckResult",
    "Entry",
    "Exposure",
    "GENERATED_ROOT",
    "HAND_SOURCES",
    "LIBRARY_PATH",
    "Library",
    "READ_PRIMITIVES",
    "RULES",
    "SKILL_CALL_CAP",
    "SKILL_EXPOSED_MAX",
    "SKILL_GROUP",
    "SKILL_LOOP_CAP",
    "SKILL_STEPS_FILE",
    "SKILL_TICK_CAP",
    "SKILL_WALL_S",
    "SkillArg",
    "SkillEnv",
    "SkillMeta",
    "Stage1",
    "TASKS",
    "TOOL_TOTAL_MAX",
    "Task",
    "UnitRun",
    "active_env",
    "bind",
    "by_name",
    "check",
    "compile_skill",
    "hand_metas",
    "interleave",
    "read_skill_md",
    "skill_dir",
    "tool_groups",
    "unit_verify",
]

"""`memory/<persona>/` — the only thing in this project that outlives a day (§1).

PHASE1-IMPL §0 said "하루가 끝나면 컨텍스트는 버린다. `memory/` 디렉터리도, L3 도 없다";
PHASE2-IMPL §0 cancels that sentence, and this package is what replaces it. The shape
is memory-tool-shaped without being the memory tool (§1.1): one root directory, one
fact per file, the model doing the CRUD through two verbs — but the verbs are ours
(`remember`/`recall`), because `memory_20250818` is not in the installed SDK and our
session disables the built-in tool set anyway (`llm/claude_sdk.py:216`). The point of
following the SHAPE is portability: Phase 3 can mount `memory/<persona>/` at
`/memories` and not one byte of these files changes.

    from anima_agent.memory import MemoryStore
    store = MemoryStore("memory/anima@127.0.0.1:2594", run_id=log.run_id)
    store.write("lesson", "the banker's ray is walkable going south first",
                evidence="walk_to came back blocked three times at (2589,409)")
    store.topk_for(event)          # -> the `[you wrote]` lines for one wake

§11's contract is `write` / `search` / `current_goal` / `topk_for`, and the modules
under here split along the lines those four need: `store.py` owns every write and the
lock they share, `frontmatter.py` owns the six stamped lines that make `author`
unforgeable (§1.3), `index.py` owns the keyword search and the promise that the
journal is not in it, and `limits.py` is §1.2's table as constants.
"""

from __future__ import annotations

from .frontmatter import AUTHORS, Frontmatter, FrontmatterError
from .index import Hit
from .limits import (
    EVIDENCE_MAX,
    GOAL_TEXT_MAX,
    LESSON_FILES_MAX,
    LESSON_MAX,
    TEXT_MAX,
    TOTAL_MAX,
)
from .deeds import DEED_KINDS, Deed, DeedsLog
from .store import (
    GOAL_KIND_DEFAULT,
    GOAL_KINDS,
    KINDS,
    OPENING_MAX_CHARS,
    OPS,
    REPORT_MAX_CHARS,
    WAKE_MAX_CHARS,
    Goal,
    MemoryStore,
    WriteResult,
    active,
    derived_kinds,
    set_active,
)

__all__ = [
    "AUTHORS",
    "DEED_KINDS",
    "Deed",
    "DeedsLog",
    "EVIDENCE_MAX",
    "GOAL_KINDS",
    "GOAL_KIND_DEFAULT",
    "GOAL_TEXT_MAX",
    "Frontmatter",
    "FrontmatterError",
    "Goal",
    "Hit",
    "KINDS",
    "LESSON_FILES_MAX",
    "LESSON_MAX",
    "MemoryStore",
    "OPENING_MAX_CHARS",
    "OPS",
    "REPORT_MAX_CHARS",
    "TEXT_MAX",
    "TOTAL_MAX",
    "WAKE_MAX_CHARS",
    "WriteResult",
    "active",
    "derived_kinds",
    "set_active",
]

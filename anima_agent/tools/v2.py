"""TOOLS_V2 — TOOLS_V1 plus the six verbs a day that remembers needs (§1.4).

Four of them are here: `remember`, `recall`, `set_goal`, `goal_done`. The other two
(`wiki_search`, `wiki_read`) are P2-B's and arrive from `anima_agent/kb/`; until they
do, `TOOLS_V2` is the nineteen plus four, and `WIKI_TOOLS` below is the empty tuple
that says so out loud rather than a number quietly being wrong. Count with
`len(TOOLS_V2)` and never with a literal — `v1.py:396-398`'s rule, and the SDK's
`allowed_tools` assertion is what would lie if a hard-coded count drifted.

Nothing in `v1.py` changes, for `v1.py`'s own reason (§0.2): B1's regression arm is
`--tools v1 --memory none`, and it has to be the same day byte for byte. The two
switches are deliberately separate — a day with memory files but nineteen tools and a
day with twenty-five tools and no memory are both things B6 has to be able to run,
and a single switch would confound the prefix with the memory (§13 C13).

**What is NOT here, and why each one is not.**

- **No `forget`.** §1.4: tidying belongs to L3 and is logged (§2.6). Handing deletion
  to the model starts the "let me clean up my own procedures" loop that §12 R1 names
  as the largest risk in this phase — and a file the model deleted shows up next day
  only as an absence, so B6 could no longer attribute anything.
- **No `path` argument on `remember`.** Three shelves, fixed. A free path means the
  index does not know what to index, and "the model wrote a lesson into a directory
  nothing reads" becomes a silent failure instead of a refusal (§1.4).
- **No tool reads the journal.** `recall` searches lessons, places and people. §1.4:
  a searchable 16 KB journal would win every top-k and memory would be a transcript.

The store the four verbs write to is the run's own (`memory.set_active`). A tool that
cannot find one refuses in a sentence — it does not raise — because `--memory none` is
a legitimate arm of B6 and the model must be able to tell "nothing is written down"
from "the harness broke" (§7).
"""

from __future__ import annotations

from typing import Any

from ..memory import GOAL_KINDS, KINDS, MemoryStore, active
from ..memory import limits as mem_limits
from ..memory.index import EXCERPT_MAX
from .spec import ToolCtx, ToolResult, ToolSpec
from .v0 import _opt, _recording, _schema, make_report_fn
from .v1 import TOOLS_V1, TOOL_GROUPS

__all__ = [
    "GOAL_DONE",
    "GOAL_KINDS",
    "MEMORY_TOOLS",
    "RECALL",
    "REMEMBER",
    "SET_GOAL",
    "TOOLS_V2",
    "TOOL_GROUPS_V2",
    "TOOL_NAMES_V2",
    "WIKI_TOOLS",
    "by_name",
    "make_report_fn",
]

#: What a `recall` result quotes of each hit, and how many hits it may ask for (§1.4).
RECALL_K_MIN = 1
RECALL_K_MAX = 5
RECALL_K_DEFAULT = 3
QUERY_MAX = 120

#: The sentence a memory verb answers with when the run has no memory directory —
#: B6's `--memory none` arm (§0.2). `refused`, not an error: the world said no.
NO_MEMORY = ("refused: nothing you write today outlives it — this run has no memory "
             "to write to")


def _store(ctx: ToolCtx) -> MemoryStore | None:
    """The run's store. `ctx.memory` first, so a later phase can put it on `ToolCtx`."""
    return getattr(ctx, "memory", None) or active()


def _refused(text: str) -> ToolResult:
    from ..body.protocols import Outcome
    return ToolResult(ok=True, text=text, outcome=Outcome("refused", text))


def _done(text: str, data: dict | None = None) -> ToolResult:
    from ..body.protocols import Outcome
    return ToolResult(ok=True, text=text, outcome=Outcome("done", text),
                      data=dict(data or {}))


# --- remember ------------------------------------------------------------------------

def _remember(ctx: ToolCtx, args: dict) -> ToolResult:
    store = _store(ctx)
    if store is None:
        return _refused(NO_MEMORY)
    result = store.write(str(args["where"]), str(args["text"]),
                         str(args["evidence"]), author="model")
    if not result.ok:
        return _refused(result.text)
    return _done(result.text, {"path": result.path})


REMEMBER = ToolSpec(
    name="remember",
    description=(
        "Write one thing down so it is still there tomorrow. `where` picks the shelf: "
        "a `lesson` is something you learned and becomes its own file; a `place` or a "
        "`person` is one line about somewhere or someone. `evidence` is what you "
        "actually saw that made it true — a refusal, a number, a line out of the "
        "journal — and a memory without it is refused, because next week neither of "
        "us will be able to tell what you knew from what you assumed. Say it in one "
        "sentence. The same thing written twice is refused and told where the first "
        "one is; nothing you write here is ever overwritten."
    ),
    input_schema=_schema({
        "where": {"type": "string", "enum": list(KINDS)},
        "text": {"type": "string", "maxLength": mem_limits.TEXT_MAX,
                 "description": "one sentence, at most 600 characters"},
        "evidence": {"type": "string", "maxLength": mem_limits.EVIDENCE_MAX,
                     "description": "what you saw. cannot be empty"},
    }),
    run=_recording("remember", _remember),
    read_only=True,
)


# --- recall --------------------------------------------------------------------------

def _recall(ctx: ToolCtx, args: dict) -> ToolResult:
    store = _store(ctx)
    if store is None:
        return _refused(NO_MEMORY)
    query = str(args["query"])
    k = _opt(args, "k")
    k = RECALL_K_DEFAULT if k is None else max(RECALL_K_MIN, min(RECALL_K_MAX, int(k)))
    hits = store.search(query, k)
    if not hits:
        return _done(f'nothing you have written matches "{query}"', {"hits": 0})
    head = f"{len(hits)} thing{'s' if len(hits) != 1 else ''} you wrote:"
    body = "\n".join(f"  {h.path} — {h.excerpt(EXCERPT_MAX)}" for h in hits)
    return _done(f"{head}\n{body}", {"hits": len(hits),
                                     "paths": [h.path for h in hits]})


RECALL = ToolSpec(
    name="recall",
    description=(
        "Search what YOU have written — your lessons, your places, your people — and "
        "get back the closest few with the file each came from. This is your own "
        "handwriting and nothing else's: it does not search the world's rules "
        "(`wiki_search` is that shelf) and it does not search the day's journal, which "
        "is not memory but a record. `k` is how many to bring back, 1 to 5."
    ),
    input_schema=_schema({
        "query": {"type": "string", "maxLength": QUERY_MAX},
        "k": {"anyOf": [{"type": "integer", "minimum": RECALL_K_MIN,
                         "maximum": RECALL_K_MAX}, {"type": "null"}],
              "description": f"null means {RECALL_K_DEFAULT}"},
    }),
    run=_recording("recall", _recall),
    read_only=True,
)


# --- the goal (§1.4: separate from `remember` because B4 has to READ it) --------------

def _set_goal(ctx: ToolCtx, args: dict) -> ToolResult:
    store = _store(ctx)
    if store is None:
        return _refused(NO_MEMORY)
    result = store.set_goal(str(args["text"]), str(args["kind"]))
    return _done(result.text) if result.ok else _refused(result.text)


SET_GOAL = ToolSpec(
    name="set_goal",
    description=(
        "Say what you are in the middle of, in one sentence. It replaces whatever you "
        "said last (that one is filed as abandoned, not lost), and it is the one "
        "sentence that comes back to you if you are interrupted and have to start "
        "again — your senses will not. "
        "`kind` is which shelf this goal belongs on — it is how your body recognises "
        "the same intention when it comes back to it."
    ),
    input_schema=_schema({
        "text": {"type": "string", "maxLength": mem_limits.GOAL_TEXT_MAX,
                 "description": "one sentence, at most 200 characters"},
        # §1.1 (R-A). No `null`: b4-live-4 wrote a goal in a vocabulary the reading-side
        # table did not share, and every repair on the reading side is the same function
        # of the same bytes. The enum is the harness's six shelves plus `explore`; the
        # description says what a shelf IS and not which one to pick or when to set a
        # goal at all, which is §5.1's discipline and the reason this tool has never
        # told the model to use it.
        "kind": {"type": "string", "enum": list(GOAL_KINDS),
                 "description": "the shelf this goal goes on"},
    }),
    run=_recording("set_goal", _set_goal),
    read_only=True,
)


def _goal_done(ctx: ToolCtx, args: dict) -> ToolResult:
    store = _store(ctx)
    if store is None:
        return _refused(NO_MEMORY)
    result = store.goal_done(str(args["note"]))
    return _done(result.text) if result.ok else _refused(result.text)


GOAL_DONE = ToolSpec(
    name="goal_done",
    description=(
        "Close out what you said you were doing, with a note saying how it went. "
        "Refused if you never said what you were doing."
    ),
    input_schema=_schema({
        "note": {"type": "string", "maxLength": mem_limits.GOAL_TEXT_MAX,
                 "description": "how it went, at most 200 characters"},
    }),
    run=_recording("goal_done", _goal_done),
    read_only=True,
)


#: The four this task owns.
MEMORY_TOOLS: tuple[ToolSpec, ...] = (REMEMBER, RECALL, SET_GOAL, GOAL_DONE)

#: P2-B's two, when `anima_agent/kb/` exists. An empty tuple is not a fallback and not
#: a stub: it is `TOOLS_V2` saying, in the only unit §1.4 allows, that the world KB has
#: not landed yet. Nothing here re-implements them.
try:  # pragma: no cover - one branch or the other, never both
    from ..kb.tools import WIKI_TOOLS  # type: ignore
except ImportError:
    WIKI_TOOLS: tuple[ToolSpec, ...] = ()

#: Phase 2's whole vocabulary. `len(TOOLS_V2)`, never a literal (§1.4).
TOOLS_V2: tuple[ToolSpec, ...] = TOOLS_V1 + MEMORY_TOOLS + tuple(WIKI_TOOLS)

TOOL_NAMES_V2: tuple[str, ...] = tuple(spec.name for spec in TOOLS_V2)

#: §1.5. `mind` is DEFINED and not switched on — Phase 2 exposes everything, exactly
#: as Phase 1 did, and turning a group on is an experiment change that gets registered
#: rather than a tidy-up (§12 R7).
TOOL_GROUPS_V2: dict[str, tuple[str, ...]] = dict(
    TOOL_GROUPS,
    mind=("remember", "recall", "set_goal", "goal_done", "wiki_search", "wiki_read"),
)


def by_name(name: str) -> ToolSpec:
    """Look one up. Raises `KeyError` — a name that is not here is a bug, not input."""
    for spec in TOOLS_V2:
        if spec.name == name:
            return spec
    raise KeyError(name)


def bind(store: MemoryStore | None) -> Any:
    """Point the four memory verbs at one run's store. Returns the previous one.

    A thin re-export of `memory.set_active` so a caller wiring up a day imports one
    module (`tools.v2`) rather than two, and so the wiring shows up in a grep for
    `tools.v2` next to the `TOOLS_V2` it belongs with.
    """
    from ..memory import set_active
    return set_active(store)

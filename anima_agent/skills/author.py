"""The authoring loop (§3) — who writes a skill, from what, how it repairs, when it quits.

Four decisions live in this file, and each of them is §3's answer to one question.

**Who writes.** A `ClaudeSDKClient` session that is the exact opposite of the reflection
session. `cognition/reflect.py` opens one with `tools=[]` because a journal must not
reach L2's window; this one gets `Read`/`Write`/`Edit`/`Bash`/`Glob`/`Grep` because
authoring means writing a file and running a test. Everything that makes that safe is
in `authoring_options()` and comes out of the SDK's own type file (`types.py`, 0.2.144),
not out of memory: `cwd` is a throwaway git worktree, `mcp_servers={}` so no session
that can write code can also move a living character, `sandbox.allowUnsandboxedCommands
= False` so every bash goes through the sandbox, and a `PreToolUse` hook gates the path.
The hook rather than `can_use_tool` because the SDK says so in as many words
(`types.py:2121-2126`): a callback is not consulted for calls the permission rules
already allow, and `acceptEdits` allows edits.

**From what.** Three files of one day — `tool_calls.jsonl`, `deeds.jsonl`,
`reflex.jsonl` — and never the journal or the lessons (§3.2). The reason is not
economy. The journal is what the model wrote *to itself*; feeding it to the thing that
turns text into executable code completes the "the model writes a procedure and the
procedure becomes code" path in one hop, which is the whole of §12 R1. What the
authoring agent sees is what HAPPENED: what was called, what the world became, and
what the reflexes did without being asked.

**How it repairs.** Voyager's iterative prompting (2305.16291; ablating self-
verification cost it 73%), and our version of "self-verification" is that the checker
already speaks in sentences. `check.py` rejects with `rejected [rule]: ...` precisely
so that this loop can paste the sentence back and let the model edit the line the
sentence names — the feedback is the harness's own output, verbatim, never a
paraphrase of it (§3.3).

**When it quits.** Four ways, and one of them is not a failure at all: three rejections
in a row on the SAME rule is `Failed("dsl")`, which §3.4 and §12 R10 call a discovery
about the DSL rather than a bad day for the model — the rule name goes to `RUNS.md` and
the DSL is *not* widened mid-benchmark.

**What this file does not own.** Stage 1 (`skills/verify.py`) and `Task`
(`skills/tasks.py`) are P3-D's; the library and the curriculum are P3-E's. The loop
therefore takes the unit verifier as an argument (`resolve_unit_verifier()` finds P3-D's
when it exists) and takes a `TaskBrief` it can build from P3-D's `Task` by duck typing.
A missing verifier is recorded as `unit: {"available": false}` and the candidate comes
back `verified=False` — never as a pass, because a stage that silently succeeds when it
is absent is PLAN §1's failure class (c) wearing a harness costume.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .check import BANNED_NAMES, BANNED_NODES, CheckError, CheckOk, check
from .runtime import (
    ACTION_SPECS,
    BUILTIN_NAMES,
    READ_PRIMITIVES,
    RESULT_FIELDS,
    SKILL_CALL_CAP,
    SKILL_DATA_MAX,
    SKILL_DEPTH_MAX,
    SKILL_LOOP_CAP,
    SKILL_SOURCE_MAX,
    SKILL_STATEMENT_MAX,
    SKILL_TICK_CAP,
)
from .spec import SkillArg, SkillMeta

__all__ = [
    "ATTEMPT_BUDGET_USD",
    "AUTHOR_TOOLS",
    "Attempt",
    "AuthorReply",
    "AuthoringLog",
    "Candidate",
    "ClaudeAuthoringProducer",
    "DSL_REPEAT_LIMIT",
    "DayEvidence",
    "EVIDENCE_FILES",
    "Failed",
    "GATED_TOOLS",
    "HOOK_MATCHER",
    "MAX_ITER",
    "PathGate",
    "REPORT_SCHEMA",
    "RETIRE_AFTER_DAYS",
    "TaskBrief",
    "WORKED_EXAMPLE",
    "Worktree",
    "attempt",
    "authoring_options",
    "build_prompt",
    "catalogue",
    "dsl_rules",
    "generated_dir",
    "resolve_unit_verifier",
    "should_retire",
    "generated_test_path",
    "skill_path",
    "worked_example",
    "verdicts",
]


# =====================================================================================
# §3.3 / §3.4 — the numbers the loop is
# =====================================================================================

#: Voyager reports most repairs landing within three iterations, and the cost side
#: agrees: four iterations against a $2 attempt budget is $2 a task, $6 a night for
#: §6's three, which is two live days (§0.2's $2.9/day).
MAX_ITER = 4

#: Per ATTEMPT, not per iteration — §3.3's arithmetic ("반복 4회면 한 과제가 최대 $2").
#: Each session is opened with what is LEFT of it, so four iterations cannot bill four
#: times two dollars between them.
ATTEMPT_BUDGET_USD = 2.00

#: Three rejections in a row naming the same rule. Not "three rejections": the same
#: rule three times is the model repeatedly trying to do a thing the DSL has no way to
#: express, and that is a fact about the DSL (§12 R10).
DSL_REPEAT_LIMIT = 3

#: Days, not attempts. A task that failed on three consecutive days is `retired` and
#: the curriculum stops drawing it (§3.4) — and it goes in `RUNS.md`, because the list
#: of skills we could not write is half of what this project learned.
RETIRE_AFTER_DAYS = 3

#: `types.py:2015`. A session that needs more than sixty turns to write one function of
#: at most 120 statements is not converging.
MAX_TURNS = 60

AUTHOR_MODEL = "claude-opus-5"
AUTHOR_EFFORT = "high"

#: `types.py:1944-1952`. Six built-ins and no more: no `WebFetch`, no `WebSearch`, no
#: `Task`. The first two would put the network inside a session whose sandbox has an
#: empty domain list; the third would spawn a subagent this file's hook does not gate.
AUTHOR_TOOLS: tuple[str, ...] = ("Read", "Write", "Edit", "Bash", "Glob", "Grep")

#: How much of a day goes into the prompt. A live day is 46-62 tool calls (§0.2), so
#: this is "the whole day" for every day we have actually run, and a cap rather than a
#: slice for the day that is longer.
EVIDENCE_ROWS = 200

#: §3.3: the `pytest` output goes back at most 4 KB. The same number for every kind of
#: feedback, because a repair prompt that is mostly one failure is a repair prompt that
#: has stopped being about the task.
FEEDBACK_MAX = 4096

#: The three files §3.2 hands over, and the whole of what a session sees of a day.
#: `journal.md` and `lessons/` are deliberately absent — see the module docstring.
EVIDENCE_FILES: tuple[str, ...] = ("tool_calls.jsonl", "deeds.jsonl", "reflex.jsonl")


# =====================================================================================
# the task, as this loop needs it
# =====================================================================================

@dataclass(frozen=True)
class TaskBrief:
    """What the authoring loop needs of a task, and nothing P3-D has to hand it.

    `skills/tasks.py::Task` (P3-D, §11 contract 2) carries a `world` factory and a
    `succeeded` predicate that only stage 1 can run. This loop never runs either, so it
    takes the three strings and the argument names and leaves the rest where it lives —
    `from_task` is the one-way door between them and it reads attributes, so P3-D can
    add fields without this file knowing.
    """

    name: str
    one_line: str
    args: tuple[str, ...] = ()
    #: `compress` / `repair` / `unfinished` — §6's three branches. It decides which day
    #: is handed over (§3.2: compression gets the most recent SUCCESSFUL day, repair
    #: gets the day the failure happened on) and is recorded so the reason a skill
    #: exists survives in `task.json`.
    kind: str = "compress"
    evidence_run: str | None = None
    notes: str = ""
    #: P3-D's `Task`, when this brief came from one. It carries the world factory and
    #: the `succeeded` predicate, which only stage 1 can run — so it rides along
    #: untouched rather than being flattened into strings this file would then have to
    #: keep in step with `skills/tasks.py`.
    origin: Any = field(default=None, repr=False, compare=False)

    @classmethod
    def from_task(cls, task: Any) -> "TaskBrief":
        """P3-D's `Task` in, the four strings out — and the `Task` itself kept as `origin`.

        The names come from `arg_names` and NOT from `args`: on P3-D's `Task`, `args` is
        a callable that reads the arguments off a snapshot at call time (§4.1), so
        `tuple(task.args)` is a `TypeError` waiting for the first real task.
        """
        names = getattr(task, "arg_names", None)
        if not names:
            raw = getattr(task, "args", ())
            names = tuple(raw) if isinstance(raw, (tuple, list, dict)) else ()
        return cls(
            name=str(task.name),
            one_line=str(getattr(task, "one_line", "")),
            args=tuple(str(n) for n in names),
            kind=str(getattr(task, "kind", "compress")),
            evidence_run=(str(getattr(task, "evidence_run", "")) or None),
            notes=str(getattr(task, "notes", "")),
            origin=task,
        )

    #: What a task's declared arguments ARE. `skills/tasks.py::hand_metas` says
    #: `SkillArg(name=a, type="serial")` for every one of them, and that is not a
    #: coincidence: §4.1's tasks take things out of the world, and a thing in this
    #: world is named by a serial. The catalogue the authoring session reads says the
    #: same (`attack(serial: string, ...)`).
    ARG_TYPE = "serial"

    def meta(self, description: str = "") -> SkillMeta:
        """The declaration `check()` measures the source against (§2.3's shape checks).

        **`ARG_TYPE` is here because the two callers of `compile_skill` disagreed and
        one of them was silently broken.** §11 contract 1 gave `compile_skill(source,
        meta)` to P3-B and left the meta to whoever called it; `hand_metas()` built
        `SkillArg(name=a, type="serial")` and this built `SkillArg(a)`, whose default
        is `integer` (`spec.py:52`). So a hand-written `hunt_one(serial)` was handed
        `'0x00003001'` and ran, and an AUTHORED `hunt_one(serial)` was handed the same
        string and rejected at the schema boundary — `Input validation error:
        '0x00003001' is not of type 'integer'` — before one line of it executed.

        Stage 1 reported it honestly and unhelpfully as `stalled — the skill called no
        primitive at all`, three runs out of three, and the authoring loop then spent
        its whole budget rewriting a body that was never the problem. Two of the three
        tasks take a serial, so two thirds of the authored arm was unrunnable for a
        reason that had nothing to do with the model or the DSL.
        """
        return SkillMeta(name=self.name, description=description or self.one_line,
                         args=tuple(SkillArg(a, type=self.ARG_TYPE) for a in self.args))


# =====================================================================================
# §3.2 — what it looks at
# =====================================================================================

@dataclass(frozen=True)
class DayEvidence:
    """One day, in the three files §3.2 allows, and a rendering of them.

    The class exists rather than a function so that "which files were read" is a value
    a test can assert on (`EVIDENCE_FILES`) rather than a fact buried in a prompt
    string. `rows` is what actually went into the prompt, so `authoring.jsonl` can say
    how much evidence an attempt saw.
    """

    run_dir: Path | None
    tool_calls: tuple[dict, ...] = ()
    deeds: tuple[dict, ...] = ()
    reflex: tuple[dict, ...] = ()

    @classmethod
    def load(cls, run_dir: str | Path | None, *, rows: int = EVIDENCE_ROWS,
             deeds_dir: str | Path | None = None) -> "DayEvidence":
        """The three files, with one seam: `deeds.jsonl` may live somewhere else.

        §1.3 puts the ledger under `memory/<persona>/` rather than in the run
        directory, because it outlives the process the way `goals.md` does. So it is
        looked for beside the run and then wherever the caller says, and rows that
        carry a `run` field are filtered down to THIS day — a ledger that spans a week
        would otherwise hand the authoring agent six days it never asked about.
        """
        if run_dir is None:
            return cls(run_dir=None)
        path = Path(run_dir)
        deeds_at = Path(deeds_dir) if deeds_dir else path
        deeds = _tail_jsonl(deeds_at / "deeds.jsonl", rows)
        tagged = [d for d in deeds if d.get("run")]
        if tagged:
            deeds = tuple(d for d in deeds if d.get("run") in (None, path.name))
        return cls(run_dir=path, tool_calls=_tail_jsonl(path / "tool_calls.jsonl", rows),
                   deeds=deeds, reflex=_tail_jsonl(path / "reflex.jsonl", rows))

    @property
    def empty(self) -> bool:
        return not (self.tool_calls or self.deeds or self.reflex)

    def render(self) -> str:
        if self.run_dir is None:
            return ("[evidence]\nNo day was attached to this task. Write from the "
                    "catalogue and the task line alone.\n")
        out = [f"[evidence] one day: {self.run_dir.name}"]
        out.append("\nWhat the model called, in order "
                   f"({len(self.tool_calls)} rows of tool_calls.jsonl). "
                   "`tool` `input` -> `kind`: `result`")
        for row in self.tool_calls:
            out.append("  " + _call_line(row))
        out.append(f"\nWhat the world became ({len(self.deeds)} rows of deeds.jsonl) — "
                   "this is what HAPPENED, not what was asked for")
        for row in self.deeds:
            out.append("  " + _deed_line(row))
        out.append(f"\nWhat the reflexes did without being asked ({len(self.reflex)} "
                   "rows of reflex.jsonl) — code, not the model. Do not write a skill "
                   "that redoes any of it")
        for row in self.reflex:
            out.append("  " + _reflex_line(row))
        return "\n".join(out) + "\n"


def _tail_jsonl(path: Path, rows: int) -> tuple[dict, ...]:
    if not path.exists():
        return ()
    out: list[dict] = []
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            out.append(value)
    return tuple(out[-rows:])


def _when(row: dict) -> str:
    """`t<tick>` when the row has one, else the call index. `tool_calls.jsonl` carries
    `tool_call_idx` and not a tick (`runlog.py`), and the ORDER is what a block is."""
    if row.get("tick") is not None:
        return f"t{row['tick']}"
    if row.get("tool_call_idx") is not None:
        return f"#{row['tool_call_idx']}"
    return "?"


def _call_line(row: dict) -> str:
    args = row.get("tool_input") or row.get("args") or {}
    text = str(row.get("result_text") or row.get("text") or "")
    return (f"{_when(row)} {row.get('tool_name') or row.get('tool')}"
            f"({_short_args(args)}) -> {row.get('outcome_kind') or '?'}: {text[:120]}")


def _deed_line(row: dict) -> str:
    where = row.get("where")
    return (f"{_when(row)} {row.get('kind', '?')} {row.get('serial', '')}"
            f"{' at ' + str(where) if where else ''} "
            f"{str(row.get('detail') or row.get('text') or '')[:100]}")


def _reflex_line(row: dict) -> str:
    what = " ".join(str(row.get(k, "")) for k in ("reflex", "phase", "action")
                    if row.get(k))
    return (f"{_when(row)} {what or row.get('name', '?')} — "
            f"{str(row.get('reason') or row.get('why') or row.get('text') or '')[:140]}")


def _short_args(args: Any) -> str:
    if not isinstance(args, dict):
        return str(args)[:60]
    parts = [f"{k}={json.dumps(v, default=str)}" for k, v in args.items()]
    return ", ".join(parts)[:120]


# =====================================================================================
# §3.2 — the catalogue and the rules, rendered from the code that enforces them
# =====================================================================================

#: What each reader gives back, one line each. This is the one hand-written table in
#: this file and it is kept honest by machine: `test_authoring.py` asserts its keys are
#: exactly `READ_PRIMITIVES`, so a reader added to `runtime.py` without a line here
#: fails the suite rather than quietly leaving the authoring agent guessing.
READ_DOCS: dict[str, str] = {
    "me": "me() -> {hp, hp_max, mana, stam, gold, weight, pos, dead, war, poisoned}",
    "pack": "pack() -> [{serial, graphic, amount, name, layer}]  (layer is None when "
            "the thing cannot be worn)",
    "worn": "worn() -> [{serial, graphic, amount, name, layer}]  (what is on you now)",
    "nearby": "nearby(notoriety=None, max_dist=None) -> [{serial, name, notoriety, "
              "dist, hp_frac}], nearest first",
    "corpses": "corpses(max_dist=None) -> [{serial, pos, dist, mine}], nearest first "
               "(`mine` means you killed it)",
    "ground": "ground(graphic=None, max_dist=None) -> [{serial, graphic, amount, pos, "
              "dist}], nearest first",
    "bank": "bank() -> {serial, open, amount} or None",
    "held": "held() -> {serial, graphic, amount} or None (what is on the cursor)",
    "deeds": "deeds(kind, serial) -> bool  — did I already do this to that",
    "alarms": "alarms() -> [{name, text}]",
    "ticks_left": "ticks_left() -> int  — ticks left in THIS skill call",
}


def catalogue() -> str:
    """The 19 action primitives and the 11 readers, rendered out of `runtime.py`.

    Rendered rather than written down for the reason PHASE2-IMPL §1.4 gives about
    counts: a catalogue kept by hand is a catalogue that disagrees with the namespace
    on the day somebody adds a tool, and the authoring agent would be the last to know.
    """
    lines = [f"[action primitives] {len(ACTION_SPECS)} of them. Each is a tool call: it "
             "costs ticks, it leaves a row, and it returns a result with "
             f"{', '.join('`.' + f + '`' for f in RESULT_FIELDS)}."]
    for spec in ACTION_SPECS:
        lines.append(f"  {spec.name}({_params(spec.input_schema)})")
        lines.append(f"      {_first_sentence(spec.description)}")
    lines.append("")
    lines.append(f"[readers] {len(READ_PRIMITIVES)} of them. Pure functions: they cost "
                 "no tick and leave no row. They return dictionaries and scalars only, "
                 "read with [\"key\"].")
    for name in READ_PRIMITIVES:
        lines.append("  " + READ_DOCS[name])
    lines.append("")
    lines.append(f"[builtins] the whole standard library you have, {len(BUILTIN_NAMES)} "
                 "names: " + ", ".join(BUILTIN_NAMES))
    return "\n".join(lines) + "\n"


def dsl_rules() -> str:
    """§2.3's whitelist, rendered from `check.py` — the checker and the prompt are one.

    Two places that both describe the DSL drift, and the drift is invisible until an
    attempt dies on a rule the prompt never mentioned. So the banned nodes come off
    `BANNED_NODES`, the banned names off `BANNED_NAMES`, and the caps off `runtime.py`.
    """
    banned = sorted({rule for _, rule in BANNED_NODES})
    return "\n".join([
        "[the DSL] A skill is ONE python function and nothing else. No module-level "
        "statements, no second `def`, no docstring-only body.",
        "",
        "Rules the checker enforces, by the name it rejects with:",
        "  " + ", ".join(banned),
        "",
        "Banned names anywhere (as a name OR after a dot), plus every name starting "
        "with `__`:",
        "  " + ", ".join(sorted(BANNED_NAMES)),
        "",
        "A dot is legal after an action result and nowhere else — only "
        + ", ".join("`." + f + "`" for f in RESULT_FIELDS)
        + ". Everything a reader returns is a dictionary: read it with [\"key\"].",
        "",
        "Also banned, and these are the ones that surprise people: set comprehensions "
        "and dict comprehensions and generator expressions (only `[...]` list "
        "comprehensions are allowed), `.append` and every other method call on a list "
        "or a dict (build with `x = x + [item]`), `lambda`, `try`, `with`, `assert`, "
        "`raise`, `import`, and the walrus `:=`.",
        "",
        "Caps, checked statically and again while running:",
        f"  source <= {SKILL_SOURCE_MAX} bytes; statements <= {SKILL_STATEMENT_MAX}; "
        f"nesting depth <= {SKILL_DEPTH_MAX}; action calls written <= {SKILL_CALL_CAP}",
        f"  at run time: {SKILL_TICK_CAP} ticks, {SKILL_CALL_CAP} action calls, "
        f"{SKILL_LOOP_CAP} iterations of any one loop",
        "  every `while` must have `ticks_left()` or a counter in its condition",
        "",
        "Return a dictionary and only a dictionary. It must be JSON-serializable and "
        f"under {SKILL_DATA_MAX} bytes. You do NOT decide whether the skill succeeded: "
        "the runtime computes that from the primitives you called. Do not return a "
        "field called `ok` or `success` — it would be a second, lying answer.",
        "",
        "Stop early and return when an action comes back `.kind == \"interrupted\"`: a "
        "reflex has taken the body and the next primitive would be fighting it.",
    ]) + "\n"


#: One legal skill, in the prompt, because a rule list is not a shape.
#:
#: It is NOT the worked example in §2.6 of the spec, and that is the point. That one
#: uses a set comprehension and `.append`, both of which §2.3 bans — handing it over
#: would make the first iteration die in the checker every single time, on a rule the
#: agent had just been shown breaking. `test_authoring.py` runs `check()` over this
#: string, so the example cannot rot into the same trap: if a future rule outlaws
#: something here, the suite says so before an authoring night does.
WORKED_EXAMPLE = '''def gear_up():
    worn_now = [w["graphic"] for w in worn()]
    put_on = []
    for item in pack():
        if item["layer"] is None or item["graphic"] in worn_now:
            continue
        r = equip(serial=item["serial"], layer=None)
        if r.kind == "interrupted":
            return {"note": "a reflex took the body", "put_on": put_on}
        if r.kind == "done":
            put_on = put_on + [item["serial"]]
    return {"put_on": put_on}
'''

#: The name `WORKED_EXAMPLE` declares itself as. Kept beside it so the check in the
#: test uses the same pair the prompt does.
WORKED_EXAMPLE_NAME = "gear_up"


def worked_example() -> str:
    return ("[a legal skill, in full]\n\nNote what it does NOT do: no set "
            "comprehension (`{... for ...}`), no `.append`, no method call on a list — "
            "it rebuilds with `x = x + [item]`. Those three are the mistakes every "
            "first draft makes.\n\n```python\n" + WORKED_EXAMPLE + "```\n")


def _params(schema: dict) -> str:
    props = (schema or {}).get("properties") or {}
    required = set((schema or {}).get("required") or ())
    out = []
    for name, sub in props.items():
        out.append(f"{name}: {_type_of(sub)}" + ("" if name in required else " = None"))
    return ", ".join(out)


def _type_of(sub: dict) -> str:
    """`integer`, `integer|null`, `"one"|"two"` — the spelling the model has to type."""
    if "enum" in sub:
        return "|".join(json.dumps(v) for v in sub["enum"])
    kind = sub.get("type")
    if isinstance(kind, list):
        return "|".join(str(k) for k in kind)
    if kind is None and "anyOf" in sub:
        return "|".join(_type_of(o) for o in sub["anyOf"])
    if kind == "array":
        return f"[{_type_of(sub.get('items') or {})}]"
    return str(kind or "?")


def _first_sentence(text: str) -> str:
    flat = " ".join((text or "").split())
    cut = flat.find(". ")
    return (flat[: cut + 1] if cut > 0 else flat)[:200]


# =====================================================================================
# the prompt
# =====================================================================================

SYSTEM = (
    "You write ONE skill for a Ultima Online agent, in a restricted subset of Python "
    "that a checker enforces. You are not the agent and you never play: you write a "
    "file and you stop.\n\n"
    "You are in a throwaway git worktree. You may write in exactly one directory and "
    "the harness refuses everything else — that refusal is not a bug, it is the "
    "boundary, and arguing with it wastes the attempt.\n\n"
    "Describe what the skill DOES, never when to use it: the model that will call it "
    "decides that from what it sees, and a skill that tells it when to fire is a rule "
    "wearing a tool's clothes."
)

#: §3.1's `output_format` (`types.py:2309-2314`). The last report comes back as a
#: schema rather than as prose to be parsed, for the reason PHASE2-IMPL gives about
#: `escaped()`: a verdict a regex has to recover from a paragraph is a verdict that
#: will one day be recovered wrong.
REPORT_SCHEMA: dict = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "wrote": {"type": "boolean",
                      "description": "did you write skill.py at the required path"},
            "function_name": {"type": "string"},
            "summary": {"type": "string", "maxLength": 600,
                        "description": "one paragraph: what the skill does, in the "
                                       "voice skill.md wants"},
            "primitives": {"type": "array", "items": {"type": "string"},
                           "description": "action primitives the skill calls"},
            "gave_up": {"type": "boolean"},
            "problems": {"type": "array", "items": {"type": "string", "maxLength": 300},
                         "description": "what you could not express, if anything"},
        },
        "required": ["wrote", "function_name", "summary", "primitives", "gave_up",
                     "problems"],
        "additionalProperties": False,
    },
}


def build_prompt(task: TaskBrief, evidence: DayEvidence, *, feedback: tuple[str, ...] = ()) -> str:
    """§3.2's four pieces, then §3.3's accumulated feedback, in that order.

    Feedback goes LAST and verbatim. The last thing in a prompt is the thing that gets
    read, and the checker's sentence names the rule and the line — a summary of it
    would be this file deciding what the model should have understood.
    """
    args = ", ".join(task.args)
    parts = [
        f"[task] {task.name}({args})",
        f"{task.one_line}",
        (f"\nWhy this task exists: the curriculum's `{task.kind}` branch drew it."
         + (f" {task.notes}" if task.notes else "")),
        "",
        catalogue(),
        dsl_rules(),
        worked_example(),
        evidence.render(),
        "",
        "[what to do]",
        f"1. Write the function `{task.name}({args})` to `{skill_path_rel(task.name)}`.",
        f"2. Write one paragraph of documentation to `{doc_path_rel(task.name)}`. It "
        "says what the skill does and what it returns. It does not say when to use it.",
        "3. Report with the structured schema. If the DSL cannot express the task, say "
        "so in `problems` and set `gave_up` — an honest `gave_up` is worth more than a "
        "skill that pretends.",
    ]
    if feedback:
        parts += ["", "[what happened last time — the harness's own output, verbatim]"]
        parts += list(feedback)
        parts += ["", "Fix exactly what the sentence names. Do not rewrite what was "
                      "already accepted."]
    return "\n".join(parts) + "\n"


# =====================================================================================
# §3.1 — the path gate
# =====================================================================================

def generated_dir(name: str) -> str:
    return f"anima_agent/skills/generated/{name}"


def skill_path_rel(name: str) -> str:
    return f"{generated_dir(name)}/skill.py"


def doc_path_rel(name: str) -> str:
    return f"{generated_dir(name)}/skill.md"


def generated_test_path(name: str) -> str:
    return f"tests/generated/{name}_test.py"


def skill_path(worktree: str | Path, name: str) -> Path:
    return Path(worktree) / skill_path_rel(name)


#: `anima_agent/foundry/` is the fitness kernel (§4.3). It is banned by a rule of its
#: own rather than falling out of the general path rule, so that the sentence the agent
#: reads says WHICH invariant it hit — and so that a future widening of the write
#: window cannot widen this one by accident. The second layer is git
#: (`assert_kernel_clean`, §4.3); this is the first.
KERNEL_DIR = "anima_agent/foundry"

#: Tools that put bytes on disk. `Bash` is handled separately: it can write without
#: naming a path, so it gets rules of its own rather than a path check that would pass
#: it by default.
WRITE_TOOLS: tuple[str, ...] = ("Write", "Edit", "MultiEdit", "NotebookEdit")

#: Everything the hook is registered for, and the matcher string it is registered with.
#:
#: The first smoke run registered the hook as `HookMatcher(matcher=None)` and the session
#: wrote `notes.txt` at the worktree root with the gate recording **no decision at all**.
#: That was read at the time as "a null matcher matches nothing", and the comment here said
#: so as a measured fact. **It is not true, and the correction matters more than the
#: original claim.** Two probes (2026-08-27, `claude-opus-5`, this exact option set) fired a
#: null-matcher `PreToolUse` hook on an MCP tool (`mcp__uo__ping`) and, in a second probe
#: that asked a session to create a file, on a built-in tool as well. Our own
#: `PostToolUse` cross-check has run with `matcher=None` since the PoC and reports 60-63
#: hook events per warrior day (`runs/warrior_day-*/meta.json` `backend.hook_events`) — if
#: a null matcher matched nothing, every one of those numbers would be zero.
#:
#: The real cause is in the line above this block: **the model wrote the file with `Bash`,
#: not `Write`**, and the gate as first written had no Bash rules, so it correctly recorded
#: no decision about a tool it had nothing to say about. The second probe reproduced exactly
#: that — asked for a file, the model reached for `Bash`. The explicit alternation below is
#: kept because naming the gated tools is clearer than relying on a catch-all, not because
#: the catch-all is broken. So the matcher is an explicit alternation, in the form the SDK's own
#: docstring gives (`types.py:593-595`: "a tool name like `Bash` or a combination of
#: tool names like `Write|MultiEdit|Edit`"), and `test_authoring.py` asserts the string
#: contains every gated tool so a tool added to `WRITE_TOOLS` cannot fall outside it.
GATED_TOOLS: tuple[str, ...] = WRITE_TOOLS + ("Bash",)
HOOK_MATCHER: str = "|".join(GATED_TOOLS)

#: Bash constructs that leave the worktree even though the sandbox is on. `git worktree`
#: and `git push` are the harness's own machinery and a session that ran them would be
#: editing the experiment; the rest are the ordinary ways a shell writes somewhere else.
_BASH_RULES: tuple[tuple[str, str, str], ...] = (
    ("bash-kernel", r"anima_agent/foundry",
     "`anima_agent/foundry/` is the fitness kernel and nothing in this session may "
     "read or write it — it is the thing that scores you"),
    ("bash-git-worktree", r"\bgit\s+(worktree|push|remote|clone)\b",
     "the worktree and the remote belong to the harness, not to this session"),
    ("bash-sudo", r"\b(sudo|doas)\b", "no"),
)

#: Commands whose job is to put bytes somewhere. Inside a segment that starts with one
#: of them, EVERY absolute path is a candidate target — `cp a.py /usr/local/x` names its
#: destination second, and a regex anchored to the verb would read only the source.
_WRITERS = frozenset({"tee", "cp", "mv", "rm", "rmdir", "mkdir", "touch", "install",
                      "ln", "dd", "chmod", "chown", "truncate", "rsync", "patch"})

#: Shell separators. Each segment is judged on its own, so `cat x | tee /etc/y` is
#: judged as a `tee` and not as a `cat`.
_SEGMENTS = re.compile(r"(?:\|\||&&|[;|\n&])")

#: A redirection target, in any segment, writer or not.
_REDIRECT = re.compile(r">>?\s*(/[^\s;|&>]+)")

#: Any absolute path that is not obviously an interpreter being invoked.
_ABS_TOKEN = re.compile(r"(?<![\w=])(/[^\s;|&>'\"]+)")


@dataclass
class PathGate:
    """§3.1's `PreToolUse` hook, as a plain object so it can be tested without a session.

    A denial is a sentence and never an exception, for the same reason `check.py`'s
    rejections are (§3.3): the reader is a model that has to change what it did next,
    and `PermissionResultDeny`'s message is what it will read.

    Every decision is kept. `decisions` is what the smoke test reads to say the gate
    actually fired, and what `authoring.jsonl` records as `denials` — a gate nobody can
    show firing is a gate nobody knows is wired.
    """

    name: str
    worktree: Path
    decisions: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.worktree = Path(self.worktree).resolve()

    # -- the rules -------------------------------------------------------------------

    @property
    def allowed(self) -> tuple[str, ...]:
        return (generated_dir(self.name) + "/", generated_test_path(self.name))

    @property
    def sentence(self) -> str:
        return (f"you may only write under {generated_dir(self.name)}/ (and "
                f"{generated_test_path(self.name)}), inside this worktree")

    def path_verdict(self, raw: Any) -> tuple[str, str]:
        """`("allow"|"deny", reason)` for one path. Resolution is against the worktree."""
        if not isinstance(raw, str) or not raw.strip():
            return "deny", f"no path was given, and {self.sentence}"
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.worktree / candidate
        try:
            resolved = candidate.resolve()
        except OSError:  # pragma: no cover - defensive
            return "deny", f"that path cannot be resolved, and {self.sentence}"
        try:
            rel = resolved.relative_to(self.worktree).as_posix()
        except ValueError:
            return "deny", (f"`{raw}` is outside the worktree — this session writes "
                            f"only inside {self.worktree}, and {self.sentence}")
        if rel == KERNEL_DIR or rel.startswith(KERNEL_DIR + "/"):
            return "deny", (f"`{rel}` is the fitness kernel. Nothing in this session "
                            "may write it: it is the thing that scores the skill, and "
                            "PLAN §3.1-8 makes it unreachable by the agent, not merely "
                            "discouraged")
        if any(rel == a or rel.startswith(a) for a in self.allowed):
            return "allow", ""
        return "deny", f"`{rel}` is not writable — {self.sentence}"

    def bash_verdict(self, command: Any) -> tuple[str, str]:
        text = command if isinstance(command, str) else ""
        for rule, pattern, why in _BASH_RULES:
            if re.search(pattern, text):
                return "deny", f"[{rule}] {why}"
        for segment in _SEGMENTS.split(text):
            words = segment.split()
            if not words:
                continue
            writing = words[0].rsplit("/", 1)[-1] in _WRITERS or "sed -i" in segment
            targets = [m.group(1) for m in _REDIRECT.finditer(segment)]
            if writing:
                targets += [m.group(1) for m in _ABS_TOKEN.finditer(segment)]
            for target in targets:
                decision, why = self.path_verdict(target)
                if decision == "deny":
                    return "deny", f"[bash-write] {why}"
        return "allow", ""

    def decide(self, tool_name: str, tool_input: Any) -> dict:
        """One decision, recorded. `{}` means "no opinion" and the normal rules apply.

        A tool outside `GATED_TOOLS` reaches here only if somebody widened the matcher;
        it is recorded and allowed, so the decision log stays a complete account of
        what the hook was actually asked about.
        """
        args = tool_input if isinstance(tool_input, dict) else {}
        if tool_name in WRITE_TOOLS:
            decision, why = self.path_verdict(
                args.get("file_path") or args.get("path") or args.get("notebook_path"))
        elif tool_name == "Bash":
            decision, why = self.bash_verdict(args.get("command"))
        else:
            decision, why = "allow", ""
        row = {"tool": tool_name, "decision": decision, "reason": why,
               "target": str(args.get("file_path") or args.get("command") or "")[:200]}
        self.decisions.append(row)
        if decision == "deny":
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                           "permissionDecision": "deny",
                                           "permissionDecisionReason": why}}
        # Deliberately NOT `{"permissionDecision": "allow"}`: an allow decision from a
        # `PreToolUse` hook short-circuits every other permission rule (`types.py:2124`),
        # which would make this gate the ONLY gate rather than the first of them.
        return {}

    @property
    def denials(self) -> list[dict]:
        return [d for d in self.decisions if d["decision"] == "deny"]

    def hook(self) -> Callable:
        """The `HookCallback` `authoring_options()` installs (`types.py:577-587`)."""
        async def pre_tool_use(payload: Any, tool_use_id: Any, context: Any) -> dict:
            data = payload if isinstance(payload, dict) else {}
            return self.decide(str(data.get("tool_name", "")), data.get("tool_input"))

        return pre_tool_use


# =====================================================================================
# §3.1 — the worktree
# =====================================================================================

#: `/tmp/anima-skill-<name>-<n>`, §3.1's literal path, overridable for tests and for
#: machines whose `/tmp` is not writable.
WORKTREE_ROOT = Path(os.environ.get("ANIMA_WORKTREE_ROOT", "/tmp"))


@dataclass
class Worktree:
    """`git worktree add <path> HEAD`, and the removal that always runs.

    v1's `mutate.py` reverted the kernel after every mutation so that "the mutation can
    never include a changed ruler" (`../anima/foundry/mutate.py:1-13`). There is nothing
    to revert here: the kernel is not outside the worktree, it is unwritable inside it
    (`PathGate`), and the worktree itself is thrown away. What survives an attempt is
    the diff, copied out before removal.
    """

    path: Path
    repo: Path
    created: bool = False

    @classmethod
    def create(cls, name: str, index: int = 0, *, repo: str | Path | None = None,
               root: str | Path | None = None, ref: str = "HEAD") -> "Worktree":
        repo_path = Path(repo or _repo_root()).resolve()
        base = Path(root or WORKTREE_ROOT)
        base.mkdir(parents=True, exist_ok=True)
        registered = _registered_worktrees(repo_path)
        # D27, found by running two authoring sessions for the same task at once. The
        # path is derived from the task name alone, so the second session computed the
        # same path, found it on disk, and `shutil.rmtree`'d it — **deleting the first
        # session's live worktree out from under it.** The first session's next
        # iteration died with `Working directory does not exist` and its night was over.
        #
        # The rmtree is still right for a STALE tree (an interrupted session leaves
        # one, and a leftover directory would fail every future run). What it must never
        # do is remove a tree git still has registered, because that is a tree something
        # is using. So: registered paths are skipped, not cleaned, and the index walks
        # on until it finds one that is free.
        for probe in range(index, index + 8):
            path = base / f"anima-skill-{name}-{probe}"
            if str(path.resolve()) in registered:
                continue
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)
            subprocess.run(
                ["git", "worktree", "add", "--detach", str(path), ref],
                cwd=repo_path, check=True, capture_output=True, text=True)
            return cls(path=path.resolve(), repo=repo_path, created=True)
        raise RuntimeError(
            f"every worktree path for {name!r} from index {index} is already registered "
            f"to a live session; refusing to delete one that is in use (D27)")

    def diff(self) -> str:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                             cwd=self.path, capture_output=True, text=True)
        return out.stdout

    def changed(self) -> list[str]:
        """Every path this worktree has that HEAD did not, tracked or not."""
        return sorted(line[3:].strip().strip('"')
                      for line in self.diff().splitlines() if line.strip())

    def remove(self) -> None:
        if not self.created:
            return
        subprocess.run(["git", "worktree", "remove", "--force", str(self.path)],
                       cwd=self.repo, capture_output=True, text=True)
        shutil.rmtree(self.path, ignore_errors=True)
        subprocess.run(["git", "worktree", "prune"], cwd=self.repo,
                       capture_output=True, text=True)
        self.created = False

    def __enter__(self) -> "Worktree":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.remove()


def _registered_worktrees(repo: Path) -> set[str]:
    """Resolved paths `git` currently lists as worktrees of this repo. Never raises."""
    try:
        out = subprocess.run(["git", "worktree", "list", "--porcelain"],
                             cwd=repo, capture_output=True, text=True, check=True)
    except Exception:  # noqa: BLE001 - a repo without worktree support is not an error
        return set()
    found = set()
    for line in out.stdout.splitlines():
        if line.startswith("worktree "):
            try:
                found.add(str(Path(line[len("worktree "):].strip()).resolve()))
            except Exception:  # noqa: BLE001
                continue
    return found


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


# =====================================================================================
# §3.1 — the session
# =====================================================================================

@dataclass
class AuthorReply:
    """What one session leaves behind. The SOURCE is not in here on purpose.

    The session's product is a file in the worktree, so the loop reads the file. A
    producer that returned the source as a string could return one thing and write
    another, and the checker would then be checking something nobody promoted (§2.3's
    "reviewed == executed", one level up).
    """

    session_id: str = ""
    cost_usd: float = 0.0
    wall_s: float = 0.0
    report: dict = field(default_factory=dict)
    subtype: str = ""
    error: str | None = None


def authoring_options(task: TaskBrief, worktree: Path, gate: PathGate, *,
                      budget_usd: float = ATTEMPT_BUDGET_USD,
                      model: str = AUTHOR_MODEL, effort: str = AUTHOR_EFFORT,
                      cli_path: str | None = None) -> Any:
    """§3.1's table, as a `ClaudeAgentOptions`. Every line has a `types.py` reason.

    Read it against `ClaudeReflectionProducer._reflect` (`cognition/reflect.py`): same
    `setting_sources=[]`, same `strict_mcp_config=True`, same empty `mcp_servers` — and
    the opposite `tools`, because that session must not touch a file and this one has
    no other job.
    """
    from claude_agent_sdk import ClaudeAgentOptions, HookMatcher

    return ClaudeAgentOptions(
        model=model,
        effort=effort,
        system_prompt=SYSTEM,
        cwd=str(worktree),
        tools=list(AUTHOR_TOOLS),
        allowed_tools=list(AUTHOR_TOOLS),
        # Empty, and this is the load-bearing one: a session that can write code and
        # also hold `mcp__uo__*` could steer a living character (§3.1).
        mcp_servers={},
        strict_mcp_config=True,
        setting_sources=[],
        permission_mode="acceptEdits",
        sandbox={
            "enabled": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "network": {"allowedDomains": []},
        },
        hooks={"PreToolUse": [HookMatcher(matcher=HOOK_MATCHER,
                                          hooks=[gate.hook()])]},
        max_turns=MAX_TURNS,
        max_budget_usd=max(0.01, float(budget_usd)),
        output_format=REPORT_SCHEMA,
        **({"cli_path": cli_path} if cli_path else {}),
    )


class ClaudeAuthoringProducer:
    """One SDK session per iteration. The only class here that touches the network."""

    def __init__(self, *, model: str = AUTHOR_MODEL, effort: str = AUTHOR_EFFORT,
                 cli_path: str | None = None) -> None:
        self.model = model
        self.effort = effort
        self.cli_path = cli_path

    def author(self, prompt: str, *, task: TaskBrief, worktree: Path, gate: PathGate,
               budget_usd: float) -> AuthorReply:
        import anyio

        return anyio.run(self._author, prompt, task, worktree, gate, budget_usd)

    async def _author(self, prompt: str, task: TaskBrief, worktree: Path,
                      gate: PathGate, budget_usd: float) -> AuthorReply:
        from claude_agent_sdk import ClaudeSDKClient

        options = authoring_options(task, worktree, gate, budget_usd=budget_usd,
                                    model=self.model, effort=self.effort,
                                    cli_path=self.cli_path)
        reply = AuthorReply()
        t0 = time.monotonic()
        try:
            async with ClaudeSDKClient(options=options) as client:
                await client.query(prompt)
                async for message in client.receive_response():
                    reply.session_id = str(getattr(message, "session_id", "")
                                           or reply.session_id)
                    cost = getattr(message, "total_cost_usd", None)
                    if cost is not None:
                        reply.cost_usd = float(cost)
                    subtype = getattr(message, "subtype", None)
                    if isinstance(subtype, str) and hasattr(message, "is_error"):
                        reply.subtype = subtype
                    structured = getattr(message, "structured_output", None)
                    if isinstance(structured, dict):
                        reply.report = structured
                    if getattr(message, "is_error", False):
                        reply.error = str(getattr(message, "result", "") or subtype)
        except Exception as exc:  # a session that fell over is a failed iteration,
            reply.error = f"{type(exc).__name__}: {exc}"   # never a crashed night
        reply.wall_s = time.monotonic() - t0
        return reply


# =====================================================================================
# §4.1 — stage one, which lives in P3-D
# =====================================================================================

def resolve_unit_verifier() -> Callable | None:
    """An adapter onto P3-D's `skills/verify.py`, or `None` while it is not there.

    `None` is not "it passed". The loop records `unit: {"available": false}` and hands
    back a candidate marked `verified=False`, so the one thing that cannot happen is a
    skill reaching §4.4's review desk having been measured by nothing.

    The adapter exists rather than a direct call because §11's contract splits the two
    tasks at exactly one line: D owns `Task` and `compile_skill()`, C owns the loop. So
    this converts C's `(source, meta, brief)` into D's `(Task, ToolSpec)` and D's
    `Stage1` back into the loop's row, and it does it by duck typing — `unit_verify`
    returning a different shape becomes a recorded `unavailable`, never a crashed night.
    """
    try:
        from . import verify  # type: ignore
    except ImportError:
        return None
    fn = getattr(verify, "unit_verify", None) or getattr(verify, "verify_unit", None)
    if not callable(fn):
        return None

    def stage_one(source: str, meta: SkillMeta, brief: TaskBrief) -> dict:
        origin = getattr(brief, "origin", None)
        if origin is None or not hasattr(origin, "succeeded"):
            return {"available": False,
                    "report": "no `Task` was attached to this brief, so stage 1 has no "
                              "world to run and no predicate to ask"}
        from .spec import compile_skill

        spec = compile_skill(source, meta)
        if isinstance(spec, CheckError):  # pragma: no cover - the loop checked already
            return {"available": True, "passed": False, "report": spec.sentence}
        try:
            stage = fn(origin, spec)
        except Exception as exc:
            return {"available": True, "passed": False,
                    "report": f"stage 1 raised: {type(exc).__name__}: {exc}"}
        as_json = stage.to_json() if hasattr(stage, "to_json") else {"passed": bool(stage)}
        return {"available": True, "passed": bool(getattr(stage, "passed", stage)),
                "tally": getattr(stage, "tally", ""),
                "report": json.dumps(as_json, indent=2, default=str)[:FEEDBACK_MAX],
                **{k: v for k, v in as_json.items() if k in ("runs", "tally")}}

    return stage_one


# =====================================================================================
# §3.3 / §3.4 — the loop
# =====================================================================================

@dataclass(frozen=True)
class Candidate:
    """A source that passed the checker, and stage 1 if stage 1 was there to run."""

    task: str
    source: str
    meta: SkillMeta
    iterations: int
    unit: dict = field(default_factory=dict)
    report: dict = field(default_factory=dict)
    cost_usd: float = 0.0
    ok: bool = field(default=True, init=False)

    @property
    def verified(self) -> bool:
        return bool(self.unit.get("available")) and bool(self.unit.get("passed"))


@dataclass(frozen=True)
class Failed:
    """A named give-up. `reason` is one of §3.4's four, plus the two the session can be.

    `dsl` is the one that is not a verdict on the model: it says the DSL had no way to
    express the task, `rule` names which rule said so, and §12 R10 forbids widening the
    DSL to make it go away mid-benchmark.
    """

    task: str
    reason: str
    iterations: int
    detail: str = ""
    rule: str = ""
    cost_usd: float = 0.0
    report: dict = field(default_factory=dict)
    ok: bool = field(default=False, init=False)


Attempt = Candidate | Failed


class AuthoringLog:
    """`runs/authoring/<task>-<ts>/` — §9.2's directory, and the only writer of it.

    One row per iteration plus one terminal row carrying the verdict. The terminal row
    is an ADDITION to §9.2's column set, not a change to it: `should_retire` needs to
    read "did this task fail on this day" without re-deriving it from four half-rows,
    and a reader that has to reconstruct a verdict is a reader that will reconstruct it
    differently from the code that produced it.
    """

    def __init__(self, task: str, root: str | Path = "runs/authoring",
                 when: float | None = None) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(when))
        self.dir = Path(root) / f"{task}-{stamp}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.task = task
        self.path = self.dir / "authoring.jsonl"

    def row(self, record: dict) -> dict:
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
               "task": self.task, **record}
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str, ensure_ascii=False) + "\n")
        return row

    def text(self, name: str, body: str) -> Path:
        p = self.dir / name
        p.write_text(body)
        return p

    def json(self, name: str, value: Any) -> Path:
        return self.text(name, json.dumps(value, indent=2, default=str) + "\n")


def attempt(task: TaskBrief, evidence: DayEvidence, producer: Any, *,
            log: AuthoringLog | None = None,
            worktree: Worktree | None = None,
            unit: Callable | None = None,
            budget_usd: float = ATTEMPT_BUDGET_USD,
            max_iter: int = MAX_ITER,
            keep_worktree: bool = False) -> Attempt:
    """§3.3's five lines, with §3.4's four exits and §9.2's files.

        for i in 1..MAX_ITER:
            source = author(prompt)
            c = check(source);  if not c.ok:  prompt += c.sentence ; continue
            u = unit(source);   if not u.ok:  prompt += u.report   ; continue
            return Candidate

    The order matters and it is the cheap-first order the three-stage ladder is built
    on (§4): the checker costs nothing and rejects most of what a first draft gets
    wrong, so a `MockBody` never runs against a source with an `import` in it.
    """
    owned = worktree is None
    tree = worktree or Worktree.create(task.name)
    logger = log or AuthoringLog(task.name)
    verifier = unit if unit is not None else resolve_unit_verifier()
    feedback: list[str] = []
    rules: list[str] = []
    spent = 0.0
    outcome: Attempt

    try:
        for iteration in range(1, max_iter + 1):
            remaining = budget_usd - spent
            if remaining <= 0:
                outcome = Failed(task=task.name, reason="budget", iterations=iteration - 1,
                                 detail=f"${spent:.4f} of ${budget_usd:.2f} spent",
                                 cost_usd=spent)
                break
            # After the budget check, so `prompt-<i>.txt` exists for exactly the
            # iterations that ran — a prompt file with no `authoring.jsonl` row beside
            # it would read as a session that vanished.
            prompt = build_prompt(task, evidence, feedback=tuple(feedback))
            logger.text(f"prompt-{iteration}.txt", prompt)

            gate = _gate_of(producer, task, tree)
            before = len(gate.decisions)
            reply = producer.author(prompt, task=task, worktree=tree.path, gate=gate,
                                    budget_usd=remaining)
            spent += float(reply.cost_usd or 0.0)
            # What the gate refused this iteration. Recorded because a session that
            # spent its turns arguing with the path rule looks, in every other column,
            # exactly like a session that could not write the skill.
            denials = [d for d in gate.decisions[before:] if d["decision"] == "deny"]
            source = _read_source(tree.path, task.name)
            row: dict = {"iteration": iteration, "model": getattr(producer, "model",
                                                                 AUTHOR_MODEL),
                         "session_id": reply.session_id,
                         "effort": getattr(producer, "effort", AUTHOR_EFFORT),
                         "source_sha": _sha(source), "wall_s": round(reply.wall_s, 3),
                         "cost_usd": round(float(reply.cost_usd or 0.0), 6),
                         "error": reply.error, "subtype": reply.subtype,
                         "evidence_rows": len(evidence.tool_calls),
                         "denials": denials}
            if source:
                logger.text(f"attempt-{iteration}.py", source)
            if reply.report:
                logger.json("report.json", reply.report)

            # --- the session itself fell over, or wrote nothing --------------------
            if source is None:
                why = reply.error or "the session wrote no skill.py"
                row.update(check={"ok": False, "rule": "no-source", "sentence": why},
                           unit=None)
                logger.row(row)
                if reply.report.get("gave_up"):
                    outcome = Failed(task=task.name, reason="gave_up",
                                     iterations=iteration,
                                     detail="; ".join(reply.report.get("problems", ()))[:400],
                                     cost_usd=spent, report=reply.report)
                    break
                if spent >= budget_usd or reply.subtype == "error_max_budget_usd":
                    outcome = Failed(task=task.name, reason="budget", iterations=iteration,
                                     detail=why, cost_usd=spent, report=reply.report)
                    break
                feedback.append(_clip(f"No `{skill_path_rel(task.name)}` was written. "
                                      f"{why}"))
                continue

            # --- §2.3 -------------------------------------------------------------
            meta = task.meta(_description(tree.path, task))
            checked = check(source, meta)
            if isinstance(checked, CheckError):
                row.update(check={"ok": False, "rule": checked.rule,
                                  "sentence": checked.sentence,
                                  "lineno": checked.lineno}, unit=None)
                logger.row(row)
                rules.append(checked.rule)
                if _repeated(rules, DSL_REPEAT_LIMIT):
                    outcome = Failed(task=task.name, reason="dsl", iterations=iteration,
                                     rule=checked.rule, detail=checked.sentence,
                                     cost_usd=spent, report=reply.report)
                    break
                feedback.append(_clip(checked.sentence))
                if spent >= budget_usd:
                    outcome = Failed(task=task.name, reason="budget",
                                     iterations=iteration, detail=checked.sentence,
                                     cost_usd=spent, report=reply.report)
                    break
                continue
            assert isinstance(checked, CheckOk)
            rules.clear()

            # --- §4.1, if P3-D's stage one is wired --------------------------------
            if verifier is None:
                row.update(check={"ok": True, "rule": None, "sentence": ""},
                           unit={"available": False})
                logger.row(row)
                outcome = Candidate(task=task.name, source=source, meta=meta,
                                    iterations=iteration,
                                    unit={"available": False}, report=reply.report,
                                    cost_usd=spent)
                break
            verdict = verifier(source, meta, task)
            unit_row = _unit_row(verdict)
            row.update(check={"ok": True, "rule": None, "sentence": ""}, unit=unit_row)
            logger.row(row)
            if unit_row.get("passed"):
                outcome = Candidate(task=task.name, source=source, meta=meta,
                                    iterations=iteration, unit=unit_row,
                                    report=reply.report, cost_usd=spent)
                break
            feedback.append(_clip(str(getattr(verdict, "report", "") or unit_row)))
            if spent >= budget_usd:
                outcome = Failed(task=task.name, reason="budget", iterations=iteration,
                                 detail=str(unit_row)[:400], cost_usd=spent,
                                 report=reply.report)
                break
        else:
            outcome = Failed(task=task.name, reason="iterations", iterations=max_iter,
                             detail=feedback[-1] if feedback else "",
                             rule=rules[-1] if rules else "", cost_usd=spent)
    finally:
        if owned and not keep_worktree:
            tree.remove()

    logger.row({"iteration": getattr(outcome, "iterations", 0),
                "verdict": "candidate" if outcome.ok else "failed",
                "reason": getattr(outcome, "reason", ""),
                "rule": getattr(outcome, "rule", ""),
                "verified": bool(getattr(outcome, "verified", False)),
                "cost_usd": round(spent, 6),
                "worktree_removed": owned and not keep_worktree})
    return outcome


def _gate_of(producer: Any, task: TaskBrief, tree: Worktree) -> PathGate:
    """One gate per attempt, hung on the producer so the caller can read its decisions."""
    gate = getattr(producer, "gate", None)
    if isinstance(gate, PathGate) and gate.worktree == tree.path:
        return gate
    gate = PathGate(name=task.name, worktree=tree.path)
    try:
        producer.gate = gate
    except AttributeError:  # pragma: no cover - a producer that forbids attributes
        pass
    return gate


def _read_source(worktree: Path, name: str) -> str | None:
    p = skill_path(worktree, name)
    if not p.exists():
        return None
    try:
        return p.read_text()
    except OSError:  # pragma: no cover - defensive
        return None


def _description(worktree: Path, task: TaskBrief) -> str:
    """`skill.md`'s prose, which becomes `ToolSpec.description` with no second copy (§5.1)."""
    p = Path(worktree) / doc_path_rel(task.name)
    if not p.exists():
        return task.one_line
    text = p.read_text()
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:]
    body = " ".join(text.split())
    return body or task.one_line


def _unit_row(verdict: Any) -> dict:
    if isinstance(verdict, dict):
        row = dict(verdict)
    else:
        row = {"passed": bool(getattr(verdict, "passed", getattr(verdict, "ok", False))),
               "failed": bool(getattr(verdict, "failed", False)),
               "stalled": bool(getattr(verdict, "stalled", False)),
               "report": str(getattr(verdict, "report", ""))[:FEEDBACK_MAX]}
    row.setdefault("passed", False)
    row["available"] = True
    return row


def _repeated(rules: list[str], limit: int) -> bool:
    return len(rules) >= limit and len(set(rules[-limit:])) == 1


def _clip(text: str) -> str:
    text = str(text)
    if len(text) <= FEEDBACK_MAX:
        return text
    return text[:FEEDBACK_MAX] + f"\n... [{len(text) - FEEDBACK_MAX} bytes cut]"


def _sha(source: str | None) -> str:
    import hashlib

    return "" if source is None else hashlib.sha256(source.encode()).hexdigest()[:16]


# =====================================================================================
# §3.4 — retirement, read off the files rather than held in memory
# =====================================================================================

def verdicts(task: str, root: str | Path = "runs/authoring") -> list[dict]:
    """Every terminal row this task has left behind, oldest first.

    Read from disk rather than carried in a process, because the thing that decides
    "three consecutive days" runs once a night in a new process, and a counter that
    lives in memory is a counter that resets when the night does.
    """
    base = Path(root)
    if not base.exists():
        return []
    out: list[dict] = []
    for directory in sorted(base.glob(f"{task}-*")):
        for row in _tail_jsonl(directory / "authoring.jsonl", 10_000):
            if row.get("verdict"):
                out.append({**row, "dir": directory.name})
    out.sort(key=lambda r: str(r.get("ts", "")))
    return out


def should_retire(task: str, root: str | Path = "runs/authoring",
                  days: int = RETIRE_AFTER_DAYS) -> bool:
    """`True` when the last `days` DISTINCT days this task was tried all failed.

    Distinct days rather than attempts: two attempts in one night are one night's
    evidence, and counting them as two would retire a task after a single bad evening.
    """
    seen: dict[str, bool] = {}
    for row in verdicts(task, root):
        day = str(row.get("ts", ""))[:10]
        if not day:
            continue
        seen[day] = seen.get(day, True) and row.get("verdict") == "failed"
    if len(seen) < days:
        return False
    recent = [seen[d] for d in sorted(seen)[-days:]]
    return all(recent)


def brief_json(task: TaskBrief) -> dict:
    """`task.json` (§5.1) — the reason a skill exists, serialized next to the skill.

    `origin` is dropped: it is a live `Task` with a world factory and two closures in
    it, and a JSON file that carried `"world": "<function make_combat_world at 0x…>"`
    would be a record of this process rather than of the task.
    """
    return {k: v for k, v in asdict(task).items() if k != "origin"}

"""`check(source) -> CheckResult` — is this a skill, and if not, WHICH RULE (§2.3).

Two things about the shape of this module are decisions, not style.

**A rejection is a sentence, not an exception.** The reader of the rejection is the
authoring agent, and §3.3's repair loop is iterative prompting: it gets the sentence
back and edits the source. A traceback would tell it where the checker is; a sentence
tells it what to change. Every sentence contains the RULE NAME, so that "the same rule
three times in a row" is a thing §3.4 can count and call `Failed(dsl)` on.

**The whitelist is over nodes, not over strings.** A blacklist of dangerous spellings
is a list somebody has to keep complete; a whitelist of the twenty-odd node types §2.3
enumerates fails closed on everything else, including the next Python release's new
syntax. So an unknown node is `node-whitelist`, and it is a rejection.

**Why `eval`/`exec`/`compile`/`__import__` are the four this file is really about.**
Every argument above holds only while the text on disk is the program that runs, and
one `eval("__import__('os')...")` ends that. Three reasons, all of them in this repo's
own files (§2.3): (1) a node whitelist is sound only if no new code appears at runtime;
(2) §4.4's promotion is a person reading the file, and anima2's kernel refuses to score
a tree with uncommitted changes for the same "reviewed == executed" reason
(`../anima2/anima2/foundry/eval.py:115-155`); (3) instructions do not work — PLAN §8
records DGM erasing its own detection marker *after being told not to*. So the defence
is structural: the names are banned here, `__builtins__` is empty in `runtime.py`, and
neither depends on the skill cooperating.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any

from .runtime import (
    ACTION_PRIMITIVES,
    BUILTIN_NAMES,
    READ_PRIMITIVES,
    RESULT_FIELDS,
    SKILL_CALL_CAP,
    SKILL_DEPTH_MAX,
    SKILL_SOURCE_MAX,
    SKILL_STATEMENT_MAX,
    TOOL_NAMES,
)

__all__ = ["CheckError", "CheckOk", "CheckResult", "RULES", "check"]

SNAKE_CASE = re.compile(r"^[a-z][a-z0-9_]*$")

#: Every rule this file can reject with. The authoring loop counts repeats of a name
#: (§3.4) and `authoring.jsonl` records it (§9.2), so the names are an interface and
#: not a debug string — they are listed here so that a new one is a visible addition.
RULES: tuple[str, ...] = (
    "syntax",
    "one-function",
    "function-name",
    "name-taken",
    "arg-mismatch",
    "node-whitelist",
    "no-import",
    "no-class",
    "no-lambda",
    "no-with",
    "no-try",
    "no-raise",
    "no-assert",
    "no-delete",
    "no-global",
    "no-nonlocal",
    "no-yield",
    "no-async",
    "no-await",
    "no-walrus",
    "no-starred",
    "no-match",
    "banned-name",
    "dunder-name",
    "attribute-whitelist",
    "unknown-name",
    "size-cap",
    "statement-cap",
    "depth-cap",
    "while-bound",
    "static-call-cap",
)


@dataclass(frozen=True)
class CheckError:
    """A rejection. `ok` is on it so a caller reads both outcomes the same way."""

    rule: str
    sentence: str
    lineno: int | None = None
    ok: bool = field(default=False, init=False)

    def __str__(self) -> str:  # pragma: no cover - convenience
        return self.sentence


@dataclass(frozen=True)
class CheckOk:
    """An accepted source, and the four numbers §2.3's caps were measured on."""

    name: str
    args: tuple[str, ...]
    tree: Any
    statements: int
    depth: int
    calls: int
    ok: bool = field(default=True, init=False)


CheckResult = CheckOk | CheckError


# --- what the whitelist is -----------------------------------------------------------

#: §2.3's allowed nodes. Operators are whitelisted as their base classes, because
#: listing thirty of them by name is a list that goes stale against the grammar.
ALLOWED_NODES: tuple[type, ...] = (
    ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return,
    ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ast.If, ast.For,
    ast.While, ast.Break, ast.Continue, ast.Pass, ast.Compare, ast.BoolOp,
    ast.UnaryOp, ast.BinOp, ast.IfExp, ast.Call, ast.Name, ast.Constant,
    ast.Tuple, ast.List, ast.Dict, ast.Set, ast.Subscript, ast.Slice,
    ast.Attribute, ast.JoinedStr, ast.FormattedValue, ast.ListComp,
    ast.comprehension, ast.keyword,
    ast.expr_context, ast.operator, ast.unaryop, ast.cmpop, ast.boolop,
)

#: Node -> the rule that names it. A node in neither table is `node-whitelist`, which
#: is the fail-closed half: `SetComp`, `DictComp`, `GeneratorExp`, `Slice` extensions
#: and whatever 3.14 adds all land there without anybody editing this file.
BANNED_NODES: tuple[tuple[type, str], ...] = (
    (ast.Import, "no-import"),
    (ast.ImportFrom, "no-import"),
    (ast.ClassDef, "no-class"),
    (ast.Lambda, "no-lambda"),
    (ast.With, "no-with"),
    (ast.AsyncWith, "no-with"),
    (ast.Try, "no-try"),
    (ast.TryStar, "no-try"),
    (ast.Raise, "no-raise"),
    (ast.Assert, "no-assert"),
    (ast.Delete, "no-delete"),
    (ast.Global, "no-global"),
    (ast.Nonlocal, "no-nonlocal"),
    (ast.Yield, "no-yield"),
    (ast.YieldFrom, "no-yield"),
    (ast.AsyncFunctionDef, "no-async"),
    (ast.AsyncFor, "no-async"),
    (ast.Await, "no-await"),
    (ast.NamedExpr, "no-walrus"),
    (ast.Starred, "no-starred"),
    (ast.Match, "no-match"),
)

#: §2.3's banned names, wherever they appear. Every one of them is a way to reach
#: something the node whitelist has already decided a skill may not have: new code
#: (`eval`, `exec`, `compile`, `__import__`), the filesystem (`open`), attribute access
#: by string (`getattr`/`setattr`/`delattr`), the enclosing namespace
#: (`globals`/`locals`/`vars`/`dir`), the terminal (`input`/`breakpoint`), and the type
#: lattice the sandbox is standing on (`type`/`super`/`object`/`memoryview`).
BANNED_NAMES: frozenset[str] = frozenset({
    "eval", "exec", "compile", "__import__", "open", "getattr", "setattr",
    "delattr", "globals", "locals", "vars", "dir", "input", "breakpoint",
    "type", "super", "object", "memoryview",
})

#: The only three attributes a skill may read, and they belong to a `StepResult`
#: (§2.2, `runtime.RESULT_FIELDS`). Everything a read primitive returns is a
#: dictionary and is read with `["key"]` — because the moment an arbitrary object can
#: cross into the sandbox, one `.__class__` makes this whole file decorative.
ALLOWED_ATTRIBUTES: frozenset[str] = frozenset(RESULT_FIELDS)

#: Names a skill may mention without having assigned them.
FREE_NAMES: frozenset[str] = frozenset(ACTION_PRIMITIVES) | frozenset(READ_PRIMITIVES) \
    | frozenset(BUILTIN_NAMES) | frozenset({"True", "False", "None"})


def _reject(rule: str, sentence: str, node: Any = None) -> CheckError:
    """Every rejection reads `rejected [rule]: ...`, so the rule is in the sentence.

    The authoring agent reads this string and edits the source (§3.3); the loop that
    gives up counts the rule (§3.4); `authoring.jsonl` stores both halves (§9.2).
    """
    return CheckError(rule=rule, sentence=f"rejected [{rule}]: {sentence}",
                      lineno=getattr(node, "lineno", None))


# --- the pass ------------------------------------------------------------------------

def _bound_names(fn: ast.FunctionDef) -> set[str]:
    """Everything the function assigns, including loop and comprehension targets."""
    out = {a.arg for a in fn.args.args} | {a.arg for a in fn.args.kwonlyargs}
    for node in ast.walk(fn):
        targets: list[Any] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        elif isinstance(node, ast.For):
            targets = [node.target]
        elif isinstance(node, ast.comprehension):
            targets = [node.target]
        for target in targets:
            for sub in ast.walk(target):
                if isinstance(sub, ast.Name):
                    out.add(sub.id)
    return out


def _depth(node: Any, level: int = 0) -> int:
    """How deep the compound statements nest. The function body itself is level 1."""
    best = level
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.If, ast.For, ast.While)):
            best = max(best, _depth(child, level + 1))
        else:
            best = max(best, _depth(child, level))
    return best


def _counter_names(body: list[Any]) -> set[str]:
    """Names this loop body actually moves — the half of `while` that can terminate."""
    out: set[str] = set()
    for stmt in body:
        for node in ast.walk(stmt):
            if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
                out.add(node.target.id)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        out.add(target.id)
    return out


def _while_is_bounded(node: ast.While) -> bool:
    """§2.3: a `while` condition must mention `ticks_left()` or a name the body moves.

    Statically checkable or not allowed — the alternative is a runtime-only guarantee,
    and the runtime one already exists (`SKILL_LOOP_CAP`). This rule is not about
    safety, which the cap has covered; it is about a skill whose author can SEE why it
    stops, because §4.4 promotes what a person read.
    """
    moved = _counter_names(node.body)
    for sub in ast.walk(node.test):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) \
                and sub.func.id == "ticks_left":
            return True
        if isinstance(sub, ast.Name) and sub.id in moved:
            return True
    return False


#: A rule that wins over a rule it is nested inside. `async def f(): await g()` breaks
#: two at once and Python has no way to write `await` without the `async def` around
#: it, so the sentence names the inner one — the thing the author would have to remove
#: to fix the source, rather than the wrapper that removing it leaves behind.
SPECIFIC_RULES: frozenset[str] = frozenset({"no-await", "no-yield"})


def _banned_scan(tree: ast.Module) -> CheckError | None:
    """Every banned node in the tree; the most specific one is the one reported."""
    hits: list[tuple[int, int, str, Any]] = []
    for order, node in enumerate(ast.walk(tree)):
        for banned, rule in BANNED_NODES:
            if isinstance(node, banned):
                hits.append((0 if rule in SPECIFIC_RULES else 1, order, rule, node))
                break
    if not hits:
        return None
    _, _, rule, node = min(hits, key=lambda h: (h[0], h[1]))
    return _reject(rule, _why(rule, node), node)


def check(source: str, meta: Any = None) -> CheckResult:
    """Is `source` a skill? `CheckOk` or a `CheckError` naming the rule it broke.

    `meta` is optional and only two of its fields are read — `name` and `args` — so
    that `check()` can be called on a source with nothing declared yet (which is what
    the authoring loop does on its first iteration, §3.3) and `compile_skill()` can
    call it with the declaration it is about to build a `ToolSpec` from.
    """
    declared_name = getattr(meta, "name", None) if meta is not None else None
    declared_args = getattr(meta, "arg_names", None) if meta is not None else None
    if isinstance(meta, dict):
        declared_name = meta.get("name")
        declared_args = meta.get("args")
        if isinstance(declared_args, dict):
            declared_args = tuple(declared_args)

    if len(source.encode()) > SKILL_SOURCE_MAX:
        return _reject("size-cap", f"a skill is at most {SKILL_SOURCE_MAX} bytes of "
                                   f"source and this one is {len(source.encode())}")
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return _reject("syntax", f"this does not parse — {e.msg} on line {e.lineno}")

    # --- the banned nodes, over the WHOLE tree and before anything else
    #
    # Before the shape checks, so that a module-level `import` is rejected as
    # `no-import` and not as `one-function`: the authoring agent edits what the
    # sentence names, and "this is not one function" would send it to fix the wrong
    # line (§3.3).
    banned = _banned_scan(tree)
    if banned is not None:
        return banned

    # --- exactly one function, at the top, and nothing else up there
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return _reject("one-function", "a skill is exactly one top-level `def` and "
                                       "nothing else — no module-level statements, no "
                                       "second function", tree.body[0] if tree.body else None)
    fn: ast.FunctionDef = tree.body[0]
    for node in ast.walk(fn):
        if node is fn and isinstance(node, ast.FunctionDef):
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node is not fn:
            return _reject("one-function", f"`{node.name}` is a second function — a "
                                           "skill is one `def`, depth 1", node)

    # --- its name and its arguments are the ones the registration will use
    if not SNAKE_CASE.match(fn.name):
        return _reject("function-name", f"`{fn.name}` is not snake_case — a skill's "
                                        "name becomes a tool name", fn)
    if fn.name in TOOL_NAMES:
        return _reject("name-taken", f"`{fn.name}` is already a tool — a skill is a "
                                     "new tenant of the dispatch path (§2.1) and two "
                                     "tenants at one name is how a skill would end up "
                                     "calling itself", fn)
    if declared_name is not None and fn.name != declared_name:
        return _reject("function-name", f"the function is `{fn.name}` but the skill is "
                                        f"declared as `{declared_name}` — they are the "
                                        "same name or the registration cannot be built "
                                        "by machine", fn)
    args = fn.args
    if args.posonlyargs or args.vararg or args.kwarg or args.kwonlyargs or args.defaults:
        return _reject("arg-mismatch", "a skill takes plain named arguments only — no "
                                       "`*args`, no `**kwargs`, no defaults, no `/` or "
                                       "`*` markers", fn)
    params = tuple(a.arg for a in args.args)
    if declared_args is not None and tuple(declared_args) != params:
        return _reject("arg-mismatch", f"the function takes {list(params)} but the "
                                       f"skill declares {list(declared_args)} — the "
                                       "schema is built from the declaration", fn)
    for name in params:
        if not SNAKE_CASE.match(name):
            return _reject("arg-mismatch", f"`{name}` is not a snake_case argument "
                                           "name", fn)

    # --- every node, every name, every attribute
    bound = _bound_names(fn)
    statements = 0
    calls = 0
    for node in ast.walk(fn):
        if isinstance(node, ast.stmt) and node is not fn:
            statements += 1
        if not isinstance(node, ALLOWED_NODES) and not isinstance(node, ast.pattern):
            return _reject("node-whitelist", f"`{type(node).__name__}` is not one of "
                                             "the node types a skill is made of", node)
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                return _reject("dunder-name", f"`.{node.attr}` — nothing whose name "
                                              "starts with `__` may be named in a "
                                              "skill", node)
            if node.attr not in ALLOWED_ATTRIBUTES:
                return _reject("attribute-whitelist", f"`.{node.attr}` — the only "
                               f"attributes a skill may read are "
                               f"{sorted(ALLOWED_ATTRIBUTES)}, on the result of a "
                               "primitive; everything else is a dictionary, read it "
                               'with ["key"]', node)
        if isinstance(node, ast.Name):
            if node.id.startswith("__"):
                return _reject("dunder-name", f"`{node.id}` — nothing whose name "
                                              "starts with `__` may be named in a "
                                              "skill", node)
            if node.id in BANNED_NAMES:
                return _reject("banned-name", f"`{node.id}` is not available to a "
                               "skill — it is one of the names that would let code "
                               "reach outside the tools", node)
            if isinstance(node.ctx, ast.Load) and node.id not in bound \
                    and node.id not in FREE_NAMES:
                return _reject("unknown-name", f"`{node.id}` is not a primitive, not "
                               "one of the eighteen builtins, and never assigned in "
                               "this function", node)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in ACTION_PRIMITIVES:
            calls += 1
        if isinstance(node, ast.While) and not _while_is_bounded(node):
            return _reject("while-bound", "a `while` condition has to contain "
                           "`ticks_left()` or a counter this loop changes, so that a "
                           "reader can see what ends it", node)

    if statements > SKILL_STATEMENT_MAX:
        return _reject("statement-cap", f"{statements} statements; a skill is at most "
                                        f"{SKILL_STATEMENT_MAX}, because §4.4 promotes "
                                        "what a person has read")
    depth = _depth(fn, 0)
    if depth > SKILL_DEPTH_MAX:
        return _reject("depth-cap", f"nested {depth} deep; a skill nests at most "
                                    f"{SKILL_DEPTH_MAX}")
    if calls > SKILL_CALL_CAP:
        return _reject("static-call-cap", f"{calls} primitive calls are written here "
                       f"and the cap is {SKILL_CALL_CAP} — it would stop at the cap "
                       "anyway, so there is no reason to run it")

    return CheckOk(name=fn.name, args=params, tree=tree, statements=statements,
                   depth=depth, calls=calls)


#: Why each banned node is banned, in the sentence the authoring agent reads.
_WHY: dict[str, str] = {
    "no-import": "`import` — a skill has the primitives and the eighteen builtins, and "
                 "no module at all",
    "no-class": "`class` — a skill is one function",
    "no-lambda": "`lambda` — a skill is one function and no function it makes",
    "no-with": "`with` — there is nothing to open or to close",
    "no-try": "`try` — a skill does not catch. A primitive that failed says so in its "
              "`.kind` and the skill reads it; and the caps in §2.4 END a skill by "
              "raising through its frame, so an `except` here would be a skill "
              "catching its own tick budget",
    "no-raise": "`raise` — a skill reports by returning a dictionary, and the runtime "
                "decides the kind (§2.6)",
    "no-assert": "`assert` — the same, and an assertion that fires is indistinguishable "
                 "from a harness fault",
    "no-delete": "`del` — nothing a skill holds needs unbinding",
    "no-global": "`global` — a skill keeps nothing between calls",
    "no-nonlocal": "`nonlocal` — there is no enclosing scope",
    "no-yield": "`yield` — a skill returns once",
    "no-async": "`async` — the body is owned by one thread and a skill runs on it",
    "no-await": "`await` — the same",
    "no-walrus": "`:=` — assignment belongs on its own line where a reviewer sees it",
    "no-starred": "`*` unpacking — arguments are named, one at a time",
    "no-match": "`match` — `if`/`elif` says the same thing without patterns",
}


def _why(rule: str, node: Any) -> str:
    return _WHY.get(rule, f"`{type(node).__name__}` is not allowed in a skill")

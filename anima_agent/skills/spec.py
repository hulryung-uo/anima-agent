"""`compile_skill(source, meta) -> ToolSpec | CheckError` — §2.1's one door.

A skill IS a tool. Registered, it becomes a `ToolSpec` (`tools/spec.py`), goes out as
`mcp__uo__<name>`, passes through `ToolRunner.dispatch`, and leaves one row in
`tool_calls.jsonl`. Not a new execution path — a new tenant of the existing one — and
that decision is worth three things: the SDK's initialization assertion
(`llm/claude_sdk.py:862-882`) still holds, `classify.py`'s twelve checks still run, and
`test_replay_phase2.py` still replays.

This module is the whole of the contract the other Phase 3 tasks see (§11, contract 1):
P3-C uses `check()`, P3-D uses `compile_skill()`, P3-E uses the `ToolSpec` it returns.
Nothing outside `anima_agent/skills/` imports `runtime.py`.

**The loop guard is spliced in here, after the check and never before it.** `check.py`
looked at the source; this transform inserts one call at the top of every loop body,
to a name (`__loop__`) that `check.py` has already made unwritable inside a skill. The
text on disk is still the program — the transform is the harness's, is deterministic,
and adds nothing a skill author chose. That distinction is exactly the one §2.3 makes
about `eval`: new code at runtime that the REVIEWER did not see is the thing banned,
and a person promoting this file (§4.4) reads the same loops either way.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any

from ..tools.spec import SERIAL_SCHEMA, ToolCtx, ToolResult, ToolSpec
from ..tools.v0 import _recording
from .check import CheckError, CheckOk, check
from .runtime import GUARD_LOOP, run_skill

__all__ = ["SkillArg", "SkillMeta", "ARG_SCHEMAS", "compile_skill", "instrument"]

#: The argument types a skill may declare. Small on purpose: every one of them is a
#: thing the model already types into a tool call today, and `serial` is spelled the
#: way every other tool spells it (POC-IMPL D19) so a serial copied out of the report
#: works in a skill call exactly as it works in an `equip` call.
ARG_SCHEMAS: dict[str, dict] = {
    "serial": dict(SERIAL_SCHEMA),
    "integer": {"type": "integer"},
    "number": {"type": "number"},
    "string": {"type": "string", "maxLength": 200},
    "boolean": {"type": "boolean"},
}


@dataclass(frozen=True)
class SkillArg:
    name: str
    type: str = "integer"
    description: str = ""
    nullable: bool = False

    def schema(self) -> dict:
        base = dict(ARG_SCHEMAS.get(self.type, ARG_SCHEMAS["string"]))
        if self.description:
            base["description"] = self.description
        if self.nullable:
            return {"anyOf": [base, {"type": "null"}],
                    "description": self.description or "null means omitted"}
        return base


@dataclass(frozen=True)
class SkillMeta:
    """What a registered skill declares about itself.

    `description` is `skill.md`'s prose and becomes `ToolSpec.description` verbatim —
    §5.3's rule that there is no second copy of it anywhere.
    """

    name: str
    description: str
    args: tuple[SkillArg, ...] = ()
    version: int = 1
    source_sha: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def arg_names(self) -> tuple[str, ...]:
        return tuple(a.name for a in self.args)

    def input_schema(self) -> dict:
        properties = {a.name: a.schema() for a in self.args}
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SkillMeta":
        args = tuple(
            SkillArg(**a) if isinstance(a, dict) else SkillArg(name=str(a))
            for a in d.get("args", ()))
        return cls(name=str(d["name"]), description=str(d.get("description", "")),
                   args=args, version=int(d.get("version", 1)),
                   source_sha=str(d.get("source_sha", "")),
                   extra=dict(d.get("extra", {})))


class _LoopGuard(ast.NodeTransformer):
    """`__loop__(k)` at the top of every `for`/`while` body, one `k` per loop.

    One counter per loop rather than one for the whole skill, because §2.4's cap is on
    "어느 `for`/`while` 도" — two sequential loops of 150 are not the runaway a single
    loop of 300 is, and a shared counter could not tell them apart.
    """

    def __init__(self) -> None:
        self.count = 0

    def _guard(self, node: Any) -> Any:
        self.generic_visit(node)
        index = self.count
        self.count += 1
        call = ast.Expr(value=ast.Call(
            func=ast.Name(id=GUARD_LOOP, ctx=ast.Load()),
            args=[ast.Constant(value=index)], keywords=[]))
        node.body = [call] + list(node.body)
        return ast.fix_missing_locations(node)

    def visit_For(self, node: ast.For) -> Any:
        return self._guard(node)

    def visit_While(self, node: ast.While) -> Any:
        return self._guard(node)


def instrument(tree: ast.Module) -> ast.Module:
    """The checked tree plus the loop guards. Deterministic, and the harness's own."""
    return ast.fix_missing_locations(_LoopGuard().visit(tree))


def compile_skill(source: str, meta: Any) -> ToolSpec | CheckError:
    """A source and a declaration in, a `ToolSpec` or a named rejection out.

    Never raises on bad input: a rejection is a sentence the authoring agent reads and
    repairs from (§3.3), and an exception here would be the harness deciding that a
    model's draft is a bug in this repo.
    """
    declaration = meta if isinstance(meta, SkillMeta) else SkillMeta.from_dict(dict(meta))
    result = check(source, declaration)
    if isinstance(result, CheckError):
        return result
    assert isinstance(result, CheckOk)

    code = compile(instrument(result.tree), f"<skill:{declaration.name}>", "exec")
    params = result.args
    version = declaration.version

    def run(ctx: ToolCtx, args: dict) -> ToolResult:
        return run_skill(ctx, args, name=declaration.name, version=version,
                         code=code, params=params)

    run.__name__ = f"run_skill_{declaration.name}"
    return ToolSpec(
        name=declaration.name,
        description=declaration.description,
        input_schema=declaration.input_schema(),
        # One line in `[last actions]` for the whole skill (§2.6, §13 C12) — the same
        # wrapper every other tool wears, and the primitives inside it wear none.
        run=_recording(declaration.name, run),
    )

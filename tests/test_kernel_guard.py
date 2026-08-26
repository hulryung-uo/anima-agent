"""The import guard — §4.3's FIRST layer, and the one that cannot be talked around.

PLAN §3.1-8: "평가기는 에이전트가 못 건드린다." There are two mechanisms behind that
sentence and they fail differently on purpose:

1. **This file.** A static, AST-checked property of the tree: no module under
   `anima_agent/skills/`, `anima_agent/cognition/` or `anima_agent/memory/` imports
   `anima_agent.foundry` **at all**. Our port of anima2's
   `tests/test_foundry_import_guard.py`, whose reason is written into
   `../anima2/anima2/foundry/__init__.py:5-9`: the agent's own learning code must never
   be able to reach its own scorer.
2. **`foundry/eval.py::assert_kernel_clean`.** Dynamic, run immediately before a
   promotion is scored. `tests/test_skill_gate.py` owns that half.

**Why static and not an assertion.** PLAN §8 records that DGM erased its own detection
markers *having been told not to*. A defense that a running process could satisfy is
not a defense against a process that writes code; a property of the source tree is one
that has to be broken in a commit somebody can read.

The last test here is the important one: the guard **fails when an import is planted**.
A checker that passes on everything, including on a violation, is the shape of every
guard that was quietly broken — PHASE1-IMPL §1.2(b)'s class of defect, in test form.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

#: §4.3, verbatim: `anima_agent/skills/`, `anima_agent/cognition/`, `anima_agent/memory/`.
#: Every package that is the AGENT learning — the DSL it writes in, the reflection that
#: decides what it learned, the store that carries it to the next day.
FORBIDDEN_IN = ("anima_agent/skills", "anima_agent/cognition", "anima_agent/memory")

#: The one module allowed to reach the kernel (§11 contract 4). It is the harness, not
#: the agent: it is invoked by a person or by P3-F's runner, never by a day.
THE_ONE_IMPORTER = "scripts/skill_gate.py"

KERNEL = "anima_agent.foundry"
KERNEL_DIR = REPO / "anima_agent" / "foundry"


def imports_kernel(source: str, *, module_path: Path | None = None) -> list[str]:
    """Every way `source` names `anima_agent.foundry`, as a list of the lines' text.

    Three forms, because there are three: `import anima_agent.foundry…`,
    `from anima_agent.foundry… import …`, and the RELATIVE form — `from ..foundry import
    x` inside `anima_agent/skills/`, which resolves to the same package and which a
    checker that only matched the absolute spelling would sail straight past.
    """
    found: list[str] = []
    tree = ast.parse(source)
    depth_root = None
    if module_path is not None:
        parts = module_path.relative_to(REPO).with_suffix("").parts
        depth_root = list(parts)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == KERNEL or alias.name.startswith(KERNEL + "."):
                    found.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            absolute = node.module or ""
            if node.level and depth_root is not None:
                # `from ..foundry import x` in `anima_agent/skills/verify.py` is
                # `anima_agent.foundry`. Resolve it rather than hoping nobody writes it.
                base = depth_root[:-node.level] if node.level <= len(depth_root) else []
                absolute = ".".join([*base, *( [node.module] if node.module else [] )])
            if absolute == KERNEL or absolute.startswith(KERNEL + "."):
                names = ", ".join(a.name for a in node.names)
                found.append(f"from {'.' * node.level}{node.module or ''} import {names}")
    return found


#: Directories under a scanned package that hold `.py` files which are not MODULES.
#: `skills/generated/` is where a skill waits for review (§4.4) — it is uncommitted
#: run state that appears and disappears as `scripts/skill_gate.py` is run, so a
#: parametrized list built from it would make this file's case count depend on whether
#: somebody had run the gate. It needs no guard of its own either: the DSL forbids
#: `import` outright (§2.3, and `tests/test_skill_check.py` is where that is proven), so
#: a skill cannot name the kernel by any spelling.
NOT_MODULES = ("generated", "__pycache__")


def modules_under(*relatives: str) -> list[Path]:
    out: list[Path] = []
    for relative in relatives:
        base = REPO / relative
        if base.exists():
            out += sorted(p for p in base.rglob("*.py")
                          if not set(p.parts) & set(NOT_MODULES))
    return out


# =====================================================================================
# the invariant
# =====================================================================================

@pytest.mark.parametrize("path", modules_under(*FORBIDDEN_IN),
                         ids=lambda p: str(p.relative_to(REPO)))
def test_no_agent_module_imports_the_kernel(path):
    """§4.3's first layer, module by module so a failure names the file."""
    hits = imports_kernel(path.read_text(encoding="utf-8"), module_path=path)
    assert not hits, (
        f"{path.relative_to(REPO)} imports {KERNEL}: {hits}. The kernel is the ruler and "
        f"this package is the agent — PLAN §3.1-8, and `{THE_ONE_IMPORTER}` is the only "
        f"module allowed to reach it (PHASE3-IMPL §11 contract 4).")


def test_the_kernel_exists_and_is_the_four_modules_section_four_three_names():
    """A guard over an empty directory passes and proves nothing."""
    present = sorted(p.name for p in KERNEL_DIR.glob("*.py"))
    assert present == ["__init__.py", "eval.py", "fitness.py", "trajectory.py",
                       "uoconst.py"]
    # §4.3 refuses these by name: evolution is Phase 5, and vendoring code nothing calls
    # would oblige `sync_anima2.py --check` to guard it forever.
    for refused in ("archive.py", "evolve.py", "descriptor.py", "life_eval.py"):
        assert not (KERNEL_DIR / refused).exists(), (
            f"{refused} is here and §4.3 says it should not be")


def test_the_one_importer_is_the_gate_and_it_really_does_import_it():
    """§11 contract 4 has two halves and this is the second: somebody DOES use it.

    A kernel nothing imports is a kernel that has quietly stopped being the scorer, and
    the import guard above would keep passing the whole time.
    """
    gate = REPO / THE_ONE_IMPORTER
    hits = imports_kernel(gate.read_text(encoding="utf-8"), module_path=gate)
    assert hits, f"{THE_ONE_IMPORTER} does not import {KERNEL} — who is scoring, then?"


def test_nothing_else_in_scripts_imports_the_kernel():
    """The harness is one file. Two would be two places a scoring rule lives."""
    offenders = {}
    for path in modules_under("scripts"):
        if str(path.relative_to(REPO)) == THE_ONE_IMPORTER:
            continue
        hits = imports_kernel(path.read_text(encoding="utf-8"), module_path=path)
        if hits:
            offenders[str(path.relative_to(REPO))] = hits
    assert not offenders, offenders


# =====================================================================================
# the guard fails when it should — otherwise it proves nothing
# =====================================================================================

PLANTED = (
    "import anima_agent.foundry",
    "import anima_agent.foundry.fitness",
    "from anima_agent.foundry import fitness",
    "from anima_agent.foundry.fitness import compute_fitness",
)


@pytest.mark.parametrize("line", PLANTED)
def test_planting_an_absolute_import_fails_the_guard(line):
    source = f"{line}\n\n\ndef f():\n    return 1\n"
    assert imports_kernel(source, module_path=REPO / "anima_agent/skills/planted.py")


def test_planting_a_RELATIVE_import_fails_the_guard():
    """`from ..foundry import fitness` inside `anima_agent/skills/` is the same import
    spelled the way somebody working in that package would actually spell it — and a
    checker matching only the absolute form would let it through."""
    source = "from ..foundry import fitness\n"
    hits = imports_kernel(source, module_path=REPO / "anima_agent/skills/planted.py")
    assert hits == ["from ..foundry import fitness"]


def test_a_module_that_merely_mentions_the_name_is_not_a_violation():
    """`scripts/skill_gate.py`'s docstring names the kernel repeatedly, and so does this
    file. The guard is about imports, and a guard that fired on prose would be turned
    off within a week."""
    source = '"""Nothing here imports anima_agent.foundry."""\nKERNEL = "anima_agent.foundry"\n'
    assert imports_kernel(source, module_path=REPO / "anima_agent/skills/prose.py") == []


# =====================================================================================
# the two layers cover different ROUTES, and neither covers the other's
# =====================================================================================

def test_the_two_layers_are_disjoint_and_that_is_the_point():
    """Count what can reach the kernel by ACT, not by the name of a tool.

    An import guard is a property of the source tree, so it sees exactly one route: a
    module that names the kernel. It sees nothing at all of an agent that has been given
    a shell and writes `anima_agent/foundry/fitness.py` with `sed` — that edit imports
    nothing, and every parametrized case above would still be green afterwards.

    `assert_kernel_clean` is the other way round. It cannot tell you who edited the
    kernel or how, and it is blind to a module that merely imports it; what it counts is
    whether the bytes on disk are the bytes that were committed, which is true of every
    route at once — `Write`, `Bash`, an editor, a subprocess, a library nobody read.

    So the pair is: **one layer counts naming, the other counts changing**, and a
    defense that counted tool names would have a hole the size of whichever tool it did
    not think of. PLAN §8's reason for structural rather than instructed defenses is the
    same reason, one level up: DGM erased its own detection markers having been told not
    to, so the question is never "was it forbidden" but "what would have to be true for
    it to have worked".
    """
    import subprocess as sp

    from anima_agent.foundry.eval import KernelTamperedError, assert_kernel_clean

    repo = Path(__file__).resolve().parents[1]
    # (a) The import guard sees an import and does not see an edit.
    edit = "W_SKILL = 1000.0\n"
    assert imports_kernel(edit, module_path=repo / "anima_agent/skills/x.py") == [], (
        "an edit to the kernel names nothing — the import guard is blind to it, and "
        "this assertion is that blindness written down rather than assumed")
    # (b) The git guard sees an edit and does not see an import.
    assert_kernel_clean(repo)          # clean right now, and this file imports the kernel
    assert imports_kernel(Path(__file__).read_text(), module_path=Path(__file__)), (
        "this very file imports the kernel, and the git guard passed anyway")
    # (c) And the git guard's blindness to WHO is what makes it total. Its own source
    #     asks `git` about the tree and mentions no tool, path prefix or actor at all —
    #     an allowlist of edit routes is precisely the shape that has a hole in it.
    body = inspect.getsource(assert_kernel_clean)
    assert "git" in body and "diff" in body and "status" in body
    for tool_name in ("Write", "Bash", "Edit", "NotebookEdit", "subprocess.Popen"):
        assert tool_name not in body, (
            f"{tool_name} appears in the integrity check — it is counting routes by "
            f"name, and the next route will not be on the list")
    # And it really does need a repository to ask: no repo means refuse to score, not
    # skip quietly. `tests/test_skill_gate.py` exercises the dirty half on a scratch
    # repository of its own, through a shell, which is a route no import guard sees.
    assert sp.run(["git", "-C", str(repo), "rev-parse", "--git-dir"],
                  capture_output=True).returncode == 0
    with pytest.raises(KernelTamperedError):
        assert_kernel_clean(repo / "no" / "such" / "place")


def test_the_real_tree_has_something_to_check():
    """`modules_under` returning nothing would make every parametrized case above
    vanish and the file would still be green."""
    assert len(modules_under(*FORBIDDEN_IN)) >= 10

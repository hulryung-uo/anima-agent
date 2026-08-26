#!/usr/bin/env python3
"""Registration is a human's typing (PHASE3-IMPL §4.4, PLAN §11 item 6).

    python scripts/skill_promote.py --list
    python scripts/skill_promote.py --show gear_up
    python scripts/skill_promote.py --promote gear_up

| step | automatic | human |
|---|---|---|
| authoring and repair | ✅ | |
| stage 1 — unit | ✅ | |
| stage 2 — live gate | ✅ | |
| stage 3 — kernel | ✅ | |
| **entering the library** | | ✅ **after review** |
| retirement (§5.4) | ✅ (win-rate rule) | undoing it is a person's |

PLAN §11 item 6 wrote the proposal as "자동 등록 vs 사람 리뷰 후(**제안: Phase 3에선
리뷰 후**)". This implements the proposal literally: three passing stages put a skill in
`anima_agent/skills/generated/<name>/` and nothing else happens to it. `library.json`
gains a row when, and only when, somebody types `--promote`.

**`--show` prepares what a review actually needs**, and §4.4 names the last item as the
most important one: the primitives the skill calls and, for each, **its worst case
number of repeats**. A reviewer reading `for item in pack(): equip(...)` cannot tell
from the source whether that is seven calls or two hundred; the static analysis below
answers it, bounded by the same `SKILL_CALL_CAP` the runtime enforces, so the number on
the screen is a number the world will hold to.

**Phase 4's condition for opening automatic registration is written down now** (§4.4):
ten consecutive promoted skills passing without a human edit. It is recorded here, in
advance, so that the eventual change is an observation rather than "this got tedious".
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
for _path in (REPO_ROOT, REPO_ROOT / "scripts"):
    # The second entry is for `skill_gate.read_meta`, which this module reuses rather
    # than reimplementing: `skill.md`'s front matter parsed in two places is a front
    # matter that will be parsed two different ways. Running this file as a script puts
    # `scripts/` on the path anyway; importing it from a test does not.
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from anima_agent.skills.check import CheckError, check                  # noqa: E402
from anima_agent.skills.runtime import (                                # noqa: E402
    ACTION_PRIMITIVES, SKILL_CALL_CAP, SKILL_LOOP_CAP,
)

GENERATED = REPO_ROOT / "anima_agent" / "skills" / "generated"


def _library_default() -> Path:
    """Where the index lives — P3-E's answer if it is importable, ours if it is not."""
    try:
        from anima_agent.skills.library import LIBRARY_PATH  # type: ignore
    except ImportError:
        return REPO_ROOT / "library.json"
    return Path(LIBRARY_PATH)

#: §5.1's index, and it is the ONLY file `--promote` writes. P3-E owns
#: `anima_agent/skills/library.py` (registration, search, exposure, versioning,
#: retirement) and this script defers to its `register()`, so that "a row is added in
#: one place" stays true — the same rule `kb/tools.py:17-19` states about rankings,
#: applied to the library index.
#:
#: The path is READ from that module rather than declared here for the same reason, and
#: stays a module-level name so a test can point it somewhere else. `_library_module()`
#: still tolerates the module's absence: the fallback below is what ran before P3-E
#: landed and it is cheaper to keep than to argue about.
LIBRARY_JSON = _library_default()


# =====================================================================================
# what a reviewer is shown
# =====================================================================================

def worst_case_calls(source: str) -> dict[str, int]:
    """Per primitive, the most times one call of this skill could reach for the body.

    Static, and bounded by the runtime's own `SKILL_CALL_CAP` rather than by the loop
    caps multiplied out — because that IS the true worst case: the twenty-fourth
    primitive ends the skill with `timeout` whatever the loops say (§2.4). A `while`
    with a literal counter bound (`while n < 8`) is read at that bound; every other loop
    is `SKILL_LOOP_CAP`. The number is what the world will hold the skill to, which is
    what makes it worth putting in front of a person.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    out: dict[str, int] = {}

    def bound_of(node: ast.AST) -> int:
        """A `while n < K` reads as K; anything else is the loop cap."""
        if isinstance(node, ast.While) and isinstance(node.test, (ast.Compare, ast.BoolOp)):
            tests = node.test.values if isinstance(node.test, ast.BoolOp) else [node.test]
            for test in tests:
                if (isinstance(test, ast.Compare) and len(test.comparators) == 1
                        and isinstance(test.comparators[0], ast.Constant)
                        and isinstance(test.comparators[0].value, int)):
                    return max(1, int(test.comparators[0].value))
        return SKILL_LOOP_CAP

    def walk(node: ast.AST, multiplier: int) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.For, ast.While)):
                inner = multiplier * bound_of(child)
                for sub in child.body + child.orelse:
                    walk(sub, inner)
                continue
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                name = child.func.id
                if name in ACTION_PRIMITIVES:
                    out[name] = min(SKILL_CALL_CAP, out.get(name, 0) + multiplier)
            walk(child, multiplier)

    walk(tree, 1)
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))


def waiting() -> list[dict]:
    """Every candidate in `generated/`, newest gate first, with what it is waiting on."""
    if not GENERATED.exists():
        return []
    rows = []
    for directory in sorted(GENERATED.iterdir()):
        if not directory.is_dir():
            continue
        gate_path = directory / "gate.json"
        if not gate_path.exists():
            continue
        try:
            report = json.loads(gate_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        rows.append({
            "name": report.get("skill", directory.name),
            "dir": directory,
            "report": report,
            "passed": bool(report.get("passed")),
            "stage1": (report.get("stage1") or {}).get("tally", "0/0"),
            "stage2": _state(report.get("stage2")),
            "stage3": _state(report.get("stage3")),
            "registered": is_registered(report.get("skill", directory.name)),
        })
    return sorted(rows, key=lambda r: r["report"].get("run_dir", ""), reverse=True)


def _state(stage: Any) -> str:
    if not isinstance(stage, dict):
        return "—"
    if stage.get("skipped"):
        return f"skipped ({stage['skipped']})"
    return "passed" if stage.get("passed") else "failed"


# =====================================================================================
# the library index
# =====================================================================================

def _library_module() -> Any:
    """P3-E's `skills/library.py` if it has landed, otherwise `None`.

    Deferring rather than duplicating: two places that write `library.json` would
    disagree about it eventually, and this script's whole claim is that there is exactly
    one path in.
    """
    try:
        from anima_agent.skills import library  # type: ignore
    except ImportError:
        return None
    return library


def library_path() -> Path:
    return Path(LIBRARY_JSON)


def read_library() -> dict:
    path = library_path()
    if not path.exists():
        return {"schema": "library/1", "skills": []}
    return json.loads(path.read_text(encoding="utf-8"))


def is_registered(name: str) -> bool:
    return any(row.get("name") == name and not row.get("retired")
              for row in read_library().get("skills", ()))


def promote(name: str, *, today: str | None = None) -> dict:
    """Add the row. The only path there is, and it refuses three things.

    It refuses a skill whose gate did not pass all three stages, a skill already in the
    index, and a source the AST check would not take today — the last because §2.3's
    argument is that the text on disk IS the program, and a file edited between the gate
    and the promotion is a different program from the one that was measured.
    """
    row = next((r for r in waiting() if r["name"] == name), None)
    if row is None:
        raise SystemExit(f"nothing named {name!r} is waiting in {GENERATED}")
    if not row["passed"]:
        raise SystemExit(
            f"{name} did not pass all three stages "
            f"(1: {row['stage1']}, 2: {row['stage2']}, 3: {row['stage3']}) — "
            f"`--promote` is the last step of the ladder, not a way around it")
    if row["registered"]:
        raise SystemExit(f"{name} is already in {library_path()}")
    source = (row["dir"] / "skill.py").read_text(encoding="utf-8")
    verdict = check(source, _meta_of(row))
    if isinstance(verdict, CheckError):
        raise SystemExit(
            f"{name}'s source no longer passes the AST check: {verdict.sentence}\n"
            f"The gate measured a different program from the one on disk.")

    module = _library_module()
    report = row["report"]
    # §5.3's second exposure rule ("오늘의 시나리오와 `task.json` 의 시나리오가 같은 것")
    # reads this, and `task.json` is where `skills/tasks.py` already wrote it — so it is
    # carried into the row rather than guessed at exposure time.
    task_json = row["dir"] / "task.json"
    scenario = "warrior_day"
    if task_json.exists():
        try:
            scenario = str(json.loads(task_json.read_text(encoding="utf-8"))
                           .get("scenario") or scenario)
        except json.JSONDecodeError:
            pass
    entry = {
        "name": name,
        "version": int(report.get("version", 1)),
        "scenario": scenario,
        "task": report.get("task"),
        "dir": _relative(row["dir"]),
        "gate": report.get("run_dir"),
        "fitness": {"skill": (report.get("stage3") or {}).get("skill_fitness"),
                    "noop": (report.get("stage3") or {}).get("noop_fitness")},
        "primitives": sorted(worst_case_calls(source)),
        "calls_max": sum(worst_case_calls(source).values()),
        "promoted": today or date.today().isoformat(),
        "retired": None,
        # §5.4's retirement rule counts these; a row that starts them at null rather
        # than 0 would make "never called" and "called and never done" the same state.
        "calls_total": 0,
        "done_total": 0,
    }
    register = getattr(module, "register", None)
    if callable(register):
        return register(entry, path=library_path())
    index = read_library()
    index.setdefault("skills", []).append(entry)
    library_path().write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    return entry


def _relative(path: Path) -> str:
    """Repo-relative when it can be, absolute when it cannot.

    A row's `dir` is read back by `skills/library.py` and resolved against the repo
    root, so relative is the form that survives the checkout moving. A directory
    outside the repo — a test's `tmp_path` — keeps its absolute path rather than
    raising: the index has to be writable from a test, or the only way to exercise
    `--promote` is against the real one.
    """
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _split_md(text: str) -> tuple[str, str]:
    """`skill.md` in its two halves. The front matter is provenance and the body is the
    tool description — a reviewer needs both, and needs to know which is which."""
    if not text.startswith("---"):
        return "", text.strip()
    _, _, rest = text.partition("---\n")
    block, _, body = rest.partition("---\n")
    return block.strip(), body.strip()


def _meta_of(row: dict) -> Any:
    from skill_gate import read_meta
    return read_meta(row["name"], row["dir"])


# =====================================================================================
# rendering
# =====================================================================================

def render_list(rows: list[dict]) -> str:
    if not rows:
        return (f"nothing is waiting in {GENERATED.relative_to(REPO_ROOT)} — run "
                f"`python scripts/skill_gate.py <name>` first")
    out = [f"{'skill':<16} {'stage1':<8} {'stage2':<10} {'stage3':<10} {'in library':<10}"]
    for row in rows:
        out.append(f"{row['name']:<16} {row['stage1']:<8} {row['stage2']:<10} "
                   f"{row['stage3']:<10} {'yes' if row['registered'] else 'no':<10}")
    out.append("")
    out.append("`--show <name>` for the review screen, `--promote <name>` to register.")
    return "\n".join(out)


def render_show(row: dict) -> str:
    """§4.4's review screen, one screenful, in the order a reviewer needs it."""
    report = row["report"]
    source = (row["dir"] / "skill.py").read_text(encoding="utf-8")
    md = (row["dir"] / "skill.md")
    worst = worst_case_calls(source)
    verdict = check(source, _meta_of(row))
    stage3 = report.get("stage3") or {}
    stage2 = report.get("stage2") or {}

    out = [f"=== {row['name']} v{report.get('version', 1)} "
           f"({row['dir'].relative_to(REPO_ROOT)}) ===", ""]
    out.append("--- who wrote it, and where it was measured (skill.md front matter) ---")
    front, prose = _split_md(md.read_text(encoding="utf-8") if md.exists() else "")
    out.append(front or "(no skill.md)")
    out += ["", "--- what it does (this prose IS the tool description, §5.1) ---",
            prose or "(none)"]
    out += ["", "--- the source, which is the program (§2.3) ---", source.strip(), ""]

    out.append("--- the AST check, today ---")
    out.append("passes" if not isinstance(verdict, CheckError)
               else f"REFUSED: {verdict.sentence}")
    out.append("")

    out.append("--- what it asks of the body, worst case ---")
    if not worst:
        out.append("nothing — this skill calls no primitive at all (§4.1's `stalled`)")
    for primitive, count in worst.items():
        edge = " (the cap)" if count >= SKILL_CALL_CAP else ""
        out.append(f"  {primitive:<16} up to {count}{edge}")
    out.append(f"  {'total':<16} up to {min(SKILL_CALL_CAP, sum(worst.values()))} "
               f"of {SKILL_CALL_CAP} allowed")
    out.append("")

    out.append("--- the three stages ---")
    out.append(f"  1 unit    {row['stage1']}")
    for run in (report.get("stage1") or {}).get("runs", []):
        out.append(f"      {run.get('verdict'):<8} {run.get('reason', '')}")
    out.append(f"  2 live    {row['stage2']}   {stage2.get('reason', '')}")
    out.append(f"  3 kernel  {row['stage3']}   {stage3.get('reason', '')}")
    out.append("")

    out.append("--- the gate's raw [Get readbacks (§4.2 step 6, a FRESH connection) ---")
    post = stage2.get("post_run_get")
    out.append(json.dumps(post, indent=2) if post else "  (none — the gate did not run live)")
    out.append("")
    out.append(f"kernel: {report.get('kernel', {}).get('path')} "
               f"{'clean' if report.get('kernel', {}).get('clean') else 'TAMPERED'}")
    out.append(f"promote: python scripts/skill_promote.py --promote {row['name']}"
               if row["passed"] and not row["registered"]
               else "promote: not eligible — see the stages above")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="what is waiting for review")
    group.add_argument("--show", metavar="NAME", help="the review screen")
    group.add_argument("--promote", metavar="NAME",
                       help="add the row to library.json — the only path there is")
    args = parser.parse_args(argv)

    if args.list:
        print(render_list(waiting()))
        return 0
    if args.show:
        row = next((r for r in waiting() if r["name"] == args.show), None)
        if row is None:
            print(f"nothing named {args.show!r} is waiting in {GENERATED}",
                  file=sys.stderr)
            return 1
        print(render_show(row))
        return 0
    entry = promote(args.promote)
    print(f"registered {entry['name']} v{entry['version']} in "
          f"{library_path().relative_to(REPO_ROOT)} on {entry['promoted']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

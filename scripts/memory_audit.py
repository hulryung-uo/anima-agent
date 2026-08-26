#!/usr/bin/env python3
"""Who wrote what is under `memory/<persona>/` — PHASE2-IMPL §2.5 (1) and §12 R1.

Two questions, one script, and they are not the same question.

**Did reflection reach `lessons/`?** §2.5's first layer is that every lesson file
carries `author:`, and this is the thing that reads it: a count by author, and — given
the run directories that wrote them — a comparison between what `reflection.jsonl` says
it wrote and what is actually on disk. anima2 had to answer this by diffing prose
against a heuristic's template months after the fact
(`../anima2/docs/AUDIT-2026-07-29.md:119-121`). Here it is `--json` and a field name.

**Is memory turning into rules?** §12 R1 is Phase 2's largest risk: the model writes
its own procedure down ("do not go to the bank below 60 hp") and reads it back the next
day, at which point we have had the model rewrite `decide_mode` with a different file
extension. The registered response is measurement, not prevention — so this script
prints every lesson in full, with its evidence, for a person to read. There is no check
here that decides it, and there should not be: a rule that detects rules is one more
rule.

    python scripts/memory_audit.py memory/anima@127.0.0.1:2594
    python scripts/memory_audit.py memory/* --json
    python scripts/memory_audit.py memory/anima@127.0.0.1:2594 --runs runs/warrior_day-*
    python scripts/memory_audit.py memory/anima@127.0.0.1:2594 --strict   # 1 on fallback
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from anima_agent.memory import frontmatter as fm_mod  # noqa: E402
from anima_agent.memory import limits  # noqa: E402

#: The order authors are printed in: the one we want, the one we can live with, the one
#: that means the day needs re-running, and the harness's own.
AUTHOR_ORDER = ("model", "reflect", "reflect-fallback", "harness")


@dataclass
class Lesson:
    path: str
    author: str
    run: str
    tick: int
    session: str
    evidence: str
    body: str
    bytes: int

    def to_dict(self) -> dict:
        return {"path": self.path, "author": self.author, "run": self.run,
                "tick": self.tick, "session": self.session, "evidence": self.evidence,
                "body": self.body, "bytes": self.bytes}


@dataclass
class Audit:
    persona: str
    root: str
    lessons: list[Lesson] = field(default_factory=list)
    unparseable: list[str] = field(default_factory=list)
    facts: dict[str, int] = field(default_factory=dict)
    journal_days: int = 0
    attic: int = 0
    total_bytes: int = 0
    goal: str = ""
    identity: str = ""
    #: From `reflection.jsonl`, when run directories were given.
    reflections: dict = field(default_factory=dict)

    @property
    def authors(self) -> dict[str, int]:
        counts = {name: 0 for name in AUTHOR_ORDER}
        for lesson in self.lessons:
            counts[lesson.author] = counts.get(lesson.author, 0) + 1
        return counts

    def to_dict(self) -> dict:
        return {
            "persona": self.persona,
            "root": self.root,
            "authors": self.authors,
            "lessons": [lesson.to_dict() for lesson in self.lessons],
            "unparseable": self.unparseable,
            "facts": self.facts,
            "journal_days": self.journal_days,
            "attic": self.attic,
            "total_bytes": self.total_bytes,
            "total_max": limits.TOTAL_MAX,
            "lesson_files_max": limits.LESSON_FILES_MAX,
            "goal": self.goal,
            "identity": self.identity,
            "reflections": self.reflections,
        }

    def summary(self) -> str:
        counts = self.authors
        head = (f"{self.persona}: {len(self.lessons)} lesson(s) of "
                f"{limits.LESSON_FILES_MAX}, {limits.human(self.total_bytes)} of "
                f"{limits.human(limits.TOTAL_MAX)}")
        by_author = "  authors: " + ", ".join(
            f"{name} {counts.get(name, 0)}" for name in AUTHOR_ORDER)
        if counts.get("reflect-fallback"):
            by_author += ("   <- §8.5 (m): a template wrote these, not the model")
        lines = [head, by_author]
        if self.unparseable:
            lines.append(f"  unparseable: {', '.join(self.unparseable)}")
        lines.append(f"  places {self.facts.get('places.md', 0)} line(s), "
                     f"people {self.facts.get('people.md', 0)} line(s), "
                     f"journal {self.journal_days} day(s), .attic {self.attic} file(s)")
        if self.goal:
            lines.append(f"  goal: {self.goal}")
        if self.reflections:
            r = self.reflections
            lines.append(f"  reflection.jsonl: {r['rounds']} round(s), "
                         f"{r['fallbacks']} fallback, {r['errors']} error(s), "
                         f"{r['written']} written, "
                         f"{r['dropped_no_evidence']} dropped for no evidence")
            if r["unreached"]:
                lines.append("  wrote but not on disk: " + ", ".join(r["unreached"]))
        # §12 R1: the lessons themselves, in full, for a person. Whether these have
        # become procedures is a judgement and it is deliberately left to the reader.
        for lesson in self.lessons:
            lines.append(f"\n  {lesson.path}  [{lesson.author}] "
                         f"{lesson.run or '(no run)'}@t{lesson.tick}")
            lines.append(f"    {lesson.body}")
            lines.append(f"    evidence: {lesson.evidence or '(none)'}")
        return "\n".join(lines)


def _read_lessons(root: Path) -> tuple[list[Lesson], list[str]]:
    out: list[Lesson] = []
    bad: list[str] = []
    directory = root / "lessons"
    if not directory.is_dir():
        return out, bad
    for path in sorted(directory.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        try:
            fm, body = fm_mod.parse(raw)
        except fm_mod.FrontmatterError:
            # Not skipped and not raised at: a lesson nobody can attribute is exactly
            # the state §1.3 exists to prevent, so it gets named.
            bad.append(f"lessons/{path.name}")
            continue
        out.append(Lesson(path=f"lessons/{path.name}", author=fm.author, run=fm.run,
                          tick=fm.tick, session=fm.session, evidence=fm.evidence,
                          body=body, bytes=len(raw.encode("utf-8"))))
    return out, bad


def _fact_lines(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.strip().startswith("#"))


def _current_goal(root: Path) -> str:
    path = root / "goals.md"
    if not path.exists():
        return ""
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.strip() == "## current":
            for follow in lines[i + 1:]:
                if follow.strip().startswith("## "):
                    break
                if follow.strip():
                    return follow.strip()
    return ""


def _reflections(run_dirs: list[Path], lessons: list[Lesson], root: Path) -> dict:
    """Fold every `reflection.jsonl` given, and check that its writes are on disk.

    The check is §2.5's actual question: `written` in the row says the store accepted
    a path, and the directory says whether it is still there. A gap between the two is
    either §2.6's tidying (the file is in `.attic/`, which is fine and says so) or
    something losing lessons (which is not).
    """
    rounds = fallbacks = errors = written = dropped = duplicates = 0
    paths: list[str] = []
    for run_dir in run_dirs:
        path = run_dir / "reflection.jsonl"
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            rounds += 1
            fallbacks += 1 if row.get("fallback") else 0
            errors += 1 if row.get("error") else 0
            dropped += int(row.get("dropped_no_evidence") or 0)
            duplicates += int(row.get("rejected_duplicate") or 0)
            for entry in row.get("written") or ():
                written += 1
                if entry.get("path"):
                    paths.append(str(entry["path"]))
    have = {lesson.path for lesson in lessons}
    attic = {p.name for p in (root / ".attic").glob("*.md")} if (
        root / ".attic").is_dir() else set()
    unreached = [p for p in paths
                 if p.startswith("lessons/") and p not in have
                 and Path(p).name not in attic]
    return {"rounds": rounds, "fallbacks": fallbacks, "errors": errors,
            "written": written, "dropped_no_evidence": dropped,
            "rejected_duplicate": duplicates, "unreached": sorted(set(unreached))}


def audit(root: str | Path, run_dirs: list[Path] | None = None) -> Audit:
    root = Path(root)
    lessons, bad = _read_lessons(root)
    identity_path = root / "identity.md"
    counted = [root / n for n in ("identity.md", "goals.md", "places.md", "people.md")]
    counted += sorted((root / "lessons").glob("*.md"))
    counted += sorted((root / "journal").glob("*.md"))
    result = Audit(
        persona=root.name,
        root=str(root),
        lessons=lessons,
        unparseable=bad,
        facts={"places.md": _fact_lines(root / "places.md"),
               "people.md": _fact_lines(root / "people.md")},
        journal_days=len(list((root / "journal").glob("*.md")))
        if (root / "journal").is_dir() else 0,
        attic=len(list((root / ".attic").glob("*.md")))
        if (root / ".attic").is_dir() else 0,
        total_bytes=sum(p.stat().st_size for p in counted if p.exists()),
        goal=_current_goal(root),
        identity=identity_path.read_text(encoding="utf-8").strip()
        if identity_path.exists() else "",
    )
    if run_dirs:
        result.reflections = _reflections(run_dirs, lessons, root)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("personas", nargs="+", type=Path,
                        help="one or more memory/<persona>/ directories")
    parser.add_argument("--runs", nargs="*", type=Path, default=[],
                        help="run directories whose reflection.jsonl to fold in")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 if any lesson was written by the fallback (§8.5 m)")
    args = parser.parse_args(argv)

    results = []
    for root in args.personas:
        if not root.is_dir():
            print(f"error: {root} is not a memory directory", file=sys.stderr)
            return 2
        results.append(audit(root, [d for d in args.runs if d.is_dir()]))

    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2, ensure_ascii=False))
    else:
        for result in results:
            print(result.summary())

    if args.strict and any(r.authors.get("reflect-fallback") for r in results):
        print("\n§8.5 (m): a heuristic fallback authored at least one lesson — "
              "the memory layer is the defect, and the day is a re-run.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

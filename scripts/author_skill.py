#!/usr/bin/env python3
"""Author one skill: one task, one worktree, up to four iterations (§3).

    python scripts/author_skill.py --task gear_up \
        --one-line "put on everything wearable in the pack that is not already worn" \
        --evidence runs/warrior_day-20260827-023724

    python scripts/author_skill.py --task hunt_one --args serial \
        --evidence runs/warrior_day-20260827-023724 --dry-run
    python scripts/author_skill.py --history hunt_one

This is the night-time half of Phase 3 and it is deliberately NOT wired into the day.
§12 R5's reason: a day's cost ladder is turns against a cached prefix, and an authoring
session is `Read`/`Write`/`Bash` with no prefix and a long output. Putting them in one
budget would make `COST_CAP_USD` mean two things.

What it prints is what §9.2 wrote. Nothing here recomputes a verdict for the screen —
the verdict is a row in `authoring.jsonl` and this reads it back, the same discipline
`scripts/run_b6.py` follows for a pair.

**Nothing this script does registers a skill.** §4.4 keeps promotion in a person's
hands for the whole of Phase 3, so a candidate lands in the run directory and waits for
`scripts/skill_promote.py` (P3-D). A `--dry-run` goes one step further and never opens
a session at all: it renders the prompt and stops, which is how you read what the
authoring agent is about to be told without paying for it.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.skills.author import (  # noqa: E402
    ATTEMPT_BUDGET_USD,
    MAX_ITER,
    AuthoringLog,
    ClaudeAuthoringProducer,
    DayEvidence,
    TaskBrief,
    Worktree,
    attempt,
    brief_json,
    build_prompt,
    resolve_unit_verifier,
    should_retire,
    verdicts,
)


def _brief(args) -> TaskBrief:
    """The brief, with P3-D's `Task` attached whenever the name names one.

    **This is the seam P3-C and P3-D each left to the other, and the first live
    authoring session found it.** That session wrote a valid `gear_up` — the AST checker
    passed it, the path gate correctly denied a `Bash` write outside the worktree — and
    then stage 1 reported `no Task was attached to this brief, so stage 1 has no world
    to run and no predicate to ask`. A candidate that cannot reach stage 1 comes back
    `verified=False`, and §4.4 makes an unverified candidate unpromotable, so the whole
    night would have produced nothing promotable for a reason that is about neither the
    model nor the DSL.

    `TaskBrief.from_task` was written for exactly this and nothing called it. So: when
    `--task` names one of `skills/tasks.py`'s registered tasks the brief is built from
    it and carries `origin`, and the flags then override only what was actually passed —
    a one-off task with a name of its own still behaves as it did.
    """
    registered = None
    try:
        from anima_agent.skills import tasks as tasks_mod
        registered = tasks_mod.by_name(args.task)
    except Exception:  # noqa: BLE001 - an unregistered name is the ordinary case
        registered = None

    explicit_args = tuple(a.strip() for a in (args.args or "").split(",") if a.strip())
    if registered is None:
        return TaskBrief(
            name=args.task,
            one_line=args.one_line or f"write the skill `{args.task}`",
            args=explicit_args,
            kind=args.kind,
            evidence_run=args.evidence,
            notes=args.notes,
        )
    brief = TaskBrief.from_task(registered)
    return dataclasses.replace(
        brief,
        one_line=args.one_line or brief.one_line,
        args=explicit_args or brief.args,
        kind=args.kind or brief.kind,
        evidence_run=args.evidence or brief.evidence_run,
        notes=args.notes or brief.notes,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", help="the skill's name; it is also the function's name")
    ap.add_argument("--one-line", default="", help="the task line, verbatim into the prompt")
    ap.add_argument("--args", default="", help="comma-separated argument names")
    ap.add_argument("--kind", default="compress",
                    choices=("compress", "repair", "unfinished"),
                    help="which §6 branch drew this task")
    ap.add_argument("--notes", default="")
    ap.add_argument("--evidence", default=None,
                    help="a run directory; only tool_calls/deeds/reflex are read")
    ap.add_argument("--deeds", default=None,
                    help="where deeds.jsonl lives when it is not in the run directory "
                         "(§1.3 puts it under memory/<persona>/)")
    ap.add_argument("--max-iter", type=int, default=MAX_ITER)
    ap.add_argument("--budget-usd", type=float, default=ATTEMPT_BUDGET_USD)
    ap.add_argument("--runs-root", default="runs/authoring")
    ap.add_argument("--worktree-root", default=None)
    ap.add_argument("--keep-worktree", action="store_true",
                    help="leave the worktree on disk; for looking at a failure by hand")
    ap.add_argument("--dry-run", action="store_true",
                    help="render the prompt and stop — no session, no cost")
    ap.add_argument("--history", metavar="TASK",
                    help="print this task's past verdicts and whether it is retired")
    args = ap.parse_args(argv)

    if args.history:
        return _history(args.history, args.runs_root)
    if not args.task:
        ap.error("--task is required (or --history)")

    task = _brief(args)
    evidence = DayEvidence.load(args.evidence, deeds_dir=args.deeds)
    if args.evidence and evidence.empty:
        print(f"note: {args.evidence} has none of tool_calls.jsonl / deeds.jsonl / "
              f"reflex.jsonl — the session will write from the catalogue alone",
              file=sys.stderr)

    if args.dry_run:
        print(build_prompt(task, evidence))
        return 0

    if should_retire(task.name, args.runs_root):
        print(f"{task.name} is retired: it failed on the last "
              f"{len({r['ts'][:10] for r in verdicts(task.name, args.runs_root)})} "
              f"day(s) it was tried. §3.4 says the curriculum stops drawing it, and "
              f"RUNS.md gets the row.", file=sys.stderr)
        return 2

    log = AuthoringLog(task.name, root=args.runs_root)
    log.json("task.json", brief_json(task))
    if resolve_unit_verifier() is None:
        print("note: stage 1 (`skills/verify.py`, P3-D) is not present — a candidate "
              "will come back `verified=False` and is NOT promotable", file=sys.stderr)

    tree = Worktree.create(task.name, root=args.worktree_root)
    print(f"worktree {tree.path}\nrun dir  {log.dir}", flush=True)
    outcome = attempt(task, evidence, ClaudeAuthoringProducer(), log=log,
                      worktree=tree, budget_usd=args.budget_usd,
                      max_iter=args.max_iter)
    if not args.keep_worktree:
        tree.remove()
    else:
        print(f"worktree kept at {tree.path}", flush=True)

    rows = [r for r in _rows(log.path) if r.get("iteration")]
    print("\n=== iterations ===")
    for row in rows:
        if row.get("verdict"):
            continue
        checked = row.get("check") or {}
        unit = row.get("unit") or {}
        print(f"  {row['iteration']}. check "
              f"{'ok' if checked.get('ok') else checked.get('rule')}"
              f"  unit {unit.get('passed') if unit.get('available') else 'n/a'}"
              f"  ${row.get('cost_usd', 0):.4f}  {row.get('wall_s', 0):.1f}s")
        if not checked.get("ok"):
            print(f"       {str(checked.get('sentence', ''))[:160]}")

    print("\n=== verdict ===")
    if outcome.ok:
        print(f"  candidate after {outcome.iterations} iteration(s), "
              f"${outcome.cost_usd:.4f}, verified={outcome.verified}")
        print(f"  source: {log.dir / f'attempt-{outcome.iterations}.py'}")
    else:
        print(f"  failed({outcome.reason}) after {outcome.iterations} iteration(s), "
              f"${outcome.cost_usd:.4f}"
              + (f", rule `{outcome.rule}`" if outcome.rule else ""))
        if outcome.reason == "dsl":
            print("  this is a finding about the DSL, not about the model (§12 R10). "
                  "Write the rule name in RUNS.md and do NOT widen the DSL now.")
    return 0 if outcome.ok else 1


def _history(task: str, root: str) -> int:
    rows = verdicts(task, root)
    if not rows:
        print(f"{task}: no attempt on record under {root}/")
        return 0
    for row in rows:
        print(f"  {row.get('ts')}  {row.get('verdict'):9s} "
              f"{row.get('reason', ''):11s} {row.get('rule', '')}  "
              f"${row.get('cost_usd', 0):.4f}  {row.get('dir')}")
    print(f"\n  retired: {should_retire(task, root)}")
    return 0


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


if __name__ == "__main__":
    raise SystemExit(main())

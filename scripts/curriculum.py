#!/usr/bin/env python3
"""What to try to author tonight — read off the days that already happened (§6).

    python scripts/curriculum.py runs/warrior_day-*/
    python scripts/curriculum.py --list runs/warrior_day-*/
    python scripts/curriculum.py --reject compress-equip-x7 --reason "..."

**The curriculum picks SKILLS, not goals.** The day's goal is the scenario's
(`Scenario.goal`, `scenarios/base.py:118-147`) and a person sets it with the fixture.
This proposes what would be worth compressing, repairing or finishing — and §6 draws
that line hard, because a curriculum that chose goals would be choosing the benchmark.

Three branches, and each reads a different file for a different reason (§6's table):

| branch | reads | proposes |
|---|---|---|
| **(a) compress** | the `tool_calls.jsonl` of days that PASSED | a block that recurs and always succeeds |
| **(b) repair** | every day's bad outcomes plus `classify.py`'s checks | a failure shape seen on >= 3 days |
| **(c) unfinished** | `set_goal`'s `kind` (§1.1) against that day's `goal_done` | a kind of goal that keeps not finishing |

`saving` is expected turns saved (§6: block length − 1 × frequency for (a), the failure
count for (b) and (c)), `cost` is the flat $2 an authoring attempt is budgeted at
(§12 R5), and the top three go to the authoring loop — `MAX_ITER=4 × $2 × 3 = $6` a
night, which is two live days.

**Two departures from §6, both measured, both here rather than in a commit message.**

1. **"blocks that ended in `done` every time" reads `done` as the harness's success
   set, not the literal string.** Over the fourteen days in `runs/`, `attack` returns
   `killed` 187 times and `done` zero times. The literal reading would make branch (a)
   structurally unable to propose the `attack loot` block — the one §7.2 puts −13 turns
   on and R11 calls half of B7's whole prediction. So an occurrence is clean when every
   call in it succeeded (`distill.OK_KINDS`), and `PURITY_MIN` keeps a block that mostly
   fails out of the list rather than letting one lucky run in.

2. **Candidates are maximal repeated CYCLES first and n-grams second, not n-grams
   alone.** §6 writes "n-gram (n=2..6)", and n-grams alone cannot name `equip×7` at all
   — seven is past the window — while an overlapping n-gram count reports the same six
   equips as five different candidates. A cycle `(unit)×k` is counted once at its
   maximal extent, which is why the winner comes out as one row saying `equip×7` and
   with the frequency §0.2 measured: **fourteen days, exactly seven each**. n-grams are
   still generated for everything a cycle does not cover, which is where
   `pick_up drop_into` comes from.

**`--fold` is the other half of the night** (§5.4). The retirement rule counts a
skill's calls and its `done` rate off `tool_calls.jsonl`, and something has to carry
those counts from a finished day into `library.json`. A DAY does not do it — a run that
wrote to a committed index while it played would make every run dirty, and
`meta.json.skills.at_end` is where the day's own reading goes. So it happens here, with
the same run directories the three branches already read, and `--fold` also sweeps:
every skill §5.4's `retire_when` names gets its date and drops out of exposure, files
untouched.

**A person is in the loop, and `--reject` is where.** A rejection is permanent, carries
a reason, and lives in `curriculum_rejects.json` beside `library.json` — the same place
and the same argument as §4.4's human promotion.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
for _path in (REPO_ROOT, REPO_ROOT / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import classify as classify_mod                                    # noqa: E402
import distill as distill_mod                                      # noqa: E402
from anima_agent.cognition.reflect import BAD_OUTCOMES             # noqa: E402
from anima_agent.memory.store import GOAL_KIND_DEFAULT, derived_kinds  # noqa: E402

#: §6: "cost = 예상 저작 비용(고정 $2)", the same number §12 R5 budgets an attempt at.
COST_USD = 2.0

#: §6: three a night.
TOP_N = 3

#: Where a rejection lives. Beside `library.json` for the same reason it is beside it in
#: §5.1 and §6: the index of what got in and the list of what may never get in are two
#: halves of one human decision.
REJECTS_PATH = REPO_ROOT / "curriculum_rejects.json"

#: An occurrence is clean when every call in it succeeded. Read off `distill.py` rather
#: than retyped: `ok` is already defined once, and §9.2's definition is the one a pair
#: row will be labelled with, so a curriculum that used a second set would propose
#: skills for blocks the training data calls failures.
SUCCESS_KINDS = distill_mod.OK_KINDS

#: The longest unit a cycle may repeat, and the n-gram window §6 names.
CYCLE_UNIT_MAX = 3
NGRAM_MIN = 2
NGRAM_MAX = 6

#: A block has to recur before it is a block. Two occurrences is the floor for (a).
MIN_OCCURRENCES = 2

#: What fraction of a block's occurrences must be clean. Not 1.0: over fourteen days
#: `pick_up drop_into` runs 63 times and exactly one of them was interrupted by a
#: reflex mid-pair (`warrior_day-20260826-000539`, call 34). A rule that threw the
#: block away for that would be scoring the body's interruptions against the model.
PURITY_MIN = 0.8

#: §6's (b): a failure shape has to show up on this many DAYS, not this many times. One
#: day that failed eleven times is one day.
REPAIR_MIN_DAYS = 3

#: §6's (c): the same, for a kind of goal that keeps not finishing.
UNFINISHED_MIN_DAYS = 2


# =====================================================================================
# reading a run directory
# =====================================================================================

@dataclass
class Day:
    """One run directory, reduced to what the three branches read."""

    name: str
    path: Path
    meta: dict
    rows: list[dict]

    @property
    def scenario(self) -> str:
        """Which fixture this day was. A candidate carries it because §5.3's second
        exposure rule matches a skill's scenario against the day's — so a proposal born
        out of `bank_trip` days has to say so, or the skill it becomes is exposed on the
        wrong days."""
        return str(self.meta.get("scenario") or "warrior_day")

    @property
    def passed(self) -> bool:
        """§6's "성공한 하루" — the day's own verdict, not a re-derivation.

        `b1_passed` is written by the harness at the end of a day (`controller/day.py`),
        and over `runs/` it selects exactly the fourteen days §0.2 counted: every
        `fixture_failed`/`restart_failed` segment falls out on its own.
        """
        return bool((self.meta.get("verdict") or {}).get("b1_passed"))

    @property
    def calls(self) -> list[tuple[str, str]]:
        return [(str(r.get("tool_name") or ""), str(r.get("outcome_kind") or ""))
                for r in self.rows]


def read_day(run_dir: Path) -> Day | None:
    run_dir = Path(run_dir)
    meta_path = run_dir / "meta.json"
    calls_path = run_dir / "tool_calls.jsonl"
    if not meta_path.exists() or not calls_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return Day(name=run_dir.name, path=run_dir, meta=meta,
               rows=distill_mod.read_jsonl(calls_path))


def read_days(paths: Iterable[str | Path]) -> list[Day]:
    out = []
    for path in paths:
        day = read_day(Path(path))
        if day is not None:
            out.append(day)
    return out


# =====================================================================================
# a candidate
# =====================================================================================

@dataclass
class Candidate:
    """One proposal, with everything a person needs to reject it on sight."""

    name: str
    branch: str
    label: str
    saving: int
    detail: str
    days: int = 0
    occurrences: int = 0
    block: tuple[str, ...] = ()
    scenario: str = "warrior_day"
    evidence: list = field(default_factory=list)

    @property
    def score(self) -> float:
        """§6: saving over the flat authoring cost. The divisor is the same for every
        candidate today, so it changes no ranking — it is here because the moment a
        second cost exists (a task that needs a live gate, say) the ranking has to
        already be in the units that can tell them apart."""
        return self.saving / COST_USD

    def to_json(self) -> dict:
        return {
            "name": self.name, "branch": self.branch, "label": self.label,
            "saving": self.saving, "score": round(self.score, 3),
            "days": self.days, "occurrences": self.occurrences,
            "block": list(self.block), "scenario": self.scenario,
            "detail": self.detail, "evidence": list(self.evidence)[:6],
        }


# =====================================================================================
# (a) compression
# =====================================================================================

def _is_primitive_unit(unit: tuple[str, ...]) -> bool:
    """A unit that is itself a repeat is not a unit.

    Without this `(equip equip)×3` and `(equip equip equip)×2` are two more names for
    the same six calls, and all three would be proposed.
    """
    n = len(unit)
    for size in range(1, n):
        if n % size == 0 and unit == unit[:size] * (n // size):
            return False
    return True


def cycles(calls: Sequence[tuple[str, str]], unit_max: int = CYCLE_UNIT_MAX) -> list[dict]:
    """Maximal runs of a repeating primitive unit, `k >= 2`, longest-first per position.

    Longest-first so that `attack loot attack loot` is found as `(attack loot)×2` and
    not as two overlapping claims about the same four calls; a position consumed by a
    longer cycle is not offered to a shorter unit.
    """
    out: list[dict] = []
    taken = [False] * len(calls)
    for u in range(1, unit_max + 1):
        i = 0
        while i + 2 * u <= len(calls):
            unit = tuple(t for t, _ in calls[i:i + u])
            if not _is_primitive_unit(unit) or any(taken[i:i + u]):
                i += 1
                continue
            k = 1
            while (i + (k + 1) * u <= len(calls)
                   and not any(taken[i + k * u:i + (k + 1) * u])
                   and tuple(t for t, _ in calls[i + k * u:i + (k + 1) * u]) == unit):
                k += 1
            if k < 2:
                i += 1
                continue
            span = calls[i:i + u * k]
            out.append({"unit": unit, "k": k, "start": i, "end": i + u * k,
                        "clean": all(kind in SUCCESS_KINDS for _t, kind in span)})
            for j in range(i, i + u * k):
                taken[j] = True
            i += u * k
    return out


def ngrams(calls: Sequence[tuple[str, str]], covered: set[int]) -> list[dict]:
    """Non-overlapping n-grams (n = 2..6) over the calls no cycle claimed.

    Non-overlapping because §6's saving formula multiplies frequency by block length:
    an overlapping count says the same call was compressed twice, and it is the reason
    a naive n-gram sweep of these fourteen days reports `attack loot` 154 times when
    there are only 235 attacks in the whole corpus.
    """
    out: list[dict] = []
    taken = set(covered)
    for n in range(NGRAM_MAX, NGRAM_MIN - 1, -1):
        i = 0
        while i + n <= len(calls):
            window = range(i, i + n)
            if any(j in taken for j in window):
                i += 1
                continue
            span = calls[i:i + n]
            out.append({"unit": tuple(t for t, _ in span), "k": 1, "start": i,
                        "end": i + n,
                        "clean": all(kind in SUCCESS_KINDS for _t, kind in span)})
            taken.update(window)
            i += n
    return out


def compress_candidates(days: Sequence[Day]) -> list[Candidate]:
    """§6's (a). Successful days only — a block from a day that failed is not evidence
    that the block works."""
    clean_count: Counter = Counter()
    total_count: Counter = Counter()
    day_count: dict[tuple, set[str]] = defaultdict(set)
    where: dict[tuple, list[str]] = defaultdict(list)

    for day in days:
        if not day.passed:
            continue
        calls = day.calls
        found = cycles(calls)
        covered = {j for c in found for j in range(c["start"], c["end"])}
        found += ngrams(calls, covered)
        for block in found:
            key = (block["unit"], block["k"])
            total_count[key] += 1
            if block["clean"]:
                clean_count[key] += 1
                day_count[key].add(day.name)
                if len(where[key]) < 6:
                    where[key].append(f"{day.name}#{block['start']}")

    out: list[Candidate] = []
    for key, clean in clean_count.items():
        unit, k = key
        total = total_count[key]
        if clean < MIN_OCCURRENCES or clean / total < PURITY_MIN:
            continue
        length = len(unit) * k
        out.append(Candidate(
            name=_compress_name(unit, k),
            branch="compress",
            label=_compress_label(unit, k),
            saving=(length - 1) * clean,
            days=len(day_count[key]),
            occurrences=clean,
            block=unit * k,
            scenario=scenario_of(day_count[key], days),
            detail=(f"{length} calls -> 1, {clean} clean occurrences on "
                    f"{len(day_count[key])} days ({clean}/{total} clean)"),
            evidence=where[key]))
    return out


def _compress_name(unit: tuple[str, ...], k: int) -> str:
    body = "-".join(unit)
    return f"compress-{body}" + (f"-x{k}" if k > 1 else "")


def _compress_label(unit: tuple[str, ...], k: int) -> str:
    if k == 1:
        return " ".join(unit)
    inner = unit[0] if len(unit) == 1 else "(" + " ".join(unit) + ")"
    return f"{inner}×{k}"


# =====================================================================================
# (b) repair
# =====================================================================================

def repair_candidates(days: Sequence[Day]) -> list[Candidate]:
    """§6's (b): the same failure SHAPE on three or more days.

    Two sources, deliberately: `outcome_kind in BAD_OUTCOMES` is the world saying no to
    a call (`reflect.py:97`), and `classify.py`'s checks are the harness saying the day
    was not the model's fault. The second is the one that catches B5-G's open cursor —
    a shape that leaves no bad outcome anywhere, because the call succeeded and the
    NEXT one was the one that could not happen.
    """
    hits: dict[tuple[str, str], int] = Counter()
    day_hits: dict[tuple[str, str], set[str]] = defaultdict(set)
    detail: dict[tuple[str, str], list[str]] = defaultdict(list)

    for day in days:
        for row in day.rows:
            kind = str(row.get("outcome_kind") or "")
            if kind not in BAD_OUTCOMES:
                continue
            key = (str(row.get("tool_name") or "?"), kind)
            hits[key] += 1
            day_hits[key].add(day.name)
            if len(detail[key]) < 6:
                detail[key].append(f"{day.name}: {(row.get('result_text') or '')[:70]}")
        for finding in _classify(day):
            # Keyed by the CHECK and not by the tool it fired on: §6's unit is the
            # failure shape, and `classify.py` already decided what a shape is when it
            # gave each check a letter. Splitting `(a)` by tool would report three days
            # of the same contradiction as three one-day shapes, and the three-day floor
            # would then never be crossed by construction.
            key = (f"check:{finding.check}", "classify")
            hits[key] += 1
            day_hits[key].add(day.name)
            if len(detail[key]) < 6:
                detail[key].append(
                    f"{day.name}: {finding.tool or '-'} {finding.detail[:60]}")

    out = []
    for key, count in hits.items():
        if len(day_hits[key]) < REPAIR_MIN_DAYS:
            continue
        what, how = key
        out.append(Candidate(
            name=f"repair-{what.replace(':', '-')}"
                 + ("" if how == "classify" else f"-{how}"),
            branch="repair",
            label=f"{what} -> {how}",
            saving=count,
            days=len(day_hits[key]),
            occurrences=count,
            scenario=scenario_of(day_hits[key], days),
            detail=f"{count} times on {len(day_hits[key])} days",
            evidence=detail[key]))
    return out


def scenario_of(names: Iterable[str], days: Sequence[Day]) -> str:
    """The scenario the contributing days agree on, or the commonest of them."""
    seen = Counter(d.scenario for d in days if d.name in set(names))
    return seen.most_common(1)[0][0] if seen else "warrior_day"


def _classify(day: Day) -> list:
    """`classify.py`'s findings for one day, and never a second implementation of them.

    A day that cannot be classified contributes nothing rather than raising: §6 is a
    suggestion engine, and a suggestion engine that dies on one malformed directory
    stops suggesting anything about the other thirteen.
    """
    try:
        return list(classify_mod.classify_run(day.path).findings)
    except Exception:  # noqa: BLE001 - see the docstring
        return []


# =====================================================================================
# (c) unfinished
# =====================================================================================

def goal_kinds_of(day: Day) -> list[tuple[str, bool]]:
    """`(kind, declared)` per `set_goal` on this day (§1.1).

    `declared` is False when the row predates R-A and the kind had to be read out of the
    goal's TEXT. §6 says this branch cannot exist without R-A and that is true of the
    branch's PURPOSE — a machine-readable declaration — but the fourteen days that exist
    were all run before it, and `memory/store.py` already has the fallback it needs
    (`derived_kinds`, and `Goal.legacy` for exactly this case). Reading them as derived
    and SAYING so is the honest form; refusing to read them would throw away the only
    evidence this branch has ever had.
    """
    out = []
    for row in day.rows:
        if row.get("tool_name") != "set_goal" or row.get("outcome_kind") != "done":
            continue
        args = row.get("tool_input") or {}
        kind = args.get("kind")
        if kind:
            out.append((str(kind), True))
            continue
        derived = derived_kinds(str(args.get("text") or ""))
        out.append((derived[0] if derived else GOAL_KIND_DEFAULT, False))
    return out


def unfinished_candidates(days: Sequence[Day]) -> list[Candidate]:
    """§6's (c): a kind of goal that repeatedly does not reach `goal_done`."""
    unfinished: Counter = Counter()
    seen: Counter = Counter()
    day_hits: dict[str, set[str]] = defaultdict(set)
    detail: dict[str, list[str]] = defaultdict(list)
    derived_only: dict[str, bool] = defaultdict(lambda: True)

    for day in days:
        kinds = goal_kinds_of(day)
        if not kinds:
            continue
        done = any(r.get("tool_name") == "goal_done" and r.get("outcome_kind") == "done"
                   for r in day.rows)
        for kind, declared in kinds:
            seen[kind] += 1
            if declared:
                derived_only[kind] = False
            if done:
                continue
            unfinished[kind] += 1
            day_hits[kind].add(day.name)
            if len(detail[kind]) < 6:
                detail[kind].append(day.name)

    out = []
    for kind, count in unfinished.items():
        if len(day_hits[kind]) < UNFINISHED_MIN_DAYS:
            continue
        note = " (kinds derived from goal text — pre-R-A days)" if derived_only[kind] else ""
        out.append(Candidate(
            name=f"finish-{kind}",
            branch="unfinished",
            label=f"goals of kind {kind!r} that never reached goal_done",
            saving=count,
            days=len(day_hits[kind]),
            occurrences=count,
            scenario=scenario_of(day_hits[kind], days),
            detail=f"{count} of {seen[kind]} such goals never finished{note}",
            evidence=detail[kind]))
    return out


# =====================================================================================
# rejections — the human half (§6, §4.4)
# =====================================================================================

def read_rejects(path: Path | None = None) -> dict:
    target = Path(path) if path is not None else REJECTS_PATH
    if not target.exists():
        return {"schema": "curriculum_rejects/1", "rejected": []}
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"schema": "curriculum_rejects/1", "rejected": []}


def reject(name: str, reason: str, *, path: Path | None = None,
           today: str | None = None) -> dict:
    """Permanent, and it refuses to be permanent without a reason.

    §6: "`--reject <name>` 이 그것을 영구히 뺀다(그리고 이유를 적게 한다)". The reason is
    the whole value of the record — a name on a list says a person looked, and only the
    reason says what they saw.
    """
    if not (reason or "").strip():
        raise SystemExit(
            "refused: --reject needs --reason — a permanent rejection with no reason "
            "recorded is a decision nobody can revisit (§6)")
    target = Path(path) if path is not None else REJECTS_PATH
    data = read_rejects(target)
    rows = data.setdefault("rejected", [])
    if any(r.get("name") == name for r in rows):
        return data
    rows.append({"name": name, "reason": reason.strip(),
                 "at": today or date.today().isoformat()})
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


# =====================================================================================
# the whole of it
# =====================================================================================

def propose(days: Sequence[Day], *, rejects_path: Path | None = None) -> list[Candidate]:
    """Every candidate from the three branches, best first, rejections removed."""
    rejected = {r.get("name") for r in read_rejects(rejects_path).get("rejected") or ()}
    found = (compress_candidates(days) + repair_candidates(days)
             + unfinished_candidates(days))
    found = [c for c in found if c.name not in rejected]
    found.sort(key=lambda c: (-c.score, -c.days, c.name))
    return found


def tonight(days: Sequence[Day], *, n: int = TOP_N,
            rejects_path: Path | None = None) -> list[Candidate]:
    return propose(days, rejects_path=rejects_path)[:n]


def render(candidates: Sequence[Candidate], *, n: int | None = None) -> str:
    if not candidates:
        return "no candidates — nothing recurred, nothing failed three days running"
    shown = list(candidates if n is None else candidates[:n])
    out = [f"{'name':<34} {'branch':<10} {'saving':>6} {'score':>7} {'days':>5}  detail"]
    for c in shown:
        out.append(f"{c.name:<34} {c.branch:<10} {c.saving:>6} {c.score:>7.1f} "
                   f"{c.days:>5}  {c.detail}")
    if n is not None and len(candidates) > n:
        out.append(f"... and {len(candidates) - n} more (--list)")
    out.append("")
    out.append(f"cost per attempt ${COST_USD:.2f} · top {TOP_N} go to the authoring "
               f"loop · `--reject <name> --reason ...` removes one for good")
    return "\n".join(out)


def fold(days: Sequence[Day], *, path: Path | None = None) -> dict:
    """§5.4's counters, carried from finished days into `library.json`, then the sweep.

    `note_day` counts only rows whose `tool_name` is a registered skill, and counts
    `done` literally — §2.6 makes the runtime compute a skill's `outcome_kind` from its
    primitives, so it is the harness's word and not the skill's claim about itself
    (§12 R9).
    """
    from anima_agent.skills.library import Library

    library = Library.read(path)
    tally: dict[str, dict] = {}
    for day in sorted(days, key=lambda d: d.name):
        for name, seen in library.note_day(day.rows, day=day.name).items():
            held = tally.setdefault(name, {"calls": 0, "done": 0})
            held["calls"] += seen["calls"]
            held["done"] += seen["done"]
    retired = library.sweep()
    return {"folded": tally,
            "retired": [{"name": e.name, "version": e.version,
                         "reason": e.extra.get("retired_reason")} for e in retired],
            "library": str(library.path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dirs", nargs="*", help="run directories to read")
    parser.add_argument("--list", action="store_true",
                        help="every candidate, not just tonight's three")
    parser.add_argument("--json", action="store_true", help="machine-readable")
    parser.add_argument("--reject", metavar="NAME",
                        help="never propose this again")
    parser.add_argument("--reason", default="", help="why (required with --reject)")
    parser.add_argument("--fold", action="store_true",
                        help="carry these days' skill calls into library.json and "
                             "retire what §5.4 names")
    args = parser.parse_args(argv)

    if args.reject:
        data = reject(args.reject, args.reason)
        print(f"rejected {args.reject!r} permanently ({len(data['rejected'])} on the "
              f"list) -> {REJECTS_PATH.name}")
        return 0

    if not args.run_dirs:
        parser.error("give at least one run directory")
    days = read_days(args.run_dirs)
    if not days:
        print("no readable run directories", file=sys.stderr)
        return 1
    if args.fold:
        report = fold(days)
        print(json.dumps(report, indent=2))
        return 0
    passed = sum(1 for d in days if d.passed)
    candidates = propose(days)
    if args.json:
        print(json.dumps({
            "days": len(days), "days_passed": passed,
            "candidates": [c.to_json() for c in candidates],
            "tonight": [c.name for c in candidates[:TOP_N]],
        }, indent=2))
        return 0
    print(f"{len(days)} run directories, {passed} passed "
          f"(branch (a) reads those {passed})")
    print(render(candidates, n=None if args.list else TOP_N))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Apply POC-IMPL §12's checklist to a run's `tool_calls.jsonl`, before anybody reads it.

The checklist exists because "the model failed" is the conclusion a tired reader reaches
by default, and it is the one conclusion the run log cannot support on its own. So the
six mechanical checks below run FIRST, against the rows, and only what none of them
catches is allowed to be called a model result:

    (a) a refusal/block/bounce whose stated reason contradicts the report the model was
        looking at  -> harness or report
    (b) the same tool with the same arguments three times running -> loop; ask what the
        report failed to show
    (c) the bank entry was selected and the next report has no bank box serial
        -> tool or settle timing
    (d) outcome_kind == schema_rejected -> schema
    (e) judge_value_after went up and came back down -> a bounce, or (with a bridge
        restart in between) transport
    (f) a `#<digits>` label in a report -> the cliloc table is missing -> fixture

(a) is the one that could be hand-waved, so it is written as a fixed list of
contradictions with a literal check each. A refusal that says the cursor is empty while
the report says it holds gold is a disagreement between two parts of this harness, and
no amount of reading the transcript would establish that faster.

    python scripts/classify.py runs/mock_bank-20260825-141203
    python scripts/classify.py runs/*/ --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

#: Outcome kinds check (a) looks at: the ones that assert a reason.
REASONED_KINDS = frozenset({"refused", "blocked", "timeout", "bounced", "no_change"})

#: (b)'s threshold, from §12.
LOOP_RUN = 3

#: (f): a label the report could not resolve keeps its raw id (`#3006105`), which is a
#: missing Cliloc table rather than anything the model did.
UNRESOLVED_LABEL = re.compile(r"#\d{4,}")

CATEGORIES = {
    "a": "harness/report — a stated reason contradicts the report the model was shown",
    "b": "loop — same tool and arguments three times running",
    "c": "tool/settle — the bank entry was selected and no box serial followed",
    "d": "schema — the tool input was rejected before it reached the body",
    "e": "bounce/transport — the banked amount went up and came back down",
    "f": "fixture — a report carried an unresolved #cliloc label",
}


@dataclass
class Finding:
    check: str
    tool_call_idx: int | None
    tool: str | None
    detail: str

    def __str__(self) -> str:
        where = "" if self.tool_call_idx is None else f"#{self.tool_call_idx} "
        return f"  ({self.check}) {where}{self.tool or ''}: {self.detail}".rstrip()


@dataclass
class Classification:
    run_id: str
    calls: int
    findings: list[Finding] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    @property
    def checks_hit(self) -> list[str]:
        return sorted({f.check for f in self.findings})

    @property
    def verdict_class(self) -> str:
        """`harness` when any check fired, `model` when none did.

        §12's rule, and the reason it is mechanical: the classification has to be
        decidable from the rows, or it becomes an argument.
        """
        return "harness" if self.findings else "model"

    def summary(self) -> str:
        passed = (self.meta.get("verdict") or {}).get("passed")
        head = (f"{self.run_id}: {self.calls} calls, turns={self.meta.get('turns')}, "
                f"stop={self.meta.get('stop')}, verdict="
                f"{'PASS' if passed else 'FAIL'} -> {self.verdict_class}")
        if self.checks_hit:
            head += f" [{','.join(self.checks_hit)}]"
        return "\n".join([head] + [str(f) for f in self.findings])

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "calls": self.calls,
            "turns": self.meta.get("turns"),
            "stop": self.meta.get("stop"),
            "verdict": self.meta.get("verdict"),
            "usage": self.meta.get("usage"),
            "wall_elapsed_s": self.meta.get("wall_elapsed_s"),
            "class": self.verdict_class,
            "checks": self.checks_hit,
            "findings": [{"check": f.check, "tool_call_idx": f.tool_call_idx,
                          "tool": f.tool, "detail": f.detail} for f in self.findings],
        }


# --- (a): the contradictions, one literal check each -----------------------------------

def _in_hand(report: str) -> str:
    for line in report.splitlines():
        if line.startswith("[in hand]"):
            return line[len("[in hand]"):].strip()
    return ""


def _popup_line(report: str) -> str:
    for line in report.splitlines():
        if line.startswith("[open ui]"):
            return line
    return ""


def _bank_line(report: str) -> str:
    for line in report.splitlines():
        if line.startswith("[bank box]"):
            return line
    return ""


def _contradictions(row: dict, report_before: str) -> list[str]:
    """Ways a result's stated reason can disagree with the report that preceded it."""
    text = (row.get("result_text") or "").split("\n\n")[0]
    out: list[str] = []

    if "your cursor is empty" in text and _in_hand(report_before) not in ("(nothing)", ""):
        out.append(f"result says the cursor is empty; report said [in hand] "
                   f"{_in_hand(report_before)}")
    if "cursor already holds" in text and _in_hand(report_before) == "(nothing)":
        out.append("result says the cursor is full; report said [in hand] (nothing)")
    if "refused: no open menu" in text and "popup: none" not in _popup_line(report_before):
        out.append(f"result says no menu was open; report said {_popup_line(report_before)}")

    match = re.search(r"unknown serial (0x[0-9A-Fa-f]{8})", text)
    if match and match.group(1) in report_before:
        out.append(f"result calls {match.group(1)} unknown; it is in the report")

    match = re.search(r"refused: (0x[0-9A-Fa-f]{8}) is a mobile, not a container", text)
    if match and re.search(rf"{match.group(1)}.*\(container", report_before):
        out.append(f"result calls {match.group(1)} a mobile; the report lists it as a container")

    if "bank box was closed" in text and "open (" in _bank_line(report_before):
        out.append(f"result says the box was closed; report said {_bank_line(report_before)}")

    match = re.search(r"is (\d+) tiles away \(lifting needs", text)
    if match and "[ground within" not in report_before:
        out.append("result explains a lift by distance, but the report showed no ground section")
    return out


# --- the classifier --------------------------------------------------------------------

def classify_rows(rows: list[dict], meta: dict | None = None) -> list[Finding]:
    meta = meta or {}
    findings: list[Finding] = []
    restarts = int(meta.get("bridge_restarts") or 0)

    # (d) and (f) and (a) are per-row.
    for row in rows:
        idx, tool = row.get("tool_call_idx"), row.get("tool_name")
        kind = row.get("outcome_kind")
        report_before = row.get("report_before") or ""

        if kind == "schema_rejected":
            findings.append(Finding("d", idx, tool,
                                    (row.get("result_text") or "")[:160]))
        if kind in REASONED_KINDS and report_before:
            for detail in _contradictions(row, report_before):
                findings.append(Finding("a", idx, tool, detail))
        for label in set(UNRESOLVED_LABEL.findall(report_before)):
            findings.append(Finding("f", idx, tool,
                                    f"unresolved label {label} in the report"))

    # (b): the same call three times running.
    run_len, prev = 1, None
    for row in rows:
        key = (row.get("tool_name"), json.dumps(row.get("tool_input"), sort_keys=True))
        run_len = run_len + 1 if key == prev else 1
        prev = key
        if run_len == LOOP_RUN:
            findings.append(Finding("b", row.get("tool_call_idx"), row.get("tool_name"),
                                    f"{LOOP_RUN} identical calls in a row: "
                                    f"{key[1][:120]}"))

    # (c): the bank entry was selected and no box serial followed.
    for i, row in enumerate(rows):
        text = row.get("result_text") or ""
        if row.get("tool_name") != "popup_select" or "Open Bankbox" not in text:
            continue
        if row.get("outcome_kind") != "done":
            continue  # a refusal/no-confirmation is its own (documented) answer
        after = rows[i + 1].get("report_before") if i + 1 < len(rows) else None
        following = after if after is not None else text
        if not re.search(r"\[bank box\] 0x[0-9A-Fa-f]{8}", following):
            findings.append(Finding("c", row.get("tool_call_idx"), row.get("tool_name"),
                                    "Open Bankbox reported done, but no [bank box] "
                                    "serial in the next report"))

    # (e): the banked amount went up and came back down.
    peak, peak_at = 0, None
    for row in rows:
        value = row.get("judge_value_after")
        if not isinstance(value, int):
            continue
        if value > peak:
            peak, peak_at = value, row.get("tool_call_idx")
        elif value < peak:
            findings.append(Finding(
                "e", row.get("tool_call_idx"), row.get("tool_name"),
                f"banked fell {peak}->{value} (peak at #{peak_at}); "
                f"{restarts} bridge restart(s) — "
                f"{'transport/fixture' if restarts else 'a bounce or a closed box'}"))
            peak = value
    return findings


def classify_run(run_dir: str | Path) -> Classification:
    run_dir = Path(run_dir)
    rows = []
    calls_path = run_dir / "tool_calls.jsonl"
    if calls_path.exists():
        rows = [json.loads(line) for line in
                calls_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    meta = {}
    meta_path = run_dir / "meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return Classification(run_id=run_dir.name, calls=len(rows),
                          findings=classify_rows(rows, meta), meta=meta)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    results = []
    for run_dir in args.runs:
        if not run_dir.is_dir():
            print(f"error: {run_dir} is not a run directory", file=sys.stderr)
            return 2
        results.append(classify_run(run_dir))

    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2))
    else:
        for result in results:
            print(result.summary())
        harness = [r.run_id for r in results if r.verdict_class == "harness"]
        if harness:
            print(f"\n{len(harness)}/{len(results)} classified as HARNESS: "
                  f"{', '.join(harness)}")
            print("§12: fix and re-run; these do not count as model failures.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

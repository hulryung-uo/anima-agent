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

PHASE1-IMPL §8.5 adds six more for a DAY, and they read `meta.json` rather than the tool
rows because none of them is about a tool call:

    (g) a reflex fired and the character died anyway -> L0 budget/priority. PLAN §9
        registered this branch in advance: fix the reflex, do not touch the prompt
    (h) nothing fired and the character died -> observation or threshold; if `hp_frac`
        never crossed 0.40 the fixture hits harder than the reflex was built for
    (i) prey_lost or prey_deleted > 0 -> fixture; anima2's eight-death day was this shape
    (j) stop == "budget" -> cost, not a model result: the day did not finish
    (k) the two verdicts of §8.4 disagree -> transport/fixture
    (l) bridge_restarts > 0 -> transport; read together with (e) if the value fell

PHASE2-IMPL §8.5 adds one more, and it is the only check that is about who WROTE
something rather than about what happened:

    (m) reflection was on and fell back to the heuristic at least once -> the memory
        layer is the defect, not the model: what reached `lessons/` that day was
        written by a template. anima2 found this out in forensics months later
        (`AUDIT-2026-07-29.md:119-121`); §2.5 makes the machine say it on the day. It
        does not break B6's pair — it marks it for a re-run

PHASE3-IMPL §1.2 adds one, and it is the R-B repair's own plumbing check:

    (o) memory was on and reached fewer than three messages all day -> plumbing, not a
        model result. B6 measured `memory_reached_messages == 2` against 53–64 tool
        calls and could not tell "memory did not help" from "memory was not there";
        §1.2's first failure branch says a day under the floor is re-run rather than
        read. Three is the floor and not R-B's pass line (which is 8): a day that
        carried an opening and one wake is Phase 2's own behaviour, and this fires when
        even that did not happen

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
    "g": "L0 — a reflex fired and the character died anyway (fix the reflex, not the prompt)",
    "h": "observation/threshold — the character died and no protective reflex ever fired",
    "i": "fixture — the prey spawner lost or deleted a creature",
    "j": "cost — the day stopped on the budget, so it did not finish",
    "k": "transport/fixture — §8.4's two verdicts disagree",
    "l": "transport — the bridge restarted during the day",
    "m": "memory — reflection fell back to the heuristic, so a template wrote the day's lessons",
    "o": "plumbing — memory was on and barely reached the prompt; re-run rather than read",
}

#: (o)'s floor, PHASE3-IMPL §1.2. NOT the R-B pass condition (`>= 8`) — a check that
#: fired on every day short of the experiment's target would be the classifier taking a
#: side on the experiment. Three is "an opening and a wake happened at all", which is
#: what B6 already measured, so (o) fires only when the plumbing was worse than the
#: thing R-B is trying to improve on.
MEMORY_REACHED_MIN = 3

#: (g)/(h): the reflexes whose job is to keep the character alive. `recover_death` and
#: `reconnect` are excluded on purpose — one of them fires *because* of a death and the
#: other because the socket dropped, so counting either would make (g) fire on every
#: death by construction and (h) unable to fire at all.
PROTECTIVE_REFLEXES = ("survive", "cure", "stuck")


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
        verdict = self.meta.get("verdict") or {}
        day = self.meta.get("day") or {}
        # A day is scored by §8.4's condition, an episode by the PoC's. Printing the
        # wrong one would be the third place in this project where a mock and a live run
        # were read by different rules (§D7).
        passed = verdict["b1_passed"] if "b1_passed" in verdict else verdict.get("passed")
        head = (f"{self.run_id}: {self.calls} calls, turns={self.meta.get('turns')}, "
                f"stop={self.meta.get('stop')}, verdict="
                f"{'PASS' if passed else 'FAIL'} -> {self.verdict_class}")
        if self.checks_hit:
            head += f" [{','.join(self.checks_hit)}]"
        if day:
            head += (f"\n  day: banked {verdict.get('banked')} "
                     f"(max {verdict.get('running_max_banked')}) "
                     f"deaths {day.get('deaths')} kills {day.get('kills')} "
                     f"ticks {day.get('ticks')}/{day.get('day_ticks')} "
                     f"wakes {day.get('wakes')} ${day.get('spent_usd')}")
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


#: Report sections that are a RECORD of what already happened rather than a claim about
#: what is there now. D23: check (a)'s serial clause was a substring search over the whole
#: report, so a gold stack the model had just DEPOSITED — named in `[last actions]` as
#: `drop_into(...) → gold x459 is now in bank box` — counted as "the report showed it",
#: and `pick_up` refusing that serial was filed as a harness defect. It is the opposite:
#: the model asked for something the report had just told it was gone, and the classifier
#: excused it. A check that turns a model error into a harness one is worse than no check,
#: because §12's rule is that harness days are re-run and not counted.
_PAST_TENSE_SECTIONS = ("[last actions]", "[journal since your last tool result]",
                        "[journal]", "[reflexes]")


def _present_tense(report: str) -> str:
    """`report` with the sections that describe the PAST removed (D23)."""
    out: list[str] = []
    skipping = False
    for line in (report or "").split("\n"):
        stripped = line.strip()
        if stripped.startswith("["):
            skipping = any(stripped.startswith(s) for s in _PAST_TENSE_SECTIONS)
        if not skipping:
            out.append(line)
    return "\n".join(out)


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
    if match and match.group(1) in _present_tense(report_before):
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


# --- (g)-(l): the day's checks, read off `meta.json` (§8.5) ----------------------------

def classify_day(meta: dict, judge2: dict | None = None) -> list[Finding]:
    """§8.5's six. None of them is about a tool call, so none of them reads a row.

    They are separate from `classify_rows` for a reason worth stating: (a)-(f) ask what
    happened inside one call and could in principle be argued from a transcript; these
    ask what happened to the *day*, and the answer is a number the harness wrote down
    while nobody was reading. A day is classified by both.
    """
    findings: list[Finding] = []
    day = meta.get("day") or {}
    if not day and not judge2:
        return findings  # an episode, not a day

    deaths = int(day.get("deaths") or 0)
    fired = day.get("reflex_fired") or {}
    protective = {name: int(n) for name, n in fired.items()
                  if name in PROTECTIVE_REFLEXES and n}

    # (g)/(h) are the two halves of one question and they are mutually exclusive by
    # construction, which is what makes "which one fired" the finding rather than an
    # interpretation of it.
    if deaths and protective:
        findings.append(Finding("g", None, None,
                                f"{deaths} death(s) with "
                                + ", ".join(f"{k} x{v}" for k, v in sorted(protective.items()))
                                + " — §8.5's registered branch: fix L0, not the prompt"))
    elif deaths:
        findings.append(Finding("h", None, None,
                                f"{deaths} death(s) and no protective reflex fired "
                                f"(fired: {sorted(fired) or 'nothing'}) — observation or "
                                f"threshold, or a fixture that hits harder than 0.40 allows"))

    lost = int(meta.get("prey_lost") or day.get("prey_lost") or 0)
    deleted = int(meta.get("prey_deleted") or day.get("prey_deleted") or 0)
    if lost or deleted:
        findings.append(Finding("i", None, None,
                                f"prey: {lost} lost, {deleted} deleted — a roamer the "
                                f"spawner could not pin (village.py:3323-3364)"))

    if meta.get("stop") == "budget":
        findings.append(Finding("j", None, None,
                                f"the day stopped on the budget at "
                                f"${day.get('spent_usd')} of "
                                f"{day.get('cost_thresholds')} — it did not finish"))

    if judge2:
        if judge2.get("disagreement"):
            findings.append(Finding("k", None, None, str(judge2["disagreement"])))
        elif judge2.get("read") is False:
            findings.append(Finding("k", None, None,
                                    f"the second verdict could not be read: "
                                    f"{judge2.get('reason')}"))

    restarts = int(meta.get("bridge_restarts") or 0)
    if restarts:
        findings.append(Finding("l", None, None,
                                f"{restarts} bridge restart(s) — read with (e) if the "
                                f"banked value fell"))

    # (m): §2.5's third layer, read as a day-level verdict. `enabled` is looked at
    # FIRST and on purpose (§13 C20): `--memory none` turns reflection off, and a day
    # that never reflected has no fallbacks by construction — firing on it would make
    # every B1 regression run a memory defect.
    reflect = meta.get("reflect") or day.get("reflect") or {}
    if reflect.get("enabled") and int(reflect.get("fallbacks") or 0):
        fired = int(reflect.get("fired") or 0)
        findings.append(Finding(
            "m", None, None,
            f"{reflect['fallbacks']} of {fired} reflection(s) fell back to the "
            f"heuristic — the lessons written today carry author reflect-fallback, "
            f"not the model's. §8.5: record it, keep the pair, re-run the day"))

    # (o): §1.2's first failure branch, mechanically. `enabled` is read first for (m)'s
    # reason and the same one: `--memory none` is an arm, and a day that was never
    # given a memory cannot have failed to carry one. `reached_messages` is absent on
    # every run written before §1.2 — those are not failures either, so a missing key
    # is silence rather than a zero.
    memory = meta.get("memory") or {}
    reached = memory.get("reached_messages")
    if memory.get("enabled") and reached is not None:
        if int(reached) < MEMORY_REACHED_MIN:
            findings.append(Finding(
                "o", None, None,
                f"memory reached {reached} message(s) all day "
                f"({memory.get('carried_in_report', 0)} of them behind a report) — "
                f"under §1.2's floor of {MEMORY_REACHED_MIN}. This is plumbing: "
                f"re-run the day rather than read it as a result about memory"))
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
    # `meta.json` first: `controller.day.run` writes the reading itself, and the
    # standalone file is a copy `scripts/run_day.py` leaves for a human. One of the two
    # is the record and it is the one the harness wrote.
    judge2 = meta.get("judge2")
    judge2_path = run_dir / "judge2.json"
    if judge2 is None and judge2_path.exists():
        judge2 = json.loads(judge2_path.read_text(encoding="utf-8")) or None
    findings = classify_rows(rows, meta) + classify_day(meta, judge2)
    return Classification(run_id=run_dir.name, calls=len(rows), findings=findings,
                          meta=meta)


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

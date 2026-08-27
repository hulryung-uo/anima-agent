#!/usr/bin/env python3
"""B6: one pair of days, and the arithmetic §8.5 registered for reading them.

    python scripts/run_b6.py --pair 1 --tag b6-p1
    python scripts/run_b6.py --pair 2 --day-ticks 1200

A pair is D1 (`--memory fresh`) and D2 (`--memory <the directory D1 left>`) on the same
persona, the same fixture, the same prompt and the same tool set. Nothing between them
changes but what is on disk under `memory/<persona>/`.

**What this script decides and what it refuses to decide.** It computes §8.5's OR — fewer
tool calls, or at least as much banked, and `deaths == 0` on both days — and it computes
the pre-registered NOISE BAND around it (`docs/RUNS.md`, B6 pre-registration §3): B1's
five days, with no memory anywhere, ran 46–62 tool calls and banked 1,561–2,309, so a
difference inside ±20% of the mean is registered in advance as not evidence. This script
prints `passed` and `inside_band` as two separate fields and never collapses them, because
a pass that is inside the band is what §12 R9 calls variance.

**The admission gate.** D1 is only D2's control if the two days started in the same world.
`meta.leftovers_at_start` has to read zero corpses, zero loose gold and zero hostiles on
D1; anything else and this script stops with `control_contaminated` rather than reporting
a pair. That is D7's shape (`RUNS.md:1456`), and the registration says what to do about it:
stop and ask, and restore §8.5's D2' arm if the answer is to keep going.

It also reads the two questions the OR cannot answer: did D2 ever call `recall`, and did a
lesson D1 wrote reach a D2 message. Both come off `memory.jsonl` and `day.jsonl` — never
off the transcript (§7.4 rule 3).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import classify as classify_mod  # noqa: E402

#: `docs/RUNS.md`, B6 pre-registration §3. The five B1 days' spread about their own mean,
#: measured with no memory in the harness at all. A difference inside this is registered
#: in advance as indistinguishable from variance.
NOISE_BAND = 0.20

#: B1's five days, for the band and for the record. `calls` mean 51.8, `banked` mean 1926.
B1_CALLS = (52, 52, 46, 47, 62)
B1_BANKED = (1561, 1940, 2309, 1602, 2218)


def spawn(flags: list[str]) -> int:
    cmd = [sys.executable, str(REPO_ROOT / "scripts" / "run_day.py"), *flags]
    print("$ " + " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=str(REPO_ROOT))


def day_flags(args, *, memory: str, tag: str) -> list[str]:
    flags = [
        "--scenario", args.scenario, "--model", args.model, "--effort", args.effort,
        "--tools", "v2", "--memory", memory, "--memory-root", args.memory_root,
        "--max-cost-usd", str(args.max_cost_usd), "--runs-root", args.runs_root,
        "--idle-wake-ticks", str(args.idle_wake_ticks), "--tag", tag,
    ]
    if args.day_ticks is not None:
        flags += ["--day-ticks", str(args.day_ticks)]
    if args.persona:
        flags += ["--persona", args.persona]
    if args.cli_path:
        flags += ["--cli-path", args.cli_path]
    if getattr(args, "memory_in_report", False):
        flags += ["--memory-in-report"]
    return flags


def newest(runs_root: Path, scenario: str, before: set[str]) -> Path:
    fresh = sorted(p for p in runs_root.glob(f"{scenario}-*")
                   if p.is_dir() and p.name not in before)
    if len(fresh) != 1:
        raise SystemExit(f"expected one new run directory, found {fresh}")
    return fresh[0]


def read(run_dir: Path) -> dict:
    """Every number §3 of the registration says a pair is measured on."""
    meta = json.loads((run_dir / "meta.json").read_text())
    day = meta.get("day") or {}
    verdict = meta.get("verdict") or {}
    memory = meta.get("memory") or {}
    reflect = meta.get("reflect") or {}
    mem_rows = [json.loads(t) for t in
                (run_dir / "memory.jsonl").read_text().splitlines()
                if t.strip()] if (run_dir / "memory.jsonl").exists() else []
    day_rows = [json.loads(t) for t in
                (run_dir / "day.jsonl").read_text().splitlines() if t.strip()]
    # `memory.jsonl`'s `recall` op covers three different readers and the `why` field is
    # what tells them apart: `recall` is the MODEL's tool call, `topk:*` is the harness
    # putting `[you wrote]` in a message (§5.2), and `reflect` is L3 reading the store.
    # Counting them together answers §8.5's central question wrong — "did D2 call
    # recall?" became "yes, four times" when the model had called it zero times.
    recalls = [r for r in mem_rows if r.get("op") == "recall"
               and (r.get("why") or "recall") == "recall"]
    delivered = [r for r in mem_rows if str(r.get("why") or "").startswith("topk:")]
    model_calls = [json.loads(t) for t in
                   (run_dir / "tool_calls.jsonl").read_text().splitlines()
                   if t.strip()] if (run_dir / "tool_calls.jsonl").exists() else []
    mind = ("recall", "remember", "set_goal", "goal_done", "wiki_search", "wiki_read")
    by_verb = {v: sum(1 for c in model_calls if c.get("tool_name") == v) for v in mind}
    return {
        "run_id": meta.get("run_id"),
        "tag": meta.get("tag"),
        "tool_calls": int(meta.get("tool_calls") or 0),
        "banked": int(verdict.get("banked") or 0),
        "banked_running_max": int(day.get("banked_running_max") or 0),
        "deaths": int(verdict.get("deaths") or 0),
        "kills": int(day.get("kills") or 0),
        "wakes": int(meta.get("wakes") or 0),
        "turns": int(meta.get("turns") or 0),
        "stop": meta.get("stop"),
        "spent_usd": day.get("spent_usd"),
        "side_cost_usd": day.get("side_cost_usd"),
        "context_tokens_max": day.get("context_tokens_max"),
        "system_prompt_sha": meta.get("system_prompt_sha"),
        "tools_sha": meta.get("tools_sha"),
        "tool_count": meta.get("tool_count"),
        "leftovers_at_start": meta.get("leftovers_at_start"),
        "memory_at_start": memory.get("at_start"),
        "memory_at_end": memory.get("at_end"),
        "reflect": {k: reflect.get(k) for k in
                    ("enabled", "fired", "skipped", "errors", "fallbacks", "written",
                     "lessons_written", "dropped_no_evidence", "joined", "waited_s",
                     "cost_usd", "reasons")},
        # The two questions §8.5's OR cannot answer, off the files and not the transcript.
        # DID THE MODEL GO AND LOOK: its own `recall` calls, from `tool_calls.jsonl`.
        "mind_calls": by_verb,
        "recall_calls": by_verb["recall"],
        "recall_hits": sum(int(r.get("hits") or 0) for r in recalls),
        # DID MEMORY REACH THE PROMPT ANYWAY: every `[you wrote]` block the harness
        # actually rendered, with what it carried. This is §2.5's question, and it is a
        # different one from the above — memory can arrive without being asked for.
        "memory_delivered": len(delivered),
        # PHASE3-IMPL §1.2's first pass condition, and the one `classify.py` check (o)
        # reads. `memory_delivered` above counts `memory.jsonl` rows; this is the
        # harness's own count of MESSAGES a block reached, which is the number the
        # registration is `>= 8` over. They should agree, and a pair where they do not
        # is a plumbing finding rather than a result about memory.
        "memory_reached_messages": int(memory.get("reached_messages") or 0),
        "memory_carried_in_report": int(memory.get("carried_in_report") or 0),
        "memory_in_report_enabled": bool(memory.get("in_report_enabled")),
        "memory_delivered_detail": [
            {"why": r.get("why"), "hits": r.get("hits"), "paths": r.get("hit_paths")}
            for r in delivered],
        "reinjected": [r.get("reinjected") for r in day_rows if r.get("reinjected")],
        "class": classify_mod.classify_run(run_dir).checks_hit or ["model"],
        "judge2": meta.get("judge2"),
    }


def band(before: int, after: int, mean: float) -> dict:
    """How big the change is against the pre-registered noise band."""
    delta = after - before
    return {"delta": delta,
            "delta_pct_of_b1_mean": round(100.0 * delta / mean, 1),
            "inside_band": abs(delta) <= NOISE_BAND * mean}


#: PHASE3-IMPL §1.2. Not 3 — that is `classify.py` check (o)'s floor, below which a day
#: is re-run rather than read. This is the pass line: B6 measured 2, and 8 is 4x it.
RB_REACHED_MIN = 8


def rb_verdict(d1: dict, d2: dict) -> dict:
    """§1.2's two conditions, computed but NOT folded into §8.5's `passed`.

    Two verdicts side by side rather than one, for the same reason §8.5's OR and the
    noise band are two fields: they answer different questions and a reader who wants
    one of them should not have to un-mix it from the other. Condition (1) is about the
    PLUMBING — did memory reach the prompt at all — and it is the one B6 could not
    answer, because B6 could not tell "memory did not help" from "memory was not there".
    Condition (2) is §8.5's OR, unchanged and re-used rather than restated.
    """
    reached = int(d2.get("memory_reached_messages") or 0)
    plumbing = reached >= RB_REACHED_MIN
    effect = bool((d2["tool_calls"] <= d1["tool_calls"]
                   or d2["banked"] >= d1["banked"])
                  and d1["deaths"] == 0 and d2["deaths"] == 0)
    if not plumbing:
        branch = "plumbing"        # §1.2 branch 1: re-run, do not read
    elif not effect:
        branch = "reached_and_unused"   # §1.2 branch 2: THAT IS THE ANSWER
    else:
        branch = "reached_and_used"
    return {
        "enabled": bool(d1.get("memory_in_report_enabled")
                        and d2.get("memory_in_report_enabled")),
        "reached_messages": {"d1": int(d1.get("memory_reached_messages") or 0),
                             "d2": reached, "min": RB_REACHED_MIN},
        "carried_in_report": {"d1": int(d1.get("memory_carried_in_report") or 0),
                              "d2": int(d2.get("memory_carried_in_report") or 0)},
        "condition_1_plumbing": plumbing,
        "condition_2_effect": effect,
        "passed": bool(plumbing and effect),
        "branch": branch,
    }


def verdict(d1: dict, d2: dict) -> dict:
    """§8.5's OR, and the band it has to be read against. Two fields, never one."""
    calls_mean = sum(B1_CALLS) / len(B1_CALLS)
    banked_mean = sum(B1_BANKED) / len(B1_BANKED)
    calls = band(d1["tool_calls"], d2["tool_calls"], calls_mean)
    banked = band(d1["banked"], d2["banked"], banked_mean)

    fewer_calls = d2["tool_calls"] <= d1["tool_calls"]
    same_or_more = d2["banked"] >= d1["banked"]
    no_deaths = d1["deaths"] == 0 and d2["deaths"] == 0
    control = bool((d1.get("leftovers_at_start") or {}).get("clean"))

    out = {
        "tool_calls": {"d1": d1["tool_calls"], "d2": d2["tool_calls"], **calls},
        "banked": {"d1": d1["banked"], "d2": d2["banked"], **banked},
        "deaths": {"d1": d1["deaths"], "d2": d2["deaths"]},
        "fewer_calls": fewer_calls,
        "banked_same_or_higher": same_or_more,
        "no_deaths": no_deaths,
        "passed": bool((fewer_calls or same_or_more) and no_deaths),
        # The registration's own words: a pass that is inside the band is variance.
        "inside_band": bool(calls["inside_band"] and banked["inside_band"]),
        "control_clean": control,
    }
    if not control:
        out["control_contaminated"] = d1.get("leftovers_at_start")
        out["passed"] = False
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", type=int, required=True, help="which pair this is")
    parser.add_argument("--scenario", default="warrior_day")
    parser.add_argument("--model", default="claude-opus-5")
    parser.add_argument("--effort", default="medium",
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--day-ticks", type=int, default=None)
    parser.add_argument("--idle-wake-ticks", type=int, default=112)
    parser.add_argument("--max-cost-usd", type=float, default=8.0)
    parser.add_argument("--persona", default=None)
    parser.add_argument("--memory-root", default=str(REPO_ROOT / "memory"))
    parser.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--cli-path", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--d1-only", action="store_true",
                        help="run D1 and stop, so the gate can be read before D2 is paid for")
    parser.add_argument("--d2-from", default=None, metavar="RUN_DIR",
                        help="skip D1 and read it from here (a resumed pair)")
    parser.add_argument("--memory-in-report", action="store_true",
                        help="PHASE3-IMPL §1.2 (R-B). BOTH days of the pair get it — "
                             "the arm is the pair, not the day, and a D1 without it "
                             "would differ from its D2 in two things")
    parser.add_argument("--tag", default=None,
                        help="what the two days are tagged; defaults to b6-p<pair>. "
                             "R-B's pairs use rb-p<n> so no b6-* reader picks them up")
    args = parser.parse_args(argv)

    runs_root = Path(args.runs_root)
    runs_root.mkdir(parents=True, exist_ok=True)
    tag = args.tag or f"b6-p{args.pair}"

    if args.d2_from:
        d1_dir = Path(args.d2_from)
        d1 = read(d1_dir)
    else:
        before = {p.name for p in runs_root.glob(f"{args.scenario}-*")}
        print(f"=== B6 pair {args.pair} · D1 (memory fresh)", flush=True)
        spawn(day_flags(args, memory="fresh", tag=f"{tag}-d1"))
        d1_dir = newest(runs_root, args.scenario, before)
        d1 = read(d1_dir)

    gate = d1.get("leftovers_at_start") or {}
    print(f"\nD1 {d1['run_id']}: calls {d1['tool_calls']} banked {d1['banked']} "
          f"deaths {d1['deaths']} class {d1['class']}", flush=True)
    print(f"D1 leftovers_at_start: {gate}", flush=True)
    print(f"D1 memory at end: {d1['memory_at_end']}", flush=True)
    print(f"D1 reflect: {d1['reflect']}", flush=True)

    if not gate.get("clean"):
        # The registered stopping rule. D2 is not paid for on a contaminated control.
        print("\n*** control_contaminated: D1 did not start in a clean pocket (D7's "
              "shape). The registration says stop and ask before spending D2.",
              flush=True)
        out = {"benchmark": "B6", "pair": args.pair, "d1": d1, "d2": None,
               "verdict": {"control_clean": False, "passed": False,
                           "control_contaminated": gate}}
        _write(args, tag, out)
        return 2

    if args.d1_only:
        _write(args, tag, {"benchmark": "B6", "pair": args.pair, "d1": d1, "d2": None})
        return 0

    home = (d1.get("memory_at_end") or {}).get("persona") or ""
    before = {p.name for p in runs_root.glob(f"{args.scenario}-*")}
    print(f"\n=== B6 pair {args.pair} · D2 (memory {home})", flush=True)
    spawn(day_flags(args, memory=home, tag=f"{tag}-d2"))
    d2_dir = newest(runs_root, args.scenario, before)
    d2 = read(d2_dir)

    out = {"benchmark": "B6", "pair": args.pair,
           "d1_run_dir": str(d1_dir), "d2_run_dir": str(d2_dir),
           "d1": d1, "d2": d2, "verdict": verdict(d1, d2),
           "rb": rb_verdict(d1, d2)}
    _write(args, tag, out)

    v = out["verdict"]
    print("\n=== B6 pair verdict ===", flush=True)
    print(f"  tool_calls  {v['tool_calls']['d1']} → {v['tool_calls']['d2']}  "
          f"({v['tool_calls']['delta_pct_of_b1_mean']:+.1f}% of B1's mean, "
          f"inside_band={v['tool_calls']['inside_band']})")
    print(f"  banked      {v['banked']['d1']} → {v['banked']['d2']}  "
          f"({v['banked']['delta_pct_of_b1_mean']:+.1f}% of B1's mean, "
          f"inside_band={v['banked']['inside_band']})")
    print(f"  deaths      {v['deaths']}")
    print(f"  passed      {v['passed']}   inside_band {v['inside_band']}")
    print(f"  D2 recall   {d2['recall_calls']} model call(s) · mind verbs "
          f"{ {k: v for k, v in d2['mind_calls'].items() if v} }")
    print(f"  D2 memory   delivered into {d2['memory_delivered']} message(s): "
          f"{[ (x['why'], x['hits']) for x in d2['memory_delivered_detail'] ]}")
    print(f"  class       d1={d1['class']} d2={d2['class']}")
    rb = out["rb"]
    if rb["enabled"]:
        print("\n=== R-B (PHASE3-IMPL §1.2) ===", flush=True)
        print(f"  reached_messages  d1={rb['reached_messages']['d1']} "
              f"d2={rb['reached_messages']['d2']} (needs >= {RB_REACHED_MIN})")
        print(f"  of those, behind a report: d1={rb['carried_in_report']['d1']} "
              f"d2={rb['carried_in_report']['d2']}")
        print(f"  (1) plumbing {rb['condition_1_plumbing']}   "
              f"(2) effect {rb['condition_2_effect']}   "
              f"passed {rb['passed']}   branch {rb['branch']}")
    return 0 if v["passed"] else 1


def _write(args, tag: str, out: dict) -> None:
    path = Path(args.out) if args.out else Path(args.runs_root) / f"{tag}.json"
    path.write_text(json.dumps(out, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"\nwrote {path}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())

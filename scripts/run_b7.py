#!/usr/bin/env python3
"""B7 — does an authored skill cut the day's turns outside 14 days of measured variance.

    python scripts/run_b7.py --arm none --days 3
    python scripts/run_b7.py --read                 # judge what has already run

**This is Phase 3's pass line** and it replaced PLAN §9's second condition before any
Phase 3 day ran (`docs/RUNS.md`, "B7 · B8 · B2-solo · R-B — pre-registration", §0).

**Three arms, and the middle one is the reason there are three** (§7.2):

| arm | what | what it separates |
|---|---|---|
| `none` | Phase 2's tool surface | the baseline, run concurrently because `tools_sha` differs from the 14 days of history |
| `hand` | `gear_up`/`hunt_one`/`bank_all` written by us in the DSL | the ceiling: **do skills help at all** |
| `authored` | the same three written by §3's loop | the claim: **does the authoring loop work** |

Comparing `authored` to `none` alone cannot separate "skills helped" from "the authoring
loop worked". B4 put a `resume` control in for the same reason.

**The threshold is 14 measured days and not an opinion.** B1's five plus B4/B6's nine:
turns 32–65, mean **48.36**, so the minimum is −33% and the maximum +34% of the mean.
That is this fixture's noise, it is where B6 died, and the pass line is placed outside
it: `turns(authored) <= 0.66 * mean(none)`, on ≥2 of 3 days.

**`banked` is not a pass condition and this file will not make it one** (§7.2's trap,
§12 R8). A day whose turns fall from 48 to 24 is still 1200 ticks long, and the character
may hunt more or idle. `banked` need only land in B1's band; `prey_spawned` and
`prey_skipped_not_ready` are read to separate "nothing left to kill" from "stopped
trying", and the first of those is a ceiling and a result in its own right.

**The system prompt does not gain a sentence about skills** (§7.1). A skill is a tool and
tools introduce themselves. "Try the skill first" would turn B7 into an
instruction-following test, which is the refusal B6 made of "tell the model to call
`recall`".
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

import scripts.classify as classify_mod  # noqa: E402

#: The 14 days §7.2's threshold is computed from, by tag. Written out rather than
#: globbed so that a future run directory cannot silently join the baseline.
B1_B4_B6_TURNS = (53, 53, 42, 43, 63,        # b1-d1..d5
                  45, 41, 32, 45, 35,        # b4-live-1,2,r1,3,4 (restart segments)
                  60, 65, 52, 48)            # b6-p1-d1,d2 · b6-p2-d1,d2
BASELINE_MEAN = sum(B1_B4_B6_TURNS) / len(B1_B4_B6_TURNS)

#: §7.2. `0.66 x` is −34%, the edge of the measured band, and what is required is to
#: beat it rather than to reach it.
THRESHOLD_FACTOR = 0.66

#: §7.2 condition 3. B1's banked mean ± 20%.
B1_BANKED = (1561, 1940, 2309, 1602, 2218)
BANKED_BAND = (1541, 2311)

ARMS = ("none", "hand", "authored")


def library_for(arm: str) -> str:
    if arm == "none":
        return "none"
    return str(REPO_ROOT / f"library-{arm}.json")


def spawn(flags: list[str]) -> int:
    cmd = [sys.executable, str(REPO_ROOT / "scripts" / "run_day.py"), *flags]
    print("$ " + " ".join(cmd), flush=True)
    return subprocess.Popen(cmd, cwd=str(REPO_ROOT)).wait()


def read(run_dir: Path) -> dict:
    meta = json.loads((run_dir / "meta.json").read_text())
    day = meta.get("day") or {}
    verdict = meta.get("verdict") or {}
    calls = []
    p = run_dir / "tool_calls.jsonl"
    if p.exists():
        calls = [json.loads(t) for t in p.read_text().splitlines() if t.strip()]
    skills = meta.get("skills") or {}
    exposed = [str(e) for e in (skills.get("exposed") or [])]
    names = {e.split("@")[0] for e in exposed}
    # B8's second half: a row in `tool_calls.jsonl` bearing a skill's name.
    skill_calls = {n: sum(1 for c in calls if c.get("tool_name") == n) for n in names}
    return {
        "run_dir": str(run_dir),
        "run_id": meta.get("run_id"),
        "tag": meta.get("tag"),
        "turns": int(meta.get("turns") or 0),
        "tool_calls": int(meta.get("tool_calls") or 0),
        "banked": int(verdict.get("banked") or 0),
        "deaths": int(verdict.get("deaths") or 0),
        "stop": meta.get("stop"),
        "kills": int(day.get("kills") or 0),
        "spent_usd": day.get("spent_usd"),
        "tools_sha": meta.get("tools_sha"),
        "tool_count": meta.get("tool_count"),
        "system_prompt_sha": meta.get("system_prompt_sha"),
        "bridge_restarts": meta.get("bridge_restarts"),
        # §7.2's trap, and R8: which kind of idling this was.
        "prey_spawned": meta.get("prey_spawned"),
        "prey_skipped_not_ready": meta.get("prey_skipped_not_ready"),
        "prey_cycles": meta.get("prey_cycles"),
        "skills_exposed": exposed,
        "skill_calls": skill_calls,
        "skill_calls_total": sum(skill_calls.values()),
        "class": classify_mod.classify_run(run_dir).checks_hit or ["model"],
    }


def judge(days: dict[str, list[dict]]) -> dict:
    """§7.2's four conditions, and B8's, computed and never collapsed.

    `none` is the denominator. When it has not run, the 14-day mean stands in and the
    output says which was used — a threshold taken from a baseline that did not run
    today is still a threshold, but it is a different claim and it is labelled as one.
    """
    none = [d for d in days.get("none", []) if d["turns"]]
    concurrent = bool(none)
    mean = (sum(d["turns"] for d in none) / len(none)) if none else BASELINE_MEAN
    threshold = THRESHOLD_FACTOR * mean

    out = {
        "baseline": {
            "source": "none arm, this run" if concurrent else "the 14 days of history",
            "mean_turns": round(mean, 2),
            "n": len(none) if concurrent else len(B1_B4_B6_TURNS),
            "threshold_turns": round(threshold, 2),
            "history_mean": round(BASELINE_MEAN, 2),
        },
        "arms": {},
    }
    for arm in ARMS:
        rows = days.get(arm, [])
        if not rows:
            continue
        under = [d for d in rows if d["turns"] and d["turns"] <= threshold]
        clean = [d for d in rows if d["deaths"] == 0 and d["stop"] == "day_over"]
        in_band = [d for d in rows if BANKED_BAND[0] <= d["banked"]]
        model = [d for d in rows if d["class"] == ["model"]]
        out["arms"][arm] = {
            "days": len(rows),
            "turns": [d["turns"] for d in rows],
            "tool_calls": [d["tool_calls"] for d in rows],
            "banked": [d["banked"] for d in rows],
            "skill_calls_total": [d["skill_calls_total"] for d in rows],
            # 1: turns under the threshold on >= 2 of 3
            "c1_under_threshold": f"{len(under)}/{len(rows)}",
            "c1_passed": len(under) >= 2,
            # 2: deaths 0 and day_over on those days
            "c2_clean": f"{len(clean)}/{len(rows)}",
            "c2_passed": len(clean) >= 2,
            # 3: banked in B1's band or above
            "c3_banked_in_band_or_above": f"{len(in_band)}/{len(rows)}",
            "c3_passed": len(in_band) >= 2,
            # 4: mechanically classified `model`
            "c4_model": f"{len(model)}/{len(rows)}",
            "c4_passed": len(model) >= 2,
            "prey_spawned": [d["prey_spawned"] for d in rows],
            "prey_skipped_not_ready": [d["prey_skipped_not_ready"] for d in rows],
            "classes": [d["class"] for d in rows],
        }
        a = out["arms"][arm]
        a["passed"] = bool(a["c1_passed"] and a["c2_passed"]
                           and a["c3_passed"] and a["c4_passed"])

    authored = out["arms"].get("authored")
    out["b7_passed"] = bool(authored and authored["passed"])
    # §7.2's four-branch reading, decided by arithmetic rather than by a reader.
    out["reading"] = _reading(out, mean)
    # B8: >= 1 authored skill promoted and called on a later day.
    rows = days.get("authored", [])
    out["b8"] = {
        "exposed": sorted({e for d in rows for e in d["skills_exposed"]}),
        "calls_by_skill": {k: sum(d["skill_calls"].get(k, 0) for d in rows)
                           for d in rows for k in d["skill_calls"]},
        "days_with_a_skill_call": sum(1 for d in rows if d["skill_calls_total"] > 0),
        "passed": any(d["skill_calls_total"] > 0 for d in rows),
    }
    return out


def _reading(out: dict, mean: float) -> str:
    """§7.2's table, applied. Never a new sentence when a registered one fits."""
    arms = out["arms"]
    if "authored" not in arms:
        return "incomplete — the authored arm has not run"
    band = 0.34 * mean
    turns = {a: (sum(arms[a]["turns"]) / len(arms[a]["turns"])) for a in arms
             if arms[a]["turns"]}
    if "none" not in turns:
        return "incomplete — the none arm has not run"
    d_auth = turns["none"] - turns["authored"]
    d_hand = turns["none"] - turns.get("hand", turns["none"])
    if abs(d_auth) <= band and abs(d_hand) <= band:
        return ("underpowered — three days that cannot tell a consistent direction "
                "from variance")
    if abs(d_auth) <= band and abs(d_hand) <= band:
        return "authored ≈ hand ≈ none — skills do not work, shelve the loop (PLAN §9)"
    if d_hand > band and abs(d_auth) <= band:
        return "hand < none and authored ≈ none — skills work, the authoring loop does not"
    if d_auth > band:
        return ("authored ≈ hand < none — PASS, and the two arms being equal means "
                "model-written code is as good as ours")
    return "unclassified — record the numbers and say so"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arm", choices=ARMS, help="run this arm")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--start-day", type=int, default=1)
    ap.add_argument("--read", action="store_true", help="judge what has run")
    ap.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    ap.add_argument("--memory-root", default=str(REPO_ROOT / "memory"))
    ap.add_argument("--day-ticks", type=int, default=1200)
    ap.add_argument("--model", default="claude-opus-5")
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--max-cost-usd", type=float, default=8.0)
    ap.add_argument("--memory-in-report", action="store_true",
                    help="carry R-B's decision into B7 — §7.5 says the three arms "
                         "share whatever state the R-B pairs settled on")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    runs_root = Path(args.runs_root)
    runs_root.mkdir(parents=True, exist_ok=True)

    if args.arm:
        for n in range(args.start_day, args.start_day + args.days):
            tag = f"b7-{args.arm}-d{n}"
            persona = f"b7-{args.arm}"
            # D1 of an arm starts fresh; every later day carries that arm's own memory,
            # which is what makes B8's "the NEXT day" question askable at all.
            memory = "fresh" if n == 1 else str(Path(args.memory_root) / persona)
            flags = [
                "--scenario", "warrior_day", "--tag", tag,
                "--tools", "v2", "--memory", memory,
                "--memory-root", args.memory_root, "--persona", persona,
                "--skills", library_for(args.arm),
                "--day-ticks", str(args.day_ticks),
                "--model", args.model, "--effort", args.effort,
                "--max-cost-usd", str(args.max_cost_usd),
                "--runs-root", str(runs_root),
            ]
            if args.memory_in_report:
                flags.append("--memory-in-report")
            print(f"\n=== B7 {args.arm} day {n}", flush=True)
            spawn(flags)

    days: dict[str, list[dict]] = {a: [] for a in ARMS}
    for p in sorted(runs_root.glob("warrior_day-*")):
        if not (p / "meta.json").exists():
            continue
        try:
            meta = json.loads((p / "meta.json").read_text())
        except json.JSONDecodeError:
            continue
        tag = str(meta.get("tag") or "")
        for arm in ARMS:
            if tag.startswith(f"b7-{arm}-"):
                days[arm].append(read(p))
    out = {"benchmark": "B7", "arms": {a: days[a] for a in ARMS}, "verdict": judge(days)}
    path = Path(args.out) if args.out else runs_root / "b7.json"
    path.write_text(json.dumps(out, indent=2, default=str) + "\n", encoding="utf-8")

    v = out["verdict"]
    print("\n=== B7 ===", flush=True)
    print(f"  baseline {v['baseline']['mean_turns']} turns "
          f"({v['baseline']['source']}, n={v['baseline']['n']}) "
          f"→ threshold {v['baseline']['threshold_turns']}", flush=True)
    for arm in ARMS:
        a = v["arms"].get(arm)
        if not a:
            print(f"  {arm:9s} —", flush=True)
            continue
        print(f"  {arm:9s} turns {a['turns']} calls {a['tool_calls']} "
              f"banked {a['banked']} skillcalls {a['skill_calls_total']}", flush=True)
        print(f"            c1 {a['c1_under_threshold']} c2 {a['c2_clean']} "
              f"c3 {a['c3_banked_in_band_or_above']} c4 {a['c4_model']} "
              f"→ {a['passed']}", flush=True)
    print(f"  B7 {v['b7_passed']} — {v['reading']}", flush=True)
    print(f"  B8 {out['verdict']['b8']}", flush=True)
    print(f"  wrote {path}", flush=True)
    return 0 if v["b7_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

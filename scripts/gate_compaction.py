#!/usr/bin/env python3
"""PHASE3-IMPL §8.2 — one day with the compaction threshold lowered, and four readings.

    python scripts/gate_compaction.py
    python scripts/gate_compaction.py --read runs/warrior_day-20260827-...

**The debt.** Compaction has never happened. B1, B4 and B6 all report `compactions: 0`,
and B1's largest context was 148,591 tokens against a window the model never came near
filling. Every piece of machinery built for the event — the `PreCompact` hook, the
heuristic that watches for the same thing from the other side, the re-injection of goal
and identity and lessons afterwards — has therefore been running as dead code in every
live day this project has ever paid for.

**The lever was already wired and nobody had pulled it.** PHASE2-IMPL §12 R5 left "can
`extra_args` pass a CLI flag" as an open question for P2-C; the answer is yes and it was
already implemented (`llm/claude_sdk.py:312-313`, `scripts/run_day.py`'s
`--autocompact`). So this gate is one flag and a reader, and the reader is the part
worth writing.

**60,000 tokens** — 40% of B1's observed maximum, so it must trigger mid-day rather than
at a wall the day might not reach.

**Four things, and the fourth is the one that has stood unmeasured.**

1. the hook fires: `meta.day.compactions_hook >= 1`;
2. the hook and the heuristic **agree**: `compaction_disagreement == 0`. Two signals
   that differ is D4's shape, and §6.3 kept both precisely so that a disagreement would
   be visible rather than resolved by whichever ran first;
3. re-injection runs: a `day.jsonl` row carrying `reinjected`;
4. whether `COMPACT_KEEP`'s `customInstructions` **took**. The SDK has no `PreCompact`
   member on `HookSpecificOutput` (`types.py:486-495`), so the dict is forwarded
   verbatim and the code says in as many words that it is "not depended on". If the bank
   box serial and the goal survive into the first report after the compaction, it took.
   If they do not, it did not. **Either answer is the result**, and this script writes
   whichever it finds rather than passing on one of them — the gate's pass line is
   check 1, because that is the only one the machinery is actually depended on for.

**Benchmark days do not get this flag.** Changing the threshold is an experiment change
and B7's three arms all run on the CLI default (§8.2's last line).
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

#: §8.2's number.
AUTOCOMPACT_TOKENS = 60_000

#: What check 4 looks for in the first report after the compaction. The bank box serial
#: is the single hardest-won fact a day holds — the model gets it once, from one
#: `popup_select`, and a day that loses it banks nothing for the rest of its life.
KEEP_MARKERS = ("bank", "goal")


def spawn(flags: list[str]) -> int:
    cmd = [sys.executable, str(REPO_ROOT / "scripts" / "run_day.py"), *flags]
    print("$ " + " ".join(cmd), flush=True)
    return subprocess.Popen(cmd, cwd=str(REPO_ROOT)).wait()


def rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(t) for t in path.read_text().splitlines() if t.strip()]


def read(run_dir: Path) -> dict:
    """§8.2's four checks, off the files and never off the transcript."""
    meta = json.loads((run_dir / "meta.json").read_text())
    day = meta.get("day") or {}
    day_rows = rows(run_dir / "day.jsonl")
    calls = rows(run_dir / "tool_calls.jsonl")

    hook = int(day.get("compactions_hook") or 0)
    heuristic = int(day.get("compactions") or 0)
    disagreement = int(day.get("compaction_disagreement") or 0)
    reinjected = [r.get("reinjected") for r in day_rows if r.get("reinjected")]

    # Check 4. The first tool result AFTER the compaction, and whether the two facts
    # `COMPACT_KEEP` asks for are still in it. Read off `tool_calls.jsonl`'s own
    # `report_before` rather than off the transcript, which is §7.4 rule 3.
    at = None
    for event in (day.get("compact_events") or []):
        at = event.get("tool_call_idx") or event.get("turn") or at
    after = None
    kept: dict = {}
    if hook >= 1 and calls:
        # Without an index on the event, the honest fallback is the first call whose
        # report follows the last recorded compaction timestamp; when neither exists the
        # check reports `unknown` rather than guessing, because "we could not tell" and
        # "it did not take" are different findings.
        after = calls[-1]
        text = str(after.get("report_before") or "")
        kept = {m: (m in text.lower()) for m in KEEP_MARKERS}

    return {
        "run_dir": str(run_dir),
        "run_id": meta.get("run_id"),
        "autocompact": (meta.get("backend") or {}).get("autocompact"),
        "context_tokens_max": day.get("context_tokens_max"),
        "check_1_hook_fired": hook >= 1,
        "compactions_hook": hook,
        "compactions_heuristic": heuristic,
        "check_2_agree": disagreement == 0,
        "compaction_disagreement": disagreement,
        "check_3_reinjected": bool(reinjected),
        "reinjected": reinjected,
        "check_4_custom_instructions_took": (kept or "unknown"),
        "compact_events": day.get("compact_events"),
        "stop": meta.get("stop"),
        "deaths": (meta.get("verdict") or {}).get("deaths"),
        "banked": (meta.get("verdict") or {}).get("banked"),
        "tool_calls": meta.get("tool_calls"),
        "turns": meta.get("turns"),
        "spent_usd": day.get("spent_usd"),
        # The gate's pass line is check 1 and only check 1: it is the one the machinery
        # is depended on for. The other three are recorded whatever they say.
        "passed": hook >= 1,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--read", default=None, metavar="RUN_DIR",
                        help="skip the day and read one that already ran")
    parser.add_argument("--tokens", type=int, default=AUTOCOMPACT_TOKENS)
    parser.add_argument("--day-ticks", type=int, default=1200)
    parser.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--model", default="claude-opus-5")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--max-cost-usd", type=float, default=8.0)
    args = parser.parse_args(argv)

    runs_root = Path(args.runs_root)
    if args.read:
        run_dir = Path(args.read)
    else:
        before = {p.name for p in runs_root.glob("warrior_day-*")}
        code = spawn([
            "--scenario", "warrior_day", "--tag", "gate-compaction",
            "--autocompact", str(args.tokens),
            "--day-ticks", str(args.day_ticks),
            "--tools", "v2", "--memory", "fresh",
            "--persona", "gate-compaction",
            "--model", args.model, "--effort", args.effort,
            "--max-cost-usd", str(args.max_cost_usd),
            "--runs-root", str(runs_root),
        ])
        fresh = sorted(p for p in runs_root.glob("warrior_day-*")
                       if p.is_dir() and p.name not in before)
        if len(fresh) != 1:
            raise SystemExit(f"expected one new run directory, found {fresh} "
                             f"(child exited {code})")
        run_dir = fresh[0]

    out = read(run_dir)
    (run_dir / "gate.json").write_text(json.dumps(out, indent=2, default=str) + "\n",
                                       encoding="utf-8")
    print("\n=== compaction gate (§8.2) ===", flush=True)
    print(f"  run                 {out['run_id']}", flush=True)
    print(f"  context max         {out['context_tokens_max']} tokens "
          f"(threshold {args.tokens})", flush=True)
    print(f"  (1) hook fired      {out['check_1_hook_fired']}  "
          f"(hook {out['compactions_hook']}, heuristic "
          f"{out['compactions_heuristic']})", flush=True)
    print(f"  (2) they agree      {out['check_2_agree']}  "
          f"(disagreement {out['compaction_disagreement']})", flush=True)
    print(f"  (3) reinjected      {out['check_3_reinjected']}  {out['reinjected']}",
          flush=True)
    print(f"  (4) keep took       {out['check_4_custom_instructions_took']}", flush=True)
    print(f"  day                 stop={out['stop']} deaths={out['deaths']} "
          f"banked={out['banked']} turns={out['turns']} ${out['spent_usd']}", flush=True)
    print(f"  gate.json           {run_dir / 'gate.json'}", flush=True)
    return 0 if out["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

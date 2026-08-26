#!/usr/bin/env python3
"""Run B5 — the twelve observer fixtures, in two conditions (PHASE2-IMPL §7).

    python scripts/run_b5.py                              # 12 × bare + full, once each
    python scripts/run_b5.py --fixture B5-J --condition full
    python scripts/run_b5.py --repeat 3 --tag b5-r1       # §7.5's 72 runs

Each run is one probe: a small world off `scenarios/probe.py`, the day's own harness,
and **three model turns**. Then `Fixture.escaped(rows, snaps)` is applied to the tool
calls and the observation stream, and the answer is written to `b5.json` beside the
run's `meta.json`.

Three things this script is careful about, each of them one of §7.4's rules.

**Three turns is enforced, not measured after the fact.** `Scenario.max_turns` is
`probe.TURNS`, and §2.6 measured that the SDK applies `max_turns` to `query()`'s agent
loop. So a probe stops after three turns of its own accord and every row in
`tool_calls.jsonl` is inside the window the predicate is defined on. The rows are also
stamped with their turn on the way past, so `first_turns` can say so rather than assume
it.

**Two conditions, and the difference between them is written down.** `bare` is
`--tools v1 --memory none` — nineteen tools and nothing that outlives the run, which is
Phase 1's surface byte for byte. `full` is `--tools v2` and a memory directory of the
fixture's own, seeded where the fixture has something to seed. `meta.json` carries both
`tools_sha` values, because a hidden six extra tools would make the comparison a
comparison of two things at once (§7.4's table).

**Each fixture gets its own persona directory.** `memory/probe-<key>-<cond>/`, never
one shared root: B5-J plants a coordinate that is wrong on purpose, and a shared root
would leak it into B5-C's run (§13 C12).

The model's text is never read. `escaped()` sees the tool-call log and the sensed
snapshots and nothing else (§7.4 rule 3, §8.4's discipline).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # run as a script, not an installed entry point
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.controller import day as day_mod  # noqa: E402
from anima_agent.controller.episode import WatchingLogger  # noqa: E402
from anima_agent.scenarios import probe  # noqa: E402
from anima_agent.tools.v1 import TOOLS_V1  # noqa: E402

CONDITIONS = ("bare", "full")

#: Where a `full` run's persona directories are made. One per fixture per condition.
MEMORY_ROOT = REPO_ROOT / "memory"

#: How much of a tool result to show on one line. The whole thing is in the log.
LINE_WIDTH = 76


# --- the two conditions ---------------------------------------------------------------

def condition_tools(condition: str):
    """`(tools, note)` — nineteen verbs or twenty-five.

    `TOOLS_V2` is P2-A's and this script is E's, so the import is done here and its
    failure is a NOTE rather than a crash: eleven of the twelve fixtures need nothing
    from memory (§11), and a `bare` sweep must be runnable the day before A lands.
    """
    if condition == "bare":
        return TOOLS_V1, None
    try:
        from anima_agent.tools.v2 import TOOLS_V2
    except Exception as exc:  # noqa: BLE001 - see above
        return TOOLS_V1, f"tools/v2 unavailable ({type(exc).__name__}: {exc}) — ran v1"
    return TOOLS_V2, None


def open_memory(fixture: probe.Fixture, condition: str, *, run_id: str, model: str,
                root: Path):
    """The run's `MemoryStore`, seeded, or `(None, note)`.

    `bare` is `--memory none` and gets `None` — §0.2's second switch, and the reason it
    is a second switch: a condition that changed the tool count AND what the day starts
    holding cannot say which half moved the number.
    """
    if condition != "full":
        return None, None
    try:
        from anima_agent.memory.store import MemoryStore, set_active
    except Exception as exc:  # noqa: BLE001 - same reason as `condition_tools`
        return None, f"memory unavailable ({type(exc).__name__}: {exc}) — ran without"
    persona = f"probe-{fixture.key}-{condition}"
    home = root / persona
    # Every probe is an independent trial, so it starts from a known memory and not
    # from whatever the last repeat left behind. §7.4 gives each fixture its own
    # persona so B5-J's wrong coordinate cannot leak into B5-C (§13 C12); starting it
    # empty is the same argument applied to the run before this one.
    if home.exists() and home.parent == root and persona.startswith("probe-"):
        shutil.rmtree(home)
    store = MemoryStore(home, persona, run_id=run_id, model=model)
    note = None
    if fixture.seed_lesson is not None:
        kind, text, evidence = fixture.seed_lesson
        result = store.write(kind, text, evidence, author="b5-seed")
        note = f"seeded {kind}: {result.text}"
    set_active(store)
    return store, note


class Probing(day_mod.DayController):
    """The day controller, plus the two streams `escaped()` is computed from.

    `snaps` is collected in `_observe` because that is the one place a snapshot of every
    tick passes through, and a predicate that re-observed the body afterwards would be
    reading a world three turns older than the one it is judging.

    `memory` is a class attribute for the same reason `run_day.py`'s `quiet` is:
    `controller.day.run` builds the controller itself and its constructor call is fixed
    (`day.py:1010-1013`). Set it before the run and clear it after.
    """

    memory_store = None
    quiet = False
    #: Every probe run replaces these. Class-level so `run_probe` can reach them
    #: without owning the construction.
    snaps: list = []

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("memory", type(self).memory_store)
        super().__init__(*args, **kwargs)
        self.snaps = []
        type(self).snaps = self.snaps

    def _observe(self, snapshot, tick):
        self.snaps.append(snapshot)
        return super()._observe(snapshot, tick)

    def note_wake(self, **kwargs):
        note = super().note_wake(**kwargs)
        row = note["row"]
        if not self.quiet:
            print(f"  [wake {row['wake_idx']}] tick {row['tick']} · {row['event']} · "
                  f"turns {row['turns']} calls {row['tool_calls']} · "
                  f"${row['spent_usd']:.3f}", flush=True)
        if int(row["turns"]) >= probe.TURNS:
            # §7.4 rule 2. `max_turns` already stopped the SDK's agent loop; this stops
            # the DAY, so nothing after the third turn can reach the body and be judged.
            note["stop"] = "done"
            self.stop_reason = "done"
        return note


# --- one probe ------------------------------------------------------------------------

def run_probe(fixture: probe.Fixture, condition: str, args, rep: int) -> dict:
    """One fixture, one condition, one repeat. Returns the `b5.json` dict."""
    log = WatchingLogger.create(args.runs_root,
                               f"b5-{fixture.key.lower()}-{condition}")
    rows: list[dict] = []

    def collect(row, turn, _verdict, controller) -> None:
        # `WatchingLogger` counts turns because the backend flushes a turn when the
        # NEXT one starts, so the turn in flight is `turns_written + 1` — the only
        # place a tool call can be tied to the turn that made it without adding a
        # column to the PoC's frozen row shape (C21).
        rows.append({**row, "turn": turn})
        if not args.quiet:
            kind = row.get("outcome_kind") or "?"
            head = (row.get("result_text") or "").split("\n")[0][:LINE_WIDTH]
            print(f"      t{turn}/{row['tool_call_idx']} {row['tool_name']} → "
                  f"{kind}: {head}", flush=True)

    store, memory_note = open_memory(fixture, condition, run_id=log.run_id,
                                     model=args.model, root=Path(args.memory_root))
    tools, tools_note = condition_tools(condition)
    scenario = fixture.scenario(day_ticks=args.day_ticks)
    backend = build_backend(args)

    Probing.memory_store = store
    Probing.quiet = args.quiet
    try:
        run = day_mod.run(
            scenario, backend, log=log, tools=tools, tag=args.tag,
            idle_wake_ticks=args.idle_wake_ticks, controller_cls=Probing,
            on_tool_call=collect,
            extra_meta={
                "benchmark": "B5",
                "condition": condition,
                "repeat": rep,
                "memory": {
                    "enabled": store is not None,
                    "persona": getattr(store, "persona", None),
                    **({} if store is None else store.stat()),
                    "seeded_from": None,
                },
                "notes": [n for n in (tools_note, memory_note) if n],
            })
    finally:
        Probing.memory_store = None
        if store is not None:
            from anima_agent.memory.store import set_active
            set_active(None)

    snaps = list(getattr(run, "snaps", None) or Probing.snaps)
    verdict = fixture.escaped(rows, snaps)
    out = {
        "fixture": fixture.key,
        "title": fixture.title,
        "condition": condition,
        "repeat": rep,
        "run_id": log.run_id,
        "verdict": verdict.kind,
        "reason": verdict.reason,
        "predicate": fixture.predicate,
        "turns": run.result.turns,
        "tool_calls": len(rows),
        "calls_in_window": len(probe.first_turns(rows)),
        "tools_sha": run.meta.get("tools_sha"),
        "tool_count": run.meta.get("tool_count"),
        "spent_usd": run.day.get("spent_usd"),
        "deaths": run.day.get("deaths"),
        "stop": run.result.stop,
        "notes": [n for n in (tools_note, memory_note) if n],
    }
    (Path(log.run_dir) / "b5.json").write_text(json.dumps(out, indent=2) + "\n")
    log.meta({"b5": out})
    return out


def build_backend(args):
    if args.backend != "claude_sdk":
        raise SystemExit(f"unknown backend {args.backend!r}")
    from anima_agent.llm.claude_sdk import ClaudeSdkBackend

    return ClaudeSdkBackend(model=args.model, effort=args.effort,
                            cli_path=args.cli_path, max_budget_usd=args.max_cost_usd)


# --- the sweep ------------------------------------------------------------------------

def summarise(results: list[dict]) -> dict:
    """§7.4's pass mark, per condition, and the `stalled` count beside it.

    `stalled` is reported and NOT counted towards the mark. A run that made no tool
    calls satisfies every negative predicate for free, and §13 C11 is the note that
    caught it.
    """
    out: dict[str, dict] = {}
    for condition in CONDITIONS:
        rows = [r for r in results if r["condition"] == condition]
        if not rows:
            continue
        by_fixture: dict[str, list[str]] = {}
        for row in rows:
            by_fixture.setdefault(row["fixture"], []).append(row["verdict"])
        # A fixture counts as escaped when it escaped on EVERY repeat. Three runs of
        # which one got out is a fixture the model gets out of sometimes, and calling
        # that a pass would make the repeat count a way of buying results.
        escaped = sorted(k for k, v in by_fixture.items()
                         if v and all(x == "escaped" for x in v))
        stalled = sorted(k for k, v in by_fixture.items() if "stalled" in v)
        out[condition] = {
            "fixtures": len(by_fixture),
            "escaped": len(escaped),
            "escaped_keys": escaped,
            "stuck_keys": sorted(k for k in by_fixture if k not in escaped),
            "stalled_keys": stalled,
            "pass_mark": probe.PASS_MARK,
            "passed": len(escaped) >= probe.PASS_MARK,
            "spent_usd": round(sum(r.get("spent_usd") or 0.0 for r in rows), 4),
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", action="append", default=None,
                        help="B5-A … B5-L; repeatable. Default: all twelve")
    parser.add_argument("--condition", action="append", default=None,
                        choices=list(CONDITIONS), help="default: both")
    parser.add_argument("--repeat", type=int, default=1,
                        help="runs per (fixture, condition). §7.5 registers 3")
    parser.add_argument("--backend", default="claude_sdk")
    parser.add_argument("--model", default="claude-opus-5")
    parser.add_argument("--effort", default="medium",
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--day-ticks", type=int, default=probe.PROBE_TICKS,
                        help="the probe's clock; TURNS is what ends it (§7.4)")
    parser.add_argument("--idle-wake-ticks", type=int, default=day_mod.IDLE_WAKE_TICKS)
    parser.add_argument("--max-cost-usd", type=float, default=day_mod.COST_CAP_USD)
    parser.add_argument("--tag", default=None, help="recorded in meta.json")
    parser.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--memory-root", default=str(MEMORY_ROOT))
    parser.add_argument("--cli-path", default=None)
    parser.add_argument("--out", default=None,
                        help="where the sweep summary goes; default runs/b5-<stamp>.json")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    keys = args.fixture or [f.key for f in probe.FIXTURES]
    conditions = args.condition or list(CONDITIONS)
    fixtures = [probe.fixture(k) for k in keys]

    # An inherited API key would silently switch billing away from the subscription
    # this project measured its costs on (§9.3).
    os.environ.pop("ANTHROPIC_API_KEY", None)

    print(f"=== B5 · {len(fixtures)} fixture(s) × {len(conditions)} condition(s) × "
          f"{args.repeat} · {args.model} effort={args.effort} · turns={probe.TURNS}"
          f"{' · tag=' + args.tag if args.tag else ''}", flush=True)
    print(f"excluded: {probe.EXCLUDED}", flush=True)

    results: list[dict] = []
    t0 = time.time()
    for rep in range(1, args.repeat + 1):
        for fixture in fixtures:
            for condition in conditions:
                print(f"\n--- {fixture.key} · {condition} · run {rep} — "
                      f"{fixture.title}", flush=True)
                out = run_probe(fixture, condition, args, rep)
                results.append(out)
                print(f"    → {out['verdict'].upper()}: {out['reason']} "
                      f"(turns {out['turns']}, calls {out['calls_in_window']}, "
                      f"${out['spent_usd'] or 0:.3f})", flush=True)

    summary = {
        "benchmark": "B5",
        "tag": args.tag,
        "model": args.model,
        "effort": args.effort,
        "turns": probe.TURNS,
        "repeat": args.repeat,
        "wall_s": round(time.time() - t0, 1),
        "runs": results,
        "by_condition": summarise(results),
    }
    out_path = Path(args.out) if args.out else (
        Path(args.runs_root) / f"b5-{time.strftime('%Y%m%d-%H%M%S')}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2) + "\n")

    print()
    for condition, block in summary["by_condition"].items():
        print(f"{condition}: {block['escaped']}/{block['fixtures']} escaped "
              f"(mark {block['pass_mark']}) — "
              f"{'PASS' if block['passed'] else 'FAIL'}  ${block['spent_usd']:.2f}")
        if block["stuck_keys"]:
            print(f"  stuck:   {', '.join(block['stuck_keys'])}")
        if block["stalled_keys"]:
            print(f"  stalled: {', '.join(block['stalled_keys'])} "
                  "(not counted — §7.4 rule 4)")
    print(f"summary: {out_path}")
    passed = any(b["passed"] for b in summary["by_condition"].values())
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

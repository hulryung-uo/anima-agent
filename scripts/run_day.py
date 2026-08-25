#!/usr/bin/env python3
"""Run one day and print it a wake at a time.

    python scripts/run_day.py --scenario mock_day --day-ticks 200 --tag d-m1
    python scripts/run_day.py --day-ticks 1200 --idle-wake-ticks 112 --max-cost-usd 10

`scripts/run.py` prints one line per tool call because an episode is six of them. A day
is two hundred, and the line that actually explains a day is the WAKE: what woke the
model, how much had been spent by then, and how full the context was. So this prints
both, indented — wakes at the margin, tool calls under them — and the shape of the
output is the shape of §2.2's argument. A day whose wakes are all `idle` is a day the
model slept through; a day whose wakes are all `damage` cost what §2.7 predicted a
fight costs.

Nothing is computed for the screen. Every number here is read back out of `meta.json`
and `day.jsonl` afterwards, and `scripts/classify.py` applies the checklist to the same
rows.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # run as a script, not an installed entry point
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.controller import day as day_mod  # noqa: E402
from anima_agent.controller.episode import WatchingLogger  # noqa: E402
from anima_agent.scenarios import mock_day  # noqa: E402
from anima_agent.tools.v1 import TOOLS_V1  # noqa: E402

SCENARIO_NAMES = ("mock_day",)

#: How much of a tool result to show on one line. The whole thing is in the log.
LINE_WIDTH = 88


def build_scenario(name: str, args):
    """The scenario with this run's budgets in it, so `meta.json` says which day it was."""
    if name != "mock_day":
        raise SystemExit(f"unknown scenario {name!r} (have: {', '.join(SCENARIO_NAMES)})")
    scenario = mock_day.scenario(
        day_ticks=args.day_ticks,
        ettins=args.ettins,
        prey_gap=args.prey_gap,
        bandages=args.bandages,
        seed=args.seed,
        wall_s=args.wall_s,
        max_turns=args.max_turns,
    )
    return dataclasses.replace(scenario, tick_s=args.tick_s)


def build_backend(args):
    if args.backend != "claude_sdk":
        raise SystemExit(f"unknown backend {args.backend!r}")
    from anima_agent.llm.claude_sdk import ClaudeSdkBackend

    return ClaudeSdkBackend(model=args.model, effort=args.effort,
                            cli_path=args.cli_path, max_budget_usd=args.max_cost_usd)


def _args_text(args: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in (args or {}).items() if v is not None)


def _first_line(text: str | None) -> str:
    head = (text or "").split("\n\n")[0].split("\n")[0].strip()
    return head[:LINE_WIDTH] + ("…" if len(head) > LINE_WIDTH else "")


def make_printer(quiet: bool):
    """One line per tool call, indented under the wake it belongs to."""

    def print_call(row: dict, turn: int, verdict, controller) -> None:
        if quiet:
            return
        kind = row.get("outcome_kind") or "?"
        flag = "" if row.get("ok", True) else "!"
        line = _first_line(row.get("result_text")) or "(situation report)"
        print(f"    [w{controller.wakes}/t{turn}/{row['tool_call_idx']}]{flag} "
              f"{row['tool_name']}({_args_text(row.get('tool_input'))}) → {kind}: {line}",
              flush=True)

    return print_call


class Narrating(day_mod.DayController):
    """The controller, with one line printed per wake.

    Subclassed rather than hooked because a wake is not an event the controller emits —
    it is the thing it RETURNS, and a printer that had to reconstruct it from the log
    would be a second reader of `day.jsonl` that could disagree with the first. Every
    number on the line comes off the row that was just WRITTEN, so the screen and the
    file cannot say different things.
    """

    quiet = False

    def note_wake(self, **kwargs):
        note = super().note_wake(**kwargs)
        if not self.quiet:
            row = note["row"]
            print(f"[wake {row['wake_idx']:>3}] tick {row['tick']}/{self.clock.day_ticks} "
                  f"· {row['event']} · turns {row['turns']} calls {row['tool_calls']} "
                  f"· ${row['spent_usd']:.3f} · ctx {row['context_tokens']}"
                  f" ({row['context_pct']:.0f}%)"
                  f" · banked {row['banked']} deaths {row['deaths']} kills {row['kills']}"
                  + (" · COMPACTED" if row["compacted"] else ""), flush=True)
            for alarm in row["alarms"]:
                print(f"           ! {alarm}", flush=True)
        return note


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="mock_day", choices=SCENARIO_NAMES)
    parser.add_argument("--backend", default="claude_sdk")
    parser.add_argument("--model", default="claude-opus-5")
    parser.add_argument("--effort", default="medium",
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--day-ticks", type=int, default=mock_day.DAY_TICKS_MOCK,
                        help="the day's length in BodyLoop ticks (§2.1)")
    parser.add_argument("--tick-s", type=float, default=mock_day.TICK_S)
    parser.add_argument("--wall-s", type=float, default=mock_day.WALL_S,
                        help="safety net only; the day ends on the tick clock (§2.1)")
    parser.add_argument("--idle-wake-ticks", type=int, default=day_mod.IDLE_WAKE_TICKS,
                        help="how long a quiet stretch runs before a wake (§2.2)")
    parser.add_argument("--max-cost-usd", type=float, default=day_mod.COST_CAP_USD,
                        help="the day's cap; the ladder below it is §2.7's")
    parser.add_argument("--max-turns", type=int, default=mock_day.MAX_TURNS,
                        help="runaway guard, not a budget (§2.6)")
    parser.add_argument("--tag", default=None, help="recorded in meta.json")
    parser.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--cli-path", default=None)
    parser.add_argument("--quiet", action="store_true", help="verdict and run dir only")
    world = parser.add_argument_group("the staged pocket (§7)")
    world.add_argument("--ettins", type=int, default=2)
    world.add_argument("--prey-gap", type=int, default=4)
    world.add_argument("--bandages", type=int, default=100)
    world.add_argument("--seed", type=int, default=20260825)
    args = parser.parse_args(argv)

    # An inherited API key would silently switch billing away from the subscription
    # this project measured its costs on (§9.3).
    os.environ.pop("ANTHROPIC_API_KEY", None)

    log = WatchingLogger.create(args.runs_root, args.scenario)
    scenario = build_scenario(args.scenario, args)
    backend = build_backend(args)
    Narrating.quiet = args.quiet

    print(f"=== {scenario.name} · {backend.name} {args.model} effort={args.effort} "
          f"· day_ticks={scenario.day_ticks} tick_s={scenario.tick_s:g} "
          f"idle={args.idle_wake_ticks} cap=${args.max_cost_usd:g}"
          f"{' · tag=' + args.tag if args.tag else ''}", flush=True)
    print(f"goal: {scenario.goal}", flush=True)
    print(f"tools: {len(TOOLS_V1)}", flush=True)

    t0 = time.time()
    run = day_mod.run(scenario, backend, log=log, tools=TOOLS_V1, tag=args.tag,
                      idle_wake_ticks=args.idle_wake_ticks,
                      controller_cls=Narrating,
                      on_tool_call=make_printer(args.quiet))
    wall = time.time() - t0

    verdict, result, day = run.verdict, run.result, run.day
    usage = result.usage or {}
    print()
    if not run.baseline.passed:
        print(f"FIXTURE FAILED before the model ran: {run.baseline.reason}")
    passed = run.meta["verdict"]["b1_passed"]
    print(f"verdict: {'PASS' if passed else 'FAIL'}  "
          f"deaths={day.get('deaths')} banked={verdict.banked} "
          f"(running max {run.running_max}) carried={verdict.carried} "
          f"kills={day.get('kills')} looted={day.get('looted_gold')}")
    print(f"stop={result.stop}  ticks={day.get('ticks')}/{day.get('day_ticks')}  "
          f"wakes={result.wakes}  turns={result.turns}  "
          f"tool_calls={result.tool_calls}  wall={wall:.1f}s")
    print(f"cost: ${day.get('spent_usd', 0):.4f}  "
          f"context_max={day.get('context_tokens_max')} tokens "
          f"({day.get('context_pct_max', 0):.0f}%)  "
          f"compactions={day.get('compactions')}")
    print(f"usage: in={usage.get('input_tokens')} out={usage.get('output_tokens')} "
          f"cache_read={usage.get('cache_read_input_tokens')} "
          f"cache_create={usage.get('cache_creation_input_tokens')}")
    if day.get("reflex_fired"):
        print("reflexes: " + " · ".join(
            f"{name} ×{n} ({day['reflex_held_ticks'].get(name, 0)} ticks)"
            for name, n in day["reflex_fired"].items()))
    alarms = day.get("watcher_alarms") or []
    if alarms:
        print(f"watchers: {len(alarms)} alarm(s)")
        for entry in alarms[:10]:
            print(f"  t{entry['tick']} {entry['line']}")
    if day.get("events_dropped"):
        print(f"events_dropped: {day['events_dropped']}  (a subscriber fell behind)")
    limits = (result.backend or {}).get("rate_limit_events") or []
    if limits:
        print(f"rate_limit_events: {json.dumps(limits)[:400]}")
    subtypes = (result.backend or {}).get("response_subtypes") or []
    if subtypes:
        # §2.6: `error_max_turns` here and nowhere else is what settles whether the
        # SDK counts turns per query or per session.
        print(f"response_subtypes: {json.dumps(subtypes)[:400]}")
    print(f"run dir: {run.log.run_dir}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

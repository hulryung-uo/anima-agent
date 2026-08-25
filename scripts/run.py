#!/usr/bin/env python3
"""Run one episode and print what happened, a tool call at a time.

    python scripts/run.py --scenario mock_bank --backend claude_sdk \
        --model claude-opus-5 --effort medium --max-turns 30 --wall-s 600 --tag m1

The live output exists because an episode is otherwise a black box for several
minutes and then a verdict, and "it failed" is not a finding. One line per tool call —
which turn it belonged to, what was asked for, what came back, and what the world was
worth afterwards — is enough to watch a trip go wrong in real time and know roughly
where, before anybody opens the log.

Everything printed here is read back out of the run directory afterwards; nothing is
computed for the screen alone. `scripts/classify.py` applies §12's checklist to the
same rows, and `scripts/replay.py` re-applies them to a fresh world.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # run as a script, not an installed entry point
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.controller import episode as episode_mod  # noqa: E402
from anima_agent.judge import Verdict  # noqa: E402
from anima_agent.scenarios.base import Scenario  # noqa: E402
from anima_agent.scenarios.mock_bank import MOCK_BANK  # noqa: E402

SCENARIOS: dict[str, Scenario] = {"mock_bank": MOCK_BANK}

#: How much of a tool result to show on one line. The whole thing is in the log; the
#: screen wants the sentence that says what happened.
LINE_WIDTH = 96


def build_scenario(name: str, args) -> Scenario:
    """The scenario, with the run's own budgets substituted in.

    `max_turns` and `wall_s` are properties of the *run*, not of the world, so a bake-off
    that varies them is still running scenario M and the log says which budget it had.
    """
    import dataclasses

    scenario = SCENARIOS[name]
    changes = {}
    if args.max_turns is not None:
        changes["max_turns"] = args.max_turns
    if args.wall_s is not None:
        changes["wall_s"] = args.wall_s
    return dataclasses.replace(scenario, **changes) if changes else scenario


def build_backend(args):
    if args.backend != "claude_sdk":
        raise SystemExit(f"unknown backend {args.backend!r}")
    from anima_agent.llm.claude_sdk import ClaudeSdkBackend

    return ClaudeSdkBackend(model=args.model, effort=args.effort,
                            cli_path=args.cli_path, max_budget_usd=args.max_budget_usd)


def _args_text(args: dict) -> str:
    """`{"x": 118, "y": 104}` -> `x=118 y=104`, nulls dropped (they mean "omitted")."""
    return " ".join(f"{k}={v}" for k, v in (args or {}).items() if v is not None)


def _first_line(text: str | None) -> str:
    """The tool's own sentence — the report below it is not for the screen."""
    head = (text or "").split("\n\n")[0].split("\n")[0].strip()
    return head[:LINE_WIDTH] + ("…" if len(head) > LINE_WIDTH else "")


def print_call(row: dict, turn: int, verdict: Verdict) -> None:
    kind = row.get("outcome_kind") or "?"
    # `!` only for a call the harness itself refused — a wall or a bounce is news,
    # not an error, and marking those would teach the reader the wrong alarm (§7).
    flag = "" if row.get("ok", True) else "!"
    line = _first_line(row.get("result_text")) or "(situation report)"
    print(f"[t{turn}/{row['tool_call_idx']}]{flag} "
          f"{row['tool_name']}({_args_text(row.get('tool_input'))}) → {kind}: {line}  "
          f"judge={verdict.banked}/{verdict.carried}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="mock_bank", choices=sorted(SCENARIOS))
    parser.add_argument("--backend", default="claude_sdk")
    parser.add_argument("--model", default="claude-opus-5")
    parser.add_argument("--effort", default="medium",
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--max-turns", type=int, default=None)
    parser.add_argument("--wall-s", type=float, default=None)
    parser.add_argument("--tag", default=None, help="bake-off tag, recorded in meta.json")
    parser.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--cli-path", default=None)
    parser.add_argument("--max-budget-usd", type=float, default=5.0)
    parser.add_argument("--quiet", action="store_true", help="verdict and run dir only")
    args = parser.parse_args(argv)

    # An inherited API key would silently switch billing away from the subscription
    # this project measured its costs on (§9.3).
    os.environ.pop("ANTHROPIC_API_KEY", None)

    scenario = build_scenario(args.scenario, args)
    backend = build_backend(args)

    print(f"=== {scenario.name} · {backend.name} {args.model} effort={args.effort} "
          f"· max_turns={scenario.max_turns} wall_s={scenario.wall_s:g}"
          f"{' · tag=' + args.tag if args.tag else ''}", flush=True)
    print(f"goal: {scenario.goal}", flush=True)

    t0 = time.time()
    ep = episode_mod.run(
        scenario, backend,
        runs_root=args.runs_root,
        tag=args.tag,
        on_tool_call=None if args.quiet else print_call,
    )
    wall = time.time() - t0

    verdict, result = ep.verdict, ep.result
    usage = result.usage or {}
    print()
    if not ep.baseline.passed:
        print(f"FIXTURE FAILED before the model ran: {ep.baseline.reason}")
    print(f"verdict: {'PASS' if verdict.passed else 'FAIL'}  "
          f"banked={verdict.banked} carried={verdict.carried} "
          f"box={verdict.box and f'0x{verdict.box:08X}'} "
          f"running_max={ep.running_max}"
          f"{'' if verdict.passed else '  (' + verdict.reason + ')'}")
    print(f"stop={result.stop}  turns={result.turns}  tool_calls={result.tool_calls}  "
          f"wall={wall:.1f}s")
    print(f"usage: in={usage.get('input_tokens')} out={usage.get('output_tokens')} "
          f"cache_read={usage.get('cache_read_input_tokens')} "
          f"cache_create={usage.get('cache_creation_input_tokens')} "
          f"cost_usd={(result.backend or {}).get('total_cost_usd')}")
    denials = (result.backend or {}).get("permission_denials")
    if denials:
        print(f"permission_denials: {json.dumps(denials)[:400]}")
    limits = (result.backend or {}).get("rate_limit_events") or []
    if limits:
        print(f"rate_limit_events: {json.dumps(limits)[:400]}")
    print(f"run dir: {ep.log.run_dir}")
    return 0 if verdict.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

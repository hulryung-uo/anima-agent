#!/usr/bin/env python3
"""Run one episode and print what happened, a tool call at a time.

    python scripts/run.py --scenario mock_bank --backend claude_sdk \
        --model claude-opus-5 --effort medium --max-turns 30 --wall-s 600 --tag m1
    python scripts/run.py --scenario mock_bank --exclude-tools say --tag p-m1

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
from anima_agent.controller.episode import WatchingLogger  # noqa: E402
from anima_agent.judge import Verdict  # noqa: E402
from anima_agent.scenarios import shard_bank  # noqa: E402
from anima_agent.scenarios.base import Scenario  # noqa: E402
from anima_agent.scenarios.mock_bank import MOCK_BANK  # noqa: E402
from anima_agent.tools.v0 import TOOLS_V0  # noqa: E402

SCENARIO_NAMES = ("mock_bank", "shard_bank")

#: How much of a tool result to show on one line. The whole thing is in the log; the
#: screen wants the sentence that says what happened.
LINE_WIDTH = 96


def _names(csv: str | None) -> list[str]:
    """`"say, wait"` -> `["say", "wait"]`. Empty and whitespace-only entries dropped."""
    return [n.strip() for n in (csv or "").split(",") if n.strip()]


def select_tools(all_tools, include: str | None = None, exclude: str | None = None):
    """The subset of the vocabulary this run exposes, in `TOOLS_V0` order.

    Withholding a tool is an *experiment*, not a configuration: an episode run without
    `say` is asking a different question than one run with it, and the answer is only
    readable if every part of the harness agrees on which question was asked. So this
    returns the one list that `scripts/run.py` then hands to the controller, and the
    controller hands the same object to the runner's exposure gate, to `tools.json`, and
    to the backend that builds `allowed_tools` from it — nothing recomputes the subset
    from a flag a second time.

    A name that is not a tool is a typo that would otherwise silently expose everything,
    so it exits rather than being ignored. `--tools` is applied first, then
    `--exclude-tools`, and an empty result is refused.
    """
    known = {spec.name: spec for spec in all_tools}
    wanted = _names(include) if include else list(known)
    dropped = _names(exclude)
    unknown = [n for n in wanted + dropped if n not in known]
    if unknown:
        raise SystemExit(
            f"unknown tool(s): {', '.join(sorted(set(unknown)))}  "
            f"(have: {', '.join(known)})")
    keep = set(wanted) - set(dropped)
    chosen = tuple(spec for spec in all_tools if spec.name in keep)
    if not chosen:
        raise SystemExit("--tools/--exclude-tools left no tools to expose")
    return chosen


def build_scenario(name: str, args, run_dir=None) -> Scenario:
    """The scenario, with the run's own budgets substituted in.

    `max_turns` and `wall_s` are properties of the *run*, not of the world, so a bake-off
    that varies them is still running the same scenario and the log says which budget it
    had.

    Scenario S needs `run_dir` up front: staging spawns two bridge subprocesses and both
    of their stderr logs belong in the run directory, so the logger has to exist before
    the world does (§D23 — an undrained stderr pipe deadlocks the bridge).
    """
    import dataclasses

    if name == "shard_bank":
        extra = {}
        if args.start_x is not None and args.start_y is not None:
            # Moving the start tile changes what the episode is a test OF — at more
            # than twelve tiles the banker stops answering speech — so it is an
            # argument rather than a default, and the run record carries it.
            extra["start"] = (args.start_x, args.start_y)
        scenario = shard_bank.scenario(
            run_dir=run_dir, host=args.host, port=args.port,
            bridge=args.bridge, data_dir=args.data_dir,
            gold=args.gold, suffix=args.suffix, **extra)
    else:
        scenario = MOCK_BANK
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
    parser.add_argument("--scenario", default="mock_bank", choices=SCENARIO_NAMES)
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
    parser.add_argument("--tools", default=None,
                        help="comma-separated: expose ONLY these tools")
    parser.add_argument("--exclude-tools", default=None,
                        help="comma-separated: withhold these tools "
                             "(e.g. --exclude-tools say forces the popup route)")
    live = parser.add_argument_group("shard_bank only")
    live.add_argument("--host", default="127.0.0.1")
    live.add_argument("--port", type=int, default=2594)
    live.add_argument("--bridge", default=None, help="path to the anima-agent binary")
    live.add_argument("--data-dir", default=None, help="UO client data (map/speech/cliloc)")
    live.add_argument("--gold", type=int, default=100, help="what the GM stages")
    live.add_argument("--suffix", default=None, help="account-name suffix; default is fresh")
    live.add_argument("--start-x", type=int, default=None,
                      help="stage the character here instead of the calibrated tile")
    live.add_argument("--start-y", type=int, default=None)
    args = parser.parse_args(argv)

    # An inherited API key would silently switch billing away from the subscription
    # this project measured its costs on (§9.3).
    os.environ.pop("ANTHROPIC_API_KEY", None)

    # The logger first: scenario S stages into its run directory, so the directory has
    # to exist before the world does.
    log = WatchingLogger.create(args.runs_root, args.scenario)
    scenario = build_scenario(args.scenario, args, run_dir=log.run_dir)
    backend = build_backend(args)
    tools = select_tools(TOOLS_V0, args.tools, args.exclude_tools)
    exposed = {spec.name for spec in tools}
    withheld = [spec.name for spec in TOOLS_V0 if spec.name not in exposed]

    print(f"=== {scenario.name} · {backend.name} {args.model} effort={args.effort} "
          f"· max_turns={scenario.max_turns} wall_s={scenario.wall_s:g}"
          f"{' · tag=' + args.tag if args.tag else ''}", flush=True)
    print(f"goal: {scenario.goal}", flush=True)
    # Printed even when nothing is withheld: "tools: 11" on the runs that had them all
    # is what makes "tools: 10 (withheld: say)" legible as the deliberate difference.
    print(f"tools: {len(tools)}"
          f"{' (withheld: ' + ', '.join(withheld) + ')' if withheld else ''}", flush=True)

    t0 = time.time()
    ep = episode_mod.run(
        scenario, backend,
        log=log,
        tools=tools,
        tag=args.tag,
        extra_meta={"tools_withheld": withheld},
        on_tool_call=None if args.quiet else print_call,
    )
    wall = time.time() - t0

    verdict, result = ep.verdict, ep.result
    usage = result.usage or {}
    print()
    if not ep.baseline.passed:
        print(f"FIXTURE FAILED before the model ran: {ep.baseline.reason}")
    for key in ("account", "banker_serial", "banker_pos", "start_pos", "bridge_restarts"):
        if key in ep.meta:
            print(f"{key}: {ep.meta[key]}")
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

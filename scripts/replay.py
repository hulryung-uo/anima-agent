#!/usr/bin/env python3
"""Re-apply a run's tool calls to a fresh mock world and check the verdict matches.

POC-IMPL §9.4/§11. A run log is only evidence if it is enough to reproduce the run, and
"enough" is a claim that decays quietly: a tool that reads a clock, a stall counter that
depends on real elapsed time, a body that remembers something between episodes, and the
log stops describing what happened. Nothing announces that. This script is what notices.

It takes the `tool_input` column of `tool_calls.jsonl`, replays it in order against a
fresh scenario-M body, and compares the final verdict — and, for a sharper signal, the
per-call `outcome_kind`. The mock is deterministic, so a divergence anywhere is a real
finding: either the harness gained a hidden dependency or the log is not recording
everything a call depends on.

    python scripts/replay.py runs/mock_bank-20260825-141203
    python scripts/replay.py runs/*/          # exits 1 if any run fails to reproduce

A shard run replays against the MOCK, not the shard: the point is the harness, not the
server. A shard run whose verdict the mock cannot reproduce is telling you the trip
depended on something the log does not hold.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # running as a script, not an installed console entry
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.body.loop import BodyLoop  # noqa: E402
from anima_agent.body.sensed import SensedBody  # noqa: E402
from anima_agent.judge import Verdict  # noqa: E402
from anima_agent.scenarios.base import Scenario  # noqa: E402
from anima_agent.scenarios.mock_bank import MOCK_BANK  # noqa: E402
from anima_agent.tools.runner import ToolRunner  # noqa: E402
from anima_agent.tools.v0 import TOOLS_V0, make_report_fn  # noqa: E402


@dataclass
class CallDiff:
    """One tool call whose outcome differed between the record and the replay."""

    index: int
    tool: str
    recorded: str | None
    replayed: str | None

    def __str__(self) -> str:
        return (f"  #{self.index} {self.tool}: recorded {self.recorded!r}, "
                f"replayed {self.replayed!r}")


@dataclass
class ReplayResult:
    run_id: str
    calls: int
    recorded: Verdict | None
    replayed: Verdict
    diffs: list[CallDiff] = field(default_factory=list)

    @property
    def verdict_matches(self) -> bool:
        """The clause that decides the exit code: same pass/fail, same amount banked.

        A run with no recorded verdict (no judge was wired) still replays — there is
        just nothing to compare, and claiming a match would be inventing one.
        """
        if self.recorded is None:
            return True
        return (self.recorded.passed == self.replayed.passed
                and self.recorded.banked == self.replayed.banked)

    @property
    def ok(self) -> bool:
        return self.verdict_matches and not self.diffs

    def summary(self) -> str:
        head = (f"{self.run_id}: {self.calls} calls, "
                f"replay banked={self.replayed.banked} carried={self.replayed.carried} "
                f"passed={self.replayed.passed}")
        if self.recorded is not None:
            head += (f" | recorded banked={self.recorded.banked} "
                     f"passed={self.recorded.passed}")
        lines = [head]
        if not self.verdict_matches:
            lines.append("  VERDICT MISMATCH — the log does not reproduce this run")
        if self.diffs:
            lines.append(f"  {len(self.diffs)} call(s) diverged:")
            lines += [str(d) for d in self.diffs]
        return "\n".join(lines)


def read_calls(run_dir: Path) -> list[dict[str, Any]]:
    """The `tool_calls.jsonl` rows, in order. Missing file = no calls, not an error."""
    path = run_dir / "tool_calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def recorded_verdict(rows: list[dict[str, Any]]) -> Verdict | None:
    """The last row that actually carries a judgement.

    The LAST rather than the maximum: `verdict_matches` is about reproducing the run's
    ending. The running maximum is a separate signal the controller records (§10.1), and
    conflating them would let a run that banked and then bounced look reproducible.
    """
    for row in reversed(rows):
        if row.get("judge_passed_after") is not None:
            return Verdict(passed=bool(row["judge_passed_after"]),
                           banked=int(row.get("judge_value_after") or 0),
                           carried=-1, box=None, reason="recorded")
    return None


def replay_calls(rows: list[dict[str, Any]], scenario: Scenario = MOCK_BANK,
                 *, tick_s: float = 0.0) -> tuple[Verdict, list[str | None]]:
    """Dispatch every recorded call against a fresh body; return the verdict and kinds.

    `tick_s=0` because a replay is not re-enacting the timing, only the sequence. The
    activities count in ticks, not seconds, so their behaviour is identical — which is
    itself part of what this checks.
    """
    loop = BodyLoop(SensedBody(scenario.make_body(), tick_s=tick_s), tick_s=tick_s)
    loop.start()
    loop.wait_ready(5)
    try:
        runner = ToolRunner(
            loop, TOOLS_V0, None,
            functools.partial(scenario.judge, min_gold=scenario.min_gold),
            make_report_fn(loop))
        kinds: list[str | None] = []
        for row in rows:
            result = runner.dispatch(row.get("tool_name", ""), row.get("tool_input") or {})
            kinds.append(result.outcome.kind if result.outcome is not None else None)
        return scenario.verdict(loop.snapshot().obs), kinds
    finally:
        loop.stop(5)


def replay_run(run_dir: str | Path, scenario: Scenario = MOCK_BANK) -> ReplayResult:
    """Replay one run directory and report whether it reproduced."""
    run_dir = Path(run_dir)
    rows = read_calls(run_dir)
    verdict, kinds = replay_calls(rows, scenario)
    diffs = [
        CallDiff(index=i, tool=row.get("tool_name", "?"),
                 recorded=row.get("outcome_kind"), replayed=kind)
        for i, (row, kind) in enumerate(zip(rows, kinds))
        if row.get("outcome_kind") != kind
    ]
    return ReplayResult(run_id=run_dir.name, calls=len(rows),
                        recorded=recorded_verdict(rows), replayed=verdict, diffs=diffs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path, help="run directories to replay")
    parser.add_argument("--strict-kinds", action="store_true",
                        help="fail on a diverging outcome_kind, not only on the verdict")
    args = parser.parse_args(argv)

    failed = 0
    for run_dir in args.runs:
        if not run_dir.is_dir():
            print(f"error: {run_dir} is not a run directory", file=sys.stderr)
            failed += 1
            continue
        result = replay_run(run_dir)
        print(result.summary())
        if not result.verdict_matches or (args.strict_kinds and result.diffs):
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

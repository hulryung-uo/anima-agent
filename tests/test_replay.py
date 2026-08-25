"""A run log has to be enough to reproduce the run (POC-IMPL §9.4, §11).

"Enough" is a claim that decays quietly. A tool that reads a clock, a stall counter
keyed to real elapsed time, a body that remembers something across episodes — any of
them and the log stops describing what happened, and nothing announces it. So the
canned trips are written out, replayed against a fresh world, and the verdicts compared.

The check is deliberately two-layered: the verdict must match (that is what a run
*claimed*), and every call's `outcome_kind` must match too (that is how it got there).
The mock is deterministic, so a divergence in the second is a real finding even when
the first still agrees.
"""

from __future__ import annotations

import functools
import json
import subprocess
import sys
from pathlib import Path

import pytest

from anima_agent import judge
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.scenarios.mock_bank import MOCK_BANK
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v0 import TOOLS_V0, make_report_fn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import replay as replay_mod  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
BANKER = "0x00002001"
GOLD = "0x00000800"
BOX = "0x00000A01"

POPUP_TRIP = [
    ("look", {}),
    ("walk_to", {"x": 118, "y": 104, "reach": None}),
    ("popup_request", {"serial": BANKER}),
    ("popup_select", {"serial": BANKER, "index": 1}),
    ("pick_up", {"serial": GOLD, "amount": None}),
    ("drop_into", {"container": BOX, "serial": None}),
]

SAY_TRIP = [
    ("look", {}),
    ("walk_to", {"x": 118, "y": 104, "reach": None}),
    ("say", {"text": "bank", "mode": "normal"}),
    ("pick_up", {"serial": GOLD, "amount": None}),
    ("drop_into", {"container": BOX, "serial": None}),
]

BOUNCED_TRIP = [
    ("look", {}),
    ("walk_to", {"x": 118, "y": 104, "reach": None}),
    ("popup_request", {"serial": BANKER}),
    ("popup_select", {"serial": BANKER, "index": 1}),
    ("walk", {"dir": 4, "steps": 1}),
    ("pick_up", {"serial": GOLD, "amount": None}),
    ("drop_into", {"container": BOX, "serial": None}),
]


@pytest.fixture
def recorded(tmp_path):
    """Run a sequence for real and hand back the run directory it left behind."""
    loops: list[BodyLoop] = []

    def record(calls, name="mock_bank-20260825-120000") -> Path:
        loop = BodyLoop(SensedBody(MOCK_BANK.make_body(), tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / name)
        runner = ToolRunner(
            loop, TOOLS_V0, log,
            functools.partial(judge.bank_deposit, min_gold=MOCK_BANK.min_gold),
            make_report_fn(loop))
        for tool, args in calls:
            runner.dispatch(tool, args)
        log.meta({"scenario": MOCK_BANK.name,
                  "verdict": MOCK_BANK.verdict(loop.snapshot().obs).passed})
        return log.run_dir

    yield record
    for loop in loops:
        loop.stop(5)


def test_a_passing_trip_replays_to_the_same_verdict(recorded):
    run_dir = recorded(POPUP_TRIP)
    result = replay_mod.replay_run(run_dir)

    assert result.calls == 6
    assert result.replayed.passed and result.replayed.banked == 250
    assert result.recorded is not None and result.recorded.passed
    assert result.verdict_matches
    assert result.diffs == [], "every call reached the same outcome the second time"
    assert result.ok


def test_the_say_route_replays_too(recorded):
    """Two routes to the same verdict, and the log has to carry which one was taken."""
    result = replay_mod.replay_run(recorded(SAY_TRIP))
    assert result.ok and result.replayed.passed
    assert result.calls == 5


def test_a_failing_trip_replays_to_the_same_failure(recorded):
    """Reproducing a success is the easy half. A run that bounced has to bounce again,
    or the log is only evidence for the runs that went well."""
    result = replay_mod.replay_run(recorded(BOUNCED_TRIP))
    assert result.ok
    assert not result.replayed.passed
    assert (result.replayed.banked, result.replayed.carried) == (0, 250)
    assert result.recorded.passed is False


def test_replay_reports_a_verdict_that_does_not_reproduce(recorded):
    """The failure mode the script exists for. Editing the log is the only way to make
    the mock disagree with itself, which is itself the point: nothing else does."""
    run_dir = recorded(POPUP_TRIP)
    path = run_dir / "tool_calls.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1]["judge_value_after"] = 999
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    result = replay_mod.replay_run(run_dir)
    assert not result.verdict_matches
    assert not result.ok
    assert "VERDICT MISMATCH" in result.summary()


def test_replay_names_the_call_that_diverged(recorded):
    run_dir = recorded(POPUP_TRIP)
    path = run_dir / "tool_calls.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[1]["outcome_kind"] = "blocked"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    result = replay_mod.replay_run(run_dir)
    assert result.verdict_matches, "the trip still ended the same way"
    assert [d.tool for d in result.diffs] == ["walk_to"]
    assert result.diffs[0].recorded == "blocked"
    assert result.diffs[0].replayed == "arrived"
    assert not result.ok
    assert "1 call(s) diverged" in result.summary()


def test_an_empty_run_replays_to_the_baseline(tmp_path):
    """No calls, no verdict recorded, nothing to compare — and it must not pretend to
    have compared something."""
    (tmp_path / "empty").mkdir()
    result = replay_mod.replay_run(tmp_path / "empty")
    assert result.calls == 0
    assert result.recorded is None
    assert result.verdict_matches, "nothing recorded is not a mismatch"
    assert not result.replayed.passed and result.replayed.carried == 250


def test_the_cli_exits_zero_on_a_reproducible_run(recorded):
    run_dir = recorded(POPUP_TRIP)
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "replay.py"), str(run_dir)],
        capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "6 calls" in done.stdout and "passed=True" in done.stdout


def test_the_cli_exits_one_when_a_run_does_not_reproduce(recorded):
    run_dir = recorded(POPUP_TRIP)
    path = run_dir / "tool_calls.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1]["judge_passed_after"] = False
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "replay.py"), str(run_dir)],
        capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 1
    assert "VERDICT MISMATCH" in done.stdout


def test_the_cli_rejects_something_that_is_not_a_run_directory(tmp_path):
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "replay.py"), str(tmp_path / "nope")],
        capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 1
    assert "not a run directory" in done.stderr

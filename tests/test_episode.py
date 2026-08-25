"""run_episode: the order of operations, and what the run directory has to hold.

No model here — a canned backend drives the same `ToolRunner` the SDK drives, so this
file is about the controller's own responsibilities: assert the baseline before anybody
is charged for a turn, judge on every exit path, and write down enough that the run can
be read back after the checkout has moved on.

The one that matters most is the baseline. A world that cannot be failed produces a
`fixture_failed` result and no model call at all, because a bad fixture scored as a
model failure is how a project talks itself out of a result it actually earned (§10.1).
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from anima_agent.controller import episode as episode_mod
from anima_agent.controller.episode import WatchingLogger, run, run_episode
from anima_agent.llm.backend import EpisodeResult
from anima_agent.scenarios import mock_bank
from anima_agent.scenarios.mock_bank import scenario
from anima_agent.tools.v0 import TOOLS_V0

#: Scenario M with the clock taken out. The controller reads `scenario.tick_s` and the
#: activities count in ticks, so this changes how long the test takes and nothing else —
#: at the real 0.2s pump a canned trip is four seconds of sleeping per test.
MOCK_BANK = dataclasses.replace(mock_bank.MOCK_BANK, tick_s=0.0)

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

BOUNCED_TRIP = [
    ("look", {}),
    ("walk_to", {"x": 118, "y": 104, "reach": None}),
    ("popup_request", {"serial": BANKER}),
    ("popup_select", {"serial": BANKER, "index": 1}),
    ("walk", {"dir": 4, "steps": 1}),
    ("pick_up", {"serial": GOLD, "amount": None}),
    ("drop_into", {"container": BOX, "serial": None}),
]


class CannedBackend:
    """Drives a fixed list of tool calls, one per "turn", like the SDK would.

    The turn row is written AFTER the dispatch on purpose: the real backend flushes a
    turn when the next one begins, so at the moment a tool runs its own turn is still
    unwritten. Getting that backwards here would make the live turn numbers agree with
    a test and disagree with every real run.
    """

    name = "canned"

    def __init__(self, calls, stop="done", usage=None) -> None:
        self.calls = calls
        self.stop = stop
        self.usage = usage or {"input_tokens": 100, "output_tokens": 20,
                               "cache_read_input_tokens": 900}
        self.seen_system: str | None = None
        self.seen_goal: str | None = None
        self.seen_tools = None

    def run_episode(self, *, system, goal, tools, runner, max_turns, wall_s, log):
        self.seen_system, self.seen_goal, self.seen_tools = system, goal, list(tools)
        for i, (tool, args) in enumerate(self.calls[:max_turns], start=1):
            result = runner.dispatch(tool, args)
            log.turn({"turn": i, "message_id": f"msg-{i}", "assistant_text": "",
                      "tool_uses": [{"tool_use_id": f"tu-{i}", "name": f"mcp__uo__{tool}",
                                     "input": args, "tool_call_idx": i - 1}],
                      "usage": None, "wall_s": 0.0})
            assert result is not None
        return EpisodeResult(turns=len(self.calls), tool_calls=len(self.calls),
                             stop=self.stop, usage=self.usage,
                             backend={"name": self.name, "model": "canned",
                                      "permission_denials": [],
                                      "rate_limit_events": []})


class DeadBackend:
    """A backend that reports success while the body was actually dead."""

    name = "dead"

    def run_episode(self, *, system, goal, tools, runner, max_turns, wall_s, log):
        runner.loop.dead = True
        return EpisodeResult(turns=1, tool_calls=0, stop="done")


@pytest.fixture
def runs_root(tmp_path):
    return tmp_path / "runs"


# --- the happy path ---------------------------------------------------------------


def test_a_canned_trip_reaches_a_passing_verdict_through_the_controller(runs_root):
    backend = CannedBackend(POPUP_TRIP)
    result, verdict = run_episode(MOCK_BANK, backend, runs_root=runs_root, tag="t")

    assert verdict.passed and verdict.banked == 250 and verdict.carried == 0
    assert result.stop == "done" and result.tool_calls == 6


def test_the_system_prompt_is_rendered_from_the_first_observation(runs_root):
    """§8's `{player_serial}` can only be filled once the body has answered, and the
    rendered text is what gets written down — not the template."""
    backend = CannedBackend(POPUP_TRIP)
    ep = run(MOCK_BANK, backend, runs_root=runs_root)

    assert "You are serial 0x00000001." in backend.seen_system
    assert MOCK_BANK.goal in backend.seen_system
    assert "{player_serial}" not in backend.seen_system
    saved = ep.log.path("system_prompt.txt").read_text()
    assert saved == backend.seen_system


def test_the_goal_is_handed_over_separately_from_the_prompt(runs_root):
    backend = CannedBackend(POPUP_TRIP)
    run(MOCK_BANK, backend, runs_root=runs_root)
    assert backend.seen_goal == MOCK_BANK.goal
    assert [s.name for s in backend.seen_tools] == [s.name for s in TOOLS_V0]


# --- the fixture gate ----------------------------------------------------------------


def test_a_broken_fixture_stops_before_the_model_is_called(runs_root):
    """The model is not called, not charged, and not blamed."""
    called = []

    class Loud(CannedBackend):
        def run_episode(self, **kw):
            called.append(kw)
            raise AssertionError("the backend must not run on a broken fixture")

    empty = dataclasses.replace(scenario(gold=0), tick_s=0.0)
    result, verdict = run_episode(empty, Loud([]), runs_root=runs_root)

    assert called == []
    assert result.stop == "fixture_failed"
    assert result.turns == 0 and result.tool_calls == 0
    assert not verdict.passed


def test_the_fixture_failure_records_why(runs_root):
    ep = run(dataclasses.replace(scenario(gold=0), tick_s=0.0), CannedBackend([]),
             runs_root=runs_root)
    assert ep.meta["baseline"]["passed"] is False
    assert "carrying 0, expected 250" in ep.meta["baseline"]["reason"]
    assert ep.meta["stop"] == "fixture_failed"
    assert not ep.log.path("system_prompt.txt").exists(), "no prompt was ever rendered"


# --- judging every exit path ------------------------------------------------------------


@pytest.mark.parametrize("stop", ["max_turns", "wall_clock", "error", "interrupted"])
def test_the_verdict_is_taken_however_the_episode_ended(runs_root, stop):
    """"Did the gold end up in the box" is a question about the world, not about how
    the conversation stopped (§10.1)."""
    ep = run(MOCK_BANK, CannedBackend(POPUP_TRIP, stop=stop), runs_root=runs_root)
    assert ep.result.stop == stop
    assert ep.verdict.passed, "the trip finished even though the stream did not"


def test_a_dead_body_is_not_reported_as_a_finished_episode(runs_root):
    """A backend that says `done` while the body died is describing a conversation, not
    a result. The stop reason has to say which one this was."""
    ep = run(MOCK_BANK, DeadBackend(), runs_root=runs_root)
    assert ep.result.stop == "body_error"
    assert ep.meta["loop_dead"] is True


def test_a_failed_trip_records_the_running_maximum(runs_root):
    """§10.1: the final number cannot tell "never got there" from "got there and
    bounced". Both are written down so the classifier can."""
    ep = run(MOCK_BANK, CannedBackend(BOUNCED_TRIP), runs_root=runs_root)
    assert not ep.verdict.passed
    assert ep.verdict.banked == 0 and ep.verdict.carried == 250
    assert ep.running_max == 0, "it never landed, so there is nothing to have fallen from"
    assert ep.meta["verdict"]["running_max_banked"] == 0
    assert ep.meta["bridge_restarts"] == 0


def test_the_running_maximum_outlives_a_deposit_that_is_taken_back(runs_root):
    """Bank it, then take it out again: the final verdict is 0 and the peak is 250, and
    only the pair says what happened."""
    trip = POPUP_TRIP + [
        ("pick_up", {"serial": GOLD, "amount": None}),
        ("drop_into", {"container": "0x00000401", "serial": None}),
    ]
    ep = run(MOCK_BANK, CannedBackend(trip), runs_root=runs_root)
    assert not ep.verdict.passed and ep.verdict.banked == 0
    assert ep.running_max == 250
    assert ep.meta["verdict"]["running_max_banked"] == 250


# --- the run directory -------------------------------------------------------------------


def test_meta_json_holds_what_the_run_cannot_be_re_derived_from(runs_root):
    ep = run(MOCK_BANK, CannedBackend(POPUP_TRIP), runs_root=runs_root, tag="m1")
    meta = ep.meta

    assert meta["scenario"] == "mock_bank" and meta["tag"] == "m1"
    assert meta["stop"] == "done" and meta["turns"] == 6 and meta["tool_calls"] == 6
    assert meta["logged_tool_calls"] == 6
    assert meta["usage"]["cache_read_input_tokens"] == 900
    assert meta["backend"]["name"] == "canned"
    assert meta["verdict"] == {
        "passed": True, "banked": 250, "carried": 0, "box": "0x00000A01",
        "reason": "", "running_max_banked": 250}
    assert meta["max_turns"] == MOCK_BANK.max_turns
    assert meta["wall_elapsed_s"] >= 0
    assert meta["rate_limit_events"] == []


def test_the_shas_describe_the_bytes_next_to_them(runs_root):
    """A hash that does not describe the file beside it is worse than no hash."""
    import hashlib

    ep = run(MOCK_BANK, CannedBackend(POPUP_TRIP), runs_root=runs_root)
    prompt = ep.log.path("system_prompt.txt").read_text()
    schemas = ep.log.path("tools.json").read_text()

    assert ep.meta["system_prompt_sha"] == hashlib.sha256(prompt.encode()).hexdigest()
    assert ep.meta["tools_sha"] == hashlib.sha256(schemas.encode()).hexdigest()
    assert ep.meta["tool_count"] == len(TOOLS_V0)
    assert len(ep.meta["anima2_sha"]) == 40, "the vendored commit, from the manifest"
    assert [t["name"] for t in json.loads(schemas)] == [s.name for s in TOOLS_V0]


def test_both_jsonl_files_are_written_by_their_own_writer(runs_root):
    """§9.4: two files, two writers. The join is the k-th tool use to `tool_call_idx` k."""
    ep = run(MOCK_BANK, CannedBackend(POPUP_TRIP), runs_root=runs_root)
    calls = ep.log.read_jsonl("tool_calls.jsonl")
    turns = ep.log.read_jsonl("turns.jsonl")

    assert [c["tool_name"] for c in calls] == [t for t, _ in POPUP_TRIP]
    assert len(turns) == len(calls)
    uses = [u for t in turns for u in t["tool_uses"]]
    assert [u["tool_call_idx"] for u in uses] == list(range(len(calls)))


def test_the_live_callback_sees_each_call_with_its_turn_and_the_verdict(runs_root):
    """`scripts/run.py`'s line. The turn is the one in flight — the backend has not
    written it yet — and the verdict is re-taken so the line carries the pack too."""
    seen = []
    run(MOCK_BANK, CannedBackend(POPUP_TRIP), runs_root=runs_root,
        on_tool_call=lambda row, turn, verdict: seen.append(
            (turn, row["tool_name"], verdict.banked, verdict.carried)))

    assert [s[0] for s in seen] == [1, 2, 3, 4, 5, 6]
    assert [s[1] for s in seen] == [t for t, _ in POPUP_TRIP]
    assert seen[-1][2:] == (250, 0)
    assert seen[-2][2:] == (0, 0), "mid-lift the gold is on the cursor, in no observation"


def test_a_printer_that_raises_does_not_break_the_episode(runs_root):
    def boom(row, turn, verdict):
        raise RuntimeError("the terminal went away")

    ep = run(MOCK_BANK, CannedBackend(POPUP_TRIP), runs_root=runs_root, on_tool_call=boom)
    assert ep.verdict.passed


def test_a_plain_run_logger_still_works_without_the_live_hook(runs_root, tmp_path):
    from anima_agent.runlog import RunLogger

    log = RunLogger(tmp_path / "plain")
    ep = run(MOCK_BANK, CannedBackend(POPUP_TRIP), log=log)
    assert ep.verdict.passed and ep.log is log


def test_the_body_is_stopped_even_when_the_backend_explodes(runs_root):
    class Exploding:
        name = "exploding"

        def run_episode(self, **kw):
            raise RuntimeError("backend fell over")

    with pytest.raises(RuntimeError, match="backend fell over"):
        run(MOCK_BANK, Exploding(), runs_root=runs_root)
    # Nothing to assert on the result — the point is that this returns at all, which
    # it only does because `loop.stop` is in a `finally`.


def test_tools_json_is_stable_across_runs(runs_root):
    """Sorted keys and sorted tools, so `tools_sha` changes only when a schema does."""
    a = episode_mod.tools_json(TOOLS_V0)
    b = episode_mod.tools_json(list(TOOLS_V0))
    assert a == b


def test_watching_logger_counts_turns_for_the_line(tmp_path):
    log = WatchingLogger(tmp_path / "w")
    assert log.turns_written == 0
    log.turn({"turn": 1})
    log.turn({"turn": 2})
    assert log.turns_written == 2


# --- scripts/run.py ---------------------------------------------------------------------

def _run_cli():
    import sys
    sys.path.insert(0, str(episode_mod.REPO_ROOT / "scripts"))
    import run as run_cli

    return run_cli


def test_the_cli_substitutes_the_runs_own_budgets_into_the_scenario():
    """`max_turns` and `wall_s` belong to the run, not to the world, so a bake-off that
    varies them is still running scenario M — and the log says which budget it had."""
    run_cli = _run_cli()
    args = run_cli.argparse.Namespace(max_turns=12, wall_s=90.0)
    scen = run_cli.build_scenario("mock_bank", args)
    assert scen.max_turns == 12 and scen.wall_s == 90.0
    assert scen.name == "mock_bank" and scen.min_gold == 250
    assert mock_bank.MOCK_BANK.max_turns == 30, "the module constant is untouched"


def test_the_cli_keeps_the_scenarios_own_budgets_when_none_are_given():
    run_cli = _run_cli()
    args = run_cli.argparse.Namespace(max_turns=None, wall_s=None)
    assert run_cli.build_scenario("mock_bank", args) is mock_bank.MOCK_BANK


def test_the_live_line_says_what_happened_and_what_it_was_worth(capsys):
    run_cli = _run_cli()
    from anima_agent.judge import Verdict

    run_cli.print_call(
        {"tool_call_idx": 5, "tool_name": "drop_into", "ok": True,
         "tool_input": {"container": "0x00000A01", "serial": None},
         "outcome_kind": "done",
         "result_text": "0x00000800 gold x250 is now in bank box 0x00000A01\n\n[you] …"},
        turn=6,
        verdict=Verdict(passed=True, banked=250, carried=0, box=0x0A01))
    line = capsys.readouterr().out.strip()
    assert line == ("[t6/5] drop_into(container=0x00000A01) → done: "
                    "0x00000800 gold x250 is now in bank box 0x00000A01  judge=250/0")


def test_the_live_line_marks_a_call_the_harness_refused(capsys):
    run_cli = _run_cli()
    from anima_agent.judge import Verdict

    run_cli.print_call(
        {"tool_call_idx": 0, "tool_name": "walk", "ok": False,
         "tool_input": {"dir": 9, "steps": 1}, "outcome_kind": "schema_rejected",
         "result_text": "Input validation error: 9 is greater than the maximum of 7"},
        turn=1,
        verdict=Verdict(passed=False, banked=0, carried=250, box=None))
    assert capsys.readouterr().out.startswith("[t1/0]! walk(dir=9 steps=1) → schema_rejected:")


def test_an_unknown_backend_is_refused_before_anything_starts():
    run_cli = _run_cli()
    with pytest.raises(SystemExit):
        run_cli.build_backend(run_cli.argparse.Namespace(
            backend="telepathy", model="m", effort="low", cli_path=None,
            max_budget_usd=1.0))

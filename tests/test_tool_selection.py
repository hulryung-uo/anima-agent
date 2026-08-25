"""Withholding a tool has to be withheld everywhere, or the run says nothing.

The popup probe (`docs/RUNS.md` §P) is a single experiment: run the same scenario with
`say` taken away and see whether the model finds the context menu. Its answer is worth
exactly as much as the claim "the model could not have said 'bank'" — and that claim is
made by four different parts of the harness at once:

* the MCP server the SDK is handed (`tools`),
* `allowed_tools` on the session, and the init assertion that demands the same set back,
* `ToolRunner`'s exposure gate, which is what would actually run the call,
* `tools.json` + `meta.tool_names` in the run directory, which is all a reader has later.

Any one of them left out turns a probe into an anecdote, so each is asserted here
separately rather than through one path that happens to cover the rest.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from anima_agent.controller import episode as episode_mod
from anima_agent.controller.episode import WatchingLogger, tools_json
from anima_agent.llm.claude_sdk import _EpisodeState, allowed_tool_names
from anima_agent.scenarios import mock_bank
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v0 import TOOL_NAMES, TOOLS_V0

from scripts.run import select_tools
from tests.test_episode import CannedBackend

NO_SAY = select_tools(TOOLS_V0, exclude="say")


def test_select_tools_drops_only_the_named_tool_and_keeps_the_order():
    assert [s.name for s in NO_SAY] == [n for n in TOOL_NAMES if n != "say"]
    assert len(NO_SAY) == len(TOOLS_V0) - 1


def test_select_tools_include_then_exclude():
    chosen = select_tools(TOOLS_V0, include="look, say, wait", exclude="say")
    assert [s.name for s in chosen] == ["look", "wait"]


@pytest.mark.parametrize("kwargs", [
    {"exclude": "speak"},          # a typo would otherwise withhold nothing at all
    {"include": "look,talk"},
    {"exclude": ",".join(TOOL_NAMES)},   # an empty vocabulary is not a run
])
def test_select_tools_refuses_rather_than_silently_exposing_everything(kwargs):
    with pytest.raises(SystemExit):
        select_tools(TOOLS_V0, **kwargs)


def test_allowed_tools_and_the_init_assertion_see_the_same_subset():
    allowed = allowed_tool_names(NO_SAY)
    assert "mcp__uo__say" not in allowed
    assert len(allowed) == len(TOOLS_V0) - 1
    # The init assertion compares the session's reported tools against this set, so a
    # session that came up WITH say would now stop as `misconfigured`.
    state = _EpisodeState(runner=None, log=None, tools=list(NO_SAY), t0=0.0)
    assert state.expected_tools == set(allowed)


def test_tools_json_has_no_schema_for_the_withheld_tool():
    written = json.loads(tools_json(NO_SAY))
    assert [entry["name"] for entry in written] == [s.name for s in NO_SAY]
    assert "say" not in {entry["name"] for entry in written}


def test_the_dispatch_gate_refuses_the_withheld_tool(bank_world):
    """Belt and braces: even if a call for it arrived, the runner would not run it."""
    runner = ToolRunner(loop=None, tools=NO_SAY)
    assert "say" not in runner.exposed_names
    result = runner.dispatch("say", {"text": "bank"})
    assert not result.ok and "not found" in result.text


def test_an_episode_run_with_say_withheld_agrees_everywhere(tmp_path):
    """End to end through the controller — the run directory is the only later evidence."""
    scenario = dataclasses.replace(mock_bank.MOCK_BANK, tick_s=0.0)
    backend = CannedBackend([("look", {})])
    log = WatchingLogger.create(tmp_path, scenario.name)

    ep = episode_mod.run(scenario, backend, log=log, tools=NO_SAY,
                         extra_meta={"tools_withheld": ["say"]})

    assert [s.name for s in backend.seen_tools] == [s.name for s in NO_SAY]
    assert ep.meta["tool_count"] == len(TOOLS_V0) - 1
    assert "say" not in ep.meta["tool_names"]
    assert ep.meta["tools_withheld"] == ["say"]
    written = json.loads((ep.log.run_dir / "tools.json").read_text(encoding="utf-8"))
    assert "say" not in {entry["name"] for entry in written}

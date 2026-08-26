"""`reflex.jsonl` — the file PHASE1-IMPL §10 asked for and Phase 1 did not build.

PHASE2-IMPL §13 C4 records the omission: a repo-wide grep for `reflex.jsonl` returned
nothing, so Phase 1's replay could not be deterministic and §9's distillation cannot
tell what the CODE did from what the MODEL did. §9.1 states the row and §9.2 names the
label that needs it — `reflex_active`, the reflex holding the body when a tool call was
dispatched.

Why it matters more than a log usually does: a warrior's hp goes from 39 to 118 and it
moves three tiles, and there is no tool call anywhere in the transcript that did either.
Train on that transcript and the model learns that `attack` heals. This file is the
assertion that the other half of the story is written down.

The three actions and their boundaries are what is locked here, not the sink: `took`
and `released` bound the interval, and between them one row per activity the reflex
started — not per step, because a hold is hundreds of ticks and a row per step is a
tick log wearing a reflex's name.
"""

from __future__ import annotations

import json

from anima_agent.body.loop import BodyLoop, _activity_args

from test_loop_reflex import Trigger, run_loop, wait_until


def rows_from(loop: BodyLoop) -> list[dict]:
    return loop._sink  # type: ignore[attr-defined]


def with_log(body, reflexes):
    """A started loop whose `reflex_log` collects rows in memory."""
    sink: list[dict] = []
    loop = run_loop(body, reflexes)
    loop._sink = sink  # type: ignore[attr-defined]
    loop.reflex_log = sink.append
    return loop


def test_a_hold_is_bounded_by_took_and_released(combat_world):
    reflex = Trigger(priority=10, reason="hp 39/150")
    loop = with_log(combat_world(), [reflex])
    try:
        reflex.armed = True
        assert wait_until(lambda: reflex.acts > 3)
        reflex.armed = False
        assert wait_until(lambda: loop.reflex_holder is None)
        rows = rows_from(loop)
        actions = [r["action"] for r in rows]
        assert actions[0] == "took" and actions[-1] == "released"
        assert actions.count("took") == 1 and actions.count("released") == 1
        assert rows[0]["reason"] == "hp 39/150"
        assert rows[-1]["held_ticks"] >= 0
        assert rows[0]["tick"] <= rows[-1]["tick"]
    finally:
        loop.stop(2)


def test_one_row_per_activity_and_not_per_step(combat_world):
    """A hold is hundreds of ticks; the fact worth keeping is that it walked."""
    reflex = Trigger(priority=10, reason="hp 39/150")
    loop = with_log(combat_world(), [reflex])
    try:
        reflex.armed = True
        assert wait_until(lambda: reflex.acts > 40)
        reflex.armed = False
        assert wait_until(lambda: loop.reflex_holder is None)
        activity_rows = [r for r in rows_from(loop)
                         if r["action"] not in ("took", "released")]
        assert len(activity_rows) == reflex.activities
        assert reflex.acts > 4 * len(activity_rows), "steps outnumber rows by a lot"
    finally:
        loop.stop(2)


def test_every_row_carries_the_six_keys_of_the_schema(combat_world):
    """§9.1: `{tick, reflex, phase, action, args, obs_digest}` — every row, always."""
    reflex = Trigger(priority=10, reason="hp 39/150")
    loop = with_log(combat_world(), [reflex])
    try:
        reflex.armed = True
        assert wait_until(lambda: reflex.acts > 2)
        reflex.armed = False
        assert wait_until(lambda: loop.reflex_holder is None)
        for row in rows_from(loop):
            for key in ("tick", "reflex", "phase", "action", "args", "obs_digest"):
                assert key in row, f"{key} missing from {row}"
            assert row["reflex"] == "panic"
            assert isinstance(row["tick"], int)
            assert json.dumps(row)  # a row that will not serialise is not a log row
    finally:
        loop.stop(2)


def test_the_digest_is_the_same_whitelist_the_tool_rows_use(combat_world):
    """§9.1: twelve hex characters of `sha256(whitelisted_obs)`, so a replay can check
    that the world a reflex acted on is the world the row before it recorded."""
    reflex = Trigger(priority=10, reason="hp 39/150")
    loop = with_log(combat_world(), [reflex])
    try:
        reflex.armed = True
        assert wait_until(lambda: reflex.acts > 2)
        digests = {r["obs_digest"] for r in rows_from(loop)}
        assert digests and all(len(d) == 12 for d in digests)
        assert all(all(c in "0123456789abcdef" for c in d) for d in digests)
    finally:
        reflex.armed = False
        loop.stop(2)


def test_no_sink_means_no_cost_and_no_rows(combat_world):
    """Off by default: a Phase 1 regression run must be what it was (§0.2)."""
    reflex = Trigger(priority=10, reason="hp 39/150")
    loop = run_loop(combat_world(), [reflex])
    try:
        reflex.armed = True
        assert wait_until(lambda: reflex.acts > 2)
        assert loop.reflex_log is None and loop.reflex_rows == 0
    finally:
        reflex.armed = False
        loop.stop(2)


def test_a_sink_that_throws_costs_a_counter_and_not_the_body(combat_world):
    """The same rule `on_tick` follows: a logger must never end a day."""
    reflex = Trigger(priority=10, reason="hp 39/150")
    loop = run_loop(combat_world(), [reflex])

    def explode(_row):
        raise RuntimeError("the sink blew up")

    loop.reflex_log = explode
    try:
        reflex.armed = True
        assert wait_until(lambda: reflex.acts > 3)
        assert not loop.dead
        assert loop.reflex_log_errors > 0 and loop.reflex_rows == 0
    finally:
        reflex.armed = False
        loop.stop(2)


def test_activity_args_is_a_whitelist_and_not_everything(combat_world):
    """§9.1: a row that changed shape when a reflex gained a counter would make the
    replay non-deterministic for a reason that has nothing to do with the body."""

    class Walk:
        name = "walk_to"
        x, y, reach = 2589, 409, 2
        _steps, deadline_ticks, cursor = 7, 150, object()

    assert _activity_args(Walk()) == {"x": 2589, "y": 409, "reach": 2}
    assert _activity_args(None) == {}

    class Says:
        def log_args(self):
            return {"serial": "0x40001234"}

    assert _activity_args(Says()) == {"serial": "0x40001234"}


def test_a_row_lands_in_a_file_the_way_a_run_writes_it(combat_world, tmp_path):
    """The sink a run supplies is one line of json per row, appended (§9.1)."""
    reflex = Trigger(priority=10, reason="hp 39/150")
    loop = run_loop(combat_world(), [reflex])
    path = tmp_path / "reflex.jsonl"

    def sink(row):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    loop.reflex_log = sink
    try:
        reflex.armed = True
        assert wait_until(lambda: reflex.acts > 2)
        reflex.armed = False
        assert wait_until(lambda: loop.reflex_holder is None)
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert rows and rows[0]["action"] == "took"
        assert loop.reflex_rows == len(rows)
    finally:
        loop.stop(2)


def test_a_loop_with_no_body_observation_writes_an_empty_digest():
    """§9.1: an empty string, never something that LOOKS like a digest of nothing."""

    class Blind:
        tick_s = 0.0

        def snapshot(self):
            return None

    loop = BodyLoop.__new__(BodyLoop)
    loop.sensed = Blind()
    assert loop._obs_digest() == ""

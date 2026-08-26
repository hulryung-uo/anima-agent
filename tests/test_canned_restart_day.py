"""A day that survives its own process, with no model in it (§10, §11's P2-C row).

The completion criterion, in one sentence: **a 200-tick mock day is driven by hand to
tick 60, the controller and the whole client side of it are thrown away, a second one
is built from nothing but `resume.json`, and the remaining 140 ticks end
`banked > 0, deaths == 0`.**

This is the third canned day in this project and it is here for the third time for the
same reason. `test_canned_bank_trip.py` asked whether the tools can express a bank
trip; `test_canned_warrior_day.py` asked whether they can express a day; this one asks
whether a day can be **cut in half**. When B4 fails on a live shard there are two
suspects, and only one of them is the model — so the harness has to be innocent before
the shard is booked.

What gets destroyed and what does not is the whole design of the test.

* **Destroyed**: the `DayController`, the `BodyLoop`, the `SensedBody`, the
  `ToolRunner`, and every belief they held — the cursor, the bank box, the popup, the
  journal cursor, the damage sequence. §3.4's list, exactly.
* **Kept**: the mock world. That is not a shortcut, it is the fixture being honest:
  ServUO keeps the character, the corpses and the bank box across a client crash
  (`PacketHandlers.cs:2474-2505`, §3.5), and a test that reset the world would be
  testing something no restart ever faces.
* **Never called**: `controller.close()`. A `SIGKILL` does not get to run its cleanup,
  so neither does this — the restart reads whatever the last 25-tick snapshot left,
  and the gap between that snapshot and the kill is exactly what §3.3 says we lose.

The negative at the end matters as much as the criterion: a day that was never
restarted must not gain a `segments` list, a clock offset, or one byte of §3's
machinery. `--tools v1 --memory none` has to still be Phase 1, or B1's five recorded
days stop being comparable with anything (§0.2).
"""

from __future__ import annotations

import functools
import json

import pytest

from anima_agent import judge
from anima_agent.anima2.constants import CORPSE_GRAPHIC, GOLD_GRAPHIC
from anima_agent.anima2.mock_ext import (
    VENDOR_GAP,
    WARRIOR_BANK_BOX_SERIAL,
    WARRIOR_BANKER_SERIAL,
    WARRIOR_PACK_SERIAL,
    WARRIOR_STAND,
    make_combat_world,
)
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.controller import resume as resume_mod
from anima_agent.controller.day import DAY_SNAPSHOT_TICKS, DayController
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v1 import TOOLS_V1, make_report_fn

STAND_X, STAND_Y = WARRIOR_STAND
BANKER = f"0x{WARRIOR_BANKER_SERIAL:08X}"
BOX = f"0x{WARRIOR_BANK_BOX_SERIAL:08X}"
BANKBOX_MENU = 1

#: §11's row says 200 ticks and a restart at 60. Both are here as constants because
#: the criterion is the numbers, not the shape.
DAY_TICKS = 200
KILL_AT = 60


class Client:
    """Everything a restart throws away: senses, loop, controller, tools.

    One object because they die together. `body` is passed IN rather than made here —
    the world is the shard and it survives (§3.5) — and that asymmetry is the test.

    The loop's thread IS started — a tool is an activity and an activity needs a loop
    to step it — but the DAY clock is positioned by `hold_at` rather than waited for.
    At `tick_s=0` the loop turns about two thousand times a second, so waiting for
    tick 60 to arrive would be a stopwatch race, and this file is a statement about
    arithmetic. `hold_at` moves `DayClock.t0`, which is the same subtraction
    `DayClock.start()` does, so `elapsed()` reports what the test says the day is at
    and every other part of the machinery reads it exactly as it would live.
    """

    def __init__(self, body, log, *, resume=None, seg=0, goal="Live out the day."):
        self.body = body
        self.sensed = SensedBody(body, tick_s=0)
        self.loop = BodyLoop(self.sensed, tick_s=0)
        self.loop.start()
        assert self.loop.wait_ready(5)
        if resume is not None:
            # §3.4, before the controller exists — the same order `day.run` uses.
            resume_mod.restore_senses(self.loop, resume)
        self.controller = DayController(
            self.loop, goal=goal, log=log, day_ticks=DAY_TICKS,
            judge=functools.partial(judge.bank_deposit_min, min_gold=1),
            resume=resume, resume_path=log.path(resume_mod.RESUME_NAME),
            snapshot_ticks=DAY_SNAPSHOT_TICKS, seg=seg)
        self.runner = ToolRunner(
            self.loop, TOOLS_V1, log,
            functools.partial(judge.bank_deposit_min, min_gold=1),
            make_report_fn(self.loop, day_fn=self.controller.day_status))
        if resume is not None:
            self.runner.tool_call_idx = resume.tool_call_idx
        self.controller.runner = self.runner
        self.controller.start()

    # -- driving ------------------------------------------------------------------

    def hold_at(self, elapsed: int) -> None:
        """Put the DAY clock at `elapsed`. The body's own clock keeps running.

        `DayClock.elapsed()` is `loop.ticks - t0 + offset` (`day.py:167`), so moving
        `t0` is the only thing a test needs to say "the day is sixty ticks old". It
        does not touch the loop, the body, or the snapshot cadence.
        """
        self.controller.clock.t0 = (self.loop.ticks - elapsed
                                    + self.controller.clock.offset)

    def ok(self, tool: str, *kinds: str, **args):
        result = self.runner.dispatch(tool, args)
        assert result.ok, f"{tool}: {_head(result)}"
        if kinds:
            assert result.outcome.kind in kinds, f"{tool}: {_head(result)}"
        return result

    # -- reading ------------------------------------------------------------------

    def obs(self):
        return self.loop.snapshot().obs

    def corpses(self) -> list[int]:
        return [i.serial for i in self.obs().items if i.graphic == CORPSE_GRAPHIC]

    def gold_serial(self) -> str:
        pile = next(i for i in self.obs().items
                    if i.graphic == GOLD_GRAPHIC and i.container == WARRIOR_PACK_SERIAL)
        return f"0x{pile.serial:08X}"

    def kill(self) -> None:
        """`SIGKILL`, as far as an object can imitate one.

        Three things, and the third is the one that makes it honest:

        * the per-tick observer is unhooked — a dead process stops sampling;
        * `DayController.close()` is **not** called, so no final snapshot is written
          and the restart works from whatever the last periodic one left;
        * `loop._closed` is set before the thread is stopped, so `_close_body` becomes
          a no-op and the WORLD survives. A client crash does not close ServUO, and a
          test that reset the world would be testing something no restart ever meets.
        """
        self.loop.on_tick = None
        self.runner.close("the process was killed")
        self.loop._closed = True     # noqa: SLF001 - see the docstring: the world lives
        self.loop.stop(5)


def _head(result) -> str:
    return (result.text or "").split("\n\n")[0].split("\n")[0]


def _restart_check(client, state, **over):
    """§8.2's eight rows, with the two a mock cannot answer supplied by name.

    There is no bridge and there are no orphan pids in a test that kills an object, so
    those two are handed in as passing values rather than faked into the module — the
    alternative is a `restart_check` with a "we are in a test" branch in it, and a
    check that knows it is being tested is not a check.
    """
    obs = client.obs()
    verdict = judge.bank_deposit_min(obs, min_gold=1)
    args = {
        "player_serial": obs.player.serial,
        "banked_obs": verdict.banked,
        "carried_obs": verdict.carried,
        "controller": client.controller,
        "sensed": client.sensed,
        "goal_current": state.goal_current,
        "orphan_pids_alive": (),
        "bridge_log_text": "map data loaded",
    }
    args.update(over)
    return resume_mod.restart_check(state, **args)


@pytest.fixture
def world():
    made: list[Client] = []

    def make(body, log, **kw) -> Client:
        client = Client(body, log, **kw)
        made.append(client)
        return client

    yield make
    for client in reversed(made):
        client.loop._closed = True   # noqa: SLF001 - the world outlives every client
        client.loop.stop(5)


# --- the criterion (§11's P2-C row) --------------------------------------------------


def test_a_day_killed_at_tick_sixty_finishes_the_other_hundred_and_forty(tmp_path, world):
    """**The completion criterion.** No model, no process, one run directory.

    Read it as three paragraphs: the first process lives sixty ticks and dies, the
    second is built out of a JSON file, and the day it finishes is the same day —
    two hundred ticks long, with the first sixty still counted.
    """
    body = make_combat_world(ettins=2, pinned=True, prey_gap=4, gold=50, bandages=100)
    log = RunLogger(tmp_path / "mock_day-restart")

    # --- segment 0: sixty ticks, a kill, a corpse, and nothing banked ---------------
    first = world(body, log, seg=0)
    assert first.controller.day_status().banked == 0, "a day that starts banked proves nothing"
    first.ok("look", "done")
    killed = first.ok("attack", "killed", serial="0x00003001", max_seconds=120)
    corpse = f"0x{killed.outcome.data['corpse']:08X}"
    first.ok("loot", "done", corpse=corpse, what="valuables")
    # One wake, so the accounting the restart inherits is not all zeroes: `spent_usd`
    # only ever advances here (§2.7), and C9's whole problem is what happens to the
    # response after the last one.
    first.controller.note_wake(cost_usd=0.42, context={"totalTokens": 40_000,
                                                       "percentage": 4.0},
                               turns=3, tool_calls=first.runner.tool_call_idx)
    # The periodic hook has been writing all along — that is the claim §3.3 makes, and
    # `snapshots` is how a run says afterwards that it could have been restarted.
    assert first.controller.snapshots > 1
    assert first.controller.snapshot_errors == 0

    first.hold_at(KILL_AT)
    first.controller.write_snapshot("tick")   # the hook's own call, at the chosen tick

    calls_before = first.runner.tool_call_idx
    spent_before = first.controller.spent_usd
    kills_before = first.sensed.kills
    looted_before = first.controller.looted_gold
    first.kill()

    # --- the file is all that crosses the gap ---------------------------------------
    state = resume_mod.read_resume(log.run_dir)
    assert state.schema == resume_mod.SCHEMA
    assert state.day_ticks == DAY_TICKS
    assert state.ticks_done == KILL_AT
    assert state.spent_usd == pytest.approx(spent_before)
    assert state.tool_call_idx == calls_before
    assert state.kills == kills_before == 1
    assert state.looted_gold == looted_before > 0
    assert state.deaths == []
    assert state.banked == 0

    # --- segment 1: a new client over the same world ---------------------------------
    second = world(body, log, resume=state, seg=1)
    checked = _restart_check(second, state)
    assert checked["passed"], checked["failed"]

    # The day did not get longer, and it did not start over.
    assert second.controller.clock.day_ticks == DAY_TICKS
    assert second.controller.clock.elapsed() == state.ticks_done
    assert second.controller.clock.remaining() == DAY_TICKS - state.ticks_done
    assert second.runner.tool_call_idx == calls_before
    assert second.controller.spent_usd == pytest.approx(spent_before)
    assert second.sensed.kills == kills_before
    assert second.controller.looted_gold == looted_before

    # --- and it finishes the day ------------------------------------------------------
    second.ok("look", "done")
    again = second.ok("attack", "killed", serial="0x00003002", max_seconds=120)
    second.ok("loot", "done", corpse=f"0x{again.outcome.data['corpse']:08X}",
              what="valuables")
    second.ok("walk_to", "arrived", x=STAND_X, y=STAND_Y + VENDOR_GAP, reach=2)
    second.ok("popup_request", "done", serial=BANKER)
    second.ok("popup_select", "done", serial=BANKER, index=BANKBOX_MENU)
    second.ok("pick_up", "done", serial=second.gold_serial(), amount=None)
    second.ok("drop_into", "done", container=BOX, serial=None)
    second.hold_at(DAY_TICKS)

    verdict = judge.bank_deposit_min(second.obs(), min_gold=1)
    assert verdict.banked > 0, verdict.reason
    assert second.controller.board.deaths == 0
    assert second.controller.clock.over(), "the day ended on its own clock"
    assert second.controller.clock.elapsed() == DAY_TICKS

    # Both halves wrote into ONE run directory, and the indices are one sequence (C15).
    rows = [json.loads(line)
            for line in log.tool_calls_path.read_text().splitlines()]
    assert [r["tool_call_idx"] for r in rows] == list(range(len(rows)))
    assert second.sensed.kills == 2


def test_the_restart_is_given_less_money_than_the_arithmetic_says(tmp_path, world):
    """§3.3's C9. `spent_usd` moves at wakes, and the kill lands between two of them.

    B1 measured one response covering 750 ticks. A kill inside it loses that response's
    cost from every record we hold, so the honest move is not to pretend the remainder
    is spendable: the restart gets half of it, and `spent_unaccounted` in the file says
    which of the two numbers a reader is looking at.
    """
    body = make_combat_world(ettins=1)
    log = RunLogger(tmp_path / "mock_day-budget")
    client = world(body, log)
    client.controller.note_wake(cost_usd=2.0, context={})
    client.controller.write_snapshot("tick")
    client.kill()

    state = resume_mod.read_resume(log.run_dir)
    assert state.spent_unaccounted is True, "a tick snapshot cannot see a live response"
    assert state.restart_budget(10.0) == pytest.approx(4.0)

    # A snapshot taken AT a wake is the one moment the money is fully accounted for:
    # the response that was just billed is the one `_fold_cost` has already folded in.
    client.controller.write_snapshot("wake")
    settled = resume_mod.read_resume(log.run_dir)
    assert settled.spent_unaccounted is False
    assert settled.restart_budget(10.0) == pytest.approx(8.0)


def test_what_the_restart_forgets_and_what_it_carries(tmp_path, world):
    """§3.4, item by item. The kept two are facts about the world, not the socket."""
    body = make_combat_world(ettins=2, pinned=True, prey_gap=4)
    log = RunLogger(tmp_path / "mock_day-senses")
    first = world(body, log)
    first.ok("look", "done")
    killed = first.ok("attack", "killed", serial="0x00003001", max_seconds=120)
    first.ok("walk_to", "arrived", x=STAND_X, y=STAND_Y + VENDOR_GAP, reach=2)
    first.ok("popup_request", "done", serial=BANKER)
    first.ok("popup_select", "done", serial=BANKER, index=BANKBOX_MENU)
    first.ok("pick_up", "done", serial=first.gold_serial(), amount=None)
    # A second popup, still on screen when the lights go out. The kill lands where it
    # lands (§8.1 excludes a reflex holding the body and nothing else), so the fixture
    # has to hold all three beliefs at once: a cursor, an open box, and a menu.
    first.ok("popup_request", "done", serial=BANKER)

    assert first.sensed.held is not None, "the fixture has to put something on the cursor"
    assert first.sensed.popup is not None
    assert first.sensed.bank.opened_turn is not None
    held_serial = first.sensed.held.serial
    attacked = set(first.sensed.attacked)
    first.hold_at(KILL_AT)
    first.controller.write_snapshot("tick")
    first.kill()

    state = resume_mod.read_resume(log.run_dir)
    # C8: the cursor is written down as a QUESTION, not restored as a value.
    assert state.held_at_kill and state.held_at_kill["serial"] == held_serial
    assert set(state.attacked) == attacked

    second = world(body, log, resume=state, seg=1)
    assert second.sensed.held is None
    assert second.sensed.popup is None
    assert second.sensed.bank.closed_reason == resume_mod.RESTART_REASON
    assert second.sensed.attacked >= attacked, "'I killed that' outlives a socket"
    assert killed.outcome.data["corpse"] in second.corpses()
    # And the corpse it left is not counted a second time. Found by running the
    # restart rather than by reading §3.3 — see `ResumeState.claimed`.
    assert killed.outcome.data["corpse"] in state.claimed
    second.controller._observe(second.loop.snapshot(), second.loop.ticks)  # noqa: SLF001
    assert second.sensed.kills == 1, "the old corpse was claimed twice"

    # And the model is TOLD, in one block, before it is asked to do anything.
    message = second.controller.opening()
    assert "[restart]" in message
    assert f"0x{held_serial:08X}" in message, "an item on the cursor is never dropped quietly"
    assert f"{state.ticks_done} ticks into a {DAY_TICKS}-tick day" in message
    assert "The day is not longer for it." in message


def test_a_cursor_item_that_never_turns_up_is_recorded_rather_than_ignored(tmp_path,
                                                                          world):
    """C8's other half. Where ServUO puts it has not been measured — so we look, and
    when it is in neither place `lost_on_cursor` says so instead of nobody noticing."""
    body = make_combat_world(ettins=0)
    log = RunLogger(tmp_path / "mock_day-cursor")
    client = world(body, log)
    state = resume_mod.snapshot(client.controller)
    state.held_at_kill = {"serial": 0x0BADBEEF, "graphic": 0, "amount": 1}

    found = _restart_check(client, state, pack_serials=(0x0BADBEEF,))
    assert found["lost_on_cursor"] == {"serial": "0x0BADBEEF", "found": "pack",
                                       "lost": False}
    on_floor = _restart_check(client, state, ground_serials=(0x0BADBEEF,))
    assert on_floor["lost_on_cursor"]["found"] == "ground"
    gone = _restart_check(client, state)
    assert gone["lost_on_cursor"] == {"serial": "0x0BADBEEF", "found": None,
                                      "lost": True}


# --- the run record of a day that took two processes (§3.3) ---------------------------


class Scripted:
    """A 'model' that is a list of tool calls — `test_day_loop`'s argument, restarted.

    It asserts one thing on its own behalf: that the first message it is handed
    carries `[restart]`. §3.2's files arm IS that message, and a restart whose first
    message forgot to say what happened would be measuring something else.
    """

    name = "scripted"

    def __init__(self, script):
        self.script = list(script)

    def run_day(self, *, system, goal, tools, runner, day, max_turns, log):
        from anima_agent.llm.backend import EpisodeResult

        assert "[restart]" in day.opening()
        day.note_session("session-after-the-kill", "/transcripts/after.jsonl")
        event = None
        for step in self.script:
            note = day.note_wake(event=event, cost_usd=0.05,
                                 context={"totalTokens": 9_000, "percentage": 5.0},
                                 turns=day.wakes, tool_calls=runner.tool_call_idx,
                                 result_subtype="success")
            if note.get("stop"):
                break
            for name, args in step:
                runner.dispatch(name, args)
            event = day.await_wake()
            if event.kind == "day_over":
                day.render_wake(event)
                break
            day.render_wake(event, reinject_goal=note["reinject_goal"])
        return EpisodeResult(turns=day.wakes, tool_calls=runner.tool_call_idx,
                             stop=day.stop_reason or "day_over", wakes=day.wakes)


def test_meta_json_accumulates_across_the_seam_instead_of_being_overwritten(tmp_path):
    """§3.3's last paragraph, and the concrete thing it warns about.

    A restart writes into the SAME `meta.json`, and `RunLogger.meta` merges shallowly.
    Without `segments`, the second `PreyWatcher.close()` would overwrite the first's
    `prey_spawned` and the day would report half the prey it staged. So the top-level
    counters are SUMS and the per-process detail is a list — with segment 0 synthesised
    from `resume.json`, because the process that would have written it was killed and
    never reached its own `_finish_day`.
    """
    import dataclasses

    from anima_agent.controller import day as day_mod
    from anima_agent.controller.episode import WatchingLogger
    from anima_agent.scenarios import mock_day
    from anima_agent.tools.v1 import TOOLS_V1

    # A SHORT day at a fast pump. The criterion's 200 and 60 live in the test above;
    # this one is about what `meta.json` says afterwards, and it is the only test in
    # this file that has to run a whole day through `day.run` — so it runs the
    # smallest day that still has two segments in it.
    ticks, killed_at = 40, 20
    log = WatchingLogger(tmp_path / "mock_day-record")
    log.meta({"scenario": "mock_day", "started_at": "2026-08-26T10:00:00"})
    state = resume_mod.ResumeState(
        run_id=log.run_id, seg=0, tick=killed_at, ticks_done=killed_at,
        day_ticks=ticks, spent_usd=1.0, cost_cap_usd=10.0,
        written_at="2026-08-26T10:04:00",
        tool_call_idx=7, wakes=2, turn_count=5, kills=1, looted_gold=120,
        goal_current="bank what I looted", session_id="session-before-the-kill",
        prey={"prey_spawned": 4, "prey_cycles": 30})
    resume_mod.write_resume(log.run_dir, state)

    script = [[("look", {})],
              [("attack", {"serial": "0x00003001", "max_seconds": 60})],
              [("walk_to", {"x": STAND_X, "y": STAND_Y + VENDOR_GAP, "reach": 2})]]
    scenario = dataclasses.replace(mock_day.scenario(day_ticks=ticks, ettins=1),
                                   tick_s=0.02)
    run = day_mod.run(scenario, Scripted(script), log=log, tools=TOOLS_V1,
                      resume=state, seg=1)
    meta = run.meta

    segments = meta["segments"]
    assert [s["seg"] for s in segments] == [0, 1]
    assert segments[0]["stop"] == "killed", "the first process never got to say so itself"
    assert segments[0]["ticks"] == killed_at
    assert segments[0]["session_id"] == "session-before-the-kill"
    assert segments[0]["spent_unaccounted"] is True
    assert segments[0]["spent_usd_recovered"] is None, (
        "C9: 'we did not recover it' and 'it cost nothing' are different values")
    assert segments[0]["prey_spawned"] == 4
    assert segments[1]["session_id"] == "session-after-the-kill"

    # The top level is the SUM, which is what §3.3 asks for by name.
    assert meta["turns"] == sum(s["turns"] for s in segments)
    assert meta["tool_calls"] == sum(s["tool_calls"] for s in segments)
    assert meta["wakes"] == sum(s["wakes"] for s in segments)

    # And the day block is already cumulative, because the controller was seeded.
    day = meta["day"]
    assert day["seg"] == 1 and day["resumed_from_tick"] == killed_at
    assert day["day_ticks"] == ticks and day["ticks"] >= ticks
    assert day["spent_usd"] > state.spent_usd
    # Seeded, not restarted from zero. Whether this short day gets a second kill in
    # before the clock runs out is not the point and is not asserted — what is asserted
    # is that the count it starts from is the dead process's.
    assert day["kills"] >= state.kills
    assert day["snapshots"] > 0 and day["snapshot_errors"] == 0
    assert run.result.stop == "day_over"

    # The counters are one sequence across two processes (C15).
    rows = log.read_jsonl("tool_calls.jsonl")
    assert [r["tool_call_idx"] for r in rows] == list(
        range(state.tool_call_idx, state.tool_call_idx + len(rows)))


def test_a_day_nobody_restarted_is_phase_one_byte_for_byte(tmp_path, world):
    """§0.2's regression guard, and the reason every knob above defaults to off.

    B1's five recorded days are the baseline this project measures Phase 2 against. If
    a day with no `--resume` grew a clock offset, a `segments` list or a snapshot file,
    the comparison would be against a different harness and the five days would stop
    being evidence about anything.
    """
    body = make_combat_world(ettins=1)
    log = RunLogger(tmp_path / "mock_day-plain")
    plain = DayController(BodyLoop(SensedBody(body, tick_s=0), tick_s=0),
                          goal="Live out the day.", day_ticks=DAY_TICKS)
    assert plain.resume_path is None
    assert plain.resumed is None
    assert plain.clock.offset == 0
    assert plain.write_snapshot("tick") is None
    plain.close()
    assert not resume_mod.resume_path(log.run_dir).exists()

    day_meta = plain.meta()
    assert day_meta["seg"] == 0
    assert day_meta["resumed_from_tick"] is None
    assert day_meta["snapshots"] == 0 and day_meta["snapshot_errors"] == 0


def test_the_pre_episode_baseline_is_not_a_gate_on_a_restart(tmp_path):
    """D15, found by the second live B4 at the cost of a quarter of a day.

    `judge.baseline` asserts three things about a day that has NOT STARTED: the gold is
    all carried, nothing is banked, no box is open (`judge.py:74-82`). Every one of them
    is false halfway through a day by design — the restart that found this came back to
    a warrior holding 206 gold because it had looted 156 of it — so running the
    assertion as a gate on the resume path fails every restart that had earned anything,
    which is every restart worth making.

    The fixture here says it in one number: `expected_gold` is raised above what the
    pack actually holds, which is the same shape as a pack that has grown. The day must
    still run, and the reading must still be recorded.
    """
    import dataclasses

    from anima_agent.controller import day as day_mod
    from anima_agent.controller.episode import WatchingLogger
    from anima_agent.scenarios import mock_day
    from anima_agent.tools.v1 import TOOLS_V1

    ticks, killed_at = 40, 20
    log = WatchingLogger(tmp_path / "mock_day-baseline")
    log.meta({"scenario": "mock_day", "started_at": "2026-08-27T10:00:00"})
    state = resume_mod.ResumeState(
        run_id=log.run_id, seg=0, tick=killed_at, ticks_done=killed_at,
        day_ticks=ticks, spent_usd=1.0, cost_cap_usd=10.0,
        written_at="2026-08-27T10:04:00", tool_call_idx=7, wakes=2, turn_count=5,
        goal_current="bank what I looted", session_id="session-before-the-kill")
    resume_mod.write_resume(log.run_dir, state)

    scenario = dataclasses.replace(
        mock_day.scenario(day_ticks=ticks, ettins=1), tick_s=0.02,
        # The pack holds less than this, exactly as a mid-day pack holds MORE than the
        # morning's number. Either way `baseline` reports `passed=False`.
        expected_gold=99_999)
    run = day_mod.run(scenario, Scripted([[("look", {})]]), log=log,
                      tools=TOOLS_V1, resume=state, seg=1)

    assert run.result.stop != "fixture_failed", (
        "a restart is asserted by restart_check, not by the pre-episode baseline")
    assert run.result.tool_calls >= 1, "the model was actually called"
    recorded = run.meta["baseline_at_restart"]
    assert recorded["passed"] is False and "expected 99999" in recorded["reason"]
    assert "not a gate on a restart" in recorded["note"]


def test_the_baseline_is_still_a_gate_on_a_day_that_is_starting(tmp_path):
    """The other half of D15, and the reason it is a branch and not a deletion.

    A day with no `resume` is a day that has not started, and there `baseline` is
    exactly right: a fixture that did not stage is not a model result, and PoC §10.1
    requires it be recorded as `fixture_failed` rather than counted against anybody.
    """
    import dataclasses

    from anima_agent.controller import day as day_mod
    from anima_agent.controller.episode import WatchingLogger
    from anima_agent.scenarios import mock_day
    from anima_agent.tools.v1 import TOOLS_V1

    log = WatchingLogger(tmp_path / "mock_day-fresh")
    scenario = dataclasses.replace(
        mock_day.scenario(day_ticks=40, ettins=1), tick_s=0.02, expected_gold=99_999)
    run = day_mod.run(scenario, Scripted([[("look", {})]]), log=log, tools=TOOLS_V1)

    assert run.result.stop == "fixture_failed"
    assert run.result.tool_calls == 0, "the model is not called on a broken fixture"
    assert "baseline_at_restart" not in run.meta

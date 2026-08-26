"""`resume.json` — what crosses the gap, and the eight things a restart asserts (§3, §8.2).

`test_canned_restart_day.py` is the criterion: a whole day, cut in half, finishing.
This file is the parts list underneath it, and it exists because a criterion that
passes tells you the machine works and nothing about **which** part would have caught
a given mistake.

Three groups.

**The round trip** (§3.3). Every key that the table names is written, read back, and
restored into the right object. The clock is the one worth staring at: `ticks_done`
becomes `DayClock.offset`, so a day that was restarted is still exactly `day_ticks`
long. A restart that quietly lengthened the day would delete the comparison with
anima2's 1200 that §2.1 is built on, and it would do it without a single test failing
unless one is written to notice.

**The invalidation** (§3.4). Six items: the cursor goes, the bank box goes, the popup
goes, the damage cursor resets, `attacked` stays, `names` stay. The split is not
tidiness — `attacked` is how the body knows a corpse is its own (`sensed.py:659`), and
that is a fact about the world rather than about the socket that observed it.

**`restart_check`'s eight rows** (§8.2), each with a failing case of its own. §10 asks
for exactly that, and the reason is that a check nobody has seen fail is a check that
may not be wired to anything. A restart that passed all eight because all eight were
computing `True` would let a day run on the wrong character and produce a verdict that
is a lie rather than a result.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys

import pytest

from anima_agent import judge
from anima_agent.anima2.mock_ext import make_combat_world
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.controller import resume as resume_mod
from anima_agent.controller.day import DAY_SNAPSHOT_TICKS, DayController
from anima_agent.controller.resume import (
    RESTART_REASON,
    ResumeMismatch,
    ResumeState,
    read_resume,
    resume_path,
    restart_check,
    restore_senses,
    snapshot,
    write_resume,
)
from anima_agent.runlog import RunLogger
from anima_agent.staging import warrior as staging
from anima_agent.staging.shard import StagingFailed
from anima_agent.watchers.death import Death

DAY_TICKS = 200


# --- the rig ---------------------------------------------------------------------------


class Rig:
    """A loop driven by hand, like `test_day_loop.Hand` and for the same reason.

    No thread, no wall clock, no tools: this file is about a JSON file and eight
    predicates, and a test of a predicate that can fail on timing is a test that
    teaches a project to re-run its suite instead of reading it.
    """

    def __init__(self, body, log, **kw):
        self.body = body
        self.sensed = SensedBody(body, tick_s=0)
        self.loop = BodyLoop(self.sensed, tick_s=0)
        self.sensed.observe()
        self.loop.ticks = 1
        resume = kw.get("resume")
        if resume is not None:
            restore_senses(self.loop, resume)
        kw.setdefault("day_ticks", DAY_TICKS)
        kw.setdefault("judge", lambda obs: judge.bank_deposit_min(obs, min_gold=1))
        kw.setdefault("resume_path", log.path(resume_mod.RESUME_NAME))
        self.controller = DayController(self.loop, log=log, **kw).start()

    def tick(self, n: int = 1) -> None:
        for _ in range(n):
            self.sensed.observe()
            self.loop.ticks += 1
            observer = self.loop.on_tick
            if observer is not None:
                observer(self.loop.snapshot(), self.loop.ticks)


@pytest.fixture
def rig(tmp_path):
    made: list[Rig] = []

    def make(name: str = "run", **kw) -> Rig:
        log = RunLogger(tmp_path / name)
        built = Rig(make_combat_world(ettins=1), log, **kw)
        built.log = log
        made.append(built)
        return built

    yield make
    for built in made:
        built.sensed.close()


def a_state(**over) -> ResumeState:
    """A snapshot that passes every row of §8.2, so each test can break exactly one."""
    base = {
        "run_id": "mock_day-20260826-101112",
        "seg": 0,
        "tick": 60, "ticks_done": 60, "day_ticks": DAY_TICKS,
        "spent_usd": 1.25, "cost_cap_usd": 10.0,
        "banked": 400, "carried": 120, "running_max": 400, "looted_gold": 520,
        "kills": 2, "deaths": [],
        "reflex_totals": {"survive": {"fired": 1, "ticks": 30}},
        "attacked": [0x3001, 0x3002], "claimed": [0x4001],
        "tool_call_idx": 17, "wakes": 3, "turn_count": 9, "events_stale": 1,
        "player_serial": 0x1,
        "goal_current": "bank the 1466 gold I am carrying",
    }
    base.update(over)
    return ResumeState(**base)


# --- the round trip (§3.3) --------------------------------------------------------------


def test_every_key_the_table_names_survives_the_file(tmp_path):
    """§3.3, written and read back. The dataclass IS the spec (§11's contract 2)."""
    state = a_state(held_at_kill={"serial": 0x801, "graphic": 0x0E21, "amount": 3},
                    names={"12289": "an ettin"}, session_id="abc-123",
                    activity={"name": "attack", "since_tick": 41})
    write_resume(tmp_path, state)
    back = read_resume(tmp_path)
    assert back == state
    # And it is JSON a kill thread can poll without importing us (§8.1).
    raw = json.loads(resume_path(tmp_path).read_text())
    assert raw["schema"] == resume_mod.SCHEMA
    assert raw["ticks_done"] == 60 and raw["goal_current"] == state.goal_current


def test_a_file_from_another_build_is_refused_rather_than_half_read(tmp_path):
    """A schema we do not understand restores nothing, not some of it."""
    resume_path(tmp_path).write_text(json.dumps({"schema": "resume/99", "tick": 5}))
    with pytest.raises(ResumeMismatch):
        read_resume(tmp_path)
    with pytest.raises(ResumeMismatch):
        read_resume(tmp_path / "nowhere")


def test_the_write_is_atomic_so_a_kill_never_leaves_half_a_file(tmp_path):
    """Write-then-rename. The process this file exists for dies without warning."""
    write_resume(tmp_path, a_state())
    before = resume_path(tmp_path).read_text()
    write_resume(tmp_path, a_state(ticks_done=85, tick=85))
    assert not list(tmp_path.glob("*.tmp")), "the temporary file is renamed, not left"
    assert resume_path(tmp_path).read_text() != before
    assert read_resume(tmp_path).ticks_done == 85


def test_the_clock_does_not_get_longer_when_a_day_is_restarted(rig):
    """§3.3's first row, and the one that would break §2.1 in silence.

    `day_ticks` is unchanged and `ticks_done` becomes the offset, so `[day]` still
    reads `tick 60/200` to the model and `over()` still fires at two hundred — not at
    two hundred and sixty.
    """
    second = rig("restarted", resume=a_state(ticks_done=60))
    clock = second.controller.clock
    assert clock.day_ticks == DAY_TICKS
    assert clock.elapsed() == 60
    assert clock.remaining() == DAY_TICKS - 60
    assert not clock.over()
    second.tick(DAY_TICKS - 60)
    assert clock.elapsed() == DAY_TICKS and clock.over()
    assert second.controller.day_status().day_ticks == DAY_TICKS


def test_the_accounting_a_new_process_cannot_see_is_seeded(rig):
    """§3.3's money, score, deaths and reflex rows — everything an observation misses."""
    state = a_state(deaths=[{"tick": 44, "pos": [10, 20], "back_at": 61}])
    second = rig("restarted", resume=state)
    controller = second.controller
    assert controller.spent_usd == pytest.approx(1.25)
    assert controller.running_max == 400
    assert controller.looted_gold == 520
    assert controller.wakes == 3 and controller.turn_count == 9
    assert controller.events_stale == 1
    assert controller.board.deaths == 1, "deaths are half the verdict (§8.4)"
    assert controller.board.death.deaths[0].tick == 44
    assert second.loop.reflex_totals == {"survive": {"fired": 1, "ticks": 30}}
    assert second.sensed.kills == 2


def test_the_new_session_bills_from_zero_on_top_of_what_was_spent(rig):
    """§3.1's measurement: `total_cost_usd` does NOT carry across a resume.

    A restarted session's first response reported $0.000814 against a session that had
    ended at $0.013079. So `_fold_cost` has to see an increment from zero and add it to
    the seed — if `_cost_last` were seeded too, the whole restarted half of the day
    would be billed at zero and the budget ladder would never fire.
    """
    second = rig("restarted", resume=a_state(spent_usd=1.25))
    second.controller.note_wake(cost_usd=0.5, context={})
    assert second.controller.spent_usd == pytest.approx(1.75)
    second.controller.note_wake(cost_usd=0.9, context={})
    assert second.controller.spent_usd == pytest.approx(2.15)


def test_a_snapshot_is_taken_every_twenty_five_ticks_and_at_every_wake(rig):
    """§3.3's cadence. Wakes alone would put 750 ticks at risk (B1 measured two)."""
    first = rig("run")
    assert first.controller.snapshots == 0
    first.tick(DAY_SNAPSHOT_TICKS - 1)
    assert first.controller.snapshots == 1, "one at the first tick observed"
    first.tick(DAY_SNAPSHOT_TICKS)
    assert first.controller.snapshots == 2
    first.tick(DAY_SNAPSHOT_TICKS * 3)
    assert first.controller.snapshots == 5

    first.controller.note_wake(cost_usd=0.1, context={})
    assert first.controller.snapshots == 6
    assert read_resume(first.log.run_dir).reason == "wake"
    # §3.3's C9: a wake is the one moment the money is fully accounted for.
    assert read_resume(first.log.run_dir).spent_unaccounted is False


def test_a_snapshot_that_cannot_be_written_costs_the_day_nothing_but_a_count(rig):
    """A disk that is full must cost a day its restartability, not its life."""
    first = rig("run")
    first.controller.resume_path = "/does/not/exist/resume.json"
    first.tick(DAY_SNAPSHOT_TICKS * 2)
    assert first.controller.snapshot_errors > 0
    assert first.controller.meta()["snapshot_errors"] > 0
    assert not first.loop.dead


def test_a_day_with_no_resume_path_writes_nothing_at_all(rig):
    """§0.2: a Phase 1 regression day is Phase 1, down to the files it leaves."""
    plain = rig("plain", resume_path=None)
    plain.tick(DAY_SNAPSHOT_TICKS * 4)
    assert plain.controller.snapshots == 0
    assert not resume_path(plain.log.run_dir).exists()


def test_the_budget_is_halved_while_a_response_is_unbilled(tmp_path):
    """§3.3's C9, as arithmetic. Tick snapshots cannot see a response in flight."""
    mid = a_state(spent_usd=4.0, cost_cap_usd=10.0)
    assert mid.spent_unaccounted is True
    assert mid.restart_budget() == pytest.approx(3.0)
    settled = a_state(spent_usd=4.0, cost_cap_usd=10.0, spent_unaccounted=False)
    assert settled.restart_budget() == pytest.approx(6.0)
    assert settled.restart_budget(8.0) == pytest.approx(4.0)
    assert a_state(spent_usd=99.0, spent_unaccounted=False).restart_budget() == 0.0


# --- the invalidation (§3.4) ------------------------------------------------------------


def test_the_six_things_a_reconnect_invalidates(rig):
    """§3.4's list. Four go, two stay, and the two that stay are facts about the world."""
    first = rig("run")
    sensed = first.sensed
    sensed.attacked.add(0x3001)
    sensed.names[0x3001] = "an ettin"
    sensed.bank.box_serial = 0x40FF
    sensed.bank.opened_turn = 4
    sensed.bank.closed_reason = None
    state = a_state(attacked=[0x3002], names={"12290": "another ettin"}, claimed=[0x4001])

    restore_senses(first.loop, state)

    assert sensed.held is None
    assert sensed.popup is None
    assert sensed.bank.closed_reason == RESTART_REASON
    assert sensed.bank.opened_turn is None
    assert sensed.seq == 0, "the bridge's damage counter starts over (§3.4)"
    # kept
    assert sensed.attacked == {0x3001, 0x3002}
    assert sensed.names[0x3001] == "an ettin" and sensed.names[0x3002] == "another ettin"
    assert 0x4001 in sensed._claimed


def test_a_corpse_the_dead_process_counted_is_not_counted_again(rig):
    """The bug §3.3's table does not have a row for. See `ResumeState.claimed`.

    `attacked` is restored because "I killed that" outlives a socket. The corpses it
    names are still on the ground, and a fresh `SensedBody` would match every one of
    them against the restored set and add a kill it already had.
    """
    first = rig("run")
    first.sensed.attacked.add(0x3001)
    first.sensed._claimed.add(0x4001)
    state = snapshot(first.controller)
    assert state.claimed == [0x4001]

    second = rig("restarted", resume=state)
    assert 0x4001 in second.sensed._claimed
    assert second.sensed.kills == state.kills


def test_the_restart_message_says_what_was_lost_without_pretending_to_know(rig):
    """§3.4 and C8. The cursor item is named, and where it went is NOT asserted."""
    state = a_state(held_at_kill={"serial": 0x801, "graphic": 0x0E21, "amount": 3},
                    activity={"name": "attack", "since_tick": 41})
    text = resume_mod.restart_message(state)
    assert text.startswith("[restart]")
    assert "60 ticks into a 200-tick day" in text and "140 are left" in text
    assert "The day is not longer for it." in text
    assert "attack" in text and "nothing about it completed" in text
    assert "0x00000801" in text
    assert "look for it in your pack or at your feet" in text, (
        "C8: where ServUO puts it has not been measured, so we do not claim to know")
    assert state.goal_current in text

    quiet = resume_mod.restart_message(a_state(held_at_kill=None, activity=None,
                                               goal_current=None))
    assert "0x" not in quiet and "in the middle of" not in quiet


def test_the_restart_block_is_in_the_opening_and_only_there(rig):
    """§3.2: the files arm's first message carries it, a plain day never does."""
    second = rig("restarted", resume=a_state(), goal="Live out the day.")
    opening = second.controller.opening()
    assert "[restart]" in opening
    assert opening.index("Live out the day.") < opening.index("[restart]")
    assert opening.rindex("[restart]") < opening.index("[day]"), (
        "§3.2: the restart summary is the last thing before the report")

    plain = rig("plain")
    assert "[restart]" not in plain.controller.opening()


# --- §8.2's eight rows, each with a failure of its own ----------------------------------


def check(rig_obj, state, **over):
    obs = rig_obj.loop.snapshot().obs
    verdict = judge.bank_deposit_min(obs, min_gold=1)
    args = {
        "player_serial": obs.player.serial,
        "banked_obs": verdict.banked,
        "carried_obs": verdict.carried,
        "controller": rig_obj.controller,
        "sensed": rig_obj.sensed,
        "goal_current": state.goal_current,
        "orphan_pids_alive": (),
        "bridge_log_text": "map data loaded",
    }
    args.update(over)
    return restart_check(state, **args)


@pytest.fixture
def restarted(rig):
    """A restart that passes all eight, so each test below can break exactly one."""
    obs = rig("probe").loop.snapshot().obs
    verdict = judge.bank_deposit_min(obs, min_gold=1)
    state = a_state(player_serial=obs.player.serial,
                    banked=verdict.banked, carried=verdict.carried)
    built = rig("restarted", resume=state)
    return built, state


def test_all_eight_pass_on_a_restart_that_worked(restarted):
    built, state = restarted
    out = check(built, state)
    assert out["passed"], out["failed"]
    assert set(out["checks"]) == set(resume_mod.CHECKS)
    assert len(resume_mod.CHECKS) == 8


def test_identity_fails_when_a_different_character_logged_in(restarted):
    """§3.5's last paragraph: a different serial is a different character, and a day
    that keeps running on one produces a verdict that is a lie."""
    built, state = restarted
    out = check(built, state, player_serial=0xDEAD)
    assert out["failed"] == ["identity"] and not out["passed"]


def test_world_fails_when_the_bank_box_changed_across_the_logout(restarted):
    """A logout does not move gold. If the numbers differ, something else did."""
    built, state = restarted
    assert check(built, state, banked_obs=state.banked + 1)["failed"] == ["world"]
    assert check(built, state, carried_obs=state.carried + 1)["failed"] == ["world"]


def test_clock_fails_when_the_day_got_longer_or_ran_out(restarted):
    """Two ways: `day_ticks` changed, or there is nothing left to live."""
    built, state = restarted
    longer = a_state(**{**state.to_dict(), "day_ticks": DAY_TICKS + 40})
    assert "clock" in check(built, longer)["failed"]

    built.tick(DAY_TICKS)                       # the day is over before it restarted
    assert "clock" in check(built, state)["failed"]


def test_accounting_fails_when_any_of_the_six_did_not_continue(restarted):
    """§8.2's fourth row names six numbers, and one is enough to fail it."""
    built, state = restarted
    assert check(built, state)["checks"]["accounting"]["ok"]

    built.controller.looted_gold = 0
    out = check(built, state)
    assert out["failed"] == ["accounting"]
    assert "looted_gold" in str(out["checks"]["accounting"]["detail"])

    built.controller.looted_gold = state.looted_gold
    built.controller.board.death.deaths.append(Death(tick=1, pos=None))
    assert "deaths" in str(check(built, state)["checks"]["accounting"]["detail"])


def test_senses_fails_when_the_cursor_or_the_box_was_not_invalidated(restarted):
    """§3.4 is not advice: `restart_check` asserts it happened."""
    built, state = restarted
    built.sensed.bank.closed_reason = "walked"
    out = check(built, state)
    assert out["failed"] == ["senses"]
    assert out["checks"]["senses"]["detail"]["bank_closed"] is False


def test_goal_fails_when_the_sentence_came_back_changed(restarted):
    """§8.2 asks for BYTE identity, because the goal is the whole of B4."""
    built, state = restarted
    same = check(built, state, goal_current=state.goal_current)
    assert same["checks"]["goal"]["ok"]
    assert check(built, state, goal_current=state.goal_current + ".")["failed"] == ["goal"]
    assert check(built, state, goal_current=None)["failed"] == ["goal"]


def test_orphans_fails_while_a_pre_restart_bridge_is_still_alive(restarted):
    """§3.5: a bridge that still holds a socket is a second client for one character."""
    built, state = restarted
    assert check(built, state, orphan_pids_alive=[4242])["failed"] == ["orphans"]


def test_bridge_fails_when_the_restart_log_never_said_map_data_loaded(restarted):
    """§12 R6. Without the map, `WalkTo` is accepted, queued, and never advanced."""
    built, state = restarted
    assert check(built, state, bridge_log_text="")["failed"] == ["bridge"]
    assert check(built, state, bridge_log_text="connected\n")["failed"] == ["bridge"]


# --- §3.5's orphan cleanup, on a real process -------------------------------------------


def test_the_orphan_bridge_is_killed_and_the_kill_is_verified(tmp_path):
    """§3.5 step 2, against a process that really exists.

    `IpcBody.spawn` gives the bridge no process group of its own
    (`anima2/ipc_body.py:302-310`), so a parent killed with `SIGKILL` leaves it running
    and holding a socket. `kill_orphans` sends `SIGTERM`, waits, escalates, and then
    CHECKS — and the check is the part §8.2's `orphans` row depends on.
    """
    child = subprocess.Popen([sys.executable, "-c",
                              "import time\nwhile True: time.sleep(0.05)"])
    try:
        staging.write_pids(tmp_path, bridge_pid=child.pid, gm_pid=None)
        assert staging.read_pids(tmp_path)["bridge_pid"] == child.pid
        assert staging.pid_alive(child.pid)

        out = staging.kill_orphans(tmp_path, grace_s=1.0)
        assert out["pids"] == [child.pid]
        assert out["killed"] == [child.pid]
        assert out["alive"] == []
    finally:
        if child.poll() is None:  # pragma: no cover - the kill above did its job
            os.kill(child.pid, signal.SIGKILL)
        child.wait(5)
    assert not staging.pid_alive(child.pid)


def test_pids_are_merged_so_the_second_bridge_does_not_erase_the_first(tmp_path):
    """The two bridges are spawned minutes apart; a file that held one would orphan
    the other exactly when a restart needs it gone."""
    staging.write_pids(tmp_path, bridge_pid=11)
    staging.write_pids(tmp_path, gm_pid=22)
    both = staging.read_pids(tmp_path)
    assert both["bridge_pid"] == 11 and both["gm_pid"] == 22 and both["started_at"]
    assert staging.kill_orphans(tmp_path)["pids"] == [11, 22]


def test_killing_orphans_when_there_is_no_file_is_not_an_error(tmp_path):
    assert staging.kill_orphans(tmp_path) == {"pids": [], "killed": [], "alive": []}


# --- §3.5: the restart re-reads `meta.json` and refuses a different character -----------


def test_the_pocket_is_rebuilt_from_meta_json_and_needs_no_second_file(tmp_path):
    """§3.5: `stage_warrior` already wrote every field the restart needs (`:405-418`).

    A second file would be a second copy that could disagree with the run record, and
    the run record is what `docs/RUNS.md` quotes.
    """
    meta = {
        "account": "animawar-7f3", "player_serial": "0x0000ABCD",
        "stand": [2587, 408, 15],
        "shops": {"banker": {"npc": "Banker", "serial": "0x00004001"}},
        "reach": {"banker": 5}, "walled_in": [],
        "diagonals": [[2, 2], [-2, -2]],
        "data_dir": "/uo/data", "bridge": "/uo/anima-client",
    }
    staged = staging.staged_from_meta(meta)
    assert staged["serial"] == 0xABCD
    assert staged["account"] == "animawar-7f3"
    assert staged["stand"] == (2587, 408, 15)
    assert staged["diagonals"] == ((2, 2), (-2, -2))
    assert staged["data_dir"] == "/uo/data"


def test_a_restart_with_no_meta_json_refuses_rather_than_staging_something_new(tmp_path):
    """§3.5's refusal half: the restart stages NOTHING, so a missing record is fatal."""
    with pytest.raises(StagingFailed, match="no meta.json"):
        staging.restage_warrior(tmp_path)
    (tmp_path / "meta.json").write_text(json.dumps({"account": "a"}))
    with pytest.raises(StagingFailed, match="no player_serial"):
        staging.restage_warrior(tmp_path)
    (tmp_path / "meta.json").write_text(json.dumps({"player_serial": "0x1"}))
    with pytest.raises(StagingFailed, match="no account"):
        staging.restage_warrior(tmp_path)


def test_the_restart_opens_a_bridge_log_of_its_own(tmp_path):
    """§12 R6, as a name rather than as a comment.

    `bridge.log` is opened in append mode. A restart that reused it would find the
    DEAD process's `map data loaded` on its first read and declare the new bridge ready
    before it had opened a map file — and the failure would be a day of a character
    that will not walk, which is §D23 all over again.
    """
    assert staging.RESTART_BRIDGE_LOG.format(n=1) == "bridge-restart-1.log"
    assert staging.RESTART_BRIDGE_LOG.format(n=2) != "bridge.log"


def test_the_restart_gm_is_guarded_from_its_first_command(tmp_path):
    """§3.5: the unrestricted GM does not exist on the restart path.

    Not a convention — `GuardedGm`'s `guard` defaults to `True` and `WorldKeeper` never
    passes it, so a caller cannot open a staging-grade GM in the middle of a day
    without editing this file. What the restart CAN change is the phase, which is how
    `gm_commands.jsonl` says which process issued a command.
    """
    journal = staging.GmJournal(tmp_path / "gm_commands.jsonl")
    gm = staging.GuardedGm(object(), journal, player_serial=0xABCD, phase="restart")
    assert gm.guard is True and gm.phase == "restart"
    with pytest.raises(staging.ForbiddenGmCommand):
        gm._check("[Set Str 200", 0xABCD)
    with pytest.raises(staging.ForbiddenGmCommand):
        gm._check("[WipeItems", None)
    gm._check("[Add Ettin", None)          # what a prey watcher is allowed to do

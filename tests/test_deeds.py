"""§1.3 (R-C) — `deeds.jsonl`, and the failure it makes impossible.

**b4-live-2, in one paragraph.** A live day killed things, emptied their corpses, was
`SIGKILL`ed, and came back. The restarted process looted corpses it had already been
through, and `docs/RUNS.md` is careful about whose failure that is: *"It could not have
known. Which corpses it had already emptied lived in the dead process's `SensedBody`,
and nothing in `memory/` carries that fact."* §12 R10 had already said the value of the
`files`/`resume` contrast would be that the set difference NAMES what the memory surface
is missing, and this was the first named item.

**The diagnosis §1.3 widens.** The problem is not corpses. All four shelves under
`memory/<persona>/` plus `lessons/` are sentences the MODEL wrote, and nearly every fact
that stops a day repeating itself is something the BODY did. `controller/b4.py:300-302`
already counts three of them (`equip_worn`, `loot_emptied`, `vendor_no_offer`) — so the
harness knows and the character does not.

So: a fifth shelf, five kinds, and **no tool**. The tests below are that list —
the five kinds, the model's inability to write one, the retention rule, the twelve-serial
cut in the `[restart]` line — and then the reproduction, which is the completion
criterion §11 sets for this task: a canned day empties a corpse, the controller is
destroyed, the new one's `[restart]` says the serial, and `redo_calls == 0`.
"""

from __future__ import annotations

import functools
import json
import sys
from pathlib import Path

import pytest

from anima_agent import judge
from anima_agent.anima2.constants import CORPSE_GRAPHIC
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
from anima_agent.controller import b4 as b4_mod
from anima_agent.controller import resume as resume_mod
from anima_agent.controller.day import DAY_SNAPSHOT_TICKS, DayController
from anima_agent.memory import deeds as deeds_mod
from anima_agent.memory.deeds import (
    DEED_KINDS,
    KEEP_DAYS,
    KEEP_ROWS,
    RESTART_SERIALS,
    Deed,
    DeedsLog,
)
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v1 import TOOLS_V1, make_report_fn
from anima_agent.tools.v2 import TOOLS_V2, TOOL_NAMES_V2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_b4 as run_b4_mod  # noqa: E402

STAND_X, STAND_Y = WARRIOR_STAND
BANKER = f"0x{WARRIOR_BANKER_SERIAL:08X}"
BOX = f"0x{WARRIOR_BANK_BOX_SERIAL:08X}"
BANKBOX_MENU = 1
DAY_TICKS = 200
KILL_AT = 60


@pytest.fixture
def log_dir(tmp_path):
    return tmp_path / "deeds"


@pytest.fixture(autouse=True)
def _no_active_log():
    """No run's log leaks into the next test — the registry is process state."""
    deeds_mod.set_active(None)
    yield
    deeds_mod.set_active(None)


# --- the five kinds -------------------------------------------------------------------

def test_the_vocabulary_is_b4s_redo_list_and_no_wider():
    """§1.3: three of these are `REDO_KINDS`, and a sixth is a change to what we claim."""
    assert DEED_KINDS == ("emptied", "worn", "no_offer", "blocked_tile", "banked")
    assert b4_mod.REDO_KINDS == ("equip_worn", "loot_emptied", "vendor_no_offer")
    for redo, deed in (("equip_worn", "worn"), ("loot_emptied", "emptied"),
                       ("vendor_no_offer", "no_offer")):
        assert deed in DEED_KINDS, f"{redo} has no deed to answer it"


def test_one_row_of_each_kind(tmp_path):
    """Five kinds, five rows, and each one keyed by the thing that identifies it."""
    log = DeedsLog(tmp_path / "p", run_id="warrior_day-1", seg=0,
                   tick_fn=lambda: 628)
    log.note("emptied", serial=0x40020024, graphic=8198, where=(2589, 406),
             detail="holds 1 item and none of them are valuables")
    log.note("worn", serial=0x4002008A, detail="wearing platemail on your inner torso")
    log.note("no_offer", serial=0x4001AAAA, graphic=0x0E21)
    log.note("blocked_tile", where=(105, 105), detail="wall runs (105,98)-(105,106)")
    log.note("banked", serial=0x40020099, graphic=3821)

    rows = [json.loads(line) for line in
            log.path.read_text(encoding="utf-8").splitlines()]
    assert [r["kind"] for r in rows] == list(DEED_KINDS)
    assert rows[0] == {"ts": rows[0]["ts"], "run": "warrior_day-1", "seg": 0,
                       "tick": 628, "kind": "emptied", "serial": "0x40020024",
                       "graphic": 8198, "where": [2589, 406],
                       "detail": "holds 1 item and none of them are valuables"}

    assert log.has("emptied", 0x40020024)
    assert log.has("worn", 0x4002008A)
    assert log.has("no_offer", (0x4001AAAA, 0x0E21))
    assert log.has("blocked_tile", (105, 105))
    assert log.has("banked", 0x40020099)
    # And each key is answered only under its own kind.
    assert not log.has("emptied", 0x4002008A)
    assert not log.has("no_offer", 0x4001AAAA)
    assert not log.has("blocked_tile", (106, 105))


def test_a_kind_that_is_not_one_of_the_five_is_dropped_and_counted(tmp_path):
    """Dropped rather than raised: this is called from inside a tool (§7)."""
    log = DeedsLog(tmp_path / "p")
    assert log.note("chatted", serial=1) is None
    assert log.rows == [] and log.errors == 1
    assert not log.path.exists()


def test_it_survives_being_reopened(tmp_path):
    """A restart is a second process over the same directory, and that is the point."""
    first = DeedsLog(tmp_path / "p", run_id="r1")
    first.note("emptied", serial=0x40020024)
    second = DeedsLog(tmp_path / "p", run_id="r1", seg=1)
    assert second.has("emptied", 0x40020024)
    assert len(second.rows) == 1
    second.note("emptied", serial=0x40020025)
    assert DeedsLog(tmp_path / "p", run_id="r1", seg=2).today() and \
        len(DeedsLog(tmp_path / "p", run_id="r1").rows) == 2


def test_a_malformed_line_is_skipped_and_not_fatal(tmp_path):
    root = tmp_path / "p"
    root.mkdir(parents=True)
    (root / "deeds.jsonl").write_text(
        '{"kind": "worn", "serial": "0x01"}\nnot json at all\n\n', encoding="utf-8")
    log = DeedsLog(root)
    assert log.has("worn", 1)
    assert log.errors == 1


# --- the model cannot write here -------------------------------------------------------

def test_no_tool_writes_a_deed():
    """§1.3's first reason. `remember` is the protocol for a LESSON; this is accounting,
    and accounting the model has to remember to file cannot be told apart from an
    accounting that says nothing happened."""
    assert "deeds" not in TOOL_NAMES_V2
    for spec in TOOLS_V2:
        assert "deed" not in spec.name
        blob = json.dumps(spec.input_schema)
        assert "deed" not in blob.lower(), f"{spec.name} accepts something deed-shaped"
        assert "deeds" not in spec.description.lower()


def test_deeds_add_no_tool_and_widen_no_enum():
    """§1.3's second reason: `KINDS` and `remember`'s enum are one thing, and widening
    it would change `tools_sha` and grow the prefix. `deeds.jsonl` adds neither."""
    from anima_agent.memory import KINDS
    from anima_agent.tools.v2 import by_name

    assert KINDS == ("lesson", "place", "person")
    assert by_name("remember").input_schema["properties"]["where"]["enum"] == list(KINDS)
    assert len(TOOLS_V2) == 25


def test_it_does_not_count_against_the_two_hundred_and_fifty_six_kilobytes(tmp_path):
    """§1.3's third reason. Treated like `.attic/`, with its own retention instead."""
    from anima_agent.memory import MemoryStore

    root = tmp_path / "persona"
    store = MemoryStore(root, "persona")
    before = store.total_bytes()
    log = DeedsLog(root, run_id="r1")
    for i in range(200):
        log.note("emptied", serial=0x40020000 + i, detail="x" * 100)
    assert log.path.stat().st_size > 10_000
    assert store.total_bytes() == before
    assert log.path not in store.counted_files()


# --- retention ------------------------------------------------------------------------

def test_retention_keeps_the_last_three_days(tmp_path):
    """§1.3: the last three days OR four thousand rows, whichever keeps MORE."""
    assert (KEEP_DAYS, KEEP_ROWS) == (3, 4000)
    root = tmp_path / "p"
    root.mkdir(parents=True)
    rows = []
    for day in ("2026-08-20", "2026-08-24", "2026-08-25", "2026-08-26", "2026-08-27"):
        rows.append(json.dumps(Deed(kind="emptied", ts=f"{day}T10:00:00",
                                    serial=int(day.replace("-", ""))).to_row()))
    (root / "deeds.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")

    log = DeedsLog(root)
    assert len(log.rows) == 5
    # Five rows is under four thousand, so the ROW rule keeps more and wins — that is
    # the "whichever is larger" in §1.3, and it is why a quiet week is not thrown away.
    assert log.prune(today="2026-08-27") == 0
    # The day rule, isolated: it keeps 2026-08-25 onward and drops the two before it.
    dropped = log.prune(rows=0, today="2026-08-27")
    assert dropped == 2
    assert [d.ts[:10] for d in log.rows] == ["2026-08-25", "2026-08-26", "2026-08-27"]
    # The file was rewritten, and a pruned deed stops answering `has` — three days ago
    # is not "already done" for a corpse that has decayed since.
    assert len(DeedsLog(root).rows) == 3
    assert not log.has("emptied", 20260820)
    assert log.has("emptied", 20260827)


def test_retention_keeps_four_thousand_rows_when_that_is_more(tmp_path):
    """A single very long day must not be thrown away by the day count."""
    log = DeedsLog(tmp_path / "p", run_id="r1")
    for i in range(20):
        log.note("emptied", serial=i + 1)
    assert log.prune(days=0, rows=KEEP_ROWS, today="2999-01-01") == 0
    assert len(log.rows) == 20, "the row rule kept more, so the row rule won"


def test_the_row_rule_cuts_the_oldest_when_it_is_the_one_that_keeps_more(tmp_path):
    """The other side of the max(): everything is from today, so only the count bites."""
    log = DeedsLog(tmp_path / "p", run_id="r1")
    for i in range(20):
        log.note("emptied", serial=i + 1)
    assert log.prune(days=0, rows=5, today="2999-01-01") == 15
    assert [d.serial for d in log.rows] == list(range(16, 21))
    assert not log.has("emptied", 1)
    assert log.has("emptied", 20)


def test_pruning_an_empty_log_does_nothing(tmp_path):
    log = DeedsLog(tmp_path / "p", run_id="r1")
    assert log.prune() == 0
    log.note("worn", serial=1)
    assert log.prune() == 0
    assert DeedsLog(tmp_path / "p").rows


# --- the `[restart]` line ---------------------------------------------------------------

def test_the_restart_line_says_the_serials_it_has_already_been_through(tmp_path):
    log = DeedsLog(tmp_path / "p", run_id="r1")
    log.note("emptied", serial=0x40020024)
    log.note("emptied", serial=0x4002003A)
    log.note("worn", serial=0x4002008A)
    said = log.restart_line()
    assert "you have already emptied 0x40020024, 0x4002003A (2 corpses)" in said
    assert "you have already put on 0x4002008A (1 item)" in said


def test_the_restart_line_is_cut_at_twelve_serials(tmp_path):
    """§1.3's twelve. A thirteenth hex serial buys nothing "(N corpses)" does not say."""
    assert RESTART_SERIALS == 12
    log = DeedsLog(tmp_path / "p", run_id="r1")
    for i in range(20):
        log.note("emptied", serial=0x40020000 + i)
    said = log.restart_line()
    assert said.count("0x") == RESTART_SERIALS
    assert said.endswith("(20 corpses)")
    assert "…" in said


def test_the_restart_line_covers_every_segment_of_today_and_no_other_run(tmp_path):
    """§1.3: "today (`run` + all `seg`)". A restart is a new `seg`, not a new day."""
    root = tmp_path / "p"
    seg0 = DeedsLog(root, run_id="today", seg=0)
    seg0.note("emptied", serial=0x11)
    yesterday = DeedsLog(root, run_id="yesterday", seg=0)
    yesterday.note("emptied", serial=0x22)
    seg1 = DeedsLog(root, run_id="today", seg=1)
    seg1.note("emptied", serial=0x33)

    said = seg1.restart_line()
    assert "0x00000011" in said and "0x00000033" in said
    assert "0x00000022" not in said, "another run's day is not this restart's day"
    assert said.endswith("(2 corpses)")


def test_the_restart_line_says_nothing_when_the_day_has_done_nothing(tmp_path):
    log = DeedsLog(tmp_path / "p", run_id="r1")
    log.note("blocked_tile", where=(105, 105))
    assert log.restart_line() == "", "a tile is for skills, not for the opening message"


def test_restart_message_without_deeds_is_byte_identical(tmp_path):
    """The switch's negative: `deeds=None` leaves §3.2's four sentences untouched."""
    state = resume_mod.ResumeState(ticks_done=60, day_ticks=200,
                                  goal_current="bank the gold")
    plain = resume_mod.restart_message(state)
    assert resume_mod.restart_message(state, deeds=None) == plain
    assert "already emptied" not in plain

    log = DeedsLog(tmp_path / "p", run_id="r1")
    log.note("emptied", serial=0x40020024)
    said = resume_mod.restart_message(state, deeds=log)
    assert said.startswith(plain.split("\n[your goal]")[0])
    assert "Since this day started, you have already emptied 0x40020024" in said
    assert said.endswith("[your goal] bank the gold"), "the goal stays last"


def test_a_deeds_log_that_raises_does_not_cost_the_restart(tmp_path):
    class Broken:
        def restart_line(self):
            raise RuntimeError("the directory went away")

    state = resume_mod.ResumeState(ticks_done=60, day_ticks=200)
    assert resume_mod.restart_message(state, deeds=Broken()) == \
        resume_mod.restart_message(state)


# --- the five hooks, through the real tools ---------------------------------------------

class Client:
    """`test_canned_restart_day.py`'s client, with a deeds log wired in.

    Same object and the same asymmetry: everything here dies at a restart, the world
    does not, and `deeds.jsonl` is on the world's side of that line because it is a
    file under `memory/<persona>/` rather than a belief inside a process.
    """

    def __init__(self, body, log, deeds, *, resume=None, seg=0):
        self.body = body
        self.sensed = SensedBody(body, tick_s=0)
        self.loop = BodyLoop(self.sensed, tick_s=0)
        self.loop.start()
        assert self.loop.wait_ready(5)
        if resume is not None:
            resume_mod.restore_senses(self.loop, resume)
        self.deeds = deeds
        deeds_mod.set_active(deeds)
        self.controller = DayController(
            self.loop, goal="Live out the day.", log=log, day_ticks=DAY_TICKS,
            judge=functools.partial(judge.bank_deposit_min, min_gold=1),
            resume=resume, resume_path=log.path(resume_mod.RESUME_NAME),
            snapshot_ticks=DAY_SNAPSHOT_TICKS, seg=seg, deeds=deeds)
        self.runner = ToolRunner(
            self.loop, TOOLS_V1, log,
            functools.partial(judge.bank_deposit_min, min_gold=1),
            make_report_fn(self.loop, day_fn=self.controller.day_status))
        if resume is not None:
            self.runner.tool_call_idx = resume.tool_call_idx
        self.controller.runner = self.runner
        self.controller.start()

    def ok(self, tool, *kinds, **args):
        result = self.runner.dispatch(tool, args)
        assert result.ok, result.text.split("\n")[0]
        if kinds:
            assert result.outcome.kind in kinds, result.text.split("\n")[0]
        return result

    def obs(self):
        return self.loop.snapshot().obs

    def gold_serial(self):
        from anima_agent.anima2.constants import GOLD_GRAPHIC
        pile = next(i for i in self.obs().items
                    if i.graphic == GOLD_GRAPHIC and i.container == WARRIOR_PACK_SERIAL)
        return f"0x{pile.serial:08X}"

    def hold_at(self, elapsed):
        self.controller.clock.t0 = (self.loop.ticks - elapsed
                                    + self.controller.clock.offset)

    def kill(self):
        self.loop.on_tick = None
        self.runner.close("the process was killed")
        self.loop._closed = True  # noqa: SLF001 - the world outlives the client
        self.loop.stop(5)


@pytest.fixture
def clients():
    made: list[Client] = []

    def make(*args, **kw):
        client = Client(*args, **kw)
        made.append(client)
        return client

    yield make
    for client in reversed(made):
        client.loop._closed = True  # noqa: SLF001
        client.loop.stop(5)


def test_the_five_hooks_file_what_the_body_did(tmp_path, clients):
    """One canned stretch, all five kinds, through the real tools and the real runner."""
    body = make_combat_world(ettins=1, pinned=True, gold=50, bandages=100)
    log = RunLogger(tmp_path / "mock_day-hooks")
    deeds = DeedsLog(tmp_path / "memory" / "warrior", run_id=log.run_id)
    c = clients(body, log, deeds)

    c.ok("look", "done")
    worn = [i.serial for i in c.obs().items if i.container == WARRIOR_PACK_SERIAL
            and i.graphic in (5141, 5136)]
    killed = c.ok("attack", "killed", serial="0x00003001", max_seconds=120)
    corpse = killed.outcome.data["corpse"]
    c.ok("loot", "done", corpse=f"0x{corpse:08X}", what="all")
    # `what="all"` empties it, so the deed is filed off the observation and not off a
    # phrase in the result text.
    assert deeds.has("emptied", corpse)

    if worn:
        c.ok("equip", "done", "no_change", serial=f"0x{worn[0]:08X}", layer=None)
        assert deeds.has("worn", worn[0])

    c.ok("walk_to", "arrived", x=STAND_X, y=STAND_Y + VENDOR_GAP, reach=2)
    c.ok("popup_request", "done", serial=BANKER)
    c.ok("popup_select", "done", serial=BANKER, index=BANKBOX_MENU)
    gold = c.gold_serial()
    c.ok("pick_up", "done", serial=gold, amount=None)
    c.ok("drop_into", "done", container=BOX, serial=None)
    assert deeds.has("banked", int(gold, 16))

    kinds = {d.kind for d in deeds.rows}
    assert {"emptied", "banked"} <= kinds


def test_a_walk_that_hits_a_wall_files_the_destination(tmp_path, clients):
    from anima_agent.scenarios.mock_bank import make_world

    body = make_world()
    log = RunLogger(tmp_path / "mock_day-wall")
    deeds = DeedsLog(tmp_path / "memory" / "anima", run_id=log.run_id)
    c = clients(body, log, deeds)
    result = c.runner.dispatch("walk_to", {"x": 400, "y": 400, "reach": 2})
    assert result.outcome.kind == "blocked", result.text.split("\n")[0]
    assert deeds.has("blocked_tile", (400, 400)), \
        "the destination, not the tile the wall happened to be at"


def test_a_drop_into_the_pack_is_not_a_banking(tmp_path, clients):
    """§1.3: only the bank box. The verdict is taken over that container and no other."""
    body = make_combat_world(ettins=1, pinned=True, gold=50)
    log = RunLogger(tmp_path / "mock_day-pack")
    deeds = DeedsLog(tmp_path / "memory" / "warrior", run_id=log.run_id)
    c = clients(body, log, deeds)
    c.ok("look", "done")
    gold = c.gold_serial()
    c.ok("pick_up", "done", serial=gold, amount=None)
    c.ok("drop_into", "done", container=f"0x{WARRIOR_PACK_SERIAL:08X}", serial=None)
    assert not deeds.has("banked", int(gold, 16))
    assert [d for d in deeds.rows if d.kind == "banked"] == []


def test_with_no_active_log_the_hooks_are_silent(tmp_path, clients):
    """`--memory none` is an arm, so "nowhere to write this" is silence, not an error."""
    from anima_agent.scenarios.mock_bank import make_world

    body = make_world()
    log = RunLogger(tmp_path / "mock_day-none")
    c = clients(body, log, None)
    deeds_mod.set_active(None)
    result = c.runner.dispatch("walk_to", {"x": 400, "y": 400, "reach": 2})
    assert result.ok and result.outcome.kind == "blocked"
    assert deeds_mod.active() is None


# --- the completion criterion: b4-live-2, reproduced ------------------------------------

def test_b4_live_2_reproduced_and_the_restart_does_not_redo(tmp_path, clients):
    """**§11's P3-A criterion.** The day empties a corpse, the process dies, and the
    new one is TOLD — so its first three calls contain no redo.

    The assertion is written in two halves on purpose. `redo_calls == 0` alone would be
    satisfied by a restart that did nothing at all, so the second half feeds the same
    scene a `loot` of the emptied corpse and checks `redo_kind` DOES name it. The claim
    is "the restart did not redo", not "this scene cannot detect a redo".
    """
    body = make_combat_world(ettins=2, pinned=True, prey_gap=4, gold=50, bandages=100)
    log = RunLogger(tmp_path / "mock_day-b4live2")
    memory_root = tmp_path / "memory" / "warrior"

    # --- segment 0: kill, empty a corpse, and die without closing anything -----------
    first = clients(body, log, DeedsLog(memory_root, run_id=log.run_id, seg=0))
    first.ok("look", "done")
    killed = first.ok("attack", "killed", serial="0x00003001", max_seconds=120)
    emptied = killed.outcome.data["corpse"]
    first.ok("loot", "done", corpse=f"0x{emptied:08X}", what="all")
    assert first.deeds.has("emptied", emptied)
    first.hold_at(KILL_AT)
    first.controller.write_snapshot("tick")
    kill_idx = first.runner.tool_call_idx
    first.kill()

    # --- the gap: the process is gone and its senses with it -------------------------
    state = resume_mod.read_resume(log.run_dir)
    assert state.ticks_done == KILL_AT

    # --- segment 1: a new client, and the fact the dead one held -----------------------
    second = clients(body, log, DeedsLog(memory_root, run_id=log.run_id, seg=1),
                     resume=state, seg=1)
    # The corpse is still in the world (the shard keeps it, §3.5) and the new senses
    # have never seen it emptied. This is exactly the state b4-live-2 woke into.
    assert emptied in [i.serial for i in second.obs().items
                       if i.graphic == CORPSE_GRAPHIC]

    said = second.controller.opening()
    assert "[restart]" in said
    assert f"0x{emptied:08X}" in said, "the one thing b4-live-2 was never told"
    assert "you have already emptied" in said

    # --- and it does not start over ---------------------------------------------------
    second.ok("look", "done")
    again = second.ok("attack", "killed", serial="0x00003002", max_seconds=120)
    second.ok("loot", "done", corpse=f"0x{again.outcome.data['corpse']:08X}",
              what="valuables")

    rows = [json.loads(line) for line in
            log.tool_calls_path.read_text(encoding="utf-8").splitlines()]
    after = [r for r in rows if r["tool_call_idx"] >= kill_idx]
    scene = run_b4_mod.build_scene(rows, {"shops": {}}, before_idx=kill_idx)
    assert emptied in scene.emptied, "the scene knows what the day did before the kill"

    judged = b4_mod.judged_calls(after)
    assert judged, "the restart made calls to judge"
    assert b4_mod.redo_calls(judged, scene) == []

    # The other half: this scene CAN name a redo, so the zero above means something.
    would_be = {"tool_call_idx": 999, "tool_name": "loot",
                "tool_input": {"corpse": f"0x{emptied:08X}", "what": "all"}}
    assert b4_mod.redo_kind(would_be, scene) == "loot_emptied"


def test_without_the_deeds_line_the_restart_is_told_nothing(tmp_path, clients):
    """The negative that makes the reproduction above a result rather than a shape.

    Same day, same kill, same corpse — `deeds=None` on the second controller, which is
    Phase 2's behaviour exactly. The `[restart]` message does not name the serial, and
    that absence is what b4-live-2 walked into.
    """
    body = make_combat_world(ettins=2, pinned=True, prey_gap=4, gold=50)
    log = RunLogger(tmp_path / "mock_day-nodeeds")
    memory_root = tmp_path / "memory" / "warrior"

    first = clients(body, log, DeedsLog(memory_root, run_id=log.run_id, seg=0))
    first.ok("look", "done")
    killed = first.ok("attack", "killed", serial="0x00003001", max_seconds=120)
    emptied = killed.outcome.data["corpse"]
    first.ok("loot", "done", corpse=f"0x{emptied:08X}", what="all")
    first.hold_at(KILL_AT)
    first.controller.write_snapshot("tick")
    first.kill()

    state = resume_mod.read_resume(log.run_dir)
    second = clients(body, log, None, resume=state, seg=1)
    said = second.controller.opening()
    assert "[restart]" in said
    assert "already emptied" not in said
    # Scoped to the restart BLOCK, not the whole first message: the report below it
    # lists the corpse under `[corpses]` either way, which is precisely the thing
    # b4-live-2 saw and read as "a corpse I have not been through".
    assert f"0x{emptied:08X}" not in resume_mod.restart_message(state)
    assert f"0x{emptied:08X}" in second.controller.report(), \
        "the corpse IS in the observation — that is why the model looted it again"

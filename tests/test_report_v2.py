"""Report v2 — the eight lines a day that fights needs (PHASE1-IMPL §6).

`tests/test_report.py` owns the PoC report and its two whole-block snapshots; this file
owns what Phase 1 added and deliberately does not snapshot any of it. The reason is that
these lines render from state a MOCK WORLD produces — damage rolls, corpses, a reflex
holding the body — and a golden file over that would fail on any change to the mock's
RNG while proving nothing about the report. So each section is tested for the fact it is
supposed to carry, and the whole block is tested for one number: its length.

**That number is the point of the file.** §2.5 costs a day at roughly a thousand tokens
per tool call and puts the ceiling at 4,500 characters for a fixture mid-fight, because a
report that grows with the number of creatures on screen is a context window that runs
out exactly when the day gets interesting. `MAX_COMBAT_REPORT_CHARS` is that ceiling,
written here as a constant so that a change to it is a visible change to the budget.
"""

from __future__ import annotations

import dataclasses

import pytest

from anima_agent.anima2.contract import Attack, BuffView, ItemView, Position
from anima_agent.anima2.mock_ext import MockCreature, make_combat_world
from anima_agent.body.loop import ReflexEpisode
from anima_agent.body.sensed import SensedBody
from anima_agent.obs.report import JOURNAL_CAP, DayStatus, ReflexView, render
from anima_agent.watchers import WatcherBoard

from conftest import (
    ETTIN_SERIALS,
    WARRIOR_PACK_SERIAL,
    WARRIOR_SERIAL,
    WARRIOR_STAND,
)

#: §2.5's budget: a report rendered mid-fight, with everything v2 adds switched on.
#: Measured against the busiest fixture this suite can build — three hostiles, two
#: corpses, a reflex holding the body, an alarm standing and a day line.
MAX_COMBAT_REPORT_CHARS = 4500


def sensed_fight(*, ettins: int = 2, kills: int = 0, seed: int = 7, ticks: int = 20,
                 pinned: bool = False, extra: int = 0):
    """A `SensedBody` some way into a fight: hits taken, corpses on the floor.

    Driven through `SensedBody` rather than assembled by hand so that `hp_history`, the
    damage ring and `attacked` are filled the way a real day fills them — the report's
    whole job here is rendering what that class accumulates, and a hand-built snapshot
    would let the two drift.

    War mode stays OFF: the warrior takes hits and never lands one, so the fixture is
    stable at any tick count and every kill is explicit. `kills` uses the mock's own
    `hurt`, preceded by the `Attack` that puts the target in `SensedBody.attacked` —
    which is the half of "that corpse is mine" no observation carries.

    `extra` adds creatures past the four the staged pocket has serials for; a report
    with more hostiles on it than the fixture stages is exactly what the size budget
    needs to be measured against.
    """
    body = make_combat_world(ettins=ettins, pinned=pinned, seed=seed)
    sensed = SensedBody(body, tick_s=0.4)
    sensed.observe()
    for i in range(extra):
        body.add_creature(MockCreature(
            serial=0x3100 + i, pos=Position(WARRIOR_STAND[0] + 1 + i,
                                            WARRIOR_STAND[1] - 2, 0),
            hits=90, hits_max=90, pinned=pinned))
    sensed.act(Attack(serial=ETTIN_SERIALS[0]))
    for i in range(kills):
        sensed.act(Attack(serial=ETTIN_SERIALS[i]))
        body.hurt(ETTIN_SERIALS[i], 999)
    for _ in range(ticks):
        sensed.observe()
    return body, sensed


def report_of(sensed, **kwargs) -> str:
    return render(sensed.snapshot(), **kwargs)


# --- [you] -----------------------------------------------------------------------


def test_the_you_line_says_whether_war_mode_is_on():
    """The server only swings in war mode, so `attack` doing nothing has one visible
    cause and the model has to be able to see it (`lib.rs:670`)."""
    body, sensed = sensed_fight(pinned=True)
    assert "war:off" in report_of(sensed).splitlines()[0]
    body.war = True
    sensed.observe()
    assert "war:on" in report_of(sensed).splitlines()[0]


def test_the_you_line_says_which_way_hp_is_going():
    """96/150 on the way down and 96 on the way up call for opposite decisions."""
    _, sensed = sensed_fight(ettins=2, ticks=20)
    you = report_of(sensed).splitlines()[0]
    assert "hp " in you
    assert "over" in you and "s)" in you, you
    assert "(-" in you, f"two ettins in melee should show a fall: {you}"


def test_an_unchanging_hp_says_nothing_rather_than_plus_zero():
    """A quiet day would otherwise carry `(+0 over 10s)` on every single report."""
    body = make_combat_world(ettins=0)
    sensed = SensedBody(body, tick_s=0.4)
    for _ in range(10):
        sensed.observe()
    assert "over" not in report_of(sensed).splitlines()[0]


# --- [threats] -------------------------------------------------------------------


def test_threats_lists_the_hostiles_with_distance_hp_and_notoriety():
    _, sensed = sensed_fight(ettins=2)
    threats = _section(report_of(sensed), "[threats]")
    assert threats[0].startswith("[threats] 2 hostile in sight")
    assert "dist 1" in threats[1]
    assert "notoriety 5 (enemy, orange)" in threats[1]
    assert "hp " in threats[1] and "%)" in threats[1]


def test_threats_never_lists_a_banker():
    """Hostility is `HOSTILE_NOTORIETY` and nothing else — a label, not a target choice."""
    body = make_combat_world(ettins=0)
    sensed = SensedBody(body, tick_s=0.4)
    sensed.observe()
    text = report_of(sensed)
    assert "[threats] (none in sight)" in text
    assert "Bertram the banker" in text  # still fully visible under [nearby mobiles]


def test_threats_marks_the_one_you_are_fighting():
    body, sensed = sensed_fight(ettins=2)
    body.act(Attack(serial=ETTIN_SERIALS[0]))
    sensed.observe()
    threats = _section(report_of(sensed), "[threats]")
    marked = [line for line in threats if "YOU ARE FIGHTING THIS ONE" in line]
    assert len(marked) == 1
    assert f"0x{ETTIN_SERIALS[0]:08X}" in marked[0]


def test_damage_taken_is_counted_on_the_player_not_on_the_creature():
    """`DamageEvent.serial` is who was HURT, not who swung (`contract.py::DamageEvent`).

    §6's example line hangs "hit you for 15, 12, 9" off one creature, which the wire
    cannot support: every hit you take arrives under YOUR serial and the attacker is
    simply not in the event. So the total lands on the header and each creature's line
    carries only what that creature has lost — reading the field the other way round
    would have the report attributing your own wounds to whichever mob it listed first.
    """
    _, sensed = sensed_fight(ettins=2, ticks=20)
    snap = sensed.snapshot()
    taken = [d for d in snap.damage if d[2] == WARRIOR_SERIAL]
    assert taken, "two ettins in melee for 20 observations should have landed hits"
    header = _section(render(snap), "[threats]")[0]
    assert f"you have taken {sum(d[3] for d in taken)} damage" in header


def test_the_damage_ring_is_deduped_on_seq():
    """The wire resends its whole buffer every poll; an accumulator fed two overlapping
    copies must still count each event once."""
    _, sensed = sensed_fight(ettins=1, ticks=20)
    snap = sensed.snapshot()
    doubled = dataclasses.replace(snap, damage=tuple(snap.damage) + tuple(snap.damage))
    assert render(doubled) == render(snap)


def test_a_fight_that_ended_stops_being_reported_as_damage_just_taken():
    """The window runs from NOW, not from the newest event — otherwise "you have taken 68
    damage in the last 10s" stays on the report four minutes after the fight ended."""
    _, sensed = sensed_fight(ettins=1, ticks=20)
    assert "you have taken" in _section(report_of(sensed), "[threats]")[0]
    sensed.body.creatures.clear()
    sensed.body.mobiles.pop(ETTIN_SERIALS[0], None)
    for _ in range(40):
        sensed.observe()
    assert "you have taken" not in _section(report_of(sensed), "[threats]")[0]


def test_a_snapshot_with_no_accumulated_ring_falls_back_to_the_observation():
    """`obs.recent_damage` is the whole capped buffer, and it is better than nothing."""
    _, sensed = sensed_fight(ettins=1, ticks=20)
    snap = sensed.snapshot()
    assert snap.obs.recent_damage
    bare = dataclasses.replace(snap, damage=())
    assert "you have taken" in _section(render(bare), "[threats]")[0]


# --- [nearby mobiles] -------------------------------------------------------------


def test_nearby_mobiles_gained_a_health_percentage():
    """A creature at 12% and one at full were the same line before v2."""
    body, sensed = sensed_fight(ettins=1, pinned=True)
    body.hurt(ETTIN_SERIALS[0], 45)
    sensed.observe()
    line = [x for x in _section(report_of(sensed), "[nearby mobiles]")
            if f"0x{ETTIN_SERIALS[0]:08X}" in x][0]
    assert "hp 45/90 (50%)" in line


# --- [corpses] ---------------------------------------------------------------------


def test_a_corpse_of_something_you_attacked_is_yours():
    _, sensed = sensed_fight(ettins=2, kills=1)
    corpses = _section(report_of(sensed), "[corpses]")
    assert len(corpses) == 2, corpses
    assert "YOURS" in corpses[1]
    assert f"you attacked 0x{ETTIN_SERIALS[0]:08X}" in corpses[1]


def test_a_corpse_you_never_attacked_says_so_instead():
    """On a shard other people's kills lie around, and "yours" is what looting reads."""
    body, sensed = sensed_fight(ettins=2, pinned=True)
    body.hurt(ETTIN_SERIALS[1], 999)  # died to something that was not us
    sensed.observe()
    corpses = _section(report_of(sensed), "[corpses]")
    assert "YOURS" not in "\n".join(corpses)
    assert "never attacked" in corpses[1]


def test_an_unopened_corpse_is_not_an_empty_one():
    """ServUO sends no contents until the corpse is double-clicked (`Corpse.Open`)."""
    _, sensed = sensed_fight(ettins=1, kills=1)
    corpses = _section(report_of(sensed), "[corpses]")
    assert "contents not seen yet" in corpses[1]


def test_no_corpses_renders_no_section_at_all():
    _, sensed = sensed_fight(ettins=1, pinned=True)
    assert "[corpses]" not in report_of(sensed)


# --- [kit] --------------------------------------------------------------------------


def test_kit_reads_the_four_things_a_warrior_is_ready_with():
    _, sensed = sensed_fight(ettins=1)
    kit = _section(report_of(sensed), "[kit]")[0]
    assert "a katana (worn, rank 5/5)" in kit
    assert "armour 6/6 worn" in kit
    assert "bandages 100" in kit
    assert "gold 50 in pack" in kit


def test_kit_shouts_when_the_sword_is_in_the_pack_rather_than_the_hand():
    """§1.2(c): the whole of anima2's §64.6 is a warrior carrying its armour."""
    body = make_combat_world(ettins=0, armed=False, armoured=False)
    body.items[0x900] = ItemView(serial=0x900, graphic=0x13FF, amount=1, pos=Position(),
                                 container=WARRIOR_PACK_SERIAL, layer=0, distance=0)
    sensed = SensedBody(body, tick_s=0.4)
    sensed.observe()
    kit = _section(report_of(sensed), "[kit]")[0]
    assert "IN YOUR PACK, not worn" in kit
    assert "armour 0/6 worn" in kit


# --- [buffs] -------------------------------------------------------------------------


def test_buffs_says_none_when_the_icon_bar_is_empty():
    _, sensed = sensed_fight(ettins=1)
    assert "[buffs] (none)" in report_of(sensed)


def test_a_buff_carries_its_name_and_its_timer():
    """`PlayerView.poisoned` is a boolean; lesser and deadly poison are not one problem."""
    _, sensed = sensed_fight(ettins=1)
    snap = sensed.snapshot()
    snap.obs.buffs = [BuffView(icon=1017, name="Lesser Poison", dur=18)]
    assert "[buffs] Lesser Poison (18s left)" in render(snap)


# --- [reflexes] -----------------------------------------------------------------------


def test_the_reflex_line_says_who_has_the_body_and_what_it_is_doing():
    """§3.3 path 3. Without it hp jumps 39 -> 118 with nothing in the conversation
    to explain it, and the model narrates a progress it did not make."""
    _, sensed = sensed_fight(ettins=1)
    state = (
        {"name": "survive", "reason": "hp 39/150, 1 hostile within 6", "since_tick": 100,
         "ticks": 12},
        {"survive": {"healing": True, "phase": "bandaging", "fled": 3}},
        (),
    )
    line = _section(render(dataclasses.replace(sensed.snapshot(), reflexes=state)),
                    "[reflexes]")[0]
    assert "survive HAS THE BODY" in line
    assert "hp 39/150, 1 hostile within 6" in line


def test_released_reflexes_are_quoted_newest_first_and_capped_at_three():
    _, sensed = sensed_fight(ettins=1)
    history = tuple(
        ReflexEpisode(name=f"r{i}", reason="", note=f"note {i}", took_at=0,
                      released_at=100 + i)
        for i in range(5)
    )
    text = render(dataclasses.replace(sensed.snapshot(), reflexes=(None, {}, history[-3:])),
                  day=DayStatus(tick=200, day_ticks=1200))
    line = [x for x in _section(text, "[reflexes]") if x.startswith("[reflexes] recent:")][0]
    assert line.index("r4") < line.index("r3") < line.index("r2")
    assert "r1" not in line and "r0" not in line
    assert "s ago" in line or "min ago" in line


def test_a_run_with_no_reflexes_renders_no_reflex_line():
    """A PoC episode has none, and an empty section would be a change to its report."""
    _, sensed = sensed_fight(ettins=1)
    assert "[reflexes]" not in report_of(sensed)


def test_a_reflex_view_can_be_handed_over_directly():
    """P1-B publishes `reflex_state()`; a caller with its own projection also works."""
    _, sensed = sensed_fight(ettins=1)
    views = (ReflexView(name="survive", holding=True, seconds=5.0, summary="bandaging"),)
    assert "survive HAS THE BODY, 5s in — bandaging" in render(
        dataclasses.replace(sensed.snapshot(), reflexes=views))


# --- [watchers] and [day] --------------------------------------------------------------


def test_watchers_renders_the_standing_alarms_and_nothing_when_there_are_none():
    _, sensed = sensed_fight(ettins=1)
    board = WatcherBoard()
    assert "[watchers]" not in render(sensed.snapshot(), watchers=board,
                                      day=DayStatus(tick=10, day_ticks=1200))
    board.note_wedge(10, (2587, 408))
    board.note_wedge(20, (2587, 408))
    text = render(sensed.snapshot(), watchers=board, day=DayStatus(tick=25, day_ticks=1200))
    assert "[watchers] WEDGED WALK — x2 at (2587,408)" in text


def test_watchers_shows_at_most_three_lines():
    """`FRAME OVERDUE` once printed 3,881 lines in one run (`village.py:1379-1382`)."""
    _, sensed = sensed_fight(ettins=1)
    board = WatcherBoard()
    board.note_wake(10, spent_usd=6.5, ticks_left=900)
    board.note_wake(11, spent_usd=8.5, ticks_left=890)
    board.note_wake(12, spent_usd=10.5, ticks_left=880)
    board.note_wedge(13, (1, 1))
    board.note_wedge(14, (1, 1))
    text = render(sensed.snapshot(), watchers=board, day=DayStatus(tick=15, day_ticks=1200))
    assert len([x for x in text.splitlines() if x.startswith("[watchers]")]) == 3


def test_a_plain_list_of_alarms_renders_too():
    _, sensed = sensed_fight(ettins=1)
    alarm = WatcherBoard().death.note(15, dead=True, pos=(1, 2))
    assert "[watchers] DIED — you died at (1,2) on tick 15" in render(
        sensed.snapshot(), watchers=[alarm])


def test_the_day_line_carries_the_clock_and_the_score():
    _, sensed = sensed_fight(ettins=1)
    day = DayStatus(tick=412, day_ticks=1200, deaths=0, kills=6, banked=0, running_max=0)
    line = _section(render(sensed.snapshot(), day=day), "[day]")[0]
    assert line == "[day] tick 412/1200 · deaths 0 · kills 6 · banked 0"


def test_a_running_max_that_disagrees_with_the_reading_is_shown():
    """A bridge restart can zero a number that was true (§12 R7)."""
    _, sensed = sensed_fight(ettins=1)
    day = DayStatus(tick=900, day_ticks=1200, kills=6, banked=0, running_max=430)
    assert "banked 0 (running max 430)" in render(sensed.snapshot(), day=day)


def test_no_day_and_no_watchers_means_neither_line():
    """A PoC episode is not having a run, and has nothing to say about one."""
    _, sensed = sensed_fight(ettins=1)
    text = report_of(sensed)
    assert "[day]" not in text and "[watchers]" not in text


# --- [bank box] ---------------------------------------------------------------------


def test_a_reconnect_closes_the_bank_box_in_the_model_s_own_words():
    """§6's `[bank box]` row and §3.2: after a restart the cursor is empty and the box
    is shut, and a model that is not told will `drop_into` a container that is not open."""
    _, sensed = sensed_fight(ettins=1, pinned=True)
    sensed.bank.box_serial = 0x402
    sensed.bank.opened_turn = 1
    sensed.invalidate_after_reconnect()
    line = [x for x in render(sensed.snapshot()).splitlines() if x.startswith("[bank box]")][0]
    assert "since you reconnected" in line
    assert "a banker has to open it" in line


# --- the budget -------------------------------------------------------------------------


def test_a_report_in_the_middle_of_a_fight_stays_inside_the_character_budget():
    """§2.5's ceiling, with every v2 section switched on at once.

    Four hostiles, two corpses, a reflex holding the body and one in the history, an
    alarm standing, a day line, and both the journal and `[last actions]` filled past
    their caps — the busiest report this project can produce short of a bank box with a
    hundred items in it, which `CONTAINER_CAP` already collapses.
    """
    body, sensed = sensed_fight(ettins=4, kills=2, extra=2, ticks=12)
    for i in range(JOURNAL_CAP + 4):
        sensed.record_action("attack", {"serial": ETTIN_SERIALS[0], "max_seconds": 60},
                             "interrupted", "survive took the body — hp 39/150", i)
    for i in range(JOURNAL_CAP + 4):
        body.inject_journal("Gareth the ironworker",
                            f"I have no {i} of those in stock right now")
    sensed.observe()
    board = WatcherBoard()
    board.note_wedge(390, (2587, 408))
    board.note_wedge(405, (2587, 408))
    snap = dataclasses.replace(
        sensed.snapshot(),
        reflexes=({"name": "survive", "reason": "hp 39/150, 3 hostiles within 6",
                   "since_tick": 400, "ticks": 12},
                  {"survive": {"healing": True, "phase": "bandaging"}},
                  (ReflexEpisode(name="recover_death", reason="", note="6 of 7 items",
                                 took_at=0, released_at=20),)),
    )
    text = render(snap, watchers=board,
                  day=DayStatus(tick=412, day_ticks=1200, kills=2, banked=143))
    assert text.startswith("[you]")
    assert "[threats] 4 hostile in sight" in text
    assert len([x for x in text.splitlines() if x.startswith("  0x4F")]) == 2
    assert "[watchers]" in text and "[reflexes]" in text and "[day]" in text
    assert len(text) <= MAX_COMBAT_REPORT_CHARS, (
        f"report is {len(text)} chars, budget is {MAX_COMBAT_REPORT_CHARS}\n{text}")


# --- Phase 2: what the report must NOT gain (PHASE2-IMPL §5.2) ----------------------


def test_the_report_never_renders_a_memory():
    """§5.2's decision, locked here because a snapshot cannot lock an ABSENCE.

    Phase 2 gives the model a memory and there is an obvious place to put a recalled
    lesson: the block it already reads after every tool call. §5.2 refuses, on two
    grounds that this assertion holds down together.

    The principle: every line of this report is an OBSERVATION — `[you]`, `[threats]`,
    `[corpses]`, and even `[reflexes]`, which is "your own body did this without you".
    A recalled lesson is not an observation, and a model that cannot tell what it saw
    from what it remembered is one step from the hallucinated progress PLAN §3.1-3
    exists to prevent.

    The arithmetic: a report rides on EVERY tool result (`tools/runner.py:216-221`).
    B1's days ran 46-62 tool calls, so a memory here is the same three lessons read
    fifty times, inside the 4,500-character budget the test below defends.

    So `[you wrote]` is rendered by `report.render_you_wrote` and called by the day
    controller for the opening and for a wake — twice a day, about one event — and
    never by `_Render`. `tests/test_canned_memory_day.py` owns the other half of this:
    that it does appear where it is supposed to.
    """
    from anima_agent.obs.report import render_you_wrote

    board = WatcherBoard()
    _body, sensed = sensed_fight(ettins=3, kills=2, ticks=12)
    text = render(sensed.snapshot(), watchers=board,
                  day=DayStatus(tick=412, day_ticks=1200, kills=2, banked=143))
    assert "[you wrote]" not in text
    assert "lessons/" not in text
    # And the renderer that WOULD have produced it exists and is not wired in — the
    # difference between "we decided not to" and "we never built it" (§13's discipline).
    assert render_you_wrote(["a lesson — lessons/a-lesson.md"]).startswith("[you wrote]")


def test_the_memory_renderer_drops_whole_lines_and_never_half_of_one():
    """§5.2's 400/1,200-character budgets. Half a lesson is a lesson that lies (§1.3)."""
    from anima_agent.obs.report import render_you_wrote

    lines = [f"lesson number {i} about ettins and the road north — lessons/l{i}.md"
             for i in range(6)]
    block = render_you_wrote(lines, budget=200)
    assert len(block) <= 200
    for line in block.splitlines():
        assert line.rstrip().endswith(".md") or "lesson number" in line
    assert "…" not in block


def test_the_memory_renderer_says_nothing_when_there_is_nothing():
    """An empty block is `""` and not a heading — §5.2's wake carries top-k only when
    the set changed, and an empty `[you wrote]` would be a line saying so."""
    from anima_agent.obs.report import render_you_wrote

    assert render_you_wrote([]) == ""
    assert render_you_wrote(["", "   "]) == ""


def _section(text: str, head: str) -> list[str]:
    """The heading line plus its indented body — one section of the report."""
    lines = text.splitlines()
    out: list[str] = []
    for line in lines:
        if line.startswith(head):
            out.append(line)
        elif out and line.startswith("  "):
            out.append(line)
        elif out:
            break
    if not out:
        pytest.fail(f"no {head} section in:\n{text}")
    return out

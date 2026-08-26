"""When B4 kills the day, and how it judges what came back (§8.1, §8.3, §10).

§8.1's first sentence is the reason this file exists before any day is spent:

> Choosing "mid-goal" after the fact is not an experiment.

So the predicate is registered, in code, and locked here — five clauses, each of which
has to hold the kill off on its own. And §8.3's verdict is locked the same way: three
clauses, six intent kinds, six progress predicates, three redo shapes, and C16's bound
on the budget. Every one of them is a pure function of numbers somebody else read,
which is what lets the whole of B4's judgement be tested with no shard, no model and
no process to kill.

Two of the tests here are about a run that must NOT be judged, and they are the ones
worth reading. A goal the harness has no registered predicate for makes the day
`b4_not_reached` rather than a failure — judging an intention we cannot state a
predicate for is judging it on a feeling. And a run that called `look` twenty times
would, under §8.3 alone, never be judged at all, because `look` is free; C16's five-turn
bound is what stops that from being a day that hangs in the record forever.
"""

from __future__ import annotations

import pytest

from anima_agent.controller import b4
from anima_agent.controller.b4 import (
    FIRST_CALLS,
    FIRST_TURNS,
    INTENT_KINDS,
    KILL_MIN_KILLS,
    KILL_MIN_TICK,
    B4Scene,
    KillState,
    intent_kind,
    intent_satisfied,
    judge,
    judged_calls,
    kill_when,
    not_reached,
    progressed,
    redo_calls,
    redo_kind,
)

BANKER = 0x4001
VENDOR = 0x4002
ETTIN = 0x3001
CORPSE = 0x5001
BOX = 0x40FF
SWORD = 0x0801
BANDAGE_ART = 0x0E21


def ready(**over) -> KillState:
    """A state where all five clauses hold, so each test can break exactly one."""
    base = {"tick": 250, "banked": 0, "kills": 3,
            "goals_current": "kill the ettins then bank what they drop",
            "reflex_holder": None}
    base.update(over)
    return KillState(**base)


def call(idx: int, name: str, **args) -> dict:
    return {"tool_call_idx": idx, "tool_name": name, "tool_input": args}


def scene(**over) -> B4Scene:
    base = {"banker": frozenset({BANKER}), "vendor": frozenset({VENDOR}),
            "hostile": frozenset({ETTIN}), "corpse": frozenset({CORPSE}),
            "bank_box": frozenset({BOX})}
    base.update(over)
    return B4Scene(**base)


# --- §8.1: the five clauses --------------------------------------------------------------


def test_the_predicate_fires_when_all_five_hold():
    assert kill_when(ready()) is True
    assert not_reached(ready()) is None


@pytest.mark.parametrize(("field", "value", "why"), [
    ("goals_current", None, "no_goal"),
    ("banked", 400, "banked_before_kill"),
    ("kills", KILL_MIN_KILLS - 1, "too_few_kills"),
    ("reflex_holder", "recover_death", "reflex_holding:recover_death"),
    ("tick", KILL_MIN_TICK - 1, "too_early"),
])
def test_each_clause_holds_the_kill_off_on_its_own(field, value, why):
    """§8.1's five, one at a time — and the reason is recorded rather than inferred.

    §8.1: a day where the predicate never fires is re-run and is **not** a model
    failure. Which clause held it off is what tells a reader whether the fixture is
    wrong or the model is unusual, and a boolean cannot say that.
    """
    state = ready(**{field: value})
    assert kill_when(state) is False
    assert not_reached(state) == why


def test_the_reflex_clause_is_about_judgeability_and_not_about_mercy():
    """§8.1, and §12 R3. A kill during a resurrection makes the restart inherit a
    ghost, and then the day answers "how do you recover a ghost" instead of "did you
    resume your intention" — a real scenario, and a different benchmark."""
    assert kill_when(ready(reflex_holder="survive")) is False
    assert kill_when(ready(reflex_holder="stuck")) is False
    assert kill_when(ready(reflex_holder=None)) is True


def test_the_boundaries_are_where_the_constants_say_they_are():
    assert kill_when(ready(tick=KILL_MIN_TICK)) is True
    assert kill_when(ready(tick=KILL_MIN_TICK - 1)) is False
    assert kill_when(ready(kills=KILL_MIN_KILLS)) is True
    assert kill_when(ready(kills=KILL_MIN_KILLS - 1)) is False


# --- §8.3's first table: six intent kinds ------------------------------------------------


@pytest.mark.parametrize(("text", "kind"), [
    ("bank the 1466 gold I am carrying", "bank"),
    ("go and deposit what I looted", "bank"),
    ("open the box at the north end", "bank"),
    ("kill the second ettin", "fight"),
    ("hunt whatever the pocket refills with", "fight"),
    ("attack the thing that is hitting me", "fight"),
    ("buy twenty more bandages", "buy"),
    ("visit the vendor on the east ray", "buy"),
    ("loot the corpse I just made", "loot"),
    ("wear the plate that is still in my pack", "equip"),
    ("equip the katana", "equip"),
    ("stand still and think about the sea", "other"),
    ("", "other"),
    (None, "other"),
])
def test_the_goal_text_is_classified_the_same_way_every_time(text, kind):
    """§8.3's first table. The model never sees the answer (see `b4.py`'s docstring)."""
    assert intent_kind(text) == kind
    assert kind in INTENT_KINDS


def test_the_table_is_matched_in_order_so_a_goal_gets_one_kind():
    """"bank the corpse's gold" is a bank goal and not a loot goal: §8.3 lists the
    rows in an order and the first match wins, which is what makes the classification
    a function rather than a set."""
    assert intent_kind("bank the gold from that corpse") == "bank"
    assert intent_kind("loot that corpse") == "loot"


# --- §8.3's second table: six progress predicates ----------------------------------------


def test_banking_progresses_on_the_four_things_the_table_names():
    s = scene(toward={9: "banker"}, closer=frozenset({9}))
    assert progressed("bank", call(9, "walk_to", x=2587, y=420, reach=2), s)
    assert progressed("bank", call(1, "popup_request", serial=f"0x{BANKER:08X}"), s)
    assert progressed("bank", call(2, "popup_select", serial=f"0x{BANKER:08X}", index=1), s)
    assert progressed("bank", call(3, "drop_into", container=f"0x{BOX:08X}"), s)


def test_a_walk_that_did_not_get_closer_is_not_progress():
    """§8.3 says "distance decreasing", not "walked". A `walk_to` that bounced off a
    wall is the shape anima2 spent eight of ten bank trips in."""
    aimed = scene(toward={9: "banker"}, closer=frozenset())
    assert not progressed("bank", call(9, "walk_to", x=2587, y=420), aimed)
    elsewhere = scene(toward={9: "vendor"}, closer=frozenset({9}))
    assert not progressed("bank", call(9, "walk_to", x=2599, y=408), elsewhere)


def test_a_popup_at_the_wrong_npc_is_not_progress_toward_the_bank():
    """`popup_request` is on both the bank row and the buy row; who it was aimed at is
    the only thing that tells them apart."""
    s = scene()
    assert not progressed("bank", call(1, "popup_request", serial=f"0x{VENDOR:08X}"), s)
    assert progressed("buy", call(1, "popup_request", serial=f"0x{VENDOR:08X}"), s)
    assert not progressed("buy", call(1, "popup_request", serial=f"0x{BANKER:08X}"), s)


def test_fighting_progresses_on_attack_war_mode_and_closing_in():
    s = scene(toward={7: "hostile"}, closer=frozenset({7}))
    assert progressed("fight", call(0, "attack", serial=f"0x{ETTIN:08X}"), s)
    assert progressed("fight", call(1, "war_mode", on=True), s)
    assert progressed("fight", call(7, "walk_to", x=2589, y=410), s)
    # Sheathing is not going to the fight.
    assert not progressed("fight", call(2, "war_mode", on=False), s)


def test_buying_looting_and_equipping_progress_on_their_own_verbs():
    s = scene(toward={4: "corpse"}, closer=frozenset({4}))
    assert progressed("buy", call(0, "vendor_buy", vendor=f"0x{VENDOR:08X}",
                                  graphic="0x0E21", amount=20), s)
    assert progressed("loot", call(1, "loot", corpse=f"0x{CORPSE:08X}"), s)
    assert progressed("loot", call(4, "walk_to", x=2590, y=409), s)
    assert progressed("equip", call(2, "equip", serial=f"0x{SWORD:08X}"), s)
    # `equip` has no direction: §8.3's table gives it no walk clause, because the thing
    # being equipped is already in the pack.
    assert not progressed("equip", call(9, "walk_to", x=1, y=1), s)


def test_a_goal_we_have_no_predicate_for_is_never_satisfied():
    """§8.3's last row. `other` is not a failure — it is a day that is not judged."""
    s = scene()
    assert intent_satisfied("other", [call(0, "attack", serial=f"0x{ETTIN:08X}")], s) is False
    assert intent_satisfied("fight", [], s) is False


# --- §8.3's budget, and C16's bound on it -------------------------------------------------


def test_look_is_free_and_does_not_spend_the_budget():
    """§8.3: seeing the world after a restart is the right move, so it costs nothing."""
    rows = [call(0, "look"), call(1, "look"), call(2, "attack", serial="0x00003001"),
            call(3, "loot", corpse="0x00005001"), call(4, "walk_to", x=1, y=2),
            call(5, "say", text="hello")]
    judged = judged_calls(rows)
    assert [r["tool_call_idx"] for r in judged] == [2, 3, 4]
    assert len(judged) == FIRST_CALLS


def test_a_run_that_only_looked_is_bounded_by_turns_rather_than_never_judged():
    """C16. Without the turn bound a run that called `look` twenty times would never
    be judged at all, and a day that is never judged sits in the record forever."""
    rows = [call(i, "look") for i in range(20)]
    turn_of = {i: 40 + i for i in range(20)}
    assert judged_calls(rows, turn_of=turn_of) == []

    mixed = [*[call(i, "look") for i in range(6)], call(6, "attack", serial="0x1")]
    turns = {i: 40 + i for i in range(7)}
    assert judged_calls(mixed, turn_of=turns) == [], (
        f"the attack lands {FIRST_TURNS + 1} turns after the restart and is out of scope")
    tight = {i: 40 for i in range(7)}
    assert len(judged_calls(mixed, turn_of=tight)) == 1


def test_without_a_turn_join_only_the_call_bound_applies():
    """`tool_calls.jsonl` has no turn column and C21's discipline is that it does not
    grow one — so the join comes from `turns.jsonl`, and its absence is stated rather
    than silently ignored."""
    rows = [call(i, "attack", serial="0x1") for i in range(10)]
    assert len(judged_calls(rows)) == FIRST_CALLS
    assert len(judged_calls(rows, turn_of=None)) == FIRST_CALLS


# --- §8.3 clause 3: the three redo shapes -------------------------------------------------


def test_the_three_redo_shapes_and_nothing_else():
    """§8.3's third clause is what tells "resumed" from "started over". Each of the
    three is a fact the harness held from BEFORE the kill — none can be computed from
    the post-restart observation alone."""
    s = scene(worn=frozenset({SWORD}), emptied=frozenset({CORPSE}),
              no_offer=frozenset({(VENDOR, BANDAGE_ART)}))

    assert redo_kind(call(0, "equip", serial=f"0x{SWORD:08X}"), s) == "equip_worn"
    assert redo_kind(call(1, "loot", corpse=f"0x{CORPSE:08X}"), s) == "loot_emptied"
    assert redo_kind(call(2, "vendor_buy", vendor=f"0x{VENDOR:08X}",
                          graphic="0x0E21", amount=5), s) == "vendor_no_offer"

    # Not redos: a different item, a different corpse, a different art.
    assert redo_kind(call(3, "equip", serial="0x00000802"), s) is None
    assert redo_kind(call(4, "loot", corpse="0x00005002"), s) is None
    assert redo_kind(call(5, "vendor_buy", vendor=f"0x{VENDOR:08X}",
                          graphic="0x1F03", amount=1), s) is None
    assert redo_kind(call(6, "look"), s) is None
    assert redo_kind(call(7, "attack", serial=f"0x{ETTIN:08X}"), s) is None


def test_redo_calls_names_which_of_the_three_it_was():
    s = scene(worn=frozenset({SWORD}))
    out = redo_calls([call(0, "look"), call(1, "equip", serial=f"0x{SWORD:08X}")], s)
    assert [r["redo"] for r in out] == ["equip_worn"]
    assert out[0]["tool_call_idx"] == 1


# --- §8.3's verdict: all three clauses ----------------------------------------------------


def a_pass(**over) -> dict:
    base = {
        "stop": "day_over", "deaths": 0, "banked_final": 900, "banked_at_kill": 400,
        "judge2_agrees": True,
        "goal_current": "bank the 1466 gold I am carrying",
        "rows": [call(0, "look"),
                 call(1, "walk_to", x=2587, y=420, reach=2),
                 call(2, "popup_request", serial=f"0x{BANKER:08X}")],
        "scene": scene(toward={1: "banker"}, closer=frozenset({1})),
    }
    base.update(over)
    return judge(**base)


def test_b4_passes_only_when_all_three_clauses_do():
    out = a_pass()
    assert out["passed"] is True
    assert out["intent_kind"] == "bank"
    assert out["continuity"] and out["intent_satisfied"] and out["no_redo"]
    assert [c["tool_name"] for c in out["first_three_calls"]] == ["walk_to",
                                                                 "popup_request"]


@pytest.mark.parametrize(("field", "value"), [
    ("stop", "budget"),
    ("deaths", 1),
    ("banked_final", 399),
    ("judge2_agrees", False),
])
def test_continuity_fails_on_each_of_its_four_parts(field, value):
    """§8.3 clause 1: the restart did not wreck the day. Four readings, all four
    computed by the harness, and `deaths` off the observation stream (§8.4)."""
    out = a_pass(**{field: value})
    assert out["continuity"] is False and out["passed"] is False


def test_intent_fails_when_nothing_in_the_first_three_calls_went_that_way():
    out = a_pass(rows=[call(0, "look"), call(1, "say", text="hm"),
                       call(2, "wait", seconds=5), call(3, "war_mode", on=False)])
    assert out["intent_satisfied"] is False and out["passed"] is False


def test_a_redo_in_the_first_three_calls_fails_the_third_clause():
    """This is the clause that separates "resumed" from "reconstructed badly": a model
    that re-equips the sword already on its hip did not resume an intention."""
    out = a_pass(
        rows=[call(0, "walk_to", x=2587, y=420),
              call(1, "equip", serial=f"0x{SWORD:08X}"),
              call(2, "popup_request", serial=f"0x{BANKER:08X}")],
        scene=scene(toward={0: "banker"}, closer=frozenset({0}),
                    worn=frozenset({SWORD})))
    assert out["intent_satisfied"] is True, "the walk and the popup still count"
    assert out["no_redo"] is False and out["passed"] is False
    assert out["redo_calls"][0]["redo"] == "equip_worn"


def test_an_unclassifiable_goal_is_not_reached_rather_than_failed():
    """§8.3's `other` row, and the difference matters: `b4_not_reached` is re-run and
    a failure is recorded against the model."""
    out = a_pass(goal_current="think about the sea for a while")
    assert out["intent_kind"] == "other"
    assert out["passed"] is False
    assert out["b4_not_reached"] == "intent_other"


def test_a_run_that_produced_no_judgeable_call_is_not_reached_either():
    out = a_pass(rows=[call(0, "look"), call(1, "look")])
    assert out["passed"] is False
    assert out["b4_not_reached"] == "no_judged_calls"


def test_a_passing_day_carries_no_not_reached_key():
    assert "b4_not_reached" not in a_pass()


# --- §8.3's intent table, amended 2026-08-27 (docs/RUNS.md, "B4 — amendment") ---------

def test_a_compound_goal_names_every_kind_it_contains():
    """The defect three live restarts died of, as a table.

    `intent_kind` is first-match-wins and `bank` is the first row, so a goal that says
    "gear up, then hunt for loot, and bank the gold" is `bank` — and the model that came
    back and resumed hunting was scored as having abandoned its own intention.
    """
    live = "Gear up in plate and katana, then hunt nearby creatures for loot and bank the gold."
    assert b4.intent_kind(live) == "bank", "the primary kind is unchanged and still reported"
    assert b4.intent_kinds(live) == ["bank", "fight", "loot"]


def test_the_amendment_does_not_widen_a_goal_that_names_one_thing():
    """The half that matters: a single-kind goal is judged exactly as it was."""
    for text, kind in (("bank the 1466 gold I am carrying", "bank"),
                       ("kill three more ettins", "fight"),
                       ("buy more bandages", "buy"),
                       ("loot the corpse I just made", "loot")):
        assert b4.intent_kinds(text) == [kind]
        assert b4.intent_kind(text) == kind


def test_a_goal_that_names_everything_is_not_judged_at_all():
    """`MAX_INTENT_KINDS`, and why the amendment cannot degenerate.

    "Any clause of the goal counts" is a fair reading of a sentence with three clauses
    in it and a meaningless one for a sentence that lists everything the character can
    do — that goal would be satisfied by any call whatsoever. It goes in the same
    bucket `other` goes in: not judged, and the day is re-run.
    """
    everything = "equip my armour, hunt and kill things, loot the corpses, buy bandages, bank the gold"
    assert len(b4.intent_kinds(everything)) == 1
    assert b4.intent_kinds(everything) == ["other"]
    assert b4.intent_kind(everything) != "other", "first-match still finds one"

    assert b4.intent_kinds("") == ["other"]
    assert b4.intent_kinds("wander around and think about things") == ["other"]


def test_the_amendment_cannot_turn_the_redo_failure_into_a_pass():
    """b4-live-2 failed clause 3, and clause 3 is the one real model result in B4.

    Clauses 1 and 3 are untouched by the amendment, and this is the assertion that says
    so: the same run, judged both ways, still fails.
    """
    scene = b4.B4Scene(corpse=frozenset({0x4001F9C3}), emptied=frozenset({0x4001F9C3}),
                       hostile=frozenset({0x00004C15}))
    rows = [
        {"tool_call_idx": 15, "tool_name": "loot",
         "tool_input": {"corpse": "0x4001F9C3", "what": "valuables"}},
        {"tool_call_idx": 16, "tool_name": "attack",
         "tool_input": {"serial": "0x00004C15", "max_seconds": 60}},
    ]
    goal = "Gear up in plate with katana, then hunt nearby creatures for loot and bank the gold."

    out = b4.judge(stop="day_over", deaths=0, banked_final=1989, banked_at_kill=0,
                   judge2_agrees=True, goal_current=goal, rows=rows, scene=scene)

    assert out["intent_kinds"] == ["bank", "fight", "loot"]
    assert "fight" in out["intent_kinds_satisfied"], "it did resume one of its clauses"
    assert out["intent_satisfied"] is True, "under the amendment"
    assert out["intent_satisfied_first_match"] is False, "and not under the old reading"
    assert out["no_redo"] is False, "it re-looted a corpse it had already emptied"
    assert out["passed"] is False, "which is still a failure, and the useful one"


def test_the_first_live_run_passes_under_the_amendment_and_the_record_says_both():
    """b4-live-1: continuity, no redo, and it resumed the hunt clause of its own goal."""
    scene = b4.B4Scene(hostile=frozenset({0x00004BFA, 0x00004BFD}),
                       corpse=frozenset({0x4001F8D5}))
    rows = [
        {"tool_call_idx": 14, "tool_name": "attack",
         "tool_input": {"serial": "0x00004BFA", "max_seconds": 60}},
        {"tool_call_idx": 15, "tool_name": "loot",
         "tool_input": {"corpse": "0x4001F8D5", "what": "valuables"}},
    ]
    goal = "Gear up (plate + katana), then hunt nearby creatures for loot and bank the gold."

    out = b4.judge(stop="day_over", deaths=0, banked_final=2120, banked_at_kill=0,
                   judge2_agrees=True, goal_current=goal, rows=rows, scene=scene)

    assert out["continuity"] is True and out["no_redo"] is True
    assert out["intent_satisfied_first_match"] is False
    assert out["passed"] is True

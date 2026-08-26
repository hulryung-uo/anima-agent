"""§12's checklist, applied to rows rather than to a reader's patience.

Every check here decides whether a failed run counts against the model. That makes the
false positives and the false negatives asymmetric and both bad: a check that fires on a
healthy run buries a real model result under a phantom harness bug, and a check that
misses buries a harness bug under "the model failed". So each one is tested twice —
once on the shape it is meant to catch, and once on the healthy run it must stay quiet
about.

The healthy run is the canned popup trip, driven for real. If the checklist fires on a
trip that provably works, the checklist is wrong.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

from anima_agent.controller.episode import run
from anima_agent.llm.backend import EpisodeResult
from anima_agent.scenarios import mock_bank

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import classify as classify_mod  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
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


class CannedBackend:
    name = "canned"

    def __init__(self, calls) -> None:
        self.calls = calls

    def run_episode(self, *, system, goal, tools, runner, max_turns, wall_s, log):
        for i, (tool, args) in enumerate(self.calls, start=1):
            runner.dispatch(tool, args)
            log.turn({"turn": i, "message_id": f"m{i}", "tool_uses": []})
        return EpisodeResult(turns=len(self.calls), tool_calls=len(self.calls),
                             stop="done", backend={"name": "canned"})


def rows(*records) -> list[dict]:
    """Fill in the columns every check reads, so a test only states what it is about.

    The default `tool_input` differs per row so that a test about check (e) or (f) does
    not accidentally build three identical calls and trip check (b) as well. A test that
    is about (b) says so by passing the arguments itself.
    """
    out = []
    for i, record in enumerate(records):
        row = {"tool_call_idx": i, "tool_name": "look", "tool_input": {"seq": i},
               "outcome_kind": "done", "ok": True, "result_text": "",
               "report_before": "", "judge_value_after": 0}
        row.update(record)
        out.append(row)
    return out


def checks(findings) -> list[str]:
    return sorted({f.check for f in findings})


# --- the control: a trip that works must be silent ---------------------------------


@pytest.fixture
def healthy(tmp_path):
    """A real, passing scenario-M run — the thing the checklist must not flag."""
    ep = run(MOCK_BANK, CannedBackend(POPUP_TRIP), runs_root=tmp_path / "runs")
    assert ep.verdict.passed
    return ep.log.run_dir


def test_a_working_trip_is_classified_as_a_model_result(healthy):
    result = classify_mod.classify_run(healthy)
    assert result.findings == [], result.summary()
    assert result.verdict_class == "model"
    assert result.calls == 6
    assert result.meta["verdict"]["passed"] is True


def test_the_summary_carries_what_a_reader_needs_first(healthy):
    text = classify_mod.classify_run(healthy).summary()
    assert "6 calls" in text and "stop=done" in text
    assert "verdict=PASS -> model" in text


# --- (a) a reason that contradicts the report -----------------------------------------


def test_a_says_the_cursor_is_empty_while_the_report_shows_gold_in_hand():
    """Two parts of this harness disagreeing about the same fact. No amount of reading
    the transcript would establish that faster than one string comparison."""
    found = classify_mod.classify_rows(rows({
        "tool_name": "drop_into", "outcome_kind": "refused",
        "result_text": "refused: your cursor is empty — pick_up something first",
        "report_before": "[you] Anima\n[in hand] 0x00000800 gold x250 (lifted)\n"}))
    assert checks(found) == ["a"]
    assert "report said [in hand]" in found[0].detail


def test_a_says_the_cursor_is_full_while_the_report_shows_it_empty():
    found = classify_mod.classify_rows(rows({
        "tool_name": "pick_up", "outcome_kind": "refused",
        "result_text": "cursor already holds 0x00000800 — drop_into or drop_at it first",
        "report_before": "[in hand] (nothing)\n"}))
    assert checks(found) == ["a"]


def test_a_says_no_menu_while_the_report_showed_one():
    found = classify_mod.classify_rows(rows({
        "tool_name": "popup_select", "outcome_kind": "refused",
        "result_text": "refused: no open menu",
        "report_before": "[open ui] popup: for 0x00002001 (fetched at dist 2) · "
                         "target cursor: none · gumps: none\n"}))
    assert checks(found) == ["a"]


def test_a_calls_a_serial_unknown_that_the_report_had_just_listed():
    found = classify_mod.classify_rows(rows({
        "tool_name": "drop_into", "outcome_kind": "refused",
        "result_text": "unknown serial 0x00000A01: not in current observation — call look",
        "report_before": "[bank box] 0x00000A01 (container, worn on you) open (0 items)\n"}))
    assert checks(found) == ["a"]
    assert "it is in the report" in found[0].detail


def test_a_says_the_box_was_closed_while_the_report_said_it_was_open():
    found = classify_mod.classify_rows(rows({
        "tool_name": "drop_into", "outcome_kind": "bounced",
        "result_text": "bounced: 0x00000800 is back in backpack 0x00000401 "
                       "(bank box was closed — you walked after opening it; re-open it)",
        "report_before": "[bank box] 0x00000A01 (container, worn on you) open (0 items), "
                         "opened 1 action ago, you have not moved since\n"}))
    assert checks(found) == ["a"]


def test_a_stays_quiet_when_the_reason_agrees_with_the_report():
    """The same bounce, after a walk that the report reported. Nothing is wrong here and
    the checklist must say so, or every honest bounce becomes a phantom harness bug."""
    found = classify_mod.classify_rows(rows({
        "tool_name": "drop_into", "outcome_kind": "bounced",
        "result_text": "bounced: 0x00000800 is back in backpack 0x00000401 "
                       "(bank box was closed — you walked after opening it; re-open it)",
        "report_before": "[bank box] 0x00000A01 visible but CLOSED since you walked "
                         "(drops will bounce; re-open it)\n[in hand] (nothing)\n"}))
    assert found == []


def test_a_only_looks_at_results_that_state_a_reason():
    """A successful call has no reason to contradict, so it is not examined at all."""
    found = classify_mod.classify_rows(rows({
        "outcome_kind": "done", "result_text": "refused: your cursor is empty",
        "report_before": "[in hand] 0x00000800 gold x250\n"}))
    assert found == []


# --- (b) the same call three times running ---------------------------------------------


def test_b_catches_three_identical_calls_in_a_row():
    call = {"tool_name": "walk", "tool_input": {"dir": 2, "steps": 3}}
    found = classify_mod.classify_rows(rows(call, call, call))
    assert checks(found) == ["b"]
    assert found[0].tool_call_idx == 2, "flagged on the third, not the first"


def test_b_does_not_fire_on_two_or_on_an_interrupted_run():
    call = {"tool_name": "walk", "tool_input": {"dir": 2, "steps": 3}}
    other = {"tool_name": "look", "tool_input": {}}
    assert classify_mod.classify_rows(rows(call, call)) == []
    assert classify_mod.classify_rows(rows(call, call, other, call)) == []


def test_b_distinguishes_the_same_tool_with_different_arguments():
    """Three walks in three directions is navigation, not a loop."""
    found = classify_mod.classify_rows(rows(
        {"tool_name": "walk", "tool_input": {"dir": 0, "steps": 1}},
        {"tool_name": "walk", "tool_input": {"dir": 2, "steps": 1}},
        {"tool_name": "walk", "tool_input": {"dir": 4, "steps": 1}}))
    assert found == []


# --- (c) the box was opened and no serial followed ---------------------------------------


def test_c_catches_an_open_bankbox_that_produced_no_box():
    found = classify_mod.classify_rows(rows(
        {"tool_name": "popup_select", "outcome_kind": "done",
         "result_text": "selected [1] Open Bankbox on 0x00002001. nothing observable changed"},
        {"tool_name": "look", "report_before": "[bank box] not visible\n"}))
    assert checks(found) == ["c"]


def test_c_is_quiet_when_the_box_turns_up():
    found = classify_mod.classify_rows(rows(
        {"tool_name": "popup_select", "outcome_kind": "done",
         "result_text": "selected [1] Open Bankbox on 0x00002001. bank box 0x00000A01 open"},
        {"tool_name": "pick_up",
         "report_before": "[bank box] 0x00000A01 (container, worn on you) open (0 items)\n"}))
    assert found == []


def test_c_ignores_a_selection_that_already_said_it_did_nothing():
    """`no_change` with a distance in it is the documented silent-failure answer, not a
    harness bug — the tool told the model exactly what happened."""
    found = classify_mod.classify_rows(rows(
        {"tool_name": "popup_select", "outcome_kind": "no_change",
         "result_text": "selected [1] but no bank confirmation within 3 ticks "
                        "(dist 16; this entry needs ≤12)"}))
    assert found == []


# --- (d) schema ---------------------------------------------------------------------------


def test_d_catches_a_rejected_input():
    found = classify_mod.classify_rows(rows({
        "outcome_kind": "schema_rejected", "ok": False,
        "result_text": "Input validation error: 9 is greater than the maximum of 7"}))
    assert checks(found) == ["d"]
    assert "Input validation error" in found[0].detail


# --- (e) banked went up and came back down --------------------------------------------------


def test_e_catches_a_deposit_that_was_taken_back():
    found = classify_mod.classify_rows(
        rows({"judge_value_after": 0}, {"judge_value_after": 250},
             {"judge_value_after": 0}))
    assert checks(found) == ["e"]
    assert "banked fell 250->0" in found[0].detail
    assert "a bounce or a closed box" in found[0].detail


def test_e_reads_the_same_fall_differently_when_the_bridge_restarted():
    """§10.1: without a restart the gold moved; with one, the observation did. The same
    numbers mean different things and the finding has to say which."""
    found = classify_mod.classify_rows(
        rows({"judge_value_after": 250}, {"judge_value_after": 0}),
        meta={"bridge_restarts": 2})
    assert "2 bridge restart(s)" in found[0].detail
    assert "transport/fixture" in found[0].detail


def test_e_is_quiet_on_a_number_that_only_goes_up():
    assert classify_mod.classify_rows(
        rows({"judge_value_after": 0}, {"judge_value_after": 100},
             {"judge_value_after": 250})) == []


# --- (f) an unresolved cliloc label ------------------------------------------------------------


def test_f_catches_a_report_that_could_not_name_a_menu_entry():
    """`#3006105` in a report means the Cliloc table is missing — a fixture problem the
    model can do nothing about (§6)."""
    found = classify_mod.classify_rows(rows({
        "report_before": "[open ui] popup for 0x00002001: [0] #3006123 [1] #3006105\n"}))
    assert checks(found) == ["f"]
    assert len(found) == 2, "one per distinct unresolved label"


def test_f_is_quiet_when_the_labels_resolved():
    found = classify_mod.classify_rows(rows({
        "report_before": "[open ui] popup for 0x00002001: [0] Open Paperdoll "
                         "[1] Open Bankbox\n"}))
    assert found == []


# --- the CLI ---------------------------------------------------------------------------------


def test_the_cli_prints_a_line_per_run_and_exits_zero(healthy):
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "classify.py"), str(healthy)],
        capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 0, done.stderr
    assert "verdict=PASS -> model" in done.stdout
    assert "HARNESS" not in done.stdout


def test_the_cli_emits_the_numbers_runs_md_records(healthy):
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "classify.py"), str(healthy), "--json"],
        capture_output=True, text=True, cwd=REPO)
    payload = json.loads(done.stdout)[0]
    assert payload["class"] == "model" and payload["checks"] == []
    assert payload["calls"] == 6 and payload["turns"] == 6
    assert payload["verdict"]["passed"] is True
    assert "wall_elapsed_s" in payload


def test_the_cli_says_out_loud_when_a_run_was_the_harnesss_fault(tmp_path):
    run_dir = tmp_path / "mock_bank-20260825-000000"
    run_dir.mkdir()
    (run_dir / "tool_calls.jsonl").write_text("\n".join(json.dumps(r) for r in rows(
        {"outcome_kind": "schema_rejected", "ok": False,
         "result_text": "Input validation error: bad dir"})) + "\n")
    (run_dir / "meta.json").write_text(json.dumps({"verdict": {"passed": False}}))

    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "classify.py"), str(run_dir)],
        capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 0
    assert "1/1 classified as HARNESS" in done.stdout
    assert "do not count as model failures" in done.stdout


# --- (m): reflection fell back, so a template wrote the day's lessons (§8.5) -----------


def day_meta(**reflect) -> dict:
    """A clean day's `meta.json`, with a `reflect` block a test can bend.

    Clean matters here: (m) is the only check in the list that is about WHO wrote
    something rather than about what happened, so every one of these has to be built on
    a day that no other check would fire on — otherwise "the classifier caught it" would
    not be a statement about (m).
    """
    meta = {"day": {"deaths": 0, "kills": 4, "reflex_fired": {}, "spent_usd": 1.2,
                    "banked": 1466, "ticks": 1200, "day_ticks": 1200, "wakes": 2,
                    "cost_thresholds": [6.0, 8.0, 10.0]},
            "stop": "day_over",
            "verdict": {"b1_passed": True, "banked": 1466}}
    if reflect:
        meta["reflect"] = reflect
    return meta


def test_m_catches_a_day_whose_lessons_a_heuristic_wrote():
    """P2-D's completion criterion, from the classifier's end: a fallback fired, so the
    day is a memory-layer defect and not a model result (§2.5 (3), §8.5)."""
    meta = day_meta(enabled=True, fired=3, fallbacks=1)
    findings = classify_mod.classify_day(meta)
    assert checks(findings) == ["m"]
    detail = findings[0].detail
    assert "1 of 3" in detail and "reflect-fallback" in detail


def test_m_is_quiet_on_a_day_where_the_model_wrote_every_lesson():
    assert classify_mod.classify_day(day_meta(enabled=True, fired=3, fallbacks=0)) == []


def test_m_is_quiet_when_reflection_was_switched_off():
    """§13 C20: `--memory none` turns L3 off, and a day that never reflected has no
    fallbacks by construction. Reading `fallbacks` without reading `enabled` first would
    be harmless here and wrong the moment a stale block is left in `meta.json`."""
    meta = day_meta(enabled=False, fired=0, fallbacks=2)
    assert classify_mod.classify_day(meta) == []


def test_m_is_quiet_on_a_day_that_had_no_reflect_block_at_all():
    """Every Phase 0 and Phase 1 run is this shape, and none of them is a defect."""
    assert classify_mod.classify_day(day_meta()) == []


def test_m_does_not_change_what_the_other_checks_say():
    meta = day_meta(enabled=True, fired=2, fallbacks=1)
    meta["day"]["deaths"] = 1
    meta["day"]["reflex_fired"] = {"survive": 2}
    assert checks(classify_mod.classify_day(meta)) == ["g", "m"]


def test_m_makes_the_day_a_harness_result_end_to_end(tmp_path):
    run_dir = tmp_path / "warrior_day-20260826-000000"
    run_dir.mkdir()
    (run_dir / "meta.json").write_text(json.dumps(
        day_meta(enabled=True, fired=2, fallbacks=1)))
    result = classify_mod.classify_run(run_dir)
    assert result.checks_hit == ["m"]
    assert result.verdict_class == "harness"
    assert "m" in classify_mod.CATEGORIES


def test_the_cli_rejects_something_that_is_not_a_run_directory(tmp_path):
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "classify.py"), str(tmp_path / "nope")],
        capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 2
    assert "not a run directory" in done.stderr


# --- D23: (a) must not excuse the model for asking about something it just banked ----

def _report(*, last_actions: str = "", present: str = "") -> str:
    return (
        "[you] Anima (0x00004BF4)  hp 150/150  pos (2587,408)\n"
        f"{present}"
        "[your backpack 0x4001F871] (container, worn on you)\n"
        "  0x40020090 gold x1280\n"
        "[last actions]\n"
        f"{last_actions}"
        "[day] tick 900/1200 · deaths 0 · kills 12 · banked 1280"
    )


def test_a_serial_named_only_in_last_actions_is_not_the_report_showing_it():
    """D23, found by B6 pair 2 and pointing the wrong way.

    The model banked a gold stack — `drop_into(...) → 0x400200F3 gold x459 is now in
    bank box` — and two calls later asked to `pick_up(0x400200F3)`. The tool refused,
    correctly: the stack is in the bank. Check (a) searched the WHOLE report text for
    the serial, found it in `[last actions]`, and filed the day as a harness defect.

    `[last actions]` is a record of what already happened. A serial it names as
    DEPOSITED is the report saying the thing is gone, not the report showing it. And the
    direction of the mistake is what makes it serious: §12's rule is that harness days
    are re-run and do not count, so a check that turns a model error into a harness one
    hides exactly the results this project is trying to collect.
    """
    row = {
        "tool_call_idx": 41, "tool_name": "pick_up",
        "tool_input": {"serial": "0x400200F3"},
        "outcome_kind": "refused",
        "result_text": ("unknown serial 0x400200F3: not in current observation — "
                        "call look"),
        "report_before": _report(last_actions=(
            "  drop_into(0x40020087,0x400200F3) → 0x400200F3 gold x459 is now in "
            "bank box 0x40020087\n")),
    }
    assert classify_mod.classify_rows([row]) == []


def test_a_serial_the_report_actually_lists_still_fires_a():
    """The half (a) exists for, unchanged: the report shows it and the tool denies it."""
    row = {
        "tool_call_idx": 7, "tool_name": "attack",
        "tool_input": {"serial": "0x00004BFD"},
        "outcome_kind": "refused",
        "result_text": ("unknown serial 0x00004BFD: not in current observation — "
                        "call look"),
        "report_before": _report(present=(
            "[nearby mobiles]\n"
            "  0x00004BFD \"an ettin\"  at (2589,410)  dist 3  criminal\n")),
    }
    found = classify_mod.classify_rows([row])
    assert [f.check for f in found] == ["a"]
    assert "0x00004BFD" in found[0].detail


def test_the_journal_is_past_tense_too():
    """Same argument, other section: a serial quoted in a journal line is a thing that
    was said, not a thing that is there."""
    row = {
        "tool_call_idx": 12, "tool_name": "loot",
        "tool_input": {"corpse": "0x4001F8D5"},
        "outcome_kind": "refused",
        "result_text": "unknown serial 0x4001F8D5: not in current observation — call look",
        "report_before": (
            "[you] Anima (0x00004BF4)  hp 150/150\n"
            "[journal since your last tool result]\n"
            "  System: 0x4001F8D5 crumbled away\n"
            "[day] tick 900/1200"
        ),
    }
    assert classify_mod.classify_rows([row]) == []


# --- (o): memory was on and barely reached the prompt (PHASE3-IMPL §1.2) ---------------

def memory_meta(**memory) -> dict:
    """A clean day's `meta.json` with a `memory` block a test can bend.

    Same discipline `day_meta` states for (m): every day here is one no other check
    would fire on, so a finding is a statement about (o) and not about the fixture.
    """
    meta = day_meta()
    if memory:
        meta["memory"] = memory
    return meta


def test_o_catches_the_day_b6_actually_ran():
    """B6 measured `reached_messages == 2` — an opening and one corpse wake — against
    53 and 64 tool calls, and then could not tell "memory did not help" from "memory
    was barely there". §1.2's first failure branch: this day is re-run, not read."""
    findings = classify_mod.classify_day(
        memory_meta(enabled=True, arm="files", reached_messages=2,
                    carried_in_report=0))
    assert checks(findings) == ["o"]
    detail = findings[0].detail
    assert "reached 2 message(s)" in detail
    assert "floor of 3" in detail
    assert "re-run the day" in detail


def test_o_is_quiet_on_a_day_that_carried_what_phase_two_already_carried():
    """Three is "an opening and a wake happened at all", which is B6's own behaviour.

    Deliberately NOT R-B's pass line of eight: a check that fired on every day short of
    the experiment's target would be the classifier taking a side on the experiment.
    """
    assert classify_mod.MEMORY_REACHED_MIN == 3
    assert classify_mod.classify_day(
        memory_meta(enabled=True, arm="files", reached_messages=3)) == []
    assert classify_mod.classify_day(
        memory_meta(enabled=True, arm="files", reached_messages=11,
                    carried_in_report=8)) == []


def test_o_never_fires_on_the_arm_that_has_no_memory():
    """`--memory none` is B6's control and every Phase 1 regression day (§0.2). A day
    that was never given a memory cannot have failed to carry one — (m)'s rule, and it
    is read first here for the same reason."""
    assert classify_mod.classify_day(
        memory_meta(enabled=False, arm="none")) == []
    assert classify_mod.classify_day(
        memory_meta(enabled=False, arm="none", reached_messages=0)) == []


def test_o_is_silent_on_every_run_written_before_it_existed():
    """A missing key is not a zero. B1's, B4's and B6's run directories have no
    `reached_messages`, and none of them is a plumbing failure by construction."""
    assert classify_mod.classify_day(memory_meta(enabled=True, arm="files")) == []
    assert classify_mod.classify_day(day_meta()) == []


def test_o_is_in_the_catalogue_and_reads_as_harness():
    """§12's rule: any check firing makes the day `harness`, i.e. re-run and not counted."""
    assert "o" in classify_mod.CATEGORIES
    assert "plumbing" in classify_mod.CATEGORIES["o"]
    result = classify_mod.Classification(
        run_id="warrior_day-1", calls=54,
        findings=classify_mod.classify_day(
            memory_meta(enabled=True, arm="files", reached_messages=1)))
    assert result.checks_hit == ["o"]
    assert result.verdict_class == "harness"

"""`pairs.jsonl` — §9's schema, and the four things it exists to carry (§10).

The schema is frozen HERE and not when a local model finally arrives, and §0's second
paragraph says why: a column added in Phase 3 leaves every Phase 2 day without it, and
Phase 2's days are the only days that will ever exist of the run that first had memory.

So this file locks four claims, one per §9's "cannot be added later":

1. **The kernel's verdict travels with the row.** `kernel_ok` is `day_class == ["model"]`
   AND the two gold readings agreeing AND the day passing — three conditions, tested one
   at a time, because a selector that read two of them would quietly train on a day the
   GM disagreed about.
2. **Credit is assigned over a window.** `attack` earns nothing; `loot` and `drop_into`
   do. `banked_delta_k` looks ten calls ahead (§9.2's K), and the row for the `attack`
   that started the chain gets the credit.
3. **What the BODY did is labelled as the body's.** `reflex_active` comes out of
   `reflex.jsonl` and nowhere else. Without it the row where hp jumped reads as the
   model's doing.
4. **`escalated` is false and present.** Phase 2 has no local model, so the field never
   varies — writing it now is what makes Phase 2's and Phase 3's rows one dataset.

And §9.3's selector: a day that is not `kernel_ok` contributes nothing, `body_error`
rows are dropped outright, and `repeated` rows are capped at 15% of the output.

**`pairs/2`** (PHASE3-IMPL §9.1, §13 C11) is the last block of this file, and it locks
the thing a working skill library would otherwise destroy: a skill call is ONE row of
`tool_calls.jsonl`, so a day that runs skills loses the (observation → tool call) pairs
that are §9's entire purpose. Four more claims:

5. **The primitives come back.** `skill_steps.jsonl` interleaves into the same list and
   the seven `equip`s inside one `gear_up` are seven rows again.
6. **`by` and `skill_call_idx` say who decided.** The parent is the model's decision;
   the children are the code's, and §9.3's fifth rule drops the children from L2's set
   while keeping the parent.
7. **Credit is assigned in the BODY's order.** `interleave` shows a skill call before
   its own steps, and the body saw the opposite — so a `banked_delta` computed down the
   display order would report the first step of every skill as a loss.
8. **`pairs/1` rows still read.** No `by`, no `skill_call_idx`: that is what they always
   meant, and the selector treats them exactly as it did before.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import distill as distill_mod  # noqa: E402

RUN_ID = "warrior_day-20260826-000539"


# --- a run directory, built by hand ----------------------------------------------------

def write(run_dir: Path, name: str, rows: list[dict]) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / name).write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def call(idx: int, tool: str, kind: str, banked: int, *, ts: str = "2026-08-26T10:00:00",
         text: str = "", args: dict | None = None) -> dict:
    return {
        "run_id": RUN_ID, "ts": ts, "tool_call_idx": idx, "tool_name": tool,
        "tool_input": args or {}, "obs_before": {}, "report_before": f"report {idx}",
        "result_text": text or f"{kind}: something", "ok": kind != "body_error",
        "outcome_kind": kind, "judge_value_after": banked, "judge_passed_after": False,
        "duration_ms": 10, "journal_during": [],
    }


def turn(n: int, idxs: list[int], wake: int = 0) -> dict:
    return {"run_id": RUN_ID, "turn": n, "message_id": f"msg_{n:02d}", "wake_idx": wake,
            "tool_uses": [{"tool_use_id": f"toolu_{i}", "name": "mcp__uo__x",
                           "input": {}, "tool_call_idx": i} for i in idxs]}


def wake_row(idx: int, tick: int, *, event: str = "damage",
             reinjected: list | None = None) -> dict:
    return {"run_id": RUN_ID, "wake_idx": idx, "tick": tick, "event": event,
            "event_data": {"hp": 96}, "turns": 3, "tool_calls": 4,
            "reinjected": reinjected or [], "banked": 0, "deaths": 0, "kills": 2,
            "carried": 0, "alarms": []}


def meta(*, b1_passed: bool = True, judge2_read: bool = True,
         disagreement: str | None = None, extra: dict | None = None) -> dict:
    return {
        "run_id": RUN_ID, "scenario": "warrior_day", "tag": "b6-p1-d2",
        "tool_names": ["look", "attack", "loot", "drop_into"],
        "backend": {"model": "claude-opus-5", "effort": "medium",
                    "session_id": "b7c9296e"},
        "verdict": {"passed": True, "banked": 2218, "carried": 0, "deaths": 0,
                    "b1_passed": b1_passed},
        "judge2": {"read": judge2_read, "banked_gm": 2218, "disagreement": disagreement},
        "day": {"kills": 11, "spent_usd": 3.1, "watcher_alarms": []},
        **(extra or {}),
    }


@pytest.fixture
def run_dir(tmp_path):
    """A clean day: four calls, one turn, one wake, no reflexes."""

    def build(*, calls=None, m=None, day=None, turns=None, reflex=None, memory=None):
        path = tmp_path / RUN_ID
        path.mkdir(parents=True, exist_ok=True)
        calls = calls if calls is not None else [
            call(0, "look", "no_change", 0),
            call(1, "attack", "killed", 0),
            call(2, "loot", "done", 0),
            call(3, "drop_into", "done", 466),
        ]
        write(path, "tool_calls.jsonl", calls)
        write(path, "turns.jsonl",
              turns if turns is not None else [turn(1, [c["tool_call_idx"]
                                                        for c in calls])])
        write(path, "day.jsonl", day if day is not None else [wake_row(0, 812)])
        write(path, "memory.jsonl", memory or [])
        # Removed rather than skipped when there is none: the fixture is called twice
        # in one test, and a `reflex.jsonl` left behind by the first call is exactly the
        # contamination the second call is asserting the absence of.
        (path / "reflex.jsonl").unlink(missing_ok=True)
        if reflex is not None:
            write(path, "reflex.jsonl", reflex)
        (path / "meta.json").write_text(json.dumps(m or meta()), encoding="utf-8")
        return path

    return build


# --- the schema ------------------------------------------------------------------------

def test_every_row_carries_the_schema_the_observation_the_action_and_the_result(run_dir):
    pairs = distill_mod.distill(run_dir())

    assert len(pairs) == 4
    for row in pairs:
        assert row["schema"] == "pairs/2"
        assert row["run_id"] == RUN_ID and row["phase"] == 2
        assert set(row["observation"]) == {"report_before", "wake_line", "memory_lines",
                                           "exposed_tools"}
        assert set(row["action"]) == {"tool", "input"}
        assert set(row["result"]) == {"outcome_kind", "text_head"}
    assert [r["action"]["tool"] for r in pairs] == ["look", "attack", "loot", "drop_into"]
    assert pairs[0]["turn"] == 1 and pairs[0]["message_id"] == "msg_01"
    assert pairs[0]["wake_idx"] == 0 and pairs[0]["tick"] == 812


def test_ok_is_about_the_worlds_answer_and_not_about_the_models_luck(run_dir):
    """§9.2: `blocked`/`refused`/`no_offer` are information, and are labelled false so
    a negative pool can use them. `body_error` is false for a different reason."""
    calls = [call(0, "walk_to", "blocked", 0), call(1, "vendor_buy", "no_offer", 0),
             call(2, "attack", "killed", 0), call(3, "loot", "body_error", 0)]
    pairs = distill_mod.distill(run_dir(calls=calls))
    assert [p["labels"]["ok"] for p in pairs] == [False, False, True, False]
    assert [p["labels"]["kind"] for p in pairs] == ["blocked", "no_offer", "killed",
                                                    "body_error"]


def test_escalated_is_false_and_present_on_every_phase_2_row(run_dir):
    """§9's third missing column. Phase 2 never escalates; the field exists anyway."""
    for row in distill_mod.distill(run_dir()):
        assert row["labels"]["escalated"] is False
        assert row["labels"]["escalation_reason"] is None
        assert row["labels"]["decided_by"] == "claude-opus-5"


# --- 1. the kernel's verdict -----------------------------------------------------------

def test_kernel_ok_needs_all_three_conditions(run_dir):
    clean = distill_mod.distill(run_dir())
    assert clean[0]["labels"]["kernel_ok"] is True
    assert clean[0]["labels"]["day_class"] == ["model"]
    assert clean[0]["labels"]["judge2_agrees"] is True
    assert clean[0]["labels"]["day_verdict"]["banked_final"] == 2218


def test_a_day_the_second_reading_disagreed_about_is_not_kernel_ok(run_dir):
    pairs = distill_mod.distill(run_dir(m=meta(disagreement="box 2218 vs obs 1750")))
    assert pairs[0]["labels"]["judge2_agrees"] is False
    assert pairs[0]["labels"]["kernel_ok"] is False


def test_a_day_that_did_not_pass_is_not_kernel_ok(run_dir):
    pairs = distill_mod.distill(run_dir(m=meta(b1_passed=False)))
    assert pairs[0]["labels"]["kernel_ok"] is False


def test_a_day_a_classification_check_fired_on_is_not_kernel_ok(run_dir):
    """Check (l): `bridge_restarts > 0`. The day may still have banked; the point is
    that the kernel would not call it a good day, and §9.3 reads only this field."""
    pairs = distill_mod.distill(run_dir(m=meta(extra={"bridge_restarts": 2})))
    assert "l" in pairs[0]["labels"]["day_class"]
    assert pairs[0]["labels"]["kernel_ok"] is False


def test_a_mock_day_has_no_second_reading_and_is_not_kernel_ok_for_that_reason(run_dir):
    """`judge2_agrees` is `None`, not `True`. "Nothing disagreed" and "two readings
    agreed" are different facts and only the second is evidence."""
    m = meta()
    m.pop("judge2")
    pairs = distill_mod.distill(run_dir(m=m))
    assert pairs[0]["labels"]["judge2_agrees"] is None
    assert pairs[0]["labels"]["kernel_ok"] is False


# --- 2. credit assignment --------------------------------------------------------------

def test_banked_delta_is_the_step_and_banked_delta_k_is_the_window(run_dir):
    """§9.2. `attack` moves nothing by itself; the deposit ten calls later is what it
    earned, and a reward that only read `banked_delta` would score the kill zero."""
    pairs = distill_mod.distill(run_dir())
    by_tool = {p["action"]["tool"]: p["labels"] for p in pairs}

    assert by_tool["attack"]["banked_delta"] == 0
    assert by_tool["attack"]["banked_delta_k"] == 466
    assert by_tool["drop_into"]["banked_delta"] == 466
    assert by_tool["drop_into"]["banked_delta_k"] == 0


def test_the_window_is_ten_calls_and_a_deposit_beyond_it_is_not_credited(run_dir):
    """K = 10, from B1's measured kill→box distance. The eleventh call is out."""
    calls = [call(0, "attack", "killed", 0)]
    calls += [call(i, "look", "no_change", 0) for i in range(1, 12)]
    calls.append(call(12, "drop_into", "done", 900))
    pairs = distill_mod.distill(run_dir(calls=calls, turns=[turn(1, list(range(13)))]))

    assert distill_mod.CREDIT_K == 10
    assert pairs[0]["action"]["tool"] == "attack"
    assert pairs[0]["labels"]["banked_delta_k"] == 0, "the deposit is twelve calls away"
    assert pairs[2]["labels"]["banked_delta_k"] == 900, "and ten away from this one"


def test_reward_is_one_when_the_window_earned_and_a_fifth_when_it_only_worked(run_dir):
    calls = [call(0, "attack", "killed", 0), call(1, "drop_into", "done", 466),
             call(2, "look", "no_change", 466), call(3, "walk_to", "blocked", 466)]
    pairs = distill_mod.distill(run_dir(calls=calls))
    assert [p["labels"]["reward"] for p in pairs] == [1.0, 0.2, 0.2, 0.0]


# --- 3. what the body did --------------------------------------------------------------

def test_reflex_active_comes_from_reflex_jsonl_and_from_nowhere_else(run_dir):
    """§9's fourth missing column. With the file, the call made while `survive` held
    the body is labelled; without it, the same row says the model did it."""
    reflex = [
        {"ts": "2026-08-26T10:00:05", "tick": 500, "reflex": "survive",
         "phase": "flee", "action": "took", "args": {}, "obs_digest": "abc123abc123"},
        {"ts": "2026-08-26T10:00:09", "tick": 510, "reflex": "survive",
         "phase": "bandage", "action": "bandage", "args": {"serial": 1},
         "obs_digest": "abc123abc123"},
        {"ts": "2026-08-26T10:00:20", "tick": 540, "reflex": "survive",
         "phase": "idle", "action": "released", "args": {},
         "obs_digest": "abc123abc123"},
    ]
    calls = [call(0, "look", "no_change", 0, ts="2026-08-26T10:00:01"),
             call(1, "attack", "interrupted", 0, ts="2026-08-26T10:00:10"),
             call(2, "loot", "done", 0, ts="2026-08-26T10:00:30")]

    with_file = distill_mod.distill(run_dir(calls=calls, reflex=reflex))
    assert [p["labels"]["reflex_active"] for p in with_file] == [None, "survive", None]

    without = distill_mod.distill(run_dir(calls=calls))
    assert [p["labels"]["reflex_active"] for p in without] == [None, None, None], (
        "this is the state Phase 1 shipped in, and the reason §13 C4 called it a defect")


def test_interrupted_by_names_the_reflex_that_cut_the_call_short(run_dir):
    """§9.2: an interrupted call is "the body moving first", not a bad decision.

    The text is the harness's real one, byte for byte
    (`body/protocols.interrupted_took_body`), and that is the point of this test: the
    label was originally looking for "interrupted by ", a phrasing this project never
    produces, so the column was null on every row of every day and nothing said so.
    """
    calls = [
        call(0, "attack", "interrupted", 0,
             text="interrupted: survive took the body — hp 39/150, 3 hostiles within 6"),
        call(1, "walk_to", "interrupted", 0,
             text="interrupted: stuck took the body — stuck — 62 ticks at (2586,407)"),
        call(2, "loot", "done", 0, text="looted 191 gold from 0x4001F8D5"),
        call(3, "attack", "killed", 466, text="killed: 0x00004BFA is dead"),
    ]
    pairs = distill_mod.distill(run_dir(calls=calls))
    assert [p["labels"]["interrupted_by"] for p in pairs] == [
        "survive", "stuck", None, None]


def test_after_restart_marks_the_rows_the_second_process_wrote(run_dir):
    """B4's seam. C15 seeds `tool_call_idx` from `resume.json`, so the boundary is a
    number on the counter and not a timestamp."""
    m = meta(extra={"segments": [{"seg": 0, "tool_calls": 2}, {"seg": 1}]})
    pairs = distill_mod.distill(run_dir(m=m))
    assert [p["labels"]["after_restart"] for p in pairs] == [False, False, True, True]


def test_memory_hit_counts_the_blocks_the_harness_rendered_and_not_the_models_calls(
        run_dir):
    """§9.2, and the distinction that made the first B6 pair answerable.

    `memory.jsonl` has one `recall` op and three readers behind it, told apart by `why`:
    the MODEL's tool call, the harness rendering `[you wrote]` (`topk:*`), and L3 reading
    the store (`reflect`). `memory_hit` is the middle one only — "did a lesson reach this
    message" — and counting all three together answered "did D2 call recall?" with "four
    times" on a day the model had called it zero times.
    """
    memory = [
        {"op": "recall", "why": "topk:opening", "hits": 3, "tick": 0},
        {"op": "recall", "why": "reflect", "hits": 8, "tick": 400},
        {"op": "recall", "why": "recall", "hits": 2, "tick": 500},
        {"op": "recall", "why": "topk:corpse", "hits": 0, "tick": 700},
    ]
    hit = distill_mod.distill(run_dir(memory=memory))
    assert all(p["labels"]["memory_hit"] for p in hit), "the opening carried three"

    # A `topk` that found nothing is not a hit, and neither is the model's own call.
    quiet = [{"op": "recall", "why": "topk:opening", "hits": 0, "tick": 0},
             {"op": "recall", "why": "recall", "hits": 5, "tick": 500},
             {"op": "recall", "why": "reflect", "hits": 8, "tick": 900}]
    assert not any(p["labels"]["memory_hit"]
                   for p in distill_mod.distill(run_dir(memory=quiet)))

    cold = distill_mod.distill(run_dir())
    assert not any(p["labels"]["memory_hit"] for p in cold)


def test_reinjected_is_not_memory_hit(run_dir):
    """`day.jsonl`'s `reinjected` is §6.4's post-compaction column, and it is empty on
    every day this project has ever run — no live day has ever compacted. Reading it as
    "memory reached the model" reports zero on days where memory reached the model
    twice, which is what it did before this test existed."""
    day = [wake_row(0, 812, reinjected=["goal", "identity", "lessons:3"])]
    pairs = distill_mod.distill(run_dir(day=day))
    assert not any(p["labels"]["memory_hit"] for p in pairs)


def test_wiki_hit_looks_back_five_calls(run_dir):
    calls = [call(0, "wiki_search", "done", 0), call(1, "look", "no_change", 0),
             call(2, "walk_to", "arrived", 0)]
    calls += [call(i, "look", "no_change", 0) for i in range(3, 9)]
    pairs = distill_mod.distill(run_dir(calls=calls, turns=[turn(1, list(range(9)))]))
    assert pairs[0]["labels"]["wiki_hit"] is False, "its own call does not count"
    assert pairs[2]["labels"]["wiki_hit"] is True
    assert pairs[8]["labels"]["wiki_hit"] is False, "six calls later it is out of view"


# --- §9.3's selector -------------------------------------------------------------------

def test_the_selector_takes_only_days_the_kernel_liked(run_dir):
    good = distill_mod.distill(run_dir())
    bad = distill_mod.distill(run_dir(m=meta(b1_passed=False)))
    chosen = distill_mod.select(good + bad)

    assert chosen["stats"]["in"] == 8
    assert chosen["stats"]["dropped_not_kernel_ok"] == 4
    assert chosen["stats"]["out"] == 4
    assert all(p["labels"]["kernel_ok"] for p in chosen["pairs"])


def test_body_error_rows_are_dropped_outright(run_dir):
    """§9.3 rule 2: a harness that blew up is not a decision to learn from — not even
    as a negative example."""
    calls = [call(0, "look", "no_change", 0), call(1, "attack", "body_error", 0),
             call(2, "loot", "done", 0), call(3, "drop_into", "done", 466)]
    chosen = distill_mod.select(distill_mod.distill(run_dir(calls=calls)))
    assert chosen["stats"]["dropped_body_error"] == 1
    assert "body_error" not in [p["labels"]["kind"] for p in chosen["pairs"]]


def test_repeated_is_set_by_the_loop_watchers_alarm_and_not_by_counting_names(run_dir):
    """§9.2: `repeated` is "`LoopWatcher` fired on this call", and the watcher is the
    only thing allowed to say so. A second definition here would be a second threshold."""
    alarms = [{"tick": 900, "name": distill_mod.LOOP_ALARM, "line": "LOOP"}]
    m = meta(extra={"day": {"kills": 11, "spent_usd": 3.1, "watcher_alarms": alarms}})
    day = [wake_row(0, 812), wake_row(1, 900)]
    turns = [turn(1, [0, 1], wake=0), turn(2, [2, 3], wake=1)]
    pairs = distill_mod.distill(run_dir(day=day, m=m, turns=turns))
    assert [p["labels"]["repeated"] for p in pairs] == [False, False, True, True]


def test_repeated_rows_are_capped_at_fifteen_percent_of_the_output():
    """§9.3 rule 3. A day that looped for half of itself must not become half the set.

    Built out of pairs directly rather than out of a day, because a day with twenty
    identical calls in it would fail check (b) and never reach the selector at all —
    which is true, and is a different rule than the one under test here.
    """
    def pair(repeated: bool, kind: str = "no_change") -> dict:
        return {"labels": {"kernel_ok": True, "kind": kind, "repeated": repeated,
                           "after_restart": False}}

    pairs = [pair(False) for _ in range(20)] + [pair(True) for _ in range(20)]
    chosen = distill_mod.select(pairs)

    kept = [p for p in chosen["pairs"] if p["labels"]["repeated"]]
    assert chosen["stats"]["repeated_available"] == 20
    assert len(kept) == chosen["stats"]["repeated_kept"]
    assert len(kept) / len(chosen["pairs"]) <= distill_mod.MAX_REPEATED_FRACTION
    assert kept, "capped, not excluded — §9.3 wants them as negatives"


def test_after_restart_rows_are_kept_and_counted(run_dir):
    """§9.3 rule 4: recovery after a restart is worth learning, and the tag survives."""
    m = meta(extra={"segments": [{"seg": 0, "tool_calls": 2}, {"seg": 1}]})
    chosen = distill_mod.select(distill_mod.distill(run_dir(m=m)))
    assert chosen["stats"]["after_restart"] == 2
    assert any(p["labels"]["after_restart"] for p in chosen["pairs"])


# --- the file it writes ----------------------------------------------------------------

def test_main_writes_pairs_jsonl_next_to_the_day_it_came_from(run_dir, capsys):
    path = run_dir()
    assert distill_mod.main([str(path)]) == 0
    written = [json.loads(t) for t in
               (path / "pairs.jsonl").read_text().splitlines() if t.strip()]
    assert len(written) == 4
    assert written[0]["schema"] == "pairs/2"
    assert "kernel_ok=True" in capsys.readouterr().out


# --- §9.1: pairs/2, and the data a skill would otherwise erase ------------------------

def step(parent: int, idx: int, tool: str, kind: str, banked: int, *,
         skill: str = "gear_up", version: int = 1,
         ts: str = "2026-08-26T10:00:00") -> dict:
    """One row of `skill_steps.jsonl` — `tool_calls.jsonl`'s columns plus four (§9.1)."""
    return {
        "run_id": RUN_ID, "ts": ts, "skill": skill, "skill_version": version,
        "skill_call_idx": parent, "step_idx": idx, "tool_call_idx": None,
        "tool_name": tool, "tool_input": {"serial": f"0x{idx:08X}"}, "obs_before": {},
        "report_before": f"report {parent}", "result_text": f"{kind}: {tool}",
        "ok": True, "outcome_kind": kind, "judge_value_after": banked,
        "judge_passed_after": False, "duration_ms": 9, "journal_during": [],
    }


@pytest.fixture
def skill_day(run_dir):
    """A day whose second call is `gear_up`, and whose seven `equip`s are on file.

    §0.2's measured block: fourteen live days, seven `equip` calls each, identical
    every time. This is what it looks like once it is one tool call.
    """
    calls = [
        call(0, "look", "no_change", 0),
        call(1, "gear_up", "done", 0),
        call(2, "attack", "killed", 0),
        call(3, "drop_into", "done", 466),
    ]
    steps = [step(1, i, "equip", "done", 0) for i in range(7)]
    path = run_dir(calls=calls, turns=[turn(1, [0, 1, 2, 3])])
    write(path, "skill_steps.jsonl", steps)
    return path


def test_a_skill_call_is_one_row_and_its_primitives_are_seven_more(skill_day):
    """§13 C11: without `skill_steps.jsonl` this day is four pairs and seven decisions
    about what to wear are simply gone."""
    pairs = distill_mod.distill(skill_day)

    assert len(pairs) == 11
    assert all(row["schema"] == "pairs/2" for row in pairs)
    assert all(row["phase"] == 3 for row in pairs)
    tools = [row["action"]["tool"] for row in pairs]
    assert tools == ["look", "gear_up"] + ["equip"] * 7 + ["attack", "drop_into"]


def test_by_and_skill_call_idx_say_which_rows_the_code_decided(skill_day):
    pairs = distill_mod.distill(skill_day)
    parent = next(p for p in pairs if p["action"]["tool"] == "gear_up")
    children = [p for p in pairs if p["by"].startswith("skill:")]

    assert parent["by"] == "model" and parent["skill_call_idx"] is None
    assert parent["tool_call_idx"] == 1
    assert len(children) == 7
    assert {c["by"] for c in children} == {"skill:gear_up@1"}
    # The join is an equality against the parent's own index, not a reconstruction.
    assert {c["skill_call_idx"] for c in children} == {1}
    assert [c["step_idx"] for c in children] == list(range(7))
    # A step has no `tool_call_idx` of its own, and inherits the parent's turn — which
    # is the truth: the model made one decision and the code made seven.
    assert all(c["tool_call_idx"] is None for c in children)
    assert all(c["turn"] == 1 and c["wake_idx"] == 0 for c in children)


def test_credit_is_assigned_in_the_order_the_body_saw_not_the_order_the_file_shows():
    """§9.1 + `exec_order`. `interleave` puts a skill call before its own steps; the
    parent row is written when the skill RETURNS, so the body saw the steps first.

    Computed down the display order, the first step of a skill that banked 400 gold
    would carry `banked_delta == -400`."""
    rows = distill_mod.interleave(
        [call(0, "bank_all", "done", 400)],
        [step(0, 0, "pick_up", "done", 0, skill="bank_all"),
         step(0, 1, "drop_into", "done", 400, skill="bank_all")])

    assert [r.get("step_idx") for r in rows] == [None, 0, 1]
    order = distill_mod.exec_order(rows)
    assert [rows[i].get("step_idx") for i in order] == [0, 1, None]


def test_the_first_step_of_a_skill_is_not_a_loss(skill_day):
    pairs = distill_mod.distill(skill_day)
    first_step = next(p for p in pairs if p["by"].startswith("skill:"))

    assert (first_step["labels"]["banked_delta"] or 0) >= 0


def test_rule_five_drops_the_steps_and_keeps_the_decision(skill_day):
    """§9.3's fifth rule (§9.1). L2 learns "given this observation, which tool" — and a
    primitive inside a skill is not that decision. The parent IS."""
    pairs = distill_mod.distill(skill_day)
    chosen = distill_mod.select(pairs)

    assert chosen["stats"]["dropped_skill_steps"] == 7
    assert all(not p["by"].startswith("skill:") for p in chosen["pairs"])
    assert any(p["action"]["tool"] == "gear_up" for p in chosen["pairs"])


def test_pairs_one_rows_are_still_read(run_dir):
    """A file written by the `pairs/1` version of this script has neither new column.

    That is what those rows always meant — `by: "model"`, `skill_call_idx: null` — and
    it is the reason §9.1 grew the schema instead of replacing it. Phase 2's
    1,200–1,800 pairs do not die.
    """
    pairs = distill_mod.distill(run_dir())
    legacy = []
    for row in pairs:
        old = dict(row)
        old["schema"] = distill_mod.LEGACY_SCHEMA
        old.pop("by")
        old.pop("skill_call_idx")
        legacy.append(old)

    chosen = distill_mod.select(legacy)
    assert chosen["stats"]["dropped_skill_steps"] == 0
    assert len(chosen["pairs"]) == len(legacy) == 4


def test_a_day_without_skills_is_unchanged_by_pairs_two(run_dir):
    """The interleave of `tool_calls.jsonl` with nothing is `tool_calls.jsonl`."""
    pairs = distill_mod.distill(run_dir())

    assert [p["action"]["tool"] for p in pairs] == ["look", "attack", "loot",
                                                    "drop_into"]
    assert all(p["by"] == "model" and p["skill_call_idx"] is None for p in pairs)
    assert all(p["step_idx"] is None for p in pairs)
    assert all(p["phase"] == 2 for p in pairs)

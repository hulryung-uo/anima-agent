"""The three-stage ladder (PHASE3-IMPL §4), with a canned skill dying at each rung.

§10's row for this file names four things, and they are the four sections below:

- **the ladder** — one canned skill that dies at stage 1, one at stage 2, one at 3
- **`stalled` is not a pass** — a skill that called no primitive did not do the task,
  even when the task's predicate happens to be true of the world it never touched
- **stage 3 compares against the `noop` control** — never against a threshold
- **a dirty kernel refuses to score** (`assert_kernel_clean`)

And one more, because §11's completion criterion for P3-D is a number:
**`gear_up`/`hunt_one`/`bank_all` — the `hand` arm — are 3/3 at stage 1.** That is the
last test in the file and it is the one that would notice if the DSL, the runtime, the
mock or the predicates moved out from under each other.

**No shard and no model anywhere in here.** Stage 2 is live by definition, so what is
tested of it is the function that decides its verdict from what a window recorded
(`stage2_verdict`) — the part that could be wrong in a way a live run would not reveal
until it had already cost money. `tests/test_skill_gate_live.py` (P3-F, `-m live`) is
the other half.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import skill_gate                                                      # noqa: E402
import skill_promote                                                   # noqa: E402
from anima_agent.foundry.eval import (                                 # noqa: E402
    KernelTamperedError, assert_kernel_clean,
)
from anima_agent.foundry.trajectory import TrajectorySummary            # noqa: E402
from anima_agent.skills import tasks as tasks_mod                       # noqa: E402
from anima_agent.skills.spec import SkillArg, SkillMeta, compile_skill  # noqa: E402
from anima_agent.skills.verify import UNIT_RUNS, run_once, unit_verify  # noqa: E402


def build(source: str, name: str, args: tuple[str, ...] = ()) -> object:
    spec = compile_skill(source, SkillMeta(
        name=name, description=f"{name}, for a test",
        args=tuple(SkillArg(a, "serial") for a in args)))
    assert hasattr(spec, "run"), getattr(spec, "sentence", spec)
    return spec


# =====================================================================================
# stage 1 — where a wrong skill dies
# =====================================================================================

#: Calls a primitive, and the wrong one. The world does not change, so the predicate is
#: false — `failed`, and NOT `stalled`: it did reach for the body.
WRONG = '''
def gear_up():
    look()
    return {"put_on": []}
'''

#: Calls nothing at all. §4.1's third verdict, and C11's hole: one empty `for` is enough.
SILENT = '''
def gear_up():
    put_on = []
    for item in []:
        put_on = put_on + [item]
    return {"put_on": put_on}
'''

#: Says it worked. §2.6's whole argument in four lines — the runtime computes `kind`
#: from the primitives and the predicate reads the world, so a skill's own account of
#: itself reaches neither.
LIAR = '''
def gear_up():
    return {"put_on": [1, 2, 3, 4, 5, 6, 7], "done": True, "note": "all seven"}
'''


def test_stage_one_fails_a_skill_that_reaches_for_the_body_and_changes_nothing():
    task = tasks_mod.by_name("gear_up")
    result = unit_verify(task, build(WRONG, "gear_up"))
    assert result.verdicts == ("failed",) * UNIT_RUNS
    assert not result.passed
    assert result.tally == f"0/{UNIT_RUNS}"
    assert "success condition is false" in result.runs[0].reason


def test_stage_one_calls_a_skill_that_calls_nothing_stalled_and_not_passed():
    """§4.1: "`stalled` — 프리미티브 0회. **합격에 안 센다.**"

    The distinction is load-bearing and it is not cosmetic: `failed` tells an authoring
    agent its logic is wrong, `stalled` tells it the loop never entered. C11 found this
    hole in B5's negative predicates and noted that a skill falls into it far more
    easily than a model does.
    """
    task = tasks_mod.by_name("gear_up")
    result = unit_verify(task, build(SILENT, "gear_up"))
    assert result.verdicts == ("stalled",) * UNIT_RUNS
    assert not result.passed
    assert not bool(result)
    assert result.runs[0].primitives == 0


def test_a_skill_cannot_pass_stage_one_by_saying_it_passed():
    """§2.6, §12 R9, and PLAN §1's failure class (c). The dictionary is full of good
    news and no primitive ran, so this is `stalled` — the harness never even reaches the
    predicate, and the predicate would have said no."""
    task = tasks_mod.by_name("gear_up")
    result = unit_verify(task, build(LIAR, "gear_up"))
    assert result.verdicts == ("stalled",) * UNIT_RUNS
    # And the runtime's own `kind` agrees, computed rather than declared:
    assert result.runs[0].result_kind == "no_change"


def test_stage_one_runs_the_same_world_three_times_and_needs_all_three():
    """§4.1: "같은 월드를 세 번 돌린다 … 3/3 이 아니면 통과가 아니다."

    Three runs, and a `Stage1` is truthy only when every one of them passed. The mock is
    free and `CombatMockBody`'s fight is not deterministic (`_creatures_act`), so one
    pass in three is exactly the shape this rung is here to catch.
    """
    from anima_agent.skills.verify import Stage1, UnitRun

    def run(verdict):
        return UnitRun(verdict, "", 1, 0, "done", "")

    assert Stage1("t", "s", (run("passed"),) * 3).passed
    assert not Stage1("t", "s", (run("passed"), run("passed"), run("failed"))).passed
    assert not Stage1("t", "s", (run("passed"), run("passed"), run("stalled"))).passed
    assert Stage1("t", "s", ()).tally == "0/0"
    assert not Stage1("t", "s", ()).passed


def test_a_task_whose_setup_cannot_run_is_a_failure_of_the_fixture_not_a_pass():
    """`bank_all`'s box has to be open before the skill is called. If the setup does not
    take, the run is `failed` and it SAYS it was the setup — §10.1's rule that a broken
    fixture is never scored against the thing being measured."""
    from dataclasses import replace

    task = replace(
        tasks_mod.by_name("bank_all"),
        setup=lambda _snap: (("popup_select", {"serial": "0x0BADBEEF", "index": 1}),))
    result = run_once(task, build(tasks_mod.HAND_SOURCES["bank_all"], "bank_all",
                                  ("box",)))
    assert result.verdict == "failed"
    assert "setup could not run" in result.reason


# =====================================================================================
# stage 2 — the verdict a live window earns
# =====================================================================================

GOOD_BASELINE = {"passed": True, "reason": "", "carried": 50, "banked": 0}


def window(**over) -> dict:
    base = {"predicate": True, "body_error": False, "died": False, "steps": []}
    base.update(over)
    return base


def test_stage_two_passes_when_the_predicate_held_and_nobody_died():
    verdict = skill_gate.stage2_verdict(window(), window(predicate=False),
                                        GOOD_BASELINE)
    assert verdict["passed"]
    assert verdict["control_was_a_control"]


@pytest.mark.parametrize("broken,expect", [
    ({"predicate": False}, "success condition is false"),
    ({"body_error": True}, "body_error"),
    ({"died": True}, "died inside the window"),
])
def test_stage_two_fails_on_each_of_section_four_twos_own_three(broken, expect):
    """§4.2 step 5: "같은 술어 + deaths == 0 + `Outcome.kind != body_error`"."""
    verdict = skill_gate.stage2_verdict(window(**broken), window(predicate=False),
                                        GOOD_BASELINE)
    assert not verdict["passed"]
    assert expect in verdict["reason"]


def test_stage_two_fails_when_the_pre_window_baseline_did_not_hold():
    """A staged pocket that was already wrong makes the number meaningless, and §10.1
    says it is `fixture_failed` rather than the skill's failure. It is still not a pass."""
    verdict = skill_gate.stage2_verdict(
        window(), window(predicate=False),
        {"passed": False, "reason": "412 already banked"})
    assert not verdict["passed"]
    assert "412 already banked" in verdict["reason"]


def test_stage_two_says_so_when_the_do_nothing_control_also_satisfied_the_predicate():
    """`noop` calls no primitive, so a predicate it satisfies was made true by the world.
    Crediting the skill for that is how a benchmark measures its own fixture."""
    verdict = skill_gate.stage2_verdict(window(), window(predicate=True), GOOD_BASELINE)
    assert not verdict["passed"]
    assert not verdict["control_was_a_control"]
    assert "control ALSO satisfied" in verdict["reason"]


# =====================================================================================
# stage 3 — the kernel, and what it is compared against
# =====================================================================================

def summary(*, gold: int = 0, seconds: float = 300.0, moves: int = 0, uses: int = 0,
            alive: bool = True) -> TrajectorySummary:
    """A window, as the recorder would have left it. `action_counts` needs TWO distinct
    groups for full `_liveness` credit — `fitness.py`'s own anti-freeze rule, ported
    verbatim from v1 — so a summary with one group is a legitimately worse window."""
    return TrajectorySummary(
        start_ts=0.0, end_ts=seconds, gold_start=0, gold_end=gold,
        alive_start=alive, alive_end=alive,
        action_counts={k: v for k, v in (("move", moves), ("use", uses)) if v},
        positions=[(0.0, 100, 100), (seconds, 108, 108)] if moves else [],
    )


def test_stage_three_is_a_comparison_against_the_noop_control_and_not_a_threshold():
    """§4.3. The skill banked gold and moved; the control did nothing at all.

    A threshold is what anima2 was fooled by — variants staged with **no pickaxe** scored
    `produce_term` 610–630, every point of it a fresh account's starting gold
    (`../anima2/anima2/foundry/trajectory.py:330-347`). A comparison over the same window
    cannot be fooled that way, because the control's window contains the same gift.
    """
    verdict = skill_gate.kernel_verdict(summary(gold=900, moves=6, uses=12),
                                        summary())
    assert verdict["passed"]
    assert verdict["skill_fitness"] > verdict["noop_fitness"]
    assert "vs the do-nothing control" in verdict["reason"]


def test_stage_three_fails_a_skill_that_did_not_beat_doing_nothing():
    both = summary(gold=100, moves=4, uses=4)
    verdict = skill_gate.kernel_verdict(both, both)
    assert not verdict["passed"], "equal is not better"


def test_stage_three_gives_a_dead_character_a_gate_of_zero_however_much_it_banked():
    """`viability_gate = alive x liveness x (1 - loop_penalty)`, and `alive_fraction` is
    a channel-(a) binary that channel (b) can refine but never override upward. A window
    the character did not survive scores zero whatever else happened in it."""
    verdict = skill_gate.kernel_verdict(
        summary(gold=5000, moves=9, uses=9, alive=False), summary())
    assert verdict["skill_fitness"] == 0.0
    assert not verdict["passed"]


def test_stage_three_reports_the_channel_a_only_recomputation_beside_the_full_one():
    """anima2's live gate's decisive half (PHASE5.md item 1): recomputing with the
    in-process tap excluded must still rank the honest worker above the idle one. If it
    does not, the ranking was leaning on the channel the agent shares a process with."""
    verdict = skill_gate.kernel_verdict(summary(gold=900, moves=6, uses=12), summary())
    assert set(verdict["breakdown"]) == {"skill", "noop", "skill_channel_a",
                                         "noop_channel_a"}
    assert verdict["channel_a_agrees"]
    assert verdict["breakdown"]["skill_channel_a"]["produce_term"] == 0.0


def test_the_weights_are_the_locked_ones_and_this_test_is_where_a_change_would_show():
    """§4.3: "잠긴 가중치 … 그대로". They are facts of the ruler, not of the agent, and a
    commit that edited them should have to edit this line too."""
    from anima_agent.foundry import fitness

    assert (fitness.W_SKILL, fitness.W_WORTH, fitness.W_PRODUCE,
            fitness.GOLD_NORM) == (1.0, 0.3, 0.2, 20.0)


# =====================================================================================
# the kernel refuses to score itself when it is dirty
# =====================================================================================

def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


@pytest.fixture
def kernel_repo(tmp_path):
    """A real git repository with a real kernel directory in it, committed."""
    repo = tmp_path / "repo"
    (repo / "kernel").mkdir(parents=True)
    (repo / "kernel" / "fitness.py").write_text("W_SKILL = 1.0\n")
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "kernel")
    return repo


def test_a_clean_kernel_scores(kernel_repo):
    assert_kernel_clean(kernel_repo, "kernel")   # does not raise


def test_an_EDITED_kernel_refuses_to_score(kernel_repo):
    """`git diff --quiet` catches a tracked-file edit."""
    (kernel_repo / "kernel" / "fitness.py").write_text("W_SKILL = 1000.0\n")
    with pytest.raises(KernelTamperedError, match="uncommitted changes"):
        assert_kernel_clean(kernel_repo, "kernel")


def test_an_UNTRACKED_new_module_in_the_kernel_refuses_to_score(kernel_repo):
    """`git status --porcelain` catches the file `git diff` alone would not see — a
    fresh module dropped into the ruler is exactly as much of a tamper as an edit."""
    (kernel_repo / "kernel" / "extra.py").write_text("W_BONUS = 99.0\n")
    with pytest.raises(KernelTamperedError, match="untracked/uncommitted"):
        assert_kernel_clean(kernel_repo, "kernel")


def test_a_missing_repository_refuses_to_score_rather_than_skipping_the_check(tmp_path):
    """"Refuse to score rather than silently skip the check" — the ported docstring's
    own words, and the only safe direction for a guard to fail in."""
    with pytest.raises(KernelTamperedError):
        assert_kernel_clean(tmp_path / "nowhere", "kernel")


def test_the_gate_checks_the_kernel_before_it_runs_a_single_stage():
    verdict = skill_gate.check_kernel_clean()
    assert set(verdict) == {"clean", "path", "reason"}
    assert verdict["path"] == "anima_agent/foundry"
    assert verdict["clean"], verdict["reason"]


# =====================================================================================
# §4.4 — what a reviewer is handed
# =====================================================================================

def test_the_review_screen_states_the_worst_case_repeat_count_of_every_primitive():
    """§4.4 names this "가장 중요한 것": a reviewer reading `for item in pack(): equip()`
    cannot tell seven calls from two hundred, and the number the world will hold the
    skill to is the runtime's own `SKILL_CALL_CAP`."""
    from anima_agent.skills.runtime import SKILL_CALL_CAP

    worst = skill_promote.worst_case_calls(tasks_mod.HAND_SOURCES["gear_up"])
    assert worst == {"equip": SKILL_CALL_CAP}, "an unbounded `for` is the cap"

    # A `while` with a literal counter bound reads at that bound, not at the loop cap.
    worst = skill_promote.worst_case_calls(tasks_mod.HAND_SOURCES["bank_all"])
    assert worst == {"drop_into": 8, "pick_up": 8}

    # Straight-line code is what it says it is.
    worst = skill_promote.worst_case_calls(tasks_mod.HAND_SOURCES["hunt_one"])
    assert worst["war_mode"] == 1 and worst["attack"] == 1
    assert worst["loot"] == SKILL_CALL_CAP, "the `for` over corpses is unbounded"


def test_promotion_refuses_a_skill_that_did_not_pass_all_three_stages(tmp_path, monkeypatch):
    """§4.4's table has one automatic column and one human column, and `--promote` is
    the last step of the ladder rather than a way around it."""
    import json

    monkeypatch.setattr(skill_promote, "GENERATED", tmp_path)
    monkeypatch.setattr(skill_promote, "LIBRARY_JSON", tmp_path / "library.json")
    directory = tmp_path / "half_done"
    directory.mkdir()
    (directory / "skill.py").write_text(tasks_mod.HAND_SOURCES["gear_up"])
    (directory / "gate.json").write_text(json.dumps({
        "skill": "half_done", "passed": False, "run_dir": "runs/gate-x",
        "stage1": {"tally": "3/3", "passed": True},
        "stage2": {"passed": False, "reason": "the character died inside the window"},
        "stage3": {"skipped": "stage 2 did not pass"},
    }))
    rows = skill_promote.waiting()
    assert [r["name"] for r in rows] == ["half_done"]
    assert rows[0]["stage2"] == "failed"
    with pytest.raises(SystemExit, match="did not pass all three stages"):
        skill_promote.promote("half_done")
    assert not (tmp_path / "library.json").exists(), "nothing was registered"


# =====================================================================================
# §11's completion criterion for P3-D
# =====================================================================================

@pytest.mark.parametrize("name", ["gear_up", "hunt_one", "bank_all"])
def test_the_hand_arm_is_three_out_of_three_at_stage_one(name):
    """§11's P3-D row, verbatim: "**`hand` 팔의 세 스킬(`gear_up`/`hunt_one`/`bank_all`)이
    1단 3/3**".

    These are the skills we wrote ourselves (§7.2's ceiling arm), and the reason to have
    written them is that `authored` alone cannot separate "skills help" from "the
    authoring loop works". They are also the only thing in Phase 3 that exercises the
    DSL, the runtime, the mock and a task predicate at once — if any of the four moves,
    this is what says so.
    """
    task = tasks_mod.by_name(name)
    spec = compile_skill(tasks_mod.HAND_SOURCES[name], tasks_mod.hand_metas()[name])
    assert hasattr(spec, "run"), getattr(spec, "sentence", spec)
    result = unit_verify(task, spec)
    assert result.tally == f"{UNIT_RUNS}/{UNIT_RUNS}", [
        (r.verdict, r.reason) for r in result.runs]
    assert all(r.primitives >= 1 for r in result.runs), "a pass needs a primitive"


def test_every_task_has_a_control_with_a_matching_signature():
    """§4.3's control has to be callable where the skill is callable, or the two windows
    are not the same measurement."""
    for task in tasks_mod.TASKS:
        source = tasks_mod.noop_source(task)
        spec = compile_skill(source, SkillMeta(
            name=tasks_mod.NOOP_NAME, description="the control",
            args=tuple(SkillArg(a, "serial") for a in task.arg_names)))
        assert hasattr(spec, "run"), getattr(spec, "sentence", spec)
        assert list(spec.input_schema["properties"]) == list(task.arg_names)


def test_the_three_tasks_serialize_to_the_task_json_section_five_one_asks_for():
    """`task.json` is "만들어진 이유 — Task 의 직렬화" (§5.1). It carries the data and
    POINTS AT the code, because a predicate is code and pretending otherwise would make
    `task.json` a description of a thing rather than the thing."""
    import json

    for task in tasks_mod.TASKS:
        doc = task.to_json()
        json.dumps(doc)                       # it really is serializable
        assert doc["name"] == task.name
        assert doc["args"] == list(task.arg_names)
        assert doc["code"]["module"] == "anima_agent.skills.tasks"
        assert doc["code"]["succeeded"].startswith("_")
        # `setup` is code too, and `task.json` points at it rather than serializing a
        # snapshot-dependent list of calls as if it were fixed data.
        assert isinstance(doc["setup"], str)


# --- D34: one hostile predicate, not two --------------------------------------------

def test_the_task_hostile_predicate_is_the_repos_hostile_predicate():
    """`skills/tasks.py::_hostiles` read `notoriety in (5, 6)` while every other hostile
    test in this repository reads `judge.HOSTILE_NOTORIETY` = {3, 4, 5, 6}.

    The staged Ettin reads **4** (`staging/warrior.py:946`, measured before the first B1
    day), so `_first_hostile` returned `{"serial": None}` in a pocket holding three
    pinned Ettins, and the hand-written `hunt_one` failed its live gate at the schema
    boundary — `None is not of type 'string'` — without executing a line.

    Two sets that must agree, asserted rather than remembered.
    """
    from anima_agent.anima2.constants import HOSTILE_NOTORIETY
    from anima_agent.judge import HOSTILE_NOTORIETY as JUDGE_SET
    from anima_agent.tools.v1 import ATTACKABLE_NOTORIETY

    assert set(HOSTILE_NOTORIETY) == set(JUDGE_SET) == set(ATTACKABLE_NOTORIETY)
    assert 4 in HOSTILE_NOTORIETY, "the Ettin this fixture stages reads 4"


def test_an_ettin_with_no_status_bar_is_still_a_hostile():
    """The other half of D34. This bridge reports `hits=0/0` for every mobile the client
    has not asked a status bar for, the freshly pinned Ettin included
    (`staging/warrior.py:900`) — so an `m.hits > 0` clause hides exactly the target the
    task is about. anima2 carried the identical clause and its spawner buried the
    warrior.
    """
    import types

    from anima_agent.skills import tasks as tasks_mod

    def mobile(serial, notoriety, hits):
        return types.SimpleNamespace(serial=serial, notoriety=notoriety, hits=hits,
                                     hits_max=hits)

    snap = types.SimpleNamespace(obs=types.SimpleNamespace(
        player=types.SimpleNamespace(serial=0x1),
        mobiles=[mobile(0x1, 1, 150),              # us
                 mobile(0x40, 1, 100),             # the banker, innocent
                 mobile(0x50, 4, 0),               # a pinned Ettin, no status bar
                 mobile(0x60, 4, 62)]))            # an Ettin we have hit

    foes = tasks_mod._hostiles(snap)
    assert [hex(m.serial) for m in foes] == ["0x50", "0x60"]
    assert tasks_mod._first_hostile(snap) == {"serial": "0x00000050"}

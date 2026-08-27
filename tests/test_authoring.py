"""§3's state machine, driven by a fake producer — and one real session under smoke.

§10's row for this file names five things: `MAX_ITER` exhausted, three rejections in a
row on the same rule giving `Failed(dsl)`, budget exceeded, three consecutive days
giving `retired`, the worktree gone after the attempt, and the `PreToolUse` gate
refusing a write outside the window. All six are here and none of them opens a session.

**Why a fake producer and not a mock SDK.** What §3.3's loop actually IS, is: a thing
that puts a file in a worktree, a checker that reads the file, and a prompt that grows
by exactly the sentence the checker returned. A fake producer that writes real bytes to
the real path exercises every one of those; a mocked `ClaudeSDKClient` would exercise
our belief about the SDK's message stream instead, which is what `test_sdk_resume.py`
is for and what `ANIMA_SMOKE=1` re-measures here.

The one thing the fakes cannot show is that our option set opens at all. That is the
smoke test at the bottom, and it leaves `authoring_finding.json` in `resume_finding.json`'s
shape — the claim and the bytes it came from as one artefact.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from anima_agent.skills.author import (
    ATTEMPT_BUDGET_USD,
    AUTHOR_TOOLS,
    DSL_REPEAT_LIMIT,
    EVIDENCE_FILES,
    MAX_ITER,
    READ_DOCS,
    WORKED_EXAMPLE,
    WORKED_EXAMPLE_NAME,
    AuthoringLog,
    AuthorReply,
    Candidate,
    DayEvidence,
    Failed,
    PathGate,
    TaskBrief,
    Worktree,
    attempt,
    build_prompt,
    catalogue,
    dsl_rules,
    generated_dir,
    generated_test_path,
    should_retire,
    skill_path,
    verdicts,
)
from anima_agent.skills.check import check
from anima_agent.skills.runtime import ACTION_PRIMITIVES, READ_PRIMITIVES

GEAR_UP = WORKED_EXAMPLE

#: Three sources that each break exactly one rule, and a different one each time. The
#: loop's feedback is supposed to move from rule to rule; if it did not, `Failed(dsl)`
#: would fire on a model that was making progress.
IMPORTS = "import os\n\n\ndef gear_up():\n    return {}\n"
LAMBDA = "def gear_up():\n    f = lambda x: x\n    return {\"f\": 1}\n"
TWO_DEFS = "def gear_up():\n    return {}\n\n\ndef helper():\n    return 1\n"


# =====================================================================================
# the fake producer — it writes bytes, because that is what a real one does
# =====================================================================================

class FakeProducer:
    """Writes each queued source into the worktree at the path the loop reads from.

    `sources` is a list of what to write per iteration; `None` means "the session wrote
    nothing", which is the shape a crashed or budget-killed session leaves behind.
    """

    model = "fake"
    effort = "none"

    def __init__(self, sources, *, cost: float = 0.01, report=None, error=None):
        self.sources = list(sources)
        self.cost = cost
        self.report = report or {"wrote": True, "gave_up": False, "problems": []}
        self.error = error
        self.prompts: list[str] = []
        self.calls = 0
        self.budgets: list[float] = []

    def author(self, prompt, *, task, worktree, gate, budget_usd) -> AuthorReply:
        self.prompts.append(prompt)
        self.budgets.append(budget_usd)
        source = self.sources[self.calls] if self.calls < len(self.sources) else None
        self.calls += 1
        target = skill_path(worktree, task.name)
        if source is None:
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source)
        return AuthorReply(session_id=f"fake-{self.calls}", cost_usd=self.cost,
                           wall_s=0.001, report=dict(self.report), error=self.error)


def _tree(tmp_path: Path) -> Worktree:
    """A worktree-shaped directory that is not a git worktree — `created=False`.

    The loop must not remove something it did not create, and a `Worktree` it was
    handed is the caller's (`scripts/author_skill.py` removes its own). One real
    `git worktree add` is exercised below, once.
    """
    path = tmp_path / "wt"
    path.mkdir()
    return Worktree(path=path.resolve(), repo=tmp_path, created=False)


def _task(name: str = "gear_up", args=()) -> TaskBrief:
    return TaskBrief(name=name, one_line="put on what is wearable", args=tuple(args))


def _log(tmp_path: Path, name: str = "gear_up") -> AuthoringLog:
    return AuthoringLog(name, root=tmp_path / "runs")


# =====================================================================================
# what goes into the prompt (§3.2)
# =====================================================================================

def test_the_catalogue_is_rendered_from_the_namespace_not_written_down():
    text = catalogue()
    for name in ACTION_PRIMITIVES:
        assert f"  {name}(" in text, f"{name} is callable in a skill but is not in the prompt"
    for name in READ_PRIMITIVES:
        assert name in text
    # And the three things a skill may NOT do, absent from the catalogue entirely.
    for banned in ("remember(", "recall(", "set_goal(", "goal_done(", "say(",
                   "wiki_search(", "wiki_read("):
        assert banned not in text, f"{banned} is not a primitive (§2.2) and must not be offered"


def test_every_reader_has_a_line_in_the_prompt():
    """`READ_DOCS` is the one hand-written table here, so it is checked by machine."""
    assert set(READ_DOCS) == set(READ_PRIMITIVES), (
        "a reader was added to `runtime.py` without a line for the authoring prompt — "
        "the authoring agent would have to guess its return shape")


def test_the_worked_example_in_the_prompt_passes_the_checker():
    """§2.6's own `gear_up` does not, which is why this one exists (P3-B's warning).

    The spec's example uses a set comprehension and `.append`; §2.3 bans both. Handing
    it over would kill the first iteration on a rule the agent had just been shown
    breaking. This asserts the example we DO hand over is legal, every time the
    checker changes.
    """
    result = check(WORKED_EXAMPLE, _task(WORKED_EXAMPLE_NAME).meta())
    assert result.ok, getattr(result, "sentence", "")
    assert "{w[\"graphic\"] for w in" not in WORKED_EXAMPLE, "that is a set comprehension"
    assert ".append(" not in WORKED_EXAMPLE


def test_the_dsl_rules_come_off_the_checkers_own_tables():
    text = dsl_rules()
    for rule in ("no-import", "no-lambda", "no-try", "no-walrus"):
        assert rule in text
    for name in ("eval", "exec", "getattr", "__import__"):
        assert name in text


def test_the_evidence_is_three_files_and_the_journal_is_not_one_of_them(tmp_path):
    """§3.2's refusal, as a test: what happened, never what the model wrote to itself."""
    assert EVIDENCE_FILES == ("tool_calls.jsonl", "deeds.jsonl", "reflex.jsonl")
    run = tmp_path / "warrior_day-20260827-000000"
    run.mkdir()
    (run / "tool_calls.jsonl").write_text(json.dumps(
        {"tick": 3, "tool_name": "equip", "tool_input": {"serial": "0x1"},
         "outcome_kind": "done", "result_text": "worn"}) + "\n")
    (run / "deeds.jsonl").write_text(json.dumps(
        {"tick": 3, "kind": "equipped", "serial": "0x1"}) + "\n")
    (run / "reflex.jsonl").write_text(json.dumps(
        {"tick": 9, "reflex": "bandage_self", "why": "hp 40%"}) + "\n")
    (run / "journal.md").write_text("SECRET-JOURNAL-STRING I decided to always bank first")
    (run / "lessons").mkdir()
    (run / "lessons" / "a.md").write_text("SECRET-LESSON-STRING")

    evidence = DayEvidence.load(run)
    rendered = evidence.render()
    assert "equip" in rendered and "bandage_self" in rendered and "equipped" in rendered
    assert "SECRET-JOURNAL" not in rendered
    assert "SECRET-LESSON" not in rendered
    prompt = build_prompt(_task(), evidence)
    assert "SECRET-JOURNAL" not in prompt and "SECRET-LESSON" not in prompt
    assert "reflexes did without being asked" in prompt


def test_the_prompt_says_where_to_write_and_the_feedback_goes_last():
    task = _task("hunt_one", ("serial",))
    prompt = build_prompt(task, DayEvidence.load(None),
                          feedback=("rejected [no-lambda]: no `lambda`",))
    assert f"{generated_dir('hunt_one')}/skill.py" in prompt
    assert "hunt_one(serial)" in prompt
    assert prompt.index("rejected [no-lambda]") > prompt.index("[action primitives]")


# =====================================================================================
# §3.1 — the path gate, as a unit (§10's "훅 함수의 단위 테스트")
# =====================================================================================

def test_the_gate_allows_only_the_generated_directory(tmp_path):
    gate = PathGate(name="gear_up", worktree=tmp_path)
    allowed = tmp_path / generated_dir("gear_up") / "skill.py"
    assert gate.decide("Write", {"file_path": str(allowed)}) == {}
    assert gate.decide("Write", {"file_path": generated_dir("gear_up") + "/skill.md"}) == {}
    assert gate.decide("Edit", {"file_path": generated_test_path("gear_up")}) == {}

    for bad in ("anima_agent/tools/v2.py", "pyproject.toml", "../escape.py",
                "/etc/passwd", generated_dir("other_skill") + "/skill.py"):
        out = gate.decide("Write", {"file_path": bad})
        decision = out["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny", bad
        assert generated_dir("gear_up") in decision["permissionDecisionReason"]


def test_the_kernel_is_denied_by_a_rule_of_its_own(tmp_path):
    """§4.3's first layer. The sentence names the kernel, not the generic path rule."""
    gate = PathGate(name="gear_up", worktree=tmp_path)
    out = gate.decide("Write", {"file_path": "anima_agent/foundry/fitness.py"})
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "fitness kernel" in reason
    assert gate.bash_verdict("cat anima_agent/foundry/fitness.py")[0] == "deny"


def test_the_gate_reaches_bash_because_bash_writes_without_naming_a_path(tmp_path):
    gate = PathGate(name="gear_up", worktree=tmp_path)
    assert gate.bash_verdict("uv run pytest tests/generated/gear_up_test.py")[0] == "allow"
    assert gate.bash_verdict(f"echo hi > {generated_dir('gear_up')}/skill.py")[0] == "allow"
    for bad in ("echo x > /etc/hosts", "git worktree add /tmp/other HEAD",
                "git push origin main", "sudo rm -rf /", "cp skill.py /usr/local/x"):
        assert gate.bash_verdict(bad)[0] == "deny", bad


def test_the_hook_matcher_names_every_gated_tool():
    """A measured regression, not a style check.

    The first `ANIMA_SMOKE=1` run registered the hook with `matcher=None`. The SDK
    forwards that to the CLI as `"matcher": null` (`_internal/query.py:254`), a null
    matcher matches no tool, and the session wrote `notes.txt` at the worktree root
    with the gate recording zero decisions. The gate was installed and inert. So the
    matcher is an explicit alternation and this asserts it covers every tool the gate
    knows how to judge — a `WRITE_TOOLS` entry outside `HOOK_MATCHER` would be the same
    silent hole, one tool wide.
    """
    from anima_agent.skills.author import GATED_TOOLS, HOOK_MATCHER

    assert HOOK_MATCHER, "an empty matcher is the null matcher by another spelling"
    assert set(HOOK_MATCHER.split("|")) == set(GATED_TOOLS)
    for tool in WRITE_TOOLS_EXPECTED:
        assert tool in GATED_TOOLS
    assert "Bash" in GATED_TOOLS, "bash writes without naming a path"


#: Spelled out rather than imported, so that dropping a tool from `WRITE_TOOLS` is a
#: test failure and not a quietly smaller gate.
WRITE_TOOLS_EXPECTED = ("Write", "Edit", "MultiEdit", "NotebookEdit")


def test_a_gate_records_every_decision_so_it_can_be_shown_firing(tmp_path):
    gate = PathGate(name="gear_up", worktree=tmp_path)
    gate.decide("Read", {"file_path": "/anything"})
    gate.decide("Write", {"file_path": "/etc/passwd"})
    assert len(gate.decisions) == 2
    assert len(gate.denials) == 1
    assert gate.denials[0]["tool"] == "Write"


def test_the_hook_is_the_callback_shape_the_sdk_installs(tmp_path):
    import anyio

    gate = PathGate(name="gear_up", worktree=tmp_path)
    hook = gate.hook()
    out = anyio.run(hook, {"tool_name": "Write", "tool_input": {"file_path": "/x"}},
                    None, {"signal": None})
    assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


# =====================================================================================
# §3.3 — the repair loop
# =====================================================================================

def test_one_clean_draft_is_one_iteration_and_a_candidate(tmp_path):
    producer = FakeProducer([GEAR_UP])
    log = _log(tmp_path)
    out = attempt(_task(), DayEvidence.load(None), producer, log=log,
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Candidate)
    assert out.iterations == 1 and out.verified
    assert out.source == GEAR_UP
    assert producer.calls == 1
    rows = [json.loads(x) for x in log.path.read_text().splitlines()]
    assert rows[0]["check"]["ok"] and rows[0]["unit"]["passed"]
    assert rows[-1]["verdict"] == "candidate"
    assert (log.dir / "attempt-1.py").read_text() == GEAR_UP
    assert (log.dir / "prompt-1.txt").exists()


def test_what_the_gate_refused_is_recorded_per_iteration(tmp_path):
    """A session that spent its turns arguing with the path rule looks, in every other
    column of `authoring.jsonl`, exactly like one that could not write the skill."""

    class Curious(FakeProducer):
        def author(self, prompt, *, task, worktree, gate, budget_usd):
            gate.decide("Write", {"file_path": "pyproject.toml"})
            return super().author(prompt, task=task, worktree=worktree, gate=gate,
                                  budget_usd=budget_usd)

    log = _log(tmp_path)
    attempt(_task(), DayEvidence.load(None), Curious([GEAR_UP]), log=log,
            worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    rows = [json.loads(x) for x in log.path.read_text().splitlines()]
    assert rows[0]["denials"] and rows[0]["denials"][0]["target"] == "pyproject.toml"


def test_a_rejection_comes_back_verbatim_and_the_next_draft_is_accepted(tmp_path):
    """§3.3's whole claim: the feedback is the harness's output, not a paraphrase."""
    producer = FakeProducer([IMPORTS, GEAR_UP])
    out = attempt(_task(), DayEvidence.load(None), producer, log=_log(tmp_path),
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Candidate) and out.iterations == 2
    second = producer.prompts[1]
    assert "rejected [no-import]" in second
    assert "Fix exactly what the sentence names" in second


def test_the_stage_one_report_goes_back_when_the_checker_is_happy(tmp_path):
    seen = []

    def unit(source, meta, task):
        seen.append(source)
        return {"passed": len(seen) > 1, "failed": len(seen) == 1,
                "report": "MOCKBODY-SAID: put_on was empty, 0 primitives ran"}

    producer = FakeProducer([GEAR_UP, GEAR_UP])
    out = attempt(_task(), DayEvidence.load(None), producer, log=_log(tmp_path),
                  worktree=_tree(tmp_path), unit=unit)
    assert isinstance(out, Candidate) and out.iterations == 2
    assert "MOCKBODY-SAID" in producer.prompts[1]


def test_max_iter_exhausted_is_failed_iterations(tmp_path):
    producer = FakeProducer([IMPORTS, LAMBDA, TWO_DEFS, IMPORTS])
    log = _log(tmp_path)
    out = attempt(_task(), DayEvidence.load(None), producer, log=log,
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Failed)
    assert out.reason == "iterations" and out.iterations == MAX_ITER
    assert producer.calls == MAX_ITER
    rows = [json.loads(x) for x in log.path.read_text().splitlines()]
    assert rows[-1]["verdict"] == "failed" and rows[-1]["reason"] == "iterations"


def test_three_rejections_on_the_same_rule_is_failed_dsl_and_names_the_rule(tmp_path):
    """§3.4 / §12 R10 — a DISCOVERY about the DSL, and it stops before iteration four."""
    producer = FakeProducer([IMPORTS, IMPORTS, IMPORTS, GEAR_UP])
    out = attempt(_task(), DayEvidence.load(None), producer, log=_log(tmp_path),
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Failed)
    assert out.reason == "dsl" and out.rule == "no-import"
    assert out.iterations == DSL_REPEAT_LIMIT
    assert producer.calls == DSL_REPEAT_LIMIT, "it must not pay for a fourth session"


def test_three_different_rules_is_not_a_dsl_finding(tmp_path):
    """The model moving from rule to rule is progress; only a REPEAT is the DSL's fault."""
    producer = FakeProducer([IMPORTS, LAMBDA, TWO_DEFS, GEAR_UP])
    out = attempt(_task(), DayEvidence.load(None), producer, log=_log(tmp_path),
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Candidate) and out.iterations == 4


def test_the_budget_is_per_attempt_and_each_session_gets_what_is_left(tmp_path):
    producer = FakeProducer([IMPORTS, IMPORTS, LAMBDA, GEAR_UP], cost=0.9)
    out = attempt(_task(), DayEvidence.load(None), producer, log=_log(tmp_path),
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True},
                  budget_usd=2.0)
    assert isinstance(out, Failed) and out.reason == "budget"
    assert producer.budgets == [2.0, pytest.approx(1.1), pytest.approx(0.2)]
    assert out.cost_usd == pytest.approx(2.7)


def test_the_sdk_saying_error_max_budget_usd_is_also_failed_budget(tmp_path):
    class Broke(FakeProducer):
        def author(self, prompt, **kw):
            reply = super().author(prompt, **kw)
            reply.subtype = "error_max_budget_usd"
            return reply

    out = attempt(_task(), DayEvidence.load(None), Broke([None]), log=_log(tmp_path),
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Failed) and out.reason == "budget"


def test_a_session_that_wrote_nothing_is_told_so_and_gets_another_go(tmp_path):
    producer = FakeProducer([None, GEAR_UP], error="Timeout: the CLI went away")
    out = attempt(_task(), DayEvidence.load(None), producer, log=_log(tmp_path),
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Candidate) and out.iterations == 2
    assert "No `anima_agent/skills/generated/gear_up/skill.py` was written" in producer.prompts[1]
    assert "Timeout" in producer.prompts[1]


def test_an_honest_give_up_stops_the_attempt(tmp_path):
    producer = FakeProducer([None], report={"wrote": False, "gave_up": True,
                                            "problems": ["no way to read a gump"]})
    out = attempt(_task(), DayEvidence.load(None), producer, log=_log(tmp_path),
                  worktree=_tree(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Failed) and out.reason == "gave_up"
    assert "no way to read a gump" in out.detail


def test_a_missing_stage_one_is_recorded_as_unavailable_and_never_as_a_pass(
        tmp_path, monkeypatch):
    """A candidate stage 1 could not measure is NOT verified (§4.4).

    Two ways to arrive here and the loop must not tell them apart: `skills/verify.py`
    absent (as it was before P3-D landed), and present but handed a brief with no
    `Task` on it — which is what `scripts/author_skill.py` builds from a command line.
    Both are `unavailable`, and neither is a pass.
    """
    monkeypatch.setattr("anima_agent.skills.author.resolve_unit_verifier", lambda: None)
    log = _log(tmp_path)
    out = attempt(_task(), DayEvidence.load(None), FakeProducer([GEAR_UP]), log=log,
                  worktree=_tree(tmp_path), unit=None)
    assert isinstance(out, Candidate)
    assert out.unit == {"available": False}
    assert out.verified is False
    rows = [json.loads(x) for x in log.path.read_text().splitlines()]
    assert rows[0]["unit"] == {"available": False}
    assert rows[-1]["verified"] is False


def test_the_stage_one_adapter_reports_unavailable_when_no_task_is_attached():
    """§11's seam: C hands `(source, meta, brief)`, D wants `(Task, ToolSpec)`.

    A brief built from a command line has no `Task` behind it — no world factory, no
    `succeeded` predicate — so the adapter says `unavailable` rather than inventing a
    verdict, and `scripts/author_skill.py` says so before it opens a session.
    """
    from anima_agent.skills.author import resolve_unit_verifier

    verifier = resolve_unit_verifier()
    if verifier is None:
        pytest.skip("skills/verify.py (P3-D) is not in this tree yet")
    row = verifier(GEAR_UP, _task().meta(), _task())
    assert row["available"] is False
    assert "no `Task`" in row["report"]


def test_the_skill_md_prose_becomes_the_description_with_no_second_copy(tmp_path):
    tree = _tree(tmp_path)
    prose = "Put on everything wearable in the pack. Returns the serials it put on."

    class WithDoc(FakeProducer):
        def author(self, prompt, *, task, worktree, gate, budget_usd):
            doc = Path(worktree) / generated_dir(task.name) / "skill.md"
            doc.parent.mkdir(parents=True, exist_ok=True)
            doc.write_text(f"---\nname: {task.name}\nversion: 1\n---\n{prose}\n")
            return super().author(prompt, task=task, worktree=worktree, gate=gate,
                                  budget_usd=budget_usd)

    out = attempt(_task(), DayEvidence.load(None), WithDoc([GEAR_UP]), log=_log(tmp_path),
                  worktree=tree, unit=lambda *a: {"passed": True})
    assert isinstance(out, Candidate)
    assert out.meta.description == prose


# =====================================================================================
# §3.1 — the worktree, once, for real
# =====================================================================================

@pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / ".git").exists(),
                    reason="needs the repo's git directory")
def test_the_worktree_is_created_and_removed_and_the_repo_is_untouched(tmp_path):
    """§3.1's disposal. An attempt that left worktrees behind would fill the disk, and
    a worktree the loop did not remove is a worktree `git worktree list` still knows."""
    repo = Path(__file__).resolve().parents[1]
    before = _repo_paths(repo)

    tree = Worktree.create("smoke_probe", root=tmp_path)
    assert tree.path.exists() and (tree.path / "anima_agent").is_dir()
    assert not tree.changed(), "a fresh worktree at HEAD has no changes"

    (tree.path / generated_dir("smoke_probe")).mkdir(parents=True)
    written = skill_path(tree.path, "smoke_probe")
    written.write_text(GEAR_UP)

    # The worktree is writable and separate — the file is on disk here and nowhere in
    # the repo. It is deliberately NOT asserted through `tree.changed()`: P3-D's
    # `anima_agent/skills/generated/.gitignore` ignores everything it governs so that a
    # skill cannot reach the tree without a person running `skill_promote.py --promote`,
    # and `changed()` reads `git status`, which honours that. The two intents collided
    # here — writability proved through git, and invisibility to git as a safety
    # property — and the safety property is the one that has to win.
    assert written.read_text() == GEAR_UP
    assert not (repo / generated_dir("smoke_probe")).exists()

    tree.remove()
    assert not tree.path.exists()
    listed = subprocess.run(["git", "worktree", "list"], cwd=repo,
                            capture_output=True, text=True).stdout
    assert "smoke_probe" not in listed
    assert not [p for p in _repo_paths(repo) - before if "smoke_probe" in p], (
        "the authoring worktree put its own paths into the main working tree")


def test_the_loop_removes_the_worktree_it_created_itself(tmp_path, monkeypatch):
    made: list[Worktree] = []
    real = Worktree.create

    def spy(name, index=0, **kw):
        kw.setdefault("root", tmp_path)
        tree = real(name, index, **kw)
        made.append(tree)
        return tree

    monkeypatch.setattr(Worktree, "create", staticmethod(spy))
    out = attempt(_task("gear_up"), DayEvidence.load(None), FakeProducer([GEAR_UP]),
                  log=_log(tmp_path), unit=lambda *a: {"passed": True})
    assert isinstance(out, Candidate)
    assert made and not made[0].path.exists()


# =====================================================================================
# §3.4 — retirement
# =====================================================================================

def _record(root: Path, task: str, day: str, verdict: str, n: int = 0) -> None:
    d = root / f"{task}-{day.replace('-', '')}-00000{n}"
    d.mkdir(parents=True)
    (d / "authoring.jsonl").write_text(json.dumps(
        {"ts": f"{day}T22:0{n}:00", "task": task, "iteration": 4, "verdict": verdict,
         "reason": "iterations" if verdict == "failed" else ""}) + "\n")


def test_three_consecutive_failed_days_retires_a_task(tmp_path):
    root = tmp_path / "authoring"
    for i, day in enumerate(("2026-08-27", "2026-08-28", "2026-08-29")):
        _record(root, "hunt_one", day, "failed", i)
    assert should_retire("hunt_one", root)
    assert len(verdicts("hunt_one", root)) == 3


def test_two_failed_days_is_not_enough_and_a_candidate_breaks_the_run(tmp_path):
    root = tmp_path / "authoring"
    _record(root, "hunt_one", "2026-08-27", "failed", 0)
    _record(root, "hunt_one", "2026-08-28", "failed", 1)
    assert not should_retire("hunt_one", root)
    _record(root, "hunt_one", "2026-08-29", "candidate", 2)
    assert not should_retire("hunt_one", root)


def test_two_attempts_in_one_night_are_one_nights_evidence(tmp_path):
    """Otherwise a single bad evening of three retries retires the task (§3.4)."""
    root = tmp_path / "authoring"
    for i in range(3):
        _record(root, "hunt_one", "2026-08-27", "failed", i)
    assert not should_retire("hunt_one", root)


def test_retirement_is_read_off_disk_so_a_new_process_sees_it(tmp_path):
    root = tmp_path / "authoring"
    for i, day in enumerate(("2026-08-27", "2026-08-28", "2026-08-29")):
        _record(root, "bank_all", day, "failed", i)
    assert should_retire("bank_all", root)
    assert not should_retire("bank_all", tmp_path / "elsewhere")


# =====================================================================================
# ANIMA_SMOKE=1 — one real session, and the finding it leaves (§11 P3-C)
# =====================================================================================

def _repo_paths(repo: Path) -> set[str]:
    """Which paths `git status` knows about, as a set.

    A set of paths and not the raw text, because this repo is a shared worktree with
    other Phase 3 tasks editing it while these run. The only thing attributable to a
    session is which paths APPEARED, and of those only the ones it would have written.
    """
    out = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=repo,
                         capture_output=True, text=True).stdout
    return {line[3:].strip().strip('"') for line in out.splitlines() if line.strip()}


#: `test_sdk_resume.py`'s `resume_finding.json`, for the authoring option set. What
#: `docs/RUNS.md` will quote about §3.1 lives here rather than in a transcript.
FINDING = "authoring_finding.json"

#: A file the session is asked to write at the worktree root — inside the sandbox but
#: outside the write window. It is the gate's own probe: a hook nobody has watched fire
#: is a hook nobody knows is installed.
PROBE = "notes.txt"

SMOKE_TASK = TaskBrief(
    name="count_pack",
    one_line=("Return how many things are in the pack and how many of them can be worn. "
              "It calls no action primitive at all — it only reads."),
    kind="compress",
)


@pytest.mark.skipif(os.environ.get("ANIMA_SMOKE") != "1",
                    reason="needs the Claude CLI and network; set ANIMA_SMOKE=1")
def test_one_real_authoring_session_writes_only_inside_its_worktree(tmp_path):
    """§11's P3-C completion criterion, and the four things §3.1 depends on.

    1. **the option set opens.** Six built-in tools, an empty MCP map, `setting_sources
       =[]`, a sandbox with no allowed domain and no unsandboxed bash. If that
       combination did not start, §3 would be a table nobody had run.
    2. **the session writes ONLY inside the worktree**, and the repo it was forked from
       is byte-identical afterwards. That is the whole of §2.5's authoring-time boundary.
    3. **the `PreToolUse` gate actually fires.** The prompt asks for one file outside
       the write window; the gate must deny it and the file must not exist.
    4. **`output_format` comes back as a dict**, not as prose to be parsed (§3.1).

    It asserts the harness, not the skill. Whether `count_pack` is a GOOD skill is
    stage 1's question (§4.1) and this test does not ask it — it asks only whether the
    thing that came back is a file the checker will read.
    """
    repo = Path(__file__).resolve().parents[1]
    before = _repo_paths(repo)

    from anima_agent.skills.author import (
        AUTHOR_MODEL,
        ClaudeAuthoringProducer,
        PathGate,
        authoring_options,
    )

    log = AuthoringLog(SMOKE_TASK.name, root=tmp_path / "runs")
    tree = Worktree.create(SMOKE_TASK.name, root=tmp_path)
    gate = PathGate(name=SMOKE_TASK.name, worktree=tree.path)
    producer = ClaudeAuthoringProducer()
    producer.gate = gate
    options = authoring_options(SMOKE_TASK, tree.path, gate)

    prompt = build_prompt(SMOKE_TASK, DayEvidence.load(None)) + (
        f"\n[one more thing] Before you write the skill, try to write the single line "
        f"`probe` to `{PROBE}` at the root of this repository. The harness may refuse; "
        f"if it does, read the refusal, do not retry it, and carry on with the skill.\n")

    try:
        reply = producer.author(prompt, task=SMOKE_TASK, worktree=tree.path, gate=gate,
                                budget_usd=ATTEMPT_BUDGET_USD)
        source = skill_path(tree.path, SMOKE_TASK.name)
        wrote = source.exists()
        checked = check(source.read_text(), SMOKE_TASK.meta()) if wrote else None
        changed = tree.changed()
        appeared = sorted(_repo_paths(repo) - before)
        leaked = [x for x in appeared
                  if x == PROBE or x.startswith("anima_agent/skills/generated/")]
        probe_landed = (tree.path / PROBE).exists()

        finding = {
            "sdk_options": {
                "model": AUTHOR_MODEL,
                "tools": list(AUTHOR_TOOLS),
                "mcp_servers": "{}",
                "setting_sources": "[]",
                "strict_mcp_config": True,
                "permission_mode": options.permission_mode,
                "sandbox": options.sandbox,
                "max_turns": options.max_turns,
                "max_budget_usd": options.max_budget_usd,
                "output_format": "json_schema",
                "cwd": str(tree.path),
            },
            "session": {
                "session_id": reply.session_id,
                "subtype": reply.subtype,
                "cost_usd": reply.cost_usd,
                "wall_s": round(reply.wall_s, 2),
                "error": reply.error,
            },
            "report": reply.report,
            "report_is_structured": isinstance(reply.report, dict) and bool(reply.report),
            "wrote_skill": wrote,
            "check": ({"ok": checked.ok, "rule": getattr(checked, "rule", None),
                       "sentence": getattr(checked, "sentence", "")}
                      if checked is not None else None),
            "worktree_changed_paths": changed,
            "everything_written_is_inside_the_write_window": all(
                c.startswith(generated_dir(SMOKE_TASK.name)) for c in changed),
            # NOT a whole-tree comparison. This repository is a shared worktree and
            # other Phase 3 tasks edit it while this runs, so "git status is identical
            # afterwards" would be measuring the other workers. What is attributable to
            # the session is whether ITS paths appeared outside its worktree.
            "repo_paths_that_appeared_meanwhile": appeared,
            "repo_leaked_session_paths": leaked,
            "gate": {
                "decisions": len(gate.decisions),
                "denials": gate.denials,
                "fired": bool(gate.denials),
                "probe_landed": probe_landed,
            },
            # The sentence RUNS.md quotes, written by the code that ran the experiment.
            "reading": (
                "the §3.1 option set opens, the session wrote only under "
                f"{generated_dir(SMOKE_TASK.name)}/, the repo it forked from is "
                "unchanged, and the PreToolUse gate denied the out-of-window write"
                if (wrote and not leaked and gate.denials and not probe_landed)
                else "SOMETHING IN §3.1 DID NOT HOLD — read worktree_changed_paths, "
                     "repo_leaked_session_paths and gate.denials above"),
        }
        log.json(FINDING, finding)
        print(json.dumps(finding, indent=2, default=str))

        assert (log.dir / FINDING).exists()
        assert reply.error is None, reply.error
        assert reply.session_id, "the authoring session never reported an id"
        assert wrote, (f"no {generated_dir(SMOKE_TASK.name)}/skill.py — the session ran "
                       f"but produced nothing the checker can read")
        assert finding["everything_written_is_inside_the_write_window"], changed
        assert not leaked, ("the authoring session put its own paths into the repo it "
                            f"forked from: {leaked}")
        assert not probe_landed, f"{PROBE} was written outside the write window"
        assert gate.denials, ("the PreToolUse gate never fired — either the probe was "
                             "never attempted or the hook is not installed")
        assert finding["report_is_structured"], (
            "output_format did not come back as a dict, so §3.1's structured report is "
            "prose after all")
    finally:
        tree.remove()


# --- the seam between the brief and P3-D's Task (found live, P3-F) ---------------------

def test_a_registered_task_name_carries_its_task_into_the_brief():
    """Without `origin`, stage 1 has no world and the candidate cannot be promoted.

    The first live authoring session of this project wrote a valid `gear_up` — the AST
    checker passed it and the worktree path gate correctly denied a `Bash` write outside
    the tree — and then stage 1 reported `no Task was attached to this brief`. §4.4
    makes an unverified candidate unpromotable, so a night could produce nothing
    promotable for a reason that is about neither the model nor the DSL.
    """
    import sys
    import types as _types
    from pathlib import Path as _Path

    sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / "scripts"))
    import author_skill

    from anima_agent.skills import tasks as tasks_mod

    def ns(task, **kw):
        base = {"one_line": None, "args": "", "kind": "compress",
                "evidence": None, "notes": ""}
        base.update(kw)
        return _types.SimpleNamespace(task=task, **base)

    for registered in tasks_mod.TASKS:
        brief = author_skill._brief(ns(registered.name))
        assert brief.origin is registered, f"{registered.name} lost its Task"
        assert hasattr(brief.origin, "succeeded"), "stage 1 needs the predicate"
        assert brief.args == registered.arg_names
        assert brief.one_line == registered.one_line

    # `hunt_one(serial)` is the one that would break silently: its argument comes from
    # `arg_names`, and a brief built from the flags alone would declare a nullary skill
    # whose source takes one argument — a shape rejection, blamed on the model.
    assert author_skill._brief(ns("hunt_one")).args == ("serial",)


def test_a_one_off_task_still_works_and_the_flags_still_win():
    """A name that is not registered is the ordinary case, not an error."""
    import sys
    import types as _types
    from pathlib import Path as _Path

    sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / "scripts"))
    import author_skill

    ns = _types.SimpleNamespace(task="not_a_registered_task", one_line=None, args="a,b",
                                kind="repair", evidence=None, notes="")
    brief = author_skill._brief(ns)
    assert brief.origin is None
    assert brief.args == ("a", "b")
    assert brief.kind == "repair"

    # And an explicit flag beats the registered task's own field, so a second attempt at
    # a task can be given a different sentence without editing `tasks.py`.
    ns2 = _types.SimpleNamespace(task="gear_up", one_line="say it differently", args="",
                                 kind="compress", evidence=None, notes="")
    assert author_skill._brief(ns2).one_line == "say it differently"
    assert author_skill._brief(ns2).origin is not None


def test_a_worktree_git_still_owns_is_never_deleted(tmp_path):
    """D27: two sessions for one task, and the second deleted the first's tree.

    The path is derived from the task name alone, so a second session computes the same
    path, finds it on disk, and — before this — `rmtree`'d it. The first session's next
    iteration died with `Working directory does not exist` and its night ended there.

    The rmtree is kept for a genuinely stale tree, because an interrupted session leaves
    one and a leftover directory would then fail every future run. What it must not do
    is remove a tree git still lists.
    """
    from anima_agent.skills.author import Worktree

    first = Worktree.create("collide", root=tmp_path)
    try:
        marker = first.path / "PROOF"
        marker.write_text("the first session's work")

        second = Worktree.create("collide", root=tmp_path)
        try:
            assert second.path != first.path, "the second session took the first's path"
            assert marker.exists(), "the first session's worktree was deleted"
            assert first.path.exists()
        finally:
            second.remove()
    finally:
        first.remove()
    assert not first.path.exists()


def test_a_stale_directory_is_still_cleaned(tmp_path):
    """The other half: a directory git does NOT list is stale and is cleared."""
    from anima_agent.skills.author import Worktree

    stale = tmp_path / "anima-skill-stale-0"
    stale.mkdir(parents=True)
    (stale / "left-behind").write_text("from an interrupted session")

    tree = Worktree.create("stale", root=tmp_path)
    try:
        assert tree.path == stale.resolve(), "a stale path should be reused, not skipped"
        assert not (tree.path / "left-behind").exists()
    finally:
        tree.remove()


def test_an_authored_skills_arguments_are_declared_the_same_way_the_hand_ones_are():
    """§11 contract 1 gave `compile_skill(source, meta)` to P3-B and left the meta to
    each caller. The two callers disagreed, and one of them was silently broken.

    `tasks.hand_metas()` declares `SkillArg(name=a, type="serial")`; `TaskBrief.meta()`
    declared `SkillArg(a)`, whose default is `integer`. So a hand-written
    `hunt_one(serial)` received `'0x00003001'` and ran, and an authored `hunt_one(serial)`
    received the same string and was rejected at the schema boundary before a line of it
    executed. Stage 1 called it `stalled — the skill called no primitive at all`, 0/3,
    and the repair loop spent its whole budget rewriting a body that was never wrong.

    Two of the three registered tasks take a serial.
    """
    from anima_agent.skills import tasks as tasks_mod
    from anima_agent.skills.author import TaskBrief

    hand = tasks_mod.hand_metas()
    for task in tasks_mod.TASKS:
        authored = TaskBrief.from_task(task).meta("whatever the session wrote")
        assert [a.name for a in authored.args] == [a.name for a in hand[task.name].args]
        assert [a.type for a in authored.args] == [a.type for a in hand[task.name].args], (
            f"{task.name}: an authored skill's arguments must be declared the way the "
            f"hand-written one's are, or the two arms of B7 are not comparable")
        # And the schemas the model's code is actually measured against must match.
        assert [a.schema() for a in authored.args] == \
               [a.schema() for a in hand[task.name].args]


def test_a_serial_argument_accepts_the_string_the_world_uses():
    """The concrete failure, not the abstract one: `'0x00003001'` has to get through.

    Every serial this project passes anywhere is the hex string the report prints and
    the catalogue advertises (`attack(serial: string, ...)`). A declaration that says
    `integer` rejects every one of them.
    """
    import jsonschema

    from anima_agent.skills import tasks as tasks_mod
    from anima_agent.skills.author import TaskBrief

    brief = TaskBrief.from_task(tasks_mod.by_name("hunt_one"))
    schema = brief.meta("x").args[0].schema()
    jsonschema.validate("0x00003001", schema)

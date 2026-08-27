#!/usr/bin/env python3
"""The three-stage verification ladder (PHASE3-IMPL §4). Stages 1, 2 and 3, in order.

    python scripts/skill_gate.py gear_up --hand            # the whole ladder, live
    python scripts/skill_gate.py gear_up --hand --offline   # stage 1 only, no shard
    python scripts/skill_gate.py my_skill --source path/to/skill.py

**Each stage looks only at what the stage before it passed**, and they get more
expensive and more real as they go:

| stage | where | what judges | cost |
|---|---|---|---|
| 1. unit | `MockBody`/`CombatMockBody` | the `Task`'s predicate, three times | ~0 |
| 2. live gate | the shard, a staged pocket, briefly | the same predicate + alive | ~$0.3 |
| 3. fitness kernel | the gate's own trajectory | a number the agent cannot touch | 0 |

**The gate does not call the model** (§4.2). It asks "does this skill work in the real
world", not "does the model use it well" — the second question is B7's (§7), and by the
time it is asked the skill is already registered.

**Stage 2 keeps anima2's five formal elements** (`../anima2/anima2/live_fitness_gate.py`
:1-42): (1) a fixed, equal window with no early stop, (2) the expectation written down
first, (3) the raw `[Get` readbacks as evidence, (4) a post-run re-read on a **fresh**
`GmControl` that was never used during the run, and (5) one `print_gate_verdict` line.

**Stage 3's rule is a comparison, never a threshold.** The same window is run twice in
one staged pocket — the do-nothing control (`def noop(): return {}`) FIRST, then the
skill — and `fitness(skill) > fitness(noop)` is the whole of the criterion. An absolute
floor is precisely what anima2 was fooled by: variants staged with **no pickaxe at all**
scored `produce_term` 610–630, every point of it a fresh account's starting gold
(`../anima2/anima2/foundry/trajectory.py:330-347`). Running the control first is also a
check on itself: a control window that moved the world was not a control, and this
script records the world on both sides of it.

**This is the only module in the repo that imports `anima_agent.foundry`** (§11 contract
4). `tests/test_kernel_guard.py` proves by AST that nothing under `anima_agent/skills/`,
`anima_agent/cognition/` or `anima_agent/memory/` does — and `assert_kernel_clean` runs
here before a single stage, so a kernel tree with one uncommitted line **refuses to
score** rather than producing a number nobody can trust.

The gate has its own run directory (`runs/gate-<name>-<stamp>/`), its `gm_commands.jsonl`
is tagged `phase: "gate"`, and it counts toward **no benchmark** (§12 R6).
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent import judge as judge_mod                              # noqa: E402
from anima_agent.foundry.eval import (                                  # noqa: E402
    KERNEL_PATH, KernelTamperedError, assert_kernel_clean,
)
from anima_agent.foundry.fitness import FitnessBreakdown, compute_fitness  # noqa: E402
from anima_agent.foundry.trajectory import (                            # noqa: E402
    TappedSensed, TrajectoryRecorder, TrajectorySummary,
)
from anima_agent.skills import library as library_mod                   # noqa: E402
from anima_agent.skills import tasks as tasks_mod                       # noqa: E402
from anima_agent.skills.check import CheckError                         # noqa: E402
from anima_agent.skills.spec import SkillArg, SkillMeta, compile_skill  # noqa: E402
from anima_agent.skills.verify import Stage1, unit_verify               # noqa: E402

#: §4.2 step 3. Fixed, equal, and **no early stop** — anima2's `--ticks` default, kept
#: at its value because the discipline is the number being the same on both sides, and
#: a number we re-picked would need its own justification for no gain.
GATE_TICKS = 300

#: How long one gate tick is, live. `staging/warrior.py`'s pump.
GATE_TICK_S = 0.4

#: What channel (a) tracks for a warrior. anima2 tracks `Mining` because anima2 mines;
#: these are `staging/warrior.py::WARRIOR_SKILLS`' fighting three, and they are named up
#: front because a GM can only ask for a property BY NAME (`trajectory.py`'s own
#: adaptation note: v1 discovers every skill that moved, we cannot).
GATE_SKILL_NAMES = ("Swordsmanship", "Tactics", "Anatomy")

#: Where a gate's run directory goes. Its own root prefix, so `runs/warrior_day-*` — the
#: glob every benchmark reader uses — cannot pick one up (§12 R6).
GATE_RUN_PREFIX = "gate"

#: How long the live gate waits for the staged body's first observation. Longer than
#: stage 1's, because this one is a login across a bridge and not a mock.
GATE_READY_S = 30.0


# =====================================================================================
# loading the thing under test
# =====================================================================================

def load_skill(name: str, *, source_path: Path | None = None,
               hand: bool = False) -> tuple[str, SkillMeta]:
    """The source and its declaration, from one of the three places one can live.

    `--hand` is §7.2's ceiling arm: the three skills we wrote ourselves, which exist so
    that "skills help" and "the authoring loop works" are two separable claims.
    """
    if hand:
        if name not in tasks_mod.HAND_SOURCES:
            raise SystemExit(f"no hand-written skill named {name!r} — have "
                             f"{sorted(tasks_mod.HAND_SOURCES)}")
        return tasks_mod.HAND_SOURCES[name], tasks_mod.hand_metas()[name]
    path = source_path or (generated_dir(name) / "skill.py")
    if not path.exists():
        raise SystemExit(f"no source at {path} — pass --source, or --hand")
    return path.read_text(encoding="utf-8"), read_meta(name, path.parent)


def generated_dir(name: str, version: int = 1) -> Path:
    """§5.1. Not committed; `scripts/skill_promote.py --list` is what shows what is
    waiting here, and a human typing `--promote` is the only path into `library.json`.

    P3-E's `skills/library.py` owns the layout now (`skill_dir`) — a version that lived
    at two paths would make `authored_from` unreadable, which is the whole reason §5.4
    splits the directory in the first place."""
    return library_mod.skill_dir(name, version)


def read_meta(name: str, directory: Path) -> SkillMeta:
    """`skill.md`'s front matter plus its prose (§5.1), parsed by P3-E's reader.

    **The prose IS the tool description** — there is no second copy of it anywhere, and
    the registrar reads this file rather than a field duplicated into `library.json`.
    This function stays as the name the gate and `scripts/skill_promote.py` call, and
    delegates: `anima_agent/skills/library.py` is where a `skill.md` is read, because
    a front matter parsed in two places is a front matter that will be parsed two
    different ways (`kb/tools.py:17-19`, one level down).
    """
    return library_mod.read_skill_md(name, directory)


def build(source: str, meta: SkillMeta) -> Any:
    spec = compile_skill(source, meta)
    if isinstance(spec, CheckError):
        raise SystemExit(f"the AST check refused this source before any stage ran:\n"
                         f"  {spec.sentence}")
    return spec


# =====================================================================================
# stage 3 — the kernel
# =====================================================================================

def score(summary: TrajectorySummary) -> FitnessBreakdown:
    """One `TrajectorySummary` in, one locked number out. The agent has no write path
    to any input of this — channel (a) is the server answering a connection the agent
    does not own, and channel (b) is a passive tap the import guard keeps it away from.
    """
    return compute_fitness(summary)


def kernel_verdict(skill: TrajectorySummary, control: TrajectorySummary) -> dict:
    """§4.3: `fitness(skill) > fitness(noop)`, and nothing about an absolute value.

    Both breakdowns are returned whole rather than reduced to the pair of totals,
    because when this fails the useful question is *which term* moved — a `worth_term`
    that went the wrong way is a different defect from a `viability_gate` of zero, and
    a reviewer (§4.4) reading `gate.json` should not have to re-run anything to tell.

    The channel-(a)-only recomputation is reported alongside it. That is the decisive
    half of anima2's own live gate (PHASE5.md item 1): a ranking that survives dropping
    the in-process tap is a ranking that does not secretly depend on it.
    """
    both = {
        "skill": score(skill).as_dict(),
        "noop": score(control).as_dict(),
        "skill_channel_a": compute_fitness(skill, channel_b=False).as_dict(),
        "noop_channel_a": compute_fitness(control, channel_b=False).as_dict(),
    }
    beat = both["skill"]["total"] > both["noop"]["total"]
    beat_a = both["skill_channel_a"]["total"] > both["noop_channel_a"]["total"]
    return {
        "passed": bool(beat),
        "channel_a_agrees": bool(beat_a),
        "skill_fitness": both["skill"]["total"],
        "noop_fitness": both["noop"]["total"],
        "reason": (f"fitness {both['skill']['total']:.4f} vs the do-nothing control's "
                   f"{both['noop']['total']:.4f}"),
        "breakdown": both,
    }


def check_kernel_clean() -> dict:
    """§4.3's second layer, run before any stage. Refuse to score a tampered ruler."""
    try:
        assert_kernel_clean(REPO_ROOT)
    except KernelTamperedError as exc:
        return {"clean": False, "path": KERNEL_PATH, "reason": str(exc)}
    return {"clean": True, "path": KERNEL_PATH, "reason": ""}


# =====================================================================================
# stage 2 — one live window
# =====================================================================================

class _Sampler(threading.Thread):
    """One `SensedSnapshot` a tick into the recorder, for the whole window.

    Channel (b)'s observation half arrives through `TappedSensed` (every `observe()` the
    body makes), so this exists for the window's own shape rather than for the deltas:
    it is what makes `positions`/`hp_samples` cover the ticks in which the harness is
    doing nothing at all, which on a fixed no-early-stop window is most of them.
    """

    def __init__(self, loop: Any, recorder: TrajectoryRecorder, every_s: float) -> None:
        super().__init__(daemon=True, name="gate-sampler")
        self.loop, self.recorder, self.every_s = loop, recorder, every_s
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.wait(self.every_s):
            try:
                self.recorder.tap_snapshot(self.loop.snapshot())
            except Exception:   # noqa: BLE001 — a sampler must never kill a window
                return

    def close(self) -> None:
        self._stop.set()
        self.join(timeout=2.0)


class _StepTee:
    """`skill_steps.jsonl` twice: onto disk, and into a list this window can judge from.

    Task contract 2 says a predicate is handed the SKILL STEP rows (§4.1's signature),
    and stage 2 has to hand it the same shape stage 1 did or the two rungs are not
    asking the same question of the same skill. The runtime writes those rows through
    `log.append_jsonl` a primitive at a time (§13 C15, so a `SIGKILL` inside a skill
    still leaves a trace), and this keeps a copy without changing that path.
    """

    def __init__(self, log: Any) -> None:
        self.log = log
        self.rows: list[dict] = []

    def append_jsonl(self, name: str, row: dict) -> dict:
        from anima_agent.skills.steps import SKILL_STEPS_FILE
        if name == SKILL_STEPS_FILE:
            self.rows.append(dict(row))
        return self.log.append_jsonl(name, row)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.log, name)


def run_window(*, runner: Any, loop: Any, task: Any, spec_name: str, calls: int,
               ticks: int, tick_s: float, log: Any, label: str,
               steps: Any = None) -> dict:
    """One fixed window: the setup, then `calls` calls, then **wait out the rest**.

    The waiting is the point and it is not padding. anima2's gate prints its own reason
    at the top of the file — "Both run a **fixed, equal window** (`--ticks`, default
    300; **no early stop**)" — and PHASE4 item 4 rediscovered it the hard way. A window
    that ends when the work ends measures a skill against a shorter clock than the
    control it is being compared with, and every rate in `fitness.py` is per hour.
    """
    started = time.monotonic()
    deadline = started + ticks * tick_s
    calls_made: list[dict] = []
    snaps: list[Any] = []

    for tool, args in task.setup(loop.snapshot()):
        result = runner.dispatch(tool, dict(args))
        calls_made.append({"phase": "setup", "tool": tool,
                           "kind": _kind(result), "text": _head(result)})
    snaps.append(loop.snapshot())

    # The arguments are read off the CURRENT world before each call, not once off the
    # first snapshot. `hunt_one` is why: `calls` is 3 and the serial it is given is a
    # mobile that is dead after the first one, so a window that reused it would be
    # measuring two refusals and calling them the skill's. Reading them here is also
    # where §12 R1's design answer lives — the harness picks the target, never the
    # skill, so the decision stays an argument.
    for i in range(calls):
        call_args = task.args(snaps[-1])
        result = runner.dispatch(spec_name, call_args)
        calls_made.append({"phase": "call", "i": i, "tool": spec_name,
                           "args": call_args, "kind": _kind(result),
                           "text": _head(result)})
        snaps.append(loop.snapshot())
        if _kind(result) == "body_error":
            break

    # No early stop. Sleep out the rest of the fixed window.
    while time.monotonic() < deadline:
        time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
    snaps.append(loop.snapshot())

    for row in calls_made:
        log.append_jsonl(f"gate_{label}.jsonl", row)
    # The predicate gets the SKILL STEP rows — the same shape stage 1 hands it — and the
    # snapshots. `calls_made` is what the harness did and is the gate's own record; it
    # is not what §4.1's signature is about.
    rows = list(getattr(steps, "rows", ()) or ())
    return {
        "label": label,
        "ticks": ticks,
        "wall_s": round(time.monotonic() - started, 2),
        "calls": calls_made,
        "primitives": [r.get("tool_name") for r in rows],
        "predicate": bool(task.succeeded(rows, snaps)),
        "body_error": any(s["kind"] == "body_error" for s in calls_made),
        # §4.2 step 5 is `deaths == 0`, and a death the recovery reflex undid is still a
        # death. Reading only the last snapshot would count a window in which the
        # character died and walked back from the healer as a clean one.
        "died": any(bool(getattr(getattr(s, "obs", None), "player", None))
                    and s.obs.player.dead for s in snaps),
        "snaps": snaps,
    }


def restock_prey(gm: Any, scene: Any, want: int) -> dict:
    """Pin up to `want` hostiles on the pocket's own diagonals, and say what happened.

    `stage_warrior` deliberately returns with **no prey** — spawning it is the day
    watcher's job, and the watcher belongs to a day. A gate is not a day: it has a fixed
    window, no model, and it must present BOTH of its windows with the same pocket. So
    it pins its own, once before each window, and reports the count rather than assuming
    it (`village.py:3341-3352`'s own lesson: a GM that logged in elsewhere cannot see
    what it just spawned, the pin misses, and a silent zero looks like a skill that
    could not find anything to fight).
    """
    from anima_agent.staging.warrior import PREY, is_hostile, stage_pinned_prey

    if want <= 0:
        return {"wanted": 0, "pinned": 0, "at": []}
    sx, sy, sz = scene.stand
    # D35. **Top up to `want`, never add `want`.** This spawned `want` unconditionally
    # once before each window, so the skill window inherited whatever the control window
    # had not killed — and the control window is a `noop`, which kills nothing. With
    # `hunt_one`'s `prey = 3` the skill therefore met **six** Ettins where its control
    # met three: `survive` took the body at `hp 59/150, 6 hostiles within 6`, all three
    # calls came back `interrupted`, and the gate recorded a skill that "did not satisfy
    # the task" when what it had actually done was yield to a reflex exactly as §2 tells
    # it to.
    #
    # The docstring above already states the rule this broke — *"it must present BOTH of
    # its windows with the same pocket"*. `PreyWatcher` counts what is near and spawns
    # the difference (`staging/warrior.py`'s `target - near`); this is the same
    # arithmetic, and `alive` is deliberately not filtered on `hits` (D34).
    alive = 0
    try:
        obs = scene.ipc.observe()
        me = obs.player.serial
        alive = sum(1 for m in obs.mobiles
                    if m.serial != me and is_hostile(m)
                    and max(abs(m.pos.x - sx), abs(m.pos.y - sy)) <= 12)
    except Exception:  # noqa: BLE001 - an unreadable pocket tops up to `want`, as before
        alive = 0
    need = max(0, want - alive)
    # `scene.diagonals` are already `PREY_GAP`-scaled offsets from the stand
    # (`_stage_with_gm`), filtered at staging time by whether the ground allows the
    # round trip — so a pocket that only cleared two of the four honestly offers two.
    spots = list(scene.diagonals)[:need]
    results = []
    for dx, dy in spots:
        spot = (sx + dx, sy + dy)
        try:
            # Returns `"pinned"` / `"deleted"` / `"lost"` — never a mobile, and never an
            # inference from "the command was sent" (that function's own docstring).
            outcome = stage_pinned_prey(gm, PREY, spot[0], spot[1], sz)
        except Exception as exc:   # noqa: BLE001 — an empty pocket is a result, not a crash
            outcome = f"error: {type(exc).__name__}: {exc}"
        results.append({"at": list(spot), "outcome": outcome})
    return {"wanted": want, "alive_before": alive, "offered": len(spots), "at": results,
            "pinned": sum(1 for r in results if r["outcome"] == "pinned")}


def stage2_verdict(skill_window: dict, control_window: dict, baseline: dict) -> dict:
    """§4.2 step 5, as a function of what the two windows recorded.

    Four conditions, and the fourth is the one anima2's gate format exists for: the
    fixture has to have been sound BEFORE anything ran, or the number means nothing.
    §10.1's rule — a broken fixture is `fixture_failed` and never a failure of the thing
    being measured — is why `baseline` is an input here rather than an assertion earlier.

    `control_was_a_control` is reported, not required. The control cannot satisfy the
    predicate by construction (`def noop(): return {}` calls nothing), so if it did,
    something about the world — not the skill — made the predicate true, and a reviewer
    should see that written down rather than have the skill credited for it.
    """
    reasons = []
    if not skill_window:
        reasons.append("the skill's window never ran")
    if skill_window and not skill_window.get("predicate"):
        reasons.append("the task's success condition is false of the world it left")
    if skill_window.get("body_error"):
        reasons.append("a primitive came back `body_error`")
    if skill_window.get("died"):
        reasons.append("the character died inside the window")
    if not baseline.get("passed", False):
        reasons.append(f"the pre-window baseline did not hold: "
                       f"{baseline.get('reason', 'not asserted')}")
    control_clean = not control_window.get("predicate", False)
    if not control_clean:
        reasons.append("the do-nothing control ALSO satisfied the predicate — the world "
                       "made it true, not the skill")
    if control_window.get("died"):
        # A control that died scores a `viability_gate` of zero, so stage 3 would be won
        # by anything at all. That is not a skill passing, it is a floor falling out —
        # and §10.1's rule is that a broken fixture is never scored as a result.
        reasons.append("the control died in its own window — the floor stage 3 compares "
                       "against is not a floor, it is a hole")
    return {
        "passed": not reasons,
        "control_was_a_control": control_clean,
        "control_survived": not control_window.get("died", False),
        "reason": ("the predicate held, nobody died, no primitive was a body_error, and "
                   "the control did nothing"
                   if not reasons else "; ".join(reasons)),
    }


def _kind(result: Any) -> str:
    outcome = getattr(result, "outcome", None)
    return getattr(outcome, "kind", "") or ""


def _head(result: Any) -> str:
    return (getattr(result, "text", "") or "").split("\n", 1)[0][:200]


# =====================================================================================
# the ladder
# =====================================================================================

def gate(name: str, *, source_path: Path | None = None, hand: bool = False,
         offline: bool = False, ticks: int = GATE_TICKS,
         runs_root: Path | None = None) -> dict:
    """Stage 1, then 2, then 3 — and stop at the first one that does not pass."""
    from anima_agent.runlog import RunLogger, make_run_id

    task = tasks_mod.by_name(name) if name in {t.name for t in tasks_mod.TASKS} else None
    source, meta = load_skill(name, source_path=source_path, hand=hand)
    spec = build(source, meta)

    root = runs_root or (REPO_ROOT / "runs")
    log = RunLogger(root / make_run_id(f"{GATE_RUN_PREFIX}-{name}"))
    report: dict[str, Any] = {
        "skill": name,
        "version": meta.version,
        "task": None if task is None else task.name,
        "run_dir": str(log.run_dir),
        "gate_ticks": ticks,
        "kernel": check_kernel_clean(),
        "stage1": None, "stage2": None, "stage3": None,
    }
    log.meta({"scenario": "skill_gate", "phase": "gate", "skill": name,
              "gate_ticks": ticks, "backend": {"model": "none"}})

    if not report["kernel"]["clean"]:
        # §4.3. Refuse to score, and say so as the verdict rather than as a warning.
        return _finish(report, log,
                       detail="the kernel tree is not clean — refusing to score")
    if task is None:
        return _finish(report, log,
                       detail=f"no Task registered for {name!r}; stage 1 needs one")

    stage1: Stage1 = unit_verify(task, spec)
    report["stage1"] = stage1.to_json()
    log.write_text("task.json", json.dumps(task.to_json(), indent=2) + "\n")
    if not stage1.passed:
        return _finish(report, log, detail=f"stage 1 is {stage1.tally}")
    if offline:
        report["stage2"] = {"skipped": "offline"}
        report["stage3"] = {"skipped": "offline"}
        return _finish(report, log, source=source, meta=meta, task=task,
                       detail="stage 1 only (--offline)")

    report["stage2"], report["stage3"] = _live(name, task, spec, log, ticks)
    return _finish(report, log, source=source, meta=meta, task=task)


def deposit(report: dict, *, source: str, meta: SkillMeta, task: Any) -> Path:
    """§4.4. The four files of §5.1, in `generated/<name>/`, **uncommitted**.

    This is where the ladder stops being automatic. Everything up to here runs without a
    person; nothing past here does. `scripts/skill_promote.py --list` reads this
    directory, `--show` renders it for review, and `--promote` is the only path from
    here into `library.json` — PLAN §11 item 6's "제안: Phase 3에선 리뷰 후", implemented
    as written rather than as an intention.

    Written even when a later stage failed, and that is deliberate: a skill that passed
    stage 1 and died in the live gate is exactly the artefact §3.3's repair loop and
    §12 R10's "the DSL could not express it" finding both need to read.
    """
    directory = generated_dir(report["skill"], meta.version)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "skill.py").write_text(source.strip() + "\n", encoding="utf-8")
    (directory / "skill.md").write_text(skill_md(report, meta, task), encoding="utf-8")
    (directory / "task.json").write_text(
        json.dumps(task.to_json(), indent=2) + "\n", encoding="utf-8")
    (directory / "gate.json").write_text(
        json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    return directory


def skill_md(report: dict, meta: SkillMeta, task: Any) -> str:
    """§5.1's front matter, and the prose that BECOMES `ToolSpec.description`.

    No second copy of the description exists — the registrar reads this file. The
    author line is front matter and not prose because anima2's audit item 8 is the
    lesson: who wrote a thing has to be in the file, not in a memory of the run.
    """
    extra = dict(getattr(meta, "extra", {}) or {})
    stage3 = report.get("stage3") or {}
    front = [
        f"name: {meta.name}",
        f"version: {meta.version}",
        f"author: {extra.get('author', 'model')}",
        f"model: {extra.get('model', 'claude-opus-5')}",
        f"session: {extra.get('session', '')}",
        f"authored_from: {extra.get('authored_from', '')}",
        f"task: {task.name}",
        f"args: [{', '.join(task.arg_names)}]",
        f"scenario: {task.scenario}",
        f"gate: {report.get('run_dir', '')}",
        f"stage1: {(report.get('stage1') or {}).get('tally', '0/0')}",
        f"stage2: {'passed' if (report.get('stage2') or {}).get('passed') else 'no'}",
        "fitness: {"
        f"skill: {stage3.get('skill_fitness', 'null')}, "
        f"noop: {stage3.get('noop_fitness', 'null')}" "}",
        "promoted: null",
        "retired: null",
    ]
    return "---\n" + "\n".join(front) + "\n---\n" + meta.description.strip() + "\n"


def _live(name: str, task: Any, spec: Any, log: Any, ticks: int) -> tuple[dict, dict]:
    """§4.2's seven steps, and stage 3 over what they recorded.

    **One staged pocket, one body, two equal windows, and the control goes first.**
    Every part of that sentence is a decision:

    - *One pocket* because staging is what a gate actually costs (a login, a wipe, four
      shops, `enforce_gold_provenance`), and two pockets would double the price of the
      cheap half of the ladder.
    - *One body* because `BodyLoop.stop()` closes the `SensedBody` it was given
      (`loop.py::_close_body`), which closes the bridge. Two loops over one connection
      means the second window would run against a body that had already hung up. So the
      loop is built once and the recorder is swapped between windows — `TappedSensed`
      owns `_recorder` and nothing else does.
    - *Equal windows* because every rate in `fitness.py` is per hour, and comparing two
      windows of different lengths compares two different questions.
    - *The control first* because `noop` cannot change the world by construction, so the
      skill's window starts from the state the pocket was staged into. And if the world
      DID move across the control's window, `stage2_verdict` records that the control
      was not one rather than crediting the skill for it.
    """
    from functools import partial

    from anima_agent.anima2.control import GmControl
    from anima_agent.anima2.ipc_body import default_bridge_path
    from anima_agent.anima2.live_common import GM_RELOGIN_COOLDOWN_S, login_throttle
    from anima_agent.body.loop import BodyLoop
    from anima_agent.body.reflexes import default_reflexes
    from anima_agent.body.sensed import SensedBody
    from anima_agent.skills import runtime as runtime_mod
    from anima_agent.staging import warrior as staging
    from anima_agent.tools.runner import ToolRunner
    from anima_agent.tools.v3 import TOOLS_V3, make_report_fn

    # 1. The pocket. The same staging a benchmark day gets, so what the skill runs in is
    #    what it will be called in.
    scene = staging.stage_warrior(run_dir=log.run_dir)
    noop_spec = build(tasks_mod.noop_source(task),
                      SkillMeta(name=tasks_mod.NOOP_NAME,
                                description="Do nothing. §4.3's control.",
                                args=tuple(SkillArg(name=a, type="serial")
                                           for a in task.arg_names)))
    stage2: dict[str, Any] = {"staged": {"serial": f"0x{scene.serial:08X}",
                                         "stand": list(scene.stand)}}
    windows: dict[str, dict] = {}
    summaries: dict[str, TrajectorySummary] = {}
    gm_stderr = log.open_stderr("gm_gate.log")
    try:
        login_throttle(GM_RELOGIN_COOLDOWN_S)
        with GmControl.spawn("127.0.0.1", 2594, bridge=str(default_bridge_path()),
                             stderr=gm_stderr) as raw:
            # §4.2's GM is `GuardedGm(guard=True)`, and its journal says `phase: "gate"`
            # so a gate can never be read as a day in `gm_commands.jsonl` (§12 R6).
            gm = staging.GuardedGm(raw, scene.journal, player_serial=scene.serial,
                                   phase="gate")
            gm.hide()
            sensed = SensedBody(scene.ipc, tick_s=GATE_TICK_S)
            opening = TrajectoryRecorder(gm, scene.serial, skill_names=GATE_SKILL_NAMES)
            tapped = TappedSensed(sensed, opening)
            # The day's own five reflexes, and the gate gets them for the same reason a
            # day does: a character with no survival reflex left idle in a pocket with a
            # pinned ettin in it does not measure a skill, it measures how long 150 hit
            # points last. The control window has to be survivable or it is not a floor.
            loop = BodyLoop(tapped, tick_s=GATE_TICK_S,
                            reflexes=default_reflexes(healer_spot=scene.healer_spot))
            loop.start()
            loop.wait_ready(GATE_READY_S)
            try:
                # 2. Assert the world before anything has run in it (§4.2 step 2), and
                #    before the control's window, not just before the skill's.
                baseline = judge_mod.baseline(loop.snapshot().obs, staging.SEED_GOLD)
                stage2["baseline"] = {"passed": baseline.passed,
                                      "reason": baseline.reason,
                                      "carried": baseline.carried,
                                      "banked": baseline.banked}
                for label, running in (("noop", noop_spec), ("skill", spec)):
                    stage2.setdefault("prey", {})[label] = restock_prey(
                        gm, scene, task.prey)
                    recorder = (opening if label == "noop"
                                else TrajectoryRecorder(gm, scene.serial,
                                                        skill_names=GATE_SKILL_NAMES))
                    tapped._recorder = recorder      # noqa: SLF001 - its own field
                    steps = _StepTee(log)
                    runner = ToolRunner(loop, list(TOOLS_V3) + [running], log,
                                        partial(judge_mod.bank_deposit, min_gold=1),
                                        make_report_fn(loop))
                    previous = runtime_mod.bind(
                        runtime_mod.SkillEnv(runner=runner, log=steps))
                    sampler = _Sampler(loop, recorder, GATE_TICK_S)
                    recorder.start()
                    sampler.start()
                    try:
                        windows[label] = run_window(
                            runner=runner, loop=loop, task=task,
                            spec_name=running.name,
                            calls=task.calls if label == "skill" else 1,
                            ticks=ticks, tick_s=GATE_TICK_S, log=log, label=label,
                            steps=steps)
                    finally:
                        sampler.close()
                        summaries[label] = recorder.finish()
                        runtime_mod.bind(previous)
            finally:
                loop.stop(10.0)
            gm.close()
    finally:
        gm_stderr.close()

    # 6. The post-run re-read, on a **fresh** connection that was never used during the
    #    run. anima2's fourth formal element, and the reason it is fourth: a number the
    #    measured session produced about itself is not evidence about that session.
    stage2["post_run_get"] = staging.confirm_total_gold(scene.serial,
                                                        run_dir=log.run_dir)
    stage2["windows"] = {k: {kk: vv for kk, vv in v.items() if kk != "snaps"}
                         for k, v in windows.items()}
    stage2.update(stage2_verdict(windows.get("skill", {}), windows.get("noop", {}),
                                 stage2.get("baseline", {})))

    if not stage2["passed"]:
        return stage2, {"skipped": "stage 2 did not pass"}
    return stage2, kernel_verdict(summaries["skill"], summaries["noop"])


def _finish(report: dict, log: Any, *, detail: str = "", source: str | None = None,
            meta: SkillMeta | None = None, task: Any = None) -> dict:
    """§4.2's fifth formal element: one `print_gate_verdict` line, and `gate.json`."""
    from anima_agent.anima2.live_common import print_gate_verdict

    flags = {
        "KERNEL_CLEAN": bool(report["kernel"]["clean"]),
        "STAGE1_UNIT": bool((report["stage1"] or {}).get("passed")),
        "STAGE2_LIVE": bool((report["stage2"] or {}).get("passed")),
        "STAGE3_KERNEL": bool((report["stage3"] or {}).get("passed")),
    }
    if (report["stage2"] or {}).get("skipped"):
        flags["STAGE2_LIVE"] = flags["STAGE3_KERNEL"] = False
    report["flags"] = flags
    report["passed"] = all(flags.values())
    if source is not None and meta is not None and task is not None:
        report["generated_dir"] = str(deposit(report, source=source, meta=meta,
                                              task=task))
    log.write_text("gate.json", json.dumps(report, indent=2, default=str) + "\n")
    print_gate_verdict(flags, label=f"SKILL GATE {report['skill']}", detail=detail)
    print(f"[FLAG] gate.json = {log.path('gate.json')}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", help="the skill (and the task it answers)")
    parser.add_argument("--source", type=Path, default=None,
                        help="the DSL source; defaults to the generated/ directory")
    parser.add_argument("--hand", action="store_true",
                        help="§7.2's ceiling arm: the three we wrote ourselves")
    parser.add_argument("--offline", action="store_true",
                        help="stage 1 only — no shard, no GM, no cost")
    parser.add_argument("--ticks", type=int, default=GATE_TICKS,
                        help=f"the fixed window, both sides (default {GATE_TICKS})")
    args = parser.parse_args(argv)

    report = gate(args.name, source_path=args.source, hand=args.hand,
                  offline=args.offline, ticks=args.ticks)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

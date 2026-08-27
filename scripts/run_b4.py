#!/usr/bin/env python3
"""B4: kill the day mid-goal, restart it, and judge what came back (§8.1-§8.4).

    python scripts/run_b4.py --scenario mock_day --day-ticks 200 --kill-min-tick 60
    python scripts/run_b4.py --scenario warrior_day --arm files --tag b4-1
    python scripts/run_b4.py --scenario warrior_day --arm resume --tag b4-r1

Three processes and one run directory. This script owns none of the day: it starts
`scripts/run_day.py` as a child, watches `resume.json` from a thread, sends `SIGKILL`
the first tick §8.1's predicate is true, then starts a second child with `--resume` on
the same directory. Everything it then reports comes out of files both children wrote.

**Why a separate process and not a thread.** §8.1 asks for a crash, and a crash is a
process that stops between two instructions with its sockets open. A thread that raised
would unwind, close the bridge politely and leave a `finally` behind it — which is
exactly the "cleaned-up exit" §8.1 rules out. `SIGKILL` to a child is the only version
of this that is the thing itself rather than a rehearsal of it.

**Why the bridge is not killed.** §8.1, in as many words: an orphan bridge holding the
character's socket is what a real crash leaves behind, and whether `restage_warrior`'s
pid cleanup handles it is the thing under test. Killing it here would test the cleanup
by not needing it.

**What this script does NOT decide.** The kill moment is `controller/b4.py::kill_when`,
the verdict is `controller/b4.py::judge`, and both were committed before any day ran
(`tests/test_b4_kill_predicate.py`). This file reads numbers and sends a signal. The one
thing it computes is the geometry §8.3 leaves to the caller on purpose — which serial a
`walk_to` was aimed at and whether it ended nearer — and it computes it from
`obs_before`, which is a column `tool_calls.jsonl` has carried since the PoC.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.anima2.constants import CORPSE_GRAPHIC  # noqa: E402
from anima_agent.controller import b4 as b4_mod  # noqa: E402
from anima_agent.controller import resume as resume_mod  # noqa: E402

#: How often the kill thread reads `resume.json`. The day snapshots every 25 ticks
#: (§3.3), which is ten seconds of shard time — polling faster than the file changes
#: buys nothing, and polling slower would let the predicate become true and stop being
#: true again between two reads.
POLL_S = 0.5

#: How long to wait for a `SIGKILL`ed child to actually be gone before saying so.
REAP_S = 10.0

#: §8.1's notoriety split, for `B4Scene.hostile`. 1 is innocent (the four shops read 1
#: on this shard, `staging/warrior.py:907`) and the Ettin reads 4.
HOSTILE_NOTORIETY = frozenset({3, 4, 5, 6})


# --- finding the run directory the child made -----------------------------------------

def wait_for_run_dir(runs_root: Path, scenario: str, before: set[str],
                     child: subprocess.Popen, timeout_s: float = 180.0) -> Path:
    """The one `<scenario>-*` directory that did not exist when the child started.

    Read rather than passed in, because `run_day.py` owns its own run id and a second
    way of choosing one would be a second thing that could disagree with `meta.json`.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        fresh = sorted(p for p in runs_root.glob(f"{scenario}-*")
                       if p.is_dir() and p.name not in before)
        if len(fresh) == 1:
            return fresh[0]
        if len(fresh) > 1:
            raise SystemExit(f"two new run directories at once: {fresh} — "
                             "another day is running; B4 needs the shard to itself")
        if child.poll() is not None:
            raise SystemExit(f"the day exited ({child.returncode}) before it made a "
                             "run directory")
        time.sleep(0.2)
    raise SystemExit(f"no run directory under {runs_root} after {timeout_s}s")


# --- the kill thread (§8.1) -----------------------------------------------------------

class Killer(threading.Thread):
    """Polls `resume.json`, and sends one `SIGKILL` the first tick §8.1 is true.

    The state it builds is `controller/b4.py::KillState` and nothing else: five numbers
    somebody else wrote down. It never observes the body — a second observer on the same
    bridge steals the journal deltas the day is reading (C11) — and it never opens the
    shard, the GM or the memory.
    """

    def __init__(self, run_dir: Path, pid: int, *, min_tick: int, min_kills: int,
                 quiet: bool = False) -> None:
        super().__init__(daemon=True, name="b4-killer")
        self.run_dir = run_dir
        self.pid = pid
        self.min_tick = min_tick
        self.min_kills = min_kills
        self.quiet = quiet
        self.stop_flag = threading.Event()
        #: What it saw at the moment it fired, and why it did not fire if it did not.
        self.killed_at: dict | None = None
        self.last_state: b4_mod.KillState | None = None
        self.last_reason: str | None = "never_read"
        self.reads = 0

    def read(self) -> b4_mod.KillState | None:
        try:
            state = resume_mod.read_resume(self.run_dir)
        except Exception:  # noqa: BLE001 - a half-written snapshot is not an error
            return None
        return b4_mod.KillState(
            tick=int(state.ticks_done),
            banked=int(state.banked),
            kills=int(state.kills),
            goals_current=state.goal_current,
            reflex_holder=state.reflex_holding,
            goal_kind=state.goal_kind,
            goal_kind_legacy=state.goal_kind_legacy,
        )

    def run(self) -> None:
        while not self.stop_flag.wait(POLL_S):
            state = self.read()
            if state is None:
                continue
            self.reads += 1
            self.last_state = state
            # §8.1's constants are the module's, and the two the mock lowers are passed
            # in — so a mock rehearsal at tick 60 uses the same expression with two
            # different numbers rather than a second predicate.
            fires = (state.goals_current is not None and state.banked == 0
                     and state.kills >= self.min_kills
                     and state.reflex_holder is None and state.tick >= self.min_tick)
            self.last_reason = None if fires else b4_mod.not_reached(state)
            if not fires:
                continue
            self.killed_at = {
                "tick": state.tick, "banked": state.banked, "kills": state.kills,
                "goal_current": state.goals_current,
                "goal_kind": state.goal_kind,
                "goal_kind_legacy": state.goal_kind_legacy,
                "reflex_holder": state.reflex_holder,
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "reads": self.reads,
            }
            if not self.quiet:
                print(f"\n*** SIGKILL at tick {state.tick}: kills={state.kills} "
                      f"banked={state.banked} goal={state.goals_current!r}\n", flush=True)
            try:
                os.kill(self.pid, signal.SIGKILL)
            except OSError as exc:  # pragma: no cover - it exited on its own
                self.killed_at["kill_error"] = str(exc)
            return


# --- the two children -----------------------------------------------------------------

def day_flags(args) -> list[str]:
    """The flags BOTH children get. Identical by construction, which is the point.

    A restart that ran with a different tool set, a different memory arm or a different
    model would not be a restart of this day; it would be a second day in the same
    directory. `--resume` and `--arm` are the only difference, and they are added by
    the caller below.
    """
    flags = [
        "--scenario", args.scenario,
        "--model", args.model, "--effort", args.effort,
        "--tools", args.tools, "--memory", args.memory,
        "--memory-root", args.memory_root,
        "--max-cost-usd", str(args.max_cost_usd),
        "--runs-root", args.runs_root,
        "--idle-wake-ticks", str(args.idle_wake_ticks),
        "--snapshot-ticks", str(args.snapshot_ticks),
    ]
    if args.day_ticks is not None:
        flags += ["--day-ticks", str(args.day_ticks)]
    if args.tick_s is not None:
        flags += ["--tick-s", str(args.tick_s)]
    if args.wall_s is not None:
        flags += ["--wall-s", str(args.wall_s)]
    if args.persona:
        flags += ["--persona", args.persona]
    if args.no_reflect:
        flags += ["--no-reflect"]
    if args.cli_path:
        flags += ["--cli-path", args.cli_path]
    if args.tag:
        flags += ["--tag", args.tag]
    return flags


def spawn(flags: list[str]) -> subprocess.Popen:
    """One `run_day.py`, its output going straight to ours.

    No pipe. POC-IMPL D23 is about the bridge, but the argument is the same one: an
    unread pipe on a child that prints a line per tool call fills and blocks, and a day
    that stopped because nobody read its stdout would look exactly like a day that hung.
    """
    cmd = [sys.executable, str(REPO_ROOT / "scripts" / "run_day.py"), *flags]
    print("$ " + " ".join(cmd), flush=True)
    return subprocess.Popen(cmd, cwd=str(REPO_ROOT))


def reap(child: subprocess.Popen, timeout_s: float = REAP_S) -> dict:
    """Wait for a killed child and say how it went. `-9` is the expected code."""
    t0 = time.time()
    try:
        code = child.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return {"exited": False, "returncode": None,
                "waited_s": round(time.time() - t0, 2)}
    return {"exited": True, "returncode": code, "signalled": code == -signal.SIGKILL,
            "waited_s": round(time.time() - t0, 2)}


# --- §8.3's geometry, which `controller/b4.py` leaves to the caller --------------------

def _mobiles(row: dict) -> dict[int, dict]:
    obs = row.get("obs_before") or {}
    return {int(m["serial"]): m for m in (obs.get("mobiles") or []) if "serial" in m}


def _items(row: dict) -> dict[int, dict]:
    obs = row.get("obs_before") or {}
    return {int(i["serial"]): i for i in (obs.get("items") or []) if "serial" in i}


def build_scene(rows: list[dict], meta: dict, before_idx: int | None = None
                ) -> b4_mod.B4Scene:
    """§8.3's `B4Scene`, read off the rows the restarted process wrote.

    Four of the six sets come from what an observation says a thing IS — the staged
    shops by serial, hostiles by notoriety, corpses by graphic — and three come from what
    the day already DID (`worn`, `emptied`, `no_offer`).

    **D19: those three are built from rows BEFORE the kill only**, which is what §8.3
    says in as many words ("a (vendor, graphic) pair that had ALREADY received
    `no_offer` before the kill"). Built over the whole day instead, the first live run
    marked its own `loot` a redo: the restart killed an ettin, looted the corpse it had
    just made for 191 gold, and that very row put the corpse into `emptied` — so the row
    was judged a repeat of itself. A redo is a repeat of something the day did BEFORE it
    was interrupted; there is nothing else it could mean.

    `toward`/`closer` are the one piece of arithmetic: for each `walk_to`, which labelled
    thing it named, and whether the NEXT row saw it nearer than this one did. §8.3 says
    "distance decreasing" rather than "walked", because a `walk_to` that bounced off a
    cliff is what anima2 did for sixteen days.
    """
    shops = meta.get("shops") or {}
    banker = {int(s["serial_int"]) for role, s in shops.items()
              if role == "banker" and s.get("serial_int")}
    vendor = {int(s["serial_int"]) for role, s in shops.items()
              if role != "banker" and s.get("serial_int")}
    hostile: set[int] = set()
    corpse: set[int] = set()
    bank_box: set[int] = set()
    worn: set[int] = set()
    emptied: set[int] = set()
    no_offer: set[tuple[int, int]] = set()
    toward: dict[int, str] = {}
    closer: set[int] = set()

    for pos, row in enumerate(rows):
        idx_now = row.get("tool_call_idx")
        # D19. Everything the day did before the seam, and nothing after it.
        pre_kill = before_idx is None or (isinstance(idx_now, int)
                                          and idx_now < before_idx)
        for serial, mob in _mobiles(row).items():
            if int(mob.get("notoriety") or 0) in HOSTILE_NOTORIETY:
                hostile.add(serial)
        for serial, item in _items(row).items():
            if int(item.get("graphic") or 0) == CORPSE_GRAPHIC:
                corpse.add(serial)

        name = row.get("tool_name")
        args = row.get("tool_input") or {}
        kind = row.get("outcome_kind")
        text = (row.get("result_text") or "")
        if name == "equip" and kind in ("done", "no_change") and pre_kill:
            serial = b4_mod._serial(args)  # noqa: SLF001 - its own parser
            if serial is not None:
                worn.add(serial)
        if name == "loot":
            serial = b4_mod._serial(args, "corpse") or b4_mod._serial(args)
            if serial is not None:
                corpse.add(serial)
                if kind in ("no_change", "done") and pre_kill:
                    emptied.add(serial)
        if name == "vendor_buy" and kind == "no_offer" and pre_kill:
            pair = (b4_mod._serial(args, "vendor"),  # noqa: SLF001
                    b4_mod._serial(args, "graphic"))  # noqa: SLF001
            if pair[0] is not None and pair[1] is not None:
                no_offer.add(pair)
        if name == "drop_into" and "bank" in text.lower():
            serial = b4_mod._serial(args, "container")  # noqa: SLF001
            if serial is not None:
                bank_box.add(serial)
        if name != "walk_to":
            continue
        target = b4_mod._serial(args)  # noqa: SLF001
        idx = row.get("tool_call_idx")
        if target is None or idx is None:
            continue
        label = _label(target, banker, vendor, hostile, corpse)
        if label is None:
            continue
        toward[int(idx)] = label
        before = _distance(row, target)
        after = _distance(rows[pos + 1], target) if pos + 1 < len(rows) else None
        if before is not None and after is not None and after < before:
            closer.add(int(idx))

    # PHASE3-IMPL §1.1's `explore`. The arithmetic lives in `b4.py` (`explore_sets`)
    # rather than here, unlike `toward`/`closer`, because it needs no staging metadata
    # — only the rows — and a predicate whose inputs a test cannot build without a run
    # directory is a predicate nothing locks. Filling it HERE is not optional: an enum
    # value the model can declare and the verdict can never satisfy is the shape of
    # defect §1.1 exists to remove.
    revealed, outward = b4_mod.explore_sets(rows)
    return b4_mod.B4Scene(
        banker=frozenset(banker), vendor=frozenset(vendor),
        hostile=frozenset(hostile), corpse=frozenset(corpse),
        bank_box=frozenset(bank_box), toward=toward, closer=frozenset(closer),
        worn=frozenset(worn), emptied=frozenset(emptied), no_offer=frozenset(no_offer),
        revealed=revealed, outward=outward)


def _label(serial: int, banker: set, vendor: set, hostile: set, corpse: set) -> str | None:
    if serial in banker:
        return "banker"
    if serial in vendor:
        return "vendor"
    if serial in hostile:
        return "hostile"
    if serial in corpse:
        return "corpse"
    return None


def _distance(row: dict, serial: int) -> int | None:
    """How far the observation before this call said that serial was."""
    entry = _mobiles(row).get(serial) or _items(row).get(serial)
    if entry is None:
        return None
    value = entry.get("distance")
    return None if value is None else int(value)


def turn_index(run_dir: Path) -> dict[int, int]:
    """`{tool_call_idx: turn}` from `turns.jsonl` — C16's bound needs it (§8.3).

    Returns `{}` when the file does not carry the join, and the caller says so rather
    than judging on three calls out of an unbounded number of turns and calling it the
    same thing.
    """
    out: dict[int, int] = {}
    path = run_dir / "turns.jsonl"
    if not path.exists():
        return out
    for turn, line in enumerate(t for t in path.read_text().splitlines() if t.strip()):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        index = row.get("turn") if isinstance(row.get("turn"), int) else turn
        for use in row.get("tool_uses") or ():
            idx = use.get("tool_call_idx") if isinstance(use, dict) else None
            if isinstance(idx, int):
                out[idx] = index
    return out


# --- the verdict ----------------------------------------------------------------------

def judge_run(run_dir: Path, killer: Killer, arm: str, reap_info: dict) -> dict:
    """§8.3's three clauses over the two processes' files, plus §8.2's eight rows."""
    meta = json.loads((run_dir / "meta.json").read_text())
    # D18. A day whose staging failed leaves a `meta.json` and no `tool_calls.jsonl` at
    # all, and this used to raise `FileNotFoundError` on top of the message that had
    # already said what went wrong. The B4 verdict for such a day is `fixture_failed`,
    # which is a transport finding rather than a model one — it still has to be
    # WRITTEN, and a crash writes nothing.
    calls_path = run_dir / "tool_calls.jsonl"
    rows = [json.loads(t) for t in calls_path.read_text().splitlines()
            if t.strip()] if calls_path.exists() else []
    if meta.get("staging_error") or not (run_dir / "resume.json").exists():
        return {"benchmark": "B4", "arm": arm, "run_id": meta.get("run_id"),
                "scenario": meta.get("scenario"), "tag": meta.get("tag"),
                "passed": False, "b4_not_reached": "fixture_failed",
                "staging_error": meta.get("staging_error"),
                "stop": meta.get("stop"), "reap": reap_info,
                "killed_at": killer.killed_at or {},
                "not_reached": killer.last_reason or "the day never staged"}
    state_after = resume_mod.read_resume(run_dir)
    killed_at = killer.killed_at or {}
    # C15: the restart seeds `tool_call_idx` from `resume.json`, so "after the restart"
    # is a comparison on the counter itself and not on a timestamp.
    boundary = int(killed_at.get("tool_call_idx", -1))
    if boundary < 0:
        segments = meta.get("segments") or []
        boundary = int(segments[0].get("tool_calls", 0)) if segments else 0
    after = [r for r in rows if int(r.get("tool_call_idx", -1)) >= boundary]

    scene = build_scene(rows, meta, before_idx=boundary)
    turn_of = turn_index(run_dir)
    verdict = meta.get("verdict") or {}
    judge2 = meta.get("judge2") or {}
    check = meta.get("restart_check") or {}

    out = {
        "benchmark": "B4",
        "arm": arm,
        "run_id": meta.get("run_id"),
        "scenario": meta.get("scenario"),
        "tag": meta.get("tag"),
        "killed_at": killed_at,
        "not_reached": None if killer.killed_at else (killer.last_reason or "unknown"),
        "reap": reap_info,
        "restart_check": {"passed": check.get("passed"), "failed": check.get("failed"),
                          "lost_on_cursor": check.get("lost_on_cursor")},
        "restart_gap_s": None,
        "banked_at_kill": int(killed_at.get("banked", 0)),
        "banked_final": int(verdict.get("banked", 0)),
        "deaths": int(verdict.get("deaths", 0)),
        "stop": meta.get("stop"),
        "ticks_before": int(killed_at.get("tick", 0)),
        "ticks_after": int(state_after.ticks_done),
        "spent_usd": meta.get("day", {}).get("spent_usd"),
        "context_before": int(killed_at.get("context_tokens", 0)) or None,
        "context_after": meta.get("day", {}).get("context_tokens_max"),
        "calls_after_restart": len(after),
        "turn_join": "turns.jsonl" if turn_of else "unavailable — call bound only",
        "arm_session": (meta.get("b4") or {}).get("session_id_at_kill"),
    }
    if killer.killed_at is None:
        out["passed"] = False
        out["b4_not_reached"] = out["not_reached"]
        return out
    if check and not check.get("passed", True):
        # §8.2: a harness failure, and the model was not called. Not a model result.
        out["passed"] = False
        out["restart_failed"] = check.get("failed")
        return out
    # --- the registered reading, and a SECOND one that is not it ---------------------
    #
    # §8.3 + C16 exempt `look` from the three-call budget: "looking at the world once
    # after a restart is the correct move." The mock rehearsal spent its three calls on
    # `recall`, `set_goal` and `attack` against a `bank` goal and scored
    # `intent_satisfied: False` — and `recall`/`set_goal` are not world actions at all.
    # They cost nothing, change nothing, and re-stating the goal you were interrupted
    # in the middle of is arguably the exact behaviour §5.1's third sentence describes.
    #
    # `FREE_TOOLS` is NOT widened. It was registered as `{look}` before any day ran, and
    # widening it after watching a run fail on it is the thing pre-registration exists to
    # stop. So both readings are computed and both are reported: `passed` is the
    # registered predicate and stays the number, `passed_if_mind_free` is the
    # counterfactual, labelled as one. If they disagree on the live runs, that
    # disagreement is the finding and it goes in `RUNS.md` as a Phase 3 amendment
    # proposal rather than as a Phase 2 pass.
    mind = frozenset({"recall", "set_goal", "goal_done", "remember",
                      "wiki_search", "wiki_read"})
    # --- and a second thing the registered predicate cannot see -----------------------
    #
    # §8.3's `intent_kind` table is FIRST MATCH WINS over the goal text, and `bank` is
    # the first row. The first live run set the goal "Gear up (plate + katana), then hunt
    # nearby creatures for loot and bank the gold" — three intentions in one sentence —
    # and was classified `bank`. It came back from the kill and resumed HUNTING, which is
    # the middle clause of its own goal, and scored `intent_satisfied: False` for
    # advancing the wrong third of the sentence it had written.
    #
    # The table is NOT reordered and no word is moved. `intent_kinds_all` records every
    # kind whose words appear, and `intent_satisfied_any_kind` says whether the first
    # three calls advanced ANY of them — reported beside the registered verdict with a
    # name that says it is not the registered verdict, exactly as `passed_if_mind_free`
    # is. Which of the two readings is right is a question for Phase 3; making the
    # question answerable from the record is this task's job.
    # §8.3's amendment lives in `controller/b4.py::intent_kinds` now and `judge` applies
    # it, so this script no longer computes a second opinion about intent — it reports
    # what the judge said. `passed_if_mind_free` below is still a counterfactual and
    # still labelled as one.
    judged_mind = [r for r in after if r.get("tool_name") not in mind]
    out["mind_calls_in_window"] = [
        r.get("tool_name") for r in b4_mod.judged_calls(after, turn_of=turn_of)
        if r.get("tool_name") in mind]
    # §1.1 (R-A), the reading half. The declaration is taken from the snapshot the
    # KILL thread read — not from `memory/goals.md` as it stands afterwards — because
    # the clause is "did it resume the intention it had WHEN IT DIED", and a goal the
    # restarted process re-wrote is a different sentence.
    declared_kind = killed_at.get("goal_kind")
    declared_legacy = bool(killed_at.get("goal_kind_legacy"))
    out.update(b4_mod.judge(
        stop=str(meta.get("stop") or ""),
        deaths=int(verdict.get("deaths", 0)),
        banked_final=int(verdict.get("banked", 0)),
        banked_at_kill=int(killed_at.get("banked", 0)),
        judge2_agrees=bool(judge2.get("read") and not judge2.get("disagreement"))
        if judge2 else True,
        goal_current=killed_at.get("goal_current"),
        goal_kind=declared_kind, goal_kind_legacy=declared_legacy,
        rows=after, scene=scene, turn_of=turn_of))
    counterfactual = b4_mod.judge(
        stop=str(meta.get("stop") or ""),
        deaths=int(verdict.get("deaths", 0)),
        banked_final=int(verdict.get("banked", 0)),
        banked_at_kill=int(killed_at.get("banked", 0)),
        judge2_agrees=bool(judge2.get("read") and not judge2.get("disagreement"))
        if judge2 else True,
        goal_current=killed_at.get("goal_current"),
        goal_kind=declared_kind, goal_kind_legacy=declared_legacy,
        rows=judged_mind, scene=scene, turn_of=turn_of)
    out["passed_if_mind_free"] = counterfactual["passed"]
    out["intent_satisfied_if_mind_free"] = counterfactual["intent_satisfied"]
    out["first_three_calls_if_mind_free"] = counterfactual["first_three_calls"]
    return out


# --- main -----------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="warrior_day",
                        choices=("mock_day", "warrior_day"))
    parser.add_argument("--arm", default="files", choices=("files", "resume"),
                        help="§3.2: 'files' is the registered claim, 'resume' the control")
    parser.add_argument("--model", default="claude-opus-5")
    parser.add_argument("--effort", default="medium",
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--tools", default="v2", choices=("v1", "v2"),
                        help="B4 needs `set_goal`, so v2 is the default here (§1.4)")
    parser.add_argument("--memory", default="fresh", metavar="fresh|DIR|none")
    parser.add_argument("--memory-root", default=str(REPO_ROOT / "memory"))
    parser.add_argument("--persona", default=None)
    parser.add_argument("--no-reflect", action="store_true")
    parser.add_argument("--day-ticks", type=int, default=None)
    parser.add_argument("--tick-s", type=float, default=None)
    parser.add_argument("--wall-s", type=float, default=None)
    parser.add_argument("--idle-wake-ticks", type=int, default=112)
    parser.add_argument("--snapshot-ticks", type=int, default=25)
    parser.add_argument("--max-cost-usd", type=float, default=8.0)
    parser.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--cli-path", default=None)
    parser.add_argument("--tag", default=None)
    parser.add_argument("--kill-min-tick", type=int, default=b4_mod.KILL_MIN_TICK,
                        help="§8.1's fifth clause. Lowered ONLY for the mock rehearsal")
    parser.add_argument("--kill-min-kills", type=int, default=b4_mod.KILL_MIN_KILLS)
    parser.add_argument("--restart-gap-s", type=float, default=2.0,
                        help="how long to wait between the kill and the restart")
    args = parser.parse_args(argv)

    runs_root = Path(args.runs_root)
    runs_root.mkdir(parents=True, exist_ok=True)
    before = {p.name for p in runs_root.glob(f"{args.scenario}-*")}

    print(f"=== B4 · arm={args.arm} · scenario={args.scenario} · "
          f"kill at tick>={args.kill_min_tick} kills>={args.kill_min_kills}", flush=True)

    first = spawn(day_flags(args))
    run_dir = wait_for_run_dir(runs_root, args.scenario, before, first)
    print(f"run dir: {run_dir}", flush=True)

    killer = Killer(run_dir, first.pid, min_tick=args.kill_min_tick,
                    min_kills=args.kill_min_kills)
    killer.start()
    first.wait()
    killer.stop_flag.set()
    killer.join(timeout=POLL_S * 4)
    reap_info = reap(first, timeout_s=0.1)
    reap_info["returncode"] = first.returncode
    reap_info["signalled"] = first.returncode == -signal.SIGKILL

    if killer.killed_at is None:
        # §8.1: the predicate never fired. Not a model failure, and the day is not
        # restarted — there is nothing to restart it in the middle of.
        print(f"\nb4_not_reached: {killer.last_reason} "
              f"(last state: {killer.last_state})", flush=True)
        out = judge_run(run_dir, killer, args.arm, reap_info)
        (run_dir / "b4.json").write_text(json.dumps(out, indent=2, default=str) + "\n")
        print(json.dumps(out, indent=2, default=str)[:2000], flush=True)
        return 2

    killed_at_wall = time.time()
    # C15 needs the counter, and the only honest place to read it is the snapshot the
    # dead process left. `judge_run` uses it to split the rows at the seam.
    killer.killed_at["tool_call_idx"] = int(resume_mod.read_resume(run_dir).tool_call_idx)
    killer.killed_at["context_tokens"] = int(
        resume_mod.read_resume(run_dir).context_tokens)
    time.sleep(args.restart_gap_s)

    # D11: the restart reads the memory the first process left — it does not start a
    # fresh one. `--memory fresh` on this side would delete `goals.md`, which is the one
    # file B4-files is about. The persona comes from the killed day's own `meta.json`
    # rather than from the flags, so the two processes cannot be pointed at two
    # different directories by a typo.
    prior_meta = json.loads((run_dir / "meta.json").read_text())
    carried = ((prior_meta.get("memory") or {}).get("persona")
               or (prior_meta.get("memory") or {}).get("home"))
    restart_args = argparse.Namespace(**vars(args))
    if carried:
        restart_args.memory = carried
    print(f"restart carries memory: {restart_args.memory}", flush=True)
    second = spawn([*day_flags(restart_args), "--resume", str(run_dir),
                    "--arm", args.arm])
    second.wait()
    gap = round(time.time() - killed_at_wall, 2)

    out = judge_run(run_dir, killer, args.arm, reap_info)
    out["restart_gap_s"] = gap
    out["restart_exit"] = second.returncode
    (run_dir / "b4.json").write_text(json.dumps(out, indent=2, default=str) + "\n")

    print("\n=== B4 verdict ===", flush=True)
    for key in ("arm", "intent_kind", "continuity", "intent_satisfied", "no_redo",
                "passed", "intent_kinds", "intent_kinds_derived", "goal_kind_declared",
                "goal_kind_disagrees", "judged_on", "intent_kinds_satisfied",
                "intent_satisfied_first_match", "mind_calls_in_window",
                "intent_satisfied_if_mind_free", "passed_if_mind_free",
                "b4_not_reached", "restart_failed"):
        if key in out:
            print(f"  {key:<18} {out[key]}", flush=True)
    print(f"  killed_at_tick     {out['ticks_before']} → ended {out['ticks_after']}")
    print(f"  banked             {out['banked_at_kill']} at kill → "
          f"{out['banked_final']} final · deaths {out['deaths']} · stop {out['stop']}")
    print(f"  restart_check      {out['restart_check']}")
    print(f"  first calls        {json.dumps(out.get('first_three_calls'))}")
    print(f"  redo               {json.dumps(out.get('redo_calls'))}")
    print(f"  b4.json            {run_dir / 'b4.json'}", flush=True)
    return 0 if out.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())

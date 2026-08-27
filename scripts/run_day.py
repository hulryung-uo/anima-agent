#!/usr/bin/env python3
"""Run one day and print it a wake at a time.

    python scripts/run_day.py --scenario mock_day --day-ticks 200 --tag d-m1
    python scripts/run_day.py --day-ticks 1200 --idle-wake-ticks 112 --max-cost-usd 10
    python scripts/run_day.py --scenario warrior_day --tag b1-d1        # B1, live shard

`scripts/run.py` prints one line per tool call because an episode is six of them. A day
is two hundred, and the line that actually explains a day is the WAKE: what woke the
model, how much had been spent by then, and how full the context was. So this prints
both, indented — wakes at the margin, tool calls under them — and the shape of the
output is the shape of §2.2's argument. A day whose wakes are all `idle` is a day the
model slept through; a day whose wakes are all `damage` cost what §2.7 predicted a
fight costs.

`--resume <run_dir>` is PHASE2-IMPL §3's other half: the same day, in a second process,
after the first one was killed. It writes into the SAME run directory (C15 — the tool
call, wake and turn counters are seeded from `resume.json` so the join rule and the
running-max calculation still hold across the seam), it does NOT re-stage (§3.5 — a
second `[WipeItems` would delete the day's own corpses and a second
`enforce_gold_provenance` would break the claim that the gold was earned), and it opens
a **new session** by default. `--arm resume` is §3.2's control arm and hands the model
its old transcript back instead; it is the ceiling this project is measuring itself
against, not the thing it claims.

Nothing is computed for the screen. Every number here is read back out of `meta.json`
and `day.jsonl` afterwards, and `scripts/classify.py` applies the checklist to the same
rows.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shutil
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # run as a script, not an installed entry point
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.controller import day as day_mod  # noqa: E402
from anima_agent.controller import resume as resume_mod  # noqa: E402
from anima_agent.controller.episode import WatchingLogger  # noqa: E402
from anima_agent.judge import bank_deposit  # noqa: E402
from anima_agent.scenarios import mock_day, warrior_day  # noqa: E402
from anima_agent.staging import warrior as staging  # noqa: E402
from anima_agent.tools.v1 import TOOLS_V1  # noqa: E402

SCENARIO_NAMES = ("mock_day", "warrior_day")

#: Where `memory/<persona>/` lives. Outside `runs/`, deliberately: a run directory is
#: made per run and a memory outlives them (§1.2, and §12 R11's whole risk).
MEMORY_ROOT = REPO_ROOT / "memory"

#: §1.2's four facts and nothing else — name, job, shard, fixture. No date and no run
#: id, because §13 C14 requires `identity.md` to be byte-identical on D1 and D2 and B6
#: is the measurement of exactly those two days.
IDENTITY = {
    "warrior_day": (
        "# Anima\n"
        "A warrior. Katana, plate, bandages; strength before dexterity.\n"
        "Shard: ServUO at {shard}.\n"
        "Where you live: a staked pocket around a stand, with a banker, a healer, "
        "an ironworker and a blacksmith on the four walkable rays out of it.\n"
    ),
    "mock_day": (
        "# Anima\n"
        "A warrior. Katana, plate, bandages; strength before dexterity.\n"
        "Shard: none — a simulated pocket.\n"
        "Where you live: a stand with prey on the diagonals and a bank box "
        "within walking distance.\n"
    ),
}

#: How much of a tool result to show on one line. The whole thing is in the log.
LINE_WIDTH = 88


def build_scenario(name: str, args, run_dir):
    """The scenario with this run's budgets in it, so `meta.json` says which day it was.

    Returns `(scenario, b1)`. `b1` is `None` for the mock: scenario D needs nothing after
    it is built, while B1 owns a shard, a GM session and a second verdict and therefore
    has to survive the run (see `scenarios/warrior_day.py`).
    """
    if name == "mock_day":
        scenario = mock_day.scenario(
            day_ticks=args.day_ticks,
            ettins=args.ettins,
            prey_gap=args.prey_gap,
            bandages=args.bandages,
            seed=args.seed,
            wall_s=args.wall_s,
            max_turns=args.max_turns,
        )
        return dataclasses.replace(scenario, tick_s=args.tick_s), None
    if name == "warrior_day":
        # The tick clock, the pump and the wall clock all default to B1's own numbers
        # rather than the mock's, so `--scenario warrior_day` with no other flag is the
        # benchmark as §8 specifies it and not a rehearsal that happens to be live.
        b1 = warrior_day.B1(
            run_dir=run_dir,
            host=args.host, port=args.port, bridge=args.cli_path_bridge,
            data_dir=args.data_dir,
            day_ticks=args.day_ticks if args.day_ticks_set else warrior_day.DAY_TICKS,
            tick_s=args.tick_s if args.tick_s_set else warrior_day.TICK_S,
            wall_s=args.wall_s if args.wall_s_set else warrior_day.WALL_S,
            max_turns=args.max_turns,
            bandages=args.bandages,
            prey_target=args.prey_target,
            prey_cycle_s=args.prey_cycle_s,
        )
        return b1.scenario, b1
    raise SystemExit(f"unknown scenario {name!r} (have: {', '.join(SCENARIO_NAMES)})")


def persona_of(args) -> str:
    """`anima@127.0.0.1-2594` — §1.2's "character name plus shard".

    The shard is in the name because a coordinate is only true on one of them:
    `places.md`'s "the banker at (3719,2220)" is a fact ABOUT a shard, and a persona
    shared across two would be a memory that lies half the time. The colon in §1.2's
    example is a directory separator on enough systems to be worth not having.
    """
    if args.persona:
        return args.persona
    if args.scenario == "warrior_day":
        return f"anima@{args.host}-{args.port}"
    return f"anima@mock-{args.seed}"


def open_memory(args, log, *, scenario_name: str):
    """`(store, note)` — §1.2's directory, opened, or `(None, None)` for `--memory none`.

    Three values, and the third is the one B6 needs. `none` is Phase 1's day: no store,
    nineteen verbs, no reflection, `system_prompt_sha` unchanged. `fresh` empties the
    persona directory first and is what D1 and the D2' control both run — §8.5 puts them
    on the SAME switch on purpose, so the control differs from D1 in nothing at all. A
    path carries a memory in, and that is D2.

    `identity.md` is written on every arm that has a store, by the harness, from
    `IDENTITY` above — §1.2's one harness-authored file, and the reason §13 C14 forbids
    a date in it: D1 and D2 must be able to differ in what was LEARNED and in nothing
    else.
    """
    if args.memory == "none":
        return None, None
    if args.memory == "fresh" and args.resume:
        # D11, found by the first mock B4. `fresh` empties the persona directory, and
        # `goals.md` is in it — so a restart handed the same flags as the day it is
        # resuming would delete the standing goal on its way in, and then §8.2's `goal`
        # row would fail against an empty string. That is not a flag combination anyone
        # means: the whole of B4-files is "the intention survived in a FILE".
        raise SystemExit(
            "--memory fresh with --resume would empty the memory the restart is "
            "supposed to read (goals.md included). Pass the persona directory instead: "
            "--memory <name-or-path>, or --memory none for a day that keeps nothing.")
    from anima_agent.memory.store import MemoryStore, set_active

    root = Path(args.memory_root)
    persona = persona_of(args)
    if args.memory == "fresh":
        home = root / persona
        note = f"fresh: {persona}"
        if home.exists():
            # Moved rather than deleted. §12 R11 is about a memory being silently
            # polluted, and a `fresh` that destroys yesterday's evidence is the same
            # accident pointed the other way: the pair D1/D2 is only readable afterwards
            # if D1's files still exist somewhere.
            keep = root / ".previous" / f"{persona}-{log.run_id}"
            keep.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(home), str(keep))
            note = f"fresh: {persona} (previous moved to {keep.relative_to(root)})"
    else:
        home = Path(args.memory)
        if not home.is_absolute():
            home = root / args.memory
        persona = home.name
        note = f"carried: {home}"
    store = MemoryStore(home, persona, run_id=log.run_id, model=args.model,
                        log_path=log.path("memory.jsonl"))
    identity = IDENTITY.get(scenario_name)
    if identity:
        store.set_identity(identity.format(shard=f"{args.host}:{args.port}"))
    set_active(store)
    return store, note


def open_deeds(args, store, log, state):
    """PHASE3-IMPL §1.3's fifth shelf, or `None`. Opened with the memory, never without.

    It lives in the same `memory/<persona>/` directory and is therefore subject to the
    same three arms: `--memory none` gets no deeds log, because a day that keeps nothing
    keeps this nothing too. `--memory fresh` gets a new one for free — the whole persona
    directory has already been moved aside by then.

    The segment matters. A restart appends to the same file under a new `seg`, which is
    what makes `restart_line()` able to say "today, across every process that lived it"
    (§1.3), and it is read off `resume.json` exactly as the controller's own `seg` is.
    """
    if store is None:
        return None
    from anima_agent.memory.deeds import DeedsLog, set_active as set_active_deeds

    log_ = DeedsLog(store.root, run_id=log.run_id,
                    seg=0 if state is None else int(state.seg) + 1)
    # §1.3's retention, applied on the way IN rather than on the way out: a day that is
    # killed never reaches its own cleanup, and this file's whole purpose is to be
    # correct across exactly that.
    log_.prune()
    set_active_deeds(log_)
    return log_


def open_reflector(args, store, log):
    """§2's `Reflector`, or `None`.

    Off with the memory it would write into (§2.4's last paragraph, C20): a control arm
    that paid L3's bill and threw the output away would put the cost difference on the
    wrong side of B6. `--no-reflect` is the other way to turn it off, and it is an
    EXPERIMENT CHANGE — a `--memory fresh` day without reflection is not D1.
    """
    if store is None or not args.reflect:
        return None
    from anima_agent.cognition.reflect import ClaudeReflectionProducer, Reflector

    producer = ClaudeReflectionProducer(model=args.reflect_model,
                                        effort=args.reflect_effort,
                                        cli_path=args.cli_path)
    return Reflector(store, producer, log=log, run_id=log.run_id,
                     model=args.reflect_model, effort=args.reflect_effort)


def condition_tools(args, store):
    """Nineteen verbs or twenty-five, and which prompt goes with them (§5.1).

    The tool set and the prompt move TOGETHER and are not two flags: three sentences
    about verbs the day does not have would be three sentences of fiction, and a day
    with the verbs and not the sentences would never be told that `remember` is the only
    thing that outlives it. `--tools` names the pair.
    """
    if args.tools == "v1":
        return TOOLS_V1, None, None
    from anima_agent.scenarios.base import SYSTEM_PROMPT_DAY_MIND
    from anima_agent.tools.v2 import TOOLS_V2

    note = None
    if store is None:
        note = ("--tools v2 with --memory none: the six memory verbs will refuse, "
                "because there is no store for them to write to")
    return TOOLS_V2, SYSTEM_PROMPT_DAY_MIND, note


def condition_skills(args, tools, scenario_name):
    """PHASE3-IMPL §5.3: which skills this day carries, and the block that says so.

    Returns `(tools, block)`. The tool set grows by at most `SKILL_EXPOSED_MAX`, never
    past `TOOL_TOTAL_MAX`, and every skill left out leaves a SENTENCE in the block
    rather than just being absent — a day that quietly carried four skills while
    `meta.json` said six would be a day nobody could read afterwards.

    The block is written before the model runs, which is §12 R11's rule ("assert the
    condition before the day starts") applied to the second condition Phase 3 adds.
    `controller/day.py::_fold_skills` closes it out at the end by MERGING, because R12
    is exactly the failure of rebuilding it there.
    """
    if not args.skills or args.skills == "none":
        return tools, {"enabled": False, "arm": "none"}
    from anima_agent.skills.library import Library

    path = None if args.skills in ("library", "library.json") else Path(args.skills)
    library = Library.read(path)
    exposure = library.choose(scenario=scenario_name, base_tools=len(tools))
    specs, problems = library.specs(exposure.entries)
    exposed = [e for e in exposure.entries
               if any(s.name == e.name for s in specs)]
    block = {
        "enabled": True,
        "arm": args.skills,
        **library.meta_block(exposure),
        "exposed": [e.ref for e in exposed],
        "refused": list(exposure.refused) + list(problems),
        "tools_total": len(tools) + len(specs),
    }
    return tuple(tools) + tuple(specs), block


def build_backend(args, state=None):
    """The backend, and — on a restart — which of §3.2's two arms it is.

    `state` is `None` for a normal day and for the files arm, which is the registered
    pass condition: a NEW session, handed identity, the standing goal, top-k memories
    and a `[restart]` summary, and nothing else. `--arm resume` is the control: the
    session id out of `resume.json`, forked so that the pre-kill transcript survives as
    evidence, and truncated at the last complete turn because a `SIGKILL` lands
    mid-response (§3.2's C11 clause).

    The budget is the other thing a restart changes, and C9 is why: `spent_usd` only
    advances at a wake, so the response that was in flight when the process died is
    unbilled anywhere. The restarted session gets HALF the nominal remainder rather
    than all of it, and `meta.json` says `spent_unaccounted` next to the number.
    """
    if args.backend != "claude_sdk":
        raise SystemExit(f"unknown backend {args.backend!r}")
    from anima_agent.llm.claude_sdk import ClaudeSdkBackend, fork_point

    budget = args.max_cost_usd
    resume_id = at = drops = None
    if state is not None:
        budget = round(state.restart_budget(args.max_cost_usd), 4)
        if args.arm == "resume":
            resume_id = state.session_id
            if not resume_id:
                raise SystemExit(
                    "--arm resume needs a session_id in resume.json and there is none; "
                    "the killed process never reached a wake")
            at, drops = fork_point(resume_id, directory=str(REPO_ROOT))
    return ClaudeSdkBackend(model=args.model, effort=args.effort,
                            cli_path=args.cli_path, max_budget_usd=budget,
                            resume=resume_id, fork_session=bool(resume_id),
                            resume_session_at=at, resume_drops_turn=drops,
                            autocompact=args.autocompact)


def restart_scenario(args, log, state, prior):
    """Rebuild the day a killed process was living, WITHOUT staging it again (§3.5).

    Returns `(scenario, b1)` in `build_scenario`'s shape, so `main` below does not
    branch twice on the same question.

    The mock is honest about what it cannot do: `CombatMockBody` lives in the dead
    process's memory, so a restarted mock day gets a FRESH world with the same seed and
    `meta.json` says `resume_world: "fresh"`. That makes it a rehearsal of the plumbing
    and not evidence about continuity — the evidence is `tests/test_canned_restart_day`,
    which destroys the controller rather than the world, and the live arm (P2-F).
    """
    name = prior.get("scenario") or args.scenario
    if name == "mock_day":
        scenario, _ = build_scenario("mock_day", args, log.run_dir)
        return dataclasses.replace(scenario, day_ticks=state.day_ticks), None

    b1 = warrior_day.B1(
        run_dir=log.run_dir,
        host=args.host, port=args.port, bridge=args.cli_path_bridge,
        data_dir=args.data_dir,
        day_ticks=state.day_ticks,
        tick_s=args.tick_s if args.tick_s_set else warrior_day.TICK_S,
        wall_s=args.wall_s if args.wall_s_set else warrior_day.WALL_S,
        max_turns=args.max_turns, bandages=args.bandages,
        prey_target=args.prey_target, prey_cycle_s=args.prey_cycle_s)
    seg = int(state.seg) + 1
    restart_meta: dict = {}

    def make_body():
        scene, info = staging.restage_warrior(
            log.run_dir, host=args.host, port=args.port, bridge=args.cli_path_bridge,
            data_dir=args.data_dir, seg=seg, meta=prior)
        # `B1.reflexes`, `B1.attach` and `B1.confirm` all read `b1.scene`; setting it
        # here is what makes the three of them work on the restart path unchanged.
        b1.scene = scene
        restart_meta.update(info)
        return scene.ipc, {**dict(scene.meta), "restart": info}

    def attach(loop, controller):
        # §3.5: the restart's GM is `GuardedGm(guard=True)` from its first command —
        # the unrestricted staging GM does not exist on this path — and its rows go in
        # `gm_commands.jsonl` under `phase: "restart"` so the file says which process
        # issued them. `b1.keeper` is assigned so `B1.confirm` reuses this session for
        # §8.4's second reading instead of paying the relogin cooldown again.
        keeper = staging.WorldKeeper(
            b1.scene, host=args.host, port=args.port, bridge=args.cli_path_bridge,
            run_dir=log.run_dir, prey=b1.prey, target=b1.prey_target,
            cycle_s=b1.prey_cycle_s, phase="restart")
        b1.keeper = keeper
        return keeper.attach(loop, controller)

    scenario = dataclasses.replace(b1.scenario, make_body=make_body)
    b1.attach = attach          # noqa: SLF001 - the one seam a restart needs
    b1.restart_meta = restart_meta
    b1.seg = seg
    return scenario, b1


def make_precheck(state, store, b1, run_dir: Path, *, expect_bridge: bool = True):
    """§8.2's eight rows, run after `attach` and before the model (see `day.run`).

    Everything it needs is a value somebody else already read: `restart_check` itself
    observes nothing, which is what lets `tests/test_resume_restore.py` judge a canned
    restart with the same function that judges a live one. The two readings that only
    exist here are the world's (`banked_obs`/`carried_obs` off the fresh observation)
    and the goal's — and the goal comes from `memory/goals.md`, not from the snapshot,
    because the point of the row is that the FILE survived the process.
    """
    if state is None:
        return None

    def precheck(loop, controller, attached) -> dict:
        # D17. Read HERE and not at construction time. `restart_scenario` hands `b1` an
        # empty dict that `make_body` fills in place, and `make_body` does not run until
        # `day.run` stages the pocket — which is after this closure was built. Worse,
        # the old spelling was `getattr(b1, "restart_meta", {}) or {}`, and an empty
        # dict is FALSY: `{} or {}` is the second `{}`, a different object, so the
        # precheck held a copy that nothing would ever update. §8.2's `bridge` row
        # therefore looked for `map data loaded` in an empty string and failed three
        # live restarts in a row whose logs all contained it.
        restart_meta = getattr(b1, "restart_meta", None)
        restart_meta = {} if restart_meta is None else restart_meta
        snapshot = loop.snapshot()
        obs = getattr(snapshot, "obs", None)
        verdict = bank_deposit(obs, min_gold=0) if obs is not None else None
        goal = resume_mod._current_goal_text(store)  # noqa: SLF001 - resume owns the read
        # D16. These are `restage_warrior`'s own key names
        # (`staging/warrior.py:704-716`), and reading them by the wrong name failed in
        # two different directions at once: `bridge` saw an empty string and failed
        # every live restart, while `orphans` saw an empty tuple and PASSED every one of
        # them without ever looking. A check that cannot fail is worse than a check that
        # always does, because only one of the two gets noticed.
        #
        # The log TAIL rather than the file: staging puts it in the restart metadata
        # exactly so the evidence and the check travel together into `meta.json` (§12
        # R6), and re-reading the file here would be a second reader that could disagree.
        alive = restart_meta.get("orphan_pids_alive") or ()
        text = restart_meta.get("restart_bridge_log_tail") or ""
        pack, ground = _cursor_candidates(obs)
        out = resume_mod.restart_check(
            state,
            player_serial=getattr(snapshot, "player_serial", None),
            banked_obs=0 if verdict is None else int(verdict.banked),
            carried_obs=0 if verdict is None else int(verdict.carried),
            controller=controller, sensed=loop.sensed, goal_current=goal,
            orphan_pids_alive=alive,
            bridge_log_text=text, expect_bridge=expect_bridge,
            pack_serials=pack, ground_serials=ground)
        (run_dir / "restart_check.json").write_text(
            json.dumps(out, indent=2, default=str) + "\n", encoding="utf-8")
        for name in resume_mod.CHECKS:
            row = out["checks"][name]
            print(f"  restart_check {name:<11} {'ok ' if row['ok'] else 'FAIL'} "
                  f"{row['detail']}", flush=True)
        return out

    return precheck


def _cursor_candidates(obs) -> tuple[list[int], list[int]]:
    """C8: what is in the pack and what is on the ground, for `lost_on_cursor`.

    Not a check and never fails the restart — where ServUO puts a cursor-held item at
    logout has not been measured on this shard, and §12 R3 says the honest move is to
    record which of the two it was rather than to assert one.
    """
    pack: list[int] = []
    ground: list[int] = []
    if obs is None:
        return pack, ground
    for item in getattr(obs, "items", None) or ():
        serial = getattr(item, "serial", None)
        if serial is None:
            continue
        container = getattr(item, "container", None) or getattr(item, "parent", None)
        (ground if container in (None, 0) else pack).append(int(serial))
    return pack, ground


def _args_text(args: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in (args or {}).items() if v is not None)


def _first_line(text: str | None) -> str:
    head = (text or "").split("\n\n")[0].split("\n")[0].strip()
    return head[:LINE_WIDTH] + ("…" if len(head) > LINE_WIDTH else "")


def make_printer(quiet: bool):
    """One line per tool call, indented under the wake it belongs to."""

    def print_call(row: dict, turn: int, verdict, controller) -> None:
        if quiet:
            return
        kind = row.get("outcome_kind") or "?"
        flag = "" if row.get("ok", True) else "!"
        line = _first_line(row.get("result_text")) or "(situation report)"
        print(f"    [w{controller.wakes}/t{turn}/{row['tool_call_idx']}]{flag} "
              f"{row['tool_name']}({_args_text(row.get('tool_input'))}) → {kind}: {line}",
              flush=True)

    return print_call


class Narrating(day_mod.DayController):
    """The controller, with one line printed per wake.

    Subclassed rather than hooked because a wake is not an event the controller emits —
    it is the thing it RETURNS, and a printer that had to reconstruct it from the log
    would be a second reader of `day.jsonl` that could disagree with the first. Every
    number on the line comes off the row that was just WRITTEN, so the screen and the
    file cannot say different things.
    """

    quiet = False

    def note_wake(self, **kwargs):
        note = super().note_wake(**kwargs)
        if not self.quiet:
            row = note["row"]
            print(f"[wake {row['wake_idx']:>3}] tick {row['tick']}/{self.clock.day_ticks} "
                  f"· {row['event']} · turns {row['turns']} calls {row['tool_calls']} "
                  f"· ${row['spent_usd']:.3f} · ctx {row['context_tokens']}"
                  f" ({row['context_pct']:.0f}%)"
                  f" · banked {row['banked']} deaths {row['deaths']} kills {row['kills']}"
                  + (" · COMPACTED" if row["compacted"] else ""), flush=True)
            for alarm in row["alarms"]:
                print(f"           ! {alarm}", flush=True)
        return note


def _restart_meta(args, state, b1) -> dict | None:
    """§8.2's `b4` block, as far as this script can fill it before the day runs."""
    if state is None:
        return None
    block = {
        "arm": args.arm,
        "seg": int(state.seg) + 1,
        "killed_at_tick": int(state.ticks_done),
        "resumed_from": state.written_at,
        "goal_at_kill": state.goal_current,
        "goal_sha_at_kill": state.goal_sha,
        "banked_at_kill": int(state.banked),
        "spent_unaccounted": bool(state.spent_unaccounted),
        "held_at_kill": state.held_at_kill,
        "session_id_at_kill": state.session_id,
    }
    # What `restage_warrior` learned — the orphan cleanup, the relogin gap, the new
    # bridge log — is NOT merged here: it does not exist until `make_body` runs, which
    # is inside `day_mod.run`. It arrives in `meta.json` under `restart` because
    # `make_body` returns it as staging metadata, which is the one channel that runs at
    # the right moment.
    # The mock cannot preserve a world across processes; saying so is the difference
    # between a rehearsal and a claim.
    if b1 is None:
        block["resume_world"] = "fresh"
    return {"b4": block}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", default="mock_day", choices=SCENARIO_NAMES)
    parser.add_argument("--backend", default="claude_sdk")
    parser.add_argument("--model", default="claude-opus-5")
    parser.add_argument("--effort", default="medium",
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--day-ticks", type=int, default=mock_day.DAY_TICKS_MOCK,
                        help="the day's length in BodyLoop ticks (§2.1)")
    parser.add_argument("--tick-s", type=float, default=mock_day.TICK_S)
    parser.add_argument("--wall-s", type=float, default=mock_day.WALL_S,
                        help="safety net only; the day ends on the tick clock (§2.1)")
    parser.add_argument("--idle-wake-ticks", type=int, default=day_mod.IDLE_WAKE_TICKS,
                        help="how long a quiet stretch runs before a wake (§2.2)")
    parser.add_argument("--max-cost-usd", type=float, default=day_mod.COST_CAP_USD,
                        help="the day's cap; the ladder below it is §2.7's")
    parser.add_argument("--max-turns", type=int, default=mock_day.MAX_TURNS,
                        help="runaway guard, not a budget (§2.6)")
    parser.add_argument("--tag", default=None, help="recorded in meta.json")
    parser.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--cli-path", default=None)
    parser.add_argument("--quiet", action="store_true", help="verdict and run dir only")
    cont = parser.add_argument_group("continuity — B4 (§3)")
    cont.add_argument("--resume", default=None, metavar="RUN_DIR",
                      help="continue the day in RUN_DIR from its resume.json (§3.3)")
    cont.add_argument("--arm", default="files", choices=("files", "resume"),
                      help="§3.2: 'files' is the registered claim, 'resume' the control")
    cont.add_argument("--snapshot-ticks", type=int,
                      default=day_mod.DAY_SNAPSHOT_TICKS,
                      help="how often resume.json is written (§3.3)")
    cont.add_argument("--autocompact", default=None, metavar="auto|TOKENS",
                      help="§12 R5: the CLI's own --autocompact, passed through. "
                           "Leaving it alone is the registered condition; setting it "
                           "is an experiment change")
    mind = parser.add_argument_group("memory, knowledge and reflection — B6 (§1, §2, §5)")
    mind.add_argument("--tools", default="v1", choices=("v1", "v2"),
                      help="v1 is Phase 1's nineteen verbs and Phase 1's prompt, byte "
                           "for byte; v2 adds §1.4's six and §5.1's three sentences")
    mind.add_argument("--memory", default="none", metavar="fresh|DIR|none",
                      help="§8.5: 'none' keeps nothing (Phase 1's day), 'fresh' starts "
                           "an empty persona directory (D1 and the D2' control), a path "
                           "carries one in (D2)")
    mind.add_argument("--memory-root", default=str(MEMORY_ROOT))
    mind.add_argument("--persona", default=None,
                      help="§1.2's <persona>; defaults to name@shard")
    mind.add_argument("--no-reflect", dest="reflect", action="store_false",
                      help="§2: run the day without L3. An experiment change — a day "
                           "with a memory and no reflection is not D1")
    mind.add_argument("--memory-in-report", dest="memory_in_report",
                      action="store_true",
                      help="PHASE3-IMPL §1.2 (R-B): carry top-k behind the report of a "
                           "tool call that ended badly, at most 8 a day and never the "
                           "same set twice running. An experiment change, off by "
                           "default, pre-registered in RUNS.md before any day ran")
    mind.add_argument("--skills", default="none", metavar="none|LIBRARY.json",
                      help="PHASE3-IMPL §5.3: expose the library's skills as tools. "
                           "'none' is Phase 2's day; a path (or 'library.json') opens "
                           "the index and lets the night before choose the six. A "
                           "skill registered TODAY is refused — the session's tool set "
                           "is fixed when it opens (§5.3)")
    mind.add_argument("--reflect-model", default="claude-opus-5")
    mind.add_argument("--reflect-effort", default="high",
                      choices=["low", "medium", "high", "xhigh", "max"])
    world = parser.add_argument_group("the staged pocket (§7)")
    world.add_argument("--ettins", type=int, default=2)
    world.add_argument("--prey-gap", type=int, default=4)
    world.add_argument("--bandages", type=int, default=100)
    world.add_argument("--seed", type=int, default=20260825)
    shard = parser.add_argument_group("B1 only — the live shard (§8)")
    shard.add_argument("--host", default="127.0.0.1")
    shard.add_argument("--port", type=int, default=2594)
    shard.add_argument("--bridge", dest="cli_path_bridge", default=None,
                       help="the anima-client binary; defaults to the built debug one")
    shard.add_argument("--data-dir", default=None, help="the shard's own .mul/.uop files")
    shard.add_argument("--prey-target", type=int, default=None,
                       help="how many live hostiles the pocket is kept stocked with (§8.2)")
    shard.add_argument("--prey-cycle-s", type=float, default=None,
                       help="the prey watcher's beat (§8.2)")
    args = parser.parse_args(argv)

    # Which day-shaped flags the CALLER actually chose. The mock's defaults and B1's are
    # different numbers for the same knob (200 vs 1200 ticks, 0.2 vs 0.4 seconds), so a
    # default silently applied across scenarios would run the benchmark at the
    # rehearsal's clock and nothing in `meta.json` would say so.
    chosen = set(argv if argv is not None else sys.argv[1:])
    args.day_ticks_set = any(f.startswith("--day-ticks") for f in chosen)
    args.tick_s_set = any(f.startswith("--tick-s") for f in chosen)
    args.wall_s_set = any(f.startswith("--wall-s") for f in chosen)
    if args.prey_target is None:
        args.prey_target = warrior_day.staging.PREY_TARGET
    if args.prey_cycle_s is None:
        args.prey_cycle_s = warrior_day.staging.PREY_CYCLE_S

    # An inherited API key would silently switch billing away from the subscription
    # this project measured its costs on (§9.3).
    os.environ.pop("ANTHROPIC_API_KEY", None)

    state = prior = None
    if args.resume:
        # The SAME directory (C15). `resume.json` is the contract between the process
        # that died and this one, and `meta.json` is what §3.5 rebuilds the pocket
        # from — no third file, and nothing re-staged.
        run_dir = Path(args.resume)
        log = WatchingLogger(run_dir)
        state = resume_mod.read_resume(run_dir)
        prior = log.read_meta()
        scenario, b1 = restart_scenario(args, log, state, prior)
    else:
        log = WatchingLogger.create(args.runs_root, args.scenario)
        scenario, b1 = build_scenario(args.scenario, args, log.run_dir)
    backend = build_backend(args, state)
    Narrating.quiet = args.quiet

    # §5.1 and §1.5, in this order: the store first because the prompt and the tool set
    # are chosen with it in hand, and both before anything is printed, so the header
    # says which of §8.5's three arms this day is.
    store, memory_note = open_memory(args, log, scenario_name=scenario.name)
    tools, mind_prompt, tools_note = condition_tools(args, store)
    tools, skills_block = condition_skills(args, tools, scenario.name)
    log.meta({"skills": skills_block})
    if mind_prompt is not None:
        scenario = dataclasses.replace(scenario, system_prompt_template=mind_prompt)
    deeds = open_deeds(args, store, log, state)
    reflector = open_reflector(args, store, log)
    if store is not None:
        # §12 R11: the condition is ASSERTED before the model runs, the way `baseline`
        # asserts the pack. "D1 started empty" is a claim about a directory, and the
        # only moment it can honestly be made is this one.
        opening_stat = store.stat()
        log.meta({"memory": {"enabled": True, "arm": args.memory,
                             "home": str(store.root), "persona": store.persona,
                             "at_start": opening_stat, "note": memory_note}})
    else:
        log.meta({"memory": {"enabled": False, "arm": "none"}})

    print(f"=== {scenario.name} · {backend.name} {args.model} effort={args.effort} "
          f"· day_ticks={scenario.day_ticks} tick_s={scenario.tick_s:g} "
          f"idle={args.idle_wake_ticks} cap=${backend.max_budget_usd:g}"
          f"{' · tag=' + args.tag if args.tag else ''}", flush=True)
    print(f"goal: {scenario.goal}", flush=True)
    print(f"tools: {len(tools)} ({args.tools}"
          f"{' + ' + str(len(skills_block.get('exposed') or ())) + ' skills' if skills_block.get('enabled') else ''})",
          flush=True)
    for sentence in skills_block.get("refused") or ():
        print(f"  ! {sentence}", flush=True)
    if store is None:
        print("memory: none · reflect: off", flush=True)
    else:
        print(f"memory: {store.root} · {opening_stat['files']} files "
              f"{opening_stat['bytes']}B {opening_stat['lessons']} lessons "
              f"· sha {opening_stat['sha256'][:12]}"
              f" · reflect: {'on' if reflector is not None else 'off'}", flush=True)
    for note in (memory_note, tools_note):
        if note:
            print(f"  ! {note}", flush=True)
    if state is not None:
        print(f"resume: arm={args.arm} seg={state.seg + 1} "
              f"tick {state.ticks_done}/{state.day_ticks} "
              f"({state.ticks_left} left) · spent ${state.spent_usd:.4f}"
              f"{' (a response was unbilled)' if state.spent_unaccounted else ''} "
              f"· deaths {len(state.deaths)} kills {state.kills} "
              f"banked {state.banked}", flush=True)
        print(f"goal in flight: {state.goal_current!r}", flush=True)

    t0 = time.time()
    run = day_mod.run(scenario, backend, log=log, tools=tools, tag=args.tag,
                      idle_wake_ticks=args.idle_wake_ticks,
                      controller_cls=Narrating,
                      on_tool_call=make_printer(args.quiet),
                      reflexes=None if b1 is None else b1.reflexes,
                      attach=None if b1 is None else b1.attach,
                      confirm=None if b1 is None else b1.confirm,
                      resume=state, snapshot_ticks=args.snapshot_ticks,
                      seg=0 if state is None else int(state.seg) + 1,
                      memory=store, deeds=deeds, reflect=reflector,
                      memory_in_report=bool(getattr(args, "memory_in_report", False)),
                      precheck=make_precheck(state, store, b1, Path(log.run_dir),
                                             expect_bridge=b1 is not None),
                      extra_meta=_restart_meta(args, state, b1))
    wall = time.time() - t0
    if store is not None:
        from anima_agent.memory.deeds import set_active as set_active_deeds
        from anima_agent.memory.store import set_active
        set_active(None)
        set_active_deeds(None)

    verdict, result, day = run.verdict, run.result, run.day
    usage = result.usage or {}
    print()
    if not run.baseline.passed:
        # D15: on a restart this is a READING and not a refusal, and the line has to say
        # so — "FIXTURE FAILED" next to a day that went on to run is how a reader
        # concludes the wrong thing from a correct record.
        if state is not None:
            print(f"pack at the restart: {run.baseline.reason} "
                  f"(a reading, not a gate — restart_check is the gate)")
        else:
            print(f"FIXTURE FAILED before the model ran: {run.baseline.reason}")
    if "verdict" not in run.meta:
        # D14. `day.run` returns early on a staging failure and never reaches
        # `_finish_day`, so there is no verdict to print. Saying so beats a `KeyError`
        # on top of the message that already explained what went wrong.
        print(f"no verdict: the day stopped at {result.stop!r} before it was judged")
        print(f"run dir: {run.log.run_dir}")
        return 1
    passed = run.meta["verdict"]["b1_passed"]
    print(f"verdict: {'PASS' if passed else 'FAIL'}  "
          f"deaths={day.get('deaths')} banked={verdict.banked} "
          f"(running max {run.running_max}) carried={verdict.carried} "
          f"kills={day.get('kills')} looted={day.get('looted_gold')}")
    print(f"stop={result.stop}  ticks={day.get('ticks')}/{day.get('day_ticks')}  "
          f"wakes={result.wakes}  turns={result.turns}  "
          f"tool_calls={result.tool_calls}  wall={wall:.1f}s")
    print(f"cost: ${day.get('spent_usd', 0):.4f}  "
          f"context_max={day.get('context_tokens_max')} tokens "
          f"({day.get('context_pct_max', 0):.0f}%)  "
          f"compactions={day.get('compactions')}")
    print(f"usage: in={usage.get('input_tokens')} out={usage.get('output_tokens')} "
          f"cache_read={usage.get('cache_read_input_tokens')} "
          f"cache_create={usage.get('cache_creation_input_tokens')}")
    reflect_meta = run.meta.get("reflect") or {}
    if reflect_meta.get("enabled"):
        print(f"reflect: fired={reflect_meta.get('fired')} "
              f"skipped={reflect_meta.get('skipped')} "
              f"errors={reflect_meta.get('errors')} "
              f"fallbacks={reflect_meta.get('fallbacks')} "
              f"written={reflect_meta.get('written')} "
              f"(lessons {reflect_meta.get('lessons_written')}) "
              f"· ${reflect_meta.get('cost_usd', 0):.4f} "
              f"· waited {reflect_meta.get('waited_s')}s joined={reflect_meta.get('joined')}")
        if reflect_meta.get("fallbacks"):
            print("  ! check (m): a lesson this day was written by the fallback, "
                  "not by the model")
    mem_meta = run.meta.get("memory") or {}
    if mem_meta.get("enabled"):
        start, end = mem_meta.get("at_start") or {}, mem_meta.get("at_end") or {}
        print(f"memory: {start.get('files')}→{end.get('files')} files · "
              f"{start.get('bytes')}→{end.get('bytes')} B · "
              f"{start.get('lessons')}→{end.get('lessons')} lessons · "
              f"errors={mem_meta.get('errors')}")
    if day.get("reflex_fired"):
        print("reflexes: " + " · ".join(
            f"{name} ×{n} ({day['reflex_held_ticks'].get(name, 0)} ticks)"
            for name, n in day["reflex_fired"].items()))
    alarms = day.get("watcher_alarms") or []
    if alarms:
        print(f"watchers: {len(alarms)} alarm(s)")
        for entry in alarms[:10]:
            print(f"  t{entry['tick']} {entry['line']}")
    if b1 is not None:
        # §8.4's second and third legs. `day_mod.run` took the reading itself — it is the
        # only place that still has the body logged in and the day's GM open — and put it
        # in `meta.json`; this writes the same dict out beside it so a reader (and
        # `scripts/classify.py`) can find it without parsing the whole record.
        judge2 = run.meta.get("judge2") or {}
        (Path(run.log.run_dir) / "judge2.json").write_text(
            json.dumps(judge2, indent=2), encoding="utf-8")
        print(f"judge2: GM box={judge2.get('banked_gm')} pack={judge2.get('carried_gm')}"
              f"  vs obs box={judge2.get('banked_obs')} "
              f"pack={judge2.get('carried_obs')}"
              + (f"  ** DISAGREEMENT: {judge2['disagreement']} **"
                 if judge2.get("disagreement")
                 else ("  (agree)" if judge2.get("read")
                       else f"  ** UNREADABLE: {judge2.get('reason')} **")))
        prey = {k: v for k, v in run.meta.items() if k.startswith("prey_")}
        if prey:
            print("prey: " + " ".join(f"{k[5:]}={v}" for k, v in sorted(prey.items())
                                      if k != "prey_errors"))
        for err in run.meta.get("prey_errors") or []:
            print(f"  ! prey watcher: {err}")
        print(f"gm commands: {run.meta.get('gm_commands')} "
              f"(gm_commands.jsonl — every one, with its tick)")
    if day.get("events_dropped"):
        print(f"events_dropped: {day['events_dropped']}  (a subscriber fell behind)")
    limits = (result.backend or {}).get("rate_limit_events") or []
    if limits:
        print(f"rate_limit_events: {json.dumps(limits)[:400]}")
    subtypes = (result.backend or {}).get("response_subtypes") or []
    if subtypes:
        # §2.6: `error_max_turns` here and nowhere else is what settles whether the
        # SDK counts turns per query or per session.
        print(f"response_subtypes: {json.dumps(subtypes)[:400]}")
    print(f"run dir: {run.log.run_dir}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

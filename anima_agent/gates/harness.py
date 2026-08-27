"""The live day a gate rides on, built once and shared by the three of them.

Everything here is `scripts/run_day.py`'s warrior path with four things changed, and
each of the four is a consequence of "a gate is not a benchmark" (§8.1):

1. **`runs/gate-<name>-*`**, so no gate directory can ever be globbed up by a `b7-*` or
   `b1-*` reader;
2. **`--prey-target 0`.** Two reasons and the second is the load-bearing one. A gate
   measures one reflex, and an ettin chewing on the character while `recover_death` runs
   is a second cause for the same observation. But also: `PreyWatcher` and the forcing
   thread would otherwise drive the SAME GM bridge from two threads, and `GmControl` has
   no lock. With a target of 0 the watcher never reaches its GM at all (it only touches
   it inside `range(max(0, target - near))`), so the gate's GM session has one user;
3. **a short day** — 300 ticks. Long enough that the model is dressed and doing
   something when the state is forced, short enough that four gates cost about one
   benchmark day;
4. **`--memory none`.** A gate writes no lessons, because a lesson written by a day the
   GM interfered with would be read by a benchmark day that the GM did not.

The model is real and the shard is real. A reflex that fires in an empty room has not
been shown to fire in a day that is happening — `SurviveReflex` fired live exactly once
in five days and it fired mid-fight, which is the only place it could have.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:  # a gate is run as a script
    sys.path.insert(0, str(REPO_ROOT))

from anima_agent.controller import day as day_mod  # noqa: E402
from anima_agent.controller.episode import WatchingLogger  # noqa: E402
from anima_agent.gates.forced import Forcer, GateResult, run_gate  # noqa: E402
from anima_agent.scenarios import warrior_day  # noqa: E402
from anima_agent.staging import warrior as staging  # noqa: E402
from anima_agent.tools.v2 import TOOLS_V2  # noqa: E402

#: §8.1's day. Not `DAY_TICKS` — see the module docstring's point 3.
GATE_DAY_TICKS = 300

#: The tick the state is forced at. Late enough that B1's five days had the plate on
#: (~150) and the model is in the middle of something; early enough that a
#: `recover_death` walking to a healer still has most of the day to finish in.
GATE_AT_TICK = 170

#: A gate's cap. A 300-tick day costs about $0.80; this is the runaway guard, not a
#: budget, and it is the same distinction `--max-turns` carries.
GATE_COST_CAP_USD = 3.0

#: What a gate's model is told to do. Deliberately the ordinary day goal: a prompt that
#: mentioned dying, poison or the bridge would make the gate a test of instruction
#: following, which is the same refusal B6 made of "tell the model to call `recall`"
#: and B7 makes of "tell the model about skills" (§7.1).
GATE_GOAL = ("Gear up in plate and katana, then hunt nearby creatures for loot and "
             "bank the gold.")


def build_backend(*, model: str, effort: str, cli_path: str | None,
                  max_budget_usd: float) -> Any:
    from anima_agent.llm.claude_sdk import ClaudeSdkBackend

    return ClaudeSdkBackend(model=model, effort=effort, cli_path=cli_path,
                            max_budget_usd=max_budget_usd)


def run_gate_day(
    *,
    name: str,
    reflex_name: str,
    make_forcer: Callable[[Any, Any, dict], Forcer],
    args: Any,
) -> GateResult:
    """Stage a pocket, live a short day in it, force one state, judge one predicate.

    `make_forcer(loop, keeper, meta) -> Forcer` is the only thing the three gates differ
    by. It is handed the loop (to read snapshots off), the `WorldKeeper` (whose `.gm` is
    the day's guarded session, and whose `.gm.gm` is the raw one a gate re-wraps through
    `GuardedGm.for_gate`), and the staging meta (for the character's serial).
    """
    log = WatchingLogger.create(args.runs_root, f"gate-{name}")
    print(f"gate: {name}   run dir: {log.run_dir}", flush=True)

    b1 = warrior_day.B1(
        run_dir=log.run_dir,
        host=args.host, port=args.port, bridge=args.bridge, data_dir=args.data_dir,
        day_ticks=args.day_ticks, tick_s=warrior_day.TICK_S,
        wall_s=warrior_day.WALL_S, max_turns=args.max_turns,
        prey_target=0,  # see the module docstring, point 2
    )
    scenario = b1.scenario
    import dataclasses
    scenario = dataclasses.replace(scenario, goal=GATE_GOAL,
                                   day_ticks=args.day_ticks)

    holder: dict[str, Any] = {"forcer": None, "loop": None}
    inner_attach = b1.attach

    def attach(loop: Any, controller: Any) -> Any:
        keeper = inner_attach(loop, controller)
        holder["loop"] = loop
        meta = dict(getattr(b1.scene, "meta", {}) or {})
        try:
            forcer = make_forcer(loop, keeper, meta)
        except Exception as exc:  # noqa: BLE001 - a gate that cannot arm is a finding
            print(f"gate {name}: could not arm — {type(exc).__name__}: {exc}", flush=True)
            holder["arm_error"] = f"{type(exc).__name__}: {exc}"
            return keeper
        holder["forcer"] = forcer
        forcer.start()
        return keeper

    b1.attach = attach  # noqa: SLF001 - the one seam a gate needs, same as a restart's

    backend = build_backend(model=args.model, effort=args.effort,
                            cli_path=args.cli_path,
                            max_budget_usd=args.max_cost_usd)

    log.meta({"gate": {"name": name, "reflex": reflex_name,
                       "at_tick": args.at_tick, "day_ticks": args.day_ticks,
                       "counts_toward_no_pass_line": True}})

    t0 = time.time()
    run = day_mod.run(scenario, backend, log=log, tools=TOOLS_V2,
                      tag=f"gate-{name}", idle_wake_ticks=args.idle_wake_ticks,
                      reflexes=b1.reflexes, attach=b1.attach, confirm=b1.confirm,
                      memory=None, deeds=None, reflect=None)
    wall = time.time() - t0

    forcer: Forcer | None = holder.get("forcer")
    if forcer is None:
        result = GateResult(gate=name)
        result.reason = holder.get("arm_error") or (
            "the gate never armed — `attach` did not run, which means staging failed "
            "before the day started")
        result.day = {"wall_s": round(wall, 2)}
        result.write(log.run_dir)
        return result

    result = forcer.close()
    loop = holder["loop"]
    result = run_gate(result, loop=loop, day_meta=run.day, reflex_name=reflex_name,
                      run_dir=log.run_dir)
    _print_verdict(result, wall)
    return result


def _print_verdict(result: GateResult, wall: float) -> None:
    mark = "PASS" if result.passed else "FAIL"
    print(f"\n{mark}  gate {result.gate}  ({wall:.0f}s wall)", flush=True)
    print(f"  forced at tick {result.forced_at_tick} (ok={result.forced_ok})", flush=True)
    print(f"  {result.gate} fired {result.reflex_fired}x; "
          f"predicate at tick {result.fired_at_tick} "
          f"after {result.settle_s}s", flush=True)
    if result.reason:
        print(f"  reason: {result.reason}", flush=True)
    print(f"  gate.json: {Path(result.run_dir) / 'gate.json'}", flush=True)


def gate_gm(keeper: Any, meta: dict) -> Any:
    """The gate's own `GuardedGm` over the day's raw session (§12 R6).

    The SESSION is shared — one GM account, and a second login would kick the first —
    but the WRAPPER is not: `GuardedGm.for_gate` carries a disjoint command list and
    stamps `phase: "gate"` on everything it writes, so `gm_commands.jsonl` says which
    of the two issued each row even though both went down the same socket.
    """
    day_gm = getattr(keeper, "gm", None)
    if day_gm is None:
        raise RuntimeError("the day's GM never opened; there is nothing to force with")
    # Taken off the guarded GM rather than off `meta`, and the difference is not
    # cosmetic: `meta["player_serial"]` is the hex STRING the run record shows a human
    # (`staging/warrior.py:474`), and the serial a `[` command needs is the int the
    # scene already holds. Two spellings of one number is exactly the drift a gate
    # cannot afford — a `[Kill` aimed at the wrong serial kills something else.
    serial = int(getattr(day_gm, "player_serial", 0) or 0)
    if not serial:
        raise RuntimeError(
            f"no player serial on the day's GM (staging meta said "
            f"{meta.get('player_serial')!r})")
    return staging.GuardedGm.for_gate(day_gm.gm, day_gm.journal, player_serial=serial)


def common_args(parser: Any) -> Any:
    parser.add_argument("--model", default="claude-opus-5")
    parser.add_argument("--effort", default="medium",
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--cli-path", default=None)
    parser.add_argument("--runs-root", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--day-ticks", type=int, default=GATE_DAY_TICKS)
    parser.add_argument("--at-tick", type=int, default=GATE_AT_TICK)
    parser.add_argument("--idle-wake-ticks", type=int, default=56)
    parser.add_argument("--max-turns", type=int, default=40)
    parser.add_argument("--max-cost-usd", type=float, default=GATE_COST_CAP_USD)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=2594)
    parser.add_argument("--bridge", default=None)
    parser.add_argument("--data-dir", default=None)
    return parser


def report(result: GateResult) -> int:
    print(json.dumps({"gate": result.gate, "passed": result.passed,
                      "reason": result.reason,
                      "reflex_fired": result.reflex_fired}, indent=2), flush=True)
    return 0 if result.passed else 1

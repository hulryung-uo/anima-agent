"""run_episode — one scenario, one model, one verdict (POC-IMPL §9.3, §9.4, §10.1).

The controller owns the order of operations, and the order is the point. Three of
these steps exist because getting them wrong produces a result that *looks* like a
model failure and is not:

**The baseline is asserted before the model gets a turn.** A world that starts with
the gold already banked, or with none to bank, cannot be failed — so a run that starts
there is `fixture_failed` and the model is never called at all (§10.1). anima2's own
gates had no such assertion, and the cost was a day spent reading a shard tape.

**The verdict is taken on every exit path, after the stream is drained.** Timeout,
max_turns, error, a dead body: all of them still get judged, because "did the gold end
up in the box" is a question about the world and not about how the conversation ended.
The loop keeps observing while idle, so the snapshot is fresh whenever we ask (§4).

**The running maximum is recorded next to the final verdict.** A value that went up and
came back down is a bounce; the same shape with a bridge restart in between is a
transport problem to re-run rather than a model failure (§10.1). The final number alone
cannot tell those apart, so both are written down.

Everything the run needs to be read back later — the prompt, the schemas, the vendored
SHA, the usage — lands in `meta.json` and the two jsonl files. Nothing is re-derived at
read time, because a number that has to be recomputed from a checkout that has moved on
is not evidence.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..body.loop import BodyLoop
from ..body.sensed import SensedBody
from ..judge import Verdict
from ..llm.backend import Backend, EpisodeResult
from ..runlog import RunLogger
from ..scenarios.base import Scenario
from ..tools.runner import ToolRunner
from ..tools.v0 import TOOLS_V0, make_report_fn

REPO_ROOT = Path(__file__).resolve().parents[2]
VENDORED_JSON = REPO_ROOT / "anima_agent" / "anima2" / "VENDORED.json"

#: How long `loop.stop` waits for the body thread. Generous: the alternative to
#: waiting is leaving a bridge subprocess behind.
STOP_TIMEOUT_S = 10.0


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tools_json(tools) -> str:
    """The tool schemas as they are written to `tools.json` — and hashed.

    One function so the file and the hash cannot disagree: a `tools_sha` that does not
    describe the bytes next to it in the run directory would be worse than no hash.
    """
    return json.dumps(
        [
            {
                "name": s.name,
                "description": s.description,
                "input_schema": s.input_schema,
                "read_only": s.read_only,
            }
            for s in tools
        ],
        indent=2,
        sort_keys=True,
    )


def anima2_sha() -> str | None:
    """The vendored anima2 commit, read from the manifest rather than from git.

    The checkout moves; the manifest records what this tree was actually built from.
    """
    try:
        return json.loads(VENDORED_JSON.read_text(encoding="utf-8")).get("anima2_sha")
    except (OSError, json.JSONDecodeError):  # pragma: no cover - defensive
        return None


class WatchingLogger(RunLogger):
    """A `RunLogger` that also tells somebody, live, what it just wrote.

    `scripts/run.py` prints a line per tool call while the episode is running, and the
    only place that knows a call finished is the write. Counting turns here too is what
    lets that line carry a turn number: the backend flushes a turn when the NEXT one
    starts, so the turn in flight is always `turns_written + 1`.
    """

    def __init__(
        self,
        run_dir: str | Path,
        on_tool_call: Callable[[dict, int], None] | None = None,
    ) -> None:
        super().__init__(run_dir)
        self.on_tool_call = on_tool_call
        self.turns_written = 0

    def turn(self, record: dict[str, Any]) -> dict[str, Any]:
        row = super().turn(record)
        self.turns_written += 1
        return row

    def tool_call(self, record: dict[str, Any]) -> dict[str, Any]:
        row = super().tool_call(record)
        if self.on_tool_call is not None:
            try:
                self.on_tool_call(row, self.turns_written + 1)
            except Exception:  # a printer must never break an episode
                pass
        return row


@dataclass
class EpisodeRun:
    """Everything one episode produced, for a caller that wants more than the verdict."""

    result: EpisodeResult
    verdict: Verdict
    baseline: Verdict
    running_max: int
    log: RunLogger
    meta: dict


def run_episode(
    scenario: Scenario,
    backend: Backend,
    *,
    log: RunLogger | None = None,
    runs_root: str | Path = "runs",
    tools=TOOLS_V0,
    tag: str | None = None,
    extra_meta: dict | None = None,
    on_tool_call: Callable[[dict, int, Verdict], None] | None = None,
) -> tuple[EpisodeResult, Verdict]:
    """Run one episode and return `(EpisodeResult, Verdict)`.

    `run()` below returns the same thing plus the run directory and the baseline, for
    callers (like `scripts/run.py`) that want to print more than a pass/fail.
    """
    episode = run(scenario, backend, log=log, runs_root=runs_root, tools=tools,
                  tag=tag, extra_meta=extra_meta, on_tool_call=on_tool_call)
    return episode.result, episode.verdict


def run(
    scenario: Scenario,
    backend: Backend,
    *,
    log: RunLogger | None = None,
    runs_root: str | Path = "runs",
    tools=TOOLS_V0,
    tag: str | None = None,
    extra_meta: dict | None = None,
    on_tool_call: Callable[[dict, int, Verdict], None] | None = None,
) -> EpisodeRun:
    log = log or WatchingLogger.create(runs_root, scenario.name)
    started = time.time()
    meta: dict[str, Any] = {
        "scenario": scenario.name,
        "goal": scenario.goal,
        "tag": tag,
        "min_gold": scenario.min_gold,
        "expected_gold": scenario.expected_gold,
        "max_turns": scenario.max_turns,
        "wall_s": scenario.wall_s,
        "tick_s": scenario.tick_s,
        "anima2_sha": anima2_sha(),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
        **(scenario.meta or {}),
        **(extra_meta or {}),
    }

    try:
        body, staged_meta = _make_body(scenario)
    except Exception as exc:
        # Staging a live shard can fail in a dozen ways and none of them are the
        # model's: a login the server refused, a `[Set X Y Z` from too far away, a
        # bridge with no map data. §10.1 files all of it as `fixture_failed`, and the
        # model is never called (§10.3).
        meta["staging_error"] = f"{type(exc).__name__}: {exc}"
        log.meta({**meta, "stop": "fixture_failed",
                  "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "wall_elapsed_s": round(time.time() - started, 2)})
        failed = Verdict(passed=False, banked=0, carried=0, box=None,
                         reason=meta["staging_error"])
        return EpisodeRun(
            result=EpisodeResult(turns=0, tool_calls=0, stop="fixture_failed"),
            verdict=failed, baseline=failed, running_max=0, log=log,
            meta=log.read_meta())
    meta.update(staged_meta)

    sensed = SensedBody(body, tick_s=scenario.tick_s)
    loop = BodyLoop(sensed, tick_s=scenario.tick_s)

    if on_tool_call is not None and isinstance(log, WatchingLogger):
        # The verdict is re-taken here rather than read off the row: the row carries
        # `banked` only, and a live line that showed the deposit without the pack is
        # half the story (§10.1 scores both).
        log.on_tool_call = lambda row, turn: on_tool_call(
            row, turn, scenario.verdict(loop.snapshot().obs))

    try:
        loop.start()
        loop.wait_ready(STOP_TIMEOUT_S)
        snapshot = loop.snapshot()

        baseline = scenario.baseline(snapshot.obs)
        if not baseline.passed:
            # The model is never called. §10.1: a broken fixture is not a model
            # failure, and counting it as one is how a project talks itself out of a
            # result it actually earned.
            return _finish(
                loop, log, meta, started,
                result=EpisodeResult(turns=0, tool_calls=0, stop="fixture_failed"),
                verdict=scenario.verdict(snapshot.obs),
                baseline=baseline,
                body=body,
            )

        system = scenario.system_prompt(snapshot.player_serial)
        schemas = tools_json(tools)
        log.write_text("system_prompt.txt", system)
        log.write_text("tools.json", schemas)
        meta.update({
            "system_prompt_sha": _sha256(system),
            "tools_sha": _sha256(schemas),
            "tool_count": len(tools),
            # A run with a tool withheld is a different experiment (the popup probe
            # withholds `say`), and `tools_sha` alone will not tell a reader which one
            # this was without the schemas in front of them.
            "tool_names": [s.name for s in tools],
        })

        runner = ToolRunner(loop, tools, log, scenario.verdict, make_report_fn(loop))
        # Redundant while the runner is built from the same list — and deliberately so.
        # `tools` is what the backend turns into `allowed_tools` and what the init
        # assertion demands back; saying it once more here means the dispatch gate can
        # never be the one part of the harness that disagrees about the subset.
        runner.set_exposed([s.name for s in tools])
        result = backend.run_episode(
            system=system,
            goal=scenario.goal,
            tools=tools,
            runner=runner,
            max_turns=scenario.max_turns,
            wall_s=scenario.wall_s,
            log=log,
        )
        # The backend has already drained the stream, so the world has stopped moving
        # in response to anything the model did. Judge it now, whatever `stop` says.
        verdict = scenario.verdict(loop.snapshot().obs)
        if loop.dead and result.stop in ("done", "max_turns"):
            # A body that died mid-episode makes any "done" meaningless; say so rather
            # than letting the run be filed as a model result.
            result.stop = "body_error"
        return _finish(loop, log, meta, started, result=result, verdict=verdict,
                       baseline=baseline, body=body)
    finally:
        loop.stop(STOP_TIMEOUT_S)
        log.close()


def _make_body(scenario: Scenario) -> tuple[Any, dict]:
    """`make_body()` may return a body, or a body and what making it discovered.

    Scenario M's world is a literal, so there is nothing to learn from building it.
    Staging a shard learns the account it created, where the banker actually settled and
    which data directory the bridge read — facts that do not exist until it has run and
    that the run record is useless without (§9.4).
    """
    made = scenario.make_body()
    if isinstance(made, tuple) and len(made) == 2:
        body, extra = made
        return body, dict(extra or {})
    return made, {}


def _finish(
    loop: BodyLoop,
    log: RunLogger,
    meta: dict,
    started: float,
    *,
    result: EpisodeResult,
    verdict: Verdict,
    baseline: Verdict,
    body: Any,
) -> EpisodeRun:
    """Write meta.json and hand back everything the caller might want to print."""
    rows = log.read_jsonl("tool_calls.jsonl")
    banked = [r.get("judge_value_after") for r in rows]
    running_max = max([v for v in banked if isinstance(v, int)] + [verdict.banked])

    meta.update({
        "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_elapsed_s": round(time.time() - started, 2),
        "stop": result.stop,
        "turns": result.turns,
        "tool_calls": result.tool_calls,
        "logged_tool_calls": len(rows),
        "usage": result.usage,
        "backend": result.backend,
        "rate_limit_events": (result.backend or {}).get("rate_limit_events", []),
        "baseline": {"passed": baseline.passed, "carried": baseline.carried,
                     "banked": baseline.banked, "reason": baseline.reason},
        "verdict": {
            "passed": verdict.passed,
            "banked": verdict.banked,
            "carried": verdict.carried,
            "box": f"0x{verdict.box:08X}" if verdict.box is not None else None,
            "reason": verdict.reason,
            # §10.1: the final number cannot distinguish "never got there" from "got
            # there and bounced". This one can.
            "running_max_banked": running_max,
        },
        # Counted for checklist (e): a value that fell WITH a restart is transport,
        # without one it is a bounce.
        "bridge_restarts": int(getattr(body, "restart_count", 0) or 0),
        "loop_dead": bool(loop.dead),
        "loop_error": loop.last_error,
    })
    log.meta(meta)
    return EpisodeRun(result=result, verdict=verdict, baseline=baseline,
                      running_max=running_max, log=log, meta=log.read_meta())

"""ToolRunner — the single serialized path from any backend into the body.

POC-IMPL §9.1/§9.4. Every tool call goes through :meth:`dispatch`, which owns the
``tool_call_idx`` counter, serializes with a lock (the model may put two tools in
one message), captures ``obs_before``/``report_before`` *before* the tool runs,
runs the judge after, renders the situation report exactly once, attaches it to
the result text and writes the ``tool_calls.jsonl`` row.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Iterable, Sequence
from typing import Any, Callable

import jsonschema

from ..body.protocols import LoopDead, LoopLike, Outcome
from .spec import ToolResult, ToolSpec

# POC-IMPL §6: only these observation keys are logged / rendered. terrain and
# skills are deliberately excluded (terrain is rendered as the ASCII map instead).
OBS_BEFORE_KEYS: tuple[str, ...] = (
    "player",
    "mobiles",
    "items",
    "new_journal",
    "pending_target",
    "gumps",
    "popup",
)


def _jsonable(value: Any) -> Any:
    """Best-effort conversion for logging. Never raises."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _jsonable(to_dict())
        except Exception:  # pragma: no cover - defensive
            pass
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    return repr(value)


def _obs_dict(obs: Any) -> dict[str, Any] | None:
    """Whitelisted view of an Observation for the log row."""
    if obs is None:
        return None
    raw = _jsonable(obs)
    if not isinstance(raw, dict):
        return {"repr": raw}
    return {k: raw[k] for k in OBS_BEFORE_KEYS if k in raw}


def _journal_since(before: Sequence[Any], after: Sequence[Any]) -> list[Any]:
    """Journal entries that appeared while the tool ran.

    Compares by the (t, entry) timestamps the sensed ring carries, so an eviction
    from the ring cannot make us replay old lines.
    """
    if not after:
        return []
    last_t = before[-1][0] if before and isinstance(before[-1], tuple) else None
    out = []
    for item in after:
        if isinstance(item, tuple) and len(item) == 2:
            t, entry = item
            if last_t is None or t > last_t:
                out.append(_jsonable(entry))
        else:
            out.append(_jsonable(item))
    if last_t is None and before:
        # Journal entries are not timestamped tuples; fall back to a suffix diff.
        out = out[len(before) :]
    return out


class ToolRunner:
    """Dispatches tool calls one at a time and records each one."""

    def __init__(
        self,
        loop: LoopLike,
        tools: Iterable[ToolSpec],
        log: Any = None,
        judge: Callable[[Any], Any] | None = None,
        report_fn: Callable[[Any], str] | None = None,
    ) -> None:
        self.loop = loop
        self.tools: dict[str, ToolSpec] = {s.name: s for s in tools}
        self.log = log
        self.judge = judge
        self.report_fn = report_fn
        self.last_report_text: str | None = None
        self.tool_call_idx = 0
        # Dispatches that actually reached spec.run. The SDK rejects bad schemas
        # before the handler, so a backend compares this to tell a real call from
        # a rejection it must supplement itself (POC-IMPL §9.3).
        self.executed = 0
        self._exposed: set[str] | None = None
        #: Set once the run is over and no tool may change the world again (§2.3).
        #: Not the same as an empty exposure set: this one has a SENTENCE, because the
        #: model reads the refusal and "Tool 'attack' not found" would be a lie about
        #: why. A day's last message is sent and not waited for, and anything the model
        #: does after the clock ran out must not reach the body — otherwise the verdict
        #: is taken on a world the benchmark did not pay for (measured on run d-m2,
        #: where a `drop_into` landed 334 gold three ticks past the end of the day).
        self._closed_reason: str | None = None
        self._lock = threading.Lock()

    # -- exposure gate (PLAN §13.4: staged tool unlocking; the PoC exposes all) --

    def set_exposed(self, names: Iterable[str] | None) -> None:
        """Restrict which tools ``dispatch`` will accept. ``None`` exposes all."""
        self._exposed = None if names is None else set(names)

    @property
    def exposed_names(self) -> list[str]:
        names = self.tools.keys() if self._exposed is None else self._exposed
        return [n for n in self.tools if n in names]

    def exposed_specs(self) -> list[ToolSpec]:
        return [self.tools[n] for n in self.exposed_names]

    # -- dispatch ------------------------------------------------------------

    def close(self, reason: str) -> None:
        """Refuse every further tool call, with `reason` as the answer. Idempotent."""
        self._closed_reason = reason

    def dispatch(self, name: str, args: dict[str, Any] | None) -> ToolResult:
        args = dict(args or {})
        if self._closed_reason is not None:
            # `refused`, not an error: the world said no, the harness did not break
            # (§7). The row is still written — a call made after the end of the day is
            # a fact about the run.
            with self._lock:
                idx = self.tool_call_idx
                self.tool_call_idx += 1
                # D9. `executed` is not "a tool ran", it is "this runner has already
                # written the row for the call the backend is about to see a result
                # for". `llm/claude_sdk.py:_on_tool_result` reads exactly that, and a
                # row written here without the counter moving made the backend conclude
                # the SDK had rejected the input before any handler ran — so it wrote a
                # SECOND row, `schema_rejected`, for the same `tool_use_id`.
                self.executed += 1
                self._log_row(
                    tool_call_idx=idx, tool_name=name, tool_input=args,
                    obs_before=None, report_before=self.last_report_text,
                    result_text=self._closed_reason, ok=True, outcome_kind="refused",
                    judge_value_after=None, judge_passed_after=None,
                    duration_ms=0, journal_during=[])
            return ToolResult(ok=True, text=self._closed_reason,
                              outcome=Outcome("refused", self._closed_reason))
        spec = self.tools.get(name)
        if spec is None or name not in self.exposed_names:
            # Same phrasing the SDK uses for an unknown tool, so both paths match.
            return self._reject(name, args, f"Tool '{name}' not found")

        try:
            jsonschema.validate(instance=args, schema=spec.input_schema)
        except jsonschema.ValidationError as e:
            # Same phrasing as claude_agent_sdk's pre-handler validation, so an
            # OpenAI-path rejection and an SDK-path rejection are one row shape.
            return self._reject(name, args, f"Input validation error: {e.message}")

        with self._lock:
            return self._run_locked(spec, args)

    def _run_locked(self, spec: ToolSpec, args: dict[str, Any]) -> ToolResult:
        from .spec import ToolCtx

        idx = self.tool_call_idx
        self.tool_call_idx += 1
        self.executed += 1

        snap_before = self.loop.snapshot()
        obs_before = _obs_dict(getattr(snap_before, "obs", None))
        report_before = self.last_report_text
        journal_before = tuple(getattr(snap_before, "journal", ()) or ())

        ctx = ToolCtx(
            loop=self.loop,
            sensed_snapshot_fn=self.loop.snapshot,
            report_fn=self.report_fn or (lambda _snap: ""),
            log=self.log,
            judge=self.judge,
        )

        t0 = time.time()
        try:
            result = spec.run(ctx, args)
        except LoopDead as e:
            result = ToolResult(
                ok=False,
                text=f"body_error: {e}",
                outcome=Outcome("body_error", str(e)),
            )
        except Exception as e:  # body/tool blew up: report it, do not kill the run
            result = ToolResult(
                ok=False,
                text=f"body_error: {type(e).__name__}: {e}",
                outcome=Outcome("body_error", f"{type(e).__name__}: {e}"),
            )
        duration_ms = int((time.time() - t0) * 1000)

        snap_after = self.loop.snapshot()
        judge_value, judge_passed = self._judge(getattr(snap_after, "obs", None))
        journal_during = _journal_since(journal_before, tuple(getattr(snap_after, "journal", ()) or ()))

        # Render exactly once and attach; the log reuses this string, never re-renders.
        report_text = None
        if self.report_fn is not None:
            report_text = self.report_fn(snap_after)
            if report_text:
                self.last_report_text = report_text
                result.text = f"{result.text}\n\n{report_text}" if result.text else report_text

        outcome_kind = result.outcome.kind if result.outcome is not None else None
        self._log_row(
            tool_call_idx=idx,
            tool_name=spec.name,
            tool_input=args,
            obs_before=obs_before,
            report_before=report_before,
            result_text=result.text,
            ok=result.ok,
            outcome_kind=outcome_kind,
            judge_value_after=judge_value,
            judge_passed_after=judge_passed,
            duration_ms=duration_ms,
            journal_during=journal_during,
        )
        return result

    # -- schema rejections ---------------------------------------------------

    def _reject(self, name: str, args: dict[str, Any], text: str) -> ToolResult:
        self.record_schema_rejection(name, args, text)
        # D9, the other half. This runner rejected the arguments itself, so the row
        # exists and the backend must not write a second one. The counter is NOT bumped
        # inside `record_schema_rejection`, because the backend calls that method for
        # the case where no row exists at all — bumping it there would make the NEXT
        # tool result skip its own row.
        with self._lock:
            self.executed += 1
        return ToolResult(ok=False, text=text, outcome=Outcome("schema_rejected", text))

    def record_schema_rejection(
        self, name: str, args: dict[str, Any] | None, text: str
    ) -> int:
        """Write a ``schema_rejected`` row and return its index.

        The SDK rejects a bad schema *before* the handler runs (POC-IMPL §9.3), so
        the backend calls this to fill in the row the runner never saw. No report is
        attached and ``last_report_text`` is untouched — the model saw no report.
        """
        with self._lock:
            idx = self.tool_call_idx
            self.tool_call_idx += 1
            self._log_row(
                tool_call_idx=idx,
                tool_name=name,
                tool_input=dict(args or {}),
                obs_before=None,
                report_before=self.last_report_text,
                result_text=text,
                ok=False,
                outcome_kind="schema_rejected",
                judge_value_after=None,
                judge_passed_after=None,
                duration_ms=0,
                journal_during=[],
            )
        return idx

    # -- helpers -------------------------------------------------------------

    def _judge(self, obs: Any) -> tuple[Any, Any]:
        if self.judge is None or obs is None:
            return None, None
        try:
            verdict = self.judge(obs)
        except Exception:  # a broken judge must not fail the tool call
            return None, None
        if verdict is None:
            return None, None
        return getattr(verdict, "banked", None), getattr(verdict, "passed", None)

    def _log_row(self, **row: Any) -> None:
        if self.log is None:
            return
        self.log.tool_call(row)

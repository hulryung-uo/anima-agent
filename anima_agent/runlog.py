"""RunLogger — everything one episode leaves behind under ``runs/<run_id>/``.

POC-IMPL §9.4. Two jsonl files with two distinct writers: ``tool_calls.jsonl`` is
written by :class:`~anima_agent.tools.runner.ToolRunner` (one row per tool call)
and ``turns.jsonl`` by the backend (one row per model call). ``meta.json`` is
merged, never overwritten wholesale, so late facts (stop reason, verdict, usage)
can be added as they are learned.

Phase 1 adds a third, ``day.jsonl``, written by the day controller — one row per
WAKE (PHASE1-IMPL §8.3). It is a separate file rather than more columns on
``tool_calls.jsonl`` on purpose (C21): the PoC's row shape has to stay exactly
what it was, so that a Phase 0 run and a Phase 1 run can be read side by side, and
a wake is not a tool call anyway — most wakes contain several, and some contain
none at all.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import IO, Any


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def make_run_id(scenario: str, when: float | None = None) -> str:
    """``f"{scenario}-{YYYYmmdd-HHMMSS}"`` (POC-IMPL §9.4)."""
    return f"{scenario}-{time.strftime('%Y%m%d-%H%M%S', time.localtime(when))}"


class RunLogger:
    """Append-only run directory. Safe to call from several threads."""

    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = self.run_dir.name
        self._lock = threading.Lock()
        self._handles: list[IO[Any]] = []

    @classmethod
    def create(cls, root: str | Path, scenario: str, when: float | None = None) -> "RunLogger":
        """Make ``<root>/<scenario>-<YYYYmmdd-HHMMSS>/`` and return its logger."""
        return cls(Path(root) / make_run_id(scenario, when))

    # -- paths ---------------------------------------------------------------

    def path(self, name: str) -> Path:
        return self.run_dir / name

    @property
    def meta_path(self) -> Path:
        return self.path("meta.json")

    @property
    def tool_calls_path(self) -> Path:
        return self.path("tool_calls.jsonl")

    @property
    def turns_path(self) -> Path:
        return self.path("turns.jsonl")

    @property
    def day_path(self) -> Path:
        return self.path("day.jsonl")

    # -- writers -------------------------------------------------------------

    def meta(self, data: dict[str, Any]) -> dict[str, Any]:
        """Merge ``data`` into meta.json (shallow) and return the merged dict."""
        with self._lock:
            current: dict[str, Any] = {}
            if self.meta_path.exists():
                try:
                    current = json.loads(self.meta_path.read_text())
                except json.JSONDecodeError:
                    current = {}
            current.setdefault("run_id", self.run_id)
            current.update(data)
            self.meta_path.write_text(json.dumps(current, indent=2, default=str) + "\n")
            return current

    def read_meta(self) -> dict[str, Any]:
        if not self.meta_path.exists():
            return {}
        return json.loads(self.meta_path.read_text())

    def tool_call(self, record: dict[str, Any]) -> dict[str, Any]:
        """One row of ``tool_calls.jsonl`` (written by ToolRunner)."""
        row = {"run_id": self.run_id, "ts": _now_iso(), **record}
        self._append(self.tool_calls_path, row)
        return row

    def turn(self, record: dict[str, Any]) -> dict[str, Any]:
        """One row of ``turns.jsonl`` (written by the backend, one per model call)."""
        row = {"run_id": self.run_id, "ts": _now_iso(), **record}
        self._append(self.turns_path, row)
        return row

    def day(self, record: dict[str, Any]) -> dict[str, Any]:
        """One row of ``day.jsonl`` (written by the day controller, one per wake).

        What §8.3 asks a day to leave behind that neither of the other two files can
        say: which event woke the model, what the wake cost, how full the context was
        when it started, and what the world was worth at that moment.
        """
        row = {"run_id": self.run_id, "ts": _now_iso(), **record}
        self._append(self.day_path, row)
        return row

    def append_jsonl(self, name: str, record: dict[str, Any]) -> dict[str, Any]:
        """One row of any other JSONL in the run directory (`reflex.jsonl`, §9.1).

        `tool_call`/`turn`/`day` stay named methods because their shape is frozen and a
        reader has to be able to find who writes them. This is the general door, for the
        files PHASE2-IMPL §9.1 adds whose writers live outside this package.
        """
        row = {"run_id": self.run_id, "ts": _now_iso(), **record}
        self._append(self.path(name), row)
        return row

    def write_text(self, name: str, text: str) -> Path:
        """system_prompt.txt, tools.json, transcript.jsonl, ..."""
        p = self.path(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def open_stderr(self, name: str) -> IO[Any]:
        """A file handle for a subprocess' stderr (bridge.log, gm_bridge.log).

        The caller must never use ``subprocess.PIPE`` for these — an unread pipe
        deadlocks the bridge (POC-IMPL D23).
        """
        handle = open(self.path(name), "ab", buffering=0)
        self._handles.append(handle)
        return handle

    def close(self) -> None:
        for handle in self._handles:
            try:
                handle.close()
            except Exception:  # pragma: no cover - defensive
                pass
        self._handles.clear()

    # -- internals -----------------------------------------------------------

    def _append(self, path: Path, row: dict[str, Any]) -> None:
        line = json.dumps(row, default=str, ensure_ascii=False)
        with self._lock:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def read_jsonl(self, name: str) -> list[dict[str, Any]]:
        p = self.path(name)
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]

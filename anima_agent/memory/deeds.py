"""`deeds.jsonl` — the fifth shelf, and the only one the model cannot write (§1.3).

The four shelves under `memory/<persona>/` (`identity`/`goals`/`places`/`people`) and
`lessons/` are all **sentences the model wrote**. Not one of them holds a thing the
BODY did, and almost every fact that stops a day repeating itself is of the second
kind: which corpse I already emptied, which shopkeeper would not sell me that, which
tile would not let me through, what I am already wearing, what already reached the box.

`controller/b4.py:300-302`'s `REDO_KINDS` counts exactly those — so the harness knows
and the character does not. b4-live-2 is what that costs: the corpses it had already
emptied lived in the dead process's `SensedBody`, and nothing in `memory/` carried the
fact, so the restart looted them again (`docs/RUNS.md`, B4 §2).

Three rules, and each one is a decision §1.3 argues rather than a convenience.

**The model cannot write here.** There is no tool. `remember` demands `evidence` and
refuses duplicates because it is the protocol for a LESSON; "I emptied this corpse" is
not a lesson, it is bookkeeping, and bookkeeping the model has to remember to file is
bookkeeping whose absence cannot be told apart from "it did not happen".

**It is not in the prompt.** Two consumers read it — the `[restart]` line (§3.3) and a
skill's `deeds(kind, serial)` read primitive (§2.6) — and a third (the authoring agent,
§3.2) reads the file afterwards. A day writes 30–60 rows; four thousand rows of
accounting inside top-k would leave top-k full of accounting (§1.4's journal argument).

**It does not count against the 256 KB.** `limits.TOTAL_MAX` measures what the model
wrote (`store.counted_files`); this is treated like `.attic/`. It has its own retention
instead: **the last three days or four thousand rows, whichever is larger.**
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

#: The closed vocabulary, out of `controller/b4.py:300-302`'s `REDO_KINDS` and no wider.
#: §1.3: three of these are the three shapes the B4 verdict can already PROVE the day
#: did, and the other two are the two the same argument reaches for next. A sixth kind
#: is a change to what the harness claims to know, not a new row type.
DEED_KINDS: tuple[str, ...] = ("emptied", "worn", "no_offer", "blocked_tile", "banked")

#: §1.3's retention, both halves. Whichever keeps MORE rows wins, so a burst of a
#: single very long day is not thrown away by the day count and a run of quiet days is
#: not thrown away by the row count.
KEEP_DAYS = 3
KEEP_ROWS = 4000

#: §1.3's `[restart]` line: at most twelve serials, then a count. Twelve because the
#: line is read by a model at the top of a message and a thirteenth hex serial buys
#: nothing a "(N corpses)" does not already say.
RESTART_SERIALS = 12

#: Which kinds the `[restart]` line says out loud. The other three are for skills and
#: for the authoring agent — a restart that recited every tile it bounced off would be
#: burying the two facts that stop it redoing work (§3.3's "what the observation cannot
#: answer" table).
RESTART_KINDS: tuple[str, ...] = ("emptied", "worn")

#: One lock for every writer, for `store.py`'s reason: the day thread and reflection
#: can reach the same file, and a half-written line is a row nothing can parse.
_WRITE_LOCK = threading.RLock()

FILENAME = "deeds.jsonl"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.localtime())


def hex_serial(serial: Any) -> str:
    try:
        return f"0x{int(serial):08X}"
    except (TypeError, ValueError):
        return str(serial)


@dataclass(frozen=True)
class Deed:
    """One row. `key` is what makes two of them the same deed (§2.6's idempotence).

    `serial` is an int for the four serial-shaped kinds and `None` for `blocked_tile`,
    whose identity is the destination tile — so the index is keyed on `key`, which is
    the serial when there is one and the coordinate pair when there is not. `no_offer`
    keys on `(vendor, graphic)` for `b4.py:317-321`'s reason: the redo is "asking the
    same vendor for the same art it already refused", not "buying anything again".
    """

    kind: str
    ts: str = ""
    run: str = ""
    seg: int = 0
    tick: int = 0
    serial: int | None = None
    graphic: int | None = None
    where: tuple[int, int] | None = None
    detail: str = ""

    @property
    def key(self) -> Any:
        if self.kind == "no_offer":
            return (self.serial, self.graphic)
        if self.serial is not None:
            return int(self.serial)
        if self.where is not None:
            return tuple(self.where)
        return None

    def to_row(self) -> dict[str, Any]:
        return {
            "ts": self.ts, "run": self.run, "seg": self.seg, "tick": self.tick,
            "kind": self.kind,
            "serial": None if self.serial is None else hex_serial(self.serial),
            "graphic": self.graphic,
            "where": None if self.where is None else list(self.where),
            "detail": self.detail,
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Deed":
        serial = row.get("serial")
        if isinstance(serial, str) and serial:
            try:
                serial = int(serial, 0)
            except ValueError:
                serial = None
        where = row.get("where")
        return cls(
            kind=str(row.get("kind") or ""),
            ts=str(row.get("ts") or ""),
            run=str(row.get("run") or ""),
            seg=_int(row.get("seg")),
            tick=_int(row.get("tick")),
            serial=None if serial is None else int(serial),
            graphic=None if row.get("graphic") is None else _int(row.get("graphic")),
            where=None if not where else (int(where[0]), int(where[1])),
            detail=str(row.get("detail") or ""),
        )


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class DeedsLog:
    """`memory/<persona>/deeds.jsonl`, opened. Append-only, indexed in memory.

    It survives a restart for the same reason `goals.md` does and by the same means:
    it is a file under `memory/<persona>/`, so it has nothing to do with the process
    that wrote it. §3.3's `resume.json` gains **nothing** — that table holds what the
    OBSERVATION cannot answer, and this is answered by a file.
    """

    def __init__(
        self,
        root: str | Path,
        *,
        run_id: str = "",
        seg: int = 0,
        tick_fn: Callable[[], int] | None = None,
        log: Callable[[dict], None] | None = None,
    ) -> None:
        self.root = Path(root)
        self.run_id = run_id
        self.seg = int(seg)
        self._tick_fn = tick_fn or (lambda: 0)
        self._log_fn = log
        self.rows: list[Deed] = []
        self._index: dict[tuple[str, Any], Deed] = {}
        self.errors = 0
        self.root.mkdir(parents=True, exist_ok=True)
        self._load()

    # -- layout ---------------------------------------------------------------

    @property
    def path(self) -> Path:
        return self.root / FILENAME

    @property
    def tick(self) -> int:
        try:
            return int(self._tick_fn())
        except Exception:  # pragma: no cover - a broken clock must not stop a write
            return 0

    def _load(self) -> None:
        """Read what is on disk into the index. A malformed line is skipped, not fatal."""
        if not self.path.exists():
            return
        with _WRITE_LOCK:
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    deed = Deed.from_row(json.loads(line))
                except Exception:  # noqa: BLE001 - a bad row is not a broken memory
                    self.errors += 1
                    continue
                if deed.kind:
                    self.rows.append(deed)
                    self._remember(deed)

    def _remember(self, deed: Deed) -> None:
        key = deed.key
        if key is not None:
            self._index[(deed.kind, key)] = deed

    # -- writing (the harness only) -------------------------------------------

    def note(self, kind: str, *, serial: Any = None, graphic: Any = None,
             where: Any = None, detail: str = "") -> Deed | None:
        """Append one row. Returns the `Deed`, or `None` when `kind` is not one of ours.

        An unknown kind is dropped rather than raised: this is called from inside a
        tool, and a deed that failed to file must never turn a tool result the model
        was about to read into a `body_error` (§7's rule about what `ok=False` means).
        """
        if kind not in DEED_KINDS:
            self.errors += 1
            return None
        deed = Deed(
            kind=kind, ts=_now_iso(), run=self.run_id, seg=self.seg, tick=self.tick,
            serial=None if serial is None else int(serial),
            graphic=None if graphic is None else int(graphic),
            where=None if where is None else (int(where[0]), int(where[1])),
            detail=str(detail or "")[:200],
        )
        with _WRITE_LOCK:
            self.rows.append(deed)
            self._remember(deed)
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(deed.to_row(), ensure_ascii=False) + "\n")
            except OSError:  # pragma: no cover - a full disk is not a failed tool call
                self.errors += 1
        if self._log_fn is not None:
            try:
                self._log_fn(deed.to_row())
            except Exception:  # pragma: no cover - a broken sink is not a failed write
                pass
        return deed

    # -- reading --------------------------------------------------------------

    def has(self, kind: str, key: Any) -> bool:
        """§2.2's `deeds(kind, serial)` read primitive, and `[restart]`'s own question.

        `key` is a serial, a `(vendor, graphic)` pair or an `(x, y)` tile, whichever
        that kind is identified by — see `Deed.key`.
        """
        if kind not in DEED_KINDS or key is None:
            return False
        if isinstance(key, list):
            key = tuple(key)
        return (kind, key) in self._index

    def of_kind(self, *kinds: str) -> list[Deed]:
        wanted = set(kinds) or set(DEED_KINDS)
        return [d for d in self.rows if d.kind in wanted]

    def today(self, *kinds: str, run: str | None = None) -> list[Deed]:
        """This run's rows across every segment (§1.3's `run` + all `seg`)."""
        run_id = self.run_id if run is None else run
        return [d for d in self.of_kind(*kinds) if d.run == run_id]

    def restart_line(self, *, run: str | None = None,
                     max_serials: int = RESTART_SERIALS) -> str:
        """The `[restart]` sentence, or `""` when today has done nothing worth saying.

        This is the line that makes b4-live-2 impossible: the model comes back into a
        body whose senses are empty and is told, in serials it can compare against the
        report, which corpses it has already been through.
        """
        parts: list[str] = []
        for kind in RESTART_KINDS:
            deeds = self.today(kind, run=run)
            serials: list[str] = []
            seen: set[int] = set()
            for deed in deeds:
                if deed.serial is None or deed.serial in seen:
                    continue
                seen.add(deed.serial)
                serials.append(hex_serial(deed.serial))
            if not serials:
                continue
            shown = serials[:max_serials]
            noun = _NOUNS[kind]
            tail = f" ({len(serials)} {noun[1] if len(serials) != 1 else noun[0]})"
            parts.append(f"you have already {_VERBS[kind]} "
                         + ", ".join(shown)
                         + ("…" if len(serials) > len(shown) else "")
                         + tail)
        return "; ".join(parts)

    # -- retention (§1.3) ------------------------------------------------------

    def prune(self, *, days: int = KEEP_DAYS, rows: int = KEEP_ROWS,
              today: str | None = None) -> int:
        """Keep the last `days` days OR the last `rows` rows — whichever keeps more.

        Returns how many rows went. Rewrites the file in one go; the index is rebuilt
        from what survived, so a deed pruned away stops answering `has`, which is the
        honest thing: three days ago is not "already done" for a corpse that decayed.
        """
        with _WRITE_LOCK:
            if not self.rows:
                return 0
            stamp = today or _today()
            cutoff = _day_before(stamp, days - 1)
            by_day = [d for d in self.rows if (d.ts[:10] or stamp) >= cutoff]
            # `self.rows[-0:]` is the whole list, so zero has to be spelled out — a
            # caller asking to keep no rows by count must not get every row instead.
            by_rows = self.rows[-rows:] if rows > 0 else []
            keep = by_day if len(by_day) >= len(by_rows) else by_rows
            dropped = len(self.rows) - len(keep)
            if dropped <= 0:
                return 0
            self.rows = list(keep)
            self._index = {}
            for deed in self.rows:
                self._remember(deed)
            text = "".join(json.dumps(d.to_row(), ensure_ascii=False) + "\n"
                           for d in self.rows)
            self.path.write_text(text, encoding="utf-8")
            return dropped

    def stat(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for deed in self.rows:
            counts[deed.kind] = counts.get(deed.kind, 0) + 1
        return {"rows": len(self.rows), "kinds": counts, "errors": self.errors,
                "today": len(self.today())}


#: The two words the `[restart]` line uses per kind. Singular, plural.
_NOUNS: dict[str, tuple[str, str]] = {
    "emptied": ("corpse", "corpses"),
    "worn": ("item", "items"),
}
_VERBS: dict[str, str] = {"emptied": "emptied", "worn": "put on"}


def _day_before(stamp: str, days: int) -> str:
    """`"2026-08-27"`, 2 -> `"2026-08-25"`. Calendar arithmetic, no `datetime` import."""
    try:
        parsed = time.strptime(stamp, "%Y-%m-%d")
    except ValueError:  # pragma: no cover - a stamp we cannot read keeps everything
        return "0000-00-00"
    seconds = time.mktime(parsed) - days * 86400
    return time.strftime("%Y-%m-%d", time.localtime(seconds))


# --- the one log a run has (§1.2's registry, for `store.set_active`'s reason) --------

_ACTIVE: DeedsLog | None = None


def set_active(log: DeedsLog | None) -> DeedsLog | None:
    """Wire a run's deeds log in so the five tool hooks can find it.

    Same shape and same argument as `store.set_active`: `ToolCtx` belongs to the PoC's
    contract and a Phase 3 field has no business appearing on a Phase 0 dataclass. The
    hooks prefer `ctx.deeds` if a later phase adds one, so this is the fallback.
    """
    global _ACTIVE
    previous = _ACTIVE
    _ACTIVE = log
    return previous


def active() -> DeedsLog | None:
    return _ACTIVE


def note(kind: str, **fields: Any) -> Deed | None:
    """File one deed on whatever log the run has, or do nothing. Never raises.

    The five hooks in `tools/v0.py`/`tools/v1.py` call this and ignore the answer:
    `--memory none` is a legitimate arm (B6's regression), so "there is nowhere to
    write this down" has to be silence rather than an error.
    """
    log = active()
    if log is None:
        return None
    try:
        return log.note(kind, **fields)
    except Exception:  # noqa: BLE001 - a deed never fails the tool call it describes
        return None


def has(kind: str, key: Any) -> bool:
    log = active()
    return False if log is None else log.has(kind, key)

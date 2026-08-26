"""`MemoryStore` — the only thing that writes under `memory/<persona>/` (§1, §11).

§11 fixes four public methods and this module owes the other tasks exactly those:
`write` (P2-D calls it with `author="reflect"`), `search` (the `recall` tool),
`current_goal` (P2-C's restart reads the sentence the model was in the middle of), and
`topk_for` (the opening and the wake). Everything else here is the machinery those four
stand on, and the two goal verbs `set_goal`/`goal_done`, which are separate from
`write` for the reason §1.4 gives: B4's verdict has to read an intention MECHANICALLY,
and a goal filed as free text among lessons is not machine-readable.

Three rules run through all of it.

**A refusal is a sentence, not an exception.** Every cap in `limits.py` reaches the
model as `refused: ...` with the number it hit and, where §1.4 asks for it, what to do
about it. `ok=False` stays reserved for the harness breaking (§7).

**Nothing is overwritten.** The same lesson learned twice is a fact about the run
(§1.4), so the second write is refused and named — `memory.jsonl` therefore records
both the first writing and every re-learning, which is a thing eviction-by-overwrite
would have destroyed. Eviction moves files to `.attic/`; nothing here unlinks.

**One lock for every writer.** L2's `remember` and L3's reflection run on different
threads and can reach the same file (§2.4 rule 3, anima2 `memory.py:101`). The lock is
module-level and re-entrant, so `cleanup()` calling `write`-shaped helpers is fine and
a second store on the same directory is still serialized against the first.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from . import frontmatter as fm_mod
from . import limits
from .index import Hit, search as _search

#: §2.4 rule 3 / anima2 `memory.py:101`. Module level, so two `MemoryStore` objects
#: pointed at one directory (the day's and reflection's) still serialize.
_WRITE_LOCK = threading.RLock()

#: `remember`'s three shelves, and the file each one is (§1.4).
KINDS = ("lesson", "place", "person")
FACT_FILES = {"place": "places.md", "person": "people.md"}

#: `memory.jsonl`'s `op` vocabulary (§9.1). `wiki_search`/`wiki_read` belong to P2-B
#: and are listed here because the FILE is one file and its readers switch on this set.
OPS = ("remember", "recall", "set_goal", "goal_done",
       "wiki_search", "wiki_read", "reflect_write", "evict", "carried")

#: §1.3's slug: the first six words of the body, kebab-cased, and `-2` on a collision.
#: anima2 `wiki._slugify`/`_unique_path` (`../anima2/anima2/wiki.py:182,189`) verbatim,
#: through P2-B's patch 12 — not re-implemented here, because a lesson's filename and a
#: wiki page's filename disagreeing about what a slug is would be a difference nobody
#: would find until a `recall` and a `wiki_search` returned the same words under two
#: names. `_unique_path` is reached from `_to_attic` rather than from the write path:
#: §1.4 refuses a colliding slug outright (it is a duplicate), and the collisions that
#: DO happen are two evictions of the same slug on different days (§2.6).
from ..kb.wiki import _slugify, _unique_path  # noqa: E402

#: §1.1's enum for `set_goal(kind)`: `controller/b4.py:57-68`'s `INTENT_WORDS` keys,
#: plus `explore`, plus the fall-through. Built from the table rather than typed out,
#: because two lists of the same six words are two lists that can disagree — and the
#: whole of R-A is a repair for a table that disagreed with the model's vocabulary.
#: `explore` is the addition, and b4-live-4 is why: "find the four NPCs around the
#: stand" belongs to none of the six, and a goal that falls to `other` is not judged.
def _goal_kinds() -> tuple[str, ...]:
    # Imported inside the function: `controller/b4.py` is a leaf (it imports nothing
    # from this package) but `memory` is imported by the controller, and a module-level
    # import here would make the direction a cycle waiting for its first new import.
    from ..controller.b4 import INTENT_WORDS
    return tuple(k for k, _ in INTENT_WORDS) + ("explore", "other")


#: Materialised once — the tool schema is built at import time and a function call in
#: an `enum` list would be evaluated per process anyway.
GOAL_KINDS: tuple[str, ...] = _goal_kinds()

#: What a goal read out of a pre-§1.1 `goals.md` gets, and what `set_goal` falls back
#: to when nothing declared one. It is `other` and not the first derived kind: a
#: fallback that guessed would be the reading-side classifier R-A exists to remove.
GOAL_KIND_DEFAULT = "other"

def derived_kinds(text: str) -> tuple[str, ...]:
    """What `controller/b4.py`'s table reads out of a goal's TEXT — recorded, not used.

    §1.1: `MAX_INTENT_KINDS` (`b4.py:164`) is the amendment's guard against a goal that
    names everything, and it applies HERE and not to the declaration — the model picks
    exactly one shelf, so a bound on how many kinds may be named has nothing to bound
    on the declared path. `intent_kinds` returns `["other"]` for a text it cannot read,
    and `other` is dropped rather than recorded: "the table found nothing" and "the
    table found the fall-through" are the same fact, and an empty tuple says it without
    looking like a reading.
    """
    from ..controller.b4 import intent_kinds
    kinds = tuple(k for k in intent_kinds(text) if k != "other")
    return kinds


#: §2.6's LRU window: a lesson nothing has recalled in five days is a candidate.
EVICT_WINDOW_DAYS = 5

#: How many paths a "memory is full" refusal names. Enough to act on, short enough to
#: read in a tool result (§1.4).
FULL_NAMES = 3

#: §5.2's budgets, in characters. The opening carries identity + goal + three
#: memories; a wake carries two and nothing else.
OPENING_MAX_CHARS = 1200
WAKE_MAX_CHARS = 400
OPENING_K = 3
WAKE_K = 2

#: §1.2's budget for the third place: `k=2` at 200 characters, so a day that fires the
#: condition its full eight times spends <= 1,600 characters (~400 tokens) — 0.33% of
#: a 121k day. Deliberately half of `WAKE_MAX_CHARS`: a wake is about one event and
#: has room to say it, and this rides behind something the model is already reading.
REPORT_MAX_CHARS = 200

#: §5.2's table, verbatim. `day_over` is absent on purpose: the model is being told the
#: day is over, and a lesson under that sentence is a lesson nothing can be done with.
_EVENT_QUERIES: dict[str, str] = {
    "damage": "hurt hostile flee heal",
    "hp_floor": "hurt hostile flee heal",
    "death": "hurt hostile flee heal",
    "corpse": "loot corpse gold",
}


@dataclass(frozen=True)
class WriteResult:
    """What `write` did, and the sentence the tool hands the model either way."""

    ok: bool
    text: str
    path: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Goal:
    """The `## current` block of `goals.md` — one sentence, its shelf, and where from.

    §1.1 (R-A). `kind` is what the MODEL declared at `set_goal` time and `kinds_derived`
    is what `controller/b4.py`'s table reads out of the same text. Both are stored,
    neither wins, and `disagrees` is the count PHASE2-IMPL §6.3 argued for on the two
    compaction signals: two signals that differ is itself a finding, and quietly letting
    one beat the other is D4.

    `legacy` marks a goal read out of a `goals.md` written before this field existed.
    Such a goal has no declaration to disagree with — `kind` fell back to the derived
    reading — so it is excluded from the count rather than counted as agreement.
    """

    text: str
    run: str = ""
    tick: int = 0
    kind: str = "other"
    kinds_derived: tuple[str, ...] = ()
    legacy: bool = False

    def line(self) -> str:
        return self.text

    @property
    def disagrees(self) -> bool:
        """The declared shelf is not one the text itself names. `goal_kind_disagreement`."""
        if self.legacy or not self.kinds_derived:
            return False
        return self.kind not in self.kinds_derived


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.localtime())


def _norm(text: str) -> str:
    """The dedupe key: lowercased words, no punctuation. §1.4's "동일 첫 문장"."""
    first = re.split(r"(?<=[.!?])\s", fm_mod.one_line(text).strip(), maxsplit=1)[0]
    return " ".join(re.sub(r"[^a-z0-9\s]", "", first.lower()).split())


def _bytes(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


class MemoryStore:
    """`memory/<persona>/`, opened. Creating one creates the directory (§1.2)."""

    def __init__(
        self,
        root: str | Path,
        persona: str = "",
        *,
        run_id: str = "",
        model: str = "",
        session_id: str = "",
        tick_fn: Callable[[], int] | None = None,
        log_path: str | Path | None = None,
        log: Callable[[dict], None] | None = None,
    ) -> None:
        self.root = Path(root)
        self.persona = persona or self.root.name
        self.run_id = run_id
        self.model = model
        self.session_id = session_id
        self._tick_fn = tick_fn or (lambda: 0)
        #: `memory.jsonl` lives in the RUN directory, not in the memory directory
        #: (§9.1): it is an account of what one day did to the memory, and a file that
        #: grew across every run would not be readable next to that run's other five.
        self.log_path = Path(log_path) if log_path is not None else None
        self._log_fn = log
        self.rows: list[dict] = []
        #: §5.2: a wake carries top-k only when the SET changed. Held here rather than
        #: on the controller so the rule travels with the thing that computes the set.
        self._last_wake: tuple[str, ...] = ()
        #: §1.1's second signal, counted. `meta.json.b4` and `memory.jsonl` both carry
        #: it per goal; this is the day's total, and it is a FINDING either way it goes.
        self.goal_kind_disagreements = 0
        #: §1.2's first metric: how many messages this day carried memory to the model.
        #: B6 measured 2 (an opening and one wake) against 53–64 tool calls, and R-B's
        #: pass condition is `>= 8` — so the number has to be counted where the blocks
        #: are BUILT, not inferred afterwards from what a renderer happened to include.
        self.reached_messages = 0
        #: How many of those were the new third place (§1.2), i.e. behind a report.
        self.carried_in_report = 0
        self.ensure()

    # -- layout (§1.2) --------------------------------------------------------

    def ensure(self) -> "MemoryStore":
        with _WRITE_LOCK:
            (self.root / "lessons").mkdir(parents=True, exist_ok=True)
            (self.root / "journal").mkdir(parents=True, exist_ok=True)
            for name in ("goals.md", "places.md", "people.md"):
                path = self.root / name
                if not path.exists():
                    path.write_text("", encoding="utf-8")
        return self

    @property
    def lessons_dir(self) -> Path:
        return self.root / "lessons"

    @property
    def attic_dir(self) -> Path:
        return self.root / ".attic"

    @property
    def tick(self) -> int:
        try:
            return int(self._tick_fn())
        except Exception:  # pragma: no cover - a broken clock must not stop a write
            return 0

    def counted_files(self) -> list[Path]:
        """Every file the 256 KB total is measured over. `.attic/` is not one (§2.6)."""
        out = [self.root / n for n in ("identity.md", "goals.md", "places.md", "people.md")]
        out += sorted(self.lessons_dir.glob("*.md"))
        out += sorted((self.root / "journal").glob("*.md"))
        return [p for p in out if p.exists()]

    def total_bytes(self) -> int:
        return sum(_bytes(p) for p in self.counted_files())

    def stat(self) -> dict[str, Any]:
        """What §0.2 puts in `meta.json.memory` and R11 asserts before a day starts."""
        files = self.counted_files()
        names = sorted(str(p.relative_to(self.root)) for p in files)
        import hashlib
        digest = hashlib.sha256("\n".join(names).encode("utf-8")).hexdigest()
        return {
            "persona": self.persona,
            "files": len(files),
            "bytes": sum(_bytes(p) for p in files),
            "lessons": len(list(self.lessons_dir.glob("*.md"))),
            "sha256": digest,
        }

    # -- the log (§9.1) -------------------------------------------------------

    def note(self, op: str, **fields: Any) -> dict:
        """One `memory.jsonl` row. Every op goes through here, refusals included."""
        row = {
            "ts": _now_iso(), "run_id": self.run_id, "tick": self.tick, "op": op,
            "path": None, "query": None, "k": None, "hits": None, "bytes": None,
            "author": None, "session_id": self.session_id or None,
            "refused_reason": None,
        }
        row.update(fields)
        self.rows.append(row)
        if self._log_fn is not None:
            try:
                self._log_fn(row)
            except Exception:  # pragma: no cover - a broken sink is not a failed write
                pass
        if self.log_path is not None:
            with _WRITE_LOCK:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, default=str, ensure_ascii=False) + "\n")
        return row

    def read_log(self) -> list[dict]:
        """The rows this run wrote, plus whatever is already on disk (for §2.6's LRU)."""
        if self.log_path is None or not self.log_path.exists():
            return list(self.rows)
        out = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    # -- §11 surface 1: write -------------------------------------------------

    def write(self, kind: str, text: str, evidence: str,
              author: str = "model") -> WriteResult:
        """`lesson` writes a file; `place`/`person` append a line (§1.4).

        The order of the checks is the order the model should hear about them: what it
        said wrong first (empty, too long, no evidence), then what the directory says
        (already there), then what the caps say (full). A "memory is full" refusal for
        a lesson that was a duplicate anyway would send the model tidying for no reason.
        """
        kind = str(kind or "").strip()
        if kind not in KINDS:
            return self._refuse("remember", f"refused: {kind!r} is not one of "
                                            f"{', '.join(KINDS)}", "bad_kind")
        body = fm_mod.one_line(text)
        evid = fm_mod.one_line(evidence)
        if not body:
            return self._refuse("remember", "refused: there is nothing to remember — "
                                            "text is empty", "empty_text")
        if not evid:
            return self._refuse("remember", "refused: evidence is empty — say what you "
                                            "saw that made this true", "no_evidence")
        if len(body) > limits.TEXT_MAX:
            return self._refuse(
                "remember",
                f"refused: that is {len(body)} characters and {limits.TEXT_MAX} is the "
                "most one memory may be — say the shorter version", "text_too_long")
        if len(evid) > limits.EVIDENCE_MAX:
            return self._refuse(
                "remember",
                f"refused: that evidence is {len(evid)} characters and "
                f"{limits.EVIDENCE_MAX} is the most — quote the one line you saw",
                "evidence_too_long")
        with _WRITE_LOCK:
            if kind == "lesson":
                return self._write_lesson(body, evid, author)
            return self._write_fact(kind, body, evid, author)

    def _write_lesson(self, body: str, evidence: str, author: str) -> WriteResult:
        existing = self._lesson_index()
        slug = _slugify(body)
        key = _norm(body)
        twin = existing.get(slug) or existing.get(key)
        if twin is not None:
            where = f"lessons/{twin['file']}"
            when = twin.get("run") or "an earlier day"
            return self._refuse(
                "remember",
                f"refused: you already have that one — {where}, written on day "
                f"{when} at tick {twin.get('tick', 0)}", "duplicate", path=where)
        if len(list(self.lessons_dir.glob("*.md"))) >= limits.LESSON_FILES_MAX:
            return self._refuse("remember", self._full_sentence(kind="lessons"), "full")
        fm = fm_mod.Frontmatter(
            author=author if author in fm_mod.AUTHORS else "model",
            model=self.model, session=self.session_id, run=self.run_id,
            tick=self.tick, evidence=evidence)
        content = fm_mod.render(fm, body)
        size = len(content.encode("utf-8"))
        if size > limits.LESSON_MAX:
            over = size - limits.LESSON_MAX
            return self._refuse(
                "remember",
                f"refused: that lesson is {size} bytes once its evidence is attached "
                f"and {limits.LESSON_MAX} is the most one may be — {over} bytes shorter",
                "lesson_too_long")
        if self.total_bytes() + size > limits.TOTAL_MAX:
            return self._refuse("remember", self._full_sentence(), "full")
        path = _unique_path(self.lessons_dir, slug)
        path.write_text(content, encoding="utf-8")
        rel = f"lessons/{path.name}"
        self.note("remember", path=rel, bytes=size, author=fm.author)
        return WriteResult(ok=True, text=f"remembered as {rel}", path=rel)

    def _write_fact(self, kind: str, body: str, evidence: str,
                    author: str) -> WriteResult:
        name = FACT_FILES[kind]
        path = self.root / name
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        for line in current.splitlines():
            if line.strip() and _norm(line.split(" — ")[0]) == _norm(body):
                return self._refuse(
                    "remember",
                    f"refused: you already have that one — {name} says "
                    f"\"{line.strip()}\"", "duplicate", path=name)
        # §1.3: the provenance the tool attaches, so that yesterday's line and today's
        # can be told apart by eye without opening `memory.jsonl`.
        line = f"{body} — {self.run_id or 'unknown-run'}@t{self.tick}"
        size = len(line.encode("utf-8")) + 1
        cap = limits.PLACES_MAX if kind == "place" else limits.PEOPLE_MAX
        if len(current.encode("utf-8")) + size > cap:
            return self._refuse(
                "remember",
                f"refused: {name} is full ({limits.human(cap)}); "
                "the oldest lines are the ones to drop", "full", path=name)
        if self.total_bytes() + size > limits.TOTAL_MAX:
            return self._refuse("remember", self._full_sentence(), "full")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        self.note("remember", path=name, bytes=size, author=author)
        return WriteResult(ok=True, text=f"remembered in {name}: {line}", path=name)

    def _lesson_index(self) -> dict[str, dict]:
        """`{slug: meta, first-sentence: meta}` over `lessons/` — the dedupe key set."""
        out: dict[str, dict] = {}
        for path in sorted(self.lessons_dir.glob("*.md")):
            try:
                fm, body = fm_mod.parse(path.read_text(encoding="utf-8"))
            except (OSError, fm_mod.FrontmatterError):
                continue
            meta = {"file": path.name, "run": fm.run, "tick": fm.tick,
                    "author": fm.author, "body": body}
            out.setdefault(path.stem, meta)
            out.setdefault(_norm(body), meta)
        return out

    def _full_sentence(self, kind: str = "memory") -> str:
        """§1.4's "full" refusal: the cap, and which files are the ones to lose."""
        cold = [h.path for h in self._least_recalled()][:FULL_NAMES]
        tail = ", ".join(cold) if cold else "nothing has been recalled yet"
        if kind == "lessons":
            return (f"refused: you already have {limits.LESSON_FILES_MAX} lessons; "
                    f"the least-recalled are {tail}")
        return (f"refused: memory is full ({limits.human(limits.TOTAL_MAX)}); "
                f"the least-recalled lessons are {tail}")

    def _refuse(self, op: str, text: str, reason: str,
                path: str | None = None) -> WriteResult:
        self.note(op, path=path, refused_reason=reason)
        return WriteResult(ok=False, text=text, reason=reason, path=path)

    # -- §11 surface 2: search ------------------------------------------------

    def search(self, query: str, k: int = 3, *, why: str = "recall") -> list[Hit]:
        """The top `k` of `lessons` + `places` + `people`. Never the journal (§1.4)."""
        hits = _search(self.root, query, k)
        self.note("recall", query=str(query or ""), k=k, hits=len(hits),
                  path=hits[0].path if hits else None,
                  hit_paths=[h.path for h in hits], why=why)
        return hits

    # -- §11 surface 3: the goal (§1.4) ---------------------------------------

    def current_goal(self) -> Goal | None:
        """The `## current` block, or `None`. P2-C's restart reads exactly this."""
        section = self._goal_section("current")
        if not section:
            return None
        text, run, tick, kind, derived = section
        if kind is None:
            # §1.1: a `goals.md` written before the field existed. The derived reading
            # is all there is, so it becomes the kind AND is marked `legacy` — a goal
            # nobody declared cannot disagree with its declaration.
            derived = derived or tuple(derived_kinds(text))
            return Goal(text=text, run=run, tick=tick,
                        kind=derived[0] if derived else GOAL_KIND_DEFAULT,
                        kinds_derived=tuple(derived), legacy=True)
        return Goal(text=text, run=run, tick=tick, kind=kind,
                    kinds_derived=tuple(derived))

    def set_goal(self, text: str, kind: str | None = None) -> WriteResult:
        """Replace `## current`, filing whatever was there under `## abandoned`.

        §1.1 (R-A). `kind` is the shelf the MODEL puts this goal on and it is stamped
        here, at the moment the sentence is written — which is the whole repair. The
        table in `controller/b4.py` still reads the text, and what it reads is written
        down beside the declaration as `kinds_derived`; when the two differ,
        `goal_kind_disagreement` goes up and neither one is dropped.

        `kind=None` is not the model's path — the tool's schema has no null — it is
        the harness setting a goal (staging, a test) and it lands on
        `GOAL_KIND_DEFAULT` with the derived set recorded exactly the same way.
        """
        body = fm_mod.one_line(text)
        if not body:
            return self._refuse("set_goal", "refused: a goal with no sentence in it "
                                            "is not a goal", "empty_text")
        if len(body) > limits.GOAL_TEXT_MAX:
            return self._refuse(
                "set_goal",
                f"refused: that goal is {len(body)} characters and "
                f"{limits.GOAL_TEXT_MAX} is the most — say the shorter version",
                "text_too_long")
        if kind is not None and kind not in GOAL_KINDS:
            return self._refuse(
                "set_goal",
                f"refused: {kind!r} is not a shelf — pick one of "
                f"{', '.join(GOAL_KINDS)}", "bad_kind")
        derived = tuple(derived_kinds(body))
        declared = GOAL_KIND_DEFAULT if kind is None else kind
        goal = Goal(text=body, run=self.run_id, tick=self.tick,
                    kind=declared if kind is not None
                    else (derived[0] if derived else GOAL_KIND_DEFAULT),
                    kinds_derived=derived, legacy=kind is None)
        with _WRITE_LOCK:
            previous = self.current_goal()
            sections = self._goals_sections()
            if previous is not None:
                sections["abandoned"].append(self._filed(previous, ""))
            sections["current"] = [body, self._stamp(kind, derived)]
            rendered = self._render_goals(sections)
            if len(rendered.encode("utf-8")) > limits.GOALS_MAX:
                # §1.2's 2 KB. Trim history rather than refuse the goal: the CURRENT
                # sentence is what B4 restores, and losing it to keep a list of things
                # the model gave up on would be the wrong file getting smaller.
                sections["abandoned"] = sections["abandoned"][-10:]
                sections["done"] = sections["done"][-10:]
                rendered = self._render_goals(sections)
            (self.root / "goals.md").write_text(rendered, encoding="utf-8")
            if goal.disagrees:
                self.goal_kind_disagreements += 1
            self.note("set_goal", path="goals.md",
                      bytes=len(rendered.encode("utf-8")), author="model",
                      kind=kind, kinds_derived=list(derived),
                      goal_kind_disagreement=goal.disagrees)
        if previous is not None:
            return WriteResult(
                ok=True, path="goals.md",
                text=f"your goal is now: {body} (the previous one, "
                     f"\"{previous.text}\", is filed as abandoned)")
        return WriteResult(ok=True, path="goals.md",
                           text=f"your goal is now: {body}")

    def goal_done(self, note: str) -> WriteResult:
        """Move `## current` to `## done` with a note. Refuses when there is none."""
        said = fm_mod.one_line(note)
        if len(said) > limits.GOAL_TEXT_MAX:
            return self._refuse(
                "goal_done",
                f"refused: that note is {len(said)} characters and "
                f"{limits.GOAL_TEXT_MAX} is the most", "text_too_long")
        with _WRITE_LOCK:
            current = self.current_goal()
            if current is None:
                return self._refuse("goal_done", "refused: you have no current goal",
                                    "no_goal", path="goals.md")
            sections = self._goals_sections()
            sections["done"].append(self._filed(current, said))
            sections["current"] = []
            rendered = self._render_goals(sections)
            (self.root / "goals.md").write_text(rendered, encoding="utf-8")
            self.note("goal_done", path="goals.md",
                      bytes=len(rendered.encode("utf-8")), author="model")
        suffix = f" — \"{said}\"" if said else ""
        return WriteResult(ok=True, path="goals.md",
                           text=f"done: {current.text}{suffix}")

    def _stamp(self, kind: str | None = None, derived: Iterable[str] = ()) -> str:
        """The one line under `## current` that says where the goal came from.

        §1.1's two signals ride here rather than in a sidecar file: `goals.md` is what
        a restart reads (§3.3), what reflection is shown (`cognition/reflect.py:738`)
        and what a human opens, and a shelf recorded somewhere else is a shelf that can
        go missing from exactly those three readers. The suffix is appended, so a
        pre-§1.1 file still parses — see `_goal_section`.
        """
        out = f"— set on {self.run_id or 'unknown-run'} at tick {self.tick}"
        if kind is not None:
            # No `as` when nobody declared one — the harness setting a goal (staging, a
            # test) writes the same shape a pre-§1.1 `goals.md` has, so `current_goal`
            # reads both back the same way: `legacy=True`, kind from the derivation.
            # The alternative would stamp `as other` on a goal nobody chose `other` for
            # and then count it as disagreeing with its own text, which would put noise
            # in the one number §1.1 exists to produce.
            out += f" as {kind}"
        derived = [k for k in derived if k]
        if derived:
            out += f" (derived: {' '.join(derived)})"
        return out

    def _filed(self, goal: Goal, note: str) -> str:
        stamp = f"{goal.run or 'unknown-run'}@t{goal.tick}"
        if goal.kind and not goal.legacy:
            stamp += f", {goal.kind}"
        return f"- {goal.text} ({stamp})" + (f" — \"{note}\"" if note else "")

    def _goals_sections(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {"current": [], "done": [], "abandoned": []}
        path = self.root / "goals.md"
        if not path.exists():
            return out
        here: str | None = None
        for line in path.read_text(encoding="utf-8").splitlines():
            head = line.strip().lower()
            if head.startswith("## "):
                here = head[3:].strip()
                if here not in out:
                    out[here] = []
                continue
            if here is not None and line.strip():
                out[here].append(line.rstrip())
        return out

    def _goal_section(
        self, name: str
    ) -> tuple[str, str, int, str | None, tuple[str, ...]] | None:
        """`(text, run, tick, declared_kind_or_None, derived)`.

        `None` for the kind means the stamp had no `as <kind>` on it — a `goals.md`
        from before §1.1 — and `current_goal` turns that into `legacy=True` rather
        than into a default that would look like a declaration.
        """
        lines = self._goals_sections().get(name) or []
        text, run, tick = "", "", 0
        kind: str | None = None
        derived: tuple[str, ...] = ()
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("—") or stripped.startswith("-"):
                match = re.search(r"set on (\S+) at tick (\d+)", stripped)
                if match:
                    run, tick = match.group(1), int(match.group(2))
                said = re.search(r"\bas ([a-z]+)", stripped)
                if said and said.group(1) in GOAL_KINDS:
                    kind = said.group(1)
                found = re.search(r"\(derived: ([a-z ]*)\)", stripped)
                if found:
                    derived = tuple(k for k in found.group(1).split() if k)
                continue
            if not text:
                text = stripped
        return (text, run, tick, kind, derived) if text else None

    @staticmethod
    def _render_goals(sections: dict[str, list[str]]) -> str:
        out: list[str] = []
        for name in ("current", "done", "abandoned"):
            body = [line for line in sections.get(name, []) if line.strip()]
            if not body and name != "current":
                continue
            out.append(f"## {name}")
            out.extend(body)
            out.append("")
        return "\n".join(out).rstrip() + "\n"

    # -- §11 surface 4: what rides on a wake (§5.2) ---------------------------

    def topk_for(self, event: Any, *, goal: str = "", k: int | None = None,
                 dedupe: bool = True) -> list[str]:
        """The `[you wrote]` lines for one event — `[]` when there is nothing to say.

        The query comes from the EVENT and never from the observation (§5.2): a
        warrior's observation looks the same all day, so an observation-shaped query
        returns the same three files at every wake and the model stops reading them.

        `dedupe` is §5.2's "only when the set changed". Held on the store rather than
        on the controller because the set is computed here, and two copies of "what did
        we show last time" is exactly the drift `[you wrote]` cannot afford — the model
        would see a line reappear and read it as new.
        """
        kind, query = self._query_for(event, goal)
        if query is None:
            return []
        want = k if k is not None else (OPENING_K if kind == "opening" else WAKE_K)
        hits = self.search(query, want, why=f"topk:{kind}")
        lines = [h.line() for h in hits]
        if not lines:
            return []
        signature = tuple(h.path for h in hits)
        if dedupe and kind != "opening":
            if signature == self._last_wake:
                return []
            self._last_wake = signature
        elif kind == "opening":
            self._last_wake = signature
        budget = OPENING_MAX_CHARS if kind == "opening" else WAKE_MAX_CHARS
        return _fit(lines, budget)

    def _query_for(self, event: Any, goal: str) -> tuple[str, str | None]:
        """§5.2's table. Returns `(kind, query)`; a `None` query means "carry nothing"."""
        if isinstance(event, str):
            kind, data = event, {}
        else:
            kind = str(getattr(event, "kind", "") or "")
            data = dict(getattr(event, "data", {}) or {})
        if kind in ("opening", ""):
            return "opening", (goal or self._goal_text() or "").strip() or None
        if kind == "day_over":
            return kind, None
        if kind in _EVENT_QUERIES:
            extra = str(data.get("name") or data.get("from_name") or "")
            if not extra and isinstance(data.get("from"), dict):
                extra = str(data["from"].get("name") or "")
            return kind, f"{_EVENT_QUERIES[kind]} {extra}".strip()
        if kind == "journal":
            return kind, " ".join(str(x) for x in (data.get("lines") or []))[:240] or None
        if kind == "watcher":
            return kind, f"{data.get('name', '')} {data.get('alarm', '')}".strip() or None
        if kind == "idle":
            return kind, (self._goal_text() or goal or "").strip() or None
        return kind, (goal or self._goal_text() or "").strip() or None

    def _goal_text(self) -> str:
        current = self.current_goal()
        return current.text if current is not None else ""

    def opening_block(self, goal: str = "") -> str:
        """§5.2's opening: identity, the goal you were in the middle of, three memories.

        Returned as text and NOT written into the report — §5.2's central decision is
        that every line of the report is an observation and a recalled lesson is not
        one. The day controller puts this above the report in the first message.
        """
        parts: list[str] = []
        identity = self.identity()
        if identity:
            parts.append(identity)
        current = self.current_goal()
        if current is not None:
            parts.append(f"[your goal] {current.text}")
        lines = self.topk_for("opening", goal=goal)
        if lines:
            from ..obs.report import render_you_wrote
            parts.append(render_you_wrote(lines, budget=OPENING_MAX_CHARS))
            self._carried("opening", lines)
        text = "\n".join(p for p in parts if p)
        return text if len(text) <= OPENING_MAX_CHARS else text[:OPENING_MAX_CHARS].rstrip()

    def wake_block(self, event: Any, *, goal: str = "") -> str:
        """§5.2's wake line, or `""`. The `[you wrote]` block and nothing else."""
        lines = self.topk_for(event, goal=goal)
        if not lines:
            return ""
        from ..obs.report import render_you_wrote
        self._carried("wake", lines)
        return render_you_wrote(lines, budget=WAKE_MAX_CHARS)

    # -- §1.2's third place: behind a tool result's report (R-B) ---------------

    def report_block(self, text: str, *, k: int = WAKE_K,
                     budget: int = REPORT_MAX_CHARS) -> str:
        """The `[you wrote]` block that rides BEHIND a report, or `""` (§1.2).

        §5.2 refused to put memory IN the report and both of its reasons still hold —
        every line of a report is an observation, and a report rides on every tool
        result. This is neither: the caller (`tools/v0.py::make_report_fn`) renders the
        report, then appends a blank line and this block, and the two reasons are kept
        by the two conditions the CALLER applies (only after an outcome that says the
        world said no, at most `MEMORY_IN_REPORT_MAX` times a day).

        The condition this method owns is §5.2's third: **the same set is not carried
        twice running.** It shares `_last_wake` with `topk_for` rather than keeping its
        own cursor, because "what did we show last time" split across two places is
        exactly the drift that makes a repeated line read as a new one.

        `text` is the tool result's own first line — the query comes from what just
        went wrong, which is the one moment §1.2 argues a lesson is worth reading.
        """
        query = " ".join(str(text or "").split())[:240]
        if not query:
            return ""
        hits = self.search(query, k, why="topk:report")
        lines = [h.line() for h in hits]
        if not lines:
            return ""
        signature = tuple(h.path for h in hits)
        if signature == self._last_wake:
            return ""
        self._last_wake = signature
        fitted = _fit(lines, budget)
        if not fitted:
            return ""
        from ..obs.report import render_you_wrote
        self._carried("report", fitted)
        self.carried_in_report += 1
        return render_you_wrote(fitted, budget=budget)

    def _carried(self, where: str, lines: Iterable[str]) -> None:
        """One `op: "carried"` row per message memory actually reached (§1.2).

        `recall` rows already say what was SEARCHED; this says what was CARRIED, and
        the two are different numbers — a search whose set matched the last one carries
        nothing. R-B's `memory_reached_messages` is the count of these rows, which is
        why the counter and the row are written in the same place.
        """
        rows = [str(line) for line in lines if str(line).strip()]
        if not rows:
            return
        self.reached_messages += 1
        self.note("carried", path=None, k=len(rows), hits=len(rows), why=where,
                  hit_paths=[_path_of(line) for line in rows])

    # -- what the harness writes (§1.2) ---------------------------------------

    def identity(self) -> str:
        path = self.root / "identity.md"
        return path.read_text(encoding="utf-8").strip() if path.exists() else ""

    def set_identity(self, text: str) -> WriteResult:
        """Staging's one write. §13 C14: no date and no run id may appear in it.

        Not enforced by inspection — a name could legitimately contain digits — but
        stated here and asserted by `test_memory_files.py`, which is where a rule about
        two days being comparable belongs.
        """
        body = str(text or "").strip() + "\n"
        size = len(body.encode("utf-8"))
        if size > limits.IDENTITY_MAX:
            return self._refuse("remember",
                                f"refused: identity.md may be at most "
                                f"{limits.human(limits.IDENTITY_MAX)}", "too_long",
                                path="identity.md")
        with _WRITE_LOCK:
            (self.root / "identity.md").write_text(body, encoding="utf-8")
        return WriteResult(ok=True, text="identity.md written", path="identity.md")

    def append_journal(self, text: str, date: str | None = None) -> bool:
        """One line into `journal/<date>.md`. L3 reads it; nothing else may (§1.4)."""
        line = fm_mod.one_line(text)
        if not line:
            return False
        path = self.root / "journal" / f"{date or _today()}.md"
        with _WRITE_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            if _bytes(path) + len(line.encode("utf-8")) + 1 > limits.JOURNAL_DAY_MAX:
                return False
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return True

    def journal_text(self, date: str | None = None) -> str:
        path = self.root / "journal" / f"{date or _today()}.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    # -- §2.6's tidying, which P2-D calls at the end of a day -----------------

    def _recall_counts(self, window_days: int = EVICT_WINDOW_DAYS) -> dict[str, int]:
        """How often each path came back from a `recall`, within the window."""
        cutoff = time.time() - window_days * 86400
        counts: dict[str, int] = {}
        for row in self.read_log():
            if row.get("op") != "recall":
                continue
            stamp = str(row.get("ts") or "")
            try:
                when = time.mktime(time.strptime(stamp, "%Y-%m-%dT%H:%M:%S"))
            except ValueError:
                when = time.time()
            if when < cutoff:
                continue
            for path in row.get("hit_paths") or ([row["path"]] if row.get("path") else []):
                counts[str(path)] = counts.get(str(path), 0) + 1
        return counts

    def _least_recalled(self) -> list[Hit]:
        """Lessons ordered coldest first: no recalls, then oldest (§2.6)."""
        counts = self._recall_counts()
        out: list[Hit] = []
        for path in sorted(self.lessons_dir.glob("*.md")):
            rel = f"lessons/{path.name}"
            try:
                fm, body = fm_mod.parse(path.read_text(encoding="utf-8"))
            except (OSError, fm_mod.FrontmatterError):
                continue
            out.append(Hit(path=rel, text=body, kind="lesson",
                           score=counts.get(rel, 0), author=fm.author, tick=fm.tick))
        out.sort(key=lambda h: (h.score, h.tick))
        return out

    def cleanup(self) -> dict[str, Any]:
        """§2.6: merge duplicates, evict the coldest over the cap, into `.attic/`.

        Nothing is unlinked, ever. "The day got worse" is a question you can only ask
        of a memory that still has what it lost, and `.attic/` does not count against
        the 256 KB (§2.6), so keeping it costs the model no room.
        """
        merged: list[str] = []
        evicted: list[str] = []
        with _WRITE_LOCK:
            seen: dict[str, Path] = {}
            for path in sorted(self.lessons_dir.glob("*.md"),
                               key=lambda p: (p.stat().st_mtime, p.name)):
                try:
                    _fm, body = fm_mod.parse(path.read_text(encoding="utf-8"))
                except (OSError, fm_mod.FrontmatterError):
                    continue
                key = _norm(body)
                if key in seen:
                    self._to_attic(path, "duplicate")
                    merged.append(f"lessons/{path.name}")
                    continue
                seen[key] = path
            cold = self._least_recalled()
            over = len(cold) - limits.LESSON_FILES_MAX
            for hit in cold[:max(0, over)]:
                path = self.lessons_dir / Path(hit.path).name
                if path.exists():
                    self._to_attic(path, "lru")
                    evicted.append(hit.path)
        return {"merged": merged, "evicted": evicted}

    def _to_attic(self, path: Path, why: str) -> Path:
        self.attic_dir.mkdir(parents=True, exist_ok=True)
        target = _unique_path(self.attic_dir, path.stem)
        size = _bytes(path)
        os.replace(path, target)
        self.note("evict", path=f"lessons/{path.name}", bytes=size,
                  refused_reason=why, moved_to=f".attic/{target.name}")
        return target


def _path_of(line: str) -> str:
    """`"a lesson — lessons/a-lesson.md"` -> `"lessons/a-lesson.md"`.

    `Hit.line` is `text — path` and §1.2's fourth metric is citations PER PATH, so the
    row has to carry the path and not the sentence. Splitting the rendered line rather
    than threading `Hit` objects through keeps `report_block` returning strings, which
    is what every other block here returns.
    """
    head, sep, tail = str(line).rpartition(" — ")
    return tail.strip() if sep else ""


def _fit(lines: Iterable[str], budget: int) -> list[str]:
    """As many whole lines as fit. A truncated memory is a memory that lies."""
    out: list[str] = []
    used = 0
    for line in lines:
        cost = len(line) + 1
        if used + cost > budget:
            break
        out.append(line)
        used += cost
    return out


# --- the one store a run has (§1.2) ------------------------------------------------

_ACTIVE: MemoryStore | None = None


def set_active(store: MemoryStore | None) -> MemoryStore | None:
    """Wire a run's store in so the four memory tools can find it.

    `ToolCtx` (`tools/spec.py`) carries the loop, the report and the log and nothing
    else, and that module belongs to the PoC's contract; a run-scoped registry here
    means the tools reach their store without a Phase 2 field appearing on a Phase 0
    dataclass. `tools/v2.py` prefers `ctx.memory` if a later phase adds it, so this is
    the fallback and not the interface.
    """
    global _ACTIVE
    previous = _ACTIVE
    _ACTIVE = store
    return previous


def active() -> MemoryStore | None:
    return _ACTIVE

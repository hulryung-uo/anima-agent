"""`library.json` — what is registered, how it is found, and what gets exposed (§5).

Four verbs and one file. `register` adds a row and is the only path in (§4.4 makes the
typing a human's; `scripts/skill_promote.py` calls through to here so that the rule "a
row is added in one place" survives having two front doors). `search` ranks the
registered skills against a query. `expose` picks the six a day opens with. `retire`
takes one out of the exposure without deleting a byte of it.

**Search is the keyword index and not an embedding** (§5.2, and it is a declared
departure from PLAN §3.1-5 — §13 C3). `recall` and `wiki_search` already share
`kb/_textindex.py`, and `kb/tools.py:17-19` wrote down why: "a ranking decided in two
places is a ranking that will disagree in one of them." A third corpus with a fourth
scorer would be that disagreement. The weights here are the wiki's shape — name
dominant, prose behind it — because a skill's name is the thing the model types.

§5.2 also registers the condition for revisiting that: `EMBEDDING_AT` skills in the
index, or a search hit rate (`used`/`searched`) below `EMBEDDING_HIT_RATE`. Both are
counted on the rows so the question can be answered off the file rather than argued.

**Exposure is capped twice and the second cap is a refusal** (§5.3). `SKILL_EXPOSED_MAX`
is how many skills a day may carry; `TOOL_TOTAL_MAX` is how many tools the session may
hold at all, and a request that would cross it comes back as a sentence naming the rule
rather than as a silently shorter list. A silently shorter list is how a day would run
with four skills while `meta.json` said six.

**Today's skill is tomorrow's tool.** Nothing here exposes a skill registered today:
`allowed_tools` is fixed when `ClaudeSDKClient` opens (`llm/claude_sdk.py:296-313`) and
`_check_init` (`:862-882`) demands exactly that set back. §5.3 makes that the mechanism
behind PLAN §9's "**다음 날** L2가 검색·사용" rather than a rule we impose on top of it,
and `choose()` enforces it by refusing an entry promoted on the day being built.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..kb._textindex import _terms, score_terms, weighted_terms
from .check import CheckError
from .spec import SkillArg, SkillMeta, compile_skill

__all__ = [
    "DESCRIPTION_WEIGHT", "EMBEDDING_AT", "EMBEDDING_HIT_RATE", "Entry", "Exposure",
    "GENERATED_ROOT", "LIBRARY_PATH", "Library", "NAME_WEIGHT", "RETIRE_CALLS",
    "RETIRE_DONE_RATE", "SCHEMA", "SKILL_EXPOSED_MAX", "TOOL_TOTAL_MAX",
    "SKILL_GROUP", "read_skill_md", "register", "skill_dir", "tool_groups",
]

REPO_ROOT = Path(__file__).resolve().parents[2]

#: §5.1's index, beside the repo root and not inside `generated/`: the directories are
#: the skills and this file is the statement about which of them are live. A row here
#: and a directory there is the same split `lessons/` and `goals.md` have.
LIBRARY_PATH = REPO_ROOT / "library.json"

#: Where `<name>/skill.py` and `<name>/skill.md` live (§5.1).
GENERATED_ROOT = REPO_ROOT / "anima_agent" / "skills" / "generated"

SCHEMA = "library/1"

#: §5.3's two caps. The first is a policy about a day; the second is a fact about the
#: prompt — 25 tools measured 23,253 B in `runs/warrior_day-20260827-023724/tools.json`,
#: about 930 B each, so 32 is ≈29.8 KB ≈7.4k tokens ≈6.1% of a 121k day.
SKILL_EXPOSED_MAX = 6
TOOL_TOTAL_MAX = 32

#: §5.4's retirement rule. Twelve is two days of one skill at §0.2's measured rate
#: (`equip` 7, `loot` 13); 0.5 is arbitrary and §5.4 says so in as many words — it is a
#: first value, to be corrected in Phase 4 against a distribution that exists.
RETIRE_CALLS = 12
RETIRE_DONE_RATE = 0.5

#: §5.2's registered trigger for revisiting the keyword index.
EMBEDDING_AT = 40
EMBEDDING_HIT_RATE = 0.5

#: §5.3's last line: the `skill` group is DEFINED and not switched on, exactly as
#: `mind` has been since `tools/v2.py:231`. `tools/v3.py` deliberately did not invent it
#: — the members are whichever skills a given day exposed, which is a fact the library
#: has and the tool module does not. Turning a group on is an experiment change.
SKILL_GROUP = "skill"

#: Field weights for the index. The wiki's shape (`kb/wiki.py`: title >> description),
#: read against `name` and the `skill.md` prose that IS the tool description (§5.1).
NAME_WEIGHT = 30
DESCRIPTION_WEIGHT = 8


# =====================================================================================
# where a version lives
# =====================================================================================

def skill_dir(name: str, version: int = 1, *, root: Path | None = None) -> Path:
    """§5.4: v1 is `generated/<name>/`, and every later version splits off below it.

    The tool NAME does not change with the version — the model calls `gear_up` — so the
    directory is the only place the two can be told apart, and they have to be: a day
    run on v1 and a day run on v2 are two conditions, and `authored_from` (§5.1) is
    unreadable if their sources share a path.
    """
    base = (root or GENERATED_ROOT) / name
    return base if int(version) <= 1 else base / f"v{int(version)}"


# =====================================================================================
# `skill.md` — parsed once, here
# =====================================================================================

def read_skill_md(name: str, directory: Path) -> SkillMeta:
    """`skill.md`'s front matter plus its prose (§5.1).

    **The prose IS the tool description.** There is no second copy of it: `library.json`
    stores no description field, and `ToolSpec.description` is built from this file at
    exposure time. A minimal `key: value` reader on purpose — the block is written by
    the harness for a human to read, and pulling a YAML parser in for it would add a
    dependency to code that has to be runnable beside a shard.

    `scripts/skill_gate.py::read_meta` delegates here. Two parsers for one front matter
    is the shape `kb/tools.py:17-19` argues against, one level down.
    """
    md = Path(directory) / "skill.md"
    if not md.exists():
        return SkillMeta(name=name, description=f"{name} (no skill.md beside it)")
    text = md.read_text(encoding="utf-8")
    front: dict[str, str] = {}
    body = text
    if text.startswith("---"):
        _, _, rest = text.partition("---\n")
        block, _, body = rest.partition("---\n")
        for line in block.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                front[key.strip()] = value.strip()
    args = tuple(
        SkillArg(name=a.strip(), type="serial")
        for a in front.get("args", "").strip("[] ").split(",") if a.strip())
    return SkillMeta(name=front.get("name", name), description=body.strip(),
                     args=args, version=int(front.get("version", "1") or 1),
                     extra={k: v for k, v in front.items() if k not in ("name", "version")})


# =====================================================================================
# one row
# =====================================================================================

@dataclass
class Entry:
    """One registered skill at one version — a row of `library.json`.

    Everything here is either provenance (where it came from, what measured it) or a
    counter §5.4's retirement rule reads. **No description**: that is `skill.md`'s, and
    a copy of it in this file would be the copy that goes stale the first time somebody
    edits the prose a reviewer approved.
    """

    name: str
    version: int = 1
    task: str | None = None
    dir: str | None = None
    gate: str | None = None
    scenario: str = "warrior_day"
    fitness: dict = field(default_factory=dict)
    primitives: list = field(default_factory=list)
    calls_max: int = 0
    promoted: str | None = None
    retired: str | None = None
    #: §5.4 counts these off `tool_calls.jsonl`. They start at 0 and not at null so
    #: "never called" and "called and never done" stay two different states.
    calls_total: int = 0
    done_total: int = 0
    #: §5.2's hit rate. `searched` is how often the skill came back from `search`;
    #: `used` is how often the model then called it.
    searched: int = 0
    used: int = 0
    last_called: str | None = None
    extra: dict = field(default_factory=dict)

    # -- identity ------------------------------------------------------------

    @property
    def ref(self) -> str:
        """`gear_up@2` — how `meta.json.skills.exposed` writes a version (§5.4)."""
        return f"{self.name}@{self.version}"

    @property
    def active(self) -> bool:
        return not self.retired

    @property
    def done_rate(self) -> float:
        """Fraction of this skill's rows whose `outcome_kind` was `done` (§5.4).

        A skill nobody has called is 1.0 and not 0.0: the retirement rule reads this
        AND `calls_total >= RETIRE_CALLS`, and a zero here would make "unproven" look
        like "proven bad" to any reader who checked only one of the two.
        """
        if self.calls_total <= 0:
            return 1.0
        return self.done_total / self.calls_total

    @property
    def hit_rate(self) -> float:
        """§5.2's `used`/`searched`. 1.0 when nothing has searched for it yet."""
        if self.searched <= 0:
            return 1.0
        return self.used / self.searched

    @property
    def should_retire(self) -> bool:
        """§5.4's `retire_when`, verbatim: called enough, and done less than half."""
        return self.active and self.calls_total >= RETIRE_CALLS \
            and self.done_rate < RETIRE_DONE_RATE

    def path(self, root: Path | None = None) -> Path:
        if self.dir:
            candidate = Path(self.dir)
            return candidate if candidate.is_absolute() else REPO_ROOT / candidate
        return skill_dir(self.name, self.version, root=root)

    def meta(self, root: Path | None = None) -> SkillMeta:
        """The declaration, read off `skill.md` — never off this row."""
        return read_skill_md(self.name, self.path(root))

    def description(self, root: Path | None = None) -> str:
        return self.meta(root).description

    # -- serialisation -------------------------------------------------------

    def to_json(self) -> dict:
        row = {
            "name": self.name, "version": self.version, "task": self.task,
            "dir": self.dir, "gate": self.gate, "scenario": self.scenario,
            "fitness": self.fitness, "primitives": list(self.primitives),
            "calls_max": self.calls_max, "promoted": self.promoted,
            "retired": self.retired, "calls_total": self.calls_total,
            "done_total": self.done_total, "searched": self.searched,
            "used": self.used, "last_called": self.last_called,
        }
        row.update(self.extra)
        return row

    @classmethod
    def from_json(cls, row: dict) -> "Entry":
        known = {
            "name", "version", "task", "dir", "gate", "scenario", "fitness",
            "primitives", "calls_max", "promoted", "retired", "calls_total",
            "done_total", "searched", "used", "last_called",
        }
        return cls(
            name=str(row.get("name") or ""),
            version=int(row.get("version") or 1),
            task=row.get("task"), dir=row.get("dir"), gate=row.get("gate"),
            scenario=str(row.get("scenario") or "warrior_day"),
            fitness=dict(row.get("fitness") or {}),
            primitives=list(row.get("primitives") or ()),
            calls_max=int(row.get("calls_max") or 0),
            promoted=row.get("promoted"), retired=row.get("retired"),
            calls_total=int(row.get("calls_total") or 0),
            done_total=int(row.get("done_total") or 0),
            searched=int(row.get("searched") or 0),
            used=int(row.get("used") or 0),
            last_called=row.get("last_called"),
            extra={k: v for k, v in row.items() if k not in known})


# =====================================================================================
# what a day is given
# =====================================================================================

@dataclass
class Exposure:
    """`choose()`'s answer: the refusals travel WITH the list (§5.3).

    A caller that only reads `entries` gets a correct short list; a caller that writes
    `meta.json` writes the refusals down beside it, which is what makes "why did this
    day carry four skills" answerable a week later.
    """

    entries: list[Entry] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    base_tools: int = 0

    @property
    def names(self) -> list[str]:
        return [e.name for e in self.entries]

    @property
    def refs(self) -> list[str]:
        """`["gear_up@2", …]` — §5.4's spelling for `meta.json.skills.exposed`."""
        return [e.ref for e in self.entries]

    @property
    def tools_total(self) -> int:
        return self.base_tools + len(self.entries)

    def to_json(self) -> dict:
        return {
            "exposed": self.refs,
            "exposed_max": SKILL_EXPOSED_MAX,
            "tool_total_max": TOOL_TOTAL_MAX,
            "base_tools": self.base_tools,
            "tools_total": self.tools_total,
            "refused": list(self.refused),
        }


def room_for(base_tools: int, wanted: int) -> tuple[int, str | None]:
    """How many skills fit on top of `base_tools`, and the sentence if fewer than asked.

    §5.3's second cap, and it comes back as a REFUSAL rather than a quietly shorter
    list: the rule has a name and a number, and the caller is told both.
    """
    room = max(0, TOOL_TOTAL_MAX - int(base_tools))
    allowed = min(int(wanted), room, SKILL_EXPOSED_MAX)
    if allowed >= wanted:
        return allowed, None
    if room <= 0:
        return 0, (
            f"refused: TOOL_TOTAL_MAX is {TOOL_TOTAL_MAX} and the day already carries "
            f"{base_tools} tools, so no skill can be exposed at all")
    if wanted > SKILL_EXPOSED_MAX and allowed == SKILL_EXPOSED_MAX:
        return allowed, (
            f"refused: SKILL_EXPOSED_MAX is {SKILL_EXPOSED_MAX} and {wanted} were "
            f"asked for — {wanted - allowed} left out")
    return allowed, (
        f"refused: TOOL_TOTAL_MAX is {TOOL_TOTAL_MAX} and {base_tools} tools are "
        f"already exposed, so only {room} of the {wanted} skills asked for fit "
        f"— {wanted - allowed} left out")


def tool_groups(base: dict, exposure: "Exposure") -> dict:
    """`TOOL_GROUPS_V3` plus today's `skill` group. Defined, never enforced (§1.5, §5.3).

    A group is a name for a set of verbs that a gate COULD be hung on; nothing in this
    repo hangs one. Building it here rather than in `tools/v3.py` is the same argument
    §5.1 makes about the description: the membership is a fact about this day's library,
    and a copy of it in the tool module would be the copy that goes stale.
    """
    return dict(base, **{SKILL_GROUP: tuple(e.name for e in exposure.entries)})


# =====================================================================================
# the index
# =====================================================================================

class Library:
    """`library.json`, read and written in one place."""

    def __init__(self, entries: Iterable[Entry] = (), *, path: Path | None = None,
                 root: Path | None = None) -> None:
        self.entries: list[Entry] = list(entries)
        self.path = Path(path) if path is not None else LIBRARY_PATH
        self.root = Path(root) if root is not None else GENERATED_ROOT

    # -- file ----------------------------------------------------------------

    @classmethod
    def read(cls, path: Path | None = None, *, root: Path | None = None) -> "Library":
        target = Path(path) if path is not None else LIBRARY_PATH
        if not target.exists():
            return cls((), path=target, root=root)
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
        return cls((Entry.from_json(r) for r in data.get("skills") or ()),
                   path=target, root=root)

    def to_json(self) -> dict:
        return {"schema": SCHEMA, "skills": [e.to_json() for e in self.entries]}

    def write(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.to_json(), indent=2) + "\n",
                             encoding="utf-8")
        return self.path

    # -- lookup --------------------------------------------------------------

    def __len__(self) -> int:
        return len(self.entries)

    @property
    def active(self) -> list[Entry]:
        return [e for e in self.entries if e.active]

    def get(self, name: str, version: int | None = None) -> Entry | None:
        """The named skill, at `version` or at its highest live version.

        Highest LIVE: a retired v1 under a promoted v2 is a name that still answers,
        and §5.4 retires versions and not names.
        """
        rows = [e for e in self.entries if e.name == name]
        if version is not None:
            return next((e for e in rows if e.version == int(version)), None)
        live = [e for e in rows if e.active]
        return max(live, key=lambda e: e.version) if live else None

    # -- registration --------------------------------------------------------

    def register(self, entry: Entry | dict) -> Entry:
        """Add one row. Refuses a duplicate `(name, version)`; nothing else.

        The three-stage ladder is `scripts/skill_gate.py`'s and the review is
        `scripts/skill_promote.py`'s (§4.4) — re-checking either here would put the
        gate's judgment in two places. What this owns is the index's own invariant:
        one row per name per version.
        """
        row = entry if isinstance(entry, Entry) else Entry.from_json(dict(entry))
        if not row.name:
            raise ValueError("refused: a library row with no name is not a skill")
        clash = self.get(row.name, row.version)
        if clash is not None:
            raise ValueError(
                f"refused: {row.name} v{row.version} is already in "
                f"{self.path.name} (promoted {clash.promoted}) — a new source is a new "
                f"version (§5.4), not a second row at the same one")
        if row.dir is None:
            path = skill_dir(row.name, row.version, root=self.root)
            try:
                row.dir = str(path.relative_to(REPO_ROOT))
            except ValueError:
                row.dir = str(path)
        if row.promoted is None:
            row.promoted = date.today().isoformat()
        self.entries.append(row)
        self.write()
        return row

    # -- retirement ----------------------------------------------------------

    def retire(self, name: str, *, version: int | None = None,
               today: str | None = None, reason: str | None = None) -> Entry | None:
        """§5.4: write the date, keep the files. Undoing it is a person's."""
        row = self.get(name, version)
        if row is None or not row.active:
            return None
        row.retired = today or date.today().isoformat()
        if reason:
            row.extra["retired_reason"] = reason
        self.write()
        return row

    def retire_candidates(self) -> list[Entry]:
        return [e for e in self.entries if e.should_retire]

    def sweep(self, *, today: str | None = None) -> list[Entry]:
        """Retire everything `retire_when` names. §5.4's "승률로, 자동으로"."""
        out = []
        for row in self.retire_candidates():
            row.retired = today or date.today().isoformat()
            row.extra["retired_reason"] = (
                f"done_rate {row.done_rate:.2f} over {row.calls_total} calls "
                f"(§5.4: >= {RETIRE_CALLS} calls and < {RETIRE_DONE_RATE:g})")
            out.append(row)
        if out:
            self.write()
        return out

    # -- search --------------------------------------------------------------

    def search(self, query: str, k: int = 3, *, record: bool = False) -> list[Entry]:
        """§5.2's keyword ranking over name and `skill.md` prose. Retired rows excluded.

        A score of 0 means no overlap at all, and `score_terms` says to treat that as
        "exclude" rather than "rank low" — so a query about mining over a library of
        three combat skills comes back empty instead of coming back wrong.
        """
        terms = _terms(query or "")
        if not terms:
            return []
        scored: list[tuple[int, int, Entry]] = []
        for order, row in enumerate(self.active):
            counts = weighted_terms((row.name.replace("_", " "), NAME_WEIGHT),
                                    (row.description(self.root), DESCRIPTION_WEIGHT))
            score = score_terms(terms, counts)
            if score > 0:
                scored.append((score, -order, row))
        scored.sort(key=lambda t: (-t[0], -t[1]))
        out = [row for _s, _o, row in scored[:max(0, int(k))]]
        if record and out:
            for row in out:
                row.searched += 1
            self.write()
        return out

    # -- exposure ------------------------------------------------------------

    def choose(self, *, scenario: str = "warrior_day", base_tools: int = 0,
               today: str | None = None, limit: int = SKILL_EXPOSED_MAX) -> Exposure:
        """§5.3's three rules, in §5.3's order, under §5.3's two caps.

        (1) recent win rate, (2) same scenario as the skill's `task.json`, (3) the tie
        goes to whichever has gone longest without being called. Rule 2 is applied as
        the FIRST sort key and not as a filter: a day with two matching skills and four
        idle slots should carry the other four, and a filter would leave the slots
        empty.

        A skill promoted TODAY is refused, with the sentence saying why — §5.3, and the
        constraint is the transport's (`llm/claude_sdk.py:296-313`), not ours.
        """
        stamp = today or date.today().isoformat()
        refused: list[str] = []
        pool: list[Entry] = []
        for row in self.active:
            if row.promoted and str(row.promoted) >= stamp:
                refused.append(
                    f"refused: {row.ref} was promoted {row.promoted} and the session's "
                    f"tool set is fixed when it opens — a skill registered today is "
                    f"exposed tomorrow (§5.3)")
                continue
            pool.append(row)
        # One version per name: the highest live one. Two versions of `gear_up` cannot
        # both be `mcp__uo__gear_up`.
        best: dict[str, Entry] = {}
        for row in pool:
            held = best.get(row.name)
            if held is None or row.version > held.version:
                best[row.name] = row
        ranked = sorted(
            best.values(),
            key=lambda e: (0 if e.scenario == scenario else 1,
                           -e.done_rate,
                           e.last_called or "",
                           e.name))
        allowed, sentence = room_for(base_tools, len(ranked))
        if sentence:
            refused.append(sentence)
        return Exposure(entries=ranked[:allowed], refused=refused,
                        base_tools=int(base_tools))

    def specs(self, entries: Sequence[Entry] | None = None) -> tuple[list, list[str]]:
        """`ToolSpec`s for the chosen entries, and a sentence per one that would not
        compile today.

        The description comes off `skill.md` (§5.1) and the source off `skill.py`; a row
        whose files have drifted apart since the gate is left out with its reason, for
        the same argument `--promote` makes about a source edited after it was measured.
        """
        chosen = list(self.active if entries is None else entries)
        specs, problems = [], []
        for row in chosen:
            directory = row.path(self.root)
            source_path = directory / "skill.py"
            if not source_path.exists():
                problems.append(f"refused: {row.ref} has no skill.py at {directory}")
                continue
            meta = row.meta(self.root)
            built = compile_skill(source_path.read_text(encoding="utf-8"), meta)
            if isinstance(built, CheckError):
                problems.append(f"refused: {row.ref} no longer compiles — "
                                f"{built.sentence}")
                continue
            specs.append(built)
        return specs, problems

    # -- what a finished day says about the index ----------------------------

    def note_day(self, rows: Iterable[dict], *, day: str | None = None) -> dict:
        """Fold one day's `tool_calls.jsonl` into the counters §5.4 reads.

        Only rows whose `tool_name` is a registered skill count, and `done` is counted
        literally: §2.6 makes the runtime compute a skill's `outcome_kind` from its
        primitives, so this is the harness's own word and not the skill's claim about
        itself (§12 R9).
        """
        names = {e.name: e for e in self.entries if e.active}
        tally: dict[str, dict] = {}
        for row in rows:
            name = str(row.get("tool_name") or "")
            entry = names.get(name)
            if entry is None:
                continue
            entry.calls_total += 1
            entry.used += 1
            if row.get("outcome_kind") == "done":
                entry.done_total += 1
            if day:
                entry.last_called = day
            seen = tally.setdefault(name, {"calls": 0, "done": 0})
            seen["calls"] += 1
            seen["done"] += int(row.get("outcome_kind") == "done")
        if tally:
            self.write()
        return tally

    # -- §5.2's registered trigger -------------------------------------------

    def embedding_due(self) -> str | None:
        """The sentence §5.2 promised to be able to say, or `None`.

        Written as a check rather than as a paragraph so that "we should look at
        embeddings now" is a thing the file can answer instead of a thing somebody
        remembers.
        """
        live = self.active
        if len(live) > EMBEDDING_AT:
            return (f"{len(live)} live skills is past EMBEDDING_AT={EMBEDDING_AT} "
                    f"(§5.2) — register the experiment change before adding more")
        searched = sum(e.searched for e in live)
        used = sum(e.used for e in live)
        if searched >= EMBEDDING_AT and used / searched < EMBEDDING_HIT_RATE:
            return (f"search hit rate {used}/{searched} is under "
                    f"{EMBEDDING_HIT_RATE:g} (§5.2) — the keyword index is not finding "
                    f"what the day then calls")
        return None

    # -- the block that goes into meta.json -----------------------------------

    def meta_block(self, exposure: Exposure | None = None) -> dict:
        """§5.3's day condition, in `meta.json`'s shape (R12: a SUB-key, never the top).

        `meta.memory` learned this the hard way — D21 replaced the whole block at the
        end of the day and took `at_start` with it — so the writers on both ends merge
        into what is on disk rather than rebuild it.
        """
        block: dict[str, Any] = {
            "library": str(self.path),
            "registered": len(self.active),
            "retired": len(self.entries) - len(self.active),
        }
        if exposure is not None:
            block.update(exposure.to_json())
        if exposure is not None:
            block["group"] = list(tool_groups({}, exposure)[SKILL_GROUP])
        due = self.embedding_due()
        if due:
            block["embedding_due"] = due
        return block


# =====================================================================================
# module-level front door (the seam `scripts/skill_promote.py` defers to)
# =====================================================================================

def read(path: Path | None = None) -> Library:
    return Library.read(path)


def register(entry: dict | Entry, *, path: Path | None = None) -> dict:
    """`scripts/skill_promote.py` calls this. One writer for `library.json`."""
    library = Library.read(path)
    return library.register(entry).to_json()

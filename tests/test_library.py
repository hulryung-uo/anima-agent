"""`library.json` — registration, search, exposure, versioning, retirement (§5, §10).

Five claims, and each is a decision §5 made rather than a property of any index:

1. **A row is added in one place.** `register` is the only writer, and it refuses a
   second row for the same `(name, version)` — because §5.4 says a changed source is a
   new VERSION, and two rows at one version is how a library forgets which one ran.
2. **The prose in `skill.md` IS the tool description, and there is no second copy.**
   `library.json` stores no description at all: `ToolSpec.description` is read off the
   file at exposure time, so editing the paragraph a reviewer approved changes what the
   model is told, and nothing else has to be kept in step.
3. **`TOOL_TOTAL_MAX` is a refusal, not a truncation.** A day that quietly carried four
   skills while `meta.json` said six would be a day nobody could read afterwards, so the
   sentence naming the rule travels with the shorter list.
4. **Today's skill is tomorrow's tool.** `allowed_tools` is fixed when the session opens
   (`llm/claude_sdk.py:296-313`) and `_check_init` (`:862-882`) demands exactly that set
   back — so PLAN §9's "**다음 날** L2가 검색·사용" is enforced by the transport, and
   `choose()` refuses a skill promoted today rather than working around it.
5. **Retirement takes a skill out of the exposure and leaves every byte on disk.** The
   `.attic` rule, one level up: the machine decides to stop using it, a person decides
   whether it is gone.

The search claim is the sixth and it is about a departure: §5.2 uses the keyword index
`recall` and `wiki_search` already share (`kb/_textindex.py`) instead of PLAN §3.1-5's
embeddings, and registers the condition for revisiting that — which `embedding_due()`
answers off the file rather than off somebody's memory.
"""

from __future__ import annotations

import json

import pytest

from anima_agent.skills import tasks as tasks_mod
from anima_agent.skills.library import (
    EMBEDDING_AT,
    Entry,
    Library,
    RETIRE_CALLS,
    SKILL_EXPOSED_MAX,
    TOOL_TOTAL_MAX,
    read_skill_md,
    room_for,
    skill_dir,
)

TODAY = "2026-08-28"
YESTERDAY = "2026-08-27"


# --- a library on disk -----------------------------------------------------------------

def write_skill(root, name: str, *, version: int = 1, description: str | None = None,
                source: str | None = None, extra: str = "") -> "object":
    """One `generated/<name>/` directory: the source, and the prose that names it."""
    directory = skill_dir(name, version, root=root)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "skill.py").write_text(
        source if source is not None else tasks_mod.HAND_SOURCES[name],
        encoding="utf-8")
    body = description if description is not None else tasks_mod.HAND_DESCRIPTIONS[name]
    args = tasks_mod.by_name(name).arg_names if name in {t.name for t in tasks_mod.TASKS} \
        else ()
    (directory / "skill.md").write_text(
        f"---\nname: {name}\nversion: {version}\nauthor: human\n"
        f"args: [{', '.join(args)}]\n{extra}---\n{body}\n", encoding="utf-8")
    return directory


@pytest.fixture
def library(tmp_path):
    """An empty index over a `generated/` root of our own — never the repo's."""
    root = tmp_path / "generated"
    root.mkdir()
    return Library((), path=tmp_path / "library.json", root=root)


def entry(name: str, **kw) -> Entry:
    row = {"name": name, "version": 1, "promoted": YESTERDAY, "task": name,
           "scenario": "warrior_day"}
    row.update(kw)
    return Entry.from_json(row)


# --- registration ----------------------------------------------------------------------

def test_register_writes_one_row_and_the_file_says_which_schema(library):
    write_skill(library.root, "gear_up")
    library.register(entry("gear_up"))

    data = json.loads(library.path.read_text())
    assert data["schema"] == "library/1"
    assert [r["name"] for r in data["skills"]] == ["gear_up"]
    # No description in the index: §5.1's rule that there is exactly one copy of it.
    assert "description" not in data["skills"][0]


def test_a_second_row_at_the_same_version_is_refused_by_name(library):
    write_skill(library.root, "gear_up")
    library.register(entry("gear_up"))

    with pytest.raises(ValueError) as caught:
        library.register(entry("gear_up"))
    sentence = str(caught.value)
    assert sentence.startswith("refused:") and "already in" in sentence
    # The sentence says what to do instead, which is the point of naming the rule.
    assert "a new source is a new version" in sentence and "§5.4" in sentence


def test_a_new_source_is_a_new_version_and_the_directory_splits(library):
    """§5.4. The tool NAME never changes — the model calls `gear_up` — so the directory
    is the only place two sources can be told apart, and `authored_from` needs it."""
    write_skill(library.root, "gear_up", version=1)
    write_skill(library.root, "gear_up", version=2, description="v2 of the same thing.")
    library.register(entry("gear_up", version=1))
    library.register(entry("gear_up", version=2, promoted=YESTERDAY))

    assert skill_dir("gear_up", 1, root=library.root).name == "gear_up"
    assert skill_dir("gear_up", 2, root=library.root).name == "v2"
    # `get` with no version answers with the highest LIVE one.
    assert library.get("gear_up").version == 2
    assert library.get("gear_up", 1).version == 1
    assert library.get("gear_up").ref == "gear_up@2"


def test_only_one_version_of_a_name_is_ever_exposed(library):
    write_skill(library.root, "gear_up", version=1)
    write_skill(library.root, "gear_up", version=2)
    library.register(entry("gear_up", version=1))
    library.register(entry("gear_up", version=2))

    chosen = library.choose(today=TODAY, base_tools=26)
    assert chosen.refs == ["gear_up@2"]


# --- the prose is the description ------------------------------------------------------

def test_the_skill_md_body_becomes_the_tool_description_with_no_second_copy(library):
    write_skill(library.root, "gear_up")
    library.register(entry("gear_up"))

    specs, problems = library.specs()
    assert problems == []
    assert [s.name for s in specs] == ["gear_up"]
    assert specs[0].description == tasks_mod.HAND_DESCRIPTIONS["gear_up"]

    # Edit the paragraph; the tool description follows, and nothing else had to move.
    write_skill(library.root, "gear_up", description="Now it says something else.")
    specs, _ = library.specs()
    assert specs[0].description == "Now it says something else."
    assert "description" not in json.loads(library.path.read_text())["skills"][0]


def test_a_source_that_no_longer_compiles_is_left_out_with_its_reason(library):
    write_skill(library.root, "gear_up")
    library.register(entry("gear_up"))
    (skill_dir("gear_up", 1, root=library.root) / "skill.py").write_text(
        "def gear_up():\n    __import__('os').system('rm -rf /')\n", encoding="utf-8")

    specs, problems = library.specs()
    assert specs == []
    assert len(problems) == 1 and problems[0].startswith("refused: gear_up@1")


def test_the_front_matter_is_parsed_in_exactly_one_place(library):
    """`scripts/skill_gate.py::read_meta` delegates here (§5.1). Two parsers for one
    front matter is a front matter that will be parsed two different ways."""
    import sys
    from pathlib import Path as _Path
    sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / "scripts"))
    import skill_gate  # noqa: PLC0415

    write_skill(library.root, "hunt_one")
    directory = skill_dir("hunt_one", 1, root=library.root)
    assert skill_gate.read_meta("hunt_one", directory) == read_skill_md("hunt_one",
                                                                       directory)
    assert read_skill_md("hunt_one", directory).arg_names == ("serial",)


# --- search ----------------------------------------------------------------------------

def test_search_ranks_on_the_same_index_recall_and_wiki_search_use(library):
    for name in ("gear_up", "hunt_one", "bank_all"):
        write_skill(library.root, name)
        library.register(entry(name))

    assert [e.name for e in library.search("gold into the bank container")] == ["bank_all"]
    assert library.search("wear the armour in my pack")[0].name == "gear_up"
    assert library.search("kill the thing and loot the corpse")[0].name == "hunt_one"


def test_a_query_with_no_overlap_comes_back_empty_rather_than_wrong(library):
    write_skill(library.root, "gear_up")
    library.register(entry("gear_up"))

    assert library.search("smelt ore into ingots at the forge") == []


def test_a_retired_skill_is_not_searchable_and_its_files_stay(library):
    write_skill(library.root, "bank_all")
    library.register(entry("bank_all"))
    assert library.search("bank the gold")

    library.retire("bank_all", today=TODAY, reason="measured")
    assert library.search("bank the gold") == []
    assert (skill_dir("bank_all", 1, root=library.root) / "skill.py").exists()
    assert (skill_dir("bank_all", 1, root=library.root) / "skill.md").exists()
    assert json.loads(library.path.read_text())["skills"][0]["retired"] == TODAY


def test_embedding_due_answers_off_the_file(library):
    """§5.2 registered when to revisit the keyword index. It is a check, not a memory."""
    assert library.embedding_due() is None
    library.entries = [entry(f"s{i}") for i in range(EMBEDDING_AT + 1)]
    assert "EMBEDDING_AT" in (library.embedding_due() or "")

    library.entries = [entry("gear_up", searched=EMBEDDING_AT, used=1)]
    assert "hit rate" in (library.embedding_due() or "")


# --- exposure --------------------------------------------------------------------------

def test_six_is_the_cap_and_the_seventh_gets_a_sentence(library):
    for i in range(8):
        library.entries.append(entry(f"skill_{i}"))

    chosen = library.choose(today=TODAY, base_tools=25)
    assert len(chosen.entries) == SKILL_EXPOSED_MAX == 6
    assert any(f"SKILL_EXPOSED_MAX is {SKILL_EXPOSED_MAX}" in s for s in chosen.refused)


def test_thirty_two_tools_is_a_refusal_sentence_and_not_a_shorter_list(library):
    """§5.3, §12 R7. 25 tools measured 23,253 B; 32 is ≈7.4k tokens, 6.1% of a 121k day.
    The number and the rule are both in the sentence, because a caller that got four
    skills when it asked for six has to be able to say why in `meta.json`."""
    for i in range(6):
        library.entries.append(entry(f"skill_{i}"))

    chosen = library.choose(today=TODAY, base_tools=30)
    assert len(chosen.entries) == 2
    assert chosen.tools_total == TOOL_TOTAL_MAX == 32
    sentence = next(s for s in chosen.refused if "TOOL_TOTAL_MAX" in s)
    assert sentence.startswith("refused:")
    assert "32" in sentence and "30" in sentence and "4 left out" in sentence

    # And at the cap itself, nothing fits at all — with the reason.
    full = library.choose(today=TODAY, base_tools=32)
    assert full.entries == []
    assert "no skill can be exposed at all" in " ".join(full.refused)


def test_room_for_is_the_whole_of_the_arithmetic():
    assert room_for(25, 3) == (3, None)
    assert room_for(25, 6) == (6, None)
    allowed, sentence = room_for(28, 6)
    assert allowed == 4 and "TOOL_TOTAL_MAX" in sentence
    allowed, sentence = room_for(0, 9)
    assert allowed == SKILL_EXPOSED_MAX and "SKILL_EXPOSED_MAX" in sentence


def test_a_skill_registered_today_is_refused_until_tomorrow(library):
    """§5.3, §13 C9: the session's tool set is fixed when it opens, so this is the
    transport enforcing PLAN §9's "the NEXT day", not a rule we added."""
    library.entries.append(entry("gear_up", promoted=TODAY))
    library.entries.append(entry("bank_all", promoted=YESTERDAY))

    chosen = library.choose(today=TODAY, base_tools=25)
    assert chosen.names == ["bank_all"]
    assert any("exposed tomorrow" in s for s in chosen.refused)


def test_exposure_prefers_the_scenario_then_the_win_rate_then_the_coldest(library):
    """§5.3's three rules, in §5.3's order. Rule 2 is a sort key and not a filter — a
    day with two matching skills and four idle slots should still carry four others."""
    library.entries += [
        entry("elsewhere", scenario="bank_trip", calls_total=20, done_total=20),
        entry("winner", calls_total=10, done_total=9, last_called="2026-08-26"),
        entry("loser", calls_total=10, done_total=6, last_called="2026-08-26"),
        entry("cold", calls_total=10, done_total=9, last_called="2026-08-20"),
    ]
    chosen = library.choose(scenario="warrior_day", today=TODAY, base_tools=25)

    assert chosen.names[0] == "cold"          # same rate as `winner`, colder
    assert chosen.names[1] == "winner"
    assert chosen.names[2] == "loser"
    assert chosen.names[3] == "elsewhere"     # wrong scenario, but a slot was free


def test_a_retired_skill_is_never_exposed(library):
    library.entries.append(entry("gear_up"))
    library.entries.append(entry("bank_all", retired=YESTERDAY))

    assert library.choose(today=TODAY, base_tools=25).names == ["gear_up"]


# --- retirement ------------------------------------------------------------------------

def test_retire_when_is_twelve_calls_and_under_half(library):
    """§5.4, verbatim. Twelve is two days at §0.2's measured rate; 0.5 is a first value
    and §5.4 says as much."""
    library.entries += [
        entry("young", calls_total=RETIRE_CALLS - 1, done_total=0),
        entry("good", calls_total=20, done_total=19),
        entry("bad", calls_total=RETIRE_CALLS, done_total=5),
    ]

    assert [e.name for e in library.retire_candidates()] == ["bad"]
    retired = library.sweep(today=TODAY)
    assert [e.name for e in retired] == ["bad"]
    assert library.get("bad") is None
    assert "done_rate 0.42" in library.entries[2].extra["retired_reason"]


def test_a_skill_nobody_called_reads_as_unproven_and_not_as_proven_bad(library):
    fresh = entry("gear_up")
    assert fresh.done_rate == 1.0 and not fresh.should_retire


def test_note_day_counts_the_harnesss_word_for_done(library):
    """§2.6, §12 R9: the runtime computes a skill's `outcome_kind` from its primitives,
    so `done` here is the harness's and never the skill's claim about itself."""
    library.entries.append(entry("gear_up"))
    rows = [{"tool_name": "gear_up", "outcome_kind": "done"},
            {"tool_name": "gear_up", "outcome_kind": "timeout"},
            {"tool_name": "look", "outcome_kind": "done"}]

    tally = library.note_day(rows, day="warrior_day-20260828-000000")
    assert tally == {"gear_up": {"calls": 2, "done": 1}}
    row = library.get("gear_up")
    assert row.calls_total == 2 and row.done_total == 1
    assert row.last_called == "warrior_day-20260828-000000"


# --- the meta block --------------------------------------------------------------------

def test_the_meta_block_carries_the_exposure_and_the_refusals(library):
    for i in range(7):
        library.entries.append(entry(f"skill_{i}"))
    exposure = library.choose(today=TODAY, base_tools=25)

    block = library.meta_block(exposure)
    assert block["registered"] == 7 and block["retired"] == 0
    assert block["exposed"] == [f"skill_{i}@1" for i in range(6)]
    assert block["exposed_max"] == 6 and block["tool_total_max"] == 32
    assert block["tools_total"] == 31
    assert block["refused"]


def test_register_through_the_module_front_door_is_the_same_writer(tmp_path):
    """`scripts/skill_promote.py` calls `library.register`. One writer for the index —
    the seam P3-D left open, closed from this side."""
    from anima_agent.skills import library as library_mod

    path = tmp_path / "library.json"
    row = library_mod.register({"name": "gear_up", "version": 1, "promoted": YESTERDAY},
                               path=path)
    assert row["name"] == "gear_up"
    assert json.loads(path.read_text())["skills"][0]["name"] == "gear_up"


# --- the seam P3-D left, from this side ------------------------------------------------

def test_promote_registers_through_the_library_and_reads_the_scenario(tmp_path,
                                                                      monkeypatch):
    """`scripts/skill_promote.py --promote` is §4.4's human step and the only path into
    the index. It defers here — two writers for `library.json` would disagree eventually
    — and it carries `task.json`'s scenario in, which is what §5.3's second exposure
    rule then reads."""
    import sys
    from pathlib import Path as _Path
    sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / "scripts"))
    import skill_promote  # noqa: PLC0415

    generated = tmp_path / "generated"
    directory = generated / "gear_up"
    directory.mkdir(parents=True)
    (directory / "skill.py").write_text(tasks_mod.HAND_SOURCES["gear_up"],
                                        encoding="utf-8")
    (directory / "skill.md").write_text(
        f"---\nname: gear_up\nversion: 1\nargs: []\n---\n"
        f"{tasks_mod.HAND_DESCRIPTIONS['gear_up']}\n", encoding="utf-8")
    (directory / "task.json").write_text(json.dumps({"name": "gear_up",
                                                     "scenario": "bank_trip"}),
                                         encoding="utf-8")
    (directory / "gate.json").write_text(json.dumps({
        "skill": "gear_up", "version": 1, "passed": True, "task": "gear_up",
        "run_dir": "runs/gate-gear_up-20260828-101500",
        "stage1": {"tally": "3/3", "passed": True},
        "stage2": {"passed": True}, "stage3": {"passed": True, "skill_fitness": 3.41,
                                               "noop_fitness": 0.02},
    }), encoding="utf-8")

    monkeypatch.setattr(skill_promote, "GENERATED", generated)
    monkeypatch.setattr(skill_promote, "LIBRARY_JSON", tmp_path / "library.json")
    row = skill_promote.promote("gear_up", today=TODAY)

    assert row["scenario"] == "bank_trip"
    assert row["fitness"] == {"skill": 3.41, "noop": 0.02}
    written = Library.read(tmp_path / "library.json")
    assert [e.ref for e in written.entries] == ["gear_up@1"]
    # And the second attempt is refused by the index, not by the script.
    with pytest.raises(SystemExit, match="already in"):
        skill_promote.promote("gear_up", today=TODAY)

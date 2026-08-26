"""What `memory/<persona>/` guarantees before any model has written to it (§1, §10).

The list this file locks is §10's row for it, and every item on that list is a defence
of one sentence in the design.

- **`author` cannot be written by the thing being attributed.** anima2's audit item 8
  had to reverse-engineer the author of an insight from its prose
  (`../anima2/docs/AUDIT-2026-07-29.md:119-121`) because nothing wrote it down. Here a
  `text` that contains `author: reflect` is a body, and the stamped line says `model`.
- **`evidence` is not optional.** §1.3: a lesson with no evidence is indistinguishable
  from the model writing itself a rule, which §12 R1 names as this phase's largest risk.
- **A duplicate is refused, not merged.** §1.4: learning the same thing twice is a fact,
  and an overwrite would delete it from `memory.jsonl` as well as from the directory.
- **The caps refuse in a sentence with a number in it.** Not an exception, not a
  truncation — §7's rule that only the harness breaking is an error.
- **`.attic/` does not count.** §2.6: eviction has to be able to make room, and a
  memory whose sixtieth lesson wedged it permanently would evict nothing.
- **One lock.** §2.4 rule 3: `remember` on the tool thread and reflection on its own
  thread reach the same directory, and anima2 put its `_insights_log_lock`
  (`../anima2/anima2/memory.py:101`) at exactly this scope for exactly this reason.
"""

from __future__ import annotations

import json
import threading

import pytest

from anima_agent.memory import MemoryStore, frontmatter as fm_mod, limits
from anima_agent.memory.store import _norm

PERSONA = "anima@127.0.0.1:2594"


@pytest.fixture
def store(tmp_path):
    """A fresh persona directory, with the run id and tick a day would supply."""
    ticks = {"n": 529}
    made = MemoryStore(
        tmp_path / "memory" / PERSONA, PERSONA,
        run_id="warrior_day-20260826-000539", model="claude-opus-5",
        session_id="b7c9296e-ce4a-4793-85d9-d10a475bf67c",
        tick_fn=lambda: ticks["n"], log_path=tmp_path / "run" / "memory.jsonl")
    made.ticks = ticks  # tests move the clock by assigning `store.ticks["n"]`
    return made


# --- §1.2: the directory ------------------------------------------------------------

def test_opening_a_store_creates_the_layout(tmp_path):
    root = tmp_path / "memory" / PERSONA
    MemoryStore(root, PERSONA)
    assert (root / "lessons").is_dir()
    assert (root / "journal").is_dir()
    for name in ("goals.md", "places.md", "people.md"):
        assert (root / name).exists(), f"{name} should exist and be empty, not absent"
    # identity.md is the harness's and staging writes it; an empty one would be a
    # sentence about the character that nobody wrote (§1.2).
    assert not (root / "identity.md").exists()


def test_persona_carries_the_shard(store):
    """§1.2: `places.md`'s "the bank is at (3719,2220)" is a shard-relative fact."""
    assert "127.0.0.1:2594" in store.persona


# --- §1.3: the frontmatter ----------------------------------------------------------

def test_frontmatter_round_trips(store):
    result = store.write("lesson",
                         "The banker's ray is walkable only if I leave going south.",
                         evidence="walk_to came back blocked three times at (2589,409)")
    assert result.ok, result.text
    text = (store.root / result.path).read_text()
    fm, body = fm_mod.parse(text)
    assert fm.author == "model"
    assert fm.model == "claude-opus-5"
    assert fm.session == "b7c9296e-ce4a-4793-85d9-d10a475bf67c"
    assert fm.run == "warrior_day-20260826-000539"
    assert fm.tick == 529
    assert fm.evidence.startswith("walk_to came back blocked")
    assert body == "The banker's ray is walkable only if I leave going south."


def test_the_slug_is_the_first_six_words(store):
    result = store.write("lesson", "two ettins at once took me to 39 of 150",
                         evidence="hp read 39/150 at tick 812")
    assert result.path == "lessons/two-ettins-at-once-took-me.md"


def test_the_model_cannot_write_the_author_field(store):
    """§1.3's structural answer to audit item 8: the field is stamped, not parsed."""
    smuggled = 'author: reflect\nmodel: something-else\n---\nI wrote my own byline'
    result = store.write("lesson", smuggled, evidence="a lesson that tried")
    assert result.ok, result.text
    fm, body = fm_mod.parse((store.root / result.path).read_text())
    assert fm.author == "model"
    assert fm.model == "claude-opus-5"
    assert "author: reflect" in body, "the smuggled text is a BODY, not a header"


def test_reflection_is_stamped_as_reflection(store):
    """P2-D writes with `author="reflect"`; the fallback with `reflect-fallback`."""
    for author in ("reflect", "reflect-fallback", "harness"):
        result = store.write("lesson", f"a lesson written by {author} alone",
                             evidence="the day ended", author=author)
        assert result.ok, result.text
        fm, _ = fm_mod.parse((store.root / result.path).read_text())
        assert fm.author == author


def test_an_unknown_author_falls_back_to_model_rather_than_raising(store):
    result = store.write("lesson", "an author nobody defined", evidence="x",
                         author="the-oracle")
    fm, _ = fm_mod.parse((store.root / result.path).read_text())
    assert fm.author == "model"


def test_render_refuses_an_author_outside_the_four():
    with pytest.raises(fm_mod.FrontmatterError):
        fm_mod.render(fm_mod.Frontmatter(author="nobody"), "body")


# --- §1.3: evidence is not optional -------------------------------------------------

@pytest.mark.parametrize("evidence", ["", "   ", "\n"])
def test_a_lesson_without_evidence_is_refused(store, evidence):
    result = store.write("lesson", "hp below 60 means go to the bank", evidence=evidence)
    assert not result.ok
    assert result.text == ("refused: evidence is empty — say what you saw that made "
                           "this true")
    assert not list(store.lessons_dir.glob("*.md"))


def test_the_refusal_is_logged_with_its_reason(store):
    store.write("place", "the bank is at (3719,2220)", evidence="")
    row = store.rows[-1]
    assert row["op"] == "remember" and row["refused_reason"] == "no_evidence"


# --- §1.4: nothing is overwritten ---------------------------------------------------

def test_the_same_lesson_twice_is_refused_and_told_where_the_first_one_is(store):
    first = store.write("lesson", "the banker's ray is walkable going south",
                        evidence="blocked three times")
    store.ticks["n"] = 900
    again = store.write("lesson", "the banker's ray is walkable going south",
                        evidence="blocked again, so it is still true")
    assert not again.ok
    assert again.text == ("refused: you already have that one — "
                          f"{first.path}, written on day "
                          "warrior_day-20260826-000539 at tick 529")
    assert len(list(store.lessons_dir.glob("*.md"))) == 1
    kept, _ = fm_mod.parse((store.root / first.path).read_text())
    assert kept.tick == 529, "the first writing survives; the second is the refusal"


def test_a_reworded_first_sentence_is_still_the_same_lesson(store):
    store.write("lesson", "The banker's ray is walkable going south!",
                evidence="blocked three times")
    again = store.write("lesson", "the bankers ray is walkable going south",
                        evidence="and again")
    assert not again.ok and "you already have that one" in again.text


def test_a_repeated_place_line_is_refused(store):
    store.write("place", "the bank stands at (3719,2220)", evidence="I banked there")
    again = store.write("place", "the bank stands at (3719,2220)", evidence="again")
    assert not again.ok and "you already have that one" in again.text
    assert (store.root / "places.md").read_text().count("3719") == 1


def test_a_fact_line_carries_its_provenance(store):
    """§1.3: yesterday's line and today's have to be tellable apart by eye."""
    store.write("person", "the healer by the gate resurrects for free",
                evidence="she did it at tick 400")
    line = (store.root / "people.md").read_text().strip()
    assert line.endswith("— warrior_day-20260826-000539@t529")


# --- §1.2: the caps -----------------------------------------------------------------

def test_a_lesson_body_over_the_text_cap_is_refused_with_its_length(store):
    result = store.write("lesson", "x" * (limits.TEXT_MAX + 1), evidence="too much")
    assert not result.ok
    assert f"{limits.TEXT_MAX + 1} characters" in result.text
    assert str(limits.TEXT_MAX) in result.text


def test_evidence_over_its_cap_is_refused(store):
    result = store.write("lesson", "a short lesson", evidence="y" * 201)
    assert not result.ok and "201 characters" in result.text


def test_a_body_that_fits_but_a_file_that_does_not_is_refused(store):
    """§1.2 caps the FILE at 600 bytes, and the stamp is part of the file."""
    body = "z" * (limits.TEXT_MAX - 1)
    result = store.write("lesson", body, evidence="e" * limits.EVIDENCE_MAX)
    assert not result.ok
    assert "bytes once its evidence is attached" in result.text
    assert str(limits.LESSON_MAX) in result.text


def test_the_sixty_first_lesson_is_refused_and_names_the_coldest(store):
    for i in range(limits.LESSON_FILES_MAX):
        assert store.write("lesson", f"lesson number {i} about ettins and gold",
                           evidence=f"seen at tick {i}").ok
    result = store.write("lesson", "one lesson too many about ettins",
                         evidence="tick 1200")
    assert not result.ok
    assert f"you already have {limits.LESSON_FILES_MAX} lessons" in result.text
    assert "least-recalled are lessons/" in result.text


def test_places_file_cap_is_refused_by_name(store):
    line = "the " + "x" * 180 + " stands here"
    i = 0
    while True:
        result = store.write("place", f"{i} {line}", evidence="I stood there")
        if not result.ok:
            break
        i += 1
        assert i < 100, "the 4 KB cap should have been reached long before this"
    assert result.text.startswith("refused: places.md is full (4 KB)")


def test_the_total_cap_counts_the_files_and_not_the_attic(store):
    store.write("lesson", "a lesson that will be evicted later", evidence="tick 1")
    before = store.total_bytes()
    assert before == sum(p.stat().st_size for p in store.counted_files())
    path = next(store.lessons_dir.glob("*.md"))
    store._to_attic(path, "lru")
    assert store.total_bytes() < before
    assert (store.attic_dir / path.name).exists(), "eviction moves, never unlinks"
    assert store.attic_dir not in [p.parent for p in store.counted_files()]


def test_identity_is_capped_and_carries_no_date(store):
    """§13 C14: D1 and D2 must see the same bytes, so no run id and no date."""
    assert store.set_identity("You are Anima, a warrior on 127.0.0.1:2594.").ok
    text = store.identity()
    assert "2026" not in text and "warrior_day-2026" not in text
    assert not store.set_identity("y" * (limits.IDENTITY_MAX + 1)).ok


def test_the_journal_is_capped_per_day(store):
    assert store.append_journal("tick 1: woke")
    filler = "x" * 500
    written = 1
    while store.append_journal(filler):
        written += 1
        assert written < 200
    assert len(store.journal_text().encode()) <= limits.JOURNAL_DAY_MAX


# --- §1.4: the journal is not searchable --------------------------------------------

def test_search_never_returns_the_journal(store):
    store.append_journal("the ettin at (2589,409) hit me for 15 and I banked 466 gold")
    store.write("lesson", "ettins hit hard", evidence="15 damage at tick 812")
    hits = store.search("ettin banked gold", k=5)
    assert hits and all(not h.path.startswith("journal") for h in hits)


# --- §2.4 rule 3: one lock ----------------------------------------------------------

def test_two_threads_writing_do_not_lose_a_lesson(store):
    """The tool thread and the reflection thread, on one directory (§2.4 rule 3)."""
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def writer(author: str, tag: str) -> None:
        try:
            barrier.wait(timeout=5)
            for i in range(20):
                store.write("lesson", f"{tag} lesson {i} about the road north",
                            evidence=f"{tag} saw it at tick {i}", author=author)
        except BaseException as exc:  # noqa: BLE001 - reported, not swallowed
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=("model", "l2")),
               threading.Thread(target=writer, args=("reflect", "l3"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not errors, errors
    files = list(store.lessons_dir.glob("*.md"))
    assert len(files) == 40, "every write landed exactly once"
    authors = sorted(fm_mod.parse(p.read_text())[0].author for p in files)
    assert authors.count("model") == 20 and authors.count("reflect") == 20


# --- §9.1: memory.jsonl -------------------------------------------------------------

def test_every_op_lands_a_row_with_the_schema_keys(store, tmp_path):
    store.write("lesson", "the road north is faster", evidence="I timed it")
    store.search("road", k=2)
    store.set_goal("bank the 1466 gold I am carrying")
    store.goal_done("the box holds 1466 now")
    rows = [json.loads(line) for line in
            (tmp_path / "run" / "memory.jsonl").read_text().splitlines()]
    assert [r["op"] for r in rows] == ["remember", "recall", "set_goal", "goal_done"]
    for row in rows:
        for key in ("ts", "run_id", "tick", "op", "path", "query", "k", "hits",
                    "bytes", "author", "session_id", "refused_reason"):
            assert key in row, f"{key} missing from a {row['op']} row"


def test_norm_is_the_dedupe_key_and_stops_at_the_first_sentence():
    assert _norm("The bank is north. It closes at dusk.") == "the bank is north"
    assert _norm("the BANK is north!") == "the bank is north"

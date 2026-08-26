"""§2.6's tidying: what gets merged, what gets evicted, and what can never be lost.

Tidying is the part of L3 that DELETES, and §2.6 spends most of its length making sure
it does not. Three rules and each one has a reason that outlives the rule:

- **Nothing is unlinked.** Everything evicted goes to `.attic/`, which does not count
  against the 256 KB. "The day got worse" is a question you can only ask of a memory
  that still has what it lost, and B6 asks it by construction.
- **Eviction is by recall, not by age.** A lesson nothing has looked up in five days is
  a lesson that is not doing anything; an old lesson that keeps coming back is the most
  valuable thing in the directory. Ordering by age would evict exactly backwards.
- **`identity.md` and `goals.md` are never candidates.** One of them has to be byte for
  byte identical between D1 and D2 or B6 has an extra variable (§13 C14); the other is
  the sentence B4's verdict reads mechanically (§1.4).

The tests here drive `MemoryStore.cleanup()` — which is what a day-end reflection calls
on its own thread, at the tail of trigger 1's round (§2.6, and `test_reflect.py`'s
`test_the_end_of_the_day_tidies_up_afterwards` for that wiring).
"""

from __future__ import annotations

import pytest

from anima_agent.cognition import ProducerReply, ReflectSnapshot, Reflector
from anima_agent.memory import MemoryStore, limits
from anima_agent.memory import frontmatter as fm_mod


@pytest.fixture
def store(tmp_path):
    memory = MemoryStore(tmp_path / "memory" / "anima@shard", run_id="warrior_day-x",
                         model="claude-opus-5",
                         log_path=tmp_path / "run" / "memory.jsonl")
    memory.set_identity("You are Anima, a warrior on 127.0.0.1:2594.")
    memory.set_goal("bank the gold I am carrying")
    return memory


def fill(store: MemoryStore, n: int, start: int = 0) -> list[str]:
    """`n` lessons through the tool path, so every one has real frontmatter."""
    paths = []
    for i in range(start, start + n):
        result = store.write("lesson", f"Ettins near landmark number {i} come in pairs.",
                             f"saw two of them at tick {i * 7}")
        assert result.ok, result.text
        paths.append(result.path)
    return paths


def plant(store: MemoryStore, slug: str, body: str, *, author: str = "model",
          tick: int = 0, evidence: str = "planted by a test") -> str:
    """A lesson file written straight to disk.

    Needed because `remember` refuses the 61st lesson outright (§1.4's cap), so the
    over-the-cap state §2.6 tidies cannot be reached through the tool. On a real run it
    is reached the way this reaches it: files that were already there when the cap
    changed, or a `.attic` file restored by hand.
    """
    path = store.lessons_dir / f"{slug}.md"
    path.write_text(fm_mod.render(
        fm_mod.Frontmatter(author=author, tick=tick, evidence=evidence,
                           run="warrior_day-x"), body), encoding="utf-8")
    return f"lessons/{path.name}"


def names(store: MemoryStore) -> set[str]:
    return {p.name for p in store.lessons_dir.glob("*.md")}


def evict_rows(store: MemoryStore) -> list[dict]:
    return [row for row in store.rows if row["op"] == "evict"]


# --- the cap (§2.6) ---------------------------------------------------------------------


def test_the_sixty_first_lesson_is_what_makes_tidying_do_anything(store):
    fill(store, limits.LESSON_FILES_MAX)
    assert store.cleanup() == {"merged": [], "evicted": []}

    plant(store, "one-lesson-too-many", "One lesson too many about ettins.")
    assert len(names(store)) == limits.LESSON_FILES_MAX + 1

    result = store.cleanup()
    assert len(result["evicted"]) == 1
    assert len(names(store)) == limits.LESSON_FILES_MAX


def test_the_tool_refuses_the_sixty_first_rather_than_evicting_behind_the_model(store):
    """Tidying is L3's job and it is recorded; `remember` silently making room would be
    a deletion nobody asked for and nothing wrote down (§1.4, §2.6)."""
    fill(store, limits.LESSON_FILES_MAX)
    refusal = store.write("lesson", "One more thing about ettins entirely.",
                          "saw it at tick 900")
    assert refusal.ok is False and refusal.reason == "full"
    assert "least-recalled" in refusal.text
    assert len(names(store)) == limits.LESSON_FILES_MAX


# --- what survives (§2.6) ---------------------------------------------------------------


def test_a_lesson_that_keeps_being_recalled_is_not_the_one_that_goes(store):
    fill(store, limits.LESSON_FILES_MAX)
    kept = plant(store, "the-bankers-ray-is-walkable",
                 "The banker's ray is walkable going south first.")
    # A `recall` that hits it — which is the only thing §2.6 counts as use.
    hits = store.search("banker ray walkable", 3)
    assert kept in [hit.path for hit in hits]

    store.cleanup()
    assert "the-bankers-ray-is-walkable.md" in names(store)


def test_the_coldest_lesson_is_the_one_that_goes(store):
    paths = fill(store, limits.LESSON_FILES_MAX)
    plant(store, "one-lesson-too-many", "One lesson too many about ettins.")
    # Everything but the first has been looked up; the first is the only cold one.
    for path in paths[1:]:
        store.note("recall", query="warm", k=1, hits=1, path=path, hit_paths=[path])
    plant_hit = "lessons/one-lesson-too-many.md"
    store.note("recall", query="warm", k=1, hits=1, path=plant_hit,
               hit_paths=[plant_hit])

    result = store.cleanup()
    assert result["evicted"] == [paths[0]]


def test_identity_and_goals_are_not_candidates_at_all(store):
    fill(store, limits.LESSON_FILES_MAX)
    plant(store, "one-lesson-too-many", "One lesson too many about ettins.")
    identity_before = (store.root / "identity.md").read_bytes()
    goals_before = (store.root / "goals.md").read_bytes()

    store.cleanup()

    assert (store.root / "identity.md").read_bytes() == identity_before
    assert (store.root / "goals.md").read_bytes() == goals_before
    assert store.current_goal().text == "bank the gold I am carrying"


# --- the attic (§2.6) -------------------------------------------------------------------


def test_what_is_evicted_is_moved_and_not_deleted(store):
    fill(store, limits.LESSON_FILES_MAX)
    plant(store, "one-lesson-too-many", "One lesson too many about ettins.")
    result = store.cleanup()

    gone = result["evicted"][0]
    assert not (store.root / gone).exists()
    moved = store.attic_dir / gone.split("/", 1)[1]
    assert moved.exists()
    fm, body = fm_mod.parse(moved.read_text(encoding="utf-8"))
    assert body and fm.author == "model"


def test_the_attic_does_not_count_against_the_total(store):
    fill(store, limits.LESSON_FILES_MAX)
    plant(store, "one-lesson-too-many", "One lesson too many about ettins.")
    before = store.total_bytes()
    store.cleanup()
    after = store.total_bytes()
    assert after < before
    assert sum(p.stat().st_size for p in store.attic_dir.glob("*.md")) > 0
    assert store.total_bytes() == after  # the attic is not in `counted_files`
    counted = [str(p.relative_to(store.root)) for p in store.counted_files()]
    assert all(not name.startswith(".attic") for name in counted)


def test_every_eviction_leaves_a_row_saying_where_it_went(store):
    fill(store, limits.LESSON_FILES_MAX)
    plant(store, "one-lesson-too-many", "One lesson too many about ettins.")
    store.cleanup()

    rows = evict_rows(store)
    assert len(rows) == 1
    row = rows[0]
    assert row["op"] == "evict" and row["refused_reason"] == "lru"
    assert row["moved_to"].startswith(".attic/") and row["bytes"] > 0
    on_disk = store.read_log()
    assert [r for r in on_disk if r["op"] == "evict"], "memory.jsonl has no evict row"


# --- merging duplicates (§2.6) ----------------------------------------------------------


def test_two_files_with_the_same_first_sentence_are_merged_oldest_first(store):
    first = store.write("lesson", "Ettins arrive in pairs near the ridge.",
                        "two at t90")
    assert first.ok
    # Same first sentence, different slug — the shape `remember`'s dedupe cannot catch
    # once a file has been renamed or restored from `.attic/`.
    twin = plant(store, "zz-a-later-copy", "Ettins arrive in pairs near the ridge.")

    result = store.cleanup()

    assert result["merged"] == [twin]
    assert (store.root / first.path).exists()
    assert (store.attic_dir / "zz-a-later-copy.md").exists()
    assert evict_rows(store)[0]["refused_reason"] == "duplicate"


def test_merging_does_not_touch_two_lessons_that_merely_rhyme(store):
    store.write("lesson", "Ettins arrive in pairs near the ridge.", "two at t90")
    store.write("lesson", "Ettins arrive alone by the river.", "one at t120")
    assert store.cleanup() == {"merged": [], "evicted": []}
    assert len(names(store)) == 2


# --- and the same thing through the reflector, which is what actually calls it ----------


class QuietProducer:
    def reflect(self, system: str, user: str) -> ProducerReply:
        return ProducerReply(text="[]", session_id="l3-session")


def test_the_days_last_reflection_is_what_tidies(store, tmp_path):
    fill(store, limits.LESSON_FILES_MAX)
    plant(store, "one-lesson-too-many", "One lesson too many about ettins.")

    reflector = Reflector(store, QuietProducer(), run_id="warrior_day-x",
                          log_path=tmp_path / "run" / "reflection.jsonl")
    meta = reflector.end_of_day(ReflectSnapshot(tick=1200))

    assert len(meta["cleanup"]["evicted"]) == 1
    assert len(names(store)) == limits.LESSON_FILES_MAX
    assert evict_rows(store)


def test_a_reflection_that_is_not_the_end_of_the_day_does_not_tidy(store, tmp_path):
    """§2.6 is the tail of trigger 1 and of nothing else: evicting at noon would take a
    lesson away from a day that is still running and might yet recall it."""
    fill(store, limits.LESSON_FILES_MAX)
    plant(store, "one-lesson-too-many", "One lesson too many about ettins.")

    reflector = Reflector(store, QuietProducer(), run_id="warrior_day-x",
                          log_path=tmp_path / "run" / "reflection.jsonl")
    reflector.maybe_reflect("damage", ReflectSnapshot(tick=0, deaths=0))
    assert reflector.maybe_reflect("death", ReflectSnapshot(tick=300, deaths=1)) is True
    assert reflector.wait_idle(5.0)

    assert reflector.meta()["cleanup"] == {}
    assert len(names(store)) == limits.LESSON_FILES_MAX + 1

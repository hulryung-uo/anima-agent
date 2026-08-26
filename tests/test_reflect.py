"""§2's L3: five triggers, one guard, one parser, and a fallback that says so.

The reason this module is as long as it is: reflection is the one place in the project
where a wrong answer LOOKS like a right one. A lesson written by a heuristic template
and a lesson written by the model are the same shape on disk, they both make `lessons/`
grow, they both ride the next day's wake — and only one of them is evidence that the
model learned anything. So the assertions here are mostly about provenance and about
counting: who wrote it, how many rounds were skipped, what was dropped and why.

Every test drives a real `MemoryStore` against a real directory. A mocked store would
let a lesson "be written" without anything checking that `author` survived the trip,
and that trip is the whole of §2.5 (1).
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from anima_agent.cognition import (
    IMPORTANCE_THRESHOLD,
    MIN_GAP_TICKS,
    HeuristicFallback,
    ProducerReply,
    ReflectSnapshot,
    Reflector,
    ReflectWindow,
    parse_items,
)
from anima_agent.memory import MemoryStore
from anima_agent.memory import frontmatter as fm_mod


# --- doubles ---------------------------------------------------------------------------


class FakeProducer:
    """Answers with whatever it was given, after however long it was told to take."""

    def __init__(self, reply="[]", *, delay: float = 0.0, raises: Exception | None = None,
                 gate: threading.Event | None = None) -> None:
        self.reply = reply
        self.delay = delay
        self.raises = raises
        self.gate = gate
        self.prompts: list[str] = []
        self.systems: list[str] = []
        self.calls = 0
        self.entered = threading.Event()

    def reflect(self, system: str, user: str):
        self.calls += 1
        self.systems.append(system)
        self.prompts.append(user)
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(5.0)
        if self.delay:
            time.sleep(self.delay)
        if self.raises is not None:
            raise self.raises
        reply = self.reply(user) if callable(self.reply) else self.reply
        return ProducerReply(text=reply, session_id="l3-session", model="claude-opus-5",
                             effort="high", cost_usd=0.021)


def items(*pairs) -> str:
    return json.dumps([{"where": where, "text": text, "evidence": evidence}
                       for where, text, evidence in pairs])


ONE_LESSON = items(("lesson", "The banker's ray is walkable going south first.",
                    "walk_to came back blocked three times at (2589,409)"))


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "memory" / "anima@shard", run_id="warrior_day-x",
                       model="claude-opus-5",
                       log_path=tmp_path / "run" / "memory.jsonl")


def reflector(store, producer=None, **kwargs) -> Reflector:
    kwargs.setdefault("log_path", store.root.parent.parent / "run" / "reflection.jsonl")
    return Reflector(store, producer, run_id="warrior_day-x", **kwargs)


def settled(ref: Reflector, timeout: float = 5.0) -> Reflector:
    assert ref.wait_idle(timeout), "reflection never finished"
    return ref


def lessons(store) -> list[tuple[str, str]]:
    """`[(author, body)]` for every lesson on disk, read back through the parser."""
    out = []
    for path in sorted(store.lessons_dir.glob("*.md")):
        fm, body = fm_mod.parse(path.read_text(encoding="utf-8"))
        out.append((fm.author, body))
    return out


# --- §2.2 trigger 1: the end of the day -------------------------------------------------


def test_the_end_of_a_day_always_reflects_even_with_nothing_to_show(store):
    ref = settled(reflector(store, FakeProducer(ONE_LESSON)))
    assert ref.maybe_reflect("day_over", ReflectSnapshot(tick=3)) is True
    settled(ref)
    assert ref.meta()["reasons"] == {"day_over": 1}


def test_the_end_of_the_day_ignores_the_minimum_gap(store):
    """Trigger 5 guards against flooding; the journal is only complete once."""
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("idle", ReflectSnapshot(tick=0))
    settled(ref)
    assert ref.maybe_reflect("day_over", ReflectSnapshot(tick=1)) is True


# --- §2.2 trigger 2: death --------------------------------------------------------------


def test_a_death_reflects_on_the_rising_edge(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    assert ref.maybe_reflect("damage", ReflectSnapshot(tick=0, deaths=0)) is False
    assert ref.maybe_reflect("death", ReflectSnapshot(tick=200, deaths=1)) is True
    settled(ref)
    assert ref.meta()["reasons"] == {"death": 1}


def test_a_death_that_is_still_the_same_death_does_not_reflect_twice(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("damage", ReflectSnapshot(tick=0, deaths=0))
    ref.maybe_reflect("death", ReflectSnapshot(tick=200, deaths=1))
    settled(ref)
    # Same count, a full gap later: the edge is gone and so is the 12 it was worth
    # (§2.2: trigger 2 and the importance table must not fire on one event twice).
    assert ref.maybe_reflect("idle", ReflectSnapshot(tick=400, deaths=1)) is False
    assert ref.meta()["fired"] == 1


# --- §2.2 trigger 3: a big trade --------------------------------------------------------


def test_one_tool_call_that_banks_five_hundred_reflects(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.note_call({"tool_name": "drop_into", "judge_value_after": 0})
    ref.note_call({"tool_name": "drop_into", "judge_value_after": 500})
    assert ref.maybe_reflect("idle", ReflectSnapshot(tick=200, banked=500)) is True
    settled(ref)
    assert ref.meta()["reasons"] == {"big_trade": 1}
    assert ref.meta()["calls_seen"] == 2


def test_taking_gold_back_out_of_the_box_is_not_a_trade(store):
    """§13 C10: B1 d1 pulled 1095 back out to merge it, and an absolute-value rule
    would have called that withdrawal a second big trade on one deposit."""
    ref = reflector(store, FakeProducer(ONE_LESSON))
    for value in (1095, 0):
        ref.note_call({"tool_name": "pick_up", "judge_value_after": value})
    assert ref.maybe_reflect("idle", ReflectSnapshot(tick=200)) is False
    assert ref.meta()["fired"] == 0


def test_a_small_deposit_is_not_a_big_trade(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.note_call({"judge_value_after": 0})
    ref.note_call({"judge_value_after": 499})
    assert ref.maybe_reflect("idle", ReflectSnapshot(tick=200)) is False


# --- §2.2 trigger 4: accumulated importance ---------------------------------------------


def test_importance_accumulates_to_twelve_and_reflects(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("idle", ReflectSnapshot(tick=0))
    # 3 (a reflex) + 5 (LoopWatcher) + 3 (a watcher) + 1 kill = 12.
    loud = ReflectSnapshot(tick=200, reflex_fired=1, kills=1,
                           alarms=("!stalled", "NOTHING LANDS"),
                           alarm_lines=("!stalled x3", "NOTHING LANDS"))
    assert ref.maybe_reflect("watcher", loud) is True
    settled(ref)
    assert ref.meta()["reasons"] == {"importance": 1}


def test_a_quiet_stretch_does_not_reach_the_threshold(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("idle", ReflectSnapshot(tick=0))
    quiet = ReflectSnapshot(tick=200, kills=5, reflex_fired=2)  # 5 + 6 = 11
    assert quiet.kills + 3 * quiet.reflex_fired < IMPORTANCE_THRESHOLD
    assert ref.maybe_reflect("idle", quiet) is False


def test_a_skipped_round_keeps_the_importance_it_counted(store):
    """Folding happens before the decision, so nothing a skipped round saw is lost."""
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("idle", ReflectSnapshot(tick=0))
    ref.maybe_reflect("idle", ReflectSnapshot(tick=10, kills=6))       # too early
    assert ref.meta()["fired"] == 0
    assert ref.maybe_reflect("idle", ReflectSnapshot(tick=200, kills=12)) is True


# --- §2.2 trigger 5: the minimum gap ----------------------------------------------------


def test_nothing_reflects_twice_inside_a_hundred_and_fifty_ticks(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("damage", ReflectSnapshot(tick=0, deaths=0))
    assert ref.maybe_reflect("death", ReflectSnapshot(tick=200, deaths=1)) is True
    settled(ref)
    close = ReflectSnapshot(tick=200 + MIN_GAP_TICKS - 1, deaths=2)
    assert ref.maybe_reflect("death", close) is False
    far = ReflectSnapshot(tick=200 + MIN_GAP_TICKS, deaths=2)
    assert ref.maybe_reflect("death", far) is True
    settled(ref)


# --- §2.4: the guard, and what a skipped round is worth ---------------------------------


def test_a_round_that_arrives_while_one_is_running_is_skipped_and_counted(store):
    gate = threading.Event()
    producer = FakeProducer(ONE_LESSON, gate=gate)
    ref = reflector(store, producer)
    ref.maybe_reflect("damage", ReflectSnapshot(tick=0))
    assert ref.maybe_reflect("day_over", ReflectSnapshot(tick=10)) is True
    assert producer.entered.wait(5.0)
    assert ref.busy is True
    assert ref.maybe_reflect("day_over", ReflectSnapshot(tick=20)) is False
    assert ref.meta()["skipped"] == 1
    gate.set()
    settled(ref)
    assert ref.meta()["fired"] == 1


def test_a_round_that_was_not_due_is_not_counted_as_skipped(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("idle", ReflectSnapshot(tick=0))
    assert ref.maybe_reflect("idle", ReflectSnapshot(tick=1)) is False
    assert ref.meta()["skipped"] == 0


def test_the_window_is_a_snapshot_so_the_day_moving_does_not_leak_in(store):
    """§2.4 rule 2. The worker holds strings; the day can write all it likes."""
    gate = threading.Event()
    producer = FakeProducer(ONE_LESSON, gate=gate)
    store.append_journal("t100 walked to the bank")
    ref = reflector(store, producer)
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=100))
    assert producer.entered.wait(5.0)
    store.append_journal("t400 killed an ettin")
    gate.set()
    settled(ref)
    prompt = producer.prompts[0]
    assert "walked to the bank" in prompt
    assert "killed an ettin" not in prompt


def test_a_second_reflection_reads_only_what_happened_since_the_first(store):
    producer = FakeProducer(ONE_LESSON)
    ref = reflector(store, producer)
    store.append_journal("t10 first thing")
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=10))
    settled(ref)
    store.append_journal("t300 second thing")
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    assert "first thing" in producer.prompts[0]
    assert "first thing" not in producer.prompts[1]
    assert "second thing" in producer.prompts[1]


# --- §2.3: what it reads, and what it is allowed to write -------------------------------


def test_reflection_reads_the_journal_the_goal_and_what_it_wrote_before(store):
    store.set_goal("bank the 1466 gold I am carrying")
    store.write("lesson", "Ettins hit for fifteen at a time.", "took 15 twice at t90")
    store.append_journal("t200 the box holds 1466")
    producer = FakeProducer(ONE_LESSON)
    ref = reflector(store, producer)
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=200, banked=1466, kills=3))
    settled(ref)
    prompt = producer.prompts[0]
    assert "bank the 1466 gold" in prompt
    assert "Ettins hit for fifteen" in prompt
    assert "the box holds 1466" in prompt
    assert "banked 1466" in prompt and "3 kill(s)" in prompt


def test_reflection_never_sets_a_goal_even_when_the_model_asks_for_one(store):
    store.set_goal("kill three more ettins")
    reply = json.dumps([{"where": "goal", "text": "go to the bank", "evidence": "x"},
                        {"where": "lesson", "text": "Ettins come in pairs.",
                         "evidence": "two at t90"}])
    ref = reflector(store, FakeProducer(reply))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=200))
    settled(ref)
    assert store.current_goal().text == "kill three more ettins"
    assert [body for _author, body in lessons(store)] == ["Ettins come in pairs."]
    assert ref.rows[-1]["dropped_bad_where"] == 1


def test_an_item_with_no_evidence_is_dropped_and_counted(store):
    reply = json.dumps([
        {"where": "lesson", "text": "Never go north.", "evidence": ""},
        {"where": "lesson", "text": "The healer is at the crossroads.",
         "evidence": "resurrected me at t410"},
    ])
    ref = reflector(store, FakeProducer(reply))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=410))
    settled(ref)
    row = ref.rows[-1]
    assert row["dropped_no_evidence"] == 1 and row["parsed"] == 1
    assert ref.meta()["dropped_no_evidence"] == 1
    assert [body for _a, body in lessons(store)] == ["The healer is at the crossroads."]


def test_more_than_three_lessons_are_capped_and_the_excess_is_counted(store):
    reply = items(*[("lesson", f"Lesson number {n} about ettins.", f"saw it at t{n}")
                    for n in range(5)])
    ref = reflector(store, FakeProducer(reply))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=500))
    settled(ref)
    assert len(lessons(store)) == 3
    assert ref.rows[-1]["dropped_over_cap"] == 2


def test_places_and_people_land_as_lines_not_files(store):
    reply = items(
        ("place", "the bank is at (3719,2220)", "walked there at t300"),
        ("person", "the healer by the crossroads resurrects", "raised me at t410"))
    ref = reflector(store, FakeProducer(reply))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=410))
    settled(ref)
    assert lessons(store) == []
    assert "(3719,2220)" in (store.root / "places.md").read_text()
    assert "healer" in (store.root / "people.md").read_text()


def test_a_lesson_the_model_already_has_is_refused_and_counted(store):
    store.write("lesson", "The banker's ray is walkable going south first.",
                "walk_to blocked at (2589,409)")
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    assert ref.meta()["rejected_duplicate"] == 1
    assert len(lessons(store)) == 1


# --- §2.5 (1): the author, which is the whole point -------------------------------------


def test_what_the_model_wrote_is_stamped_reflect(store):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    assert [author for author, _b in lessons(store)] == ["reflect"]
    assert ref.meta()["fallbacks"] == 0


def test_what_the_fallback_wrote_is_stamped_reflect_fallback(store):
    """§2.5 (3) and §8.5 (m). This assertion is the completion criterion for P2-D."""
    ref = reflector(store, FakeProducer("I would rather not answer in JSON."))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300, kills=4, banked=1200))
    settled(ref)
    authors = [author for author, _b in lessons(store)]
    assert authors and set(authors) == {"reflect-fallback"}
    assert ref.meta()["fallbacks"] == 1
    assert ref.rows[-1]["fallback"] is True
    assert ref.rows[-1]["fallback_why"] == "unparseable reply"


def test_a_producer_that_raises_falls_back_rather_than_ending_the_day(store):
    ref = reflector(store, FakeProducer(raises=RuntimeError("no network")))
    assert ref.maybe_reflect("day_over", ReflectSnapshot(tick=300)) is True
    settled(ref)
    assert ref.meta()["fallbacks"] == 1 and ref.meta()["errors"] == 0
    assert ref.rows[-1]["fallback_why"] == "RuntimeError"
    assert [author for author, _b in lessons(store)] == ["reflect-fallback"]


def test_no_producer_at_all_is_the_same_visible_fallback(store):
    ref = reflector(store, None)
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    assert ref.meta()["fallbacks"] == 1
    assert ref.rows[-1]["fallback_why"] == "no producer"


def test_the_fallback_still_has_to_say_what_it_saw(store):
    """Every lesson carries evidence, including the ones the harness authored (§1.3)."""
    ref = reflector(store, FakeProducer("nonsense"))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300, deaths=1, kills=2))
    settled(ref)
    for path in store.lessons_dir.glob("*.md"):
        fm, _body = fm_mod.parse(path.read_text(encoding="utf-8"))
        assert fm.evidence and "harness counters" in fm.evidence


def test_the_fallback_names_the_loop_when_there_was_one():
    snapshot = ReflectSnapshot(tick=300, alarms=("!stalled",),
                               alarm_lines=("!stalled walk_to x3",))
    window = ReflectWindow(why="day_over", tick=300)
    written = HeuristicFallback().insights(window, snapshot)
    assert any("repeated myself" in insight.text for insight in written)


# --- §2.5 (2): reflection.jsonl ---------------------------------------------------------


def test_every_round_leaves_a_row_with_the_raw_reply_in_it(store, tmp_path):
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    path = tmp_path / "run" / "reflection.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    assert len(rows) == 1
    row = rows[0]
    assert row["why"] == "day_over" and row["tick"] == 300
    assert row["session_id"] == "l3-session" and row["effort"] == "high"
    # §2.5: `out_raw` whole, before anything parses it — the commonest shape of "the
    # insight never reached lessons" is a usable reply and a parser that did not take it.
    assert json.loads(row["out_raw"])[0]["where"] == "lesson"
    assert row["written"] == [{"path": row["written"][0]["path"], "author": "reflect",
                               "where": "lesson"}]
    assert row["in_bytes"] > 0 and row["error"] is None
    assert row["cost_usd"] == pytest.approx(0.021)


def test_the_row_records_the_error_when_the_store_is_the_thing_that_breaks(store):
    class BrokenStore:
        root = store.root
        run_id = "warrior_day-x"

        def journal_text(self, *a, **k):
            return ""

        def search(self, *a, **k):
            return []

        def write(self, *a, **k):
            raise OSError("read-only file system")

    ref = reflector(BrokenStore(), FakeProducer(ONE_LESSON))
    assert ref.maybe_reflect("day_over", ReflectSnapshot(tick=300)) is True
    settled(ref)
    assert ref.meta()["errors"] == 1
    assert "OSError" in ref.rows[-1]["error"]
    assert ref.busy is False  # the guard is released, so tomorrow can still reflect


def test_a_reflect_write_is_named_as_one_in_memory_jsonl(store):
    """§9.1: `memory.jsonl` must say whether a file came from the tool or from L3."""
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    ops = [row["op"] for row in store.rows]
    assert "reflect_write" in ops
    written = [row for row in store.rows if row["op"] == "reflect_write"]
    assert written[0]["author"] == "reflect"


# --- §2.4: the end of the day waits -----------------------------------------------------


def test_the_end_of_the_day_waits_for_its_own_reflection(store):
    ref = reflector(store, FakeProducer(ONE_LESSON, delay=0.2))
    started = time.time()
    meta = ref.end_of_day(ReflectSnapshot(tick=1200))
    elapsed = time.time() - started
    assert elapsed >= 0.2, "end_of_day returned before the reflection finished"
    assert meta["joined"] is True and meta["waited_s"] >= 0.2
    assert lessons(store), "the day's last lesson did not survive the join"


def test_the_end_of_the_day_waits_out_a_round_that_was_already_running(store):
    """Non-overlap must not turn trigger 1 into a skip — it is the unskippable one."""
    producer = FakeProducer(ONE_LESSON, delay=0.15)
    ref = reflector(store, producer)
    ref.maybe_reflect("damage", ReflectSnapshot(tick=0))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=200))
    assert producer.entered.wait(5.0)
    meta = ref.end_of_day(ReflectSnapshot(tick=1200))
    assert meta["fired"] == 2 and meta["skipped"] == 0
    assert meta["reasons"]["day_over"] == 2


def test_the_end_of_the_day_tidies_up_afterwards(store):
    """§2.6 runs on the same thread, at the tail of trigger 1's round."""
    for n in range(3):
        store.write("lesson", f"Ettins arrive in pairs number {n}.", f"saw it at t{n}")
    # A duplicate that only `cleanup` can merge: same first sentence, different slug.
    (store.lessons_dir / "a-second-copy.md").write_text(
        fm_mod.render(fm_mod.Frontmatter(author="model", evidence="seen twice"),
                      "Ettins arrive in pairs number 0."), encoding="utf-8")
    ref = reflector(store, FakeProducer("[]"))
    meta = ref.end_of_day(ReflectSnapshot(tick=1200))
    assert meta["cleanup"]["merged"] == ["lessons/a-second-copy.md"]
    assert (store.attic_dir / "a-second-copy.md").exists()


# --- §2.4 / §13 C20: `--memory none` turns this off entirely ----------------------------


def test_a_day_with_no_memory_does_not_reflect_and_says_so(store):
    producer = FakeProducer(ONE_LESSON)
    ref = reflector(store, producer, enabled=False)
    assert ref.maybe_reflect("day_over", ReflectSnapshot(tick=1200)) is False
    assert ref.end_of_day(ReflectSnapshot(tick=1200))["enabled"] is False
    assert producer.calls == 0
    assert lessons(store) == []


def test_a_disabled_reflector_does_not_even_count_tool_calls(store):
    ref = reflector(store, FakeProducer(ONE_LESSON), enabled=False)
    ref.note_call({"judge_value_after": 900})
    assert ref.meta()["calls_seen"] == 0


# --- the parser (§2.3) -------------------------------------------------------------------


def test_the_parser_takes_an_array_out_of_prose_and_code_fences():
    raw = ("Here is what I learned.\n```json\n"
           '[{"where":"lesson","text":"a","evidence":"b"}]\n```\nHope that helps.')
    assert parse_items(raw) == [{"where": "lesson", "text": "a", "evidence": "b"}]


def test_the_parser_strips_thinking_before_it_looks():
    raw = '<think>[{"where":"lesson"}]</think>[{"where":"place","text":"x","evidence":"y"}]'
    assert parse_items(raw) == [{"where": "place", "text": "x", "evidence": "y"}]


@pytest.mark.parametrize("raw", ["", "no array here", "[not json", '{"where":"a"}'])
def test_the_parser_says_none_rather_than_raising_when_there_is_no_array(raw):
    assert parse_items(raw) is None


def test_the_parser_keeps_an_empty_array_apart_from_no_array_at_all():
    """`[]` is §2.3's "a day that taught you nothing"; `None` is a broken contract."""
    assert parse_items("[]") == []
    assert parse_items("I have nothing to add.") is None


def test_an_empty_array_is_a_valid_answer_and_not_a_fallback(store):
    """A day that taught nothing is a real outcome. If it counted as a fallback,
    check (m) would fire on every quiet day and stop meaning anything (§8.5)."""
    ref = reflector(store, FakeProducer("[]"))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    assert ref.meta()["fallbacks"] == 0
    assert ref.rows[-1]["fallback"] is False and ref.rows[-1]["parsed"] == 0
    assert lessons(store) == []


def test_items_that_all_get_dropped_are_still_the_models_answer(store):
    """Everything dropped for want of evidence is a model result with counters on it,
    not a memory-layer defect — so nothing gets stamped `reflect-fallback`."""
    reply = json.dumps([{"where": "lesson", "text": "Never go north.", "evidence": ""}])
    ref = reflector(store, FakeProducer(reply))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    assert ref.meta()["fallbacks"] == 0 and ref.meta()["dropped_no_evidence"] == 1
    assert lessons(store) == []


# --- §2.5 (1): the audit script, which is how a person asks the same question -----------


def _audit(store, run_dir=None):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import memory_audit  # noqa: PLC0415 - the script is not a package

    return memory_audit, memory_audit.audit(store.root, [run_dir] if run_dir else [])


def test_the_audit_counts_lessons_by_who_wrote_them(store, tmp_path):
    store.write("lesson", "A tool result told me the box was closed.", "refused at t640")
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)

    _mod, result = _audit(store)
    assert result.authors == {"model": 1, "reflect": 1, "reflect-fallback": 0,
                              "harness": 0}
    assert "author" not in result.summary().split("\n")[0]
    assert "model 1, reflect 1" in result.summary()


def test_the_audit_says_out_loud_when_a_template_wrote_the_day(store, tmp_path):
    ref = reflector(store, FakeProducer("not JSON at all"))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300, kills=2))
    settled(ref)

    mod, result = _audit(store, tmp_path / "run")
    assert result.authors["reflect-fallback"] >= 1
    assert "§8.5 (m)" in result.summary()
    assert result.reflections["fallbacks"] == 1 and result.reflections["rounds"] == 1
    assert mod.main([str(store.root)]) == 0
    assert mod.main([str(store.root), "--strict"]) == 1


def test_the_audit_notices_a_write_that_never_reached_lessons(store, tmp_path):
    """§2.5's actual question. A row that says it wrote a file and a directory that does
    not have it is the failure this whole layer exists to make visible."""
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    for path in store.lessons_dir.glob("*.md"):
        path.unlink()

    _mod, result = _audit(store, tmp_path / "run")
    assert result.reflections["unreached"], "a lost lesson went unnoticed"
    assert "wrote but not on disk" in result.summary()


def test_the_audit_does_not_call_a_tidied_lesson_lost(store, tmp_path):
    """§2.6 moves a file to `.attic/` on purpose; that is not the same as losing it."""
    ref = reflector(store, FakeProducer(ONE_LESSON))
    ref.maybe_reflect("day_over", ReflectSnapshot(tick=300))
    settled(ref)
    for path in list(store.lessons_dir.glob("*.md")):
        store._to_attic(path, "lru")  # noqa: SLF001 - what `cleanup` does, one file

    _mod, result = _audit(store, tmp_path / "run")
    assert result.reflections["unreached"] == []
    assert result.attic == 1


def test_the_audit_prints_every_lesson_for_a_person_to_read(store):
    """§12 R1's registered response is measurement, not prevention — so the lessons go
    on the screen in full and a human decides whether they have become rules."""
    store.write("lesson", "Do not go to the bank below sixty hit points.",
                "died at 41 hp on the way at t900")
    _mod, result = _audit(store)
    text = result.summary()
    assert "Do not go to the bank below sixty hit points." in text
    assert "evidence: died at 41 hp on the way at t900" in text

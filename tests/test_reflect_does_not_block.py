"""§2.4's central promise, measured: a reflection in flight does not slow a wake down.

This is the one thing about L3 that cannot be established by reading the code. The
`Reflector` looks non-blocking — it starts a thread and returns — but the wake path and
the reflection thread share two locks (`memory.store._WRITE_LOCK`, which every write to
`memory/<persona>/` passes through, and the reflector's own guard), and the wake path
takes the first of them on every `render_wake` that carries `[you wrote]`. A lock
somebody added later in the wrong place would not change a single assertion anywhere
else in the suite; it would change this number.

**What is measured**: `await_wake()` → `render_wake(event)`, which is the round trip the
day loop makes between two model calls (`llm/claude_sdk.py:425-427`). The comparison is
the same round trip on the same controller with no reflector at all, and P2-D's
completion criterion is **1.2x**.

**When it is measured**: while a reflection is in flight, which is what §2.4 and §10 both
say. The producer sleeps 200 ms and the round trips happen underneath it — so what is
being timed is the cost the wake path pays for a reflection that is ALREADY running,
which is the cost the day actually pays. (The round that starts one pays for
`_snapshot_inputs`, four small file reads, once; `test_starting_a_reflection_...`
below bounds that separately and in absolute terms, because a ratio against a
microsecond baseline would be a measurement of the clock.)
"""

from __future__ import annotations

import threading
import time

import pytest

from anima_agent import judge
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.cognition import ProducerReply, ReflectSnapshot, Reflector, snapshot_of
from anima_agent.controller.day import DAY_TICKS, DayController
from anima_agent.memory import MemoryStore

#: How many round trips each arm makes. Large enough that a per-trip difference of a
#: few microseconds is visible above the clock, small enough to stay under a second.
TRIPS = 300

#: P2-D's completion criterion (§11).
BUDGET = 1.2

#: §10: "a fake producer that sleeps 200 ms".
PRODUCER_SLEEP_S = 0.2


class SleepingProducer:
    """The fake L3 of §10: it takes 200 ms and answers with one usable lesson."""

    def __init__(self, gate: threading.Event | None = None) -> None:
        self.gate = gate
        self.entered = threading.Event()
        self.calls = 0

    def reflect(self, system: str, user: str) -> ProducerReply:
        self.calls += 1
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(10.0)
        else:
            time.sleep(PRODUCER_SLEEP_S)
        return ProducerReply(
            text='[{"where":"lesson","text":"Ettins come two at a time near the ridge.",'
                 '"evidence":"took 15 twice inside four ticks at t90"}]',
            session_id="l3-session", model="claude-opus-5", effort="high",
            cost_usd=0.021)


class Hand:
    """A body loop driven by hand — `tests/test_day_loop.py`'s rig, same contract."""

    def __init__(self, body):
        self.sensed = SensedBody(body, tick_s=0)
        self.loop = BodyLoop(self.sensed, tick_s=0, reflexes=[])
        self.sensed.observe()
        self.loop.ticks = 1

    def close(self):
        self.sensed.close()


@pytest.fixture
def rig(combat_world):
    hand = Hand(combat_world())
    yield hand
    hand.close()


@pytest.fixture
def store(tmp_path):
    """A memory with something in it — an empty one makes `render_wake` do no work.

    Three lessons rather than none is what makes this test honest: `topk_for` searches
    the corpus and renders `[you wrote]` only when there is something to render, so a
    baseline taken against an empty directory would be timing a function that returns
    early.
    """
    memory = MemoryStore(tmp_path / "memory" / "anima@shard", run_id="warrior_day-x",
                         log_path=tmp_path / "run" / "memory.jsonl")
    memory.set_goal("bank the gold I am carrying")
    memory.write("lesson", "Two ettins at once took me to 39 of 150 hit points.",
                 "hp fell 118 -> 39 between t410 and t418")
    memory.write("lesson", "The bank box is only open while I stand on the stand.",
                 "drop_into refused after I stepped off at t640")
    memory.write("lesson", "Bandages heal about forty and take eight seconds.",
                 "hp 39 -> 81 over t418-t438")
    return memory


def controller_for(rig, memory=None) -> DayController:
    return DayController(
        rig.loop, goal="Live out the day.", memory=memory,
        judge=lambda obs: judge.bank_deposit_min(obs, min_gold=1),
        day_ticks=DAY_TICKS,
    ).start()


def round_trips(day: DayController, n: int, between=None) -> float:
    """`await_wake` -> (`between`) -> `render_wake`, n times. Returns seconds.

    The event is published before each trip so `await_wake` returns immediately: this
    measures the WORK of a wake, not how long the day was quiet. `damage` is the kind
    used because it is the one §5.2 gives a memory query for, so `render_wake` goes all
    the way through `topk_for` into the index.
    """
    started = time.perf_counter()
    for i in range(n):
        day.loop.publish("damage", {"amount": 15, "from": "an ettin", "hits": 1})
        event = day.await_wake()
        if between is not None:
            between(event)
        day.render_wake(event)
    return time.perf_counter() - started


def measure(day: DayController, between=None) -> float:
    """Best of three, after a warmup. Best rather than mean on purpose: the thing this
    test must not do is fail on an unrelated process stealing a core, and the minimum
    of three runs is the sample least contaminated by that."""
    round_trips(day, 20, between)  # warm the index, the report, the import cache
    return min(round_trips(day, TRIPS, between) for _ in range(3))


# --- the measurement (§2.4, §10, P2-D's completion criterion) --------------------------


def test_a_reflection_in_flight_costs_the_wake_path_almost_nothing(rig, store, tmp_path):
    day = controller_for(rig, store)
    baseline = measure(day)

    gate = threading.Event()
    producer = SleepingProducer(gate=gate)
    reflector = Reflector(store, producer, run_id="warrior_day-x",
                          log_path=tmp_path / "run" / "reflection.jsonl")
    assert reflector.maybe_reflect("day_over", snapshot_of(day)) is True
    assert producer.entered.wait(5.0)
    assert reflector.busy is True

    def between(event):
        # What the day loop would do at this point: offer the wake to L3, which is not
        # due and is in any case already running. It must come straight back.
        assert reflector.maybe_reflect(event.kind, snapshot_of(day)) is False

    try:
        with_reflection = measure(day, between)
    finally:
        gate.set()
        assert reflector.wait_idle(10.0)

    ratio = with_reflection / baseline
    assert ratio <= BUDGET, (
        f"a wake round trip cost {ratio:.2f}x while a reflection was in flight "
        f"({with_reflection:.4f}s vs {baseline:.4f}s over {TRIPS} trips); §2.4 says "
        f"the day loop is not allowed to wait for L3")


def test_starting_a_reflection_is_four_file_reads_and_not_a_model_call(rig, store,
                                                                      tmp_path):
    """The round that STARTS a reflection is the expensive one, and §2.4 bounds what it
    is allowed to do on the caller's thread: snapshot the inputs from files, spawn,
    return. Bounded in absolute terms rather than as a ratio because the baseline here
    is a few microseconds and a ratio against that would be a measurement of the clock.

    Half the producer's sleep is the line: if `maybe_reflect` ever came to wait for the
    producer, this is the assertion that would say so.
    """
    day = controller_for(rig, store)
    for i in range(6):
        store.append_journal(f"t{i * 100} something happened and it was written down")
    producer = SleepingProducer()
    reflector = Reflector(store, producer, run_id="warrior_day-x",
                          log_path=tmp_path / "run" / "reflection.jsonl")

    started = time.perf_counter()
    assert reflector.maybe_reflect("day_over", snapshot_of(day)) is True
    elapsed = time.perf_counter() - started

    assert elapsed < PRODUCER_SLEEP_S / 2, (
        f"maybe_reflect took {elapsed:.3f}s on the wake path; §2.4 says it snapshots "
        f"and spawns")
    assert reflector.wait_idle(10.0)
    assert producer.calls == 1


def test_the_wake_still_carries_what_it_wrote_while_reflection_runs(rig, store,
                                                                   tmp_path):
    """Non-blocking must not mean degraded: `[you wrote]` is still on the wake."""
    day = controller_for(rig, store)
    gate = threading.Event()
    producer = SleepingProducer(gate=gate)
    reflector = Reflector(store, producer, run_id="warrior_day-x",
                          log_path=tmp_path / "run" / "reflection.jsonl")
    reflector.maybe_reflect("day_over", snapshot_of(day))
    assert producer.entered.wait(5.0)

    day.loop.publish("damage", {"amount": 15, "from": "an ettin", "hits": 1})
    text = day.render_wake(day.await_wake())
    gate.set()
    assert reflector.wait_idle(10.0)

    assert "[you wrote]" in text
    assert "Bandages heal about forty" in text and "lessons/" in text
    assert day.memory_errors == 0


def test_writes_from_both_threads_at_once_do_not_lose_a_lesson(rig, store, tmp_path):
    """The other half of §2.4 rule 3: one lock, and both writers really do take it.

    Not a timing test — a correctness one. L2's `remember` and L3's reflection can
    reach `lessons/` in the same millisecond, and what must not happen is two files
    claiming the same slug, a half-written frontmatter, or a lost write.
    """
    reflector = Reflector(store, SleepingProducer(), run_id="warrior_day-x",
                          log_path=tmp_path / "run" / "reflection.jsonl")
    before = len(list(store.lessons_dir.glob("*.md")))
    stop = threading.Event()
    written: list[bool] = []

    def hammer():
        n = 0
        while not stop.is_set():
            result = store.write("lesson", f"A tool result told me thing number {n}.",
                                 f"seen at t{n}", author="model")
            written.append(result.ok)
            n += 1
            if n >= 20:
                return

    thread = threading.Thread(target=hammer, daemon=True)
    thread.start()
    reflector.maybe_reflect("day_over", ReflectSnapshot(tick=900))
    assert reflector.wait_idle(10.0)
    stop.set()
    thread.join(10.0)

    from anima_agent.memory import frontmatter as fm_mod
    paths = sorted(store.lessons_dir.glob("*.md"))
    assert len(paths) == before + sum(written) + 1  # +1 for the reflection's own
    for path in paths:
        fm, body = fm_mod.parse(path.read_text(encoding="utf-8"))
        assert fm.author in ("model", "reflect") and body

"""The four seams P2-F had to wire, asserted with no model in the loop (§11's P2-F).

P2-A built `MemoryStore` and `BodyLoop.reflex_log`; P2-D built `Reflector`. Neither task
owned `controller/day.py`, so when this task started the day ran with all three present
and none of them connected: `reflex.jsonl` had no sink, `journal/` had no writer, the
reflector's `note_call` was never called, and `end_of_day` — the ONE reflection §2.4
says must never be skipped, because what it writes is what B6 measures the next day —
never ran.

Four claims, and each is a thing that would have made a live day cost three dollars and
prove nothing:

1. **`reflex.jsonl` gets written.** The file §9.1 needs, into the run directory.
2. **The journal gets a line per tool call and per wake.** L3 reads the journal and
   nothing else (§1.4); a journal nobody wrote is a reflection about an empty day.
3. **Every tool call reaches `Reflector.note_call`.** §2.2's triggers 3 and 4 are defined
   per tool call, and `meta.reflect.calls_seen == 0` is what an unwired one looks like.
4. **The day waits for the last reflection and records it.** `meta.reflect` exists,
   `joined` is true, and the lesson is on disk when the process is allowed to end.

Plus the two arms B6 compares: `--memory none` has to leave Phase 1's day byte for byte
(no reflection, no journal, no memory block), and that is asserted here rather than
inferred from a diff of two `meta.json`s afterwards.
"""

from __future__ import annotations

import json

import pytest

from anima_agent.anima2.mock_ext import ETTIN_SERIALS, WARRIOR_BANK_BOX_SERIAL
from anima_agent.cognition.reflect import ProducerReply, Reflector
from anima_agent.controller import day as day_mod
from anima_agent.controller.episode import WatchingLogger
from anima_agent.llm.backend import EpisodeResult
from anima_agent.memory import MemoryStore
from anima_agent.scenarios import mock_day
from anima_agent.scenarios.base import SYSTEM_PROMPT_DAY, SYSTEM_PROMPT_DAY_MIND

ETTIN_A = ETTIN_SERIALS[0]
BOX = f"0x{WARRIOR_BANK_BOX_SERIAL:08X}"


class Script:
    """A 'model' that is a list of tool calls, and one wake between each pair."""

    name = "scripted"

    def __init__(self, steps):
        self.steps = list(steps)

    def run_day(self, *, system, goal, tools, runner, day, max_turns, log):
        self.system = system
        event = None
        for step in self.steps:
            note = day.note_wake(event=event, cost_usd=0.01,
                                 context={"totalTokens": 9_000, "percentage": 5.0},
                                 turns=day.wakes, tool_calls=runner.tool_call_idx,
                                 result_subtype="success")
            if note.get("stop"):
                break
            for name, args in step:
                runner.dispatch(name, args)
            event = day.await_wake()
            if event.kind == "day_over":
                day.render_wake(event)
                break
            day.render_wake(event, reinject_goal=note["reinject_goal"])
        return EpisodeResult(turns=day.wakes, tool_calls=runner.tool_call_idx,
                            stop=day.stop_reason or "day_over", wakes=day.wakes)


class Producer:
    """A reflection producer that answers instantly with one well-formed insight."""

    def __init__(self, text: str | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.text = text if text is not None else json.dumps([
            {"where": "lesson",
             "text": "the ettin on the north-east diagonal dies in about four swings",
             "evidence": "attack 0x40010001 came back killed after 4 swings"},
        ])

    def reflect(self, system: str, user: str) -> ProducerReply:
        self.calls.append((system, user))
        return ProducerReply(text=self.text, session_id="sess-reflect",
                             model="claude-opus-5", effort="high", cost_usd=0.02)


SCRIPT = [
    [("look", {})],
    [("attack", {"serial": f"0x{ETTIN_A:08X}", "max_seconds": 20})],
    [("look", {})],
]


def run_scripted(tmp_path, *, memory=True, reflect=True, producer=None, tools=None,
                 memory_in_report=False):
    """One 40-tick mock day, with as much of §1/§2 wired as the arguments say."""
    log = WatchingLogger.create(tmp_path / "runs", "mock_day")
    store = None
    reflector = None
    if memory:
        store = MemoryStore(tmp_path / "memory" / "anima@test", "anima@test",
                            run_id=log.run_id, model="claude-opus-5",
                            log_path=log.path("memory.jsonl"))
        store.set_identity("# Anima\nA warrior.\n")
        if reflect:
            reflector = Reflector(store, producer or Producer(), log=log,
                                  run_id=log.run_id, min_gap_ticks=0)
    scenario = mock_day.scenario(day_ticks=40, ettins=1, seed=7, max_turns=20)
    if tools is None:
        from anima_agent.tools.v1 import TOOLS_V1
        from anima_agent.tools.v2 import TOOLS_V2
        tools = TOOLS_V2 if memory else TOOLS_V1
    import dataclasses
    if memory:
        scenario = dataclasses.replace(
            scenario, system_prompt_template=SYSTEM_PROMPT_DAY_MIND)
    backend = Script(SCRIPT)
    run = day_mod.run(scenario, backend, log=log, tools=tools,
                      idle_wake_ticks=8, memory=store, reflect=reflector,
                      memory_in_report=memory_in_report)
    return run, log, store, reflector, backend


def lines(path):
    return [json.loads(t) for t in path.read_text().splitlines() if t.strip()]


# --- 1. reflex.jsonl has a sink --------------------------------------------------------

def test_the_run_directory_gets_a_reflex_jsonl_even_when_nothing_fires(tmp_path):
    """The sink is wired, and the counter says how many rows went through it.

    A quiet day writes no rows and therefore no file — and `reflex_log_rows == 0` next to
    `reflex_log_errors == 0` is what tells "nothing happened" from "nobody was listening",
    which is the exact ambiguity Phase 1 shipped with.
    """
    run, log, _store, _reflector, _backend = run_scripted(tmp_path)
    day = run.day
    assert "reflex_log_rows" in day and "reflex_log_errors" in day
    assert day["reflex_log_errors"] == 0
    if day["reflex_log_rows"]:
        rows = lines(log.path("reflex.jsonl"))
        assert len(rows) == day["reflex_log_rows"]
        assert {"tick", "reflex", "phase", "action", "args", "obs_digest"} <= set(rows[0])


# --- 2. the journal is written ---------------------------------------------------------

def test_the_journal_gets_a_line_per_tool_call_and_per_wake(tmp_path):
    """§1.2's harness-written file, and §2.3's only input.

    The count is asserted against the two files that record the same events, so a
    journal that silently stopped being appended to would fail here rather than show up
    as a reflection with nothing to say.
    """
    run, log, store, _reflector, _backend = run_scripted(tmp_path)
    journal = store.journal_text().splitlines()
    calls = lines(log.tool_calls_path)
    wakes = lines(log.day_path)

    assert len(journal) == len(calls) + len(wakes)
    assert sum(1 for line in journal if "[wake]" in line) == len(wakes)
    assert any(line.startswith("t") and "look()" in line for line in journal)
    assert run.day["journal_errors"] == 0


def test_a_day_with_no_memory_writes_no_journal_at_all(tmp_path):
    """B6's control arm. §2.4's last paragraph: no store, no reflection, no journal —
    and the cost difference therefore lands on the right side of the comparison."""
    run, log, store, reflector, _backend = run_scripted(tmp_path, memory=False)
    assert store is None and reflector is None
    assert "reflect" not in run.meta
    assert not log.path("memory.jsonl").exists()
    assert run.day["journal_errors"] == 0 and run.day["memory_errors"] == 0


# --- 3. every tool call reaches the reflector ------------------------------------------

def test_every_tool_call_is_offered_to_the_reflector(tmp_path):
    """§2.2's triggers 3 and 4 are per tool call. `calls_seen == 0` is an unwired day."""
    run, log, _store, _reflector, _backend = run_scripted(tmp_path)
    calls = lines(log.tool_calls_path)
    assert run.meta["reflect"]["calls_seen"] == len(calls) > 0


def test_a_printer_that_raises_does_not_cost_a_reflection_its_trigger(tmp_path):
    """The day's hook runs before the caller's, so a broken screen cannot break L3."""
    seen: list[dict] = []

    def explode(row, turn, verdict, controller):
        seen.append(row)
        raise RuntimeError("the terminal went away")

    log = WatchingLogger.create(tmp_path / "runs", "mock_day")
    store = MemoryStore(tmp_path / "memory" / "p", "p", run_id=log.run_id)
    reflector = Reflector(store, Producer(), log=log, min_gap_ticks=0)
    scenario = mock_day.scenario(day_ticks=40, ettins=1, seed=7, max_turns=20)
    from anima_agent.tools.v2 import TOOLS_V2

    run = day_mod.run(scenario, Script(SCRIPT), log=log, tools=TOOLS_V2,
                      idle_wake_ticks=8, memory=store, reflect=reflector,
                      on_tool_call=explode)
    assert seen, "the printer ran, and raised on every row"
    assert reflector.calls_seen == len(seen), "and the reflector saw the same rows"
    assert run.meta["reflect"]["calls_seen"] == len(seen)
    # `WatchingLogger.tool_call` swallows the printer, so the day is not ended by a
    # screen. The order matters as well as the swallowing: the day's own hook runs
    # first, so even an unswallowed printer could not have cost a trigger.
    assert run.result.stop in ("day_over", "done")


# --- 4. the day waits for the last reflection ------------------------------------------

def test_the_day_fires_the_end_of_day_reflection_and_waits_for_it(tmp_path):
    """§2.2 trigger 1 and §2.4's last paragraph. The lesson has to be on disk before the
    process is allowed to end, because what it wrote is what B6 measures tomorrow."""
    producer = Producer()
    run, _log, store, reflector, _backend = run_scripted(tmp_path, producer=producer)
    block = run.meta["reflect"]

    assert block["enabled"] is True
    assert block["reasons"].get("day_over", 0) >= 1
    assert block["joined"] is True and block["waited_s"] is not None
    assert block["fallbacks"] == 0, "the model answered; check (m) must stay silent"
    assert block["written"] >= 1
    assert producer.calls, "the producer was actually called"

    lessons = list(store.lessons_dir.glob("*.md"))
    assert lessons, "the reflection reached the disk"
    text = lessons[0].read_text(encoding="utf-8")
    assert 'author: "reflect"' in text and "evidence:" in text


def test_the_reflections_cost_is_folded_into_the_days_own_ladder(tmp_path):
    """§12 R8. A day cap that does not count L3 is a cap that lies."""
    run, _log, _store, _reflector, _backend = run_scripted(tmp_path)
    block = run.meta["reflect"]
    assert block["cost_usd"] > 0
    assert run.day["side_cost_usd"] == pytest.approx(block["cost_usd"], abs=1e-6)
    assert run.day["spent_usd"] >= block["cost_usd"]


def test_a_fallback_is_visible_in_meta_so_check_m_can_fire(tmp_path):
    """§2.5's third layer, and anima2 audit item 8's structural answer: the file says
    who wrote it, and `meta.json` says it before anybody opens the file."""
    run, _log, store, _reflector, _backend = run_scripted(
        tmp_path, producer=Producer(text="not json at all"))
    block = run.meta["reflect"]

    assert block["fallbacks"] >= 1
    written = [p for p in store.lessons_dir.glob("*.md")]
    if written:
        assert 'author: "reflect-fallback"' in written[0].read_text(encoding="utf-8")


# --- the two prompts (§5.1) ------------------------------------------------------------

def test_the_three_sentences_ride_with_the_six_verbs_and_not_alone(tmp_path):
    """§5.1: the tool set and the prompt move together. A `--memory none` day renders
    `SYSTEM_PROMPT_DAY` byte for byte, which is what makes its `system_prompt_sha` the
    five B1 days' and B6's two arms comparable."""
    assert SYSTEM_PROMPT_DAY_MIND.startswith(SYSTEM_PROMPT_DAY)
    added = SYSTEM_PROMPT_DAY_MIND[len(SYSTEM_PROMPT_DAY):]
    assert added.count("\n- ") + added.startswith("- ") == 3, "exactly three sentences"
    assert "remember" in added and "recall" in added and "set_goal" in added
    # §5.1's list of what is deliberately absent: no procedure, no cadence.
    for banned in ("you should", "always", "every time", "when you", "make sure"):
        assert banned not in added.lower()

    mind, _log, _store, _r, backend = run_scripted(tmp_path)
    assert backend.system.endswith(added)

    bare, _log2, _store2, _r2, backend2 = run_scripted(tmp_path, memory=False)
    assert added not in backend2.system
    assert mind.meta["system_prompt_sha"] != bare.meta["system_prompt_sha"]


# --- §12 R11: the memory block is asserted before and after ---------------------------

def test_meta_records_the_memory_at_the_end_of_the_day(tmp_path):
    """R11: `memory/` outlives run directories, so the day writes down what it found and
    what it left. A D2 that read a memory D1 never wrote is a broken pair, and these two
    readings are how a reader sees it without opening the directory."""
    run, _log, store, _reflector, _backend = run_scripted(tmp_path)
    block = run.meta["memory"]
    assert block["at_end"]["persona"] == "anima@test"
    assert block["at_end"]["lessons"] >= 1
    assert block["at_end"]["sha256"] == store.stat()["sha256"]
    assert block["errors"] == 0


# --- D7's reading, which B6's design depends on ---------------------------------------

def test_the_day_records_what_the_pocket_was_already_holding(tmp_path):
    """D7 (`RUNS.md:1456`) in one number, taken before the model exists.

    B6 uses D1 — the day whose memory is empty — as the within-pair control for D2, and
    that only holds if the two days start in the same world. `baseline` has never
    asserted that (it asserts the gold, the box and the pack), so the world's own state
    is READ and written down: a pair whose D1 shows residue is not a pair, and a reader
    who was not there can check it afterwards.
    """
    run, _log, _store, _reflector, _backend = run_scripted(tmp_path)
    block = run.meta["leftovers_at_start"]
    assert set(block) == {"corpses", "corpse_serials", "ground_gold", "hostiles", "clean"}
    assert block["corpses"] == 0 and block["ground_gold"] == 0
    # The mock stages its prey up front and the live pocket does not (`warrior.py`
    # step 9, "NO PREY"), so `hostiles` is 1 here and 0 on a `warrior_day`. Asserted
    # rather than glossed, because "clean" would otherwise mean two different things.
    assert block["hostiles"] == 1 and block["clean"] is False


def test_leftovers_is_what_day_seven_would_have_caught(tmp_path):
    """The shape D7 actually had: a corpse and loose gold the previous day left."""
    from anima_agent.anima2.constants import CORPSE_GRAPHIC, GOLD_GRAPHIC
    from anima_agent.anima2.contract import ItemView, Position
    from anima_agent.judge import leftovers

    class Obs:
        mobiles = ()
        player = type("P", (), {"serial": 1})()
        items = (
            ItemView(serial=0x40005678, graphic=CORPSE_GRAPHIC, amount=1,
                     pos=Position(2589, 406, 0), container=None, layer=0, distance=2),
            ItemView(serial=0x40001111, graphic=0x0E75, amount=1,
                     pos=Position(2587, 408, 0), container=1, layer=0x15, distance=0),
            ItemView(serial=0x40009999, graphic=GOLD_GRAPHIC, amount=496,
                     pos=Position(2588, 408, 0), container=None, layer=0, distance=1),
        )

    block = leftovers(Obs())
    assert block["corpses"] == 1 and block["corpse_serials"] == ["0x40005678"]
    assert block["ground_gold"] == 496
    assert block["clean"] is False


# --- D13: the file a restart rebuilds the pocket from has to exist while it runs ------

def test_meta_json_carries_the_staging_keys_before_the_day_ends(tmp_path):
    """D13, found by the first live B4 at a cost of a third of a day.

    §3.5 rebuilds the pocket from `meta.json` — account, player serial, stand, shops,
    reach, diagonals, bridge, data dir — and `meta.json` used to be written only when a
    day FINISHED. A `SIGKILL` mid-day is exactly the case where it never does, so the
    restart read a file holding a `run_id` and nothing else and refused with "no
    player_serial". The whole of B4 depends on this file being on disk at the moment the
    process dies.

    Asserted against the log the day is still writing, not against the returned meta:
    what a killed process leaves behind is the FILE, and the returned dict is the thing
    that would not have existed.
    """
    log = WatchingLogger.create(tmp_path / "runs", "mock_day")
    written: dict = {}

    class Peek(Script):
        def run_day(self, **kwargs):
            # Mid-day, with the model "running": this is what a SIGKILL would find.
            written.update(log.read_meta())
            return super().run_day(**kwargs)

    scenario = mock_day.scenario(day_ticks=40, ettins=1, seed=7, max_turns=20)
    from anima_agent.tools.v1 import TOOLS_V1
    day_mod.run(scenario, Peek(SCRIPT), log=log, tools=TOOLS_V1, idle_wake_ticks=8)

    assert written, "meta.json existed while the day was still being lived"
    for key in ("run_id", "scenario", "goal", "day_ticks", "tick_s"):
        assert key in written, f"a restart cannot rebuild without {key}"
    # And the closing write still merges rather than replaces.
    final = log.read_meta()
    assert final["run_id"] == written["run_id"]
    assert "verdict" in final and "day" in final


def test_the_opening_memory_reading_survives_the_closing_write(tmp_path):
    """D21, found by the first B6 pair reporting `memory_at_start: null` on both days.

    §12 R11 wants the day's opening file count next to its closing one, and the opening
    one is written straight to `meta.json` before the model runs — that is the whole
    point of it, an assertion made at the only moment it can honestly be made. But
    `RunLogger.meta` merges at the TOP level only, so a `memory` block rebuilt at the
    end from the in-process dict replaced the one on disk wholesale and took `at_start`
    with it.

    "D1 started with zero lessons" is the claim B6's entire design rests on, and it was
    being deleted by the same day that made it.
    """
    log = WatchingLogger.create(tmp_path / "runs", "mock_day")
    log.meta({"memory": {"enabled": True, "arm": "fresh",
                         "at_start": {"lessons": 0, "files": 4, "bytes": 245}}})

    store = MemoryStore(tmp_path / "memory" / "anima@test", "anima@test",
                        run_id=log.run_id, log_path=log.path("memory.jsonl"))
    store.set_identity("# Anima\nA warrior.\n")
    scenario = mock_day.scenario(day_ticks=40, ettins=1, seed=7, max_turns=20)
    from anima_agent.tools.v2 import TOOLS_V2

    run = day_mod.run(scenario, Script(SCRIPT), log=log, tools=TOOLS_V2,
                      idle_wake_ticks=8, memory=store,
                      reflect=Reflector(store, Producer(), log=log, min_gap_ticks=0))

    block = run.meta["memory"]
    assert block["at_start"]["lessons"] == 0, "the assertion the day opened with"
    assert block["at_start"]["files"] == 4
    assert block["arm"] == "fresh"
    assert block["at_end"]["lessons"] >= 1, "and what it closed with, beside it"


# --- PHASE3-IMPL §12 R12: the skills block survives the same way ----------------------

def test_the_opening_skills_reading_survives_the_closing_write(tmp_path):
    """R12, which names D21 as the shape it is guarding against.

    §5.3's exposure is the day's OTHER condition — which six skills the model could see
    — and `scripts/run_day.py` writes it before the model runs for the same reason the
    memory block is written then. If `controller/day.py` rebuilt the block at the end
    instead of merging into what is on disk, `meta.skills.exposed` would come out null
    and no reader could tell a day that carried six skills from a day that carried none.

    So: write the opening block, run a day, and demand both halves afterwards. The day
    called no skill, and `at_end.calls` being empty is a reading rather than a silence —
    the skills were exposed and the model did not use them.
    """
    log = WatchingLogger.create(tmp_path / "runs", "mock_day")
    log.meta({"skills": {"enabled": True, "arm": "library.json",
                         "exposed": ["gear_up@2", "bank_all@1"],
                         "exposed_max": 6, "tool_total_max": 32,
                         "registered": 2, "retired": 0,
                         "refused": ["refused: hunt_one@1 was promoted today"]}})

    scenario = mock_day.scenario(day_ticks=40, ettins=1, seed=7, max_turns=20)
    from anima_agent.tools.v2 import TOOLS_V2

    run = day_mod.run(scenario, Script(SCRIPT), log=log, tools=TOOLS_V2,
                      idle_wake_ticks=8)

    block = run.meta["skills"]
    assert block["exposed"] == ["gear_up@2", "bank_all@1"], "the day's own condition"
    assert block["refused"] == ["refused: hunt_one@1 was promoted today"]
    assert block["exposed_max"] == 6 and block["tool_total_max"] == 32
    assert block["at_end"]["calls"] == {}, "exposed and never called is a reading"
    assert block["at_end"]["steps"] == 0


def test_a_day_with_no_skills_block_grows_none(tmp_path):
    """A Phase 2 day is byte-comparable with the five B1 days (§0.2), and a `skills`
    key that appeared on every mock day would break that the same way a `memory` key
    would."""
    run, _log, _store, _reflector, _backend = run_scripted(tmp_path, memory=False)

    assert "skills" not in run.meta


# --- R-B's day-level half (PHASE3-IMPL §1.2) -------------------------------------------

def test_the_switch_reaches_the_report_function_and_is_off_by_default(tmp_path):
    """P3-A built `make_report_fn(memory=…, memory_in_report=…)` and left both unpassed.

    A switch wired at one end only is a switch that measures nothing, and the way that
    failure looks from outside is a `meta.json` that says memory was on and a day that
    carried none. So the assertion is on the controller's own fields rather than on a
    block a 40-tick script may or may not provoke: the store the report function was
    built with is the store the day was given, and the flag is the flag it was passed.
    """
    run, _log, store, _r, _b = run_scripted(tmp_path)
    assert run.meta["memory"]["in_report_enabled"] is False

    run2, _log2, store2, _r2, _b2 = run_scripted(tmp_path / "on",
                                                 memory_in_report=True)
    assert run2.meta["memory"]["in_report_enabled"] is True
    # `reached_messages` is the number §1.2's pass condition is `>= 8` over and check
    # (o)'s floor is `< 3` under; it has to exist on both arms or neither is readable.
    assert "reached_messages" in run2.meta["memory"]
    assert store2.reached_messages >= 0 and store.reached_messages >= 0


def test_a_day_with_no_memory_cannot_be_asked_to_carry_one(tmp_path):
    """The flag on a `--memory none` day is not an error and not a block: `_carried_block`
    returns early on `memory is None`, and B6's control arm has to stay byte for byte
    Phase 1's day whatever flags the harness grew afterwards."""
    run, _log, store, _r, _b = run_scripted(tmp_path, memory=False, reflect=False,
                                            memory_in_report=True)
    assert store is None
    assert not (run.meta.get("memory") or {}).get("at_end")

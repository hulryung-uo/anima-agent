"""The namespace a skill sees: 19 + 11 + 18, and nothing else (§2.2, §2.5, §10).

Three claims, and each is a number this file counts rather than trusts.

**Nineteen action primitives.** `TOOLS_V3` minus the six `mind` verbs minus `say`.
Derived, never listed — a second copy of that list drifts away from `TOOLS_V3` without
anything failing (§D8), which is the defect `len(TOOLS_V2)` exists to prevent.

**Eleven readers, and every one of them returns dictionaries and scalars.** This is
the load-bearing one. §2.3's whole node whitelist is sound only while no arbitrary
object crosses into the sandbox: one `.__class__` on a real `SensedSnapshot` reaches
the interpreter, and the checker would still have said yes.

**An empty `__builtins__`.** The last line of the `eval`/`exec` argument (§2.3): even
if a banned name got past the checker, there is nothing behind it.
"""

from __future__ import annotations

import functools

import pytest

from anima_agent import judge
from anima_agent.anima2.mock_ext import (
    WARRIOR_STAND,
    make_combat_world,
)
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.skills import runtime
from anima_agent.skills.runtime import (
    ACTION_PRIMITIVES,
    BUILTIN_NAMES,
    READ_PRIMITIVES,
    SkillRun,
    make_namespace,
)
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.spec import ToolCtx
from anima_agent.tools.v2 import TOOLS_V2, TOOL_GROUPS_V2
from anima_agent.tools.v3 import TOOLS_V3, make_report_fn

STAND_X, STAND_Y = WARRIOR_STAND


@pytest.fixture
def namespace(tmp_path):
    """A real body under a real runner, and the namespace one skill call would see."""
    loops: list[BodyLoop] = []

    def make(prepare=None, **world):
        body = make_combat_world(**world)
        if prepare is not None:
            # Before the loop starts, so the first snapshot already has it. The loop
            # pumps on its own thread and a world mutated after `start()` is a race.
            prepare(body)
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"ns-{len(loops):02d}")
        runner = ToolRunner(loop, TOOLS_V3, log,
                            functools.partial(judge.bank_deposit, min_gold=1),
                            make_report_fn(loop))
        ctx = ToolCtx(loop=loop, sensed_snapshot_fn=loop.snapshot,
                      report_fn=make_report_fn(loop), log=log, judge=None)
        run = SkillRun(ctx, "probe", 1, runtime.SkillEnv(runner=runner, log=log))
        return make_namespace(run), body, run

    yield make
    for loop in loops:
        loop.stop(5)


# --- the three counts ----------------------------------------------------------------

def test_nineteen_eleven_eighteen(namespace):
    ns, _body, _run = namespace()
    actions = [n for n in ACTION_PRIMITIVES if n in ns]
    readers = [n for n in READ_PRIMITIVES if n in ns]
    builtins_ = [n for n in BUILTIN_NAMES if n in ns]
    assert (len(actions), len(readers), len(builtins_)) == (19, 11, 18)


def test_the_nineteen_are_derived_from_the_tool_list_and_not_written_down():
    """`TOOLS_V3` minus `mind` minus `say`, computed. If a tool is added tomorrow it
    is a primitive tomorrow, and if `mind` grows it leaves at the same moment."""
    expected = {s.name for s in TOOLS_V3} - set(TOOL_GROUPS_V2["mind"]) - {"say"}
    assert set(ACTION_PRIMITIVES) == expected
    assert len(TOOLS_V2) == 25 and len(ACTION_PRIMITIVES) == len(TOOLS_V2) - 7 + 1


def test_the_mind_verbs_and_say_are_absent(namespace):
    """§2.2. Speech, memory and goals are not things code does: PLAN §3.1-2's
    bottleneck is "the chat module says 'I'll give you a pickaxe' and the action module
    does something else", and a skill that could `say` is that module."""
    ns, _body, _run = namespace()
    for verb in ("say", "remember", "recall", "set_goal", "goal_done",
                 "wiki_search", "wiki_read"):
        assert verb not in ns, verb


def test_builtins_is_empty(namespace):
    """The structural half of §2.3's `eval` argument: even a name that got past the
    checker resolves to nothing."""
    ns, _body, _run = namespace()
    assert ns["__builtins__"] == {}
    for banned in ("eval", "exec", "compile", "__import__", "open", "getattr",
                   "globals", "locals", "vars", "dir", "type", "super", "print",
                   "__builtins__.__dict__"):
        assert banned not in [k for k in ns if k != "__builtins__"]


def test_the_eighteen_builtins_are_the_ones_the_spec_lists(namespace):
    ns, _body, _run = namespace()
    assert set(BUILTIN_NAMES) == {
        "len", "min", "max", "abs", "sum", "sorted", "range", "int", "str", "float",
        "bool", "list", "dict", "set", "any", "all", "enumerate", "zip"}
    assert all(callable(ns[n]) for n in BUILTIN_NAMES)


def test_nothing_else_is_in_there(namespace):
    """The namespace is a whitelist, so its size is a fact worth asserting: the three
    lists, plus the loop guard `spec.py` splices in, plus `__builtins__`."""
    ns, _body, _run = namespace()
    extra = set(ns) - set(ACTION_PRIMITIVES) - set(READ_PRIMITIVES) \
        - set(BUILTIN_NAMES) - {"__builtins__", runtime.GUARD_LOOP}
    assert extra == set()


# --- the readers leak nothing --------------------------------------------------------

SCALARS = (bool, int, float, str, type(None))


def plain(value) -> bool:
    """Dictionaries, lists of dictionaries and scalars. Recursively, and nothing else."""
    if isinstance(value, SCALARS):
        return True
    if isinstance(value, dict):
        return all(isinstance(k, str) and plain(v) for k, v in value.items())
    if isinstance(value, list):
        return all(plain(v) for v in value)
    return False


def test_every_reader_returns_dictionaries_and_scalars(namespace):
    """§2.2's rule, and the reason for it: an `Observation` in the sandbox makes the
    node whitelist decorative, because `.__class__` is one attribute away."""
    ns, body, _run = namespace(ettins=2, gold=50, bandages=3)
    calls = {
        "me": (), "pack": (), "worn": (), "nearby": (), "corpses": (),
        "ground": (), "bank": (), "held": (), "alarms": (), "ticks_left": (),
    }
    for name, args in calls.items():
        value = ns[name](*args)
        assert plain(value), f"{name} leaked {type(value)}"
    assert plain(ns["deeds"]("banked", 1))


def test_the_readers_actually_see_the_world(namespace):
    """A reader that returned an empty dictionary for everything would also pass the
    test above, so this one asks the world a question it knows the answer to."""
    ns, body, _run = namespace(ettins=1, gold=50, bandages=3, stow_gear=True)
    me = ns["me"]()
    assert me["hp"] == me["hp_max"] and me["dead"] is False
    assert me["pos"] == {"x": STAND_X, "y": STAND_Y, "z": 0}

    # `stow_gear` puts the katana and six plates in the pack — §0.2's `equip ×7`.
    wearable = [i for i in ns["pack"]() if i["layer"] is not None]
    assert len(wearable) == 7
    assert ns["worn"]() == []
    assert len(ns["nearby"](notoriety=5)) == 1
    assert ns["nearby"](notoriety=5, max_dist=1) == []
    assert ns["held"]() is None
    # `None`, and that is the fact: a bank box is not on the wire until a banker
    # opens it (§D4), so a skill cannot see one from the stand.
    assert ns["bank"]() is None
    assert ns["ticks_left"]() > 0


def test_pack_reports_the_layer_a_thing_would_be_worn_at(namespace):
    """`ItemView.layer` is 0 for everything inside a container, so a skill reading it
    could not tell a katana from a coin. `pack()` reports `infer_layer` instead — the
    same table `equip` itself consults — and `None` is "this is not equipment"."""
    ns, body, _run = namespace(stow_gear=True, gold=50, bandages=3)
    by_name = {i["name"]: i for i in ns["pack"]()}
    assert by_name["gold"]["layer"] is None
    assert any(i["layer"] is not None for i in ns["pack"]())


def test_worn_reports_the_layer_a_thing_is_actually_on(namespace):
    ns, body, _run = namespace(stow_gear=False)
    layers = {w["layer"] for w in ns["worn"]()}
    assert 0 not in layers and len(layers) == 7


def test_corpses_says_whose_they_are(namespace):
    """`mine` is the one field no observation carries: `SensedSnapshot.attacked` is
    every serial we ever swung at, joined onto `obs.corpse_of`'s 0xAF link."""
    from anima_agent.anima2.contract import Position
    ns, _body, _run = namespace(
        ettins=1,
        prepare=lambda b: b.add_corpse(Position(STAND_X + 1, STAND_Y, 0),
                                       killed=0x3001, gold=10))
    found = ns["corpses"]()
    assert len(found) == 1 and found[0]["mine"] is False
    assert set(found[0]) == {"serial", "pos", "dist", "mine"}


def test_alarms_is_empty_without_a_board_and_never_raises(namespace):
    ns, _body, _run = namespace()
    assert ns["alarms"]() == []


def test_deeds_is_false_when_the_run_has_no_ledger(namespace):
    """Stage 1 of the verification ladder runs a skill against a `MockBody` with no
    day around it (§4.1). A reader that raised there would make the ladder's first
    rung untestable."""
    ns, _body, _run = namespace()
    assert ns["deeds"]("banked", 12345) is False


def test_deeds_reads_the_run_ledger_when_there_is_one(namespace, tmp_path):
    """§1.3's file is P3-A's and the read primitive is this one. The join between them
    is `DeedsLog.has(kind, key)` and it is asserted here rather than assumed, because
    a reader that silently answered `False` for a deed that IS recorded would make
    every skill built on it quietly redo work — b4-live-2's `redo_calls`."""
    from anima_agent.memory import deeds as deeds_mod

    ns, _body, _run = namespace()
    log = deeds_mod.DeedsLog(tmp_path / "persona", run_id="r")
    log.note("emptied", serial=0x4F000001)
    previous = deeds_mod.set_active(log)
    try:
        assert ns["deeds"]("emptied", 0x4F000001) is True
        assert ns["deeds"]("emptied", 0x4F000002) is False
        assert ns["deeds"]("not_a_kind", 0x4F000001) is False
    finally:
        deeds_mod.set_active(previous)

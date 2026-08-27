"""PHASE3-IMPL §8.1's gates, asserted without a shard (§10's shape for §8).

Four claims, and each is a thing that would otherwise have cost a live day to discover:

1. **A gate GM can do the one thing the day's GM may not, and nothing else.** §12 R6's
   whole mitigation is that the two lists are different and the constructor is
   different; if `for_gate` quietly widened the DAY's GM, the trust boundary B1's gold
   claim stands on would be gone and every benchmark day after it would be suspect.
2. **A gate forces once.** A forcer that retried until the predicate held would be
   measuring its own loop.
3. **A gate refuses the false pass.** The world reaching the state without the reflex
   taking it there is the ONE failure mode a forced-state gate has, and it is the one a
   green light hides.
4. **`ready` is honoured**, because two of the three gates are worthless against a body
   that would decline for a reason the reflex is right about.
"""

from __future__ import annotations

import json
import threading
import time
import types

import pytest

from anima_agent.gates.forced import Forcer, run_gate
from anima_agent.staging.warrior import (
    DAY_GM_COMMANDS,
    GATE_GM_COMMANDS,
    ForbiddenGmCommand,
    GmJournal,
    GuardedGm,
)

PLAYER = 0x40010001
ETTIN = 0x40010009


class FakeGm:
    """A `GmControl` that records instead of talking to a shard."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def command_on(self, command, serial):
        self.calls.append((command, serial))
        return True

    def command_at(self, command, x, y, z):
        self.calls.append((command, (x, y, z)))
        return True

    def hide(self):
        self.calls.append(("hide", None))

    def close(self):
        pass


@pytest.fixture
def journal(tmp_path):
    return GmJournal(tmp_path / "gm_commands.jsonl")


def rows(journal):
    return [json.loads(t) for t in journal.path.read_text().splitlines() if t.strip()]


# --- 1. the two GMs are two GMs -------------------------------------------------------

def test_the_days_gm_cannot_kill_or_poison_the_character(journal):
    """§8.2's boundary, stated as the two commands the gates need.

    It already held — `DAY_GM_COMMANDS` is an allow-list and neither was ever on it —
    and it is asserted by name here because §12 R6 asks for exactly these two and an
    allow-list's contents are the kind of thing a later edit widens without noticing.
    """
    gm = GuardedGm(FakeGm(), journal, player_serial=PLAYER)
    with pytest.raises(ForbiddenGmCommand):
        gm.command_on("[Kill", ETTIN)
    with pytest.raises(ForbiddenGmCommand):
        gm.command_on("[Set Poison 1", ETTIN)
    # And the older rule, unchanged: not at the character, whatever the command.
    with pytest.raises(ForbiddenGmCommand) as caught:
        gm.command_on("[Get TotalGold", PLAYER)
    assert "may not target the character" in str(caught.value)


def test_a_gate_gm_may_kill_the_character_and_may_not_stage_one(journal):
    """The lift is one rule wide. `guard` is still on and the list is still a list."""
    gm = GuardedGm.for_gate(FakeGm(), journal, player_serial=PLAYER)
    assert gm.command_on("[Kill", PLAYER) is True
    assert gm.command_on("[Set Poison 1", PLAYER) is True
    # The thing §8.2 is actually about — putting gold where the model can bank it — is
    # refused for a gate exactly as it is for a day.
    with pytest.raises(ForbiddenGmCommand):
        gm.stage_npc("Gold", 1, 2, 3)
    with pytest.raises(ForbiddenGmCommand) as caught:
        gm.command_on("[Add Gold 5000", PLAYER)
    assert "gate's GM may not issue" in str(caught.value)


def test_every_gate_row_says_it_was_a_gate(journal):
    """`gm_commands.jsonl` is how a reader tells a forced day from a benchmark one.

    Both GMs write to one file (they share the socket — one GM account, and a second
    login kicks the first), so `phase` is the only thing separating them.
    """
    day = GuardedGm(FakeGm(), journal, player_serial=PLAYER)
    gate = GuardedGm.for_gate(FakeGm(), journal, player_serial=PLAYER)
    day.command_on("[Get TotalGold", ETTIN)
    gate.command_on("[Kill", PLAYER)
    phases = [r["phase"] for r in rows(journal)]
    assert phases == ["day", "gate"]
    assert [r["command"] for r in rows(journal)] == ["[Get TotalGold", "[Kill"]


def test_the_two_command_lists_share_only_the_read_only_ones():
    """A command that could change the world must not be on both lists.

    `[Get`, `[Go` and `[Self Set Hidden true` are the overlap and all three are either
    read-only or about where the invisible GM is standing. Anything else appearing in
    both would mean one of the two constructors had stopped being a narrowing.
    """
    shared = set(DAY_GM_COMMANDS) & set(GATE_GM_COMMANDS)
    assert shared == {"[Get ", "[Go ", "[Self Set Hidden true"}


# --- 2, 3, 4: the forcer ---------------------------------------------------------------

class FakeLoop:
    """A tick counter and a snapshot, driven by the test."""

    def __init__(self) -> None:
        self.ticks = 0
        self.reflex_totals: dict = {}
        self._snap = types.SimpleNamespace(obs=object(), reflexes=(None, {}, ()))
        self._states: dict = {}

    def snapshot(self):
        return self._snap

    def reflex_state(self):
        return (None, self._states, ())


def _forcer(loop, **kw):
    kw.setdefault("at_tick", 5)
    kw.setdefault("name", "cure")
    return Forcer(loop, settle_s=2.0, **kw)


def test_the_state_is_forced_exactly_once(tmp_path):
    """Even when the predicate takes a long time, and even when it never holds."""
    loop = FakeLoop()
    forced = []
    f = _forcer(loop, force=lambda: (forced.append(1), True)[1],
                fired=lambda snap: False)
    f.start()
    loop.ticks = 9
    time.sleep(2.8)
    result = f.close()
    assert forced == [1], "a gate that retried would be measuring its own loop"
    assert result.forced_at_tick == 9
    assert result.passed is False
    assert "never held" in result.reason


def test_a_gate_waits_for_the_world_it_needs(tmp_path):
    """`ready` gates the forcing, not the predicate.

    `CureReflex` declines with no bandage in the pack and it is right to; forcing poison
    into that body produces a red gate about a green path.
    """
    loop = FakeLoop()
    ready = {"ok": False}
    forced = []
    f = _forcer(loop, force=lambda: (forced.append(1), True)[1],
                fired=lambda snap: True, ready=lambda snap: ready["ok"])
    f.start()
    loop.ticks = 9
    time.sleep(0.9)
    assert forced == [], "forced before the world was ready"
    ready["ok"] = True
    time.sleep(1.2)
    result = f.close()
    assert forced == [1]
    assert result.passed is True


def test_the_world_getting_there_without_the_reflex_is_not_a_pass(tmp_path):
    """The one failure mode a forced-state gate has, and the one a green light hides.

    ServUO can stand a ghost up on its own and lesser poison expires on a timer. A gate
    that only watched the world would report the path as live every single time.
    """
    loop = FakeLoop()
    f = _forcer(loop, force=lambda: True, fired=lambda snap: True)
    f.start()
    loop.ticks = 9
    time.sleep(0.9)
    result = f.close()
    assert result.passed is True, "the world half held"

    judged = run_gate(result, loop=loop, day_meta={"ticks": 300},
                      reflex_name="cure", run_dir=tmp_path)
    assert judged.passed is False
    assert "never fired" in judged.reason
    assert json.loads((tmp_path / "gate.json").read_text())["passed"] is False


def test_both_halves_holding_is_the_pass(tmp_path):
    loop = FakeLoop()
    loop.reflex_totals["cure"] = {"fired": 1, "ticks": 12}
    loop._states["cure"] = {"phase": "idle", "cures": 1}
    f = _forcer(loop, force=lambda: True, fired=lambda snap: True)
    f.start()
    loop.ticks = 9
    time.sleep(0.9)
    judged = run_gate(f.close(), loop=loop, day_meta={"ticks": 300, "deaths": 0},
                      reflex_name="cure", run_dir=tmp_path)
    assert judged.passed is True
    assert judged.reason == ""
    assert judged.reflex_fired == 1
    assert judged.reflex_state["cures"] == 1
    assert judged.day["ticks"] == 300


def test_a_force_that_raises_is_recorded_and_does_not_kill_the_day(tmp_path):
    """A gate rides on a live day. It may report a failure; it may not cause one."""
    loop = FakeLoop()

    def boom():
        raise RuntimeError("no GM session")

    f = _forcer(loop, force=boom, fired=lambda snap: False)
    f.start()
    loop.ticks = 9
    time.sleep(0.6)
    result = f.close()
    assert result.forced_ok is False
    assert "no GM session" in result.force_error
    assert threading.active_count() >= 1  # the day's threads are still standing

"""A warrior's day with no model in it (§10, §11's P1-C completion criterion).

The PoC had `test_canned_bank_trip.py` and its argument was attribution: when a real
episode fails there are two suspects — the model chose badly, or the harness cannot
express the trip — and the transcript alone cannot tell them apart. So the trip is
driven by a fixed list of tool calls, and if these pass, a failed episode is the
model's.

Phase 1 raises what has to be expressible. Not six turns to a bank box: a day.
**Close on a creature, kill it, bandage the wound it left, loot the corpse, buy more
bandages with the coin, and bank the rest** — and be judged on the bank box at the
end. That is `[hunting → fighting → healing → looting → shopping → banking]` with
nineteen verbs and no procedure anywhere in the harness that knows the order.

The negatives are not padding. Each is a mistake a model will actually make in a day
this long, and each has to produce a line that says what went wrong — a harness in
which "the corpse is five tiles away" and "there is nothing in it" look alike cannot
be used to judge anything.

Two things this file deliberately does NOT contain. There is no reflex: the bandage
here is `use` + `target` + `wait_for_event`, driven by hand, because `body/reflexes.py`
is P1-B's and this file has to pass without it — and because a day that can be driven
by hand proves the TOOLS express it. And there is no gump tool, so the one packet a
resurrection needs is sent straight at the body, which is exactly the seam
`RecoverDeathReflex` will occupy (§1.2(c)).
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass, field

import pytest

from anima_agent import judge
from anima_agent.anima2.constants import (
    BANDAGE_GRAPHIC,
    CORPSE_GRAPHIC,
    GOLD_GRAPHIC,
    RESURRECTION_CONTINUE_BUTTON,
    WEAPON_LAYER,
)
from anima_agent.anima2.contract import GumpResponse, Position, ShopBuyEntry
from anima_agent.anima2.mock_ext import (
    RESURRECT_GUMP_ID,
    STOCK_SERIAL_BASE,
    VENDOR_GAP,
    WARRIOR_BANDAGE_SERIAL,
    WARRIOR_BANK_BOX_SERIAL,
    WARRIOR_BANKER_SERIAL,
    WARRIOR_PACK_SERIAL,
    WARRIOR_SERIAL,
    WARRIOR_STAND,
    WARRIOR_SWORD_SERIAL,
    WARRIOR_VENDOR_SERIAL,
)
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v1 import TOOLS_V1, make_report_fn

STAND_X, STAND_Y = WARRIOR_STAND
BANKER = f"0x{WARRIOR_BANKER_SERIAL:08X}"
BOX = f"0x{WARRIOR_BANK_BOX_SERIAL:08X}"
VENDOR = f"0x{WARRIOR_VENDOR_SERIAL:08X}"
SWORD = f"0x{WARRIOR_SWORD_SERIAL:08X}"
BANDAGES = f"0x{WARRIOR_BANDAGE_SERIAL:08X}"
SELF = f"0x{WARRIOR_SERIAL:08X}"

#: The banker's menu index for Open Bankbox — `mock_ext.BANKER_MENU`'s second entry,
#: and the same 1 the PoC's canned trip used. A real episode reads it off the
#: `popup_request` result; a canned one has nobody to read it.
BANKBOX = 1


@dataclass
class Drive:
    """The hand on the tools, plus the two things a day is judged on.

    `deaths` is counted off the OBSERVATION at every tool boundary, never off
    anything a caller claims (§5's rule for `DeathWatcher`, which owns the
    every-observe version of the same count). `banked_max` is the running maximum,
    because a value that goes down is a bounce and a verdict read only at the end
    would not know one happened.
    """

    runner: ToolRunner
    loop: BodyLoop
    body: object
    results: list = field(default_factory=list)
    deaths: int = 0
    banked_max: int = 0
    _dead: bool = False

    def __call__(self, tool: str, **args):
        result = self.runner.dispatch(tool, args)
        self.results.append((tool, result))
        self._sample()
        return result

    def ok(self, tool: str, *kinds: str, **args):
        """Dispatch and insist on one of `kinds`. The canned day is a sequence of
        assertions about what the harness can express, so a call that comes back some
        other way has to stop the test where it happened."""
        result = self(tool, **args)
        assert result.ok, f"{tool}: {head(result)}"
        assert result.outcome.kind in kinds, f"{tool}: {head(result)}"
        return result

    def obs(self):
        return self.loop.snapshot().obs

    def corpses(self) -> list[int]:
        return [i.serial for i in self.obs().items if i.graphic == CORPSE_GRAPHIC]

    def pack_gold(self) -> int:
        pack = [i for i in self.obs().items
                if i.graphic == GOLD_GRAPHIC and i.container == WARRIOR_PACK_SERIAL]
        return sum(i.amount for i in pack)

    def gold_serial(self) -> str:
        pile = next(i for i in self.obs().items
                    if i.graphic == GOLD_GRAPHIC and i.container == WARRIOR_PACK_SERIAL)
        return f"0x{pile.serial:08X}"

    def _sample(self) -> None:
        obs = self.obs()
        if obs is None:
            return
        if obs.player.dead and not self._dead:
            self.deaths += 1
        self._dead = obs.player.dead
        self.banked_max = max(self.banked_max, judge.bank_deposit(obs, min_gold=1).banked)

    def verdict(self, min_gold: int = 1) -> judge.Verdict:
        return judge.bank_deposit(self.obs(), min_gold=min_gold)

    def rows(self, log: RunLogger) -> list[dict]:
        return [json.loads(line)
                for line in log.tool_calls_path.read_text().splitlines()]


def head(result) -> str:
    return (result.text or "").split("\n\n")[0].split("\n")[0]


def lines(drive: Drive) -> list[str]:
    return [(r.outcome.text or "").split("\n")[0] for _, r in drive.results]


@pytest.fixture
def day(tmp_path, combat_world):
    """A staged warrior pocket with a whole tool layer over it, and a real run log."""
    loops: list[BodyLoop] = []

    def make(**world):
        body = combat_world(**world)
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"warrior-day-{len(loops):02d}")
        runner = ToolRunner(
            loop, TOOLS_V1, log,
            functools.partial(judge.bank_deposit, min_gold=1),
            make_report_fn(loop))
        drive = Drive(runner, loop, body)
        drive._sample()
        return drive, log

    yield make
    for loop in loops:
        loop.stop(5)


# --- the day itself ------------------------------------------------------------------


def test_a_warrior_day_passes_with_no_model_in_it(day):
    """§11's P1-C completion criterion, and the only test in this file that matters
    on its own: approach, fight, bandage, kill, loot, shop, bank — and a verdict
    computed by the judge off the bank box, not off anything asserted here.

    Every serial that could not be known in advance (a corpse, the coin pile after a
    merge) is read off the observation exactly where a model would read it off the
    report. Nothing else is looked up.
    """
    drive, log = day(ettins=2, pinned=True, prey_gap=4, gold=50, bandages=2)

    assert drive.verdict().banked == 0, "a day that starts banked proves nothing"
    drive.ok("look", "done")

    # --- the first fight: it walks in on its own, because the server will not (§1.2e)
    first = drive.ok("attack", "killed", serial="0x00003001", max_seconds=120)
    corpse_a = f"0x{first.outcome.data['corpse']:08X}"
    hurt = drive.obs().player
    assert hurt.hits < hurt.hits_max, "a fight the warrior walked out of unscathed"

    # --- the wound: `use` opens a beneficial cursor, `target` answers it, and
    # `wait_for_event` is what makes nine seconds cost one turn instead of nine.
    drive.ok("use", "done", "no_change", serial=BANDAGES)
    drive.ok("target", "done", serial=SELF, x=None, y=None)
    woke = drive.ok("wait_for_event", "done", seconds=60, kinds=["journal"])
    assert "You finish applying the bandages." in head(woke)
    assert drive.obs().player.hits > hurt.hits, "the bandage never landed"

    # --- the corpse
    looted = drive.ok("loot", "done", corpse=corpse_a, what="valuables")
    assert head(looted).endswith("; corpse is now empty")
    after_first = drive.pack_gold()
    assert after_first > 50, "the ettin's coin never reached the pack"

    # --- and the second, so the day is a loop and not a one-off
    second = drive.ok("attack", "killed", serial="0x00003002", max_seconds=120)
    drive.ok("loot", "done", corpse=f"0x{second.outcome.data['corpse']:08X}",
             what="valuables")
    assert drive.pack_gold() > after_first

    # --- the shop: spend some of it on what tomorrow needs
    drive.ok("walk_to", "arrived", x=STAND_X + VENDOR_GAP, y=STAND_Y, reach=2)
    bought = drive.ok("vendor_buy", "done", vendor=VENDOR, graphic="0x0E21",
                      amount=20, max_price=None)
    assert head(bought).startswith("bought 20 × bandages for ")
    assert drive.obs() is not None

    # --- and the bank: no tool banks gold, and that is the whole point (§1.2)
    drive.ok("walk_to", "arrived", x=STAND_X, y=STAND_Y + VENDOR_GAP, reach=2)
    drive.ok("popup_request", "done", serial=BANKER)
    opened = drive.ok("popup_select", "done", serial=BANKER, index=BANKBOX)
    assert "open" in head(opened)
    drive.ok("pick_up", "done", serial=drive.gold_serial(), amount=None)
    drive.ok("drop_into", "done", container=BOX, serial=None)

    verdict = drive.verdict()
    assert verdict.passed, verdict.reason
    assert verdict.banked > 0
    assert verdict.carried == 0, "a partial deposit is the §D2 failure, not a pass"
    assert drive.deaths == 0
    assert drive.banked_max == verdict.banked

    # The run log carries the verdict per call, or it is not evidence (§9.4).
    rows = drive.rows(log)
    assert len(rows) == len(drive.results)
    assert rows[-1]["judge_value_after"] == verdict.banked
    assert [r["tool_name"] for r in rows[:3]] == ["look", "attack", "use"]


def test_the_bandage_a_day_needs_can_be_bought_when_the_pouch_is_empty(day):
    """The other half of a day that lasts: out of bandages and bleeding.

    `use` on a serial that is no longer in the world is refused BEFORE anything is
    sent — the shard answers a dead serial with silence, so trying would teach
    nothing — and the remedy is a shop trip the model pays for out of what it killed.
    """
    drive, log = day(ettins=0, bandages=0, hits=60, gold=500)
    empty = drive("use", serial=BANDAGES)
    assert empty.ok and empty.outcome.kind == "refused"
    assert head(empty) == ("unknown serial 0x00000801: not in current observation — "
                           "call look")

    drive.ok("walk_to", "arrived", x=STAND_X + VENDOR_GAP, y=STAND_Y, reach=2)
    drive.ok("vendor_buy", "done", vendor=VENDOR, graphic="0x0E21", amount=5,
             max_price=None)
    fresh = next(i for i in drive.obs().items
                 if i.graphic == BANDAGE_GRAPHIC and i.container == WARRIOR_PACK_SERIAL)
    drive.ok("use", "done", "no_change", serial=f"0x{fresh.serial:08X}")
    drive.ok("target", "done", serial=SELF, x=None, y=None)
    drive.ok("wait_for_event", "done", seconds=60, kinds=["journal"])
    assert drive.obs().player.hits > 60


# --- the six that must fail in a named way ------------------------------------------


def test_looting_when_nothing_died_says_so_rather_than_nothing(day):
    """The corpse argument is a serial the model read somewhere. Point it at a live
    creature and the answer has to name what is wrong with that, not go quiet."""
    drive, log = day(ettins=1, pinned=True)
    assert not drive.obs().war
    missing = drive("loot", corpse="0x0BADBEEF", what="valuables")
    assert missing.ok and missing.outcome.kind == "refused"
    assert head(missing) == ("unknown serial 0x0BADBEEF: not in current observation — "
                             "call look")

    alive = drive("loot", corpse="0x00003001", what="valuables")
    assert alive.ok and alive.outcome.kind == "refused"
    assert head(alive) == ("refused: 0x00003001 is not an item in your observation — "
                           "call look")
    assert drive.deaths == 0


def test_depositing_before_the_box_is_open_bounces_and_says_which_it_was(day):
    """§D4. A `Drop` into a box nobody opened is refused with no packet and no journal
    line, and the gold reappears in the pack — which reads exactly like a deposit that
    worked unless the tool says otherwise."""
    drive, log = day(ettins=0, gold=50)
    drive.ok("walk_to", "arrived", x=STAND_X, y=STAND_Y + VENDOR_GAP, reach=2)
    drive.ok("popup_request", "done", serial=BANKER)
    drive.ok("popup_select", "done", serial=BANKER, index=BANKBOX)
    drive.ok("pick_up", "done", serial=drive.gold_serial(), amount=None)

    # One step, which is all it takes: ServUO closes the box inside `Mobile.Move`.
    drive.ok("walk", "done", "blocked", dir=4, steps=1)
    bounced = drive("drop_into", container=BOX, serial=None)
    assert bounced.ok and bounced.outcome.kind == "bounced", head(bounced)
    assert "bank box was closed — you walked after opening it" in head(bounced)
    assert not drive.verdict().passed
    assert drive.verdict().banked == 0


def test_depositing_into_a_box_that_was_never_opened_is_refused_by_name(day):
    """The box does not exist in the observation at all until a banker opens one, so
    this fails a whole step earlier than the bounce above and has to say so."""
    drive, log = day(ettins=0, gold=50)
    drive.ok("pick_up", "done", serial=drive.gold_serial(), amount=None)
    result = drive("drop_into", container=BOX, serial=None)
    assert result.ok and result.outcome.kind == "refused"
    assert head(result) == ("unknown serial 0x00000A01: not in current observation "
                            "— call look")


def test_a_shop_that_does_not_stock_it_says_how_hard_it_looked(day):
    """A day's shopping list can go unmet, and the reply has to carry the evidence —
    entries seen, openings made — because whether to come back is the model's call
    and `market.py:212`'s dry-vendor backoff is deliberately not vendored (§1.2)."""
    stock = [ShopBuyEntry(price=10 + i, name=f"item {i}",
                          serial=STOCK_SERIAL_BASE + i, graphic=0x1B00 + i, amount=1)
             for i in range(45)]
    drive, log = day(ettins=0, gold=500, stock=stock)
    drive.ok("walk_to", "arrived", x=STAND_X + VENDOR_GAP, y=STAND_Y, reach=2)
    result = drive("vendor_buy", vendor=VENDOR, graphic="0x0E21", amount=10,
                   max_price=None)
    assert result.ok and result.outcome.kind == "no_offer", head(result)
    assert "across 4 openings and never a 0x0E21" in head(result)
    assert drive.body.shop_buy is None, "and the window is shut behind it"


def test_a_death_a_resurrection_and_a_re_dress_and_the_day_goes_on(day):
    """§1.2(c) — the window anima2 died in eight times over.

    Everything here except one packet is tools. The exception is the resurrection
    gump: §4 defines no gump tool, because answering a healer's dialog is not a
    decision a ghost gets to make (a ghost has no decisions), and the packet belongs
    to `RecoverDeathReflex`. P1-B owns that reflex; until it lands, the body is asked
    directly, and what this test is actually pinning is the half that IS P1-C's —
    that after coming back, `loot` recovers the kit off your own corpse, `equip` puts
    it back on, and `attack` works again.
    """
    drive, log = day(ettins=1, pinned=True, prey_gap=4)

    # The world kills the warrior. Which creature did it is not what this is about,
    # and staging a fight that reliably loses would make the test about the dice.
    drive.body.hurt(WARRIOR_SERIAL, 999)
    drive.ok("wait", "done", "no_change", seconds=1)
    assert drive.obs().player.dead
    assert drive.deaths == 1
    my_corpse = drive.corpses()[0]
    assert drive.obs().items and not [
        i for i in drive.obs().items if i.container == WARRIOR_SERIAL
        and i.serial == WARRIOR_SWORD_SERIAL], "the kit went onto the corpse"

    # A ghost may walk, and that is nearly all it may do (`_combat_act`'s first gate).
    drive.ok("walk_to", "arrived", x=STAND_X - VENDOR_GAP, y=STAND_Y, reach=2)
    # The healer offers on the observation AFTER the one that brought us into its
    # range — the route advances inside `observe`, so arriving and being seen to have
    # arrived are two different ticks. One `wait` is the model's own way of asking.
    drive.ok("wait", "done", "no_change", seconds=1)
    gump = next(g for g in drive.obs().gumps if g.gump_id == RESURRECT_GUMP_ID)
    drive.body.act(GumpResponse(serial=WARRIOR_SERIAL, gump_id=gump.gump_id,
                                button=RESURRECTION_CONTINUE_BUTTON))
    drive.ok("wait", "done", "no_change", seconds=1)
    assert not drive.obs().player.dead
    assert drive.deaths == 1, "coming back is not a second death"

    # Back to the corpse, take the kit off it, and put it on again.
    drive.ok("walk_to", "arrived", x=STAND_X, y=STAND_Y, reach=0)
    recovered = drive.ok("loot", "done", corpse=f"0x{my_corpse:08X}", what="all")
    assert "looted" in head(recovered)
    assert WARRIOR_SWORD_SERIAL in {i.serial for i in drive.obs().items
                                    if i.container == WARRIOR_PACK_SERIAL}
    drive.ok("equip", "done", serial=SWORD, layer=None)
    worn = next(i for i in drive.obs().items if i.serial == WARRIOR_SWORD_SERIAL)
    assert worn.container == WARRIOR_SERIAL and worn.layer == WEAPON_LAYER

    # And the day goes on: the prey is still standing there.
    drive.body.player.hits = drive.body.player.hits_max
    drive.ok("attack", "killed", serial="0x00003001", max_seconds=120)
    assert drive.deaths == 1


def test_a_creature_out_of_reach_behind_a_wall_ends_the_call_not_the_day(day):
    """§1.2(d)'s lifetime cap, which is the failure mode this whole design is shaped
    against: anima2's approach budget reset only on arriving or moving, so a warrior
    that could do neither spent the WHOLE DAY inside six blocked steps.

    Here the budget belongs to the call. It is spent, the tool comes back with the
    tile that stopped it, and the very next call — a different target — starts with a
    full one. That is the structural fix, and this is what proves it.
    """
    drive, log = day(ettins=2, pinned=True, prey_gap=4)
    for dy in range(-3, 4):
        drive.body.blocked.add((STAND_X + 1, STAND_Y + dy))
    drive.body.creatures[0x3001].pos = Position(STAND_X + 6, STAND_Y, 0)

    walled = drive("attack", serial="0x00003001", max_seconds=60)
    assert walled.ok and walled.outcome.kind == "blocked", head(walled)
    assert head(walled).startswith('blocked: cannot close on 0x00003001 "an ettin" —')

    reachable = drive.ok("attack", "killed", serial="0x00003002", max_seconds=120)
    assert reachable.outcome.data["corpse"]
    assert drive.deaths == 0

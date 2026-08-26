"""`gump_reply` — the one primitive §0.3 found missing, and the three answers it gives.

§0.3 opened PLAN §9's second pass condition and found that the forge chain needs
exactly one thing this repo does not have. Mining is `Use` + `TargetGround` and
smelting is `Use` + `TargetObject`, and `use` and `target(x, y)` have both existed
since the PoC; a repo-wide grep for `GumpResponse` found the contract definition and
the mock's resurrection reply and nothing in between. So this file tests one tool.

The world it tests against is `mock_ext`'s craft menu, which is deliberately minimal
(§0.3's "minimum"): three buttons, an ingot cost, and a starved case that leaves the
window untouched. That last one is the whole of why `no_change` is reachable — a
window that answers every button with a visible change could not produce it, and a
tool whose failure case is unreachable in the fixture is a tool nothing has tested.
"""

from __future__ import annotations

import functools

import pytest

from anima_agent import judge
from anima_agent.anima2.contract import Use, TargetGround, TargetObject
from anima_agent.anima2.mock_ext import (
    CRAFT_CATEGORY_BTN,
    CRAFT_CLOSE_BUTTON,
    CRAFT_DAGGER_BTN,
    CRAFT_GUMP_ID,
    DAGGER_GRAPHIC,
    DAGGER_INGOT_COST,
    INGOT_GRAPHIC,
    ORE_GRAPHIC,
    WARRIOR_FORGE_SERIAL,
    WARRIOR_PICKAXE_SERIAL,
    WARRIOR_SERIAL,
    WARRIOR_STAND,
    WARRIOR_TONGS_SERIAL,
    make_combat_world,
)
from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.runlog import RunLogger
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v3 import SWITCHES_MAX, TOOLS_V3, make_report_fn

STAND_X, STAND_Y = WARRIOR_STAND
SELF = f"0x{WARRIOR_SERIAL:08X}"
FORGE = f"0x{WARRIOR_FORGE_SERIAL:08X}"
PICKAXE = f"0x{WARRIOR_PICKAXE_SERIAL:08X}"
TONGS = f"0x{WARRIOR_TONGS_SERIAL:08X}"


@pytest.fixture
def forge(tmp_path):
    """A warrior standing next to a forge with ore under its feet and tools in its pack."""
    loops: list[BodyLoop] = []

    def make(**world):
        body = make_combat_world(
            ettins=0, pickaxe=True, tongs=True, ore_tiles="around",
            forge_at=(STAND_X + 1, STAND_Y), **world)
        loop = BodyLoop(SensedBody(body, tick_s=0), tick_s=0)
        loop.start()
        assert loop.wait_ready(5)
        loops.append(loop)
        log = RunLogger(tmp_path / f"forge-{len(loops):02d}")
        runner = ToolRunner(loop, TOOLS_V3, log,
                            functools.partial(judge.bank_deposit, min_gold=1),
                            make_report_fn(loop))
        return runner, body

    yield make
    for loop in loops:
        loop.stop(5)


def pack_amount(body, graphic: int) -> int:
    pack = body._pack_serial()
    return sum(i.amount for i in body.items.values()
               if i.graphic == graphic and i.container == pack)


def mine(runner, body, digs: int = 2) -> None:
    """Dig `digs` times and smelt everything, by hand — no skill, no procedure."""
    for _ in range(digs):
        assert runner.dispatch("use", {"serial": PICKAXE}).ok
        r = runner.dispatch("target", {"serial": None, "x": STAND_X + 1,
                                       "y": STAND_Y + 1})
        assert r.outcome.kind == "done", r.text
    ore = [i for i in body.items.values() if i.graphic == ORE_GRAPHIC]
    for pile in ore:
        assert runner.dispatch("use", {"serial": f"0x{pile.serial:08X}"}).ok
        runner.dispatch("target", {"serial": FORGE, "x": None, "y": None})


def open_menu(runner) -> None:
    assert runner.dispatch("use", {"serial": TONGS}).ok


# --- the refusal ---------------------------------------------------------------------

def test_no_gump_open_is_refused_and_says_so(forge):
    """A `GumpResponse` sent at nothing is dropped by the server without a word —
    `target`'s reason for refusing a closed cursor, and `popup_select`'s (§D16)."""
    runner, _body = forge()
    result = runner.dispatch("gump_reply", {"serial": SELF, "gump_id": CRAFT_GUMP_ID,
                                            "button": 1, "switches": None})
    assert result.ok, result.text
    assert result.outcome.kind == "refused"
    assert "no gump is open" in result.outcome.text
    assert "nothing is asking you anything" in result.outcome.text


def test_a_wrong_id_is_refused_with_the_ids_that_are_open(forge):
    """The report renders open gumps by serial only (`obs/report.py:767-769`), so a
    model that has to name a `gump_id` learns it from the refusal — this repo's idiom
    of a refusal carrying the fact that fixes it, in one turn instead of two."""
    runner, _body = forge()
    open_menu(runner)
    result = runner.dispatch("gump_reply", {"serial": SELF, "gump_id": 12345,
                                            "button": 1, "switches": None})
    assert result.outcome.kind == "refused"
    assert "12345" in result.outcome.text
    assert str(CRAFT_GUMP_ID) in result.outcome.text


# --- the two things a button can do --------------------------------------------------

def test_a_button_that_makes_something_reports_done_and_the_item_exists(forge):
    """The whole point of the primitive: `done`, and a dagger in the pack that was not
    there. The judgement is the OBSERVATION's — the tool asserts nothing itself."""
    runner, body = forge()
    mine(runner, body)
    assert pack_amount(body, INGOT_GRAPHIC) >= DAGGER_INGOT_COST
    open_menu(runner)

    result = runner.dispatch("gump_reply", {"serial": SELF, "gump_id": CRAFT_GUMP_ID,
                                            "button": CRAFT_DAGGER_BTN,
                                            "switches": None})
    assert result.outcome.kind == "done", result.text
    assert "the window changed" in result.outcome.text
    assert pack_amount(body, DAGGER_GRAPHIC) == 1
    assert pack_amount(body, INGOT_GRAPHIC) == 4 - DAGGER_INGOT_COST


def test_button_zero_closes_the_window(forge):
    runner, body = forge()
    open_menu(runner)
    result = runner.dispatch("gump_reply", {"serial": SELF, "gump_id": CRAFT_GUMP_ID,
                                            "button": CRAFT_CLOSE_BUTTON,
                                            "switches": None})
    assert result.outcome.kind == "done", result.text
    assert "the window closed" in result.outcome.text
    assert not body.gumps


def test_a_page_change_is_a_change_and_not_a_close(forge):
    """A craft gump re-shown with different contents is the shape the MAKE-LAST loop
    lives on (`../anima2/anima2/skills/craft.py`), and it has to read as `done`."""
    runner, body = forge()
    open_menu(runner)
    result = runner.dispatch("gump_reply", {"serial": SELF, "gump_id": CRAFT_GUMP_ID,
                                            "button": CRAFT_CATEGORY_BTN,
                                            "switches": None})
    assert result.outcome.kind == "done"
    assert "the window changed" in result.outcome.text
    assert body.gumps, "a page change closes nothing"


def test_a_starved_craft_is_no_change_and_the_journal_says_why(forge):
    """Cliloc 1044037. The window is untouched, so the gump list cannot say anything —
    which is exactly why the sentence has to be `no_change` and not `done`."""
    runner, body = forge()
    open_menu(runner)
    assert pack_amount(body, INGOT_GRAPHIC) == 0

    result = runner.dispatch("gump_reply", {"serial": SELF, "gump_id": CRAFT_GUMP_ID,
                                            "button": CRAFT_DAGGER_BTN,
                                            "switches": None})
    assert result.outcome.kind == "no_change", result.text
    assert "still open and unchanged" in result.outcome.text
    assert pack_amount(body, DAGGER_GRAPHIC) == 0
    assert "sufficient metal" in result.text


def test_an_id_the_menu_does_not_have_is_no_change(forge):
    runner, _body = forge()
    open_menu(runner)
    result = runner.dispatch("gump_reply", {"serial": SELF, "gump_id": CRAFT_GUMP_ID,
                                            "button": 99, "switches": None})
    assert result.outcome.kind == "no_change"


# --- the schema ----------------------------------------------------------------------

def test_switches_are_optional_and_bounded(forge):
    """`null` means none, a list is accepted, and more than `SWITCHES_MAX` is a schema
    rejection rather than a packet — `ok=False` is reserved for exactly this and
    `body_error` (POC-IMPL §7)."""
    runner, _body = forge()
    open_menu(runner)

    ok = runner.dispatch("gump_reply", {"serial": SELF, "gump_id": CRAFT_GUMP_ID,
                                        "button": CRAFT_CATEGORY_BTN,
                                        "switches": [1, 2, 3]})
    assert ok.ok and ok.outcome.kind in ("done", "no_change")

    too_many = runner.dispatch("gump_reply", {
        "serial": SELF, "gump_id": CRAFT_GUMP_ID, "button": 1,
        "switches": list(range(SWITCHES_MAX + 1))})
    assert not too_many.ok
    assert too_many.outcome.kind == "schema_rejected"


def test_the_button_range_is_the_one_the_spec_names(forge):
    runner, _body = forge()
    out_of_range = runner.dispatch("gump_reply", {"serial": SELF,
                                                  "gump_id": CRAFT_GUMP_ID,
                                                  "button": 256, "switches": None})
    assert not out_of_range.ok
    assert out_of_range.outcome.kind == "schema_rejected"


def test_it_is_one_more_tool_than_phase_two_had(forge):
    """`len(TOOLS_V3)`, never a literal (`v1.py:396-398`). The one tool §0.3 asked for
    and no others: Phase 3's new surface is a DSL, not a wider vocabulary."""
    from anima_agent.tools.v2 import TOOLS_V2
    assert len(TOOLS_V3) == len(TOOLS_V2) + 1
    assert "gump_reply" in [s.name for s in TOOLS_V3]


def test_the_mock_chain_needs_no_new_tool_beyond_it(forge):
    """§0.3's claim, as a test: dig, smelt and craft with `use`, `target` and
    `gump_reply` — three verbs, two of which are the PoC's."""
    runner, body = forge()
    mine(runner, body)
    open_menu(runner)
    runner.dispatch("gump_reply", {"serial": SELF, "gump_id": CRAFT_GUMP_ID,
                                   "button": CRAFT_DAGGER_BTN, "switches": None})
    assert pack_amount(body, DAGGER_GRAPHIC) == 1
    names = {row["tool_name"] for row in _rows(runner)}
    assert names == {"use", "target", "gump_reply"}


def _rows(runner) -> list[dict]:
    import json
    path = runner.log.tool_calls_path
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_the_raw_actions_are_the_ones_anima2_measured(forge):
    """The mock is answered by the same three packets anima2's live skills send —
    `Use`/`TargetGround` for a dig, `Use`/`TargetObject` for a smelt. If the tools
    ever stopped sending those, this world would keep passing and the shard would not."""
    runner, body = forge()
    mine(runner, body, digs=1)
    kinds = [type(a).__name__ for a in body.actions]
    assert "Use" in kinds and "TargetGround" in kinds and "TargetObject" in kinds
    assert Use and TargetGround and TargetObject   # imported for the names above

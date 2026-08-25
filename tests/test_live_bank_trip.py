"""The popup route, driven by hand against a real shard (POC-IMPL §D24, §11 live).

`tests/test_canned_bank_trip.py` proves the harness can express a bank trip against the
mock. This proves it against ServUO — and it exists because Day 4 showed that is not the
same claim. The terrain bug (`origin` is a corner, not the player) passed 411 offline
tests and three clean scenario-M runs, because the mock and the reader made the same
mistake; only a real bridge could settle it.

The popup route is in exactly that position now. Both scenario-S episodes said "bank" to
the banker and never opened a menu, so the four-entry menu, the flags fixed at request
distance and the 12-tile entry range — every §D16/§D17 trap this harness was built
around — have model coverage nowhere and mock coverage only. This file closes that with
no model in it at all: if the sequence below passes, a failed popup episode is the
model's; if it breaks, every S result that day is suspect.

    uv run pytest -q -m live tests/test_live_bank_trip.py

Costs one shard login and no tokens.
"""

from __future__ import annotations

import functools
import os

import pytest

from anima_agent.body.loop import BodyLoop
from anima_agent.body.sensed import SensedBody
from anima_agent.controller.episode import WatchingLogger
from anima_agent.scenarios import shard_bank
from anima_agent.tools.runner import ToolRunner
from anima_agent.tools.v0 import TOOLS_V0, make_report_fn

pytestmark = pytest.mark.live

HOST = os.environ.get("ANIMA_HOST", "127.0.0.1")
PORT = int(os.environ.get("ANIMA_PORT", "2594"))

#: `Banker.OpenBankEntry`'s index on a `BaseVendor` menu: Paperdoll, Bankbox, Buy, Sell
#: (§D16). Asserted below rather than assumed — that ordering is the fact under test.
BANKBOX_INDEX = 1

#: Where the trip walks to. `reach=1` puts us adjacent to the banker, well inside the
#: Bankbox entry's own 12-tile range, so a failure here is the harness and not distance.
APPROACH = (2610, 476)


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    """One staged shard scene and one loop, shared by the whole sequence."""
    run_dir = tmp_path_factory.mktemp("live-popup")
    scenario = shard_bank.scenario(run_dir=run_dir, host=HOST, port=PORT)
    body, meta = scenario.make_body()
    loop = BodyLoop(SensedBody(body, tick_s=scenario.tick_s), tick_s=scenario.tick_s)
    loop.start()
    assert loop.wait_ready(15)
    log = WatchingLogger(run_dir)
    runner = ToolRunner(
        loop, TOOLS_V0, log,
        functools.partial(scenario.verdict, min_gold=scenario.min_gold),
        make_report_fn(loop))
    try:
        assert scenario.baseline(loop.snapshot().obs).passed, "staging did not take"
        yield runner, loop, scenario, meta
    finally:
        loop.stop(15)


def head(result) -> str:
    return (result.text or "").split("\n\n")[0].split("\n")[0]


def test_the_popup_route_banks_the_gold_on_a_real_shard(staged):
    """Walk, ask for the menu, open the box, lift, drop. No `say`, no model.

    Asserted as one sequence rather than six tests because it IS one sequence: the menu
    a `popup_select` answers is the one the `popup_request` before it fetched, and
    ServUO forgets it the moment we answer.
    """
    runner, loop, scenario, meta = staged
    banker = meta["banker_serial"]

    walk = runner.dispatch("walk_to", {"x": APPROACH[0], "y": APPROACH[1], "reach": 1})
    assert walk.outcome.kind == "arrived", head(walk)

    # §D15: the shard sends no name with `MobileIncoming`, so the banker is nameless
    # until something clicks it. `look` is what does.
    looked = runner.dispatch("look", {})
    assert banker in looked.text
    assert "no name yet" not in looked.text, "look did not resolve the banker's name"

    menu = runner.dispatch("popup_request", {"serial": banker})
    assert menu.ok, head(menu)
    text = head(menu)
    # The four entries, in ServUO's order, resolved through the shard's own Cliloc
    # table. A `#3006105` here would be the missing-table fixture failure (checklist f).
    assert "[0] Open Paperdoll" in text, text
    assert f"[{BANKBOX_INDEX}] Open Bankbox" in text, text
    assert "[2] Buy" in text and "[3] Sell" in text, text
    assert "#" not in text, f"an unresolved cliloc label: {text}"
    # Adjacent to the banker, so nothing is out of range and nothing is flagged.
    assert "(disabled)" not in text, text

    opened = runner.dispatch("popup_select", {"serial": banker, "index": BANKBOX_INDEX})
    assert opened.ok and opened.outcome.kind == "done", head(opened)
    assert "bank box" in head(opened) and "open" in head(opened), head(opened)
    assert "drop target ok" in head(opened)
    # §D4: the box being visible is not the box being open, and the journal line is the
    # only evidence either way.
    assert "Bank container has" in opened.text

    box = loop.snapshot().bank.box_serial
    assert box is not None
    gold = _pack_gold_serial(loop)

    lift = runner.dispatch("pick_up", {"serial": f"0x{gold:08X}", "amount": None})
    assert lift.ok and "onto your cursor" in head(lift), head(lift)
    assert loop.snapshot().held is not None

    drop = runner.dispatch("drop_into", {"container": f"0x{box:08X}", "serial": None})
    assert drop.ok and drop.outcome.kind == "done", head(drop)
    assert "is now in bank box" in head(drop), head(drop)

    verdict = scenario.verdict(loop.snapshot().obs)
    assert verdict.passed, verdict
    assert verdict.banked >= scenario.min_gold and verdict.carried == 0


def test_the_run_log_of_the_live_trip_classifies_clean(staged):
    """The same checklist §12 applies to an episode, applied to a trip with no model in
    it: anything it fires on here is the harness by construction."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import classify as classify_mod

    runner, _, _, _ = staged
    rows = runner.log.read_jsonl("tool_calls.jsonl")
    assert rows, "the trip wrote no rows"
    findings = classify_mod.classify_rows(rows, {"bridge_restarts": 0})
    assert findings == [], "\n".join(str(f) for f in findings)


def _pack_gold_serial(loop) -> int:
    from anima_agent.anima2 import obsview
    from anima_agent.anima2.constants import GOLD_GRAPHIC

    obs = loop.snapshot().obs
    pack = obsview.pack_serial(obs)
    gold = next(i for i in obs.items
                if i.graphic == GOLD_GRAPHIC and i.container == pack)
    return gold.serial

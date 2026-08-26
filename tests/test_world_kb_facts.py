"""Every number on a generated page, re-derived from `../servuo` by a second opinion.

PHASE2-IMPL §10, and the reason it is a separate file from `test_kb_index.py` is that
this one asks a different question. That one asks whether the pages are there and
shaped right; this one asks whether they are **true**.

The method matters. These tests do NOT import `scripts/extract_world_kb.py` for the
ServUO side — they grep the checkout with their own patterns and compare the answer to
the text committed in `anima_agent/kb/pages/`. A test that re-ran the extractor and
compared it to itself would pass on any consistent lie, and consistent lies are exactly
what D4, D5 and D7 were (`docs/RUNS.md:1449-1462`): a number copied once, wrong once,
and then agreed with by everything that read it.

`--check` is asserted too, at the end, because the two guards catch different things:
the greps here catch a page whose number stopped matching the source, and `--check`
catches a page somebody edited by hand.

Skipped, not failed, without a `../servuo` checkout — that is the repo's existing rule
for a sibling repo (`test_vendored.py::_requires_anima2`). What §4.2 forbids is a
*parse* failure degrading to a skip: with the checkout present, a pattern that no
longer matches raises, and every helper below asserts its match count.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PAGES = REPO / "anima_agent" / "kb" / "pages"
SERVUO = REPO.parent / "servuo"
ANIMA2 = REPO.parent / "anima2"
EXTRACTOR = REPO / "scripts" / "extract_world_kb.py"

pytestmark = pytest.mark.skipif(
    not (SERVUO / "Server" / "Map.cs").exists(),
    reason=f"no ServUO checkout at {SERVUO}")


def servuo(rel: str, pattern: str, *, count: int = 1, nth: int = 1) -> tuple[str, ...]:
    """The `nth` of exactly `count` matches in `SERVUO/rel`. Never degrades.

    A pattern that stops matching fails the test; it does not skip it and it does not
    fall back to a remembered value. That is the whole contract of this module.
    """
    text = (SERVUO / rel).read_text(encoding="utf-8", errors="replace")
    found = re.findall(pattern, text, re.MULTILINE)
    assert len(found) == count, (
        f"{rel}: expected {count} match(es) of /{pattern}/, found {len(found)} — "
        "the source moved, so the page derived from it is now unverified")
    match = found[nth - 1]
    return match if isinstance(match, tuple) else (match,)


def page(slug: str) -> str:
    return (PAGES / f"{slug}.md").read_text(encoding="utf-8")


# --- walking -------------------------------------------------------------------------


def test_step_height_is_two_and_the_page_says_two():
    (step,) = servuo("Scripts/Services/Pathing/Movement.cs",
                     r"private const int StepHeight = (\d+);")
    (person,) = servuo("Scripts/Services/Pathing/Movement.cs",
                       r"private const int PersonHeight = (\d+);")
    assert step == "2" and person == "16"
    text = page("walking-and-what-blocks-a-step")
    assert f"`StepHeight = {step}`" in text
    assert f"PersonHeight = {person}" in text
    assert f"capped at {step} z" in text


def test_the_page_claims_no_floor_and_the_source_has_none():
    """The claim "a step down is unbounded" is a claim about an `if` that is NOT there.
    Assert the shape that is: one upper gate, `stepTop >= itemTop`, twice, and no
    comparison against a lowest allowed z anywhere in the walk check."""
    servuo("Scripts/Services/Pathing/Movement.cs", r"if \(stepTop >= itemTop\)", count=2)
    servuo("Scripts/Services/Pathing/Movement.cs", r"int stepTop = startTop \+ StepHeight;")
    body = (SERVUO / "Scripts/Services/Pathing/Movement.cs").read_text(errors="replace")
    assert "stepBottom" not in body and "MinStepHeight" not in body
    assert "There is no matching floor" in page("walking-and-what-blocks-a-step")


# --- line of sight -------------------------------------------------------------------


def test_the_eye_is_fourteen_above_the_feet():
    (obj_eye,) = servuo("Server/Map.cs", r"p\.Z \+= (\d+); //eye")
    mobile_eye = servuo("Server/Map.cs", r"eye\.Z \+= (\d+);", count=2)
    assert obj_eye == mobile_eye[0] == "14"
    text = page("what-you-can-see")
    assert f"`Location.Z + {obj_eye}`" in text
    assert f"That is {obj_eye} z above the ground" in text


def test_the_los_distance_is_twenty_five():
    (plus,) = servuo("Server/Map.cs",
                     r"m_MaxLOSDistance = Core\.GlobalMaxUpdateRange \+ (\d+);")
    (base,) = servuo("Server/Main.cs",
                     r"public static int GlobalMaxUpdateRange \{ get; set; \} = (\d+);")
    distance = int(base) + int(plus)
    assert distance == 25
    text = page("what-you-can-see")
    assert f"= **{distance}**" in text
    assert f"{distance + 1} tiles" in text


# --- bandages ------------------------------------------------------------------------


def test_this_is_a_t2a_shard_which_is_why_the_bandage_page_is_the_pre_aos_branch():
    (expansion,) = servuo("Config/Expansion.cfg", r"^CurrentExpansion=(\w+)")
    assert expansion == "T2A"
    assert f"CurrentExpansion={expansion}" in page("bandages-on-this-shard")


def test_the_bandage_formulae_and_the_43_to_80_they_produce():
    bandage = "Scripts/Items/Resource/Bandage.cs"
    a_min, h_min, base_min = servuo(
        bandage, r"min = \(anatomy / ([\d.]+)\) \+ \(healing / ([\d.]+)\) \+ ([\d.]+);",
        count=2, nth=2)
    a_max, h_max, base_max = servuo(
        bandage, r"max = \(anatomy / ([\d.]+)\) \+ \(healing / ([\d.]+)\) \+ ([\d.]+);",
        count=2, nth=2)
    low = 100 / float(a_min) + 100 / float(h_min) + float(base_min)
    high = 100 / float(a_max) + 100 / float(h_max) + float(base_max)
    assert (round(low), round(high)) == (43, 80)
    text = page("bandages-on-this-shard")
    assert "min = anatomy/5 + healing/5 + 3" in text
    assert "max = anatomy/5 + healing/2 + 10" in text
    assert "**43–80**" in text


def test_a_slip_is_a_flat_four_and_any_damage_at_all_is_a_slip():
    (slip,) = servuo("Scripts/Items/Resource/Bandage.cs", r"toHeal -= m_Slips \* (\d+);")
    (threshold,) = servuo("Scripts/Mobiles/PlayerMobile.cs",
                          r"if \(!Core\.AOS\)\s*\n\s*\{\s*\n\s*disruptThreshold = (\d+);")
    assert (slip, threshold) == ("4", "0")
    text = page("bandages-on-this-shard")
    assert f"toHeal -= slips * {slip}" in text
    assert f"disruptThreshold = {threshold}" in text
    assert f"Three slips is {3 * int(slip)} hit points" in text


def test_the_cast_time_and_what_it_is_at_dex_100():
    c0, c1, dex_base, div = servuo(
        "Scripts/Items/Resource/Bandage.cs",
        r"seconds = ([\d.]+) \+ \(([\d.]+) \* \(\(double\)\((\d+) - dex\) / (\d+)\)\);")
    seconds = float(c0) + float(c1) * ((float(dex_base) - 100) / float(div))
    assert round(seconds, 1) == 10.6
    text = page("bandages-on-this-shard")
    assert "seconds = 9.4 + 0.6 * ((120 - dex) / 10)" in text
    assert "**10.6 seconds**" in text


# --- the ettin -----------------------------------------------------------------------


def test_the_ettin_numbers():
    ettin = "Scripts/Mobiles/Normal/Ettin.cs"
    hits = servuo(ettin, r"SetHits\((\d+), (\d+)\);")
    damage = servuo(ettin, r"SetDamage\((\d+), (\d+)\);")
    wrestling = servuo(ettin, r"SetSkill\(SkillName\.Wrestling, ([\d.]+), ([\d.]+)\);")
    tactics = servuo(ettin, r"SetSkill\(SkillName\.Tactics, ([\d.]+), ([\d.]+)\);")
    assert hits == ("82", "99")
    assert damage == ("7", "17")
    assert wrestling == ("50.1", "60.0")
    assert tactics == ("50.1", "70.0")
    text = page("bestiary/ettin")
    assert "| Hit points | 82–99 |" in text
    assert "| Damage per swing | 7–17 |" in text
    assert "| Wrestling | 50.1–60.0 |" in text
    assert "| Tactics | 50.1–70.0 |" in text


def test_the_ettins_gold_is_the_pre_aos_packs_because_this_shard_is_t2a():
    """The page says 90–225, and that number only exists because `Core.AOS` is false.
    Assert the branch as well as the dice, or the range is a coincidence."""
    pack = "Scripts/Misc/LootPack.cs"
    servuo(pack, r"public static LootPack Meager \{ get \{ return Core\.SE \? SeMeager : "
                 r"Core\.AOS \? AosMeager : OldMeager; \} \}")
    meager = servuo(pack, r"OldMeager =[\s\S]{0,80}?new LootPackEntry\(true, Gold, [\d.]+, "
                          r"\"(\d+)d(\d+)\+(\d+)\"\)")
    average = servuo(pack, r"OldAverage =[\s\S]{0,80}?new LootPackEntry\(true, Gold, [\d.]+, "
                           r"\"(\d+)d(\d+)\+(\d+)\"\)")
    assert meager == ("5", "10", "25") and average == ("10", "10", "50")
    low = int(meager[0]) + int(meager[2]) + int(average[0]) + int(average[2])
    high = (int(meager[0]) * int(meager[1]) + int(meager[2])
            + int(average[0]) * int(average[1]) + int(average[2]))
    assert (low, high) == (90, 225)
    text = page("bestiary/ettin")
    assert "`5d10+25`" in text and "`10d10+50`" in text
    assert f"**{low}–{high} gold**" in text


# --- vendors -------------------------------------------------------------------------


def test_the_armorer_rolls_four_and_two_of_them_have_no_plate():
    armorer = (SERVUO / "Scripts/Mobiles/NPCs/Armorer.cs").read_text(errors="replace")
    block = armorer[armorer.index("public override void InitSBInfo()"):]
    block = block[: block.index("if (IsTokunoVendor)")]
    (rolls,) = servuo("Scripts/Mobiles/NPCs/Armorer.cs",
                      r"switch \( Utility\.Random\((\d+)\)\)")
    cases = re.split(r"case \d+:", block)[1:]
    assert len(cases) == int(rolls) == 4
    with_plate = [i for i, c in enumerate(cases) if "SBPlateArmor" in c]
    assert with_plate == [0, 2]
    text = page("who-stocks-what")
    assert f"switch (Utility.Random({rolls}))" in text
    assert "| 0 | yes |" in text and "| 1 | **no** |" in text
    assert "| 2 | yes |" in text and "| 3 | **no** |" in text
    assert f"**{len(cases) - len(with_plate)} of {rolls}.**" in text


def test_the_ironworker_is_not_rolled_at_all():
    iron = (SERVUO / "Scripts/Mobiles/NPCs/IronWorker.cs").read_text(errors="replace")
    block = iron[iron.index("public override void InitSBInfo()"):]
    block = block[: block.index("public override void InitOutfit()")]
    assert "Utility.Random" not in block and "switch" not in block
    assert "SBPlateArmor" in block and "SBSwordWeapon" in block
    assert "has no `switch` and no `Random`" in page("who-stocks-what")


# --- resources -----------------------------------------------------------------------


def test_an_ore_bank_refills_in_ten_to_twenty_minutes():
    mining = "Scripts/Services/Harvest/Mining.cs"
    (lo,) = servuo(mining, r"oreAndStone\.MinRespawn = TimeSpan\.FromMinutes\(([\d.]+)\);")
    (hi,) = servuo(mining, r"oreAndStone\.MaxRespawn = TimeSpan\.FromMinutes\(([\d.]+)\);")
    (min_total,) = servuo(mining, r"oreAndStone\.MinTotal = (\d+);")
    (max_total,) = servuo(mining, r"oreAndStone\.MaxTotal = (\d+);")
    assert (lo, hi, min_total, max_total) == ("10.0", "20.0", "10", "34")
    text = page("resources-come-back")
    assert "**10 to 20 minutes**" in text
    assert "holds 10–34 ore" in text


# --- dying ---------------------------------------------------------------------------


def test_the_healer_offers_on_a_crossing_and_not_on_a_state():
    (inner, outer) = servuo("Scripts/Mobiles/NPCs/BaseHealer.cs",
                            r"this\.InRange\(m, (\d+)\) && !this\.InRange\(oldLocation, (\d+)\)"
                            r" && this\.InLOS\(m\)")
    (delay,) = servuo("Scripts/Mobiles/NPCs/BaseHealer.cs",
                      r"ResurrectDelay = TimeSpan\.FromSeconds\(([\d.]+)\);")
    assert (inner, outer, delay) == ("2", "2", "2.0")
    text = page("dying-and-coming-back")
    assert f"InRange(m, {inner}) && !InRange(oldLocation, {outer}) && InLOS(m)" in text
    assert "It is a transition, not a condition" in text
    assert "**2 second**" in text


def test_you_come_back_with_ten_hit_points():
    (hits,) = servuo("Server/Mobile.cs", r"Warmode = false;\s*\n\s*Hits = (\d+);")
    assert hits == "10"
    text = page("dying-and-coming-back")
    assert f"sets `Hits = {hits}`" in text
    assert f"Not full — **{hits}**" in text


def test_the_resurrection_gump_is_the_one_anima2_measured():
    """§4.2 gives this page anima2 as a source for the gump id — assert it against
    anima2, not against ServUO, and say so."""
    if not (ANIMA2 / "anima2" / "skills" / "recovery.py").exists():
        pytest.skip(f"no anima2 checkout at {ANIMA2}")
    recovery = (ANIMA2 / "anima2/skills/recovery.py").read_text(encoding="utf-8")
    (title,) = re.findall(r"RESURRECTION_TITLE_CLILOC = (\d+)", recovery)
    (button,) = re.findall(r"RESURRECTION_CONTINUE_BUTTON = (\d+)", recovery)
    assert (title, button) == ("1011022", "1")
    text = page("dying-and-coming-back")
    assert f"`{title}`" in text and f"button that accepts\nis `{button}`" in text
    assert 'anima2: anima2/skills/recovery.py:' in text


# --- the words -----------------------------------------------------------------------


@pytest.mark.parametrize("cliloc,rel,pattern", [
    ("500967", "Scripts/Items/Resource/Bandage.cs", r"healerNumber = 500967;"),
    ("500969", "Scripts/Items/Resource/Bandage.cs", r"healerNumber = 500969;"),
    ("500955", "Scripts/Items/Resource/Bandage.cs",
     r"healer\.SendLocalizedMessage\(500955\);"),
    ("1010060", "Scripts/Items/Resource/Bandage.cs", r"healerNumber = 1010060;"),
    ("500446", "Server/Targeting/Target.cs", r"from\.SendLocalizedMessage\(500446\);"),
    ("503040", "Scripts/Services/Harvest/Mining.cs",
     r"oreAndStone\.NoResourcesMessage = 503040;"),
    ("501862", "Scripts/Services/Harvest/Mining.cs",
     r"from\.SendLocalizedMessage\(501862\);"),
])
def test_each_cliloc_on_the_page_is_the_one_the_server_sends(cliloc, rel, pattern):
    servuo(rel, pattern)
    assert f"`{cliloc}`" in page("the-words-the-world-says")


def test_the_two_clilocs_that_appear_more_than_once():
    servuo("Scripts/Items/Resource/Bandage.cs", r"healerNumber = 500968;", count=2)
    servuo("Server/Targeting/Target.cs", r"from\.SendLocalizedMessage\(500237\);", count=2)
    text = page("the-words-the-world-says")
    assert "`500968`" in text and "`500237`" in text


def test_the_popup_ids_and_the_three_million_offset():
    """The offset is the thing that catches people, so the page has to show both the
    raw id and what actually arrives — and both have to be right."""
    vendor = "Scripts/Mobiles/NPCs/BaseVendor.cs"
    (buy,) = servuo(vendor, r": base\((6103), \d+\)")
    (sell,) = servuo(vendor, r": base\((6104), \d+\)")
    (bank,) = servuo("Scripts/Context Menus/OpenBankEntry.cs", r": base\((6105), \d+\)")
    text = page("the-words-the-world-says")
    for raw in (buy, sell, bank):
        assert f"`{raw}`" in text
        assert f"`{int(raw) + 3_000_000:,}`" in text

    from anima_agent.anima2 import constants

    assert constants.BUY_CLILOC == int(buy) + 3_000_000
    assert constants.SELL_CLILOC == int(sell) + 3_000_000
    assert constants.BANK_CLILOC == int(bank) + 3_000_000


# --- the bank box --------------------------------------------------------------------


def test_the_bank_box_is_virtual_and_both_totals_skip_it():
    servuo("Server/Items/Containers.cs",
           r"public override bool IsVirtualItem \{ get \{ return true; \} \}")
    servuo("Server/Mobile.cs", r"if \(delta == 0 \|\| sender\.IsVirtualItem\)")
    servuo("Server/Mobile.cs", r"if \(item\.IsVirtualItem\)\s*\n\s*\{\s*\n\s*continue;")
    text = page("your-bank-box-is-not-on-you")
    assert "if (delta == 0 || sender.IsVirtualItem) return;" in text
    assert "if (item.IsVirtualItem) continue;" in text


def test_the_page_cites_the_lines_d4_got_wrong():
    """§13 C1: the commit that fixed D4 cited `Mobile.cs:6754-6758`, which is `AddItem`.
    The page must cite the two real ones, and `6754` must not be among them."""
    text = page("your-bank-box-is-not-on-you")
    cited = {int(m) for m in re.findall(r"servuo: Server/Mobile\.cs:(\d+)", text)}
    assert 6754 not in cited
    mobile = (SERVUO / "Server/Mobile.cs").read_text(errors="replace").splitlines()
    for line in cited:
        assert "IsVirtualItem" in mobile[line - 1] or "TotalGold" in mobile[line - 1], (
            f"Mobile.cs:{line} is {mobile[line - 1].strip()!r}")


# --- logging back in -----------------------------------------------------------------


def test_the_same_character_takes_over_and_a_different_one_is_refused():
    handlers = "Server/Network/PacketHandlers.cs"
    servuo(handlers, r"if \(m\.NetState != null\)\s*\n\s*\{\s*\n\s*m\.NetState\.Dispose\(\);")
    servuo(handlers, r"if \(check != null && check\.Map != Map\.Internal && check != m\)")
    (minutes,) = servuo("Server/Region.cs",
                        r"m_DefaultLogoutDelay = TimeSpan\.FromMinutes\(([\d.]+)\);")
    assert minutes == "5.0"
    text = page("logging-back-in")
    assert "if (m.NetState != null) m.NetState.Dispose();" in text
    assert "if (check != null && check.Map != Map.Internal && check != m)" in text
    assert "**5 minutes**" in text


# --- the ground, which is the one page ServUO cannot answer --------------------------


def test_the_two_land_flags_are_the_ones_the_lake_had():
    (impassable,) = servuo("Server/TileData.cs", r"^\t\tImpassable = 0x0*([0-9A-Fa-f]+),")
    (wet,) = servuo("Server/TileData.cs", r"^\t\tWet = 0x0*([0-9A-Fa-f]+),")
    assert (impassable, wet) == ("40", "80")
    text = page("ground-that-is-not-ground")
    assert "| `Impassable` | `0x40` |" in text
    assert "| `Wet` | `0x80` |" in text
    assert "`0xC0`" in text
    assert "This page's primary source is not ServUO" in text


# --- and the guard the greps above cannot be --------------------------------------


def test_the_committed_pages_still_derive_from_the_sources():
    """`--check` re-runs the extractor and diffs. The greps above catch a source that
    moved; this catches a page somebody edited by hand — including a number changed to
    match a test."""
    done = subprocess.run([sys.executable, str(EXTRACTOR), "--check"],
                          capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_pattern_that_stops_matching_raises_rather_than_skipping():
    """§4.2's rule, as a test on the extractor itself: no fallback, no partial page."""
    sys.path.insert(0, str(REPO / "scripts"))
    import extract_world_kb as ex

    tree = ex.Tree(SERVUO, "servuo")
    with pytest.raises(ex.ExtractError):
        tree.find("Server/Map.cs", r"private const int NoSuchConstant = (\d+);")
    with pytest.raises(ex.ExtractError):
        tree.find("Server/Map.cs", r"eye\.Z \+= 14;")  # two of them, not one
    with pytest.raises(ex.ExtractError):
        tree.text("Server/NoSuchFile.cs")

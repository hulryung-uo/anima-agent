"""`CombatMockBody` — the fight, the death, and the recovery, with no shard and no LLM.

PHASE1-IMPL §7 and §10. PLAN §5 wrote the hole down ("MockBody cannot imitate combat,
targeting, or death") and this is the file that says it is closed. Two rules run
through every test here:

1. **The mock imitates the SERVER, not the brain.** Where PHASE1-IMPL §7 and ServUO
   disagree the tests follow ServUO, and each place they do is named in the test that
   pins it — the damage event's direction (`test_a_damage_event_names_who_was_hurt`)
   and the absent kill line (`test_a_kill_says_nothing_in_the_journal`). A double that
   helps is a double that teaches a lesson the shard takes back.
2. **The verdict comes from observations, never from the body's own fields.** The
   tools and reflexes being built on top of this only ever see an `Observation`, so a
   test that reached into `body.creatures` to prove something the observation cannot
   show would be proving it for nobody.

The last test is P1-A's completion criterion: one script that drives enemy approach →
damage → counterattack → the player's death → corpse → ghost → healer → resurrection
using nothing but `Body.act`. No tool exists yet when this file is written; that is
the point of it.
"""

from __future__ import annotations

import random

import pytest

from anima_agent.anima2.constants import (
    BANDAGE_GRAPHIC,
    CORPSE_GRAPHIC,
    GHOST_BODY,
    GOLD_GRAPHIC,
    RESURRECT_HITS,
    RESURRECTION_CONTINUE_BUTTON,
    RESURRECTION_TITLE_CLILOC,
)
from anima_agent.anima2.contract import (
    Attack,
    BuyItems,
    GumpResponse,
    PickUp,
    PopupRequest,
    PopupSelect,
    Position,
    TargetObject,
    Use,
    Walk,
    WalkTo,
    WarMode,
)
from anima_agent.anima2.mock_ext import (
    BANDAGE_SLIP_PENALTY,
    BANDAGE_TICKS,
    ETTIN_BODY,
    ETTIN_DAMAGE_HI,
    ETTIN_DAMAGE_LO,
    ETTIN_GOLD_HI,
    ETTIN_GOLD_LO,
    ETTIN_SERIALS,
    RECENT_DAMAGE_CAP,
    VENDOR_GAP,
    VENDOR_WINDOW_SIZE,
    WARRIOR_BANDAGE_SERIAL,
    WARRIOR_GOLD_SERIAL,
    WARRIOR_HEALER_SERIAL,
    WARRIOR_PACK_SERIAL,
    WARRIOR_SERIAL,
    WARRIOR_STAND,
    WARRIOR_SWORD_SERIAL,
    WARRIOR_VENDOR_SERIAL,
    make_combat_world,
)

ETTIN = ETTIN_SERIALS[0]


def run(body, ticks: int, *, until=None):
    """Observe `ticks` times, stopping early when `until(obs)` is true.

    The returned observation is the last one, EXCEPT that its `new_journal` carries
    every line the whole run produced. `new_journal` is a per-observation delta, so a
    caller waiting twenty-three ticks for a bandage would otherwise be handed the
    empty tick after the one that spoke.
    """
    obs, journal = body.observe(), []
    for tick in range(ticks):
        if tick:
            obs = body.observe()
        journal += obs.new_journal
        if until is not None and until(obs):
            break
    obs.new_journal = journal
    return obs


def mobile(obs, serial):
    return next((m for m in obs.mobiles if m.serial == serial), None)


def item(obs, serial):
    return next((i for i in obs.items if i.serial == serial), None)


def corpses(obs):
    return [i for i in obs.items if i.graphic == CORPSE_GRAPHIC]


# --- §7.1 the creature: approach and damage --------------------------------------


def test_a_pinned_creature_never_takes_a_step(combat_world):
    """`[Set CantWalk true` (`village.py:3323-3364`) is the fixture the staging builds,
    and the tools must not silently depend on it — but the world must honour it, or a
    warrior staged two tiles from its prey is in melee before its first tick."""
    body = combat_world(ettins=1, pinned=True)
    before = mobile(body.observe(), ETTIN).pos
    after = run(body, 20)
    assert mobile(after, ETTIN).pos == before
    assert after.player.hits == after.player.hits_max


def test_an_unpinned_creature_walks_into_reach_and_then_hits(combat_world):
    body = combat_world(ettins=1, pinned=False)
    obs = run(body, 40, until=lambda o: o.player.hits < o.player.hits_max)
    assert obs.player.hits < obs.player.hits_max
    assert mobile(obs, ETTIN).distance <= 1, "it closed before it swung"


def test_a_creature_swings_on_its_own_interval_not_every_tick(combat_world):
    """Five ticks is ~2s at the 400ms pump. The number is approximate and says so; what
    must NOT be approximate is that a tick is not a swing — an LLM round trip is
    1.5-3s (PLAN §7), and a mock that hit every tick would make every reflex look too
    slow and every tool look fatal."""
    body = combat_world(ettins=1, pinned=False)
    run(body, 60)
    hits = [d for d in body.observe().recent_damage if d.serial == WARRIOR_SERIAL]
    assert 2 <= len(hits) <= 12, f"{len(hits)} swings in 60 ticks is not a swing timer"
    assert all(ETTIN_DAMAGE_LO <= d.amount <= ETTIN_DAMAGE_HI for d in hits), (
        "damage outside Ettin.cs:22's SetDamage(7, 17)")


def test_a_damage_event_names_who_was_hurt_not_who_swung(combat_world):
    """**A deliberate departure from PHASE1-IMPL §7.1**, recorded here rather than in a
    commit message.

    §7.1 asks for `(seq, creature.serial, amount)` on a hit the PLAYER takes. The 0x0B
    packet does not work that way: `anima_core::World::push_damage` documents it as
    "`serial` took `amount` HP", and the bridge ships it unchanged, so a hit we take
    arrives carrying OUR serial. A mock that inverted the field would have the report
    layer read the shard's events backwards on the first live day — the exact class of
    defect §12/R4 exists to bound. Attribution comes from `combatant` and from who is
    standing next to you, both of which this world also serves.
    """
    body = combat_world(ettins=1, pinned=False, ettin_hits=400)
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    obs = run(body, 60)
    took = {d.serial for d in obs.recent_damage}
    assert WARRIOR_SERIAL in took, "a hit we took must carry our own serial"
    assert ETTIN in took, "a hit we landed must carry the creature's serial"
    assert obs.combatant == ETTIN, "who we are fighting is `combatant`'s job"


def test_the_damage_ring_is_the_whole_capped_buffer_every_poll(combat_world):
    """`anima_core::MAX_RECENT_DAMAGE` is a COUNT cap and the wire re-sends the whole
    ring, which is why a consumer dedupes on `seq` rather than treating it as a delta
    (§6). PHASE1-IMPL §7.7 asks for a 25-tick window instead; the mock follows the
    bridge, because the bridge is what a live day reads."""
    body = combat_world(ettins=2, pinned=False)
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    obs = run(body, 200)
    assert len(obs.recent_damage) <= RECENT_DAMAGE_CAP
    seqs = [d.seq for d in obs.recent_damage]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert body.observe().recent_damage[0].seq == seqs[0], "the ring is not a delta"


# --- §7.2 our attack and the corpse it leaves ------------------------------------


def test_attack_alone_achieves_nothing_out_of_war_mode(combat_world):
    """§1.2(e): anima2 issued `Attack` for 831 consecutive ticks and never swung."""
    body = combat_world(ettins=1)
    prey = mobile(body.observe(), ETTIN).pos
    body.player.pos = Position(prey.x + 1, prey.y, prey.z)   # adjacent, sword in hand
    body.act(Attack(ETTIN))
    before = mobile(body.observe(), ETTIN).hits
    assert mobile(run(body, 30), ETTIN).hits == before


def test_attack_alone_achieves_nothing_out_of_reach(combat_world):
    """The other half of §1.2(e): the server does not walk the player into reach. A
    sword is one tile, and `attack` — not the model, not the server — is what closes
    the distance."""
    body = combat_world(ettins=1, pinned=True)
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    before = mobile(body.observe(), ETTIN).hits
    assert mobile(body.observe(), ETTIN).distance == 2
    assert mobile(run(body, 30), ETTIN).hits == before


def test_a_kill_leaves_a_corpse_a_link_and_coin_inside_it(combat_world):
    body = combat_world(ettins=1, ettin_hits=40)
    body.player.pos = Position(WARRIOR_STAND[0] + 1, WARRIOR_STAND[1] + 1, 0)
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    obs = run(body, 60, until=lambda o: mobile(o, ETTIN) is None)

    assert mobile(obs, ETTIN) is None, "a dead creature is not a mobile any more"
    assert len(corpses(obs)) == 1
    corpse = corpses(obs)[0]
    assert obs.corpse_of == [type(obs.corpse_of[0])(corpse=corpse.serial, killed=ETTIN)]
    assert corpse.amount == ETTIN_BODY, (
        "a corpse carries the dead thing's BODY in `amount` (recovery.py:607-638)")
    assert obs.combatant is None, "the fight is over"

    body.act(Use(corpse.serial))
    coin = next(i for i in body.observe().items
                if i.graphic == GOLD_GRAPHIC and i.container == corpse.serial)
    assert ETTIN_GOLD_LO <= coin.amount <= ETTIN_GOLD_HI, (
        "Meager+Average = 5d10+25 + 10d10+50 (Ettin.cs:70-72, LootPack.cs:424-441)")


def test_a_corpse_shows_nothing_until_somebody_opens_it(combat_world):
    """ServUO sends a container's contents (0x3C) on open, not on sight.

    Modelling that is what makes `loot`'s `Use` → settle → re-`Use` ladder (§4) mean
    anything offline: with the gold visible from the moment of death, the whole opening
    half of the tool would be dead code that passed its tests.
    """
    body = combat_world(ettins=1, ettin_hits=30)
    body.player.pos = Position(WARRIOR_STAND[0] + 1, WARRIOR_STAND[1] + 1, 0)
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    obs = run(body, 60, until=lambda o: corpses(o))
    corpse = corpses(obs)[0]
    assert not [i for i in obs.items if i.container == corpse.serial]
    body.act(Use(corpse.serial))
    assert [i for i in body.observe().items if i.container == corpse.serial]


def test_a_corpse_out_of_reach_does_not_open(combat_world):
    """`Corpse.Open`: `from.InRange(GetWorldLocation(), 2)`, and a refusal is silent."""
    body = combat_world(ettins=1, ettin_hits=30)
    body.player.pos = Position(WARRIOR_STAND[0] + 1, WARRIOR_STAND[1] + 1, 0)
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    obs = run(body, 60, until=lambda o: corpses(o))
    corpse = corpses(obs)[0]
    body.player.pos = Position(corpse.pos.x + 5, corpse.pos.y, 0)
    body.act(Use(corpse.serial))
    obs = body.observe()
    assert not [i for i in obs.items if i.container == corpse.serial]
    assert not obs.new_journal, "the server says nothing at all — §D17"


def test_a_kill_says_nothing_in_the_journal(combat_world):
    """**A second deliberate departure from PHASE1-IMPL §7.2**, which asks for a
    `You have killed an ettin.` line "as a label".

    There is no such line in `../servuo/Scripts`; ServUO sends nothing when an ordinary
    creature dies. Inventing one would let a tool or a report offline depend on
    evidence that does not exist live — R4 again — and nothing needs it: `attack`
    reports a kill from the mobile being gone plus `corpse_of`, and `[corpses]` reads
    the same two facts.
    """
    body = combat_world(ettins=1, ettin_hits=30)
    body.player.pos = Position(WARRIOR_STAND[0] + 1, WARRIOR_STAND[1] + 1, 0)
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    lines: list = []
    for _ in range(60):
        obs = body.observe()
        lines += obs.new_journal
        if corpses(obs):
            break
    assert corpses(obs), "the fixture must actually reach a kill"
    assert not [entry for entry in lines if "kill" in (entry.display or entry.text).lower()]


# --- §7.3/§7.4 our own death, the ghost, and the healer ---------------------------


@pytest.fixture
def doomed():
    """A warrior that cannot win: 60 hp against a creature it cannot chew through."""
    return make_combat_world(ettins=1, pinned=False, hits=60, ettin_hits=400,
                             ettin_damage=(40, 50))


def die(body):
    obs = run(body, 200, until=lambda o: o.player.dead)
    assert obs.player.dead, "the fixture was supposed to be fatal"
    return obs


def test_death_makes_a_ghost_and_a_corpse_holding_everything_we_wore(doomed):
    doomed.act(WarMode(True))
    doomed.act(Attack(ETTIN))
    obs = die(doomed)

    assert obs.player.body == GHOST_BODY and obs.player.hits == 0
    assert obs.war is False and obs.combatant is None, (
        "`Mobile.Resurrect` and death both drop war mode")
    corpse = next(c for c in corpses(obs) if c.amount == 0x190)
    assert [link for link in obs.corpse_of
            if link.corpse == corpse.serial and link.killed == WARRIOR_SERIAL]
    equip = next(e for e in obs.corpse_equip if e.corpse == corpse.serial)
    assert WARRIOR_SWORD_SERIAL in {e.serial for e in equip.entries}, (
        "the sword we died holding is on the corpse's equipment layout (0x89)")
    assert doomed.items[WARRIOR_BANDAGE_SERIAL].container == corpse.serial, (
        "and the pack went with it")
    assert doomed.items[WARRIOR_PACK_SERIAL].container == WARRIOR_SERIAL, (
        "but the pack ITSELF stays worn — a ghost keeps its backpack")


def test_a_ghost_may_walk_and_click_and_nothing_else(doomed):
    doomed.act(WarMode(True))
    doomed.act(Attack(ETTIN))
    die(doomed)
    doomed.act(WarMode(True))
    doomed.act(Attack(ETTIN))
    doomed.act(PickUp(serial=WARRIOR_SWORD_SERIAL))
    obs = doomed.observe()
    assert obs.war is False and obs.combatant is None and doomed.held is None
    here = obs.player.pos
    doomed.act(Walk(dir=0))
    assert doomed.observe().player.pos != here, "but walking is how it reaches a healer"


def test_the_healer_gump_is_exactly_the_shape_recovery_accepts(doomed):
    """`skills/recovery.py:427-438`'s `_is_free_resurrection` is run against the gump —
    the real upstream predicate, lifted out of the file by AST so that no part of the
    anima2 rule engine is imported to do it. A gump this world produced that the
    predicate refused would be a fixture that can never test the recovery path."""
    doomed.act(WarMode(True))
    doomed.act(Attack(ETTIN))
    die(doomed)
    doomed.act(WalkTo(x=WARRIOR_STAND[0] - VENDOR_GAP, y=WARRIOR_STAND[1]))
    obs = run(doomed, 120, until=lambda o: o.gumps)
    assert obs.gumps, "a ghost that reaches a healer is offered a resurrection"

    gump = obs.gumps[0]
    clilocs = {e["text"]["cliloc"]["id"] for e in gump.elements if "text" in e}
    replies = {e["reply_id"] for e in gump.elements if e.get("type") == "button"}
    assert RESURRECTION_TITLE_CLILOC in clilocs
    assert RESURRECTION_CONTINUE_BUTTON in replies
    assert _upstream_is_free_resurrection()(gump) is True


def test_answering_the_gump_brings_us_back_with_ten_hits_and_the_corpse_still_there(doomed):
    """`Server/Mobile.cs:3646-3675`. Ten hits, not full — a resurrection is the START
    of a recovery, and the gear is still lying on the ground where we left it. §1.2(c)
    is eight deaths caused by treating those as one step."""
    doomed.act(WarMode(True))
    doomed.act(Attack(ETTIN))
    die(doomed)
    doomed.act(WalkTo(x=WARRIOR_STAND[0] - VENDOR_GAP, y=WARRIOR_STAND[1]))
    obs = run(doomed, 120, until=lambda o: o.gumps)
    doomed.act(GumpResponse(serial=obs.gumps[0].serial, gump_id=obs.gumps[0].gump_id,
                            button=RESURRECTION_CONTINUE_BUTTON))
    obs = doomed.observe()

    assert obs.player.dead is False
    assert obs.player.hits == RESURRECT_HITS
    assert obs.player.body != GHOST_BODY
    assert obs.player.poisoned is False and obs.war is False
    assert not obs.gumps
    assert [c for c in corpses(obs) if c.amount == 0x190], "the corpse stays"


def test_a_healer_out_of_range_offers_nothing(doomed):
    doomed.act(WarMode(True))
    doomed.act(Attack(ETTIN))
    die(doomed)
    assert not run(doomed, 30).gumps
    assert doomed.healers[WARRIOR_HEALER_SERIAL].pos != doomed.player.pos


def _upstream_is_free_resurrection():
    """anima2's own predicate, exec'd out of `skills/recovery.py` with no imports.

    Importing `anima2.skills.recovery` would drag in `Skill`/`SkillContext` and the
    rule engine — the layer this project exists to replace and never imports. Reading
    the one static method out by AST gets the real code with none of that.
    """
    import ast
    from pathlib import Path

    source_path = Path(__file__).resolve().parents[2] / "anima2" / "anima2" / "skills" / "recovery.py"
    if not source_path.exists():
        pytest.skip(f"no anima2 checkout at {source_path}")
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    node = next(n for cls in tree.body if isinstance(cls, ast.ClassDef)
                for n in cls.body
                if isinstance(n, ast.FunctionDef) and n.name == "_is_free_resurrection")
    node.decorator_list = []
    scope = {"RESURRECTION_TITLE_CLILOC": RESURRECTION_TITLE_CLILOC,
             "RESURRECTION_CONTINUE_BUTTON": RESURRECTION_CONTINUE_BUTTON}
    exec(compile(ast.Module(body=[node], type_ignores=[]),  # noqa: S102
                 str(source_path), "exec"), scope)
    return scope["_is_free_resurrection"]


# --- §7.5 bandages: the cursor, the delay, and the slips --------------------------


def bandage(body, *, target=WARRIOR_SERIAL):
    body.act(Use(WARRIOR_BANDAGE_SERIAL))
    cursor = body.observe().pending_target
    assert cursor is not None, "a bandage opens a target cursor"
    assert (cursor.target_type, cursor.cursor_flag) == (0, 2), (
        "object + beneficial — the pair survival.py:158-231 validates")
    body.act(TargetObject(serial=target))
    return body.observe()


def test_a_bandage_heals_after_nine_seconds_and_not_before(combat_world):
    """`BANDAGE_TICKS = 23` is `Bandage.cs:726-736`'s non-AOS `9.4 + 0.6*((120-dex)/10)`
    at Dex 125 → 9.1s over a 400ms pump. anima2's documents say "about 16 seconds" and
    that number is from nowhere (§1.3/C2). Nine seconds is what a reflex has to plan
    around, and it is why stepping out of reach first is worth the steps."""
    body = combat_world(ettins=0, hits=60)
    obs = bandage(body)
    assert obs.pending_target is None, "answering the cursor consumes it"
    assert body.items[WARRIOR_BANDAGE_SERIAL].amount == 99, "one bandage spent"

    mid = run(body, BANDAGE_TICKS - 3)
    assert mid.player.hits == 60, "nothing lands early"
    landed = run(body, 6)
    assert landed.player.hits > 60
    assert {e.cliloc for e in landed.new_journal} & {500968, 500969}


def test_the_heal_is_servuos_forty_three_to_eighty(combat_world):
    """`Bandage.cs:516-522` non-AOS: `anatomy/5 + healing/5 + 3` .. `anatomy/5 +
    healing/2 + 10`, which at 100/100 is 43..80 (§1.3/C3). The range is what makes
    "a net loss, not void" calculable at all."""
    seen = []
    for seed in range(12):
        body = make_combat_world(ettins=0, hits=1, seed=seed)
        bandage(body)
        seen.append(run(body, BANDAGE_TICKS + 2).player.hits - 1)
    assert all(43 <= h <= 80 for h in seen), seen
    assert len(set(seen)) > 1, "one RNG, but it must actually roll"


def test_every_hit_taken_costs_the_heal_a_flat_four(combat_world):
    """**Flat 4, not a 35% multiplier.** `Bandage.cs:529-536`'s `toHeal -= toHeal *
    slips * 0.35` is the AOS branch and this shard is T2A (`Expansion.cfg:15`), so the
    else-branch `toHeal -= m_Slips * 4` runs. anima2 quotes the AOS form in three
    documents and concludes "bandaging in melee is VOID"; the true reading is "a net
    loss that grows with the number of things hitting you" (§1.3/C1).

    The comparison is like for like — same seed, same roll, one run interrupted.
    """
    quiet = make_combat_world(ettins=0, hits=40, seed=7)
    bandage(quiet)
    calm_gain = run(quiet, BANDAGE_TICKS + 2).player.hits - 40

    harried = make_combat_world(ettins=0, hits=40, seed=7)
    bandage(harried)
    slips = 3
    for _ in range(slips):
        harried.hurt(WARRIOR_SERIAL, 5)
    obs = run(harried, BANDAGE_TICKS + 2)
    hurt_gain = obs.player.hits - (40 - 5 * slips)
    assert calm_gain - hurt_gain == slips * BANDAGE_SLIP_PENALTY


def test_a_bandage_on_an_unhurt_body_is_refused_and_not_spent(combat_world):
    body = combat_world(ettins=0)
    obs = bandage(body)
    assert {e.cliloc for e in obs.new_journal} == {500955}
    assert body.items[WARRIOR_BANDAGE_SERIAL].amount == 100, "nothing was consumed"
    assert run(body, BANDAGE_TICKS + 2).player.hits == obs.player.hits_max


def test_a_journal_line_carries_both_the_cliloc_and_the_words(combat_world):
    """The reflexes match on the id — a shard with another English table still says
    500969 — and the report shows the words. Filling only one leaves one path untested."""
    body = combat_world(ettins=0, hits=60)
    bandage(body)
    entry = next(e for e in run(body, BANDAGE_TICKS + 2).new_journal if e.cliloc)
    assert entry.cliloc in (500968, 500969)
    assert entry.display and entry.display[0].isupper()


def test_a_cure_roll_only_happens_when_there_is_poison_to_cure(combat_world):
    body = combat_world(ettins=0, hits=60)
    body.player.poisoned = True
    assert body.observe().buffs and body.observe().buffs[0].name == "Poison"
    bandage(body)
    obs = run(body, BANDAGE_TICKS + 2)
    cured = not obs.player.poisoned
    failed = 1010060 in {e.cliloc for e in obs.new_journal}
    assert cured != failed, "either the poison is gone or the failure line is there"
    assert bool(obs.buffs) == obs.player.poisoned, "the icon bar tracks the state"


def test_dying_mid_bandage_leaves_no_cursor_and_no_pending_heal(doomed):
    """C14's undefined state: the survive reflex is holding a cursor when the body
    dies. The world must not keep either half, or `[in hand]` and `pending_target`
    both lie to the recovery that follows."""
    doomed.player.hits = 40
    doomed.act(Use(WARRIOR_BANDAGE_SERIAL))
    assert doomed.observe().pending_target is not None
    die(doomed)
    obs = doomed.observe()
    assert obs.pending_target is None
    assert run(doomed, BANDAGE_TICKS + 2).player.hits == 0, "no heal lands on a ghost"


# --- §7.6 the vendor's partial window --------------------------------------------


def open_buy_window(body):
    body.act(PopupRequest(serial=WARRIOR_VENDOR_SERIAL))
    menu = body.observe().popup
    entry = next(e for e in menu.entries if e.cliloc == 3_006_103)
    body.act(PopupSelect(serial=WARRIOR_VENDOR_SERIAL, index=entry.index))
    return body.observe().shop_buy


def test_the_buy_window_shows_a_subset_and_a_different_one_each_opening(combat_world):
    """`market.py:193`'s live defect: ServUO shows ~15 of 45 entries and re-rolls the
    subset every opening. It is a BODY defect the model cannot see, which is why
    `vendor_buy` re-rolls for it four times (§1.2) — and this is the only way that
    path will ever get offline coverage."""
    body = combat_world()
    body.player.pos = Position(WARRIOR_STAND[0] + VENDOR_GAP - 1, WARRIOR_STAND[1], 0)
    windows = [tuple(e.serial for e in open_buy_window(body).entries) for _ in range(6)]
    assert all(len(w) == VENDOR_WINDOW_SIZE for w in windows)
    assert len(set(windows)) > 1, "a window that never changes is not this defect"
    assert body.vendors[WARRIOR_VENDOR_SERIAL].opens == 6


def test_the_windows_are_deterministic_for_one_seed(combat_world):
    """Replay (`scripts/replay.py`) has to reach the same verdict from the same tape,
    and every roll in this world comes from the one `random.Random` the fixture seeds."""
    def windows(seed):
        body = make_combat_world(seed=seed)
        body.player.pos = Position(WARRIOR_STAND[0] + VENDOR_GAP - 1, WARRIOR_STAND[1], 0)
        return [tuple(e.serial for e in open_buy_window(body).entries) for _ in range(4)]

    assert windows(11) == windows(11)
    assert windows(11) != windows(12)


def test_a_purchase_moves_coin_out_and_goods_in_merging_the_stack(combat_world):
    body = combat_world(gold=500)
    body.player.pos = Position(WARRIOR_STAND[0] + VENDOR_GAP - 1, WARRIOR_STAND[1], 0)
    for _ in range(8):
        window = open_buy_window(body)
        offer = next((e for e in window.entries if e.graphic == BANDAGE_GRAPHIC), None)
        if offer is not None:
            break
        body.act(BuyItems(vendor=WARRIOR_VENDOR_SERIAL, items=[]))
    assert offer is not None, "eight openings and never the bandages — reroll is broken"

    body.act(BuyItems(vendor=WARRIOR_VENDOR_SERIAL, items=[(offer.serial, 10)]))
    obs = body.observe()
    assert obs.shop_buy is None, "ServUO closes the window on a completed order"
    assert item(obs, WARRIOR_GOLD_SERIAL).amount == 500 - offer.price * 10
    bandages = [i for i in obs.items
                if i.graphic == BANDAGE_GRAPHIC and i.container == WARRIOR_PACK_SERIAL]
    assert len(bandages) == 1 and bandages[0].amount == 110, (
        "one pile, not two — the shard merges, and a tool that proved a purchase by "
        "'a new serial appeared' would be right here and wrong live")


def test_a_purchase_it_cannot_pay_for_moves_nothing(combat_world):
    """`BaseVendor.OnBuyItems` totals the order and refuses the whole thing. anima2's
    mock deducted whatever was there and handed the goods over, so "not enough gold"
    was a state no offline test could reach."""
    body = combat_world(gold=5)
    body.player.pos = Position(WARRIOR_STAND[0] + VENDOR_GAP - 1, WARRIOR_STAND[1], 0)
    for _ in range(8):
        window = open_buy_window(body)
        offer = next((e for e in window.entries if e.graphic == BANDAGE_GRAPHIC), None)
        if offer is not None:
            break
        body.act(BuyItems(vendor=WARRIOR_VENDOR_SERIAL, items=[]))
    assert offer is not None
    body.act(BuyItems(vendor=WARRIOR_VENDOR_SERIAL, items=[(offer.serial, 50)]))
    obs = body.observe()
    assert item(obs, WARRIOR_GOLD_SERIAL).amount == 5, "no coin left the pack"
    assert body.items[WARRIOR_BANDAGE_SERIAL].amount == 100, "and nothing arrived"


# --- §7.7 what an observation carries --------------------------------------------


def test_an_observation_carries_the_whole_phase_one_surface(combat_world):
    body = combat_world(ettins=1)
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    obs = body.observe()
    assert obs.war is True and obs.combatant == ETTIN
    assert obs.skills and {s.id for s in obs.skills} == {1, 17}
    assert obs.terrain is not None, "the routed body's window is still there"
    assert obs.buffs == []
    assert obs.corpse_of == [] and obs.corpse_equip == []


def test_one_rng_drives_the_whole_world(combat_world):
    """Same seed, same day — twice, action for action. Without this `replay.py` is
    telling a story rather than re-running one (§7)."""
    def tape(seed):
        body = make_combat_world(ettins=1, pinned=False, seed=seed, ettin_hits=60)
        body.act(WarMode(True))
        body.act(Attack(ETTIN))
        return [(o.player.hits, tuple((d.seq, d.serial, d.amount) for d in o.recent_damage))
                for o in (body.observe() for _ in range(80))]

    assert tape(3) == tape(3)
    assert tape(3) != tape(4)
    assert isinstance(make_combat_world().rng, random.Random)


# --- P1-A's completion criterion --------------------------------------------------


def test_a_whole_death_and_recovery_with_no_tool_at_all():
    """PHASE1-IMPL §11, P1-A: **one script, `Body` actions only.**

    Enemy approaches → it damages us → we hit back → we die → a corpse → a ghost →
    a healer → a resurrection. No tool, no activity, no reflex, no model: everything
    below is `body.act(...)` and `body.observe()`, which is the whole claim P1-A has
    to be able to make before P1-B and P1-C can build on this world.

    It is written as a narrative on purpose. The individual behaviours are pinned
    above; what this asserts is that they COMPOSE — that the corpse a death leaves is
    the corpse the ghost can walk away from and the healer's gump still fires
    afterwards, which is precisely the sequence anima2 lost eight warriors inside
    (§1.2(c)).
    """
    body = make_combat_world(ettins=1, pinned=False, prey_gap=8, hits=90,
                             ettin_hits=200, ettin_damage=(20, 30), seed=1849)
    stand = body.observe().player.pos

    # 1. It approaches. We are untouched and it is not yet in reach.
    first = body.observe()
    assert first.player.hits == 90 and mobile(first, ETTIN).distance > 1

    # 2. It closes and hits us. The damage event names US, and `[threats]` will read
    #    the attacker off `combatant` and the tile it is standing on.
    hurt = run(body, 60, until=lambda o: o.player.hits < 90)
    assert hurt.player.hits < 90
    assert mobile(hurt, ETTIN).distance <= 1
    assert any(d.serial == WARRIOR_SERIAL for d in hurt.recent_damage)

    # 3. We hit back — war mode first, because `Attack` alone does nothing.
    body.act(WarMode(True))
    body.act(Attack(ETTIN))
    traded = run(body, 40, until=lambda o: mobile(o, ETTIN).hits < 200)
    assert traded.war is True and traded.combatant == ETTIN
    assert mobile(traded, ETTIN).hits < 200, "our swings land too"

    # 4. It is bigger than we are. We die.
    dead = run(body, 400, until=lambda o: o.player.dead)
    assert dead.player.dead, "the fixture must actually kill us"
    assert dead.war is False and dead.combatant is None

    # 5. A corpse, carrying our body id and linked to us by `corpse_of`.
    corpse = next(c for c in corpses(dead) if c.amount == 0x190)
    assert [link for link in dead.corpse_of
            if link.corpse == corpse.serial and link.killed == WARRIOR_SERIAL]
    assert corpse.pos.x == dead.player.pos.x and corpse.pos.y == dead.player.pos.y
    equip = next(e for e in dead.corpse_equip if e.corpse == corpse.serial)
    assert WARRIOR_SWORD_SERIAL in {e.serial for e in equip.entries}

    # 6. A ghost: the body id changes and nothing but walking works.
    assert dead.player.body == GHOST_BODY
    body.act(Attack(ETTIN))
    assert body.observe().combatant is None

    # 7. It walks to the healer, twelve tiles west, past the creature that killed it.
    body.act(WalkTo(x=stand.x - VENDOR_GAP, y=stand.y))
    offered = run(body, 200, until=lambda o: o.gumps)
    assert offered.gumps, "a ghost that reaches a healer is offered a resurrection"
    assert _upstream_is_free_resurrection()(offered.gumps[0]) is True

    # 8. It answers, and comes back with ten hits and its gear still on the ground.
    gump = offered.gumps[0]
    body.act(GumpResponse(serial=gump.serial, gump_id=gump.gump_id,
                          button=RESURRECTION_CONTINUE_BUTTON))
    alive = body.observe()
    assert alive.player.dead is False
    assert alive.player.hits == RESURRECT_HITS
    assert alive.player.body == 0x190
    assert not alive.gumps
    assert [c for c in corpses(alive) if c.serial == corpse.serial], (
        "the corpse is still out there — recovering it is a separate errand, and "
        "§1.2(c) is what happens when that is forgotten")


def test_every_item_the_mock_stores_is_keyed_by_its_own_serial():
    """A corpse and the gold inside it must not share a serial.

    `self.items[self._next_serial()] = ItemView(serial=self._combat_serial_seq, ...)`
    reads the counter on the right-hand side *before* the subscript bumps it, so the
    gold inherited the corpse's serial while the dict filed it under the next one. A
    `loot` tool resolving the observed serial then picked up the corpse instead of the
    coin, and any `body.items[serial]` lookup disagreed with iterating `.values()`.
    """
    body = make_combat_world()
    creature = next(iter(body.creatures.values()))
    body._kill_creature(creature)

    assert [k for k, item in body.items.items() if k != item.serial] == []
    observed = [item.serial for item in body.observe().items]
    assert len(observed) == len(set(observed))

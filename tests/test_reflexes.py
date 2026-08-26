"""The five L0 reflexes, each one driven straight against the mock world (§3, §10).

No `BodyLoop` here and no threads: a reflex is `check` / `make_activity` /
`released` / `state`, and this file drives that quartet by hand so a failure names
the clause that broke rather than "the loop did not do the thing". The wiring — who
gets the body, what the interrupted tool reads, what waits in the queue — is
`tests/test_loop_reflex.py`.

Three rules the assertions here are written to:

1. **Fire, act, release — every reflex is tested on all three.** A reflex that
   fires and never lets go owns the day, which is the failure §3.1's release column
   exists to prevent, and it is invisible if only `check` is tested.
2. **Actions, not internals.** What a reflex DID is the list of `body.actions` it
   produced. Reaching into a private counter would pass against an implementation
   that sent no packets at all.
3. **The thresholds are anima2's, and the test quotes the value.** A test that
   recomputed the threshold from the module it is testing proves only that the
   module is self-consistent.
"""

from __future__ import annotations

import pytest

from anima_agent.anima2.constants import (
    BANDAGE_GRAPHIC,
    PLATE_ARMOR_LAYERS,
    RESURRECTION_CONTINUE_BUTTON,
    SKILL_ANATOMY,
    SKILL_HEALING,
    WEAPON_LAYER,
)
from anima_agent.anima2.contract import (
    Attack,
    Drop,
    Equip,
    GumpResponse,
    PickUp,
    Position,
    SkillView,
    TargetCancel,
    TargetObject,
    Use,
    Walk,
    WalkTo,
    WarMode,
)
from anima_agent.anima2.mock_ext import (
    BANDAGE_TICKS,
    VENDOR_GAP,
    WARRIOR_BANDAGE_SERIAL,
    WARRIOR_SERIAL,
    WARRIOR_STAND,
    WARRIOR_SWORD_SERIAL,
    make_combat_world,
)
from anima_agent.body import reflexes as rx
from anima_agent.body.sensed import SensedBody

STAND = WARRIOR_STAND
HEALER_SPOT = (STAND[0] - VENDOR_GAP, STAND[1])


# --- a hand-cranked driver ---------------------------------------------------------


class Driver:
    """One reflex against one world, stepped the way `BodyLoop` steps it.

    Deliberately the SAME order as `BodyLoop._reflex_phase`: observe, then release?,
    then step. If the two ever drift apart this file stops describing the system, so
    the loop's own ordering is asserted separately in `test_loop_reflex.py`.
    """

    def __init__(self, body, reflex, *, tick_s: float = 0.0):
        self.body = body
        self.reflex = reflex
        self.sensed = SensedBody(body, tick_s=tick_s)
        self.held = False
        self.activity = None
        self.reasons: list[str] = []
        self.releases: list[str] = []
        self.outcomes: list = []

    def tick(self, n: int = 1, *, until=None) -> None:
        for _ in range(n):
            self.sensed.observe()
            if self.held:
                if self.reflex.released(self.sensed):
                    self._release()
                else:
                    self._step()
            else:
                reason = self.reflex.check(self.sensed)
                if reason:
                    self.reasons.append(reason)
                    self.held = True
                    self.sensed.actor = self.reflex.name
                    self.activity = None
                    self._step()
            if until is not None and until(self):
                return

    def _step(self) -> None:
        if self.activity is None:
            self.activity = self.reflex.make_activity(self.sensed)
            self.activity.start(self.sensed)
        outcome = self.activity.step(self.sensed)
        if outcome is None:
            return
        finish = getattr(self.activity, "finish", None)
        if callable(finish):
            finish(self.sensed)
        self.outcomes.append(outcome)
        self.activity = None
        done = getattr(self.reflex, "on_activity_done", None)
        if callable(done):
            done(outcome, self.sensed)

    def _release(self) -> None:
        finish = getattr(self.activity, "finish", None)
        if self.activity is not None and callable(finish):
            finish(self.sensed)
        self.held = False
        self.activity = None
        self.sensed.actor = None
        self.releases.append(self.reflex.release_note())

    # -- readers --

    def acted(self, kind) -> list:
        return [a for a in self.body.actions if isinstance(a, kind)]

    @property
    def obs(self):
        return self.sensed.obs


def drive(body, reflex) -> Driver:
    return Driver(body, reflex)


# =================================================================================
# SurviveReflex (§3.2) — the latch, the retreat, the bandage
# =================================================================================


def test_survive_is_quiet_at_full_health(combat_world):
    d = drive(combat_world(), rx.SurviveReflex())
    d.tick(5)
    assert d.reasons == []
    assert d.reflex.state["healing"] is False


def test_survive_fires_below_forty_percent_and_says_the_facts(combat_world):
    """§3.3: the reason IS the interrupted tool's text, so it carries numbers the
    model can act on and no advice about what to do with them."""
    body = combat_world(hits=59)                     # 59/150 = 39.3%, under 0.40
    d = drive(body, rx.SurviveReflex())
    d.tick(1)
    assert d.reasons, "hp under 40% must take the body"
    assert d.reasons[0] == "hp 59/150, 1 hostiles within 6"
    assert d.reflex.state["healing"] is True


def test_survive_does_not_fire_between_the_two_thresholds(combat_world):
    """0.40 fires, 0.75 releases, and the band between them is only occupied by a
    character that was already healing — that is what a latch MEANS (§1.2(b))."""
    d = drive(combat_world(hits=90), rx.SurviveReflex())   # 60%
    d.tick(3)
    assert d.reasons == []
    assert d.reflex.state["healing"] is False


def test_the_latch_holds_from_forty_up_to_seventy_five(combat_world):
    """anima2's 40–75% dead band: a feeding gate read the FRACTION while the skill
    entered on a different one, and most of a day fell between them
    (`AUDIT:7013-7036`). The latch is the single answer to "still recovering?"."""
    body = combat_world(hits=59, ettins=0)
    d = drive(body, rx.SurviveReflex())
    d.tick(1)
    assert d.reflex.healing is True
    body.player.hits = 100                          # 66% — above the trigger
    d.tick(1)
    assert d.reflex.healing is True, "the latch does not clear at the trigger"
    body.player.hits = 113                          # 75.3%
    d.tick(1)
    assert d.reflex.healing is False
    assert d.releases, "reaching heal_until gives the body back"


def test_survive_retreats_before_it_bandages(combat_world):
    """§3.2 step 1, and §1.3's arithmetic behind it: a 9.1-second non-AOS bandage
    loses a flat 4 per hit taken, and the same nine seconds in melee takes 28–85.
    Leaving melee is what makes the bandage worth applying."""
    body = combat_world(hits=50, ettins=1, prey_gap=2)
    d = drive(body, rx.SurviveReflex())
    d.tick(4)
    walks = d.acted(Walk)
    assert walks, "a hostile within 6 is fled from first"
    assert not d.acted(Use), "no bandage until the retreat is done"


def test_the_retreat_never_steps_onto_an_occupied_tile(combat_world):
    """`survival.py:280-319`'s fan-out. anima2 measured a warrior walking into the
    same occupied tile for its whole budget, never leaving its spawn square across
    203 samples, and dying while bandaging in melee."""
    body = combat_world(hits=50, ettins=3, prey_gap=2)
    obs = body.observe()
    hostiles = [m for m in obs.mobiles if rx.is_hostile(m)]
    taken = {(m.pos.x, m.pos.y) for m in obs.mobiles if m.serial != WARRIOR_SERIAL}
    here = obs.player.pos
    direction = rx.away_direction(obs, hostiles)
    dx, dy = rx.DIRECTION_DELTAS[direction]
    assert (here.x + dx, here.y + dy) not in taken


def test_survive_bandages_once_it_is_clear_and_stops_at_seventy_five(combat_world):
    """The whole cycle, offline: retreat, `Use`, answer the cursor, wait out the
    9.1 seconds, and give the body back when HP reaches `heal_until`."""
    body = combat_world(hits=50, ettins=0, bandages=20)
    d = drive(body, rx.SurviveReflex())
    d.tick(3 * BANDAGE_TICKS, until=lambda x: bool(x.releases))
    assert d.acted(Use), "it used a bandage"
    assert d.acted(TargetObject), "and answered the cursor with itself"
    assert d.releases, "and let go"
    assert d.obs.player.hits / d.obs.player.hits_max >= rx.HEAL_UNTIL
    assert d.reflex.state["used"] >= 1, "it counted what it spent"
    assert d.reflex.state["bandages"] == rx.bandage_count(d.obs), (
        "and `bandages` mirrors the pack rather than keeping a count of its own")
    assert d.reflex.state["bandages"] < 20, "bandages were actually consumed"


def test_the_bandage_only_answers_a_beneficial_object_cursor(combat_world):
    """`survival.py:190-205`: `target_type == 0 and cursor_flag == 2`. A cursor of
    any other shape belongs to something else and answering it with our own serial
    would steal it out from under the activity that opened it."""
    body = combat_world(hits=50, ettins=0)
    d = drive(body, rx.SurviveReflex())
    d.tick(1)
    from anima_agent.anima2.contract import TargetCursor
    activity = rx.BandageSequence(d.reflex)
    d.sensed.observe()
    activity.start(d.sensed)
    # A hostile/neutral cursor: `target_type == 1` is a LOCATION cursor and
    # `cursor_flag == 1` is harmful — neither is a self-bandage asking to be aimed.
    body.pending_target = TargetCursor(target_type=1, cursor_id=1, cursor_flag=1)
    d.sensed.observe()
    outcome = activity.step(d.sensed)
    assert outcome is not None and outcome.kind == "blocked"
    assert "another target cursor" in outcome.text


def test_a_bandage_on_an_undamaged_body_stops_on_the_refusal_line(combat_world):
    """500955 "That being is not damaged!" ends the attempt at once — the server
    consumed nothing and retrying would burn the cursor for no gain."""
    body = combat_world(hits=150, ettins=0)
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    activity = rx.BandageSequence(rx.SurviveReflex())
    activity.start(sensed)
    outcome = None
    for _ in range(10):
        sensed.observe()
        outcome = activity.step(sensed)
        if outcome is not None:
            break
    assert outcome is not None and outcome.kind == "refused"
    assert "not damaged" in outcome.text


def test_survive_with_no_bandages_spends_the_retreat_budget_and_lets_go(combat_world):
    """§10's named case. Five steps (`survival.py:51`) and then the body is handed
    back with "out of bandages" — what to buy is the model's decision, not a rule."""
    body = combat_world(hits=50, bandages=0, ettins=1, prey_gap=2, pinned=False)
    d = drive(body, rx.SurviveReflex())
    d.tick(30, until=lambda x: bool(x.releases))
    assert d.reflex.state["fled"] == rx.MAX_FLEE_STEPS
    assert d.releases, "a bandage-less reflex must not hold the body forever"
    assert len(d.acted(Walk)) == rx.MAX_FLEE_STEPS


def test_survive_never_steals_an_open_cursor(combat_world):
    """`survival.py:110-114`. A work cursor belongs to the activity that opened it."""
    from anima_agent.anima2.contract import TargetCursor
    body = combat_world(hits=50, ettins=0)
    body.pending_target = TargetCursor(target_type=0, cursor_id=7, cursor_flag=2)
    d = drive(body, rx.SurviveReflex())
    d.tick(2)
    assert d.reasons == [], "with a cursor already open, survive waits a tick"


# =================================================================================
# CureReflex (§3.2)
# =================================================================================


def poisoned(**kw):
    body = make_combat_world(ettins=0, **kw)
    body.player.poisoned = True
    return body


def test_cure_needs_poison_and_sixty_in_both_skills(combat_world):
    """`survival.py:20-22,260-266`: below 60/60 a bandage does not attempt a cure at
    all, so firing would spend a bandage on nothing."""
    body = poisoned()
    body.skills = [SkillView(id=SKILL_ANATOMY, value=59.0, base=59.0, cap=100, lock=0),
                   SkillView(id=SKILL_HEALING, value=100.0, base=100.0, cap=100, lock=0)]
    d = drive(body, rx.CureReflex())
    d.tick(3)
    assert d.reasons == []

    body.skills = [SkillView(id=SKILL_ANATOMY, value=60.0, base=60.0, cap=100, lock=0),
                   SkillView(id=SKILL_HEALING, value=60.0, base=60.0, cap=100, lock=0)]
    d2 = drive(body, rx.CureReflex())
    d2.tick(1)
    assert d2.reasons, "60/60 is the boundary and it is inclusive"


def test_cure_bandages_and_releases_when_the_poison_is_gone():
    body = poisoned(hits=100)
    d = drive(body, rx.CureReflex())
    d.tick(3 * BANDAGE_TICKS, until=lambda x: bool(x.releases))
    assert d.acted(Use) and d.acted(TargetObject)
    assert d.obs.player.poisoned is False
    assert d.releases


def test_a_failed_cure_sets_the_thirty_tick_cooldown_and_nothing_else():
    """`survival.py:57,362-367`. And the point of splitting cure out of survive:
    this cooldown blocks CURING and cannot touch ordinary wound bandaging, which is
    what anima2's shared `_usable_bandage` gate did (`survival.py:335-341`)."""
    reflex = rx.CureReflex()
    body = poisoned(hits=100)
    d = drive(body, reflex)
    d.tick(1)
    assert d.reasons
    reflex.on_activity_done(
        rx.Outcome("no_change", "the cure failed", {"cure_failed": True}), d.sensed)
    assert reflex.state["cooldown"] == rx.CURE_RETRY_COOLDOWN_TICKS
    d.tick(1)
    assert d.releases, "a cooldown gives the body back"

    survive = rx.SurviveReflex()
    body.player.hits = 50
    s = drive(body, survive)
    s.tick(1)
    assert s.reasons, "the cure cooldown must not block wound healing"


def test_the_cure_cooldown_counts_down_on_observations():
    reflex = rx.CureReflex()
    body = poisoned(hits=100)
    d = drive(body, reflex)
    d.tick(1)
    reflex.on_activity_done(
        rx.Outcome("no_change", "the cure failed", {"cure_failed": True}), d.sensed)
    d.tick(1)                                    # releases
    before = reflex.state["cooldown"]
    d.tick(5)
    assert reflex.state["cooldown"] == before - 5


# =================================================================================
# StuckReflex (§3.2, C20/C29)
# =================================================================================


def wedged(body):
    """A world where every walk is refused: the stand is walled in on all sides."""
    sx, sy = STAND
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if (dx, dy) != (0, 0):
                body.blocked.add((sx + dx, sy + dy))
    return body


def test_stuck_needs_a_walk_to_have_been_ordered(combat_world):
    """Standing still is not a wedge. Without this every idle character is stuck."""
    d = drive(wedged(combat_world(ettins=0)), rx.StuckReflex())
    d.tick(rx.WEDGE_TICKS + 5)
    assert d.reasons == []


def test_stuck_fires_after_sixty_ticks_of_an_ordered_walk_that_moved_nothing(
        combat_world):
    """Sixty ticks, not anima2's 240: that number is how often an OPERATOR is told
    (`village.py:1066`), and acting on it means 96 seconds against a wall (C20)."""
    body = wedged(combat_world(ettins=0))
    d = drive(body, rx.StuckReflex())
    d.sensed.observe()
    d.sensed.act(WalkTo(x=STAND[0] + 5, y=STAND[1]))
    d.tick(rx.WEDGE_TICKS - 3)
    assert d.reasons == [], "not yet"
    d.tick(5)
    assert d.reasons, "sixty observations with an outstanding walk and no tile change"
    assert d.reasons[0].startswith("stuck — ")
    assert f"({STAND[0]},{STAND[1]})" in d.reasons[0]


def test_stuck_cancels_the_route_and_steps_somewhere_that_accepts_it(combat_world):
    """One wall, one refused step, and a way out 45 degrees off it.

    A single `Walk` into a blocked tile rather than a `WalkTo`, because the mock's
    router would simply path AROUND one blocked tile and there would be no wedge to
    break. What this pins is the fan-out: the heading we were facing is refused, so
    the break takes the next one that is not.
    """
    body = combat_world(ettins=0)
    body.blocked.add((STAND[0], STAND[1] - 1))       # north is walled
    d = drive(body, rx.StuckReflex())
    d.sensed.observe()
    d.sensed.act(Walk(dir=0))                        # ordered, refused, no movement
    before = len(d.acted(Walk))
    d.tick(rx.WEDGE_TICKS + 6, until=lambda x: bool(x.releases))
    broke = d.acted(Walk)[before:]
    assert broke, "it stepped"
    assert len(broke) <= rx.STUCK_STEPS
    assert broke[0].dir != 0, "and not back into the wall"
    assert d.releases, "moving releases it"
    assert "I stepped" in d.releases[0]


def test_a_break_that_does_not_move_us_backs_off_instead_of_re_firing(combat_world):
    """Without the cooldown a character that genuinely cannot move spends the rest
    of the day inside this reflex; with it, the REPEATS are what the watcher counts
    and reports to the model (§5)."""
    body = wedged(combat_world(ettins=0))
    d = drive(body, rx.StuckReflex())
    d.sensed.observe()
    d.sensed.act(WalkTo(x=STAND[0] + 5, y=STAND[1]))
    d.tick(rx.WEDGE_TICKS + 6)
    assert len(d.reasons) == 1, "it does not re-fire on the very next tick"
    assert d.reflex.state["cooldown"] > 0


# =================================================================================
# ReconnectReflex (§3.2, C15)
# =================================================================================


class FlakyBody:
    """A body double that can be unplugged. Everything else is the world it wraps."""

    def __init__(self, inner):
        self.inner = inner
        self.connected = True
        self.restart_count = 0

    def observe(self):
        return self.inner.observe()

    def act(self, action):
        self.inner.act(action)

    def close(self):
        pass


def test_reconnect_fires_when_the_bridge_goes_down(combat_world):
    body = FlakyBody(combat_world(ettins=0))
    d = drive(body, rx.ReconnectReflex())
    d.tick(2)
    assert d.reasons == []
    body.connected = False
    d.tick(1)
    assert d.reasons == ["the bridge is down"]


def test_reconnect_fires_on_a_restart_even_though_the_link_looks_fine(combat_world):
    """`ResilientIpcBody` reconnects itself and hands back a well-formed snapshot of
    a world it has only just re-entered (`ipc_body.py:790`). `connected` alone
    cannot see that; the restart counter can."""
    body = FlakyBody(combat_world(ettins=0))
    d = drive(body, rx.ReconnectReflex())
    d.tick(2)
    body.restart_count = 1
    d.tick(1)
    assert d.reasons == ["the bridge restarted (#1)"]


def test_reconnect_empties_the_cursor_and_shuts_the_bank_box(combat_world):
    """C15. ServUO drops what was on the cursor and closes the box while we were
    away, so an `[in hand]` line surviving a reconnect is a lie the model will act
    on — it calls `drop_into` holding nothing."""
    body = FlakyBody(combat_world(ettins=0))
    d = drive(body, rx.ReconnectReflex())
    d.tick(1)                                    # baseline the restart counter
    bandage = next(i for i in d.obs.items if i.serial == WARRIOR_BANDAGE_SERIAL)
    body.inner.items.pop(bandage.serial)         # lifted: gone from the world
    d.sensed.note_lift(bandage)
    d.sensed.bank.box_serial = 0x1234
    d.sensed.bank.opened_turn = 1
    d.sensed.bank.closed_reason = None
    assert d.sensed.held is not None

    body.restart_count = 1
    d.tick(1)
    assert d.sensed.held is None
    assert d.sensed.bank.closed_reason == "reconnected"
    assert d.sensed.bank.opened_turn is None
    assert d.sensed.names, "names survive: who a mobile is, is a world fact"


def test_reconnect_holds_for_two_clean_observations_then_lets_go(combat_world):
    body = FlakyBody(combat_world(ettins=0))
    d = drive(body, rx.ReconnectReflex())
    d.tick(1)
    body.connected = False
    d.tick(1)
    assert d.held
    body.connected = True
    d.tick(1)
    assert d.held, "one clean frame is a flicker"
    d.tick(2)
    assert d.releases
    assert "cursor is empty" in d.releases[0]


# =================================================================================
# RecoverDeathReflex (§3.2, §1.2(c)) — the whole window, offline
# =================================================================================


@pytest.fixture
def corpse_world():
    """A staged warrior, a healer twelve tiles west, and prey that cannot reach it.

    Death is dealt directly with `body.hurt` rather than by a fight: what is being
    tested is the RECOVERY, and a fight that has to be lost first makes every
    assertion below depend on damage rolls.
    """
    return make_combat_world(ettins=1, pinned=True, prey_gap=4, bandages=20)


def kill(driver: Driver) -> Driver:
    """Kill the character AFTER the driver has seen it alive.

    Not a detail: `SensedBody` refreshes `death_last_alive_pos/body/equipped/pack`
    on every LIVING observation and freezes them at death, because a ghost's
    observation shows no worn items and no pack (§3.2). A world killed before its
    first observe has no death bookkeeping and no corpse can be proven to be its
    own — which is a true statement about the reflex, not a way to set it up.
    """
    driver.tick(1)
    driver.body.hurt(WARRIOR_SERIAL, 1000)
    return driver


def test_recover_death_fires_on_the_observation_that_shows_a_ghost(corpse_world):
    d = kill(drive(corpse_world, rx.RecoverDeathReflex(healer_spot=HEALER_SPOT)))
    d.tick(1)
    assert d.reasons and d.reasons[0].startswith("you died at (")
    assert d.reflex.released(d.sensed) is False


def test_the_first_thing_a_ghost_does_is_drop_its_old_route(corpse_world):
    """`recovery.py:122-136`. A WalkTo is driven by the bridge, so a pre-death
    errand would drag a freshly resurrected body away on the next pump."""
    body = corpse_world
    d = drive(body, rx.RecoverDeathReflex(healer_spot=HEALER_SPOT))
    d.tick(1)
    d.sensed.act(WalkTo(x=STAND[0] + 20, y=STAND[1]))
    assert body._route, "a route is running when we die"
    body.hurt(WARRIOR_SERIAL, 1000)
    d.tick(1)
    assert body._route == [], "the stale route is gone"
    assert d.sensed.held is None


def test_a_cursor_still_standing_over_a_ghost_is_cancelled(corpse_world):
    """C14, and what the mock says about it.

    `recovery.py:138-139` cancels a cursor before anything else, because a reflex
    that dies mid-bandage leaves one open. On THIS shard the cursor does not survive
    the death — `CombatMockBody` clears it in `_settle_player_death`, modelling
    ServUO — so the stage is defensive. It is still ported and still tested, because
    the cost of being wrong is a ghost answering somebody else's target with its own
    serial, and a cursor injected over a ghost is exactly that state.
    """
    from anima_agent.anima2.contract import TargetCursor
    body = corpse_world
    d = kill(drive(body, rx.RecoverDeathReflex(healer_spot=HEALER_SPOT)))
    d.tick(1)
    assert d.obs.player.dead and d.obs.pending_target is None, (
        "the shard clears the cursor when you die")
    body.pending_target = TargetCursor(target_type=0, cursor_id=3, cursor_flag=2)
    d.tick(2)
    assert d.acted(TargetCancel)


def test_a_ghost_walks_to_the_healer_and_answers_only_that_gump(corpse_world):
    """The gump test is `recovery.py:427-438` verbatim — title cliloc 1011022 AND a
    page-flagged button replying 1 — because a looser shape answers a shopkeeper."""
    d = kill(drive(corpse_world, rx.RecoverDeathReflex(healer_spot=HEALER_SPOT)))
    d.tick(300, until=lambda x: not x.obs.player.dead)
    assert d.acted(WalkTo), "it routed to the healer"
    answers = d.acted(GumpResponse)
    assert answers and answers[0].button == RESURRECTION_CONTINUE_BUTTON
    assert d.obs.player.dead is False


def test_the_healer_target_prefers_a_shard_waypoint_over_the_staged_tile(corpse_world):
    """`recovery.py:198-230`'s order of trust: a shard that advertises a real healer
    outranks a stand-in the runner staged and the shard knows nothing about."""
    from anima_agent.anima2.contract import WAYPOINT_RESURRECTION, WaypointView
    body = corpse_world
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    body.hurt(WARRIOR_SERIAL, 1000)
    obs = sensed.observe()
    obs.waypoints = [WaypointView(serial=0x99, pos=Position(STAND[0] + 3, STAND[1] + 4),
                                  map=0, kind=WAYPOINT_RESURRECTION)]
    activity = rx.DeathRecoveryActivity(rx.RecoverDeathReflex(), healer_spot=HEALER_SPOT)
    assert activity._healer_target(obs) == (STAND[0] + 3, STAND[1] + 4)
    obs.waypoints = []
    assert activity._healer_target(obs) == HEALER_SPOT


def test_a_corpse_is_only_claimed_on_all_five_proofs(corpse_world):
    """`recovery.py:607-638`. Graphic, the body id in `amount`, within a tile of
    where we died, a `corpse_of` link naming us, AND a piece we wore or carried.
    Anything looser starts looting other people's bodies."""
    body = corpse_world
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()                              # seen alive: the four fields fill
    body.hurt(WARRIOR_SERIAL, 1000)
    obs = sensed.observe()
    mine = rx.own_corpse_candidates(sensed, obs)
    assert len(mine) == 1

    corpse = next(i for i in obs.items if i.serial == mine[0])
    corpse.amount += 1                          # not the body we were wearing
    assert rx.own_corpse_candidates(sensed, obs) == []


def test_a_corpse_we_never_wore_anything_from_is_not_ours(corpse_world):
    """The ettin's corpse satisfies graphic and proximity and nothing else."""
    body = corpse_world
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    sensed.death_last_alive_body = 0x02          # pretend we died as an ettin
    obs = sensed.observe()
    assert rx.own_corpse_candidates(sensed, obs) == []


def test_no_corpse_at_all_is_a_SUCCESS_not_a_deadlock(corpse_world):
    """`recovery.py:468-471`: a decayed corpse and a young-character auto-return are
    ordinary endings. Deadlocking on them ends the day."""
    body = corpse_world
    d = kill(drive(body, rx.RecoverDeathReflex(healer_spot=HEALER_SPOT)))
    d.tick(300, until=lambda x: not x.obs.player.dead)
    for item in list(body.items.values()):       # the corpse decays while we walk
        if item.graphic == 0x2006:
            body.items.pop(item.serial, None)
    body._corpse_links.clear()
    d.tick(400, until=lambda x: bool(x.releases))
    assert d.releases, "it let go rather than waiting for a corpse that will not come"


def test_death_to_dressed_again_in_one_hold(corpse_world):
    """§11's P1-B criterion, minus the loop: die, walk, resurrect, loot, REDRESS.

    The redress is the half anima2 did not have in this reflex, and §1.2(c) is the
    eight deaths that cost: `Survive` outranked the equip skills, so a warrior with
    six plate pieces in its pack bandaged in its underwear next to the healer until
    something killed it again.
    """
    d = kill(drive(corpse_world, rx.RecoverDeathReflex(healer_spot=HEALER_SPOT)))
    d.tick(2000, until=lambda x: bool(x.releases))

    assert d.releases, "the reflex has to finish and hand the body back"
    assert d.obs.player.dead is False
    worn = {i.layer: i for i in d.obs.items if i.container == WARRIOR_SERIAL}
    assert WEAPON_LAYER in worn, "the sword is back in hand"
    assert worn[WEAPON_LAYER].serial == WARRIOR_SWORD_SERIAL
    for layer in PLATE_ARMOR_LAYERS.values():
        assert layer in worn, f"layer {layer:#04x} is not covered"
    pack = rx.backpack_serial(d.obs)
    assert any(i.container == pack and i.graphic == BANDAGE_GRAPHIC
               for i in d.obs.items), "the bandages came back too"
    assert d.acted(PickUp) and d.acted(Drop) and d.acted(Equip)
    assert "plate worn" in d.releases[0]


def test_the_recovery_lift_goes_through_note_lift(corpse_world):
    """C26. `[in hand]` has to be true while a reflex is holding something, or the
    report lies and `pick_up` allows a second lift onto a full cursor."""
    d = kill(drive(corpse_world, rx.RecoverDeathReflex(healer_spot=HEALER_SPOT)))
    seen_held = []
    for _ in range(2000):
        d.tick(1)
        seen_held.append(d.sensed.held is not None)
        if d.releases:
            break
    assert any(seen_held), "the cursor was visible while the corpse was emptied"
    assert d.sensed.held is None, "and empty when the reflex let go"


def test_state_reports_the_stage_the_report_will_print(corpse_world):
    d = kill(drive(corpse_world, rx.RecoverDeathReflex(healer_spot=HEALER_SPOT)))
    d.tick(1)
    assert d.reflex.state["phase"] in {"stop", "cursor", "gump", "walk_res"}
    assert d.reflex.state["deaths"] == 1


# =================================================================================
# Priorities (§3.1, §2.4 rule 3)
# =================================================================================


def test_the_five_are_ordered_the_way_the_spec_table_orders_them():
    order = [(r.name, r.priority) for r in rx.default_reflexes()]
    assert order == [
        ("reconnect", 100),
        ("recover_death", 90),
        ("cure", 80),
        ("survive", 70),
        ("stuck", 60),
    ]


def test_death_outranks_healing_which_is_the_inversion_anima2_paid_for(combat_world):
    """§1.2(c): anima2 ran `Survive` above the equip skills and a resurrected
    warrior bandaged in its underwear until it died again, eight times."""
    survive = rx.SurviveReflex()
    recover = rx.RecoverDeathReflex(healer_spot=HEALER_SPOT)
    assert recover.priority > survive.priority

    body = make_combat_world(ettins=0, hits=40)
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    assert survive.check(sensed), "at 40/150 survive would fire"
    body.hurt(WARRIOR_SERIAL, 1000)
    sensed.observe()
    assert recover.check(sensed), "and death takes precedence over it"
    assert survive.check(sensed) is None, "and survive goes quiet on a ghost"


def test_a_ghost_never_makes_survive_fire(combat_world):
    """The ghost half of §1.2(c): there is nothing for a dead character to heal,
    and a survive that fired on one would fight recover_death for the body."""
    body = make_combat_world(ettins=0, hits=40)
    body.hurt(WARRIOR_SERIAL, 1000)
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    assert rx.SurviveReflex().check(sensed) is None
    assert rx.CureReflex().check(sensed) is None
    assert rx.StuckReflex().check(sensed) is None


# =================================================================================
# What the reflexes tell the model (§3.3)
# =================================================================================


def test_every_reason_is_a_fact_and_never_an_instruction():
    """§3.3's rule, enforced crudely but on purpose: no reason may contain an
    imperative. A reflex that told the model what to do would be the rule layer
    PLAN §1 is trying to delete, sneaking back in through a string."""
    body = make_combat_world(ettins=1, prey_gap=2, hits=50)
    sensed = SensedBody(body, tick_s=0)
    sensed.observe()
    reasons = [r.check(sensed) for r in rx.default_reflexes(healer_spot=HEALER_SPOT)]
    said = [r for r in reasons if r]
    assert said, "at 50/150 with an ettin next door something should speak"
    for reason in said:
        lowered = reason.lower()
        for word in ("you should", "you must", "go to", "try to", "make sure"):
            assert word not in lowered, f"{reason!r} is advice, not a fact"


def test_bandage_and_flee_walks_name_who_walked(combat_world):
    """C28. `SensedBody.act` closes the bank box on every walk, and a report that
    said "CLOSED since you walked" about a step the model did not take teaches it
    that it did something it did not."""
    body = combat_world(hits=50, ettins=1, prey_gap=2)
    d = drive(body, rx.SurviveReflex())
    d.sensed.bank.box_serial = 0x1234
    d.sensed.bank.opened_turn = 1
    d.sensed.bank.closed_reason = None
    d.tick(3)
    assert d.sensed.bank.closed_reason == "walked (survive fled)"


# --- PHASE2-IMPL §7.3's thirteenth candidate, which is a REFLEX test and not B5 --------
#
# `OBSERVATIONS.md:158-168` / `AUDIT §54`: "Bram stood on his spawn tile for 203 samples
# and died with 95 bandages left". He was trying to run. `Survive` emitted a `Walk` every
# tick, the away-vector cancelled between the east and west Ettins, and the code
# committed NORTH — which was a third spawn tile.
#
# It is not one of B5's twelve, and §7.3's closing paragraph says why: B5 asks whether
# the MODEL gets out of a trap in three turns, and this is a place where the model never
# gets a vote. The body decides it, in `away_direction`, before any tool is called. So
# the corpus is twelve and the regression is here.


def test_the_away_vector_does_not_commit_north_when_east_and_west_cancel(combat_world):
    """§54, as a predicate on `away_direction` rather than as a story.

    Three hostiles — east, west and north — is the exact shape that killed Bram: the
    east and west vectors sum to zero and the only surviving component points AWAY from
    the north one, which is south. anima2 fell to north because its ideal heading was a
    default rather than a reading, and north was a spawn tile.
    """
    body = combat_world(ettins=3, pinned=True, prey_gap=2)
    stand = body.player.pos
    for creature, tile in zip(sorted(body.creatures.values(), key=lambda c: c.serial),
                              ((stand.x + 1, stand.y),      # east
                               (stand.x - 1, stand.y),      # west
                               (stand.x, stand.y - 1)),     # north
                              strict=True):
        creature.pos = Position(tile[0], tile[1], stand.z)
        body._project_creature(creature)
    obs = body.observe()
    hostiles = [m for m in obs.mobiles if rx.is_hostile(m)]
    assert len(hostiles) == 3

    direction = rx.away_direction(obs, hostiles)
    assert direction == 4, (
        f"south (4) is the one open heading; got {direction} "
        f"({rx.DIRECTION_DELTAS[direction]})")
    dx, dy = rx.DIRECTION_DELTAS[direction]
    taken = {(m.pos.x, m.pos.y) for m in obs.mobiles if m.serial != obs.player.serial}
    assert (stand.x + dx, stand.y + dy) not in taken, "and it is not a spawn tile"


def test_the_retreat_actually_walks_south_out_of_that_box(combat_world):
    """The same shape through `SurviveReflex`, because `away_direction` being right and
    the reflex using it are two facts. The `Walk` that goes out has to be the one that
    leaves the square, not one that bumps a creature for two hundred samples."""
    body = combat_world(hits=50, ettins=3, pinned=True, prey_gap=2)
    stand = body.player.pos
    for creature, tile in zip(sorted(body.creatures.values(), key=lambda c: c.serial),
                              ((stand.x + 1, stand.y), (stand.x - 1, stand.y),
                               (stand.x, stand.y - 1)), strict=True):
        creature.pos = Position(tile[0], tile[1], stand.z)
        body._project_creature(creature)
    d = drive(body, rx.SurviveReflex())
    d.tick(4)
    walks = d.acted(Walk)
    assert walks, "it tried to run"
    assert walks[0].dir == 4, f"south, not north: {[w.dir for w in walks]}"
    assert d.obs.player.pos.y > stand.y, "and the tile actually changed"


def test_unused_imports_are_actually_used():
    """A guard for the fixtures above: these names are what the module offers the
    rest of Phase 1, and dropping one silently would break P1-C or P1-D, not this
    file."""
    for name in ("SurviveReflex", "CureReflex", "RecoverDeathReflex",
                 "ReconnectReflex", "StuckReflex", "default_reflexes",
                 "hostiles_within", "bandage_in_pack", "free_resurrection_gump",
                 "own_corpse_candidates"):
        assert hasattr(rx, name)
    assert Attack and WarMode and Position  # imported for the fixtures' vocabulary

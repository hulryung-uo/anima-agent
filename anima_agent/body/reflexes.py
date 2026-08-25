"""The five L0 reflexes — what the code does before the model can answer (§3).

The division this module exists to draw is PHASE1-IMPL §1.2's:

> **L0 reflexes are code.** Death, poison, an HP collapse, a reconnect, a wedge.
> A model round trip is 1.5–3 seconds measured (PoC: a `look` against the shard is
> 511–819ms before the model has even started), an Ettin hits for 7–17
> (`Ettin.cs:22`) and swings on a two-second clock. A decision whose OUTCOME turns
> on reaction speed is one the LLM is physically too late for.
>
> **Combat DECISIONS are the model's.** Fight or run, what to hit, when to bank,
> what to buy. None of that is here, and none of it may be added here.

Everything below is a port. The thresholds, the sequences and the give-up budgets
come from anima2's `skills/survival.py`, `skills/recovery.py` and
`skills/warrior.py` with their `file:line` on each one, because those numbers were
bought with live deaths and re-deriving them would be re-buying them. What is NOT
ported is the layer they lived in: `Skill`/`SkillContext`/`ctx.memory`, the
"rule/gate pair" habitat PLAN §1 diagnosed. A reflex here owns its own state, and
the one place a threshold lives is the reflex that acts on it — §1.2(b) traces a
whole class of anima2 deaths to a threshold with two homes.

Two inversions of anima2's order are deliberate and both are §1.2's:

- **`RecoverDeathReflex` (90) outranks `SurviveReflex` (70)** and owns the whole
  window from dying to being dressed again. anima2 had `Survive` on top, so a
  warrior that recovered its plate from its corpse stood next to the healer
  bandaging in its underwear and died eight times over (`AUDIT:7682-7716`). A ghost
  has no decision to make, and putting armour back on is state restoration, not a
  choice — the model already chose that armour.
- **`CureReflex` (80) is separate from `SurviveReflex` (70).** anima2 kept both
  inside one skill and gated them through one `_usable_bandage`, so a cure cooldown
  also blocked ordinary wound healing (`survival.py:335-341`). Two reflexes cannot
  do that to each other.

What a reflex tells the model is always a FACT and never an instruction (§3.3):
the interrupted tool comes back with "survive took the body — hp 39/150, 3 hostiles
within 6", the release publishes what changed, and `state` feeds the report's
`[reflexes]` line. Without those three the model sees its HP jump from 39 to 118
and its position move three tiles with no idea it did not do it — hallucinated
progress, PLAN §3.1-3's Mt. Moon.
"""

from __future__ import annotations

import math
from typing import Any

from ..anima2.constants import (
    BACKPACK_LAYER,
    BANDAGE_GRAPHIC,
    BANDAGE_REFUSED_CLILOCS,
    BANDAGE_RESOLVED_CLILOCS,
    BANKBOX_LAYER,
    CORPSE_GRAPHIC,
    CORPSE_REACH,
    CURE_FAILED_CLILOCS,
    HOSTILE_NOTORIETY,
    PLATE_ARMOR_LAYERS,
    RESURRECTION_CONTINUE_BUTTON,
    RESURRECTION_TITLE_CLILOC,
    SKILL_ANATOMY,
    SKILL_HEALING,
    SWORD_GRAPHICS,
    SWORD_RANK,
    WEAPON_LAYER,
)
from ..anima2.contract import (
    WAYPOINT_RESURRECTION,
    Drop,
    Equip,
    GumpResponse,
    PickUp,
    Position,
    TargetCancel,
    TargetObject,
    Use,
    Walk,
    WalkTo,
)
from ..anima2.geometry import DIRECTION_DELTAS, chebyshev, direction_toward
from .activities import (
    DIR_NAMES,
    BaseActivity,
    hex_serial,
    terrain_blocked,
)
from .protocols import Outcome
from .sensed import entry_text

# =================================================================================
# Priorities (§3.1)
# =================================================================================
#
# Higher takes the body from lower; equal never preempts, so a pair at one level
# cannot flap. The only place this order differs from anima2's planner is
# RECOVER_DEATH above SURVIVE, which is §1.2(c).

PRIORITY_RECONNECT = 100
PRIORITY_RECOVER_DEATH = 90
PRIORITY_CURE = 80
PRIORITY_SURVIVE = 70
PRIORITY_STUCK = 60

# =================================================================================
# Thresholds — `skills/survival.py:43-57` and `skills/warrior.py:90-91`
# =================================================================================

#: Fire below this fraction of max HP (`survival.py:47`).
HEAL_BELOW = 0.40
#: ...and keep healing up to this one. The WARRIOR value: anima2's default 0.40
#: disables the hysteresis, and a fighter that re-engaged at 41% was burst down
#: again immediately (`warrior.py:90-91`, and the death loop that produced it).
HEAL_UNTIL = 0.75
#: How far a hostile counts as near (`survival.py:49`).
HOSTILE_SCAN_RANGE = 6
#: How many near hostiles make retreat worth a bandage's time. The WARRIOR value is
#: 1, not anima2's default 3: §1.3 measured a 9.1-second non-AOS bandage against
#: 7–17 damage on a two-second swing, so healing inside melee is a NET LOSS — not
#: "void", which is what anima2 concluded from an AOS formula this shard never runs.
FLEE_HOSTILE_COUNT = 1
#: Steps one retreat may spend (`survival.py:51`).
MAX_FLEE_STEPS = 5
#: How long the target cursor has to appear after `Use(bandage)` (`survival.py:52`).
CURSOR_TIMEOUT_TICKS = 8
#: How long the application has to resolve (`survival.py:53`).
APPLY_TIMEOUT_TICKS = 50
#: Observations the HP rise gets to show up in after the resolved line
#: (`survival.py:54`).
HP_CONFIRMATION_TICKS = 3
#: How long a failed cure waits before trying again (`survival.py:57`).
CURE_RETRY_COOLDOWN_TICKS = 30
#: Healing and Anatomy both have to reach this before bandages cure poison
#: (`survival.py:22,260-266`).
MIN_CURE_SKILL = 60.0

# =================================================================================
# Death recovery — `skills/recovery.py:52-61`, `skills/warrior.py:318-320`
# =================================================================================

CORPSE_FIND_TICKS = 15
ROUTE_STALL_TICKS = 20
CORPSE_OPEN_SETTLE_TICKS = 3
ITEM_VERIFY_TICKS = 4
MAX_RECOVERED_ITEMS = 64
RES_REENTRY_ATTEMPTS = 3
RES_INSIDE_WAIT_TICKS = 3
RES_ROUTE_STALL_TICKS = 8
RES_ROUTE_ATTEMPTS = 32
CORPSE_ROUTE_ATTEMPTS = 32
#: How far out of a healer's range the re-entry dance steps (`recovery.py:159-190`).
RES_EXIT_OFFSET = 6
#: Range at which the healer's gump is expected (`recovery.py:167`).
RES_INSIDE_RANGE = 2
#: How many times one piece of a suit is fought over before it is abandoned, so an
#: undroppable layer can never starve the day (`warrior.py:318-320`).
MAX_EQUIP_TRIES = 3
#: Observations a lift is given to show up before the piece is skipped.
LIFT_SETTLE_TICKS = 2

# =================================================================================
# Wedge — `docs/MONITORING.md`'s WEDGED WALK, as a reflex (§3.2, C20)
# =================================================================================

#: Observations with a walk outstanding and no tile change before this intervenes.
#: anima2's `_WEDGE_TICKS = 240` (`village.py:1066`) is how often an OPERATOR is
#: told, not when to act: 240 ticks is 96 seconds spent standing against a wall. A
#: quarter of it — 60 ticks, 24 seconds — is the reflex's window, and the watcher
#: keeps the original 240 for the alarm that counts REPEATS (§5).
WEDGE_TICKS = 60
#: Steps one break attempt spends (§3.2).
STUCK_STEPS = 2
#: How long after a break before the wedge may be called again. Without it a
#: warrior that cannot move at all re-fires every tick and the day is a reflex
#: loop; with it the repeats are what `WedgeWatcher` counts.
STUCK_COOLDOWN_TICKS = WEDGE_TICKS

#: Clean observations after a reconnect before the body is handed back (§3.1).
RECONNECT_CLEAN_OBSERVES = 2

#: A ceiling on any single reflex activity, so a stage machine that stops making
#: progress hands the body back instead of owning it for the rest of the day. Long
#: on purpose: a full corpse recovery is a walk across town and back.
REFLEX_DEADLINE_TICKS = 4000

#: anima2 matched the bandage result on TEXT as well as cliloc, for a shard whose
#: table resolves differently (`survival.py:31-33`). Kept, as a fallback only.
_RESOLVED_TEXT = ("finish applying", "barely help", "little damage")
_REFUSED_TEXT = ("not damaged",)
_CURE_FAILED_TEXT = ("failed to cure",)


# =================================================================================
# Reading an observation — shared by more than one reflex, so written once
# =================================================================================

def is_hostile(mobile: Any) -> bool:
    """`skills/combat.py:11`: notoriety 3 grey, 4 criminal, 5 enemy, 6 murderer."""
    return mobile.notoriety in HOSTILE_NOTORIETY


def hostiles_within(obs: Any, scan_range: int = HOSTILE_SCAN_RANGE) -> list:
    if obs is None:
        return []
    return [m for m in obs.mobiles
            if m.distance <= scan_range and is_hostile(m)]


def backpack_serial(obs: Any) -> int | None:
    if obs is None:
        return None
    return next((i.serial for i in obs.items
                 if i.layer == BACKPACK_LAYER and i.container == obs.player.serial), None)


def bandage_in_pack(obs: Any) -> Any | None:
    """The bandage stack in our own pack (`survival.py:_bandage`), or `None`."""
    pack = backpack_serial(obs)
    if pack is None:
        return None
    return next((i for i in obs.items
                 if i.graphic == BANDAGE_GRAPHIC and i.container == pack), None)


def bandage_count(obs: Any) -> int:
    bandage = bandage_in_pack(obs)
    return 0 if bandage is None else bandage.amount


def skill_value(obs: Any, skill_id: int) -> float:
    if obs is None:
        return 0.0
    return next((s.value for s in obs.skills if s.id == skill_id), 0.0)


def can_cure_with_bandages(obs: Any) -> bool:
    """`survival.py:260-266`. Below 60/60 a bandage does not attempt a cure at all."""
    return (skill_value(obs, SKILL_HEALING) >= MIN_CURE_SKILL
            and skill_value(obs, SKILL_ANATOMY) >= MIN_CURE_SKILL)


def free_resurrection_gump(obs: Any) -> Any | None:
    """The healer's dialog and nothing else — `recovery.py:427-438` verbatim.

    Title cliloc 1011022 AND a page-flagged button replying 1. Both, because a
    looser shape would answer a shopkeeper's dialog with a button press.
    """
    for gump in getattr(obs, "gumps", ()) or ():
        clilocs: set[int] = set()
        replies: set[int] = set()
        for element in gump.elements:
            if element.get("type") == "button" and element.get("pageflag") == 1:
                replies.add(int(element.get("reply_id", -1)))
            text = element.get("text")
            if isinstance(text, dict):
                cliloc = text.get("cliloc")
                if isinstance(cliloc, dict) and isinstance(cliloc.get("id"), int):
                    clilocs.add(cliloc["id"])
        if RESURRECTION_TITLE_CLILOC in clilocs and RESURRECTION_CONTINUE_BUTTON in replies:
            return gump
    return None


def journal_says(entries: Any, clilocs: frozenset[int], texts: tuple[str, ...]) -> bool:
    """Did any of these lines carry one of those clilocs (or, failing that, words)?"""
    for _, entry in entries:
        if getattr(entry, "cliloc", 0) in clilocs:
            return True
        lowered = entry_text(entry).lower()
        if any(part in lowered for part in texts):
            return True
    return False


def away_direction(obs: Any, hostiles: list) -> int:
    """`survival.py:280-319`, ported whole — including WHY it fans out.

    The ideal heading is away from the hostiles' centroid and the ideal TILE is
    routinely occupied: the warrior village pins its prey on the neighbouring
    squares, so the obvious escape tiles are exactly the ones with a creature on
    them. anima2 committed to one direction, and when hostiles cancelled out on
    opposite sides it always committed NORTH — one of those spawn tiles. Measured
    2026-08-24: a warrior walked into the same blocked tile for its whole flee
    budget, never left its spawn square across 203 samples, and died bandaging in
    melee. So the compass is RANKED and occupied headings are skipped: a step 45
    degrees off is worth far more than a step into a wall of flesh.

    Only MOBILES are consulted, exactly as upstream: terrain is not modelled here
    because the walk's own give-up already bounds a step into scenery.
    """
    here = obs.player.pos
    cx = sum(m.pos.x for m in hostiles) / len(hostiles)
    cy = sum(m.pos.y for m in hostiles) / len(hostiles)
    dx, dy = here.x - cx, here.y - cy
    if math.hypot(dx, dy) < 1e-6:
        dx, dy = 0.0, -1.0     # surrounded at the centroid: north is a CANDIDATE
    step_x = 1 if dx > 0 else -1 if dx < 0 else 0
    step_y = 1 if dy > 0 else -1 if dy < 0 else 0
    ideal = direction_toward(here, Position(here.x + step_x, here.y + step_y, here.z))
    taken = {(m.pos.x, m.pos.y) for m in obs.mobiles if m.serial != obs.player.serial}
    for offset in (0, 1, -1, 2, -2, 3, -3, 4):
        d = (ideal + offset) % len(DIRECTION_DELTAS)
        ddx, ddy = DIRECTION_DELTAS[d]
        if (here.x + ddx, here.y + ddy) not in taken:
            return d
    return ideal              # boxed in on all eight sides


def open_direction(obs: Any) -> int:
    """The same fan-out, avoiding BLOCKED tiles instead of hostiles (§3.2).

    A wedge is not a threat to walk away from, it is a tile that will not accept a
    step, so the thing to skip is scenery and bodies rather than enemies — and the
    map window is exactly what says which. Starts from the way we are facing,
    because that is the heading whatever wedged us was trying to take.
    """
    here = obs.player.pos
    ideal = int(getattr(obs.player, "direction", 0)) & 0x07
    taken = {(m.pos.x, m.pos.y) for m in obs.mobiles if m.serial != obs.player.serial}
    terrain = getattr(obs, "terrain", None)
    for offset in (0, 1, -1, 2, -2, 3, -3, 4):
        d = (ideal + offset) % len(DIRECTION_DELTAS)
        ddx, ddy = DIRECTION_DELTAS[d]
        tile = (here.x + ddx, here.y + ddy)
        if tile in taken or terrain_blocked(terrain, *tile) is True:
            continue
        return d
    return ideal


# =================================================================================
# The activities a reflex runs
# =================================================================================

class NoopActivity(BaseActivity):
    """Nothing to do this tick. Used where a reflex is holding the body only long
    enough for `released` to see the world it is waiting for."""

    name = "reflex_idle"

    def __init__(self, text: str = "nothing to do") -> None:
        super().__init__(deadline_ticks=REFLEX_DEADLINE_TICKS)
        self.text = text

    def start(self, sensed: Any) -> None:
        return None

    def _step(self, sensed: Any) -> Outcome | None:
        return Outcome("no_change", self.text)


class FleeActivity(BaseActivity):
    """Walk away from what is hitting us, one tile per observation (§3.2 step 1).

    Before the bandage, not after: §1.3's arithmetic is that a 9.1-second non-AOS
    bandage heals 43–80 and loses a flat 4 per hit taken (`Bandage.cs:529-536`'s
    else-branch, because this shard is T2A), while the same nine seconds in melee
    takes 28–85. Leaving melee is what makes the bandage worth applying at all.
    """

    name = "flee"

    def __init__(self, reflex: Any, budget: int,
                 scan_range: int = HOSTILE_SCAN_RANGE) -> None:
        super().__init__(deadline_ticks=max(1, budget) + 2)
        self.reflex = reflex
        self.budget = max(0, budget)
        self.scan_range = scan_range
        self.taken = 0

    def start(self, sensed: Any) -> None:
        return None

    def _step(self, sensed: Any) -> Outcome | None:
        obs = sensed.obs
        if obs is None or obs.player.dead:
            return Outcome("interrupted", f"stopped fleeing after {self.taken} steps")
        hostiles = hostiles_within(obs, self.scan_range)
        if not hostiles or self.taken >= self.budget:
            return Outcome("done", f"stepped {self.taken} tiles away",
                           {"steps": self.taken})
        direction = away_direction(obs, hostiles)
        # `by=` names the walker so the report cannot tell the model it closed its
        # own bank box by walking, when the model did not walk (C28).
        sensed.act(Walk(dir=direction, run=True), by=f"{self.reflex.name} fled")
        self.taken += 1
        self.reflex.note_flee(1)
        return None

    def on_timeout(self, sensed: Any) -> Outcome:
        return Outcome("done", f"stepped {self.taken} tiles away", {"steps": self.taken})


class BandageSequence(BaseActivity):
    """`Use(bandage)` → cursor → `TargetObject(self)` → resolved line → HP rose.

    `skills/survival.py:158-231`, ported with its two hard-won details:

    - the cursor is only answered when it is `target_type == 0 and cursor_flag == 2`
      (an object cursor asking for a beneficial target). Any other cursor belongs to
      something else and answering it with our own serial would steal it;
    - a resolved line proves only that the attempt FINISHED. 500968 is a bad roll
      and 500969 is also sent ahead of the poison-cure roll, so HP going UP is the
      success signal — and it is compared against the observation BEFORE the line
      arrived, because on this shard the heal and the line land together.
    """

    name = "bandage"

    def __init__(self, reflex: Any, *, curing: bool = False) -> None:
        super().__init__(deadline_ticks=APPLY_TIMEOUT_TICKS + CURSOR_TIMEOUT_TICKS
                         + HP_CONFIRMATION_TICKS + 4)
        self.reflex = reflex
        self.curing = curing
        self.phase = "cursor"
        self.serial: int | None = None
        self._wait = 0
        self._seen = 0
        self._last_hp = 0
        self._last_poison = False
        self._confirm_hp = 0
        self._confirm_poison = False
        self._hp_before = 0

    def start(self, sensed: Any) -> None:
        obs = sensed.obs
        self._seen = sensed.seq
        bandage = bandage_in_pack(obs)
        if bandage is None:
            self.refuse("out of bandages")
            return
        self.serial = bandage.serial
        self._hp_before = obs.player.hits
        self._last_hp = obs.player.hits
        self._last_poison = obs.player.poisoned
        sensed.act(Use(bandage.serial), by=f"{self.reflex.name} bandaging")

    def _step(self, sensed: Any) -> Outcome | None:
        obs = sensed.obs
        if obs is None:
            return None
        if obs.player.dead:
            return Outcome("interrupted", "died before the bandage landed")

        lines = sensed.journal_since(self._seen)
        self._seen = sensed.seq
        if journal_says(lines, BANDAGE_REFUSED_CLILOCS, _REFUSED_TEXT):
            return Outcome("refused", "the server says you are not damaged")
        if journal_says(lines, CURE_FAILED_CLILOCS, _CURE_FAILED_TEXT):
            return Outcome("no_change", "the cure failed", {"cure_failed": True})

        if self.phase == "cursor":
            return self._cursor_step(sensed, obs)
        if self.phase == "applying":
            return self._applying_step(obs, lines)
        return self._confirming_step(obs)

    def finish(self, sensed: Any) -> None:
        """Never leave a cursor we opened standing (C14/C19's shape for this one).

        A bandage cursor left open makes the model's next `pick_up` or `target`
        answer somebody else's question, and the reflex is the only thing that knows
        it opened this one.
        """
        obs = sensed.obs
        if self.phase == "cursor" and obs is not None and obs.pending_target is not None:
            sensed.act(TargetCancel(), by=f"{self.reflex.name} bandaging")

    def _cursor_step(self, sensed: Any, obs: Any) -> Outcome | None:
        cursor = obs.pending_target
        if cursor is not None and cursor.target_type == 0 and cursor.cursor_flag == 2:
            sensed.act(TargetObject(serial=obs.player.serial),
                       by=f"{self.reflex.name} bandaging")
            self.phase = "applying"
            self._wait = 0
            self._last_hp = obs.player.hits
            self._last_poison = obs.player.poisoned
            return None
        if cursor is not None:
            # Somebody else's cursor arrived after our `Use` was sent. Leave it for
            # its owner rather than answering it with our own serial.
            return Outcome("blocked", "another target cursor is open")
        self._wait += 1
        if self._wait > CURSOR_TIMEOUT_TICKS:
            return Outcome("timeout", "the bandage never opened a target cursor")
        return None

    def _applying_step(self, obs: Any, lines: Any) -> Outcome | None:
        before_hp, before_poison = self._last_hp, self._last_poison
        self._last_hp, self._last_poison = obs.player.hits, obs.player.poisoned
        if journal_says(lines, BANDAGE_RESOLVED_CLILOCS, _RESOLVED_TEXT):
            if self._recovered(obs, before_hp, before_poison):
                return self._done(obs)
            # The line arrived ahead of the world snapshot. Give the observation a
            # few pumps, measured from the observation carrying the LINE — an older
            # regeneration tick is not evidence for this attempt.
            self.phase = "confirming"
            self._wait = 0
            self._confirm_hp = obs.player.hits
            self._confirm_poison = obs.player.poisoned
            return None
        self._wait += 1
        if self._wait > APPLY_TIMEOUT_TICKS:
            return Outcome("timeout", "the bandage never resolved")
        return None

    def _confirming_step(self, obs: Any) -> Outcome | None:
        if self._recovered(obs, self._confirm_hp, self._confirm_poison):
            return self._done(obs)
        self._wait += 1
        if self._wait > HP_CONFIRMATION_TICKS:
            return Outcome("no_change", "the bandage resolved and nothing changed")
        return None

    @staticmethod
    def _recovered(obs: Any, hp: int, poisoned: bool) -> bool:
        return obs.player.hits > hp or (poisoned and not obs.player.poisoned)

    def _done(self, obs: Any) -> Outcome:
        gained = obs.player.hits - self._hp_before
        return Outcome("done", f"bandaged for {gained:+d} — hp {obs.player.hits}/"
                               f"{obs.player.hits_max}",
                       {"healed": gained, "bandages": 1})


class BreakWedgeActivity(BaseActivity):
    """Cancel the route and take a couple of steps somewhere that will accept them.

    Deliberately overlapping `WalkToActivity`'s own stall handling (six ticks,
    re-issue, greedy fallback): a `walk_to` that has not moved a tile in
    twenty-four seconds is not going to succeed, and when this fires the tool comes
    back as `interrupted: stuck ...` rather than `blocked`. Whether to aim at the
    same destination again is then the model's call, informed rather than governed
    (C29).
    """

    name = "break_wedge"

    def __init__(self, reflex: Any, steps: int = STUCK_STEPS) -> None:
        super().__init__(deadline_ticks=steps + 3)
        self.reflex = reflex
        self.steps = steps
        self.taken = 0
        self._cancelled = False

    def start(self, sensed: Any) -> None:
        sensed.cancel_route()
        self._cancelled = True

    def _step(self, sensed: Any) -> Outcome | None:
        obs = sensed.obs
        if obs is None or self.taken >= self.steps:
            return Outcome("done", f"stepped {self.taken} tiles", {"steps": self.taken})
        direction = open_direction(obs)
        sensed.act(Walk(dir=direction, run=False), by=f"{self.reflex.name} broke a wedge")
        self.reflex.note_step(direction)
        self.taken += 1
        return None

    def on_timeout(self, sensed: Any) -> Outcome:
        return Outcome("done", f"stepped {self.taken} tiles", {"steps": self.taken})


class ReconnectSettle(BaseActivity):
    """Throw away everything the reconnect invalidated, then watch two clean frames.

    It sends NO action. `ResilientIpcBody` reconnects itself (`ipc_body.py:790`);
    what no layer below can do is forget the SENSED state that the new session
    contradicts — an empty cursor, a shut bank box, a damage sequence that starts
    over (§3.2). Without it the model calls `drop_into` holding nothing.
    """

    name = "reconnect_settle"

    def __init__(self, reflex: Any) -> None:
        super().__init__(deadline_ticks=REFLEX_DEADLINE_TICKS)
        self.reflex = reflex

    def start(self, sensed: Any) -> None:
        sensed.invalidate_after_reconnect()
        self.reflex.note_invalidated(sensed)

    def _step(self, sensed: Any) -> Outcome | None:
        if sensed.connected:
            self.reflex.note_clean()
        else:
            self.reflex.note_dirty()
        return None


class DeathRecoveryActivity(BaseActivity):
    """Ghost → healer → resurrection → corpse → loot → **dressed again** (§3.2).

    `skills/recovery.py` end to end, plus the redress step that anima2 kept in a
    separate skill *below* `Survive` — which is exactly the ordering §1.2(c) is
    about. Here it is the last stage of the same reflex, so the body is not handed
    back until the plate is back on.

    Every stage carries its own give-up budget from `recovery.py:52-61`, and the
    no-corpse ending is a SUCCESS: a young-character auto-return or a decayed corpse
    are ordinary outcomes, and deadlocking on them ends the day (`recovery.py:468`).
    """

    name = "recover_death"

    def __init__(self, reflex: Any, healer_spot: tuple[int, int] | None = None) -> None:
        super().__init__(deadline_ticks=REFLEX_DEADLINE_TICKS)
        self.reflex = reflex
        self.healer_spot = healer_spot
        self.stage = "stop"
        self.recovered: list[int] = []
        self.notes: list[str] = []

        self._route_stopped = False
        self._cancelled_cursor = False
        self._answered: tuple[int, int] | None = None
        self._post_res_stopped = False
        # the healer leg
        self._reentry = 0
        self._inside = 0
        self._phase: str | None = None
        self._exit: tuple[int, int] | None = None
        # every walking leg
        self._leg: tuple[int, int] | None = None
        self._last_pos: tuple[int, int] | None = None
        self._stall = 0
        self._attempts = 0
        # the corpse
        self._corpse: int | None = None
        self._corpse_phase = "find"
        self._wait = 0
        self._held: int | None = None
        self._held_view: Any = None
        self._pack_before = 0
        # the redress
        self._equip_serial: int | None = None
        self._equip_layer: int | None = None
        self._equip_step = 0
        self._tries: dict[int, int] = {}

    def start(self, sensed: Any) -> None:
        return None

    def _step(self, sensed: Any) -> Outcome | None:
        obs = sensed.obs
        if obs is None:
            return None
        if obs.player.dead:
            return self._dead_step(sensed, obs)
        if not self._post_res_stopped:
            # `recovery.py:110-116`: one living tick to drop the healer route before
            # anything else, or the resurrected body walks off on a stale one.
            self._post_res_stopped = True
            sensed.cancel_route()
            self.stage = "find_corpse"
            return None
        if self.stage in ("redress",):
            return self._redress_step(sensed, obs)
        return self._corpse_step(sensed, obs)

    # -- while dead ------------------------------------------------------------

    def _dead_step(self, sensed: Any, obs: Any) -> Outcome | None:
        if not self._route_stopped:
            # `recovery.py:122-136`. A WalkTo is driven by the bridge; replacing the
            # route with the tile we are standing on stops a pre-death errand from
            # dragging a freshly resurrected body away on the next pump.
            self._route_stopped = True
            self.stage = "stop"
            sensed.cancel_route()
            # ServUO drops what was on the cursor into the pack (or at the feet), so
            # the cursor is empty whatever `[in hand]` last said (C15).
            sensed.held = None
            return None

        if obs.pending_target is not None and not self._cancelled_cursor:
            self._cancelled_cursor = True
            self.stage = "cursor"
            sensed.act(TargetCancel())
            return None

        gump = free_resurrection_gump(obs)
        if gump is not None:
            identity = (gump.serial, gump.gump_id)
            if self._answered != identity:
                self._answered = identity
                self.stage = "gump"
                sensed.act(GumpResponse(serial=gump.serial, gump_id=gump.gump_id,
                                        button=RESURRECTION_CONTINUE_BUTTON))
                return None

        target = self._healer_target(obs)
        if target is None:
            # Nothing advertises a healer and the harness wired none. Stay quarantined
            # rather than run ordinary work as a ghost — there is nothing else a dead
            # character can usefully do, and packet spam is worse than waiting.
            self.stage = "no_healer"
            return None

        self.stage = "walk_res"
        here = obs.player.pos
        distance = chebyshev(here, Position(target[0], target[1], here.z))
        if self._phase == "exit":
            if distance >= 4:
                self._phase = "reenter"
                return self._walk_leg(sensed, target, RES_ROUTE_STALL_TICKS,
                                      RES_ROUTE_ATTEMPTS)
            if self._exit is None:
                self._exit = self._exit_tile(here, target)
            return self._walk_leg(sensed, self._exit, RES_ROUTE_STALL_TICKS,
                                  RES_ROUTE_ATTEMPTS)
        if distance <= RES_INSIDE_RANGE:
            # `recovery.py:159-190`: standing next to a healer is not the same as
            # being offered a resurrection. Wait three ticks, then step out six tiles
            # and come back, which is what makes ServUO's healer notice a ghost.
            self._inside += 1
            if self._inside <= RES_INSIDE_WAIT_TICKS:
                return None
            self._inside = 0
            if self._reentry < RES_REENTRY_ATTEMPTS:
                self._reentry += 1
                self._phase = "exit"
                self._exit = self._exit_tile(here, target)
                return self._walk_leg(sensed, self._exit, RES_ROUTE_STALL_TICKS,
                                      RES_ROUTE_ATTEMPTS)
            self.stage = "no_resurrection"
            return None
        return self._walk_leg(sensed, target, RES_ROUTE_STALL_TICKS, RES_ROUTE_ATTEMPTS)

    @staticmethod
    def _exit_tile(here: Any, target: tuple[int, int]) -> tuple[int, int]:
        dx = -RES_EXIT_OFFSET if here.x <= target[0] else RES_EXIT_OFFSET
        return (target[0] + dx, target[1])

    def _healer_target(self, obs: Any) -> tuple[int, int] | None:
        """A tile to walk to, in `recovery.py:198-280`'s own order of trust.

        A caller that NAMES a tile outranks a guess, and a shard that advertises a
        real healer outranks a staged stand-in it does not know about. anima2 learnt
        the first half the hard way: measured 2026-08-24 in the warrior village's
        hunting pocket there were **zero** resurrection waypoints on the whole tape,
        so a warrior that died stayed a ghost for the rest of the run while a staged
        healer stood twelve tiles away.
        """
        waypoints = [w for w in getattr(obs, "waypoints", ()) or ()
                     if w.kind == WAYPOINT_RESURRECTION and w.map == obs.map_index]
        if waypoints:
            here = obs.player.pos
            mobiles = {m.serial: m for m in obs.mobiles}
            best = min(waypoints, key=lambda w: (
                chebyshev(here, w.pos), w.serial))
            mobile = None if best.ignore_object else mobiles.get(best.serial)
            pos = mobile.pos if mobile is not None else best.pos
            return (pos.x, pos.y)
        return self.healer_spot

    def _walk_leg(self, sensed: Any, goal: tuple[int, int] | None,
                  stall_limit: int, attempt_limit: int) -> Outcome | None:
        """Re-issue a `WalkTo` when the tile has not changed for `stall_limit`.

        The budget is per LEG, and a new goal is a new leg — §1.2(d)'s lesson that a
        stall counter which only resets on arrival becomes a lifetime cap.
        """
        if goal is None:
            return None
        obs = sensed.obs
        here = (obs.player.pos.x, obs.player.pos.y)
        self._stall = self._stall + 1 if self._last_pos == here else 0
        self._last_pos = here
        send = self._leg != goal or self._stall > stall_limit
        if not send:
            return None
        if self._leg != goal:
            self._attempts = 0
        if self._attempts >= attempt_limit:
            return None
        self._leg = goal
        self._attempts += 1
        self._stall = 0
        sensed.act(WalkTo(x=goal[0], y=goal[1]))
        return None

    # -- the corpse ------------------------------------------------------------

    def _corpse_step(self, sensed: Any, obs: Any) -> Outcome | None:
        if self._corpse is None:
            return self._find_corpse(sensed, obs)
        corpse = next((i for i in obs.items if i.serial == self._corpse), None)
        if corpse is None:
            return self._to_redress(f"corpse {hex_serial(self._corpse)} is gone")
        if chebyshev(obs.player.pos, corpse.pos) > CORPSE_REACH:
            self.stage = "walk_corpse"
            return self._walk_leg(sensed, (corpse.pos.x, corpse.pos.y),
                                  ROUTE_STALL_TICKS, CORPSE_ROUTE_ATTEMPTS)
        if self._corpse_phase in ("find", "walk"):
            self.stage = "open"
            self._corpse_phase = "open"
            self._wait = 0
            sensed.act(Use(serial=corpse.serial))
            return None
        if self._corpse_phase == "open":
            self._wait += 1
            if self._wait <= CORPSE_OPEN_SETTLE_TICKS:
                return None
            self._corpse_phase = "loot"
        self.stage = "loot"
        return self._loot_step(sensed, obs, corpse.serial)

    def _find_corpse(self, sensed: Any, obs: Any) -> Outcome | None:
        self.stage = "find_corpse"
        candidates = own_corpse_candidates(sensed, obs)
        if len(candidates) > 1:
            # Two bodies both answering every proof is not a puzzle worth guessing at
            # — looting a stranger's corpse is theft and this reflex will not risk it.
            return self._to_redress("more than one corpse could be mine")
        if not candidates:
            hint = sensed.death_last_alive_pos
            if hint is not None and chebyshev(obs.player.pos,
                                              Position(hint[0], hint[1], hint[2])) > 2:
                self.stage = "walk_corpse"
                return self._walk_leg(sensed, (hint[0], hint[1]),
                                      ROUTE_STALL_TICKS, CORPSE_ROUTE_ATTEMPTS)
            self._wait += 1
            if self._wait > CORPSE_FIND_TICKS:
                return self._to_redress("no corpse of mine in sight")
            return None
        self._corpse = candidates[0]
        self._corpse_phase = "find"
        self._wait = 0
        self._leg = None
        return None

    def _loot_step(self, sensed: Any, obs: Any, corpse_serial: int) -> Outcome | None:
        """`recovery.py:533-605`: lift, drop into the pack, and PROVE it landed.

        Two proofs, because one is not enough: the exact serial in the pack, OR the
        pack's total of that graphic rising by the amount lifted. A stack that merges
        loses its serial on the way in (ServUO merges into the resting stack), so a
        check that only looked for the serial would call every coin recovery a
        failure.
        """
        pack = backpack_serial(obs)
        if pack is None:
            return self._to_redress("no backpack to put anything in")

        if self._held is not None and self._corpse_phase == "lift":
            if any(i.serial == self._held for i in obs.items):
                self._wait += 1
                if self._wait <= LIFT_SETTLE_TICKS:
                    return None
                self._skip_held("would not lift")
                return None
            # The serial is gone from the world: it is on the cursor. Through
            # `note_lift`, so `[in hand]` is true and `pick_up` cannot lift twice (C26).
            sensed.note_lift(self._held_view)
            self._corpse_phase = "verify"
            self._wait = 0
            sensed.act(Drop(serial=self._held, x=0xFFFF, y=0xFFFF, z=0, container=pack))
            return None

        if self._held is not None and self._corpse_phase == "verify":
            item = next((i for i in obs.items if i.serial == self._held), None)
            graphic = self._held_view.graphic
            amount = max(1, self._held_view.amount)
            now = sum(i.amount for i in obs.items
                      if i.container == pack and i.graphic == graphic)
            landed = (item is not None and item.container == pack) or (
                item is None and now >= self._pack_before + amount)
            if landed:
                self.recovered.append(self._held)
                self._held = None
                self._held_view = None
                self._corpse_phase = "loot"
            else:
                self._wait += 1
                if self._wait > ITEM_VERIFY_TICKS:
                    self._skip_held("would not go into the pack")
                return None

        contents = [i for i in obs.items
                    if i.container == corpse_serial
                    and i.serial not in self.recovered
                    and i.serial not in self._tries]
        if not contents or len(self.recovered) >= MAX_RECOVERED_ITEMS:
            left = len([i for i in obs.items if i.container == corpse_serial])
            if left:
                self.notes.append(f"{left} item(s) left in the corpse")
            return self._to_redress(None)

        item = contents[0]
        self._held = item.serial
        self._held_view = item
        self._pack_before = sum(i.amount for i in obs.items
                                if i.container == pack and i.graphic == item.graphic)
        self._corpse_phase = "lift"
        self._wait = 0
        sensed.act(PickUp(serial=item.serial, amount=max(1, item.amount)))
        return None

    def _skip_held(self, why: str) -> None:
        """Give up on ONE item rather than on the recovery (`warrior.py:318-320`)."""
        if self._held is not None:
            self.notes.append(f"{hex_serial(self._held)} {why}")
            self._tries[self._held] = MAX_EQUIP_TRIES
        self._held = None
        self._held_view = None
        self._corpse_phase = "loot"
        self._wait = 0

    def _to_redress(self, note: str | None) -> Outcome | None:
        if note:
            self.notes.append(note)
        self.stage = "redress"
        self._leg = None
        self._tries = {}
        return None

    # -- getting dressed again (§1.2(c)) ---------------------------------------

    def _redress_step(self, sensed: Any, obs: Any) -> Outcome | None:
        """`warrior.py:199-290` and `:323-389`, as the LAST stage of dying.

        A UO equip is two packets — `PickUp` to the cursor, then `Equip` to a layer —
        and the second one commits off a REMEMBERED serial. Never re-derive "the best
        sword" mid-equip: during an upgrade the still-worn weaker blade is the only
        one visible, a re-derived best flips away from the one on the cursor, and the
        lifted sword is stranded there forever.
        """
        if self._equip_serial is not None and self._equip_step == 1:
            serial, layer = self._equip_serial, self._equip_layer
            self._equip_serial = self._equip_layer = None
            self._equip_step = 0
            sensed.act(Equip(serial=serial, layer=layer))
            return None
        if self._equip_serial is not None and self._equip_step == 2:
            serial = self._equip_serial
            pack = backpack_serial(obs)
            self._equip_serial = self._equip_layer = None
            self._equip_step = 0
            if pack is None:
                return self._finished(obs)
            sensed.act(Drop(serial=serial, x=0xFFFF, y=0xFFFF, z=0, container=pack))
            return None

        plan = self._next_equip(obs)
        if plan is None:
            return self._finished(obs)
        kind, item, layer = plan
        self._tries[item.serial] = self._tries.get(item.serial, 0) + 1
        self._equip_serial = item.serial
        self._equip_layer = layer
        self._equip_step = 2 if kind == "strip" else 1
        sensed.act(PickUp(serial=item.serial, amount=1))
        return None

    def _next_equip(self, obs: Any) -> tuple[str, Any, int] | None:
        """The next piece to put on, or the garment blocking the layer it goes at.

        Ranked by `SWORD_RANK` for the blade (a table, not a rule — nothing here
        decides to BUY a better one) and by `PLATE_ARMOR_LAYERS` for the suit. A
        piece the server keeps refusing is abandoned after three tries so an
        undroppable layer can never own the rest of the day.
        """
        player = obs.player.serial
        pack = backpack_serial(obs)
        worn = {i.layer: i for i in obs.items
                if i.container == player and i.layer not in (BACKPACK_LAYER, BANKBOX_LAYER)}
        in_pack = [i for i in obs.items if pack is not None and i.container == pack]

        swords = [i for i in obs.items
                  if i.graphic in SWORD_GRAPHICS
                  and (i.serial in {x.serial for x in in_pack}
                       or (i.container == player and i.layer == WEAPON_LAYER))]
        swords = [i for i in swords if self._tries.get(i.serial, 0) < MAX_EQUIP_TRIES]
        if swords:
            best = max(swords, key=lambda i: SWORD_RANK.get(i.graphic, 0))
            held = worn.get(WEAPON_LAYER)
            if held is None or held.serial != best.serial:
                blocker = held
                if blocker is not None and blocker.graphic not in SWORD_GRAPHICS:
                    return ("strip", blocker, WEAPON_LAYER)
                return ("equip", best, WEAPON_LAYER)

        for piece in in_pack:
            layer = PLATE_ARMOR_LAYERS.get(piece.graphic)
            if layer is None or self._tries.get(piece.serial, 0) >= MAX_EQUIP_TRIES:
                continue
            blocker = worn.get(layer)
            if blocker is None:
                return ("equip", piece, layer)
            if blocker.graphic not in PLATE_ARMOR_LAYERS:
                # A fresh character wears default clothing, and plate legs want the
                # Pants layer. Stow the garment first (`warrior.py:323-389`).
                if self._tries.get(blocker.serial, 0) < MAX_EQUIP_TRIES:
                    return ("strip", blocker, layer)
        return None

    def _finished(self, obs: Any) -> Outcome:
        self.stage = "done"
        weapon = next((i for i in obs.items
                       if i.container == obs.player.serial and i.layer == WEAPON_LAYER),
                      None)
        armour = len([i for i in obs.items
                      if i.container == obs.player.serial
                      and i.graphic in PLATE_ARMOR_LAYERS])
        text = (f"recovered {len(self.recovered)} item(s); "
                f"{'wielding ' + hex_serial(weapon.serial) if weapon else 'unarmed'}; "
                f"{armour}/{len(PLATE_ARMOR_LAYERS)} plate worn")
        if self.notes:
            text += " — " + "; ".join(self.notes[:3])
        return Outcome("done", text, {"recovered": list(self.recovered),
                                      "notes": list(self.notes),
                                      "armour": armour})

    def on_timeout(self, sensed: Any) -> Outcome:
        obs = sensed.obs
        if obs is None:
            return Outcome("timeout", f"gave up recovering at stage {self.stage}")
        return Outcome("timeout",
                       f"gave up recovering at stage {self.stage} — "
                       f"{len(self.recovered)} item(s) back")


def own_corpse_candidates(sensed: Any, obs: Any) -> list[int]:
    """`recovery.py:607-638`: which corpse out there is provably MINE.

    Five proofs and every one of them is needed. Graphic 0x2006 with `amount` equal
    to the body worn at death (that is how ServUO ships a corpse); within one tile
    of where we died; named by a `corpse_of` link killing US; and carrying either a
    piece we were WEARING or a serial that was in our PACK. Anything looser starts
    looting other people's bodies, which on a live shard is theft.
    """
    body = sensed.death_last_alive_body
    death_pos = sensed.death_last_alive_pos
    if not body or death_pos is None:
        return []
    exact = {link.corpse for link in obs.corpse_of or ()
             if link.killed == obs.player.serial}
    equipped = {entry.corpse: {i.serial for i in entry.entries}
                for entry in obs.corpse_equip or ()}
    contents: dict[int, set[int]] = {}
    for item in obs.items:
        if item.container is not None:
            contents.setdefault(item.container, set()).add(item.serial)

    out: list[int] = []
    for item in obs.items:
        if item.graphic != CORPSE_GRAPHIC or item.amount != body:
            continue
        if chebyshev(item.pos, Position(*death_pos)) > 1:
            continue
        if exact and item.serial not in exact:
            continue
        by_gear = bool(sensed.death_last_equipped & equipped.get(item.serial, set()))
        by_pack = bool(sensed.death_last_pack_owned & contents.get(item.serial, set()))
        if not (by_gear or by_pack):
            continue
        out.append(item.serial)
    return out


# =================================================================================
# The five reflexes (§3.1's table, in priority order)
# =================================================================================

class ReconnectReflex:
    """The bridge went away and came back; forget what the new session contradicts.

    New in Phase 1 — anima2 hid the whole problem inside `ResilientIpcBody`, which
    is fine for a body and wrong for a brain: the PoC's own verdict checklist says a
    bridge restart makes a run "fixture/transport" (`docs/RUNS.md:50-68`), but a day
    is 1200 ticks and has to be LIVED through one. This reflex does not reconnect —
    the body does that itself. It invalidates the sensing that the reconnect made
    false, and hands the body back after two clean observations.
    """

    name = "reconnect"
    priority = PRIORITY_RECONNECT

    def __init__(self, clean_observes: int = RECONNECT_CLEAN_OBSERVES) -> None:
        self.clean_observes = clean_observes
        self._seen_restarts: int | None = None
        self._clean = 0
        self._reconnects = 0
        self._note = ""

    def check(self, sensed: Any) -> str | None:
        restarts = sensed.restart_count
        if self._seen_restarts is None:
            self._seen_restarts = restarts
        if not sensed.connected:
            return "the bridge is down"
        if restarts > self._seen_restarts:
            return f"the bridge restarted (#{restarts})"
        return None

    def make_activity(self, sensed: Any) -> Any:
        self._clean = 0
        self._seen_restarts = sensed.restart_count
        self._reconnects += 1
        return ReconnectSettle(self)

    def released(self, sensed: Any) -> bool:
        return sensed.connected and self._clean >= self.clean_observes

    def note_clean(self) -> None:
        self._clean += 1

    def note_dirty(self) -> None:
        self._clean = 0

    def note_invalidated(self, sensed: Any) -> None:
        self._note = ("reconnected — your cursor is empty and the bank box is closed")

    def release_note(self) -> str:
        return self._note or "reconnected"

    @property
    def state(self) -> dict:
        return {"phase": "settling" if self._clean < self.clean_observes else "clean",
                "reconnects": self._reconnects,
                "clean_observes": self._clean}


class RecoverDeathReflex:
    """Dying, being resurrected, taking the gear back, and PUTTING IT ON (§1.2(c)).

    Above `SurviveReflex` on purpose, and that inversion of anima2's order is the
    whole reason this class exists as one reflex instead of three skills. anima2 ran
    `Survive` first, so a warrior that had pulled six plate pieces out of its corpse
    stood next to the healer bandaging in its underwear — the armour skills never
    got a turn while HP was low and something was near — and died that way eight
    times (`AUDIT:7682-7716`). The fix there was called `dress_before_survive`.

    Three reasons the whole window is code and not a decision:

    1. a ghost cannot act, so there is nothing to decide;
    2. putting back on what you were wearing an hour ago is state restoration — the
       model already chose that kit;
    3. this is the exact window anima2 died in, repeatedly.

    The model wakes when it is dressed, and the release note says what came back and
    what did not. What to buy to replace the rest is its call.
    """

    name = "recover_death"
    priority = PRIORITY_RECOVER_DEATH

    def __init__(self, healer_spot: tuple[int, int] | None = None) -> None:
        #: Where the harness staged its healer. `recovery.py:198-230`'s order of
        #: trust: a shard-advertised waypoint wins, this is the fallback, and
        #: without either a ghost simply waits.
        self.healer_spot = healer_spot
        self._done = False
        self._stage = "idle"
        self._activity: DeathRecoveryActivity | None = None
        self._note = ""
        self._recovered = 0
        self._deaths = 0

    def check(self, sensed: Any) -> str | None:
        obs = sensed.obs
        if obs is None:
            return None
        player = obs.player
        if not (player.dead or (player.hits_max > 0 and player.hits <= 0)):
            return None
        self._done = False
        self._deaths += 1
        pos = player.pos
        return f"you died at ({pos.x},{pos.y})"

    def make_activity(self, sensed: Any) -> Any:
        self._activity = DeathRecoveryActivity(self, healer_spot=self.healer_spot)
        return self._activity

    def released(self, sensed: Any) -> bool:
        return self._done

    def on_activity_done(self, outcome: Outcome, sensed: Any) -> None:
        self._done = True
        self._note = outcome.text
        self._recovered = len(outcome.data.get("recovered", ()))
        self._stage = "done"

    def release_note(self) -> str:
        return self._note or "recovered"

    @property
    def state(self) -> dict:
        activity = self._activity
        return {"phase": activity.stage if activity is not None else self._stage,
                "recovered": (len(activity.recovered) if activity is not None
                              else self._recovered),
                "deaths": self._deaths}


class CureReflex:
    """Poison, cured with bandages — separate from wound healing on purpose.

    anima2 put both inside `Survive` and routed both through one `_usable_bandage`,
    so a cure that failed set a 30-tick cooldown that ALSO blocked ordinary wound
    bandaging (`survival.py:335-341`). Two reflexes cannot do that to each other.

    Above `SurviveReflex` because poison keeps subtracting while a heal adds, and
    topping HP up under poison is a bandage spent on a leak.
    """

    name = "cure"
    priority = PRIORITY_CURE

    def __init__(self, cooldown_ticks: int = CURE_RETRY_COOLDOWN_TICKS) -> None:
        self.cooldown_ticks = cooldown_ticks
        self._cooldown = 0
        self._phase = "idle"
        self._cures = 0
        self._failures = 0
        self._note = ""

    def check(self, sensed: Any) -> str | None:
        obs = sensed.obs
        if obs is None or obs.player.dead:
            return None
        if not obs.player.poisoned:
            self._cooldown = 0
            return None
        if self._cooldown > 0:
            # Ticked here rather than on a clock of its own: the cooldown is
            # measured in observations, and this is the one thing called every
            # observation it matters in (`survival.py:80-90`).
            self._cooldown -= 1
            return None
        if not can_cure_with_bandages(obs):
            return None
        if bandage_in_pack(obs) is None:
            return None
        if obs.pending_target is not None:
            return None      # never steal a cursor another activity opened
        self._phase = "bandaging"
        return (f"poisoned — hp {obs.player.hits}/{obs.player.hits_max}, "
                f"{bandage_count(obs)} bandages")

    def make_activity(self, sensed: Any) -> Any:
        return BandageSequence(self, curing=True)

    def released(self, sensed: Any) -> bool:
        obs = sensed.obs
        if obs is None or obs.player.dead:
            return True
        if not obs.player.poisoned:
            self._phase = "idle"
            return True
        if self._cooldown > 0:
            return True
        return bandage_in_pack(obs) is None

    def on_activity_done(self, outcome: Outcome, sensed: Any) -> None:
        if outcome.data.get("cure_failed") or outcome.kind in ("refused", "timeout",
                                                               "blocked"):
            self._failures += 1
            self._cooldown = self.cooldown_ticks
            self._note = f"cure failed — waiting {self.cooldown_ticks} ticks"
            return
        obs = sensed.obs
        if obs is not None and not obs.player.poisoned:
            self._cures += 1
            self._note = "the poison is gone"

    def release_note(self) -> str:
        return self._note or "cure released"

    @property
    def state(self) -> dict:
        return {"curing": self._cooldown == 0 and self._phase == "bandaging",
                "cooldown": self._cooldown,
                "phase": self._phase,
                "failures": self._failures}


class SurviveReflex:
    """Below 40% HP: get out of melee, then bandage, up to 75% (§3.2).

    The hysteresis is the point and `healing` is its latch. anima2's feeding gate
    read `hits/hits_max >= 0.75` while `Survive` only entered below 0.40, so the
    40–75% band — most of a day — was a character that got no food and wandered
    (`AUDIT:7013-7036`). The repair was "stop reading the fraction, read the LATCH",
    and this class owns the only copy of it: the B1 harness's `ready_to_fight` and
    the report's `[reflexes]` line both read `state["healing"]` and neither computes
    a threshold of its own (§1.2(b)).

    The other half of §1.2 is what is NOT here. There is no rule saying "do not walk
    to the bank while bleeding". anima2 added one, as a second copy of this
    threshold inside `decide_mode`, after a warrior with 103 bandages walked to a
    banker at 26% HP with three creatures on it and died over 90 ticks
    (`AUDIT:6707-6745`). Here the reflex simply TAKES the body and the walk comes
    back as `interrupted: survive took the body — hp 39/150, 3 hostiles within 6`.
    One threshold, one home, and the model learns the fact rather than the rule.
    """

    name = "survive"
    priority = PRIORITY_SURVIVE

    def __init__(self, heal_below: float = HEAL_BELOW, heal_until: float = HEAL_UNTIL,
                 hostile_scan_range: int = HOSTILE_SCAN_RANGE,
                 flee_hostile_count: int = FLEE_HOSTILE_COUNT,
                 max_flee_steps: int = MAX_FLEE_STEPS) -> None:
        self.heal_below = heal_below
        self.heal_until = heal_until
        self.hostile_scan_range = hostile_scan_range
        self.flee_hostile_count = flee_hostile_count
        self.max_flee_steps = max_flee_steps
        #: §1.2(b)'s latch. True from crossing `heal_below` until reaching
        #: `heal_until`, and the ONLY copy of "is this character still recovering".
        self.healing = False
        self._flee_steps = 0
        self._phase = "idle"
        #: Per-EPISODE counters, zeroed when the latch newly engages. Across the
        #: latch's whole life, because that is the span "am I still recovering"
        #: covers and the span the release note reports on.
        self._bandages_used = 0
        self._healed = 0
        self._bandages_left = 0
        self._note = ""

    # -- the latch --------------------------------------------------------------

    def _update(self, sensed: Any) -> float | None:
        frac = sensed.hp_fraction()
        if frac is None:
            return None
        self._bandages_left = bandage_count(sensed.obs)
        if frac < self.heal_below:
            if not self.healing:                 # a new episode starts here
                self._flee_steps = 0
                self._bandages_used = 0
                self._healed = 0
            self.healing = True
        elif frac >= self.heal_until:
            self.healing = False
        return frac

    def check(self, sensed: Any) -> str | None:
        obs = sensed.obs
        if obs is None:
            return None
        if obs.player.dead or obs.player.hits <= 0:
            self.healing = False
            return None
        if self._update(sensed) is None or not self.healing:
            return None
        hostiles = hostiles_within(obs, self.hostile_scan_range)
        if not hostiles:
            self._flee_steps = 0
        bandage = bandage_in_pack(obs)
        if bandage is None:
            # Nothing to heal with. Retreating is still worth doing, once, while
            # there is budget — and then the model is told `out of bandages` and
            # decides what to buy (§3.2 step 3).
            if not hostiles or self._flee_steps >= self.max_flee_steps:
                return None
        elif obs.pending_target is not None:
            return None      # somebody else's cursor is open; try again next tick
        self._phase = "taking the body"
        return (f"hp {obs.player.hits}/{obs.player.hits_max}, "
                f"{len(hostiles)} hostiles within {self.hostile_scan_range}")

    def released(self, sensed: Any) -> bool:
        obs = sensed.obs
        if obs is None or obs.player.dead:
            return True
        if self._update(sensed) is None:
            return True
        if not self.healing:
            self._phase = "idle"
            return True
        if bandage_in_pack(sensed.obs) is not None:
            return False
        hostiles = hostiles_within(obs, self.hostile_scan_range)
        return not hostiles or self._flee_steps >= self.max_flee_steps

    # -- the work ---------------------------------------------------------------

    def make_activity(self, sensed: Any) -> Any:
        obs = sensed.obs
        hostiles = hostiles_within(obs, self.hostile_scan_range)
        bandage = bandage_in_pack(obs)
        if (hostiles and self._flee_steps < self.max_flee_steps
                and (bandage is None or len(hostiles) >= self.flee_hostile_count)):
            self._phase = "fleeing"
            return FleeActivity(self, budget=self.max_flee_steps - self._flee_steps,
                                scan_range=self.hostile_scan_range)
        if bandage is not None:
            self._phase = "bandaging"
            return BandageSequence(self)
        self._phase = "out of bandages"
        return NoopActivity("out of bandages")

    def on_activity_done(self, outcome: Outcome, sensed: Any) -> None:
        self._bandages_used += int(outcome.data.get("bandages", 0))
        self._healed += int(outcome.data.get("healed", 0))
        obs = sensed.obs
        hits = obs.player.hits if obs is not None else 0
        hits_max = obs.player.hits_max if obs is not None else 0
        self._note = (f"hp {hits}/{hits_max} after {self._bandages_used} bandage(s), "
                      f"fled {self._flee_steps} tiles")
        if outcome.kind == "refused" and "out of bandages" in (outcome.text or ""):
            self._note = "out of bandages"

    def note_flee(self, steps: int) -> None:
        self._flee_steps += steps

    def release_note(self) -> str:
        return self._note or "survive released"

    @property
    def state(self) -> dict:
        return {"healing": self.healing,
                "fled": self._flee_steps,
                "phase": self._phase,
                #: What is LEFT in the pack — the number the model needs if it is
                #: going to buy more. What was spent this episode is `used`.
                "bandages": self._bandages_left,
                "used": self._bandages_used,
                "healed": self._healed}


class StuckReflex:
    """A walk was ordered and the tile has not changed in twenty-four seconds.

    `MONITORING.md`'s `WEDGED WALK`, promoted from an alarm into an intervention —
    and deliberately given a QUARTER of anima2's window. Its `_WEDGE_TICKS = 240`
    (`village.py:1066`) is how often an operator is told; acting on that number
    would mean 96 seconds spent against a wall. The 240 stays with the watcher,
    which counts REPEATS and is the thing that tells the model "the reflex broke
    this three times and it came back".

    It overlaps `WalkToActivity`'s own stall handling and that is fine (C29): a
    `walk_to` that has not moved a tile in 24 seconds is not going to succeed, and
    when this fires the tool returns `interrupted: stuck ...` rather than `blocked`.
    Whether to aim at the same tile again is the model's call — the reflex changes
    what it KNOWS, not what it is allowed to do.
    """

    name = "stuck"
    priority = PRIORITY_STUCK

    def __init__(self, wedge_ticks: int = WEDGE_TICKS, steps: int = STUCK_STEPS,
                 cooldown_ticks: int = STUCK_COOLDOWN_TICKS) -> None:
        self.wedge_ticks = wedge_ticks
        self.steps = steps
        self.cooldown_ticks = cooldown_ticks
        self._cooldown = 0
        self._took_at = 0
        self._where: tuple[int, int] = (0, 0)
        self._stalled = 0
        self._direction: int | None = None
        self._breaks = 0
        self._phase = "idle"

    def check(self, sensed: Any) -> str | None:
        obs = sensed.obs
        if obs is None or obs.player.dead:
            return None
        if self._cooldown > 0:
            self._cooldown -= 1
            return None
        if sensed.last_walk_at is None:
            return None
        stalled = sensed.observes - sensed.still_since
        if stalled < self.wedge_ticks:
            return None
        if sensed.last_walk_at < sensed.still_since:
            return None      # the last walk predates the stall: nobody is walking
        self._took_at = sensed.still_since
        self._where = (obs.player.pos.x, obs.player.pos.y)
        self._stalled = stalled
        self._direction = open_direction(obs)
        self._phase = "breaking"
        return (f"stuck — {stalled} ticks at ({self._where[0]},{self._where[1]}), "
                f"I stepped {DIR_NAMES[self._direction]} to break it")

    def make_activity(self, sensed: Any) -> Any:
        self._breaks += 1
        return BreakWedgeActivity(self, steps=self.steps)

    def released(self, sensed: Any) -> bool:
        if sensed.still_since > self._took_at:
            self._cooldown = 0
            self._phase = "idle"
            return True     # we moved: that is the whole condition (§3.1)
        return self._phase == "spent"

    def on_activity_done(self, outcome: Outcome, sensed: Any) -> None:
        self._phase = "spent"
        # A break that did not move us must not re-fire every tick for the rest of
        # the day; the watcher's job is to notice that it keeps coming back (§5).
        self._cooldown = self.cooldown_ticks

    def note_step(self, direction: int) -> None:
        self._direction = direction

    def release_note(self) -> str:
        heading = DIR_NAMES[self._direction] if self._direction is not None else "?"
        return (f"stuck — {self._stalled} ticks at ({self._where[0]},{self._where[1]}), "
                f"I stepped {heading} to break it")

    @property
    def state(self) -> dict:
        return {"phase": self._phase, "breaks": self._breaks,
                "cooldown": self._cooldown, "at": self._where}


def default_reflexes(healer_spot: tuple[int, int] | None = None) -> list:
    """The five, in the order §3.1 gives them. What `BodyLoop(reflexes=...)` takes.

    Built as a function rather than a module-level list because every one of them
    carries per-run state, and two runs sharing a `SurviveReflex` would share its
    latch.
    """
    return [
        ReconnectReflex(),
        RecoverDeathReflex(healer_spot=healer_spot),
        CureReflex(),
        SurviveReflex(),
        StuckReflex(),
    ]

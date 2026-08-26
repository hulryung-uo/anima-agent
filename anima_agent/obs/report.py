"""The situation report — everything the model knows about the world (POC-IMPL §6).

Every tool result ends with one of these, so this text *is* the observation. That has two
consequences the code takes seriously:

**Nothing may vanish silently.** An item the report cannot classify still gets counted on
the `[other]` line. An unresolvable label keeps its raw number. A missing terrain window
says it is missing. The alternative — dropping what does not fit — produces a model that
is confidently wrong about a world it was never shown, and a run log in which that is
indistinguishable from a bad decision.

**Nothing here decides anything.** The report says where the gold is and whether the bank
box is open; it never says gold belongs in the bank. Classification is by *container
chain* only (§D18) — never by `ItemView.distance`, which for an item inside a container is
gump coordinates and means nothing at all.

The renderer takes a `SensedSnapshot` (protocols.py) and an optional previous one. With a
previous snapshot, lines gain a `+ `/`- ` lead-in for what appeared and disappeared; the
lead-in occupies the same two columns as the ordinary indent, so a delta never reflows the
report.

**Report v2** (PHASE1-IMPL §6) adds eight lines for a day that fights: `[threats]`,
`[buffs]`, `[reflexes]`, `[kit]`, `[corpses]`, `[watchers]`, `[day]`, and hp history plus
war mode on `[you]`. Every one of them is rendered from an observation key the bridge has
always sent (patch 8) or from a watcher that read one; none of them is computed advice.

Two of the eight are the report telling the model about the report's own program.
`[reflexes]` says which reflex is holding the body and what it just did, and `[watchers]`
says which alarms are standing. Without them, hp jumps 39 -> 118 and the character moves
three tiles with nothing in the conversation to explain it, and the model narrates a
progress it did not make (PLAN §3.1-3). Code that acts on the body owes the model the
same action awareness a tool result gives.

**Size is a stated budget, not an aspiration.** §2.5 costs a day at roughly a thousand
tokens per tool call, so the caps below are load-bearing and `tests/test_report_v2.py`
pins the rendered length of a fixture mid-fight at `MAX_COMBAT_REPORT_CHARS`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..anima2 import cliloc, obsview
from ..anima2.constants import (
    ARMOR_GRAPHICS,
    BANDAGE_GRAPHIC,
    CORPSE_GRAPHIC,
    GOLD_GRAPHIC,
    SWORD_GRAPHICS,
    SWORD_RANK,
    WEAPON_LAYER,
)
from ..anima2.geometry import chebyshev
from ..body.protocols import SensedSnapshot
from . import terrain as terrain_mod
from .labels import (
    cliloc_name,
    direction_name,
    graphic_name,
    is_hostile,
    layer_name,
    mobile_name,
    notoriety_label,
    notoriety_name,
)

#: §6's list caps. They exist so a bank full of a hundred items cannot push the map and the
#: journal out of the model's attention; every truncation says how much it hid.
MOBILE_CAP = 8
GROUND_CAP = 10
CONTAINER_CAP = 12
JOURNAL_CAP = 12
ACTION_CAP = 5
#: §2.5's Phase 1 caps: threats and corpses six each, and three lines of reflex history.
#: Six is a DISPLAY cap and not a range — `[threats]` lists what is in sight and leaves
#: "within 6" to `SurviveReflex`, which owns that threshold (§1.2(b): a second copy of a
#: threshold is the defect, and a report that filtered on 6 would be one).
THREAT_CAP = 6
CORPSE_CAP = 6
REFLEX_RECENT_CAP = 3
#: How many individual damage amounts `[threats]` spells out before summing the rest.
DAMAGE_CAP = 6
#: How far back `[threats]` looks, in observations. `sensed.HP_HISTORY_MAX`'s twenty-five
#: — the same ten seconds `[you]`'s hp trend covers, so the two lines of the same fight
#: are talking about the same window and a reader can subtract one from the other.
DAMAGE_WINDOW = 25
#: How many alarm lines `[watchers]` may show (§5). Duplicated from
#: `watchers.REPORT_CAP` rather than imported, so that the renderer stays duck-typed
#: about its `watchers` argument and `obs/` never depends on `watchers/`.
WATCHER_CAP = 3
#: How many "this is gone" lines a section may add. Deltas must not grow the report.
GONE_CAP = 3

#: The bridge's pump, and therefore what one tick is worth in seconds
#: (`docs/PLAN.md` §7; `body/loop.py` runs on the same period). Used ONLY to say "over
#: 10s" instead of "over 25 ticks" on `[you]` — the model reasons about a nine-second
#: bandage and a two-second swing, so seconds are the unit it needs.
TICK_SECONDS = 0.4

#: How far a loose item may be and still be listed: `drop_at`/`pick_up` reach 2, so 3 is
#: one tile of context, not a search radius.
GROUND_RADIUS = 3

#: §6's observation whitelist. Anything else in the observation is dropped before render:
#: skills, shop windows, corpses and waypoints are real, but nothing in the PoC reads them
#: and every unread line costs the model attention.
OBS_KEYS = ("player", "mobiles", "items", "new_journal", "pending_target", "gumps", "popup", "terrain")


def whitelisted_obs(obs: Any) -> dict:
    """The observation reduced to §6's whitelist — what the run log records as `obs_before`.

    The renderer applies the same list by construction (it reads nothing else); this is the
    machine-readable half, so a `tool_calls.jsonl` row holds exactly what the model was
    shown and no more. Missing attributes are simply absent: a body that grows a key we do
    not whitelist stays out of the log until somebody decides the model should see it.
    """
    return {key: getattr(obs, key) for key in OBS_KEYS if hasattr(obs, key)}


#: `[you wrote]`'s tag, and the width every continuation line is indented to. §5.2
#: chose the words: not `[memory]`, because the one thing the model has to see at a
#: glance is that the AUTHOR of these lines is itself.
YOU_WROTE_TAG = "[you wrote]"
YOU_WROTE_INDENT = " " * (len(YOU_WROTE_TAG) + 1)


def render_you_wrote(lines: Any, *, budget: int | None = None) -> str:
    """The one block in this module that the situation report never contains (§5.2).

    It lives here because this is where the model's text is FORMATTED and a second
    renderer somewhere else would drift from the report's own two-column indent — and
    it is not called by `_Render` because of §5.2's central decision:

        Every line of the report is an OBSERVATION. `[you]`, `[threats]`, `[corpses]`,
        even `[reflexes]` — each is "this is what your body is in the middle of".
        A recalled lesson is not an observation, and a model that cannot tell what it
        SAW from what it REMEMBERED is one step from the hallucinated progress
        PLAN §3.1-3 exists to prevent.

    There is a cost argument underneath the principle and it is just as hard: a report
    rides on every tool result (`tools/runner.py:216-221`), so a memory in the report
    is the same three lessons read fifty times in a day. The wake is the opposite —
    twice a day, about one event, already the place that says "attend to this".

    So the day controller calls this for the opening and for a wake, and
    `tests/test_report_v2.py` asserts the string `[you wrote]` never appears in a
    rendered report. `lines` are ready-made `text — path` strings (`memory.Hit.line`);
    `budget` caps the block in characters and drops whole lines, never half of one.
    """
    rows = [str(line).strip() for line in (lines or []) if str(line).strip()]
    if not rows:
        return ""
    out: list[str] = []
    used = 0
    for i, row in enumerate(rows):
        text, sep, path = row.rpartition(" — ")
        if not sep:
            text, path = row, ""
        head = f"{YOU_WROTE_TAG} {text}" if i == 0 else f"{YOU_WROTE_INDENT}{text}"
        block = [head] + ([f"{YOU_WROTE_INDENT}— {path}"] if path else [])
        cost = sum(len(line) + 1 for line in block)
        if budget is not None and used + cost > budget and out:
            break
        out += block
        used += cost
    return "\n".join(out)


@dataclass(frozen=True)
class ReflexView:
    """One reflex, as `[reflexes]` needs it — the shape P1-B and P1-D agreed on (§11).

    Deliberately not the `Reflex` protocol itself. The report must render a reflex that
    has already LET GO, and a released reflex is not an object the loop is still driving;
    it is a memory in a ring. So the loop projects both cases into this, and the renderer
    never touches a live reflex or its thresholds.

    `state` is the reflex's own read-only dict (§3.2 — `SurviveReflex` publishes
    `{"healing", "fled", "phase", "bandages"}`), rendered as `key value` pairs in
    insertion order. `summary` is a sentence the reflex wrote about what it did, and it
    wins over `state` when both are present: "fled 3, healed to 118" reads better than
    four pairs, and the reflex is the only thing that knows which of its fields mattered.
    """

    name: str
    holding: bool = False
    seconds: float | None = None
    state: dict = field(default_factory=dict)
    summary: str = ""


@dataclass(frozen=True)
class DayStatus:
    """What `[day]` shows (§6). Filled by the day controller, never derived here.

    `banked` is the bank box's gold as an OBSERVATION (`obsview.banked_amount`), which is
    why showing it is not exposing the judge: the model can see that box by walking to it
    and opening it, and the verdict is computed on a separate path and cross-checked
    against a GM read at the end of the day (§8.4). `running_max` is there because a
    bridge restart can zero a reading that was true.
    """

    tick: int = 0
    day_ticks: int = 0
    deaths: int = 0
    kills: int = 0
    banked: int = 0
    running_max: int | None = None


class SituationReport:
    """Renders a `SensedSnapshot` as the block of text every tool result ends with."""

    @staticmethod
    def render(snapshot: SensedSnapshot, *, prev: SensedSnapshot | None = None,
               watchers: Any = None, day: DayStatus | None = None) -> str:
        return _Render(snapshot, prev, watchers=watchers, day=day).text()


def render(snapshot: SensedSnapshot, *, prev: SensedSnapshot | None = None,
           watchers: Any = None, day: DayStatus | None = None) -> str:
    """Module-level alias for `SituationReport.render`.

    `watchers` is a `watchers.WatcherBoard` or any iterable of `watchers.Alarm`; `day` is
    a `DayStatus`. Both are keyword-only and both default to off, and `[watchers]`/`[day]`
    are the sections that then render nothing at all — they are an account of a RUN, and a
    PoC episode is not having one.

    The other five v2 sections render unconditionally, which does change the M/S/P report
    (`tests/snapshots/` was regenerated for it). That is deliberate and it is the smaller
    risk. §6 forbids REFORMATTING an existing line, and nothing here does: `[you]` and
    `[nearby mobiles]` gained a suffix and the rest are new lines between old ones. A
    conditional section would buy an unchanged snapshot at the price of a report whose
    shape depends on the scenario, and then "the model was not told" and "there was
    nothing to tell" would look identical in a run log — which is the one confusion this
    module exists to prevent.
    """
    return SituationReport.render(snapshot, prev=prev, watchers=watchers, day=day)


class _Render:
    """One render. Holds the derived indexes so each section can stay short."""

    def __init__(self, snap: SensedSnapshot, prev: SensedSnapshot | None, *,
                 watchers: Any = None, day: DayStatus | None = None):
        self.snap = snap
        self.prev = prev
        self.day = day
        self.watchers = watchers
        self.obs = snap.obs
        self.player = getattr(self.obs, "player", None)
        self.items = list(getattr(self.obs, "items", ()) or ())
        self.mobiles = list(getattr(self.obs, "mobiles", ()) or ())
        self.by_serial = {i.serial: i for i in self.items}
        self.children: dict[int | None, list] = {}
        for item in self.items:
            self.children.setdefault(item.container, []).append(item)
        self.player_serial = (
            getattr(self.player, "serial", None) or snap.player_serial or 0
        )
        self.pack = obsview.pack_serial(self.obs)
        self.bank = obsview.bank_serial(self.obs)
        self.prev_items = (
            {i.serial: i for i in getattr(prev.obs, "items", ()) or ()} if prev else {}
        )
        self.prev_mobiles = (
            {m.serial: m for m in getattr(prev.obs, "mobiles", ()) or ()} if prev else {}
        )
        # --- Phase 1 reads, every one of them defensive -------------------------
        # `SensedBody` grows four fields for §6 (hp ring, damage ring, death bookkeeping,
        # the `attacked` set) in P1-B, and this module renders them in P1-D. Absent means
        # ABSENT: the section that needs a missing field says less, and never guesses.
        # A report that invented "yours" on a corpse it cannot prove is a report that has
        # told the model it killed something (§6, nothing may vanish — and nothing may be
        # made up either).
        self.damage = _damage_events(snap, self.obs)
        self.hp_history = tuple(getattr(snap, "hp_history", ()) or ())
        self.recent_damage = _recent_damage(self.damage, DAMAGE_WINDOW, _now(self.hp_history))
        self.attacked = _int_set(getattr(snap, "attacked", None))
        self.reflexes = _reflex_views(getattr(snap, "reflexes", ()) or (),
                                      day.tick if day else None)
        self.corpse_of = {
            c.corpse: c.killed for c in (getattr(self.obs, "corpse_of", ()) or ())
        }
        self.corpse_equip = {
            c.corpse: len(getattr(c, "entries", ()) or ())
            for c in (getattr(self.obs, "corpse_equip", ()) or ())
        }

    # --- entry point -------------------------------------------------------------

    def text(self) -> str:
        """Every section, in the order a fighter reads them.

        The PoC's twelve sections keep their relative order exactly — a reader who knows
        where `[bank box]` sits still finds it there — and Phase 1's seven are inserted
        next to what they qualify: what is hitting you right under `[you]`, what you are
        carrying right above the backpack that holds it, and the two lines about the
        harness (`[watchers]`, `[day]`) at the bottom with `[last actions]`, because they
        are the account of the run rather than of the world.
        """
        lines: list[str] = []
        lines += self.you()
        lines += self.threats()
        lines += self.buffs()
        lines += self.reflex_lines()
        lines += self.in_hand()
        lines += self.kit()
        lines += self.nearby_mobiles()
        lines += self.corpses()
        lines += self.backpack()
        lines += self.worn()
        lines += self.bank_box()
        lines += self.ground()
        lines += self.other()
        lines += self.open_ui()
        lines += self.map_block()
        lines += self.journal()
        lines += self.last_actions()
        lines += self.watcher_lines()
        lines += self.day_line()
        return "\n".join(lines)

    # --- classification ----------------------------------------------------------

    def top_of(self, item) -> tuple[Any, int | None]:
        """Follow the container chain up: returns the outermost item and what holds it.

        The terminal container is the whole classification (§6): the player's serial means
        worn (and the chain tells us through which worn container), `None` means the chain
        ends on the ground, anything else is somebody else's — a mobile, or a container we
        never observed.
        """
        seen = {item.serial}
        top = item
        while top.container is not None and top.container in self.by_serial:
            top = self.by_serial[top.container]
            if top.serial in seen:  # a container cycle is impossible; a bad fixture is not
                break
            seen.add(top.serial)
        return top, top.container

    # --- sections ----------------------------------------------------------------

    def you(self) -> list[str]:
        """`[you]`, plus §6's two Phase 1 facts: where hp is GOING, and war mode.

        The hp trend is the addition that matters. A single number cannot distinguish 96
        of 150 on the way down from 96 on the way up, and those call for opposite
        decisions — the first is a fight to leave, the second is one already survived.
        `SensedBody.hp_history` is a 25-tick ring, which at the bridge's 400ms pump is the
        last ten seconds, i.e. roughly one bandage or four creature swings.

        War mode is here because the server only swings while it is on (`lib.rs:670`), so
        a model whose `attack` "did nothing" has no other way to find out why. `POISONED`
        and `DEAD` keep the PoC's shouted form rather than §6's `poisoned:no` — a flag
        that is absent when false costs nothing to read, and one that is always present is
        one more phrase on every line of a 1200-tick day.
        """
        p = self.player
        if p is None:
            return ["[you] (no observation yet)"]
        bits = [f"[you] {p.name or '(unnamed)'} ({_hex(p.serial)})", f"hp {p.hits}/{p.hits_max}"]
        trend = self.hp_trend()
        if trend:
            bits[-1] += f" {trend}"
        if p.mana_max:
            bits.append(f"mana {p.mana}/{p.mana_max}")
        bits.append(f"stam {p.stam}/{p.stam_max}")
        bits.append(f"pos ({p.pos.x},{p.pos.y}) facing {direction_name(p.direction)}")
        bits.append(f"weight {p.weight}")
        bits.append(f"war:{'on' if getattr(self.obs, 'war', False) else 'off'}")
        if p.poisoned:
            bits.append("POISONED")
        if p.dead:
            bits.append("DEAD")
        return ["  ".join(bits)]

    def hp_trend(self) -> str:
        """`"(-24 over 10s)"` from the hp ring, or `""` when there is nothing to say.

        `SensedBody.hp_history` is `(observes, hits, hits_max)` per observation
        (`sensed.py:520`), so the span in ticks is the difference of the first field and
        the seconds follow from the pump. A ring of bare hits is accepted too, for a
        hand-built snapshot. No change renders nothing at all: `(+0 over 10s)` is a line
        of report carrying no information, on every report of a quiet day.
        """
        ring = self.hp_history
        if len(ring) < 2 or self.player is None:
            return ""
        first, last = ring[0], ring[-1]
        if isinstance(first, (tuple, list)):
            span_ticks = int(last[0]) - int(first[0])
            oldest = int(first[1])
        else:
            span_ticks = len(ring) - 1
            oldest = int(first)
        delta = int(self.player.hits) - oldest
        if delta == 0:
            return ""
        seconds = max(1, round(span_ticks * TICK_SECONDS))
        return f"({delta:+d} over {seconds}s)"

    def threats(self) -> list[str]:
        """`[threats]` — who near you can be attacked, and what the damage ring says.

        **The damage ring does not name attackers, and this line does not pretend it
        does.** `DamageEvent.serial` is who was HURT (`contract.py::DamageEvent`,
        `anima_core::World::push_damage`) — a hit you take arrives as your own serial —
        so §6's example line, which hangs "hit you for 15, 12, 9" off one creature, is not
        derivable from the observation. Splitting it the way the wire actually splits it
        loses nothing a decision needs: the total incoming is on the header, each
        creature's own losses are on its line, and which one is swinging is answerable
        from `combatant` and from who is standing on the next tile.

        Hostility is `HOSTILE_NOTORIETY` (`skills/combat.py:11`) and nothing else — a
        label, not a target selection (§1.1). The header says "in sight" rather than
        §6's "within 6": six tiles is `SurviveReflex`'s `hostile_scan_range`, and a
        report that filtered on it would be the second copy of a threshold §1.2(b) traces
        a class of anima2 deaths to. Distance is on every line; the model can count.
        """
        hostiles = [m for m in self.mobiles if is_hostile(getattr(m, "notoriety", 0))]
        taken = tuple(d for d in self.recent_damage if d[2] == self.player_serial)
        if not hostiles:
            if not taken:
                return ["[threats] (none in sight)"]
            return [f"[threats] (none in sight) — {_damage_phrase(taken)}"]
        near = sorted(hostiles, key=lambda m: (self.dist(m.pos), m.serial))
        head = f"[threats] {len(near)} hostile in sight"
        if taken:
            head += f" — {_damage_phrase(taken)}"
        lines = [head]
        fighting = getattr(self.obs, "combatant", None)
        for mobile in near[:THREAT_CAP]:
            bits = [
                f'{_hex(mobile.serial)} "{mobile_name(mobile, self.snap.names)}"',
                f"dist {self.dist(mobile.pos)}",
                _hp_text(mobile),
                notoriety_label(getattr(mobile, "notoriety", 0)),
            ]
            dealt = sum(d[3] for d in self.recent_damage if d[2] == mobile.serial)
            if mobile.serial == fighting:
                bits.append("YOU ARE FIGHTING THIS ONE")
            if dealt:
                bits.append(f"it has taken {dealt} damage in that time")
            lines.append("  " + "  ".join(b for b in bits if b))
        if len(near) > THREAT_CAP:
            lines.append(f"  (+{len(near) - THREAT_CAP} more)")
        return lines

    def buffs(self) -> list[str]:
        """`[buffs]` — the icon bar, which is where poison has a strength and a timer.

        `PlayerView.poisoned` is a boolean and lesser poison and deadly poison are not the
        same problem, so the bar is the only place the difference is visible (patch 8,
        `lib.rs::buff_json`).
        """
        buffs = list(getattr(self.obs, "buffs", ()) or ())
        if not buffs:
            return ["[buffs] (none)"]
        bits = []
        for buff in buffs:
            name = getattr(buff, "name", "") or f"buff {getattr(buff, 'icon', 0)}"
            dur = getattr(buff, "dur", 0)
            bits.append(f"{name} ({dur}s left)" if dur else name)
        return ["[buffs] " + " · ".join(bits)]

    def reflex_lines(self) -> list[str]:
        """`[reflexes]` — which reflex has the body, and what the last few did (§3.3).

        Rendered only when the loop supplies it, so a PoC episode (no reflexes at all) is
        unchanged. Two lines at most: who is holding it now, and a recent history capped
        at three, because the point is to explain hp and position that moved without a
        tool call — not to keep a log.
        """
        if not self.reflexes:
            return []
        lines = []
        holding = [r for r in self.reflexes if r.holding]
        for view in holding[:1]:
            when = f", {view.seconds:.0f}s in" if view.seconds is not None else ""
            lines.append(f"[reflexes] {view.name} HAS THE BODY{when} — {_reflex_detail(view)}")
        recent = [r for r in self.reflexes if not r.holding][-REFLEX_RECENT_CAP:]
        if recent:
            parts = []
            for view in reversed(recent):
                ago = f" {_ago(view.seconds)}" if view.seconds is not None else ""
                parts.append(f"{view.name} released{ago} ({_reflex_detail(view)})")
            lines.append("[reflexes] recent: " + " · ".join(parts))
        if not lines:
            lines.append("[reflexes] none active")
        return lines

    def kit(self) -> list[str]:
        """`[kit]` — the four things a warrior is or is not ready with.

        A one-line answer to "am I armed, armoured, supplied and carrying". Every part of
        it is already somewhere else in the report — the sword is in `[worn]`, the
        bandages are in `[your backpack]` — and that is exactly why the line exists: a
        model deciding whether to shop must otherwise reconstruct four facts by scanning
        two capped lists, and the collapsed backpack of a busy day may not even show the
        bandage stack. The sword's rank is `constants.SWORD_RANK`, carried across as a
        TABLE: nothing here says to buy a better one (§1.1).
        """
        worn = {i.layer: i for i in self.children.get(self.player_serial, ())}
        weapon = worn.get(WEAPON_LAYER)
        if weapon is not None and weapon.graphic in SWORD_GRAPHICS:
            rank = SWORD_RANK.get(weapon.graphic)
            rank_txt = f", rank {rank}/{max(SWORD_RANK.values())}" if rank else ""
            weapon_txt = f"weapon {_hex(weapon.serial)} {graphic_name(weapon.graphic)} (worn{rank_txt})"
        elif weapon is not None:
            weapon_txt = f"weapon {_hex(weapon.serial)} {graphic_name(weapon.graphic)} (worn)"
        else:
            packed = [i for i in self.children.get(self.pack, ()) if i.graphic in SWORD_GRAPHICS]
            weapon_txt = (
                f"weapon {_hex(packed[0].serial)} {graphic_name(packed[0].graphic)}"
                " IN YOUR PACK, not worn" if packed else "weapon NONE"
            )
        armour_worn = sum(1 for i in worn.values() if i.graphic in ARMOR_GRAPHICS)
        armour_packed = sum(1 for i in self.children.get(self.pack, ())
                            if i.graphic in ARMOR_GRAPHICS)
        armour_txt = f"armour {armour_worn}/{len(ARMOR_GRAPHICS)} worn"
        if armour_packed:
            armour_txt += f" (+{armour_packed} in pack)"
        bandages = obsview.pack_amount(self.obs, BANDAGE_GRAPHIC)
        gold = obsview.pack_amount(self.obs, GOLD_GRAPHIC)
        return ["[kit] " + " · ".join([
            weapon_txt, armour_txt, f"bandages {bandages}", f"gold {gold} in pack",
        ])]

    def corpses(self) -> list[str]:
        """`[corpses]` — what is lying here, whose it is, and whether it has been opened.

        Ownership is `corpse_of.killed in SensedBody.attacked` (§1.1, `skills/hunt.py`'s
        `hunt_attacked ∩ corpse_of`), and when the loop has not published an `attacked`
        set the line says the link and NOT the ownership. That distinction is worth the
        code: on a shard other people's kills lie around, and "yours" is what the model
        would loot on.

        "contents not seen yet" is a real state and not an empty corpse: ServUO does not
        send a container's contents until it is double-clicked (`Corpse.Open`), which the
        mock reproduces, so a corpse with no children is unopened rather than looted.
        """
        corpses = [
            i for i in self.items
            if i.graphic == CORPSE_GRAPHIC and self.top_of(i)[1] is None
        ]
        if not corpses:
            return []
        lines = ["[corpses]"]
        ordered = sorted(corpses, key=lambda i: (self.dist(i.pos), i.serial))
        for corpse in ordered[:CORPSE_CAP]:
            killed = self.corpse_of.get(corpse.serial)
            if killed is None:
                whose = "no death link — not something you saw die"
            elif self.attacked is None:
                whose = f"the corpse of {_hex(killed)}"
            elif killed in self.attacked:
                whose = f"YOURS — you attacked {_hex(killed)}"
            else:
                whose = f"the corpse of {_hex(killed)}, which you never attacked"
            kids = self.children.get(corpse.serial, ())
            what = (f"{len(kids)} item{'' if len(kids) == 1 else 's'} visible" if kids
                    else "contents not seen yet (use it to open)")
            equipped = self.corpse_equip.get(corpse.serial)
            if equipped:
                what += f", {equipped} worn at death"
            lines.append(
                f"{self.lead(corpse.serial)}{_hex(corpse.serial)}"
                f"  at ({corpse.pos.x},{corpse.pos.y})  dist {self.dist(corpse.pos)}"
                f"  — {whose}; {what}"
            )
            lines += self.container_lines(corpse.serial, indent=4)
        if len(ordered) > CORPSE_CAP:
            lines.append(f"  (+{len(ordered) - CORPSE_CAP} more)")
        return lines

    def watcher_lines(self) -> list[str]:
        """`[watchers]` — the alarms standing right now, at most three (§5).

        Takes a `WatcherBoard` or any iterable of `Alarm`. Nothing standing renders
        nothing: a `[watchers] (none)` on every report of a 1200-tick day would teach the
        model to skip the line on the one report where it matters.
        """
        alarms = _alarms(self.watchers, self.day.tick if self.day else None)
        if not alarms:
            return []
        return [f"[watchers] {a.line()}" for a in alarms]

    def day_line(self) -> list[str]:
        """`[day]` — the clock and the score, when a day is running.

        `banked` is an observation of the bank box, not the verdict (§6): the verdict is
        computed on its own path and cross-checked against a GM read (§8.4). `running max`
        appears only when it disagrees with the current reading, which is what a bridge
        restart looks like from in here.
        """
        day = self.day
        if day is None:
            return []
        banked = f"banked {day.banked}"
        if day.running_max is not None and day.running_max != day.banked:
            banked += f" (running max {day.running_max})"
        return ["[day] " + " · ".join([
            f"tick {day.tick}/{day.day_ticks}", f"deaths {day.deaths}",
            f"kills {day.kills}", banked,
        ])]

    def in_hand(self) -> list[str]:
        held = self.snap.held
        if held is None:
            return ["[in hand] (nothing)"]
        return [
            f"[in hand] {_hex(held.serial)} {graphic_name(held.graphic)} x{held.amount}"
            " (lifted; drop_into <container> or drop_at x,y)"
        ]

    def nearby_mobiles(self) -> list[str]:
        if not self.mobiles:
            return ["[nearby mobiles] (none)"]
        ordered = sorted(self.mobiles, key=lambda m: (self.dist(m.pos), m.serial))
        lines = ["[nearby mobiles]"]
        for mobile in ordered[:MOBILE_CAP]:
            name = mobile_name(mobile, self.snap.names)
            lead = "+ " if self.prev and mobile.serial not in self.prev_mobiles else "  "
            # §6 adds hp% here: a creature at 12% and a creature at full are the same
            # line otherwise, and one of them is a fight nearly over. The notoriety WORD
            # was already here; `[threats]` carries the byte and the colour for the ones
            # that can actually be attacked, and repeating that on every banker is noise.
            hp = _hp_text(mobile)
            lines.append(
                f'{lead}{_hex(mobile.serial)} "{name}"  at ({mobile.pos.x},{mobile.pos.y})'
                f"  dist {self.dist(mobile.pos)}  {notoriety_name(mobile.notoriety)}"
                + (f"  {hp}" if hp else "")
            )
        if len(ordered) > MOBILE_CAP:
            lines.append(f"  (+{len(ordered) - MOBILE_CAP} more)")
        lines += self.gone_lines(
            [m for s, m in self.prev_mobiles.items() if s not in {x.serial for x in self.mobiles}],
            lambda m: f'{_hex(m.serial)} "{m.name}" (no longer in sight)',
        )
        return lines

    def backpack(self) -> list[str]:
        if self.pack is None:
            return ["[your backpack] not visible"]
        lines = [f"[your backpack {_hex(self.pack)}] (container, worn on you)"]
        lines += self.container_lines(self.pack) or ["  (empty)"]
        return lines

    def worn(self) -> list[str]:
        worn = [
            i for i in self.children.get(self.player_serial, ())
            if i.serial != self.pack and i.serial != self.bank
        ]
        if not worn:
            return ["[worn] (nothing else)"]
        lines = ["[worn]"]
        for item in sorted(worn, key=lambda i: (i.layer, i.serial)):
            lines.append(f"{self.lead(item.serial)}{self.item_text(item)} (worn on {layer_name(item.layer)})")
            lines += self.container_lines(item.serial, indent=4)
        return lines

    def bank_box(self) -> list[str]:
        state = self.snap.bank
        serial = self.bank if self.bank is not None else state.box_serial
        if serial is None:
            return ["[bank box] not visible"]
        if state.opened_turn is None:
            # §6's v2 row: `closed_reason` may now say `reconnected`, and
            # `SensedBody.invalidate_after_reconnect` clears `opened_turn` at the same
            # moment — so without this clause a box the model HAD open would come back
            # reading "never opened", which is the report telling it something false
            # about its own history. The reason is appended rather than replacing the
            # branch, because "a banker has to open it" is still the operative fact.
            head = f"[bank box] {_hex(serial)} visible but never opened"
            if state.closed_reason:
                head += f" since you {state.closed_reason}"
            return [f"{head} (a banker has to open it)"]
        if state.closed_reason:
            return [
                f"[bank box] {_hex(serial)} visible but CLOSED since you {state.closed_reason}"
                " (drops will bounce; re-open it)"
            ]
        count = "unknown" if state.item_count is None else state.item_count
        head = f"[bank box] {_hex(serial)} (container, worn on you) open ({count} items)"
        ago = self.actions_since(state.opened_turn)
        if ago is not None:
            head += f", opened {ago} action{'' if ago == 1 else 's'} ago, you have not moved since"
        lines = [head]
        if self.bank is not None:
            lines += self.container_lines(self.bank) or ["  (empty)"]
        return lines

    def ground(self) -> list[str]:
        """Loose items within reach — everything except the corpses, which have a section.

        A corpse is a loose item on the ground and would land here by the container-chain
        rule, but `[corpses]` renders the same serial with its death link, its ownership
        and its open/unopened state. Printing it twice is not "nothing vanishes silently",
        it is the same fact costing the budget twice; the corpse's CONTENTS still render,
        nested under `[corpses]`, so the chain is unbroken.
        """
        loose = []
        for item in self.items:
            top, terminal = self.top_of(item)
            if terminal is not None or top.serial != item.serial:
                continue
            if item.graphic == CORPSE_GRAPHIC:
                continue
            if self.dist(item.pos) <= GROUND_RADIUS:
                loose.append(item)
        if not loose:
            return [f"[ground within {GROUND_RADIUS}] (none)"]
        lines = [f"[ground within {GROUND_RADIUS}]"]
        ordered = sorted(loose, key=lambda i: (self.dist(i.pos), i.serial))
        for item in ordered[:GROUND_CAP]:
            lines.append(
                f"{self.lead(item.serial)}{self.item_text(item)}"
                f"  at ({item.pos.x},{item.pos.y})  dist {self.dist(item.pos)}"
            )
            lines += self.container_lines(item.serial, indent=4)
        if len(ordered) > GROUND_CAP:
            lines.append(f"  (+{len(ordered) - GROUND_CAP} more)")
        return lines

    def other(self) -> list[str]:
        """Everything the chain roots somewhere that is not us and not the nearby ground.

        One line per owner, a count and no detail: this is the "nothing disappeared
        silently" line, not an inventory of the neighbourhood. Somebody else's equipment,
        somebody else's bank box, and a container we never observed all land here.
        """
        counts: dict[int | None, int] = {}
        for item in self.items:
            top, terminal = self.top_of(item)
            if terminal == self.player_serial:
                continue
            if terminal is None and self.dist(top.pos) <= GROUND_RADIUS:
                continue
            counts[terminal] = counts.get(terminal, 0) + 1
        if not counts:
            return []
        lines = ["[other] (not yours / out of reach — listed so nothing is hidden)"]
        for owner, n in sorted(counts.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
            where = "loose further than 3 tiles" if owner is None else f"inside/worn by {_hex(owner)}"
            lines.append(f"  {n} item{'' if n == 1 else 's'} {where}")
        return lines

    def open_ui(self) -> list[str]:
        popup_state = self.snap.popup
        menu = popup_state.menu if popup_state else getattr(self.obs, "popup", None)
        if menu is None:
            popup_txt = "none"
        else:
            dist = popup_state.fetched_at_dist if popup_state else self.serial_dist(menu.serial)
            note = f"fetched at dist {dist}"
            if popup_state and popup_state.stale:
                note += " — STALE, you moved; request again"
            popup_txt = f"{_hex(menu.serial)} ({note})"
        target = getattr(self.obs, "pending_target", None)
        target_txt = "none" if target is None else (
            "ground" if target.target_type == 1 else "object"
        ) + f" (cursor {target.cursor_id})"
        gumps = list(getattr(self.obs, "gumps", ()) or ())
        gump_txt = "none" if not gumps else ", ".join(_hex(g.serial) for g in gumps)
        lines = [f"[open ui] popup: {popup_txt} · target cursor: {target_txt} · gumps: {gump_txt}"]
        if menu is not None:
            entries = "  ".join(
                f"[{e.index}] {cliloc_name(e.cliloc)}{' (disabled)' if e.flags & 1 else ''}"
                for e in menu.entries
            )
            lines.append(f"  {entries}" if entries else "  (menu with no entries)")
        return lines

    def map_block(self) -> list[str]:
        data = self.snap.terrain if self.snap.terrain is not None else getattr(self.obs, "terrain", None)
        if self.player is None:
            return []
        return terrain_mod.render_map(data, self.player.pos, self.mobiles).split("\n")

    def journal(self) -> list[str]:
        entries = [_journal_entry(e) for e in (self.snap.journal or ())]
        if not entries:
            return ["[journal since your last tool result] (nothing new)"]
        lines = ["[journal since your last tool result]"]
        for entry in entries[:JOURNAL_CAP]:
            text = entry.display or cliloc.resolve_entry(entry)
            if entry.affix:
                text = f"{entry.affix}{text}" if entry.affix_prepend else f"{text}{entry.affix}"
            who = f"{entry.name}: " if entry.name else ""
            lines.append(f"  {who}{text}")
        if len(entries) > JOURNAL_CAP:
            lines.append(f"  (+{len(entries) - JOURNAL_CAP} more)")
        return lines

    def last_actions(self) -> list[str]:
        actions = list(self.snap.last_actions or ())
        if not actions:
            return ["[last actions] (none yet)"]
        lines = ["[last actions]"]
        for rec in actions[-ACTION_CAP:]:
            call = f"{rec.tool}({_args(rec.args)})"
            if rec.outcome_kind and rec.outcome_kind != "done":
                lines.append(f"  {call} → {rec.outcome_kind}: {rec.text or ''}".rstrip())
            else:
                lines.append(f"  {call} → {rec.text or rec.outcome_kind or ''}".rstrip())
        return lines

    # --- shared rendering --------------------------------------------------------

    def container_lines(self, container: int, *, indent: int = 2) -> list[str]:
        """The contents of one container, capped, with nested containers rendered under it.

        Over the cap, same-graphic stacks collapse into one line carrying the total — the
        cap is about attention, and 40 lines of `gold x1` inform nobody. The first serial
        of a collapsed group is kept because it is what `pick_up` needs.
        """
        kids = list(self.children.get(container, ()))
        if not kids:
            return []
        pad = " " * indent
        rows: list[tuple[Any, str]] = []
        if len(kids) > CONTAINER_CAP:
            groups: dict[int, list] = {}
            for item in kids:
                groups.setdefault(item.graphic, []).append(item)
            for graphic, group in groups.items():
                first = group[0]
                total = sum(i.amount for i in group)
                stacks = f" ({len(group)} stacks)" if len(group) > 1 else ""
                rows.append((first, f"{_hex(first.serial)} {graphic_name(graphic)} x{total}{stacks}"))
        else:
            rows = [(item, self.item_text(item)) for item in kids]
        rows.sort(key=lambda r: r[0].serial)

        lines = []
        for item, text in rows[:CONTAINER_CAP]:
            lines.append(f"{self.lead(item.serial, pad)}{text}")
            lines += self.container_lines(item.serial, indent=indent + 2)
        if len(rows) > CONTAINER_CAP:
            lines.append(f"{pad}(+{len(rows) - CONTAINER_CAP} more)")
        gone = [
            i for s, i in self.prev_items.items()
            if s not in self.by_serial and i.container == container
        ]
        lines += self.gone_lines(gone, lambda i: f"{_hex(i.serial)} {graphic_name(i.graphic)}"
                                 f" x{i.amount} (no longer here)", pad)
        return lines

    def item_text(self, item) -> str:
        text = f"{_hex(item.serial)} {graphic_name(item.graphic)}"
        if item.amount > 1:
            text += f" x{item.amount}"
        if self.children.get(item.serial):
            text += " (container)"
        return text

    def lead(self, serial: int, pad: str = "  ") -> str:
        """The two-column lead-in: `+ ` for new since the previous snapshot, else the indent."""
        if self.prev and serial not in self.prev_items:
            return pad[:-2] + "+ " if len(pad) >= 2 else "+ "
        return pad

    def gone_lines(self, gone: list, fmt, pad: str = "  ") -> list[str]:
        lines = [f"{pad[:-2]}- {fmt(x)}" for x in gone[:GONE_CAP]]
        if len(gone) > GONE_CAP:
            lines.append(f"{pad}(+{len(gone) - GONE_CAP} more gone)")
        return lines

    def dist(self, pos: Any) -> int:
        return chebyshev(self.player.pos, pos) if self.player else 0

    def serial_dist(self, serial: int) -> int:
        for mobile in self.mobiles:
            if mobile.serial == serial:
                return self.dist(mobile.pos)
        item = self.by_serial.get(serial)
        if item is not None:
            top, terminal = self.top_of(item)
            return self.dist(top.pos) if terminal is None else 0
        return 0

    def actions_since(self, tool_call_idx: int) -> int | None:
        actions = list(self.snap.last_actions or ())
        if not actions:
            return None
        return max(0, actions[-1].tool_call_idx - tool_call_idx)


def _damage_events(snap: Any, obs: Any) -> tuple[tuple[int, int, int, int], ...]:
    """The damage ring as `(observes, seq, serial, amount)`, deduped on `seq`.

    Prefers `SensedSnapshot.damage` — `SensedBody`'s ACCUMULATED ring, which survives an
    event ageing off the wire's own capped buffer — and falls back to
    `Observation.recent_damage`, which is the whole buffer on every observation and not a
    delta. Deduping matters in both directions: the wire repeats every event until it
    ages out, and an accumulator fed two overlapping buffers would hold each one twice.
    `seq` is monotonic within one bridge process (`lib.rs:604-608`), so first-wins on
    `seq` is the whole rule; a reconnect restarts the counter and
    `SensedBody.reset_damage_cursor` restarts the cursor with it (§3.2).

    The fallback events have no observation number, so they come back on tick 0 — which
    is the honest answer: an observation's own buffer says WHAT happened and not when.
    """
    events = getattr(snap, "damage", None) or ()
    rows = []
    for event in events:
        if isinstance(event, (tuple, list)) and len(event) == 4:
            rows.append((int(event[0]), int(event[1]), int(event[2]), int(event[3])))
    if not rows:
        for event in getattr(obs, "recent_damage", ()) or ():
            rows.append((0, int(getattr(event, "seq", 0)), int(getattr(event, "serial", 0)),
                         int(getattr(event, "amount", 0))))
    seen: dict[int, tuple] = {}
    for row in rows:
        seen.setdefault(row[1], row)
    return tuple(seen[k] for k in sorted(seen))


def _recent_damage(rows: tuple, window: int, now: int | None) -> tuple:
    """The trailing `window` observations of `rows`, measured from NOW.

    Measured from the current observation and not from the newest event, which is the
    difference between "you have taken 68 damage in the last 10s" and the same sentence
    still being on the report four minutes after the fight ended. `now` comes from the hp
    ring's own tail (`sensed.py:520` stamps every observation); without it — a
    hand-built snapshot, or the `obs.recent_damage` fallback, whose events carry no
    observation number at all — the whole ring is shown, because an observation's own
    buffer says what happened and not when.
    """
    if not rows or now is None:
        return rows
    return tuple(r for r in rows if r[0] > now - window)


def _now(hp_history: tuple) -> int | None:
    """The current observation number, off the hp ring's tail. `None` if there is none."""
    if not hp_history:
        return None
    last = hp_history[-1]
    return int(last[0]) if isinstance(last, (tuple, list)) else None


def _damage_phrase(taken: tuple) -> str:
    """`"you have taken 36 damage in the last 10s: 15, 12, 9"`, newest amounts last."""
    total = sum(r[3] for r in taken)
    amounts = [str(r[3]) for r in taken[-DAMAGE_CAP:]]
    hidden = len(taken) - len(amounts)
    tail = ", ".join(amounts) + (f" (+{hidden} earlier)" if hidden > 0 else "")
    seconds = round(DAMAGE_WINDOW * TICK_SECONDS)
    return f"you have taken {total} damage in the last {seconds}s: {tail}"


def _hp_text(mobile: Any) -> str:
    """`"hp 34/91 (37%)"`. A percentage because a creature's max is not knowable."""
    hits = getattr(mobile, "hits", 0)
    hits_max = getattr(mobile, "hits_max", 0)
    if not hits_max:
        return ""
    return f"hp {hits}/{hits_max} ({round(100 * hits / hits_max)}%)"


def _int_set(value: Any) -> frozenset[int] | None:
    """`None` stays `None` — "we have no record" is not the same as "the set is empty"."""
    if value is None:
        return None
    try:
        return frozenset(int(v) for v in value)
    except TypeError:
        return None


def _reflex_views(value: Any, ticks: int | None = None) -> tuple[ReflexView, ...]:
    """`BodyLoop.reflex_state()` -> what `[reflexes]` renders.

    The loop hands over `(holding, {name: state}, history)` (`loop.py::reflex_state`):
    a dict for whichever reflex has the body, every reflex's own live `state`, and up to
    three `ReflexEpisode`s that have let go. Projecting all three into one flat list is
    what lets the renderer stay a renderer — it never asks whether a reflex is still an
    object the loop is driving, which a released one is not.

    A bare sequence of `ReflexView`s or dicts is accepted too, so a test can render the
    section without standing up a loop.
    """
    if isinstance(value, tuple) and len(value) == 3 and (
            value[0] is None or isinstance(value[0], dict)):
        return _from_loop_state(value, ticks)
    out = []
    for entry in value:
        if isinstance(entry, ReflexView):
            out.append(entry)
        elif isinstance(entry, dict):
            out.append(ReflexView(
                name=str(entry.get("name", "reflex")),
                holding=bool(entry.get("holding", False)),
                seconds=entry.get("seconds"),
                state=dict(entry.get("state") or {}),
                summary=str(entry.get("summary", "")),
            ))
    return tuple(out)


def _from_loop_state(state: tuple, ticks: int | None) -> tuple[ReflexView, ...]:
    holding, states, history = state
    out = []
    if holding:
        name = str(holding.get("name", "reflex"))
        held = holding.get("ticks")
        out.append(ReflexView(
            name=name, holding=True,
            seconds=None if held is None else held * TICK_SECONDS,
            state=dict((states or {}).get(name) or {}),
            summary=str(holding.get("reason", "")),
        ))
    for episode in history or ():
        released = getattr(episode, "released_at", None)
        ago = None if ticks is None or released is None else (ticks - released) * TICK_SECONDS
        out.append(ReflexView(
            name=str(getattr(episode, "name", "reflex")), holding=False, seconds=ago,
            state={}, summary=str(getattr(episode, "note", "")
                                  or getattr(episode, "reason", "")),
        ))
    return tuple(out)


def _reflex_detail(view: ReflexView) -> str:
    """The reflex's own summary, else its state dict as `key value` pairs."""
    if view.summary:
        return view.summary
    if not view.state:
        return "no detail"
    return ", ".join(f"{k} {v}" for k, v in view.state.items())


def _ago(seconds: float) -> str:
    """`40.0` -> `"40s ago"`; past two minutes, minutes — a day is twenty of them."""
    if seconds >= 120:
        return f"{seconds / 60:.0f} min ago"
    return f"{seconds:.0f}s ago"


def _alarms(watchers: Any, tick: int | None) -> list:
    """A `WatcherBoard`, an iterable of `Alarm`, or nothing -> the lines to show.

    A board needs the tick to know which alarms are still inside their window. When the
    caller renders without a `DayStatus` there is no tick to give it, so we take the
    newest alarm's own tick — which asks the board "what was standing when you last had
    something to say", the only honest answer available.
    """
    if watchers is None:
        return []
    if hasattr(watchers, "alarms") and callable(getattr(watchers, "alarms")):
        if tick is None:
            everything = watchers.all_alarms() if hasattr(watchers, "all_alarms") else []
            if not everything:
                return []
            tick = max(a.tick for a in everything)
        return list(watchers.alarms(tick))
    return list(watchers)[:WATCHER_CAP]


def _hex(serial: int | None) -> str:
    """Serials are always `0x%08X` (§D19) — fixed width, copyable, never arithmetic."""
    return "0x????????" if serial is None else f"0x{serial:08X}"


def _args(args: dict) -> str:
    """`{"x": 118, "y": 104}` -> `118,104`; serial-ish arguments keep their hex form."""
    out = []
    for key, value in (args or {}).items():
        if isinstance(value, int) and not isinstance(value, bool) and key in _SERIAL_ARGS:
            out.append(f"0x{value:X}")
        else:
            out.append(str(value))
    return ",".join(out)


_SERIAL_ARGS = frozenset({"serial", "container", "target"})


def _journal_entry(entry: Any):
    """Journal rings hold `(t, entry)` pairs; a bare entry is accepted too."""
    if isinstance(entry, (tuple, list)) and len(entry) == 2:
        return entry[1]
    return entry

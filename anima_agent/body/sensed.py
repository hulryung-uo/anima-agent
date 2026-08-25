"""SensedBody — the one place "what just happened" is remembered (POC-IMPL §5).

A `Body` answers "what is there now". It does not answer "is that bank box open",
"what is on my cursor", or "what was said while my last tool ran" — and those three
questions are where a bank trip actually goes wrong (§D3, §D4, §D6). None of them can
be derived from a single observation, so they are derived here, once, from the
*sequence* of them.

Two rules make that work, and both are absolute:

- **Every observe goes through `observe()` and every act through `act()`.** anima2's
  journal delta is consumed by whoever calls `observe()` first, so a tool polling the
  body directly would eat the lines another tool needed to read (§D6). The ring buffer
  below only holds what it was shown.
- **Only the loop thread calls them.** `snapshot()` and `record_action()` are the
  thread-safe half — the tool layer calls those from a worker thread and never touches
  the body.

Nothing here decides anything about the game. It records: what was seen, when, and
what state that implies about the interface. Whether an open bank box *matters* is the
model's problem.
"""

from __future__ import annotations

import copy
import re
import threading
from collections import deque
from typing import Any

from ..anima2 import obsview
from ..anima2.constants import (
    BACKPACK_LAYER,
    BANKBOX_LAYER,
    CORPSE_GRAPHIC,
)
from ..anima2.contract import Attack, Click, Observation, Walk, WalkTo
from ..anima2.geometry import chebyshev
from .protocols import ActionRecord, BankState, HeldItem, PopupState, SensedSnapshot

#: The journal ring. Long enough that a slow tool cannot lose a line the model has not
#: read yet, short enough that the report never has to scan a session's worth.
JOURNAL_MAX = 200

#: `[last actions]` shows five. More is noise; fewer loses the "what did I just try"
#: context that stops a model repeating a refused call (§6).
LAST_ACTIONS_MAX = 5

#: How far `look` will click a nameless mobile for its name. The shard sends no name
#: with `MobileIncoming` (§D15), so without this every stranger is `""`.
NAME_CLICK_RADIUS = 12

#: Observations in a row a serial may be absent before its cached name is dropped. One
#: missing frame is a normal update-range flicker; three is gone.
NAME_FORGET_AFTER = 3

#: How far back `pos_history` remembers. Only the last few entries are ever read (stall
#: detection, "have you moved since"), but a bounded deque costs nothing.
POS_HISTORY_MAX = 200

#: How many observations of HP the `[you]` line's `(-24 over 10s)` is drawn from
#: (PHASE1-IMPL §6). Twenty-five ticks is ten seconds at the shard's 400ms pump,
#: which is roughly one creature swing cycle plus the model's own round trip — long
#: enough to show a burst, short enough that it is still "just now".
HP_HISTORY_MAX = 25

#: How many 0x0B damage events are kept. The wire caps its own ring
#: (`anima_core::world::MAX_RECENT_DAMAGE`) and resends the WHOLE thing every poll,
#: so this side accumulates by `seq` and keeps a little more than one poll's worth —
#: enough for `[threats]` to say "hit you for 15, 12, 9 in the last 10s".
DAMAGE_HISTORY_MAX = 64

#: `Containers.cs:46-51`. The ONLY evidence that a bank box is open rather than merely
#: visible — matched on the text prefix, whoever the server addressed it to (§D4).
BANK_OPEN_PREFIX = "Bank container has"
_BANK_COUNT = re.compile(r"Bank container has (\d+) items")


def entry_text(entry: Any) -> str:
    """What a journal line says: the bridge's resolved `display` if it sent one.

    Patch 3 exists because anima2 dropped `display` and every localized line reached
    the brain as tab-separated argument soup (§D5). Reading it back in one place means
    nothing downstream has to remember which field to prefer.
    """
    return getattr(entry, "display", "") or getattr(entry, "text", "") or ""


def _totals_by_container(items: Any, graphic: int) -> dict[int | None, int]:
    """`{container: summed amount}` for one graphic — the unit a merge is visible in.

    A stack that merges into another loses its serial (`RoutedMockBody._merge_stacks`,
    and ServUO before it), so "did my gold arrive" can only be answered by a total.
    """
    totals: dict[int | None, int] = {}
    for item in items or ():
        if item.graphic == graphic:
            totals[item.container] = totals.get(item.container, 0) + item.amount
    return totals


class SensedBody:
    """A `Body` plus the memory a single observation cannot carry."""

    def __init__(self, body: Any, tick_s: float = 0.2) -> None:
        self.body = body
        #: The loop's period, in seconds. Activities convert their second-budgets to
        #: ticks through this, so one activity means the same thing at 0.2 (mock) and
        #: 0.4 (shard) — §4.
        self.tick_s = tick_s
        self._lock = threading.RLock()

        self.obs: Observation | None = None
        self.player_serial: int | None = None
        self.held: HeldItem | None = None
        self.bank = BankState()
        self.popup: PopupState | None = None
        self.names: dict[int, str] = {}

        self._journal: deque[tuple[int, Any]] = deque(maxlen=JOURNAL_MAX)
        self._seq = 0
        self._cursor = 0
        self._last_actions: deque[ActionRecord] = deque(maxlen=LAST_ACTIONS_MAX)
        self._pos_history: deque[tuple[int, int]] = deque(maxlen=POS_HISTORY_MAX)
        self._turn = 0
        #: Serials we have already clicked for a name. Once per episode: a click is a
        #: packet, and asking again every `look` would be chatter the shard notices.
        self._names_requested: set[int] = set()
        self._names_missing: dict[int, int] = {}
        #: Per-container totals of the held graphic, sampled the moment the lift was
        #: confirmed. The baseline release rules (b) and (c) are measured against.
        self._held_baseline: dict[int | None, int] = {}
        self._popup_pos: tuple[int, int] | None = None

        # --- Phase 1 (PHASE1-IMPL §3, §6) -------------------------------------
        #
        # Everything below answers a question one observation cannot: "how fast am I
        # losing HP", "who has hit me lately", "which corpse is MINE", "did the
        # bridge restart". The reflexes read all four and the report renders them;
        # neither computes any of it, which is the point of the class.

        #: Observations taken. The reflexes' budgets are counted in these, and so is
        #: `still_since` below — a body's own tick is not observable from here.
        self.observes = 0
        #: `body.connected` and `body.restart_count` as of the last observe. A
        #: `MockBody` is always connected and has no restart counter; a
        #: `ResilientIpcBody` has both, and `ReconnectReflex` watches them (§3.2).
        self.connected = True
        self.restart_count = 0
        #: `(observes, hits, hits_max)`, one per observation — §6's `[you]` delta.
        self._hp_history: deque[tuple[int, int, int]] = deque(maxlen=HP_HISTORY_MAX)
        #: Accumulated 0x0B events as `(observes, seq, serial, amount)`, deduped on
        #: `seq`. `serial` is who was HURT (`contract.DamageEvent`), not who swung.
        self._damage: deque[tuple[int, int, int, int]] = deque(maxlen=DAMAGE_HISTORY_MAX)
        #: Highest `seq` folded in. Reset on a reconnect: the bridge restarts its own
        #: counter, so a stale cursor would swallow every event of the new process.
        self._damage_seq = 0
        #: Serials we have sent an `Attack` at, ever. A corpse whose `corpse_of.killed`
        #: is in here is one we may claim (§6 `[corpses]`); WHETHER to loot it is the
        #: model's call. Never pruned — "I killed that" does not expire.
        self.attacked: set[int] = set()
        #: Corpses already reported through `kills`, so a link is counted once.
        self._claimed: set[int] = set()
        self.kills = 0
        #: Deaths counted from OBSERVATION (§5's `DeathWatcher` rule: never from the
        #: model's own account of itself).
        self.deaths = 0
        #: What `own_corpse_candidates` needs and death erases. Two layers on
        #: purpose: `_alive_*` is refreshed on every LIVING observation, and the
        #: `death_last_*` copy is taken once, on the edge into death, and then left
        #: alone. A single rolling copy would be overwritten by the first living
        #: observation AFTER the resurrection — the character is standing at the
        #: healer by then, and the corpse is twelve tiles behind it.
        self.death_last_alive_pos: tuple[int, int, int] | None = None
        self.death_last_alive_body = 0
        self.death_last_equipped: set[int] = set()
        self.death_last_pack_owned: set[int] = set()
        self._alive_pos: tuple[int, int, int] | None = None
        self._alive_body = 0
        self._alive_equipped: set[int] = set()
        self._alive_pack_owned: set[int] = set()
        #: Observation index of the last death and of coming back, for `[day]`.
        self.died_at: int | None = None
        self.alive_at: int | None = None
        self._was_dead = False
        #: First observation the current tile was seen on, and the last one on which
        #: anything issued a `Walk`/`WalkTo`. `StuckReflex` is the pair of them: a
        #: walk was ordered and the tile has not changed since (§3.2).
        self.still_since = 0
        self.last_walk_at: int | None = None
        #: Who is driving the body right now — `None` for the model's own tools, the
        #: reflex's own phrase while a reflex holds it. `act` writes it into
        #: `bank.closed_reason` so the report cannot tell the model "you walked" about
        #: a step the model did not take (C28).
        self.actor: str | None = None

    # --- the two body paths (loop thread only) ---------------------------------

    def observe(self) -> Observation:
        """The only `observe`. Returns a detached copy; also updates every sensed field.

        The copy is not defensive politeness: `MockBody` hands back the very
        `ItemView` objects its world is made of and rewrites their `distance` on the
        next call, so a snapshot that kept the originals would silently change under
        whoever was reading it.
        """
        obs = copy.deepcopy(self.body.observe())
        with self._lock:
            self._ingest(obs)
        return obs

    def act(self, action: Any, *, by: str | None = None) -> None:
        """The only `act`. A `Walk` or `WalkTo` closes the bank box on the way out.

        Marked here rather than after the fact because ServUO closes the box inside
        `Mobile.Move` — before the step is accepted or refused — so the trigger is
        *sending* the walk, not arriving anywhere (§D4).

        `by` (defaulting to `self.actor`, which the loop sets while a reflex holds the
        body) names WHO walked, so `closed_reason` reads `walked (survive fled)` and
        the report does not tell the model it closed a box it never touched — C28. An
        `Attack` is remembered too: corpse ownership is "I hit it and it died", and
        the half of that only this side can see is the hitting.
        """
        actor = self.actor if by is None else by
        if isinstance(action, (Walk, WalkTo)):
            with self._lock:
                # Past tense on purpose: the report renders this as
                # "visible but CLOSED since you {closed_reason}" (§6).
                self.bank.closed_reason = "walked" if actor is None else f"walked ({actor})"
                self.last_walk_at = self.observes
        elif isinstance(action, Attack):
            with self._lock:
                self.attacked.add(action.serial)
        self.body.act(action)

    def cancel_route(self) -> None:
        """Drop any in-flight `WalkTo`. Loop thread only.

        The mock offers `cancel_route()`; the shard has no cancel verb, so the
        equivalent is routing to the tile we are already standing on (§4).
        """
        cancel = getattr(self.body, "cancel_route", None)
        if callable(cancel):
            cancel()
            return
        if self.obs is not None:
            pos = self.obs.player.pos
            self.act(WalkTo(x=pos.x, y=pos.y))

    def request_names(self) -> list[int]:
        """Click nearby nameless mobiles for their names. Returns who was clicked.

        `look`'s one side effect, and the reason it has one: on this shard a mobile
        arrives with an empty name and stays that way until something asks (§D15), so
        a report without this calls the banker `""`. Once per serial per episode.
        """
        clicked: list[int] = []
        with self._lock:
            obs = self.obs
            if obs is None:
                return clicked
            ppos = obs.player.pos
            targets = [
                m.serial for m in obs.mobiles
                if not (m.name or "").strip()
                and m.serial not in self._names_requested
                and m.serial not in self.names
                and chebyshev(ppos, m.pos) <= NAME_CLICK_RADIUS
            ]
            self._names_requested.update(targets)
        for serial in targets:
            self.act(Click(serial=serial))
            clicked.append(serial)
        return clicked

    def close(self) -> None:
        close = getattr(self.body, "close", None)
        if callable(close):
            close()

    # --- thread-safe readers ----------------------------------------------------

    def snapshot(self) -> SensedSnapshot:
        """An immutable copy of everything the report and the tools may read.

        `journal` is the slice since the cursor — the `[journal since your last tool
        result]` section — because that is the only journal question anybody asks. The
        whole ring is available through `journal_all()` for anything that needs it.
        """
        with self._lock:
            return SensedSnapshot(
                obs=self.obs,
                held=self.held,
                bank=copy.copy(self.bank),
                journal=tuple(e for e in self._journal if e[0] > self._cursor),
                last_actions=tuple(self._last_actions),
                names=dict(self.names),
                terrain=getattr(self.obs, "terrain", None),
                pos_history=tuple(self._pos_history),
                player_serial=self.player_serial,
                popup=copy.copy(self.popup) if self.popup is not None else None,
                hp_history=tuple(self._hp_history),
                damage=tuple(self._damage),
                attacked=frozenset(self.attacked),
                reflexes=(),
            )

    def journal_all(self) -> tuple[tuple[int, Any], ...]:
        with self._lock:
            return tuple(self._journal)

    def journal_since(self, cursor: int) -> tuple[tuple[int, Any], ...]:
        with self._lock:
            return tuple(e for e in self._journal if e[0] > cursor)

    @property
    def cursor(self) -> int:
        with self._lock:
            return self._cursor

    def advance_cursor(self) -> int:
        """Mark everything seen so far as read. Call AFTER the report is rendered.

        Every tool result advances it (§5), so each report shows exactly the lines that
        arrived since the model last looked — no repeats, and nothing swallowed.
        """
        with self._lock:
            self._cursor = self._seq
            return self._cursor

    @property
    def turn(self) -> int:
        """Tool calls recorded so far. `[bank box] ... opened N actions ago` counts in
        these, not in ticks — the model thinks in tool calls."""
        with self._lock:
            return self._turn

    def record_action(
        self,
        tool: str,
        args: dict,
        outcome_kind: str | None,
        text: str | None,
        tool_call_idx: int,
    ) -> ActionRecord:
        """Add one line to `[last actions]`. Called by the tool layer, not by `act`.

        Deliberately per TOOL and not per Action (§5's table says "도구마다"): a single
        `walk_to` sends dozens of `Walk`s, and five slots of those would push out the
        one line that explains what the model actually tried.
        """
        record = ActionRecord(
            tool=tool, args=dict(args), outcome_kind=outcome_kind,
            text=text, tool_call_idx=tool_call_idx)
        with self._lock:
            self._last_actions.append(record)
            self._turn += 1
        return record

    # --- ingestion --------------------------------------------------------------

    def _ingest(self, obs: Observation) -> None:
        self.obs = obs
        self.player_serial = obs.player.serial
        self.observes += 1
        pos = (obs.player.pos.x, obs.player.pos.y)
        moved = bool(self._pos_history) and self._pos_history[-1] != pos
        self._pos_history.append(pos)
        if moved or len(self._pos_history) == 1:
            self.still_since = self.observes

        self._ingest_journal(obs)
        self._ingest_names(obs)
        self._ingest_held(obs)
        self._ingest_bank(obs)
        self._ingest_popup(obs, moved)
        self._ingest_link(obs)
        self._ingest_vitals(obs)
        self._ingest_damage(obs)
        self._ingest_death(obs)
        self._ingest_kills(obs)

    def _ingest_journal(self, obs: Observation) -> None:
        for entry in obs.new_journal or ():
            if self._is_name_label(entry):
                # The reply to our own `Click`: a line whose entire content is the
                # name we asked for. It is an answer to the report, not something
                # that happened, so it feeds `names` and leaves the journal alone.
                self.names[entry.serial] = entry.name
                continue
            self._seq += 1
            self._journal.append((self._seq, entry))

    def _is_name_label(self, entry: Any) -> bool:
        name = (getattr(entry, "name", "") or "").strip()
        return bool(
            name
            and entry.serial in self._names_requested
            and entry_text(entry).strip() == name
        )

    def _ingest_names(self, obs: Observation) -> None:
        seen = set()
        for mobile in obs.mobiles:
            seen.add(mobile.serial)
            if (mobile.name or "").strip():
                self.names[mobile.serial] = mobile.name
            self._names_missing[mobile.serial] = 0
        for serial in list(self.names):
            if serial in seen:
                continue
            missed = self._names_missing.get(serial, 0) + 1
            self._names_missing[serial] = missed
            if missed >= NAME_FORGET_AFTER:
                # Gone for three frames running: forget the name rather than let the
                # report keep describing somebody who has left.
                self.names.pop(serial, None)
                self._names_missing.pop(serial, None)
                self._names_requested.discard(serial)

    def _ingest_held(self, obs: Observation) -> None:
        """Resolve the cursor against what is now visible — §5's rules (a), (b), (c).

        The cursor is invisible: ServUO internalizes a lifted item and the mock pops it
        out of `items`, so "where is my gold" has no direct answer and must be inferred
        from what came back (§D3). All three rules exist because a stack that merges
        never comes back under its own serial.
        """
        held = self.held
        if held is None:
            return
        by_serial = {i.serial: i for i in obs.items}
        if held.serial in by_serial:
            self.held = None                                   # (a) it reappeared
            self._held_baseline = {}
            return
        totals = _totals_by_container(obs.items, held.graphic)
        for container, total in totals.items():
            if container == held.from_container:
                continue
            if total - self._held_baseline.get(container, 0) >= held.amount:
                self.held = None                               # (b) it merged, there
                self._held_baseline = {}
                return
        origin = totals.get(held.from_container, 0)
        if origin - self._held_baseline.get(held.from_container, 0) >= held.amount:
            self.held = None                                   # (c) it came back
            self._held_baseline = {}

    def note_lift(self, item: Any) -> HeldItem:
        """Record a confirmed lift. Called by `PickUpActivity` once the serial is gone.

        The origin is kept because a bounce is only recognisable against it, and the
        per-container baseline because a merge is only recognisable against totals.
        """
        held = HeldItem(
            serial=item.serial, graphic=item.graphic, amount=item.amount,
            from_container=item.container, from_pos=item.pos)
        with self._lock:
            self.held = held
            items = self.obs.items if self.obs is not None else ()
            self._held_baseline = _totals_by_container(items, held.graphic)
        return held

    def _ingest_bank(self, obs: Observation) -> None:
        # Which serial the box IS can be read straight off the observation; whether it
        # is OPEN cannot. Keeping the two apart is the whole of §D4: an item worn at
        # BANKBOX_LAYER stays visible long after the box shut.
        box = obsview.bank_serial(obs)
        if box is not None:
            self.bank.box_serial = box
        for _, entry in self._journal_tail(obs):
            text = entry_text(entry)
            if not text.startswith(BANK_OPEN_PREFIX):
                continue
            self.bank.opened_turn = self._turn
            self.bank.closed_reason = None
            match = _BANK_COUNT.search(text)
            self.bank.item_count = int(match.group(1)) if match else None
            if self.bank.box_serial is None:
                self.bank.box_serial = box

    def _journal_tail(self, obs: Observation) -> list[tuple[int, Any]]:
        """The entries this observation just added — `_ingest_journal` ran first."""
        count = len(obs.new_journal or ())
        return list(self._journal)[-count:] if count else []

    def _ingest_popup(self, obs: Observation, moved: bool) -> None:
        menu = obs.popup
        if menu is None:
            self.popup = None
            self._popup_pos = None
            return
        pos = (obs.player.pos.x, obs.player.pos.y)
        if self.popup is None or self.popup.menu.serial != menu.serial:
            target = next((m for m in obs.mobiles if m.serial == menu.serial), None)
            if target is None:
                target = next((i for i in obs.items if i.serial == menu.serial), None)
            dist = chebyshev(obs.player.pos, target.pos) if target is not None else -1
            self.popup = PopupState(
                menu=menu, fetched_at_dist=dist, fetched_turn=self._turn, stale=False)
            self._popup_pos = pos
            return
        self.popup.menu = menu
        if moved or (self._popup_pos is not None and self._popup_pos != pos):
            # ServUO fixed each entry's Disabled flag when it serialised the packet, so
            # a menu fetched somewhere else describes a range check that no longer
            # holds. Saying so beats letting a click fail silently (§D16).
            self.popup.stale = True


    # --- Phase 1 ingestion (PHASE1-IMPL §3, §6) --------------------------------

    def _ingest_link(self, obs: Observation) -> None:
        """Whether the bridge is up, and how many times it has been replaced.

        Read off the BODY rather than the observation because an observation cannot
        say it: a `ResilientIpcBody` that has just respawned its subprocess hands back
        a perfectly well-formed snapshot of a world it has only just re-entered
        (`ipc_body.py:640,790`). `ReconnectReflex` is the only reader (§3.2).
        """
        self.connected = bool(getattr(self.body, "connected", True))
        self.restart_count = int(getattr(self.body, "restart_count", 0) or 0)

    def _ingest_vitals(self, obs: Observation) -> None:
        self._hp_history.append((self.observes, obs.player.hits, obs.player.hits_max))

    def _ingest_damage(self, obs: Observation) -> None:
        """Fold the 0x0B ring in, deduped on `seq`.

        The wire sends the WHOLE capped buffer every poll rather than a delta
        (`contract.DamageEvent`), so without the cursor every observation would
        re-report the same three hits and `[threats]` would read "hit you for 15, 15,
        15, 12, 12, 12". The cursor is monotonic within one bridge process and starts
        over when the process does, which is why `reset_damage_cursor` exists.
        """
        for event in obs.recent_damage or ():
            if event.seq <= self._damage_seq:
                continue
            self._damage_seq = event.seq
            self._damage.append((self.observes, event.seq, event.serial, event.amount))

    def _ingest_death(self, obs: Observation) -> None:
        """Count deaths off the observation, and keep what a corpse is identified by.

        The four `death_last_*` fields are refreshed on every LIVING observation and
        left frozen the moment we die, because that is the only moment they can be
        read: a ghost's observation shows no worn items and no pack (§3.2). anima2
        kept them on `ctx.memory`; here they belong to the thing that watches.
        """
        player = obs.player
        dead = bool(player.dead or (player.hits_max > 0 and player.hits <= 0))
        if not dead:
            self._alive_pos = (player.pos.x, player.pos.y, player.pos.z)
            self._alive_body = player.body
            self._alive_equipped = {
                i.serial for i in obs.items
                if i.container == player.serial
                and i.layer not in (BACKPACK_LAYER, BANKBOX_LAYER)
            }
            pack = obsview.pack_serial(obs)
            self._alive_pack_owned = (
                {i.serial for i in obs.items if i.container == pack}
                if pack is not None else set())
        if dead and not self._was_dead:
            self.deaths += 1
            self.died_at = self.observes
            # Frozen here and not touched again until the next death.
            self.death_last_alive_pos = self._alive_pos
            self.death_last_alive_body = self._alive_body
            self.death_last_equipped = set(self._alive_equipped)
            self.death_last_pack_owned = set(self._alive_pack_owned)
        elif self._was_dead and not dead:
            self.alive_at = self.observes
        self._was_dead = dead

    def _ingest_kills(self, obs: Observation) -> None:
        """A kill is a `corpse_of` link naming something we sent an `Attack` at.

        Counted here and not in the report because a link is only visible while the
        corpse is: it decays, and a day's kill count must survive that. Nothing about
        this decides whether to LOOT the corpse — the report shows the ownership and
        the model chooses (§1.1's hunt row).
        """
        for link in obs.corpse_of or ():
            if link.corpse in self._claimed or link.killed not in self.attacked:
                continue
            self._claimed.add(link.corpse)
            self.kills += 1

    # --- Phase 1 readers and resets --------------------------------------------

    @property
    def seq(self) -> int:
        """The newest journal sequence number — the cursor a reflex reads FROM.

        A reflex watching for a bandage's result line cannot use `advance_cursor`:
        that one belongs to the model and moving it would swallow lines the report
        owes it (§5). It takes this instead and calls `journal_since` with it.
        """
        with self._lock:
            return self._seq

    def hp_fraction(self) -> float | None:
        """`hits / hits_max`, or `None` when the observation cannot say.

        One implementation, so that the reflex that acts on it and the report that
        renders it cannot disagree about what "40%" means (§1.2(b)).
        """
        obs = self.obs
        if obs is None or obs.player.hits_max <= 0:
            return None
        return obs.player.hits / obs.player.hits_max

    def hp_delta(self, over: int = HP_HISTORY_MAX) -> tuple[int, int] | None:
        """`(delta, observations)` — how much HP moved across the ring, and over how
        many observations. `None` until there are two samples to compare."""
        with self._lock:
            history = list(self._hp_history)[-max(2, over):]
        if len(history) < 2:
            return None
        return history[-1][1] - history[0][1], history[-1][0] - history[0][0]

    def damage_since(self, observes_ago: int) -> tuple[tuple[int, int, int, int], ...]:
        """Damage events from the last `observes_ago` observations, oldest first."""
        floor = self.observes - observes_ago
        with self._lock:
            return tuple(e for e in self._damage if e[0] > floor)

    def corpse_is_mine(self, corpse_serial: int) -> bool:
        """Did something we attacked die into this corpse? Display only (§6)."""
        obs = self.obs
        if obs is None:
            return False
        return any(link.corpse == corpse_serial and link.killed in self.attacked
                   for link in obs.corpse_of or ())

    def own_corpses(self) -> list[Any]:
        """Corpses in view that we killed, nearest first. The report's `[corpses]`."""
        obs = self.obs
        if obs is None:
            return []
        return [i for i in obs.items
                if i.graphic == CORPSE_GRAPHIC and self.corpse_is_mine(i.serial)]

    def reset_damage_cursor(self) -> None:
        """Start the 0x0B `seq` cursor over. Only a reconnect may call this (§3.2)."""
        with self._lock:
            self._damage_seq = 0

    def invalidate_after_reconnect(self, reason: str = "reconnected") -> None:
        """Forget everything the RECONNECT invalidated, and nothing else (§3.2).

        The server emptied our cursor and shut our bank box while we were away, and
        the bridge's damage `seq` started over. Names are kept on purpose — who a
        mobile is, is a fact about the world and not about the connection — and so is
        `attacked`, because "I killed that" outlives a socket.

        Without this the model calls `drop_into` with an empty cursor and reads an
        `[in hand]` line describing an item the server dropped at its feet (C15).
        """
        with self._lock:
            self.held = None
            self._held_baseline = {}
            self.popup = None
            self._popup_pos = None
            self.bank.opened_turn = None
            self.bank.closed_reason = reason
            self._damage_seq = 0


def bank_is_open(bank: BankState) -> bool:
    """Open means: a box, a confirmation line, and no walk since. All three."""
    return (bank.box_serial is not None
            and bank.opened_turn is not None
            and bank.closed_reason is None)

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
from ..anima2.contract import Click, Observation, Walk, WalkTo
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

    def act(self, action: Any) -> None:
        """The only `act`. A `Walk` or `WalkTo` closes the bank box on the way out.

        Marked here rather than after the fact because ServUO closes the box inside
        `Mobile.Move` — before the step is accepted or refused — so the trigger is
        *sending* the walk, not arriving anywhere (§D4).
        """
        if isinstance(action, (Walk, WalkTo)):
            with self._lock:
                # Past tense on purpose: the report renders this as
                # "visible but CLOSED since you {closed_reason}" (§6).
                self.bank.closed_reason = "walked"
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
        pos = (obs.player.pos.x, obs.player.pos.y)
        moved = bool(self._pos_history) and self._pos_history[-1] != pos
        self._pos_history.append(pos)

        self._ingest_journal(obs)
        self._ingest_names(obs)
        self._ingest_held(obs)
        self._ingest_bank(obs)
        self._ingest_popup(obs, moved)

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


def bank_is_open(bank: BankState) -> bool:
    """Open means: a box, a confirmation line, and no walk since. All three."""
    return (bank.box_serial is not None
            and bank.opened_turn is not None
            and bank.closed_reason is None)

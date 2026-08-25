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
"""

from __future__ import annotations

from typing import Any

from ..anima2 import cliloc, obsview
from ..anima2.geometry import chebyshev
from ..body.protocols import SensedSnapshot
from . import terrain as terrain_mod
from .labels import cliloc_name, direction_name, graphic_name, layer_name, notoriety_name

#: §6's list caps. They exist so a bank full of a hundred items cannot push the map and the
#: journal out of the model's attention; every truncation says how much it hid.
MOBILE_CAP = 8
GROUND_CAP = 10
CONTAINER_CAP = 12
JOURNAL_CAP = 12
ACTION_CAP = 5
#: How many "this is gone" lines a section may add. Deltas must not grow the report.
GONE_CAP = 3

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


class SituationReport:
    """Renders a `SensedSnapshot` as the block of text every tool result ends with."""

    @staticmethod
    def render(snapshot: SensedSnapshot, *, prev: SensedSnapshot | None = None) -> str:
        return _Render(snapshot, prev).text()


def render(snapshot: SensedSnapshot, *, prev: SensedSnapshot | None = None) -> str:
    """Module-level alias for `SituationReport.render`."""
    return SituationReport.render(snapshot, prev=prev)


class _Render:
    """One render. Holds the derived indexes so each section can stay short."""

    def __init__(self, snap: SensedSnapshot, prev: SensedSnapshot | None):
        self.snap = snap
        self.prev = prev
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

    # --- entry point -------------------------------------------------------------

    def text(self) -> str:
        lines: list[str] = []
        lines += self.you()
        lines += self.in_hand()
        lines += self.nearby_mobiles()
        lines += self.backpack()
        lines += self.worn()
        lines += self.bank_box()
        lines += self.ground()
        lines += self.other()
        lines += self.open_ui()
        lines += self.map_block()
        lines += self.journal()
        lines += self.last_actions()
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
        p = self.player
        if p is None:
            return ["[you] (no observation yet)"]
        bits = [f"[you] {p.name or '(unnamed)'} ({_hex(p.serial)})", f"hp {p.hits}/{p.hits_max}"]
        if p.mana_max:
            bits.append(f"mana {p.mana}/{p.mana_max}")
        bits.append(f"stam {p.stam}/{p.stam_max}")
        bits.append(f"pos ({p.pos.x},{p.pos.y}) facing {direction_name(p.direction)}")
        bits.append(f"weight {p.weight}")
        if p.poisoned:
            bits.append("POISONED")
        if p.dead:
            bits.append("DEAD")
        return ["  ".join(bits)]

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
            name = self.snap.names.get(mobile.serial) or mobile.name or "(no name yet — call look)"
            lead = "+ " if self.prev and mobile.serial not in self.prev_mobiles else "  "
            lines.append(
                f'{lead}{_hex(mobile.serial)} "{name}"  at ({mobile.pos.x},{mobile.pos.y})'
                f"  dist {self.dist(mobile.pos)}  {notoriety_name(mobile.notoriety)}"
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
            return [f"[bank box] {_hex(serial)} visible but never opened (a banker has to open it)"]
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
        loose = []
        for item in self.items:
            top, terminal = self.top_of(item)
            if terminal is not None or top.serial != item.serial:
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

"""The walkability window as ASCII — the only way the model can see a wall (POC-IMPL §D20).

`Observation.terrain` (vendoring patch 4) arrives as the bridge sends it::

    {"origin": [ox, oy], "radius": r, "side": 2r+1,
     "walk": "..#..", "z": [...], "doors": [[index, serial], ...]}

with tile ``(x, y)`` at index ``(y - oy) * side + (x - ox)`` and ``'#'`` meaning not
walkable. **`origin` is the TOP-LEFT CORNER**, not the centre: `anima-core`'s
`TerrainView` documents it as "the player minus `radius` on both axes, clamped at the
map origin", and the clamp is why it cannot be assumed to be the player at all — near a
map edge the window stops moving and the player sits off-centre inside it. `RoutedMockBody._terrain()` synthesises exactly that dict, so one renderer
serves both bodies and the map the model reads offline is the map it reads live.

Two things are drawn *over* the terrain rather than read from it: the player (`@`, always
the centre tile) and nearby mobiles (a letter). A mobile's tile is already `#` in the mock
and may or may not be on the shard (`Mobile.CheckShove`), so the letter is what tells the
model *why* a tile is occupied.

`None` terrain is a real state — the bridge has no map data loaded, or nobody asked for a
window — and it renders as a line that says so. "No terrain" is not "no walls".
"""

from __future__ import annotations

from typing import Any

#: The radius the tools request and the report draws (`IpcBody.observe(terrain_radius=6)`).
#: A bridge that hands back a larger window is cropped to this; a smaller one leaves `?`.
DEFAULT_RADIUS = 6

#: The alphabet. `~` only appears when the terrain dict actually distinguishes water (see
#: `render_map`); `?` marks tiles the window does not cover.
YOU = "@"
BLOCKED = "#"
OPEN = "."
WATER = "~"
UNKNOWN = "?"

#: Letters a mobile may be drawn with, when its name gives no usable initial or that
#: initial is taken. The reserved glyphs above are not in it.
_LETTER_POOL = "BCDFGHJKLMNOPQRSTUVXYZ"


def _origin(terrain: dict) -> tuple[int, int]:
    ox, oy = terrain.get("origin", (0, 0))
    return int(ox), int(oy)


def tile_char(terrain: dict | None, x: int, y: int) -> str | None:
    """The raw terrain glyph at ``(x, y)``, or `None` if the window does not cover it.

    `None` is the honest answer for "outside the window" and callers must not read it as
    walkable: `walk_to` refusing to describe a wall it cannot see is correct behaviour.
    """
    if not terrain:
        return None
    walk = terrain.get("walk") or ""
    radius = int(terrain.get("radius", DEFAULT_RADIUS))
    side = int(terrain.get("side", 2 * radius + 1))
    ox, oy = _origin(terrain)
    cx, cy = x - ox, y - oy
    if not (0 <= cx < side and 0 <= cy < side):
        return None
    idx = cy * side + cx
    if idx >= len(walk):
        return None
    ch = walk[idx]
    return ch if ch in (BLOCKED, OPEN, WATER) else OPEN


def is_blocked(terrain: dict | None, x: int, y: int) -> bool | None:
    """Whether ``(x, y)`` cannot be walked into. `None` when the window does not cover it."""
    ch = tile_char(terrain, x, y)
    return None if ch is None else ch == BLOCKED


def _mobile_letters(mobiles) -> dict[int, str]:
    """A stable letter per mobile: its name's initial when that is free, else a pool letter.

    Stable within one render only — the legend is right there on the same line, so a letter
    never has to mean the same thing twice.
    """
    letters: dict[int, str] = {}
    used: set[str] = set()
    for mobile in mobiles:
        initial = ""
        for ch in getattr(mobile, "name", "") or "":
            if ch.isalpha():
                initial = ch.upper()
                break
        if initial and initial in _LETTER_POOL and initial not in used:
            letters[mobile.serial] = initial
            used.add(initial)
    for mobile in mobiles:
        if mobile.serial in letters:
            continue
        free = next((c for c in _LETTER_POOL if c not in used), "*")
        letters[mobile.serial] = free
        used.add(free)
    return letters


def render_map(
    terrain: dict | None,
    player_pos: Any,
    mobiles=(),
    radius: int = DEFAULT_RADIUS,
) -> str:
    """The report's `[map r=6]` block: a legend line, then `2*radius+1` indented rows.

    `player_pos` is anything with `.x`/`.y` (a `Position`) or an `(x, y)` pair; `mobiles`
    is the observation's mobiles — only those inside the window are drawn, and only those
    get a legend entry, so the legend never names something the model cannot see.

    Water is drawn **only** if the terrain dict distinguishes it (a `~` in `walk`, or a
    `water` list of indices). The bridge does not send that today, and inventing it from
    `z` would be a guess dressed up as an observation.
    """
    px, py = _pos(player_pos)
    if not terrain:
        return "[map] not available (no terrain in this observation — the bridge has no map data)"

    water_idx = set(terrain.get("water") or ())
    side = int(terrain.get("side", 2 * int(terrain.get("radius", radius)) + 1))
    ox, oy = _origin(terrain)

    in_window = [m for m in mobiles
                 if abs(m.pos.x - px) <= radius and abs(m.pos.y - py) <= radius
                 and (m.pos.x, m.pos.y) != (px, py)]
    letters = _mobile_letters(in_window)
    at_tile = {(m.pos.x, m.pos.y): letters[m.serial] for m in in_window}

    rows: list[str] = []
    saw_water = saw_unknown = False
    for y in range(py - radius, py + radius + 1):
        row = []
        for x in range(px - radius, px + radius + 1):
            if (x, y) == (px, py):
                row.append(YOU)
                continue
            if (x, y) in at_tile:
                row.append(at_tile[(x, y)])
                continue
            idx = (y - oy) * side + (x - ox)
            ch = tile_char(terrain, x, y)
            if ch is None:
                saw_unknown = True
                row.append(UNKNOWN)
                continue
            if idx in water_idx:
                ch = WATER
            saw_water = saw_water or ch == WATER
            row.append(ch)
        rows.append("  " + "".join(row))

    legend = [f"{YOU}=you", f"{BLOCKED}=blocked", f"{OPEN}=open"]
    legend += [f"{letters[m.serial]}=0x{m.serial:X}" for m in in_window]
    if saw_water:
        legend.append(f"{WATER}=water")
    if saw_unknown:
        legend.append(f"{UNKNOWN}=outside the window")
    return "\n".join([f"[map r={radius}] ({'  '.join(legend)})", *rows])


def describe_blocked_run(terrain: dict | None, tile: tuple[int, int]) -> str:
    """One phrase naming the wall a blocked tile belongs to: `wall runs (105,98)–(105,106)`.

    This is what turns a `walk_to` refusal from "you can't go there" into something a model
    can route around: the extent of the obstacle, in the same coordinates it walks in. The
    run is measured along whichever axis is longer, and if it reaches the edge of the window
    the phrase says so rather than implying the wall ends where our sight does.

    Returns `""` when the tile is not blocked or lies outside the window — the caller has
    nothing to say about a wall that is not there.
    """
    x, y = tile
    if not is_blocked(terrain, x, y):
        return ""

    def run(dx: int, dy: int) -> tuple[tuple[int, int], tuple[int, int], bool]:
        lo = hi = (x, y)
        clipped = False
        for sx, sy in ((-dx, -dy), (dx, dy)):
            cx, cy = x, y
            while True:
                nx, ny = cx + sx, cy + sy
                blocked = is_blocked(terrain, nx, ny)
                if blocked is None:
                    clipped = True
                    break
                if not blocked:
                    break
                cx, cy = nx, ny
            if (sx, sy) == (-dx, -dy):
                lo = (cx, cy)
            else:
                hi = (cx, cy)
        return lo, hi, clipped

    v_lo, v_hi, v_clip = run(0, 1)
    h_lo, h_hi, h_clip = run(1, 0)
    v_len = v_hi[1] - v_lo[1] + 1
    h_len = h_hi[0] - h_lo[0] + 1
    lo, hi, clipped = (v_lo, v_hi, v_clip) if v_len >= h_len else (h_lo, h_hi, h_clip)

    if lo == hi:
        return f"a single blocked tile at ({x},{y})"
    tail = " and continues past the edge of the map" if clipped else ""
    return f"wall runs ({lo[0]},{lo[1]})–({hi[0]},{hi[1]}){tail}"


def _pos(pos: Any) -> tuple[int, int]:
    if hasattr(pos, "x"):
        return int(pos.x), int(pos.y)
    x, y = pos
    return int(x), int(y)

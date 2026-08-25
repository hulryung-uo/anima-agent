"""`terrain.origin` is the window's TOP-LEFT corner — the Day 4 regression.

The bug this file exists for: POC-IMPL §3 wrote the index as
`(y - oy + r) * side + (x - ox + r)`, and `anima-core`'s `TerrainView` says

    origin: World tile of the top-left corner (the player minus `radius` on both
            axes, clamped at the map origin)
    tile (x, y) is at index (y - origin.1) * side + (x - origin.0)

so the `+ r` double-counts. Every map the model read on the shard was offset by six
tiles in both axes: walls where there was floor, `?` where there was a corridor.

It survived 411 offline tests and three clean scenario-M runs because **the mock made
the same mistake**: `RoutedMockBody._terrain()` sent the player's own tile as `origin`,
which is exactly the value the buggy reader expected. Two wrongs agreeing is not a test,
and that is the lesson worth keeping.

So these tests never build a window from a body. They build one by hand, with an origin
that is deliberately **not** the player's tile — the clamped-at-a-map-edge case, which
is real and which no centre-assuming reader can survive — and check every reader the
model's map passes through against it.
"""

from __future__ import annotations

from anima_agent.anima2.contract import MobileView, Observation, PlayerView, Position
from anima_agent.anima2.mock_ext import TERRAIN_RADIUS, RoutedMockBody
from anima_agent.body import activities as act
from anima_agent.obs import terrain as tmod

#: A 5x5 window (radius 2) whose top-left corner is (10, 20), so its centre is (12, 22).
#: Every coordinate below is stated in world tiles and none of them equals the radius,
#: which is what makes a `+ radius` reader fail here and pass against a window whose
#: origin happens to be the player.
OFFSET_WINDOW = {
    "origin": [10, 20],
    "radius": 2,
    "side": 5,
    #  x:      10   11   12   13   14
    "walk": ("....."   # y=20
             ".#..."   # y=21   -> (11,21) blocked
             "....."   # y=22
             "...#."   # y=23   -> (13,23) blocked
             "....#"), # y=24   -> (14,24) blocked
    "z": [0] * 25,
    "doors": [],
}

#: The window's own centre. `render_map` draws a PLAYER-centred view, so this is the
#: player position for which the drawn square and the window coincide exactly.
CENTRE = (12, 22)


def test_the_wire_contract_indexes_from_the_corner_with_no_radius():
    """The formula, stated once, checked against every tile of a hand-built window."""
    ox, oy = OFFSET_WINDOW["origin"]
    side, walk = OFFSET_WINDOW["side"], OFFSET_WINDOW["walk"]
    blocked = {(11, 21), (13, 23), (14, 24)}
    for y in range(oy, oy + side):
        for x in range(ox, ox + side):
            expected = "#" if (x, y) in blocked else "."
            assert walk[(y - oy) * side + (x - ox)] == expected, (x, y)


def test_terrain_blocked_reads_the_corner_not_the_centre():
    """`walk_to`'s blocked line and its wall run are drawn from this."""
    assert act.terrain_blocked(OFFSET_WINDOW, 11, 21) is True
    assert act.terrain_blocked(OFFSET_WINDOW, 13, 23) is True
    assert act.terrain_blocked(OFFSET_WINDOW, 12, 22) is False
    assert act.terrain_blocked(OFFSET_WINDOW, 10, 20) is False
    assert act.terrain_blocked(OFFSET_WINDOW, 14, 20) is False
    # Outside the window is `None` — "I cannot see that tile" is not "walkable".
    assert act.terrain_blocked(OFFSET_WINDOW, 9, 20) is None
    assert act.terrain_blocked(OFFSET_WINDOW, 15, 24) is None
    assert act.terrain_blocked(OFFSET_WINDOW, 10, 25) is None


def test_the_renderer_reads_the_corner_not_the_centre():
    """The one that actually reaches the model. Six tiles of offset here is the
    difference between a corridor and a wall."""
    assert tmod.tile_char(OFFSET_WINDOW, 11, 21) == "#"
    assert tmod.tile_char(OFFSET_WINDOW, 14, 24) == "#"
    assert tmod.tile_char(OFFSET_WINDOW, 12, 22) == "."
    assert tmod.is_blocked(OFFSET_WINDOW, 13, 23) is True
    assert tmod.tile_char(OFFSET_WINDOW, 99, 99) is None


def test_a_rendered_map_puts_the_walls_where_the_window_says():
    """The one that actually reaches the model: six tiles of offset here is the
    difference between "there is a corridor north" and "there is a wall"."""
    player = PlayerView(serial=0x1, name="Anima", pos=Position(*CENTRE, 0))
    text = tmod.render_map(OFFSET_WINDOW, CENTRE, [], radius=2)
    rows = [line.strip() for line in text.splitlines()[1:]]
    assert rows == [".....", ".#...", "..@..", "...#.", "....#"]
    assert (player.pos.x, player.pos.y) == CENTRE


def test_a_mobile_is_drawn_over_the_terrain_at_its_own_tile():
    mobile = MobileView(serial=0x2001, name="Bertram the banker",
                        pos=Position(13, 20, 0), body=0x190, notoriety=7,
                        hits=100, hits_max=100, distance=2)
    text = tmod.render_map(OFFSET_WINDOW, CENTRE, [mobile], radius=2)
    rows = [line.strip() for line in text.splitlines()[1:]]
    assert rows[0] == "...B."


def test_a_window_that_does_not_cover_the_view_says_so_rather_than_guessing():
    """A window clamped at a map edge leaves the player off-centre, so part of the
    player-centred view has no data. `?` is the honest glyph for that; drawing `.` would
    be inventing walkable ground, which is exactly the class of lie §D20 exists to stop.
    """
    text = tmod.render_map(OFFSET_WINDOW, (11, 21), [], radius=2)
    rows = [line.strip() for line in text.splitlines()[1:]]
    assert rows[0] == "?????", "y=19 is north of the window"
    assert all(row[0] == "?" for row in rows), "x=9 is west of it"
    assert rows[2][2] == "@", "and the player is still drawn at the centre"


# --- the mock has to send what the bridge sends -------------------------------------


def test_the_mock_sends_the_corner_too():
    """The half that made the bug invisible. If this ever goes back to sending the
    player's tile, the offline suite stops being evidence about the shard."""
    body = RoutedMockBody()
    body.player.pos = Position(100, 200, 0)
    terrain = body.observe().terrain
    assert terrain["origin"] == [100 - TERRAIN_RADIUS, 200 - TERRAIN_RADIUS]
    assert terrain["radius"] == TERRAIN_RADIUS
    assert terrain["side"] == 2 * TERRAIN_RADIUS + 1
    assert len(terrain["walk"]) == terrain["side"] ** 2 == len(terrain["z"])


def test_the_mocks_own_window_round_trips_through_both_readers():
    """A wall the mock placed comes back at the same coordinates through the tool
    layer's reader and the report's — the property the shard proved was broken."""
    body = RoutedMockBody(blocked={(105, 100), (105, 101)})
    body.player.pos = Position(100, 100, 0)
    terrain = body.observe().terrain

    assert act.terrain_blocked(terrain, 105, 100) is True
    assert tmod.tile_char(terrain, 105, 100) == "#"
    assert act.terrain_blocked(terrain, 104, 100) is False
    assert tmod.tile_char(terrain, 104, 100) == "."
    assert act.wall_run(terrain, 105, 100) == ((105, 100), (105, 101))


def test_the_observation_keeps_the_dict_verbatim():
    """Patch 4 stores the wire dict unparsed, so nothing between the bridge and the
    renderer gets a chance to re-index it."""
    obs = Observation.from_dict({"terrain": OFFSET_WINDOW})
    assert obs.terrain == OFFSET_WINDOW
    assert obs.terrain is not None and obs.terrain["origin"] == [10, 20]

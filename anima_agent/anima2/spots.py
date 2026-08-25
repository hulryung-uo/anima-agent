"""The three staging coordinates scenario S needs, lifted from anima2's `profession.py`.

Constants only. `profession.py` itself is a rule module (professions, curricula,
capability gates) and is deliberately NOT vendored — but these coordinates were paid
for live, by probing all eight directions from the smith's stand tile, and re-deriving
them would mean re-running that probe.

The shape matters: `TRADE_SMITH_SPOT` sits at the closed end of a **single-tile-wide**
corridor whose only real exit is due east through `TRADE_HUB`. `BANKER_SPOT` is
therefore a *route* (a waypoint list), not a point — see POC-IMPL §10.3 item 3, which
is why the agent's start tile must sit on the hub's own east-west line.
"""

from __future__ import annotations

#: The trade smith's stand tile (z=20), closed end of the corridor.
TRADE_SMITH_SPOT: tuple[int, int] = (2609, 474)
#: The corridor's middle tile — a small open hub, N/NE/E/SE/S/W all walkable.
TRADE_HUB: tuple[int, int] = (2610, 474)
#: Route to the banker: east to the hub, then one step south. `[-1]` is the tile the
#: banker is staged on.
BANKER_SPOT: list[tuple[int, int]] = [TRADE_HUB, (2610, 475)]

"""ServUO protocol constants the vendored anima2 modules need.

In anima2 these numbers live inside `skills/market.py`, `skills/harvest.py`,
`skills/hunt.py` and `skills/craft.py` — modules full of rule-driven FSMs this
project deliberately does not vendor (POC-IMPL §D10). Vendoring patch 1 rewrites
every `from .skills.X import ...` in `mock_body.py`/`obsview.py` to point here, so
this file is the whole reason those two modules can be copied verbatim otherwise.

Values are copied from the anima2 SHA recorded in `VENDORED.json`; nothing here is
a policy choice, so `scripts/sync_anima2.py --check` treats a drift as a defect.
"""

from __future__ import annotations

#: Worn layer of a mobile's backpack (`skills/harvest.py`).
BACKPACK_LAYER = 0x15
#: Worn layer of a mobile's bank box — only visible after a banker opens it
#: (`skills/market.py`).
BANKBOX_LAYER = 0x1D
#: Gold coin item graphic (`skills/hunt.py`).
GOLD_GRAPHIC = 0x0EED

# Context-menu cliloc ids as they ARRIVE from a shard negotiating the legacy popup
# layout: anima-core's `parse_popup` reconstructs the full id as the ServUO constant
# **+3,000,000**, so these are matched against `PopupEntry.cliloc` verbatim, with no
# offset arithmetic anywhere (POC-IMPL §D16).
#: "Buy" — `BaseVendor.VendorBuyEntry`.
BUY_CLILOC = 3_006_103
#: "Sell" — `BaseVendor.VendorSellEntry`.
SELL_CLILOC = 3_006_104
#: "Open Bankbox" — `Banker.OpenBankEntry`; the entry that calls `BankBox.Open()`.
BANK_CLILOC = 3_006_105
#: "Open Paperdoll" — `Mobile.PaperdollEntry`, the first entry on every mobile's
#: menu. Not used by any rule; the report needs it to label what the banker offers.
PAPERDOLL_CLILOC = 3_006_123

#: How far a loose ground item may be and still count as "within reach" for the
#: purpose of *deciding* to fetch it (`skills/craft.py`). NOT the server's lift
#: range, which is 2 — see POC-IMPL §D17.
PICKUP_RADIUS = 6

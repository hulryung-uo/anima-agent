"""ServUO protocol constants the vendored anima2 modules need.

In anima2 these numbers live inside `skills/market.py`, `skills/harvest.py`,
`skills/hunt.py` and `skills/craft.py` — modules full of rule-driven FSMs this
project deliberately does not vendor (POC-IMPL §D10). Vendoring patch 1 rewrites
every `from .skills.X import ...` in `mock_body.py`/`obsview.py` to point here, so
this file is the whole reason those two modules can be copied verbatim otherwise.

Phase 1 widened it (PHASE1-IMPL §1.1): the reflexes, the tools, the report and the
mock all need the same graphics, layers, clilocs and reaches, and one copy read by
four modules is the only arrangement in which they cannot disagree.

Values are copied from the anima2 SHA recorded in `VENDORED.json`; **nothing here is
a policy choice**. A threshold — `heal_below`, `flee_hostile_count`, a stall budget —
belongs to the module that acts on it, never here: two copies of a threshold that
drift apart is the shape PHASE1-IMPL §1.2(b) traces a whole class of anima2 deaths
to. `tests/test_vendored_phase1.py` reads each constant back out of its upstream
`skills/*` module and fails on drift, and also fails if a threshold appears here.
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

# --- Phase 1 (PHASE1-IMPL §1.1) ------------------------------------------------
#
# Everything below is a ServUO *protocol* fact — a graphic, a layer, a cliloc, a
# reach the server enforces — lifted out of the `skills/*` modules that own it
# upstream so that the reflexes (`body/reflexes.py`), the tools (`tools/v1.py`), the
# report (`obs/report.py`) and the mock (`mock_ext.py`) can all read ONE copy. The
# thresholds those modules act on (`heal_below 0.40`, `flee_hostile_count`, stall
# budgets) are deliberately NOT here: those are policy, they belong to the module
# that owns the decision, and a second copy of a threshold is the exact defect
# PHASE1-IMPL §1.2(b) traces a whole class of anima2 deaths to.

#: UO notoriety bytes that are valid attack targets: 3 gray, 4 criminal, 5 enemy
#: (orange), 6 murderer (red) (`skills/combat.py:11`). The report LABELS with this;
#: choosing a target is the model's job.
HOSTILE_NOTORIETY = frozenset({3, 4, 5, 6})

#: A corpse item's own graphic (`skills/hunt.py:172`; anima-core's `net/game.rs`
#: names it too). Corpses are *found* through `Observation.corpse_of`, not by
#: scanning for this — the graphic is how a report recognises one it is already
#: holding a link to.
CORPSE_GRAPHIC = 0x2006
#: `Corpse.Open` (`Scripts/Items/Corpses/Corpse.cs`): `from.IsStaff() ||
#: from.InRange(GetWorldLocation(), 2)` (`skills/hunt.py:178`).
CORPSE_REACH = 2

RUBY_GRAPHIC = 0x0F13
DIAMOND_GRAPHIC = 0x0F26
#: The conservative loot whitelist (`skills/hunt.py:167`): gold plus two verified
#: valuables. It is the DEFAULT of `loot(what="valuables")` and nothing more — the
#: tool takes `what="all"` too, and which one to call is the model's decision.
LOOT_GRAPHICS = frozenset({GOLD_GRAPHIC, RUBY_GRAPHIC, DIAMOND_GRAPHIC})

#: A clean bandage (`skills/survival.py:19`).
BANDAGE_GRAPHIC = 0x0E21
#: `Bandage.cs` result lines. A resolved line only proves the attempt FINISHED —
#: 500968 is a poor roll and 500969 is also sent ahead of a poison-cure roll — so HP
#: recovery stays the success signal (`skills/survival.py:28-33`).
BANDAGE_RESOLVED_CLILOCS = frozenset({500967, 500968, 500969})
#: "That being is not damaged!" — the server refused and consumed nothing.
BANDAGE_REFUSED_CLILOCS = frozenset({500955})
#: "You have failed to cure your target!"
CURE_FAILED_CLILOCS = frozenset({1010060})

#: Skill ids as anima-core reports them (`skills/survival.py:20-21`).
SKILL_ANATOMY = 1
SKILL_HEALING = 17

#: The free-resurrection gump: its title cliloc and the button that accepts
#: (`skills/recovery.py:41-42`). A gump carrying both is the ONLY one a body may
#: answer — anything else asking for a button is somebody else's dialog.
RESURRECTION_TITLE_CLILOC = 1011022
RESURRECTION_CONTINUE_BUTTON = 1
#: The body a dead player wears (ServUO `Mobile.cs:4240`, male). A ghost is a real
#: observable state, not an absence: `PlayerView.dead` says it and `body` shows it.
GHOST_BODY = 0x192
#: `Mobile.Resurrect` (`Server/Mobile.cs:3646-3675`) sets `Hits = 10`,
#: `Warmode = false`, `Poison = null`. Ten, not full — which is why a resurrection
#: is the start of a recovery and not the end of one.
RESURRECT_HITS = 10

#: `Layer.OneHanded` — where a sword is worn (`skills/warrior.py:164`). Two-handed
#: weapons use layer 2; every buyable sword is one-handed.
WEAPON_LAYER = 1

CUTLASS_GRAPHIC = 0x1441
KATANA_GRAPHIC = 0x13FF
BROADSWORD_GRAPHIC = 0x0F5E
SCIMITAR_GRAPHIC = 0x13B6
LONGSWORD_GRAPHIC = 0x0F61
VIKINGSWORD_GRAPHIC = 0x13B9

#: The one-handed swords the smith sells (`skills/warrior.py:171-196`).
SWORD_GRAPHICS = frozenset({
    CUTLASS_GRAPHIC, KATANA_GRAPHIC, BROADSWORD_GRAPHIC,
    SCIMITAR_GRAPHIC, LONGSWORD_GRAPHIC, VIKINGSWORD_GRAPHIC,
})

#: Higher = better blade, ranked by sustained DPS on this T2A shard
#: (`skills/warrior.py:186-196`). Carried across as a TABLE, not as a rule: nothing
#: in this project wields the top-ranked sword automatically. The report shows the
#: rank and the model decides whether an upgrade is worth the gold.
SWORD_RANK: dict[int, int] = {
    VIKINGSWORD_GRAPHIC: 1,
    LONGSWORD_GRAPHIC: 2,
    SCIMITAR_GRAPHIC: 3,
    BROADSWORD_GRAPHIC: 4,
    CUTLASS_GRAPHIC: 4,
    KATANA_GRAPHIC: 5,
}

PLATE_CHEST_GRAPHIC = 0x1415
PLATE_LEGS_GRAPHIC = 0x1411
PLATE_ARMS_GRAPHIC = 0x1410
PLATE_GLOVES_GRAPHIC = 0x1414
PLATE_GORGET_GRAPHIC = 0x1413
PLATE_HELM_GRAPHIC = 0x1412

#: Which body layer each plate piece is worn at (`skills/warrior.py:306-313`;
#: ServUO's `BaseArmor` takes the layer from the tiledata quality byte). This is the
#: table `equip(serial)` infers a layer from when the caller does not name one.
PLATE_ARMOR_LAYERS: dict[int, int] = {
    PLATE_CHEST_GRAPHIC: 0x0D,   # InnerTorso
    PLATE_LEGS_GRAPHIC: 0x04,    # Pants
    PLATE_ARMS_GRAPHIC: 0x13,    # Arms
    PLATE_GLOVES_GRAPHIC: 0x07,  # Gloves
    PLATE_GORGET_GRAPHIC: 0x0A,  # Neck
    PLATE_HELM_GRAPHIC: 0x06,    # Helm
}
ARMOR_GRAPHICS = frozenset(PLATE_ARMOR_LAYERS)

#: A sword reaches one tile (`skills/combat.py:38`). The server does NOT walk the
#: player into reach — `attack` does, and PHASE1-IMPL §1.2(e) is the fifteen days
#: anima2 spent not knowing that.
MELEE_REACH = 1

#: How close to stand before a shop/bank exchange (`skills/market.py:149-150,330`).
#: Comfortably inside the context menu's own ranges (Sell 8, Bank 12) — the menu
#: arriving is not the same as the entry working, which is POC-IMPL §D16/§D17.
SELL_REACH = 2
BANK_REACH = 2
BUY_REACH = 2

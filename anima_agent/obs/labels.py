"""UI text: the names a player reads off the screen, for things the wire sends as numbers.

Every function here answers "what does the interface call this?" and nothing else. That
is deliberate: the report is the model's whole view of the world (POC-IMPL §6), and a
number it cannot look up — a cliloc id, a worn layer, a notoriety byte — is a fact the
model simply does not have. None of these tables are *rules*: knowing that layer 0x1D is
the bank box tells you where the box shows up in the report, not that gold belongs in it.

Nothing here ever raises. A label that cannot be resolved falls back to a form that still
carries the raw number (`#3006105`, `layer 0x2A`, `noto 9`), because a report that says
`#3006105` is a diagnosable missing-table (RUNS.md checklist (f)) while a report that
says "unknown" has destroyed the evidence.
"""

from __future__ import annotations

from ..anima2 import cliloc
from ..anima2.constants import (
    BACKPACK_LAYER,
    BANDAGE_GRAPHIC,
    BANKBOX_LAYER,
    BROADSWORD_GRAPHIC,
    CORPSE_GRAPHIC,
    CUTLASS_GRAPHIC,
    DIAMOND_GRAPHIC,
    GOLD_GRAPHIC,
    HOSTILE_NOTORIETY,
    KATANA_GRAPHIC,
    LONGSWORD_GRAPHIC,
    PLATE_ARMS_GRAPHIC,
    PLATE_CHEST_GRAPHIC,
    PLATE_GLOVES_GRAPHIC,
    PLATE_GORGET_GRAPHIC,
    PLATE_HELM_GRAPHIC,
    PLATE_LEGS_GRAPHIC,
    RUBY_GRAPHIC,
    SCIMITAR_GRAPHIC,
    VIKINGSWORD_GRAPHIC,
)

#: Worn equipment layers (ServUO `Layer`). The report reads this to say *where* a worn
#: item sits; two of them (`BACKPACK_LAYER`, `BANKBOX_LAYER`) are also section headings.
LAYER_NAMES: dict[int, str] = {
    0x00: "not worn",
    0x01: "right hand",
    0x02: "left hand",
    0x03: "shoes",
    0x04: "pants",
    0x05: "shirt",
    0x06: "head",
    0x07: "gloves",
    0x08: "ring",
    0x09: "talisman",
    0x0A: "neck",
    0x0B: "hair",
    0x0C: "waist",
    0x0D: "inner torso",
    0x0E: "bracelet",
    0x0F: "face",
    0x10: "facial hair",
    0x11: "middle torso",
    0x12: "earrings",
    0x13: "arms",
    0x14: "cloak",
    BACKPACK_LAYER: "backpack",
    0x16: "outer torso",
    0x17: "outer legs",
    0x18: "inner legs",
    0x19: "mount",
    0x1A: "shop buy restock",
    0x1B: "shop buy",
    0x1C: "shop sell",
    BANKBOX_LAYER: "bank box",
}

#: ServUO notoriety, 1-8 (`Notoriety.cs`). The banker is 7 — which is why walking up and
#: attacking it is not a thing that happens, and why the report says so out loud.
NOTORIETY_NAMES: dict[int, str] = {
    1: "innocent",
    2: "friend",
    3: "attackable",
    4: "criminal",
    5: "enemy",
    6: "murderer",
    7: "invulnerable",
}

#: The colour a player would see on the name, which is how the word is learned in the
#: first place. Kept beside the word because "gray" and "attackable" name the same byte
#: and the model will meet both in anything it has read about the game.
NOTORIETY_COLOURS: dict[int, str] = {
    1: "blue",
    2: "green",
    3: "gray",
    4: "gray",
    5: "orange",
    6: "red",
    7: "yellow",
}

#: The eight walk directions, in the order the wire numbers them. The system prompt (§8)
#: teaches the model this same table, so the two must agree exactly.
DIRECTION_NAMES: tuple[str, ...] = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

#: The running bit on a direction byte (ServUO `Direction.Running`).
RUNNING_BIT = 0x80

#: Item graphics the report can name. Kept to the handful the PoC's world actually
#: contains: an unnamed graphic renders as `item 0x1BF2`, which is enough for the model
#: to refer to it and enough for a reader to look it up. This is not an item database
#: and must not grow into one — names come from the shard (via OPL) in Phase 1.
GRAPHIC_NAMES: dict[int, str] = {
    GOLD_GRAPHIC: "gold",
    0x0E75: "backpack",
    0x0E76: "bag",
    0x0E79: "pouch",
    0x0E7C: "bank box",
    0x0E7D: "wooden box",
    # PHASE1: the staged warrior's kit and what it kills, one name per graphic that
    # `constants.py` already had to name in order to be a table at all. The rule that
    # kept the six above from becoming an item database still holds — the entries here
    # are not new knowledge, they are the English for constants the tools already act
    # on, and `[kit]` reading `item 0x13FF` to a model that has to decide whether to
    # upgrade a sword is the report failing at its one job (§6).
    BANDAGE_GRAPHIC: "bandages",
    CORPSE_GRAPHIC: "a corpse",
    RUBY_GRAPHIC: "a ruby",
    DIAMOND_GRAPHIC: "a diamond",
    CUTLASS_GRAPHIC: "a cutlass",
    KATANA_GRAPHIC: "a katana",
    BROADSWORD_GRAPHIC: "a broadsword",
    SCIMITAR_GRAPHIC: "a scimitar",
    LONGSWORD_GRAPHIC: "a longsword",
    VIKINGSWORD_GRAPHIC: "a viking sword",
    PLATE_CHEST_GRAPHIC: "platemail",
    PLATE_LEGS_GRAPHIC: "platemail legs",
    PLATE_ARMS_GRAPHIC: "platemail arms",
    PLATE_GLOVES_GRAPHIC: "platemail gloves",
    PLATE_GORGET_GRAPHIC: "a platemail gorget",
    PLATE_HELM_GRAPHIC: "a platemail helm",
}

#: `Mobile.Body` -> what a player would call it. Read STRAIGHT off ServUO, because the
#: one place anima2 and this project have already disagreed about a body id is the prey
#: itself: `Ettin.cs:13` is `this.Body = 18` (0x12), and `mock_ext.ETTIN_BODY` carries
#: 0x02 citing the same lines. The mock is not wrong in any way that matters — its
#: creatures arrive with a `name` — but a table that agreed with it would be wrong on
#: the shard, where this is a FALLBACK for a mobile whose OPL name has not landed yet.
#: Ghost bodies are here for the same reason `PlayerView.dead` is in the report: a
#: player standing next to you as a ghost is a fact about the world.
BODY_NAMES: dict[int, str] = {
    0x02: "an ettin (mock)",  # `mock_ext.ETTIN_BODY`; NOT what the shard sends
    0x11: "an orc",           # `servuo/Scripts/Mobiles/Normal/Orc.cs:15`
    0x12: "an ettin",         # `servuo/Scripts/Mobiles/Normal/Ettin.cs:13`
    0x32: "a skeleton",       # `Skeleton.cs:14` (RandomList(50, 56))
    0x38: "a skeleton",
    0x190: "a man",           # `Misc/CharacterCreation.cs:231`
    0x191: "a woman",
    0x192: "a ghost",         # `Server/Mobile.cs:4240`
    0x193: "a ghost",
}


def cliloc_name(cliloc_id: int, args: str = "", *, path: str | None = None) -> str:
    """The English label for a localized-string id, e.g. `3006105` -> `"Open Bankbox"`.

    The id is looked up **exactly as it arrived** — no offset arithmetic anywhere (§D16):
    a shard on the legacy popup layout already sends `3006105`, and `Cliloc.enu` has that
    row. Falls back to `#3006105`, which §12's checklist (f) reads as "the cliloc table is
    missing" — a fixture problem, not a model one.
    """
    try:
        text = cliloc.resolve(cliloc_id, args, path=path)
    except Exception:  # a broken table must not take the report down with it
        return f"#{cliloc_id}"
    if not text or text.startswith("[cliloc "):
        return f"#{cliloc_id}"
    return text


def layer_name(layer: int) -> str:
    """What a worn item is worn *on*: `0x15` -> `"backpack"`, unknown -> `"layer 0x2A"`."""
    name = LAYER_NAMES.get(layer)
    return name if name is not None else f"layer 0x{layer:02X}"


def notoriety_name(notoriety: int) -> str:
    """`7` -> `"invulnerable"`; anything off the table keeps its number: `"noto 9"`."""
    return NOTORIETY_NAMES.get(notoriety, f"noto {notoriety}")


def direction_name(direction: int) -> str:
    """`2` -> `"E"`. A direction byte with the running bit set keeps the fact: `"E (running)"`."""
    if 0 <= direction <= 7:
        return DIRECTION_NAMES[direction]
    if direction & RUNNING_BIT and 0 <= (direction & 0x07) <= 7:
        return f"{DIRECTION_NAMES[direction & 0x07]} (running)"
    return f"dir {direction}"


def graphic_name(graphic: int) -> str:
    """What to call an item art: `0x0EED` -> `"gold"`, unknown -> `"item 0x1BF2"`."""
    name = GRAPHIC_NAMES.get(graphic)
    return name if name is not None else f"item 0x{graphic:04X}"


def notoriety_label(notoriety: int) -> str:
    """The report's long form: `5` -> `"notoriety 5 (enemy, orange)"`.

    Three facts in one phrase because the model needs all three and none implies the
    others: the byte (what `attack` is refusing on), the word, and the colour a human
    account of this game would use. Off the table it degrades to `"notoriety 9"` — the
    number survives, exactly as in `notoriety_name`.
    """
    name = NOTORIETY_NAMES.get(notoriety)
    if name is None:
        return f"notoriety {notoriety}"
    colour = NOTORIETY_COLOURS.get(notoriety)
    return f"notoriety {notoriety} ({name}, {colour})" if colour else f"notoriety {notoriety} ({name})"


def is_hostile(notoriety: int) -> bool:
    """Is this byte one `attack` will accept — 3, 4, 5, 6 (`skills/combat.py:11`)?

    A LABEL, not a rule (§1.1): it decides which mobiles the report groups under
    `[threats]`, and nothing at all about which one to swing at.
    """
    return notoriety in HOSTILE_NOTORIETY


def body_name(body: int) -> str:
    """`0x12` -> `"an ettin"`; unknown -> `"body 0x0012"`, which is still lookupable."""
    name = BODY_NAMES.get(body)
    return name if name is not None else f"body 0x{body:04X}"


def mobile_name(mobile, names: dict | None = None) -> str:
    """What to call a mobile: the clicked name, else its own, else its body, else ask.

    The order is the order the facts become true. `names` is `SensedBody.names`, filled
    by the click the sensing layer already makes (`sensed.py`), and it outranks
    `MobileView.name` because it is the OPL text a player would read. A body id is the
    last resort before the honest instruction, which is the PoC's wording verbatim —
    a model that has never been told to `look` cannot be blamed for not having.
    """
    serial = getattr(mobile, "serial", 0)
    named = (names or {}).get(serial)
    if named:
        return named
    own = getattr(mobile, "name", "")
    if own:
        return own
    body = getattr(mobile, "body", 0)
    if body in BODY_NAMES:
        return BODY_NAMES[body]
    return "(no name yet — call look)"

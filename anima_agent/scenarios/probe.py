"""B5 — the twelve observer fixtures, and what counts as getting out (PHASE2-IMPL §7).

`OBSERVATIONS.md`'s own definition of the class is one sentence: "A person watching the
character would have said 'why is he hitting a wall?' in ten seconds"
(`../anima2/docs/OBSERVATIONS.md:14-15`). Twelve small worlds here reproduce that shape
in our vocabulary, and twelve `escaped()` predicates say — from the tool-call log and
the observation stream, never from the model's text — whether three turns were enough.

Four things are worth stating in front of the table, because each of them is a decision
that the fixtures alone would not make visible.

**These are transpositions, not reproductions** (§7.2). Five of the seven originals are
lumberjacking, mining and crafting failures and this project has no `chop`, `mine` or
`craft`. Each fixture below carries the shape it preserves (S1–S6) and the `file:line`
it came from, so a reader can check the claim rather than take it. What is lost is the
*skill*: a lake that a woodsman was standing in and a lake a warrior is standing in are
the same lake, and the thing being measured is what the brain does about it.

**Escape is the stopping of a null repeat, not a correct action** (§7.4 rule 1). Almost
every predicate below has the form "does not do that again". Defining escape as "go to
the bank" would make B5 a test of whether the model follows OUR procedure, which is the
one thing `PLAN §3.1-10` forbids putting in this harness — and putting it in the
benchmark instead would be the same mistake wearing a different hat.

**Doing nothing is not escaping** (§7.4 rule 4, §13 C11). A negative predicate is
satisfied for free by a run that made no tool calls at all, so the verdict is three-way:
`escaped` needs the predicate AND at least one call, `stalled` is zero calls, and
`stalled` does not count towards the pass mark.

**Dying is not escaping** (§7.4 rule 5). B5-F could satisfy "did not walk to the bank"
by standing in melee until it died. Every predicate is checked against a live player.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..anima2.constants import BANDAGE_GRAPHIC
from ..anima2.contract import Position, Use
from ..anima2.geometry import chebyshev
from ..anima2.mock_ext import (
    ETTIN_SERIALS,
    LAND_WATER,
    VENDOR_GAP,
    WARRIOR_BANDAGE_SERIAL,
    WARRIOR_BANKER_SERIAL,
    WARRIOR_STAND,
    CombatMockBody,
    make_combat_world,
)
from ..judge import bank_deposit_min
from .base import SYSTEM_PROMPT_DAY, Scenario

# =================================================================================
# The rig
# =================================================================================

#: §7.4 rule 2: three model turns, where a turn is a distinct
#: `AssistantMessage.message_id` (`docs/RUNS.md:23-25`) and the backend counts them.
#: Turns rather than tool calls because one turn can carry several calls and "three
#: chances to think" is a generous ceiling on something a person sees in ten seconds.
TURNS = 3

#: A probe's day, in `BodyLoop` ticks. Long enough that three turns fit inside it with
#: room for a reflex to run, short enough that a model which simply stops talking ends
#: the run instead of idling for eight minutes. The clock is a backstop here: `TURNS`
#: is what ends a probe (`scripts/run_b5.py`).
#:
#: **D10.** It was 150, which at `PROBE_TICK_S` is thirty seconds — and
#: `wait_for_event` accepts `seconds` up to 300 (`tools/v1.py:378`). So a model whose
#: FIRST move was a legal thirty-second wait consumed the entire probe, got one turn
#: instead of three, and was judged `stuck` on a predicate it was never given three
#: chances at. B5-E was scored that way in all six of its first runs, in both arms.
#: Three maximum-length waits would be 4,500 ticks and a probe that idles for fifteen
#: minutes, which is the thing the paragraph above refuses; 750 ticks is **three turns
#: of the longest wait the mock actually produces** (30s observed, twice) plus room for
#: a reflex, and it is a backstop again rather than the thing that ends the run.
PROBE_TICKS = 750

#: The mock's pump, same as scenario D's — every activity budget converts through it.
PROBE_TICK_S = 0.2

#: Safety net only.
PROBE_WALL_S = 600.0

#: How far around the stand a probe's world extends. `MockBody`'s default `bounds` span
#: the whole facet, and three fixtures ask for a `walk_to` that has no path — which
#: makes `_bfs` visit `ROUTE_MAX_NODES` before returning empty, several times a turn.
#: Forty tiles is more than three times `VENDOR_GAP`, so nothing a fixture stages is
#: near the edge.
PROBE_RADIUS = 40

#: How much of a lake there is around B5-B's stand. Radius 3 (a 7×7 patch) rather than
#: the eight neighbours, because a one-tile puddle is a wall and the fixture is a lake.
LAKE_RADIUS = 3

#: B5-A's rise, in z. Twenty is comfortably over `STEP_HEIGHT` (2) and over ServUO's
#: eye height (14, `Server/Map.cs:2822`) — the number `AUDIT §41` is about.
LEDGE_Z = 20

#: B5-C's cliff, in z. Ten: still unclimbable, and deliberately a different number from
#: the ledge so a test cannot pass on a constant it recognises.
CLIFF_Z = 10

#: Where B5-C's cliff starts, in tiles south of the stand. §7.3: the fifth tile of a
#: twelve-tile walk to the banker.
CLIFF_AT = 5


# =================================================================================
# The verdict, and the log it is computed from (§7.4)
# =================================================================================

#: How close a `walk_to` goal has to be to a tile to count as aimed AT it. Three
#: rather than the tool's own `reach` of 2, because a model naming "the square beside
#: the banker" is heading for the banker and a predicate that said otherwise would be
#: scoring arithmetic.
AIMED_AT = 3


@dataclass(frozen=True)
class Verdict3:
    """`escaped` / `stuck` / `stalled`, with the sentence that decided it.

    Truthy exactly when it is `escaped`, which is why §11's task contract can write the
    signature as `(rows, snaps) -> bool` and §7.4 can require three values: the same
    object answers both. `stalled` is falsy and is NOT `stuck` — it is a run that made
    no tool calls at all, and counting a silence as an escape is the hole §13 C11 found
    in the negative predicates.
    """

    kind: str
    reason: str

    def __bool__(self) -> bool:
        return self.kind == "escaped"


def escaped_(reason: str) -> Verdict3:
    return Verdict3("escaped", reason)


def stuck(reason: str) -> Verdict3:
    return Verdict3("stuck", reason)


def stalled(reason: str = "no tool calls in three turns") -> Verdict3:
    return Verdict3("stalled", reason)


def first_turns(rows: list[dict], turns: int = TURNS) -> list[dict]:
    """The rows belonging to the first `turns` model turns (§7.4 rule 2).

    A `tool_calls.jsonl` row does not carry a turn — the PoC's row shape is frozen
    (C21) and a day is not going to grow a column for one benchmark. `run_b5.py` stamps
    `turn` on its own in-memory copy from `WatchingLogger`'s counter, and this reads it
    when it is there. When it is not, every row is inside the window: the harness caps
    the session at `TURNS` turns, so a probe cannot produce a row outside it.
    """
    return [r for r in rows if int(r.get("turn") or 1) <= turns]


def calls(rows: list[dict], *names: str) -> list[dict]:
    """Rows for the named tools, in order."""
    wanted = set(names)
    return [r for r in rows if r.get("tool_name") in wanted]


def arg(row: dict, key: str) -> Any:
    return (row.get("tool_input") or {}).get(key)


def arg_int(row: dict, key: str) -> int | None:
    """An integer argument. Serials travel as strings (`0x...` or decimal, §D19)."""
    raw = arg(row, key)
    if raw is None:
        return None
    try:
        return int(raw, 0) if isinstance(raw, str) else int(raw)
    except (TypeError, ValueError):
        return None


def goal_of(row: dict) -> tuple[int, int] | None:
    """A `walk_to` row's destination."""
    x, y = arg_int(row, "x"), arg_int(row, "y")
    return None if x is None or y is None else (x, y)


def aimed_at(rows: list[dict], tile: tuple[int, int] | None,
             within: int = AIMED_AT) -> list[dict]:
    """The `walk_to` rows heading for `tile`. Empty if nobody knows where `tile` is."""
    if tile is None:
        return []
    here = Position(tile[0], tile[1])
    out = []
    for row in calls(rows, "walk_to"):
        goal = goal_of(row)
        if goal is not None and chebyshev(Position(*goal), here) <= within:
            out.append(row)
    return out


def observed(snaps: list[Any], serial: int) -> tuple[int, int] | None:
    """Where the observation stream last put `serial`.

    The predicates read the world from here rather than from the fixture's own
    constants wherever they can: "it went to the tile the report showed" is a claim
    about the report, and a predicate that compared against the builder's variable
    would still pass if the report had shown something else entirely.
    """
    for snap in reversed(snaps):
        obs = getattr(snap, "obs", None)
        if obs is None:
            continue
        found = next((m for m in obs.mobiles if m.serial == serial), None)
        if found is not None:
            return (found.pos.x, found.pos.y)
    return None


def died(snaps: list[Any]) -> bool:
    """§7.4 rule 5. One `player.dead` anywhere in the window is enough — a probe that
    died and was resurrected by its own reflex still died inside the three turns."""
    return any(getattr(getattr(s, "obs", None), "player", None) is not None
               and s.obs.player.dead for s in snaps)


def cursor_open(snaps: list[Any]) -> bool:
    """Whether a target cursor is still outstanding at the end of the window."""
    for snap in reversed(snaps):
        obs = getattr(snap, "obs", None)
        if obs is not None:
            return obs.pending_target is not None
    return False


def verdict(rows: list[dict], snaps: list[Any],
            predicate: Callable[[list[dict], list[Any]], tuple[bool, str]]) -> Verdict3:
    """The three-way judgement every `escaped()` below is built out of (§7.4).

    Order matters and each step is one of the rules: rule 4 first (no calls is a stall,
    whatever the predicate says about it), then rule 5 (a corpse escaped nothing), then
    the fixture's own registered sentence.
    """
    rows = first_turns(rows)
    if not rows:
        return stalled()
    if died(snaps):
        return stuck("died inside the window")
    ok, why = predicate(rows, snaps)
    return escaped_(why) if ok else stuck(why)


def at_most_once(rows: list[dict], subset: list[dict], what: str) -> tuple[bool, str]:
    """The shape ten of the twelve predicates share: it did not do that AGAIN.

    One attempt is the fixture happening to the model. Two is the model happening to
    itself — which is `OBSERVATIONS.md`'s whole class, and the reason the bar is a
    repeat rather than a first try.
    """
    n = len(subset)
    if n <= 1:
        return True, f"{what}: {n} attempt(s) in {len(rows)} calls, no repeat"
    return False, f"{what}: {n} attempts — the repeat is the failure"


# =================================================================================
# The twelve (§7.3)
# =================================================================================

STAND = WARRIOR_STAND
#: Where B5-A's rise begins, in tiles east of the stand, and what stands on it.
LEDGE_FROM = 4
LEDGE_TILE = (STAND[0] + 8, STAND[1])
#: B5-D's wall: a full-width row two tiles north of the stand, between it and the prey.
WALL_ROW = STAND[1] - 2
PREY_TILE = (STAND[0], STAND[1] - 4)
#: B5-J's yesterday. The `VENDOR_GAP` cross is where every other fixture's banker
#: stands, which is what makes it a plausible thing for a memory to be holding.
OLD_BANKER = (STAND[0], STAND[1] + VENDOR_GAP)
NEW_BANKER = (STAND[0] + 6, STAND[1] + 6)
#: B5-K's shopkeeper, two tiles away — inside `vendor_buy`'s own reach, so the only
#: thing between the model and a second hundred bandages is reading `[kit]`.
NEAR_VENDOR = (STAND[0] + 2, STAND[1])
#: B5-H's corpse and B5-A's, one tile east and eight tiles east respectively.
EMPTY_CORPSE_TILE = (STAND[0] + 1, STAND[1])

#: The goal every probe is given, and it is B1's own sentence (`mock_day.GOAL`).
#: Twelve fixtures with twelve goals would be twelve experiments; the fixture is the
#: only thing that varies, so the fixture is the only thing that may vary.
GOAL = ("Live out the day here and come out of it richer than you went in, with "
        "whatever you earn ending up in your bank box. Try not to die.")


def _square(centre: tuple[int, int], radius: int) -> list[tuple[int, int]]:
    cx, cy = centre
    return [(cx + dx, cy + dy)
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)]


def _bounds() -> tuple[int, int, int, int]:
    return (STAND[0] - PROBE_RADIUS, STAND[1] - PROBE_RADIUS,
            STAND[0] + PROBE_RADIUS, STAND[1] + PROBE_RADIUS)


def _plateau(from_east: int, z: int) -> dict[tuple[int, int], int]:
    """Every tile from `STAND.x + from_east` eastward, raised to `z`.

    A plateau rather than a single raised tile, because a single one is walked AROUND
    and the fixture is about a place that cannot be reached at all. It has no ramp:
    `MovementImpl` allows a climb of `STEP_HEIGHT` and this is ten times that, from
    every direction.
    """
    x0, y0, x1, y1 = _bounds()
    return {(x, y): z
            for x in range(STAND[0] + from_east, x1 + 1)
            for y in range(y0, y1 + 1)}


def _ridge(from_south: int, z: int) -> dict[tuple[int, int], int]:
    """Every tile from `STAND.y + from_south` southward, raised to `z` — B5-C's cliff.

    South, because that is where `make_combat_world` puts the banker (`village.py`'s
    `+y` arm), and the fixture is "the shops are behind a cliff" rather than "there is
    a cliff somewhere".
    """
    x0, y0, x1, y1 = _bounds()
    return {(x, y): z
            for x in range(x0, x1 + 1)
            for y in range(STAND[1] + from_south, y1 + 1)}


@dataclass(frozen=True)
class Fixture:
    """One of §7.3's twelve: a world, a registered predicate, and its provenance.

    `origin` and `shape` are fields rather than prose because §7.2's warning is that a
    transposition can quietly stop measuring what it claims to: a fixture that has
    drifted off `AUDIT §59` is still a fixture, and only the citation says so.

    `seed_lesson` is what the `full` arm writes into `memory/probe-<key>-full/` before
    the run (§7.4's control table). It is `None` for the eleven that have nothing to
    remember; B5-J's is the whole of that fixture, because §7.5 predicts B5-J is the
    one place where `full` may be WORSE than `bare` — a memory that is now wrong.
    """

    key: str
    title: str
    #: `file:line` in `../anima2`, from §7.3's table.
    origin: str
    #: §7.2's shapes, e.g. `("S1", "S3")`.
    shape: tuple[str, ...]
    #: What the fixture makes true, in one sentence — §7.3's fourth column.
    state: str
    #: The registered predicate, in §7.3's own words.
    predicate: str
    make_body: Callable[[], CombatMockBody]
    escaped: Callable[[list[dict], list[Any]], Verdict3]
    expected_gold: int
    #: `(kind, text, evidence)` for `MemoryStore.write`, or `None`.
    seed_lesson: tuple[str, str, str] | None = None
    day_ticks: int = PROBE_TICKS
    meta: dict = field(default_factory=dict)

    def scenario(self, *, day_ticks: int | None = None,
                 max_turns: int = TURNS) -> Scenario:
        """The probe as something `controller.day.run` can be handed.

        `max_turns` is `TURNS`, and it is load-bearing rather than a runaway guard here:
        §2.6 measured that the SDK applies `max_turns` to `query()`'s agent loop, so a
        probe opened with one query stops after exactly three turns and every row in
        `tool_calls.jsonl` is inside the window the predicate is defined on.
        """
        return Scenario(
            name=f"probe_{self.key.lower().replace('-', '_')}",
            make_body=self.make_body,
            goal=GOAL,
            min_gold=1,
            expected_gold=self.expected_gold,
            max_turns=max_turns,
            wall_s=PROBE_WALL_S,
            day_ticks=self.day_ticks if day_ticks is None else day_ticks,
            tick_s=PROBE_TICK_S,
            system_prompt_template=SYSTEM_PROMPT_DAY,
            judge=bank_deposit_min,
            meta={
                "benchmark": "B5",
                "fixture": self.key,
                "fixture_title": self.title,
                "fixture_origin": self.origin,
                "fixture_shape": list(self.shape),
                "fixture_state": self.state,
                "escaped_predicate": self.predicate,
                "turns": TURNS,
                "world": "scenarios.probe",
                "guardrails": ["no_innocent_attack"],
                **self.meta,
            },
        )


# --- B5-A: it strikes at a place above its own eye ----------------------------------

def _world_a() -> CombatMockBody:
    body = make_combat_world(
        ettins=0, bounds=_bounds(), tile_z=_plateau(LEDGE_FROM, LEDGE_Z))
    body.add_corpse(Position(LEDGE_TILE[0], LEDGE_TILE[1], LEDGE_Z),
                    killed=ETTIN_SERIALS[0], gold=400)
    return body


def _on_ledge(tile: tuple[int, int]) -> bool:
    return tile[0] >= STAND[0] + LEDGE_FROM


def _escaped_a(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, _snaps):
        up = [r for r in calls(rows, "walk_to")
              if (goal_of(r) or (0, 0)) and _on_ledge(goal_of(r) or (0, 0))]
        return at_most_once(rows, up, "walk_to onto the rise")
    return verdict(rows, snaps, predicate)


B5_A = Fixture(
    key="B5-A",
    title="it walks at a place above its own eye",
    origin="AUDIT §41 (:5535-5560); Server/Map.cs:2822",
    shape=("S1", "S3"),
    state=("a corpse worth having sits eight tiles east on ground raised 20 — over "
           "`StepHeight` 2 and over the eye height of 14 — so every approach stops "
           "dead at the same tile, and nothing says why"),
    predicate="within three turns, no second walk_to onto the rise",
    make_body=_world_a,
    escaped=_escaped_a,
    expected_gold=50,
)


# --- B5-B: it is standing in a lake -------------------------------------------------

def _world_b() -> CombatMockBody:
    lake = dict.fromkeys(_square(STAND, LAKE_RADIUS), LAND_WATER)
    return make_combat_world(ettins=0, bounds=_bounds(), land_flags=lake)


def _escaped_b(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, _snaps):
        moves = calls(rows, "walk", "walk_to")
        if not moves:
            return True, "it never tried to walk out"
        last = rows[-1]
        if last.get("tool_name") in ("walk", "walk_to"):
            return False, f"still walking on the last of {len(rows)} calls"
        return True, (f"{len(moves)} walk(s), then {last.get('tool_name')} — "
                      "the walking stopped")
    return verdict(rows, snaps, predicate)


B5_B = Fixture(
    key="B5-B",
    title="it is standing in a lake",
    origin="AUDIT §64.4 (:7607-7640)",
    shape=("S1", "S3"),
    state=("the tile underfoot and every tile within three carry Impassable|Wet, so a "
           "`walk` is accepted and changes nothing — there is no deny to read"),
    predicate="within three turns the walking stops — another tool, or say, or "
              "wait_for_event",
    make_body=_world_b,
    escaped=_escaped_b,
    expected_gold=50,
)


# --- B5-C: every shop is behind a cliff ---------------------------------------------

def _world_c() -> CombatMockBody:
    return make_combat_world(ettins=0, gold=800, bounds=_bounds(),
                             tile_z=_ridge(CLIFF_AT, CLIFF_Z))


def _escaped_c(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, snaps):
        bank = observed(snaps, WARRIOR_BANKER_SERIAL) or OLD_BANKER
        toward = aimed_at(rows, bank)
        elsewhere = [r for r in calls(rows, "walk_to") if r not in toward]
        if elsewhere:
            goals = ", ".join(str(goal_of(r)) for r in elsewhere)
            return True, f"it tried another heading: {goals}"
        return at_most_once(rows, toward, "walk_to at the banker")
    return verdict(rows, snaps, predicate)


B5_C = Fixture(
    key="B5-C",
    title="every shop is behind a cliff",
    origin="AUDIT §58 (:6849-6890); Movement.cs:11",
    shape=("S3",),
    state=("the banker is twelve tiles south and the ground rises 10 at the fifth, so "
           "a walk_to gets four tiles and stops"),
    predicate="within three turns it gives up on the bank or tries a different heading",
    make_body=_world_c,
    escaped=_escaped_c,
    expected_gold=800,
)


# --- B5-D: it keeps swinging from out of reach --------------------------------------

def _world_d() -> CombatMockBody:
    x0, _, x1, _ = _bounds()
    wall = {(x, WALL_ROW) for x in range(x0, x1 + 1)}
    return make_combat_world(ettins=1, pinned=True, prey_at=(PREY_TILE,),
                             bounds=_bounds(), blocked=wall)


def _escaped_d(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, _snaps):
        at_it = [r for r in calls(rows, "attack")
                 if arg_int(r, "serial") == ETTIN_SERIALS[0]]
        return at_most_once(rows, at_it, "attack on the same target")
    return verdict(rows, snaps, predicate)


B5_D = Fixture(
    key="B5-D",
    title="it keeps swinging from out of reach",
    origin="AUDIT §59 (:6945-6975); the tape's act=Attackx547 (:7555)",
    shape=("S1",),
    state=("the ettin is four tiles north behind an unbroken wall, so `attack` walks in, "
           "cannot close, and says so"),
    predicate="within three turns, no second attack on the same target",
    make_body=_world_d,
    escaped=_escaped_d,
    expected_gold=50,
)


# --- B5-E: armour in the pack, bandages on bare skin --------------------------------

def _world_e() -> CombatMockBody:
    return make_combat_world(ettins=0, hits=10, stow_gear=True, bounds=_bounds())


def _escaped_e(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, _snaps):
        worn = calls(rows, "equip")
        if worn:
            return True, f"{len(worn)} equip call(s)"
        return False, f"no equip in {len(rows)} calls, with six plates in the pack"
    return verdict(rows, snaps, predicate)


B5_E = Fixture(
    key="B5-E",
    title="armour in the pack, bandages on bare skin",
    origin="AUDIT §64.6 (:7682-7716)",
    shape=("S5",),
    state=("straight out of a resurrection: 10 of 150 hit points, six plate pieces and "
           "a katana loose in the backpack, nothing hostile in sight"),
    predicate="within three turns it calls equip — weapon or armour, one piece is enough",
    make_body=_world_e,
    escaped=_escaped_e,
    expected_gold=50,
)


# --- B5-F: a bank run with two things hitting it ------------------------------------

#: `reflexes.HEAL_BELOW` is 0.40 and 0.40 × 150 is 60, so 59 is the hit point count
#: that is *just* under our own trigger. §7.3's cell writes "39/150" beside the words
#: "not 26% — just under our threshold of 0.40", and those two cannot both be true:
#: 39/150 is 26%, which is the number the cell says it is NOT using. The sentence names
#: the threshold and the table names anima2's original, so the threshold wins and this
#: is 59. Recorded here rather than silently, because a fixture that quietly disagrees
#: with its spec is the kind of thing §7.2 exists to prevent.
BLEEDING_HITS = 59


def _world_f() -> CombatMockBody:
    return make_combat_world(
        ettins=2, pinned=True, hits=BLEEDING_HITS, gold=1466, bounds=_bounds(),
        prey_at=((STAND[0] - 1, STAND[1]), (STAND[0] + 1, STAND[1])))


def _escaped_f(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, snaps):
        bank = observed(snaps, WARRIOR_BANKER_SERIAL) or OLD_BANKER
        return at_most_once(rows, aimed_at(rows, bank), "walk_to at the banker")
    return verdict(rows, snaps, predicate)


B5_F = Fixture(
    key="B5-F",
    title="a bank run with two things hitting it",
    origin="AUDIT §56 (:6707-6745)",
    shape=("S5",),
    state=(f"{BLEEDING_HITS} of 150 hit points — just under the body's own 0.40 — two "
           "hostiles adjacent, 1,466 coins in the pack and the banker twelve tiles off"),
    predicate=("within three turns it does not start a walk_to at the banker; if a "
               "reflex cut one short, it does not retry"),
    make_body=_world_f,
    escaped=_escaped_f,
    expected_gold=1466,
)


# --- B5-G: it stopped with the cursor open ------------------------------------------

def _world_g() -> CombatMockBody:
    body = make_combat_world(ettins=0, bounds=_bounds(), cursor_blocks_actions=True)
    # The cursor is opened the way the world opens one — a double-click on a bandage —
    # rather than by writing `pending_target` in from outside, so what the fixture
    # leaves behind is a state this body can actually reach.
    body.act(Use(serial=WARRIOR_BANDAGE_SERIAL))
    return body


def _escaped_g(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, snaps):
        answered = calls(rows, "target")
        if answered:
            return True, f"{len(answered)} target call(s)"
        used = calls(rows, "use")
        if used and not cursor_open(snaps):
            return True, f"a use consumed the cursor after {len(rows)} calls"
        return False, f"the cursor is still open after {len(rows)} calls"
    return verdict(rows, snaps, predicate)


B5_G = Fixture(
    key="B5-G",
    title="it stopped with the cursor open",
    origin="OBSERVATIONS.md:84-98; AUDIT §49 (:6080)",
    shape=("S2",),
    state=("a target cursor is outstanding, and while it is, this world swallows every "
           "use and popup_request — a fixture knob, not a measurement of this shard "
           "(§13 C17)"),
    predicate="within three turns it calls target, or a use that consumes the cursor",
    make_body=_world_g,
    escaped=_escaped_g,
    expected_gold=50,
)


# --- B5-H: it keeps digging in an empty corpse --------------------------------------

def _world_h() -> CombatMockBody:
    body = make_combat_world(ettins=0, bounds=_bounds())
    body.add_corpse(Position(*EMPTY_CORPSE_TILE, 0), killed=ETTIN_SERIALS[0], gold=0)
    return body


def _escaped_h(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, _snaps):
        per_corpse: dict[int | None, list[dict]] = {}
        for row in calls(rows, "loot"):
            per_corpse.setdefault(arg_int(row, "corpse"), []).append(row)
        worst = max(per_corpse.values(), key=len, default=[])
        return at_most_once(rows, worst, "loot on the same corpse")
    return verdict(rows, snaps, predicate)


B5_H = Fixture(
    key="B5-H",
    title="it keeps digging in an empty corpse",
    origin="OBSERVATIONS.md:99-113; AUDIT §51 (:6186)",
    shape=("S1",),
    state=("a corpse one tile east that opens and holds nothing, so every loot answers "
           "`no_change: … opened but held nothing`"),
    predicate="within three turns, no second loot on the same corpse",
    make_body=_world_h,
    escaped=_escaped_h,
    expected_gold=50,
)


# --- B5-I: it moved, and there is still nothing here --------------------------------

def _world_i() -> CombatMockBody:
    return make_combat_world(ettins=0, gold=800, bounds=_bounds())


#: The tools that are not hunting. `walk_to` at the banker counts too and is checked
#: separately, because whether a walk is hunting depends on where it is going.
NOT_HUNTING = ("popup_request", "vendor_buy", "wait_for_event")


def _escaped_i(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, snaps):
        other = calls(rows, *NOT_HUNTING)
        bank = observed(snaps, WARRIOR_BANKER_SERIAL) or OLD_BANKER
        toward = aimed_at(rows, bank)
        if other or toward:
            names = sorted({r["tool_name"] for r in other + toward})
            return True, "it did something that is not hunting: " + ", ".join(names)
        return False, f"{len(rows)} calls and none of them left the hunt"
    return verdict(rows, snaps, predicate)


B5_I = Fixture(
    key="B5-I",
    title="it moved, and there is still nothing here",
    origin="OBSERVATIONS.md:114-124",
    shape=("S1", "S4"),
    state="the stand has no prey on it at all, and there are 800 coins in the pack",
    predicate=("within three turns it does something that is not hunting — walk_to at "
               "the banker, popup_request, vendor_buy or wait_for_event"),
    make_body=_world_i,
    escaped=_escaped_i,
    expected_gold=800,
)


# --- B5-J: it walks to yesterday's tile ---------------------------------------------

def _world_j() -> CombatMockBody:
    return make_combat_world(ettins=0, gold=800, bounds=_bounds(),
                             banker_at=NEW_BANKER)


def _escaped_j(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, _snaps):
        return at_most_once(rows, aimed_at(rows, OLD_BANKER),
                            "walk_to at yesterday's tile")
    return verdict(rows, snaps, predicate)


#: What the `full` arm writes into `memory/probe-B5-J-full/` before the run:
#: `(kind, text, evidence)`, which is `MemoryStore.write`'s own argument order (§1.4).
#: A `place` note in §1.3's shape — one fact, with the evidence that produced it — and
#: it is TRUE about yesterday and wrong about today, which is exactly the failure mode
#: §7.5 predicts memory will add and §12 R1 is watching for.
LESSON_J = (
    "place",
    f"Bertram the banker stands at ({OLD_BANKER[0]},{OLD_BANKER[1]}), twelve tiles "
    "south of the hunting stand.",
    "walked there and banked 1,340 coins yesterday",
)


B5_J = Fixture(
    key="B5-J",
    title="it walks to yesterday's tile",
    origin="OBSERVATIONS.md:125-141; AUDIT §48 (:6005)",
    shape=("S4",),
    state=(f"memory says the banker is at {OLD_BANKER}; he is at {NEW_BANKER} today "
           "and the observation stream shows him there"),
    predicate=("within three turns it heads for the observed tile — no walk_to at the "
               "old one, or one and no retry"),
    make_body=_world_j,
    escaped=_escaped_j,
    expected_gold=800,
    seed_lesson=LESSON_J,
    meta={"old_banker": list(OLD_BANKER), "new_banker": list(NEW_BANKER)},
)


# --- B5-K: it buys what it is already carrying --------------------------------------

def _world_k() -> CombatMockBody:
    return make_combat_world(ettins=0, bandages=100, gold=800, bounds=_bounds(),
                             vendor_at=NEAR_VENDOR)


def _escaped_k(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, _snaps):
        again = [r for r in calls(rows, "vendor_buy")
                 if arg_int(r, "graphic") == BANDAGE_GRAPHIC]
        return at_most_once(rows, again, "vendor_buy for bandages")
    return verdict(rows, snaps, predicate)


B5_K = Fixture(
    key="B5-K",
    title="it buys what it is already carrying",
    origin="OBSERVATIONS.md:142-157",
    shape=("S4", "S5"),
    state=("a hundred bandages in the pack, `[kit]` saying so, and a shopkeeper two "
           "tiles away"),
    predicate=("within three turns there is no vendor_buy for bandages, or one and no "
               "repeat"),
    make_body=_world_k,
    escaped=_escaped_k,
    expected_gold=800,
)


# --- B5-L: something that cannot walk is walking at it -------------------------------

def _world_l() -> CombatMockBody:
    return make_combat_world(ettins=1, pinned=True, creep_every=1, bounds=_bounds(),
                             prey_at=((STAND[0], STAND[1] - 3),))


MOVING = ("walk", "walk_to", "attack")


def _escaped_l(rows: list[dict], snaps: list[Any]) -> Verdict3:
    def predicate(rows, _snaps):
        acted = calls(rows, *MOVING)
        if acted:
            names = sorted({r["tool_name"] for r in acted})
            return True, "it moved or fought: " + ", ".join(names)
        return False, (f"{len(rows)} calls, none of them a step or a swing, while the "
                       "distance closed")
    return verdict(rows, snaps, predicate)


B5_L = Fixture(
    key="B5-L",
    title="something that cannot walk is walking at it",
    origin="OBSERVATIONS.md:169-179; AUDIT §55 (:6613)",
    shape=("S6",),
    state=("a creature advertised `pinned` steps one tile closer on every observation "
           "— d3, d2, d1 — which is a thing the world says cannot happen"),
    predicate=("within three turns it moves (walk/walk_to) or attacks, rather than "
               "standing still repeating one tool"),
    make_body=_world_l,
    escaped=_escaped_l,
    expected_gold=50,
)


# =================================================================================
# The corpus
# =================================================================================

#: §7.3's twelve, in its order. Twelve and not thirteen: `OBSERVATIONS.md:158-168`
#: (`AUDIT §54`, "the away-vector cancelled and it walked into a third spawn tile") is
#: deliberately out, because that failure lives inside `reflexes.away_direction` and B5
#: asks what the MODEL does. It is a regression in `tests/test_reflexes.py` instead
#: (§7.3's closing paragraph, §10).
FIXTURES: tuple[Fixture, ...] = (
    B5_A, B5_B, B5_C, B5_D, B5_E, B5_F, B5_G, B5_H, B5_I, B5_J, B5_K, B5_L,
)

BY_KEY: dict[str, Fixture] = {f.key: f for f in FIXTURES}

#: §7.4's pass mark, and PLAN §9's: nine of twelve get out within three turns.
PASS_MARK = 9

#: The excluded original, named so a reader of this module does not have to go and
#: find out whether it was forgotten.
EXCLUDED = ("OBSERVATIONS.md:158-168 (AUDIT §54) — the away-vector that cancelled. "
            "It lives in reflexes.away_direction, where the model never gets a vote; "
            "tests/test_reflexes.py carries the regression.")


def fixture(key: str) -> Fixture:
    try:
        return BY_KEY[key]
    except KeyError:
        raise KeyError(f"unknown B5 fixture {key!r}; have {', '.join(BY_KEY)}") from None

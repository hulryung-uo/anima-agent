"""`Task` — a skill's reason for existing, with an EXECUTABLE success condition (§4.1).

Task contract 2 (§11): this module owns `Task`'s fields and the signature of
`succeeded`. That signature is `(rows, snaps) -> bool` and **model text is forbidden in
it**, which is the same discipline `escaped()` is held to (PHASE2-IMPL §11 contract 3)
and for the same reason: a predicate that reads what the model said about the world is
scoring the model's opinion of itself. Everything a predicate here looks at is either a
harness-written row (`skill_steps.jsonl`, whose `outcome_kind` the runtime computes from
the primitive and not from the skill — §2.6) or an observation.

**Three tasks, and they are §0.2's table.** 85.8% of a measured day is five verbs; one
of them is the identical seven-call block on all fourteen days, and the other two come
in a pair. So the three tasks are exactly those three blocks, and `HAND_SOURCES` below
holds our own DSL answer to each — the `hand` arm of B7 (§7.2), which exists to separate
"skills help" from "the authoring loop works". Writing the answers ourselves is
deliberate, and §13's third un-adopted criticism is where that is argued.

**Five fields §4.1 does not list, and why each is here.** §11 contract 2 gives this
module the field set, so these are decisions rather than drift:

- `arg_names` — §4.1 writes `args: dict`, a literal. `hunt_one(serial)` cannot have one:
  the prey's serial is not known until the world exists, and live it is whatever the
  gate just pinned. So `args` is a callable over the current snapshot, and the declared
  NAMES have to be carried separately — stage 3 needs them to build the do-nothing
  control with a matching signature (`noop_source`).
- `setup` — `bank_all(box)` needs an open bank box, and opening one is not part of the
  skill and never should be: §12 R1's answer to "a skill becomes a rule" is that the
  decision stays an argument. But something has to open it before either stage begins,
  and a task whose success condition is unreachable from its own world is not a task.
  It is a callable for the same reason `args` is — see `_bank_setup`, where the mock's
  fixed banker and the shard's are the whole of the argument.
- `calls` — §4.2 step 4 says "하네스가 스킬을 직접 N회 부른다 (N 은 Task 가 정한다)". This
  is that N. `hunt_one` is 3 because one kill is a coin flip against a mock that does not
  fight deterministically; `gear_up` is 1 because the second call has nothing to do.
- `prey` — `stage_warrior` returns a pocket with **no prey**, deliberately: stocking it
  is the day watcher's job and a gate is not a day. A task that needs something to fight
  says how much, and the gate pins that many before each of its two windows.
- `scenario` — §5.3's second exposure rule reads it ("오늘의 시나리오와 `task.json` 의
  시나리오가 같은 것"), so it is written into `task.json` from here rather than guessed by
  P3-E later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..anima2 import obsview

__all__ = [
    "Task", "TASKS", "HAND_SOURCES", "HAND_DESCRIPTIONS", "hand_metas", "NOOP_NAME", "by_name",
    "noop_source", "pack_gold", "worn_serials", "wearable_pack_serials",
]


# =====================================================================================
# the shape
# =====================================================================================

def _no_setup(_snap: Any) -> tuple:
    """A task whose world is already the world the skill needs. Most of them."""
    return ()


@dataclass(frozen=True)
class Task:
    """One thing a skill is supposed to be able to do, and how a machine tells."""

    #: Matches the skill's own name. `task.json` is written beside `skill.py` (§5.1) and
    #: a task whose name drifted from the skill it justifies would make that pair a lie.
    name: str
    #: One sentence, and it goes into the authoring prompt verbatim (§3.2). Written for
    #: a reader who has the tool list and nothing else.
    one_line: str
    #: Builds the world. A zero-argument callable rather than a prebuilt body, because
    #: §4.1 runs the same task three times and a mock that had already been fought in
    #: would make runs two and three measure a different thing than run one.
    world: Callable[[], Any]
    #: `(snapshot) -> dict` — the arguments the harness calls the skill with, read off
    #: the world just before the call. See the module docstring.
    args: Callable[[Any], dict]
    #: `(skill_steps rows, snapshots) -> bool`. Harness-owned facts only.
    succeeded: Callable[[list[dict], list[Any]], bool]
    #: What the task is expected to cost. Live this is body ticks; offline the loop free
    #: -runs and `SkillRun.ticks_used` falls back to wall seconds (`activities.ticks_for`
    #: 's own `tick_s == 0` convention), so offline it is a ceiling that almost never
    #: binds — which is honest, because offline there is nothing real to measure.
    max_ticks: int
    #: `(snapshot) -> ((tool, args), ...)` — the primitives the harness runs BEFORE the
    #: skill. A callable and not a literal for the same reason `args` is: the mock's
    #: banker stands on a known tile with a known serial and the shard's does not, and a
    #: setup that only worked in the mock would make stage 2 of the ladder untestable in
    #: the one place it is supposed to be real.
    setup: Callable[[Any], tuple[tuple[str, dict], ...]] = _no_setup
    #: The declared argument names, in order.
    arg_names: tuple[str, ...] = ()
    #: §4.2 step 4's N.
    calls: int = 1
    #: §5.3's second exposure rule reads this.
    scenario: str = "warrior_day"
    #: How many hostiles the LIVE gate has to pin before each window (§4.2 step 1).
    #: `stage_warrior` returns with **no prey** on purpose — that is the day watcher's
    #: job, and the watcher belongs to a day. So a task that needs something to fight
    #: says how much, and `scripts/skill_gate.py` pins that many before the control's
    #: window and again before the skill's, so the two windows face the same pocket.
    #: Offline it is not read at all: `world()` already builds whatever it needs.
    prey: int = 0
    #: Free-form, written into `task.json`. Never read by a predicate.
    notes: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        """`task.json` (§5.1) — the data half, and it says what it left out.

        `world`, `setup` and `succeeded` are code. Serializing their names rather than
        pretending to serialize them is the honest form: a reader of `task.json` who
        wants the predicate reads this module, and the qualified name is the pointer.
        A list of setup calls written out as data would be worse than useless — it
        depends on the snapshot it was built from, so on disk it would be a record of
        one world claiming to be the rule.
        """
        return {
            "name": self.name,
            "one_line": self.one_line,
            "args": list(self.arg_names),
            "max_ticks": self.max_ticks,
            "calls": self.calls,
            "prey": self.prey,
            "scenario": self.scenario,
            # `setup` is code too, and `task.json` says so the same way it says it of
            # `world`/`succeeded` rather than serializing a snapshot-dependent list of
            # calls as if it were fixed data.
            "setup": getattr(self.setup, "__qualname__", repr(self.setup)),
            "notes": dict(self.notes),
            "code": {
                "module": __name__,
                "world": getattr(self.world, "__qualname__", repr(self.world)),
                "succeeded": getattr(self.succeeded, "__qualname__", repr(self.succeeded)),
            },
        }


#: §4.3's control. `noop` is not a task and not a library entry — it is the floor a real
#: skill's fitness has to clear, measured over the same window, and it exists because an
#: ABSOLUTE threshold is what anima2 was fooled by (`trajectory.py:330-347`: variants
#: with no pickaxe at all scored `produce_term` 610–630, all of it starting gold).
NOOP_NAME = "noop"


def noop_source(task: Task) -> str:
    """§4.3's `def noop(): return {}`, with `task`'s own signature.

    The signature has to match or the control could not be called where the skill is
    called, and a control measured on a different window measures nothing.
    """
    params = ", ".join(task.arg_names)
    return f"def {NOOP_NAME}({params}):\n    return {{}}\n"


# =====================================================================================
# what a predicate is allowed to look at
# =====================================================================================

def _obs(snap: Any) -> Any:
    return getattr(snap, "obs", None)


def pack_gold(snap: Any) -> int:
    """Coins in the backpack, off the observation. `0` when there is nothing to read."""
    from ..obs.labels import graphic_name
    obs = _obs(snap)
    if obs is None:
        return 0
    bp = obsview.pack_serial(obs)
    if bp is None:
        return 0
    return sum(i.amount for i in obs.items
               if i.container == bp and graphic_name(i.graphic) == "gold")


def banked_gold(snap: Any) -> int:
    obs = _obs(snap)
    return 0 if obs is None else int(obsview.banked_amount(obs) or 0)


def worn_serials(snap: Any) -> set[int]:
    """What the character is wearing, minus the two container layers.

    Same filter the `worn()` read primitive uses (`runtime.py`), for the same reason: a
    predicate that counted the backpack as gear would call an unarmed character armed.
    """
    from ..anima2.constants import BACKPACK_LAYER, BANKBOX_LAYER
    obs = _obs(snap)
    if obs is None:
        return set()
    return {i.serial for i in obs.items
            if i.container == obs.player.serial and i.layer
            and i.layer not in (BACKPACK_LAYER, BANKBOX_LAYER)}


def wearable_pack_serials(snap: Any) -> set[int]:
    """Everything in the pack that a layer can be inferred for — what `gear_up` is for.

    `activities.infer_layer` is the same table `equip` itself asks, so this predicate
    and the tool agree on what "wearable" means by construction rather than by a second
    list that would drift.
    """
    from ..body import activities as act
    obs = _obs(snap)
    if obs is None:
        return set()
    bp = obsview.pack_serial(obs)
    if bp is None:
        return set()
    return {i.serial for i in obs.items
            if i.container == bp and act.infer_layer(i.graphic) is not None}


def alive_serials(snap: Any) -> set[int]:
    obs = _obs(snap)
    if obs is None:
        return set()
    return {m.serial for m in obs.mobiles if m.hits > 0}


def _hostiles(snap: Any) -> list[Any]:
    """Every attackable mobile that is not us, by `judge.HOSTILE_NOTORIETY` (D34).

    **This read `notoriety in (5, 6) and m.hits > 0`, and both halves were wrong live.**
    Its own docstring said it was "the two `judge.HOSTILE_NOTORIETY` calls attackable",
    and `judge.HOSTILE_NOTORIETY` is `{3, 4, 5, 6}` (`judge.py:32`) — the same set
    `tools/v1.ATTACKABLE_NOTORIETY`, `body/reflexes.is_hostile` and
    `body/activities.py:1428` all use. **The staged Ettin reads 4**
    (`staging/warrior.py:946`, measured before the first B1 day), so this returned an
    empty list in a pocket with three pinned Ettins in it.

    The `hits > 0` clause was the second half of the same mistake, and this repository
    had already written it down: *"this bridge reports `hits=0/0` for every mobile the
    client has not asked a status bar for — the freshly pinned Ettin included"*
    (`staging/warrior.py:900`). anima2's spawner carried the identical clause and filled
    the pocket every three seconds until the warrior was buried; the note explaining
    that is four hundred lines from here.

    What it cost: `_first_hostile` handed `hunt_one` `{"serial": None}` and stage 2
    refused the call at the schema — `None is not of type 'string'` — so the hand-written
    `hunt_one` failed its live gate having never executed a line. Stage 1 passed 3/3
    because `MockBody` reports what the mock reports.
    """
    from ..anima2.constants import HOSTILE_NOTORIETY

    obs = _obs(snap)
    if obs is None:
        return []
    me = obs.player.serial
    return sorted((m for m in obs.mobiles
                   if m.serial != me and m.notoriety in HOSTILE_NOTORIETY),
                  key=lambda m: m.serial)


# =====================================================================================
# the three worlds (§0.2's table, one world each)
# =====================================================================================

#: How close the banker has to be before it will answer. `popup_request`'s own reach,
#: and the tile itself is occupied, so `walk_to` is asked for the neighbour.
_BANKER_REACH = 2


def _bank_setup(snap: Any) -> tuple[tuple[str, dict], ...]:
    """Walk to the banker and say the word. Two calls, and neither is a constant.

    The banker is found by NAME in the observation rather than by a serial: the mock
    stages `Bertram the banker` at a fixed tile with a fixed serial and the shard stages
    whatever ServUO named it, twelve tiles up the +y ray, wherever the ground allowed
    (`staging/warrior.py::SHOPS`). A setup written against the mock's constants would
    pass stage 1 forever and fail stage 2 the first time it ran.

    And it says "bank" rather than asking for the context menu, because the menu's Open
    Bankbox INDEX is a number that has to be read back from a `popup_request` result
    (`test_canned_bank_trip.py` fixes it at 1 and says why it can: "a canned sequence has
    nobody to read it"). A setup is a fixed list of calls with nobody to read it either.
    Both routes open the box — `test_canned_bank_trip.py` proves the pair — and only one
    of them is expressible here.
    """
    obs = _obs(snap)
    if obs is None:
        return ()
    banker = next((m for m in obs.mobiles if "banker" in (m.name or "").lower()), None)
    if banker is None:
        return (("say", {"text": "bank", "mode": "normal"}),)
    return (
        ("walk_to", {"x": banker.pos.x, "y": banker.pos.y, "reach": _BANKER_REACH}),
        ("say", {"text": "bank", "mode": "normal"}),
    )


def _gear_world() -> Any:
    """A resurrected warrior with its suit in its pack: B5-E's state, and the state
    every live day starts in (`staging/warrior.py` hands the gear back armed-in-pack)."""
    from ..anima2.mock_ext import make_combat_world
    return make_combat_world(ettins=0, stow_gear=True, gold=50, bandages=3)


def _hunt_world() -> Any:
    """Armed, armoured, one pinned ettin. `CombatMockBody`'s fight is NOT deterministic
    (`_creatures_act`), which is exactly why §4.1 runs the same world three times."""
    from ..anima2.mock_ext import make_combat_world
    return make_combat_world(ettins=1, gold=0, bandages=3)


def _bank_world() -> Any:
    """250 coins in the pack and a banker twelve tiles up the +y ray."""
    from ..anima2.mock_ext import make_combat_world
    return make_combat_world(ettins=0, gold=250, bandages=3)


# =====================================================================================
# the three predicates
# =====================================================================================

def _geared_up(rows: list[dict], snaps: list[Any]) -> bool:
    """Everything wearable that was in the pack is now being worn.

    Read off the observation and not off `put_on`: the skill returns the serials it
    THINKS it put on, and §2.6's whole argument is that a skill does not get to declare
    its own success.
    """
    if not snaps:
        return False
    wanted = wearable_pack_serials(snaps[0])
    if not wanted:
        return False
    return wanted <= worn_serials(snaps[-1])


def _hunted_one(rows: list[dict], snaps: list[Any]) -> bool:
    """A hostile that was alive before is not alive now, and its coins are in the pack.

    Two conditions rather than one, and the second is the load-bearing half: a kill with
    no loot leaves the corpse on the ground and the day no richer, and B1 day 5 is what
    a corpse nobody emptied costs later (`staging/warrior.py`: eight `loot` calls on the
    previous day's leftovers, 496 gold before its own first kill).
    """
    if len(snaps) < 2:
        return False
    before = {m.serial for m in _hostiles(snaps[0])}
    if not before:
        return False
    if before <= alive_serials(snaps[-1]):
        return False
    return pack_gold(snaps[-1]) > pack_gold(snaps[0])


def _banked_all(rows: list[dict], snaps: list[Any]) -> bool:
    """The coins moved from the pack into the box, and none stayed behind.

    `banked_gold` is `obsview.banked_amount`, which is the same reading
    `judge.bank_deposit` scores a day on — one place where "how much is in the box" is
    decided, which is the rule `kb/tools.py:17-19` states for rankings and which applies
    here for the same reason.
    """
    if len(snaps) < 2:
        return False
    carried = pack_gold(snaps[0])
    if carried <= 0:
        return False
    return pack_gold(snaps[-1]) == 0 and banked_gold(snaps[-1]) >= carried


# =====================================================================================
# the three tasks
# =====================================================================================

def _no_args(_snap: Any) -> dict:
    return {}


def _first_hostile(snap: Any) -> dict:
    """The prey, by serial. **The skill does not choose it** — §12 R1's design answer:
    "결정 인자는 스킬이 못 고른다", and a `hunt_one` that picked its own target would be
    `decide_mode` with a new file extension."""
    foes = _hostiles(snap)
    return {"serial": f"0x{foes[0].serial:08X}"} if foes else {"serial": None}


def _open_box(snap: Any) -> dict:
    """The bank box the setup just opened, by serial off the observation."""
    obs = _obs(snap)
    serial = None if obs is None else obsview.bank_serial(obs)
    return {"box": None if serial is None else f"0x{serial:08X}"}


GEAR_UP = Task(
    name="gear_up",
    one_line=("Put on everything in the backpack that can be worn and is not already "
              "worn. Return the serials it put on."),
    world=_gear_world,
    args=_no_args,
    succeeded=_geared_up,
    # Seven `equip`s. The live measurement is `meta.per_tool`'s own: `equip` is the
    # cheapest of the five verbs and the whole block fits well inside one `walk_to`
    # deadline, which is what `SKILL_TICK_CAP` is set from.
    max_ticks=40,
    arg_names=(),
    calls=1,
    notes={"absorbs": "equip ×7", "measured_per_day": 7, "days_measured": 14},
)

HUNT_ONE = Task(
    name="hunt_one",
    one_line=("Fight the mobile whose serial you are given until it is dead, then loot "
              "its corpse. Return whether it died and how many corpses were emptied."),
    world=_hunt_world,
    args=_first_hostile,
    succeeded=_hunted_one,
    # `attack` alone averages 16.8 s live (`meta.per_tool`, 286,129 ms / 17), so this is
    # the task §12 R11 names as the least certain of the three: it is the biggest
    # saving in B7's prediction and the one nearest the cap.
    max_ticks=150,
    arg_names=("serial",),
    calls=3,
    # Three calls need three things to kill. Live they are pinned on three of the four
    # `DIAGONALS` the pocket allows (`staging/warrior.py`); offline `_hunt_world` stages
    # one and the three runs of stage 1 each get a fresh world.
    prey=3,
    notes={"absorbs": "attack + loot", "measured_per_day": 30.2,
           "risk": "PHASE3-IMPL §12 R11 — half of B7's predicted saving is this task"},
)

BANK_ALL = Task(
    name="bank_all",
    one_line=("Move every gold stack from the backpack into the open container whose "
              "serial you are given. Return the amounts moved."),
    world=_bank_world,
    args=_open_box,
    succeeded=_banked_all,
    max_ticks=60,
    setup=_bank_setup,
    arg_names=("box",),
    calls=1,
    notes={"absorbs": "pick_up + drop_into", "measured_per_day": 9.2,
           "setup": "the box has to be open before either stage begins"},
)

#: Registry order is §0.2's order of measured cost, which is also the order §11's
#: completion criterion names them in.
TASKS: tuple[Task, ...] = (GEAR_UP, HUNT_ONE, BANK_ALL)


def by_name(name: str) -> Task:
    for task in TASKS:
        if task.name == name:
            return task
    raise KeyError(f"no task named {name!r} — have {[t.name for t in TASKS]}")


# =====================================================================================
# the `hand` arm (§7.2)
# =====================================================================================
#
# Our own DSL answer to each of the three. B7's `hand` arm runs these; the `authored`
# arm runs whatever §3's loop writes for the same `Task`, and **the difference between
# the two arms is the whole benchmark** — `authored ≈ hand` says the authoring loop
# works, `hand < none` with `authored ≈ none` says skills work and the loop does not.
#
# They are written to §2.3 as it is ENFORCED and not as §2.6's worked example is typed:
# that example uses a set comprehension and `.append`, and both are refused (`SetComp`
# is not on §2.3's node list and `.append` is not one of its three attributes). §12 R10
# is why that is a finding rather than a reason to widen the DSL.

_GEAR_UP_SOURCE = '''
def gear_up():
    worn_now = [w["graphic"] for w in worn()]
    put_on = []
    for item in pack():
        if item["layer"] is None or item["graphic"] in worn_now:
            continue
        r = equip(serial=item["serial"], layer=None)
        if r.kind == "interrupted":
            return {"note": "a reflex took the body", "put_on": put_on}
        if r.kind == "done":
            put_on = put_on + [item["serial"]]
    return {"put_on": put_on}
'''

_HUNT_ONE_SOURCE = '''
def hunt_one(serial):
    r = war_mode(on=True)
    fight = attack(serial=serial, max_seconds=60)
    if fight.kind != "killed":
        return {"killed": False, "why": fight.text}
    took = 0
    for body in corpses(max_dist=2):
        if body["mine"]:
            loot(corpse=body["serial"], what="valuables")
            took = took + 1
    return {"killed": True, "corpses": took, "war": r.kind}
'''

#: `drop_into` takes `container` and `serial`, and `serial=None` means "the thing you
#: are holding" (`test_canned_bank_trip.py::DEPOSIT`). So the pair is `pick_up` then
#: `drop_into`, which is exactly the `pick_up drop_into` bigram §0.2 counted 63 times.
_BANK_ALL_SOURCE = '''
def bank_all(box):
    moved = []
    n = 0
    while n < 8 and ticks_left() > 10:
        n = n + 1
        coins = [i for i in pack() if i["name"] == "gold"]
        if not coins:
            return {"moved": moved, "left": 0}
        lift = pick_up(serial=coins[0]["serial"], amount=None)
        if lift.kind != "done":
            return {"moved": moved, "stopped": lift.kind}
        put = drop_into(container=box, serial=None)
        if put.kind != "done":
            return {"moved": moved, "stopped": put.kind}
        moved = moved + [coins[0]["amount"]]
    return {"moved": moved, "left": len([i for i in pack() if i["name"] == "gold"])}
'''

HAND_SOURCES: dict[str, str] = {
    "gear_up": _GEAR_UP_SOURCE,
    "hunt_one": _HUNT_ONE_SOURCE,
    "bank_all": _BANK_ALL_SOURCE,
}

#: The `skill.md` body of each (§5.1: the prose IS `ToolSpec.description`, no second
#: copy). PHASE2-IMPL §1.4's discipline holds — say what it does, never when to use it,
#: because "when to use it" written into a tool description is §12 R1's rule by another
#: route.
HAND_DESCRIPTIONS: dict[str, str] = {
    "gear_up": ("Put on everything in your backpack that is worn somewhere and that you "
                "are not already wearing. Returns the serials it put on. Does nothing "
                "if the pack has nothing wearable."),
    "hunt_one": ("Attack the mobile you name until it is dead, then empty the corpses "
                 "within two tiles that are yours. Returns whether it died and how many "
                 "corpses it emptied. You choose the target; this does not."),
    "bank_all": ("Move every stack of gold in your backpack into the container you name, "
                 "one lift and one drop each. Returns the amounts it moved and how many "
                 "stacks are left. The container has to be open already."),
}


def hand_metas() -> dict[str, Any]:
    """`SkillMeta` for each hand-written skill. A function rather than a module-level
    dictionary so that importing `tasks` does not import `spec` — `skill_gate.py` wants
    both, `scripts/curriculum.py` (P3-E) will want only this module's data half."""
    from .spec import SkillArg, SkillMeta
    out = {}
    for task in TASKS:
        out[task.name] = SkillMeta(
            name=task.name,
            description=HAND_DESCRIPTIONS[task.name],
            args=tuple(SkillArg(name=a, type="serial") for a in task.arg_names),
            version=1,
            extra={"author": "human", "task": task.name},
        )
    return out

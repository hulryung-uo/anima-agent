"""Raise anima2's warrior village, minus the warrior (PHASE1-IMPL §8.1, §8.2).

`village.py:3398-3654` is two things wedged into one function: a **staging** half that
puts a character, four shops and a supply of prey on a real shard, and a **brain** half
(`WarriorLife`, `_run_worker`, the knobs, the telemetry) that decides what to do with
them. This file is the first half and nothing else. That split is the entire premise of
B1: the fixture is anima2's, verbatim and paid for, and the only variable is the brain.

So every number here is a citation, not a choice:

* `HUNTING_SPOT = (2587, 408)` (`profession.py:144`) — a z=15 plateau with real ground
  in all eight directions, ~66 tiles off the trade corridor and colliding with no other
  calibrated pool.
* `VENDOR_GAP 12` / `VENDOR_MIN_GAP 3` / `PREY_GAP 2` (`village.py:3315-3320`).
* Str 200 → Dex 125 → Hits 150, **in that order** (`village.py:3492-3502`): non-AOS
  `PlayerMobile.HitsMax` is a getter over `RawStr / 2 + 50`, so raising Str is what moves
  the ceiling and a `[Set Hits` issued first clamps to the old one. Fifteen live anima2
  days ran 25 HP short of what they thought they had granted.
* `IronWorker`, not Weaponsmith; `Blacksmith`, not Armorer (`village.py:3536-3568`).
  ServUO picks a Weaponsmith's extra stock with `Utility.Random(3)` and an Armorer's with
  `Utility.Random(4)`, fixed for that NPC's life — so half of all staged Armorers do not
  sell plate at all. What anima2's docs recorded as "vendor buys stall intermittently
  (~50% of runs)" was a random stock table, and the brain was right all along.
* **Wipe first, then stage** (`village.py:3479-3483`), at `z=0` because `command_area`
  targets ground and ServUO's `LandTarget` overwrites the sent z with
  `map.GetAverageZ(x, y)` before anything reads it. Items as well as mobiles — see
  `WIPE_COMMANDS`, the one place this file knowingly does MORE than the original.
* **No prey at staging time** (`village.py:3575-3593`). `gm.stage` puts the suit and the
  blade in the *pack*; only a running body can put them on. anima2 stood a naked
  character next to two pinned Ettins and lost three consecutive live days to it — twice
  bleeding out mid-run with 103 unused bandages, once with the tape opening `DEAD at
  first observation`. The prey watcher below fills the pocket once the blade is on.

Two things this adds over the original, and both come from POC-IMPL §10.3's discipline
that `staging/shard.py` established: **every GM return value is checked** (a `[Set` from
too far away answers "That is too far away" and returns False, and a staging step that
quietly did nothing produces an episode that reads as a model failure), and **the
bridge's own stderr is grepped for its map data** (without it a `WalkTo` is accepted,
queued, and never advanced — a whole day of a model that will not walk, §D23).

### The trust boundary, moved on purpose (C30)

POC-IMPL §10.3 closed the GM before the agent started, because an open GM session during
an episode makes it impossible to say afterwards which of the two moved the gold. B1
cannot do that — anima2's day needs prey topped up for 1200 ticks — so §8.2 replaces the
boundary rather than dropping it:

1. The **unrestricted** GM does staging and is then closed. Everything it did happened
   before the model's first tick and is a fact about the fixture.
2. The GM that lives through the day is a fresh session behind `GuardedGm`, which can
   issue exactly three commands (`[Add <prey>`, `[Set CantWalk true`, `[Delete`) plus the
   `[Get CantWalk` readback and its own `[Go`, and which raises `AssertionError` on any
   command aimed at the character's serial.
3. Both sessions write every command they issue to `gm_commands.jsonl` with the day tick
   on it, so "who moved the gold" is answered mechanically after the fact instead of
   argued.
"""

from __future__ import annotations

import errno
import json
import os
import signal
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Callable

from ..anima2.constants import SWORD_GRAPHICS, WEAPON_LAYER
from ..body.reflexes import is_hostile
from ..anima2.control import GmControl
from ..anima2.ipc_body import ResilientIpcBody, default_bridge_path
from ..anima2.live_common import (
    GM_RELOGIN_COOLDOWN_S,
    enforce_gold_provenance,
    fresh_suffix,
    login_throttle,
)
from ..anima2.uomap import find_warrior_stand, walkable_run
from .shard import (
    DEFAULT_DATA_DIR,
    LOG_SETTLE_S,
    MAP_LOADED,
    PUMP_MS,
    RESPONSE_TIMEOUT_S,
    SETTLE_AFTER_GM,
    SETTLE_AFTER_STAGE,
    StagingFailed,
)

#: `profession.py:144`. The pocket every anima2 warrior day was fought in.
HUNTING_SPOT: tuple[int, int] = (2587, 408)

#: `village.py:3315-3316`. How far out a shop is placed, and the shortest ray on which
#: that leg is reported as impossible rather than merely tight.
VENDOR_GAP = 12
VENDOR_MIN_GAP = 3

#: `village.py:3320`. Two, so all eight of the stand's neighbours stay walkable — a
#: pinned creature is a permanent wall and every route out of the pocket crosses one.
PREY_GAP = 2

#: `village.py:3369`. How many live hostiles the pocket is kept stocked with.
PREY_TARGET = 2
PREY = "Ettin"

#: §8.2. The watcher's own beat. `village.py:3711` scales this with the roster; ours is
#: one, so it is the base value.
PREY_CYCLE_S = 3.0

#: `survival.py:51`, and the radius the top-up counts to for the reason §8.2 gives: it is
#: the distance the warrior's own reflex calls danger, so counting to it asks the
#: question the top-up is actually about. Three ettins in melee is a different fight from
#: two, and anima2's four-death day was `prey_target = 2` with `foes=d1,d1,d1`.
HOSTILE_SCAN_RANGE = 6

#: `profession.py:151-155` — the swordsman's skills, at GM.
WARRIOR_SKILLS: dict[str, float] = {
    "Swordsmanship": 100, "Tactics": 100, "Anatomy": 100, "Healing": 100}

#: `village.py:3239-3241`. A full plate suit and a Katana; the bandages are separate
#: because they are a count rather than a presence.
WARRIOR_KIT: tuple[str, ...] = ("Katana", "PlateChest", "PlateLegs", "PlateArms",
                                "PlateGloves", "PlateGorget", "PlateHelm")
WARRIOR_BANDAGES = 100

#: `village.py:3492-3502`, and the order is the point — see the module docstring.
STAT_COMMANDS: tuple[str, ...] = ("[Set Str 200", "[Set Dex 125", "[Set Hits 150")

#: What `enforce_gold_provenance` leaves and `[AddToPack Gold 50` puts back: a reserve
#: small enough to re-arm a lost blade and too small to bank instead of hunting.
SEED_GOLD = 50

#: The character's name on the shard. anima2 called it `Bram{i}`; a roster of one that is
#: not anima2's brain should not borrow anima2's name.
CHARACTER_NAME = "Anima"

#: `village.py:3479-3483`. Three shrinking squares, cleared before anybody is placed in
#: them, at `z=0` because `LandTarget` overwrites the sent z anyway.
WIPE_RADII: tuple[int, ...] = (20, 12, 6)
WIPE_Z = 0

#: **`[WipeItems` as well as `[WipeNPCs`, which `village.py` does not do.** anima2 wiped
#: only mobiles, and B1 day 5 shows what that costs across days: its first eight `loot`
#: calls opened corpses left by day 4 and took **496 gold out of them before its own
#: first kill**. `enforce_gold_provenance` deletes the coins a character arrives with so
#: that everything later is earned; a pocket that keeps the previous day's corpses
#: defeats that guarantee from outside the character. Added AFTER B1's five days ran, so
#: no recorded run is affected by it — the days are recorded with the contamination they
#: had (`docs/RUNS.md`).
WIPE_COMMANDS: tuple[str, ...] = ("[WipeItems", "[WipeNPCs")

#: `village.py:3536-3568`: role, the `[Add` argument, and the ray it is placed along.
SHOPS: tuple[tuple[str, str, tuple[int, int]], ...] = (
    ("weapon", "IronWorker", (1, 0)),
    ("healer", "Healer", (-1, 0)),
    ("banker", "Banker", (0, 1)),
    ("armorer", "Blacksmith", (0, -1)),
)

#: `village.py:3688-3698`. The four diagonals prey may be pinned on, in the order the
#: watcher uses them. Filtered at staging time by whether the ground actually allows a
#: round trip that far.
DIAGONALS: tuple[tuple[int, int], ...] = ((1, 1), (-1, -1), (1, -1), (-1, 1))

#: `stage_pinned_prey`'s own readback budget (`village.py:3323-3364`).
PIN_RETRIES = 2

#: PHASE2-IMPL §3.5, step 1. Staging writes it; the restart reads it and kills what is
#: still holding a socket. `IpcBody.spawn` calls `subprocess.Popen` without a process
#: group of its own (`anima2/ipc_body.py:302-310`), so a parent that dies of `SIGKILL`
#: leaves the bridge orphaned and alive — which is exactly the shape of a real crash
#: and is therefore what §8.1 deliberately does NOT clean up for us.
PIDS_NAME = "pids.json"

#: §3.5 step 2. `SIGTERM`, then this long, then `SIGKILL`. Two seconds is what the
#: bridge needs to close its socket politely; past that the shard's own
#: `NetState.Dispose` path (`PacketHandlers.cs:2489-2492`) will take the connection
#: away from it anyway when we log back in.
ORPHAN_TERM_GRACE_S = 2.0

#: §12 R6, and the reason this constant exists at all. `bridge.log` is opened in append
#: mode, so a restart that reused it would find the PREVIOUS process's `map data
#: loaded` immediately and declare the new bridge ready before it had read a single
#: map file. Each restart gets a numbered log of its own and `_check_bridge_data` reads
#: that one. Naming the trap here is the point: reusing the function is what makes the
#: bug silent.
RESTART_BRIDGE_LOG = "bridge-restart-{n}.log"

#: The commands the day's GM may issue at all (§8.2). Matched as a prefix, because
#: `[Add Ettin` carries its argument. `[Go` is on the list because `find_mobile_near`
#: reads the GM's own observation window and a GM that has drifted cannot see what it
#: just spawned — the same lesson `stage_pinned_prey`'s `approach` flag carries.
DAY_GM_COMMANDS: tuple[str, ...] = ("[Add ", "[Set CantWalk true", "[Delete", "[Get ",
                                    "[Go ", "[Self Set Hidden true")

#: PHASE3-IMPL §8.1 and §12 R6. The commands a **forced-state gate** may issue, and the
#: only context in which a GM may touch the character at all.
#:
#: The three gates exist because `recover_death`, `cure` and `reconnect` have never fired
#: — not in five live days, not on the mock, not in any of the 96 runs in this repo — and
#: anima2's answer to "does this path run" was never a benchmark: it was
#: `live_frame_overdue_gate.py`, which forces the state and watches one code path.
#:
#: Forcing the state means `[Kill` and `[Set Poison` aimed at the character, which is
#: precisely what `DAY_GM_COMMANDS` exists to forbid. So it is a **different list opened
#: by a different constructor** (`GuardedGm.for_gate`), and the guard is not turned off:
#: a gate GM that tried to hand the character gold would raise exactly as the day's does.
#: What is lifted is the player-targeting rule and nothing else — and only a run whose
#: `phase` is `"gate"` can lift it, so `gm_commands.jsonl` says which kind of run issued
#: every row. A gate counts toward no pass line (§8.1), and mixing one into a benchmark
#: day is what R6 is a mitigation for.
GATE_GM_COMMANDS: tuple[str, ...] = ("[Kill", "[Set Poison", "[Resurrect", "[Get ",
                                     "[Go ", "[Self Set Hidden true")


def warrior_kit(bandages: int = WARRIOR_BANDAGES) -> list[str]:
    """`village.py:3243-3266`'s kit, with the bandage count first."""
    return [f"Bandage {bandages}", *WARRIOR_KIT]


# --- the GM's paper trail (C30) --------------------------------------------------------

class GmJournal:
    """Every GM command this run issued, with the tick it was issued at.

    One file, appended by both GM sessions, so `gm_commands.jsonl` answers "who moved the
    gold" without anybody having to reason about it. `tick` comes from a callable rather
    than a number because staging happens before the day clock exists — those rows carry
    `null` and a `phase` of `"staging"`, which is exactly the distinction that matters.
    """

    def __init__(self, path: str | Path, tick: Callable[[], int | None] | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._tick = tick or (lambda: None)
        self._lock = threading.Lock()
        self.count = 0

    def record(self, phase: str, command: str, target: Any, ok: Any = None) -> None:
        row = {"phase": phase, "tick": self._tick(), "t": round(time.time(), 3),
               "command": command, "target": target, "ok": ok}
        line = json.dumps(row, ensure_ascii=False)
        with self._lock:
            self.count += 1
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")


class ForbiddenGmCommand(AssertionError):
    """The day's GM tried to do something only staging is allowed to do (§8.2)."""


class GuardedGm:
    """A `GmControl` narrowed to the three commands the prey watcher needs.

    The narrowing is enforced rather than documented, because the claim B1 rests on is
    that the gold in the box at the end of the day was *earned*, and a GM session that
    is alive while the model plays could falsify that claim in one command. Two rules:

    * a command aimed at the character's own serial raises `ForbiddenGmCommand`; and
    * a command outside `DAY_GM_COMMANDS` raises `ForbiddenGmCommand`.

    Both are `AssertionError` subclasses on purpose (§8.2 says `AssertionError`): they
    are not conditions to recover from, they are a bug in this file.
    """

    def __init__(self, gm: GmControl, journal: GmJournal, *, player_serial: int,
                 phase: str = "day", allowed: tuple[str, ...] = DAY_GM_COMMANDS,
                 guard: bool = True, may_target_player: bool = False):
        self.gm = gm
        self.journal = journal
        self.player_serial = player_serial
        self.phase = phase
        self.allowed = allowed
        self.guard = guard
        #: Only `for_gate` sets this, and only for `GATE_GM_COMMANDS`. It is a separate
        #: field rather than "guard off" because a forced-state gate still may not do
        #: the thing §8.2 is actually about — putting gold where the model can bank it.
        self.may_target_player = bool(may_target_player)

    @classmethod
    def for_gate(cls, gm: GmControl, journal: GmJournal, *, player_serial: int
                 ) -> "GuardedGm":
        """§8.1's GM: the six commands a forced-state gate needs, aimed at the character.

        The separate constructor is §12 R6's mitigation in code. `DAY_GM_COMMANDS` and
        `GATE_GM_COMMANDS` are disjoint except for the three read-only ones, so no
        argument to this class can turn a day's GM into a gate's — a caller has to name
        this method, and naming it stamps `phase: "gate"` on every row it writes.
        """
        return cls(gm, journal, player_serial=player_serial, phase="gate",
                   allowed=GATE_GM_COMMANDS, guard=True, may_target_player=True)

    def _check(self, command: str, target: Any) -> None:
        if not self.guard:
            return
        if (isinstance(target, int) and target == self.player_serial
                and not self.may_target_player):
            raise ForbiddenGmCommand(
                f"the day's GM may not target the character: {command!r} on "
                f"0x{target:08X} (§8.2)")
        if not command.startswith(self.allowed):
            raise ForbiddenGmCommand(
                f"the {self.phase}'s GM may not issue {command!r} — "
                f"allowed: {self.allowed} (§8.2)")

    def hide(self) -> None:
        self.journal.record(self.phase, "[Self Set Hidden true", None, True)
        self.gm.hide()

    def command_on(self, command: str, serial: int) -> bool:
        self._check(command, serial)
        ok = self.gm.command_on(command, serial)
        self.journal.record(self.phase, command, f"0x{serial:08X}", ok)
        return ok

    def command_at(self, command: str, x: int, y: int, z: int) -> bool:
        self._check(command, None)
        ok = self.gm.command_at(command, x, y, z)
        self.journal.record(self.phase, command, [x, y, z], ok)
        return ok

    def command_area(self, command: str, x1: int, y1: int, x2: int, y2: int,
                     z: int) -> bool:
        self._check(command, None)
        ok = self.gm.command_area(command, x1, y1, x2, y2, z)
        self.journal.record(self.phase, command, [x1, y1, x2, y2, z], ok)
        return ok

    def get_property_value(self, prop: str, serial: int, **kw: Any) -> Any:
        self._check(f"[Get {prop}", None)
        value = self.gm.get_property_value(prop, serial, **kw)
        self.journal.record(self.phase, f"[Get {prop}", f"0x{serial:08X}", value)
        return value

    def go(self, x: int, y: int) -> tuple[int, int, int]:
        self._check("[Go ", None)
        settled = self.gm.go(x, y)
        self.journal.record(self.phase, f"[Go {x} {y}", [x, y], list(settled))
        return settled

    def stage(self, serial: int, x: int, y: int, **kw: Any) -> tuple[int, int, int]:
        self._check("[Set X", serial)
        settled = self.gm.stage(serial, x, y, **kw)
        self.journal.record(self.phase, f"[stage {x} {y}", f"0x{serial:08X}",
                            list(settled))
        return settled

    def stage_npc(self, command: str, x: int, y: int, z: int, **kw: Any) -> Any:
        self._check(f"[Add {command}", None)
        npc = self.gm.stage_npc(command, x, y, z, **kw)
        self.journal.record(self.phase, f"[Add {command}", [x, y, z],
                            None if npc is None else f"0x{npc.serial:08X}")
        return npc

    def find_mobile_near(self, x: int, y: int, **kw: Any) -> Any:
        return self.gm.find_mobile_near(x, y, **kw)

    def close(self) -> None:
        self.gm.close()


# --- staging ---------------------------------------------------------------------------

@dataclass
class StagedWarrior:
    """The pocket, staged and handed over. The unrestricted GM is already gone."""

    ipc: Any
    serial: int
    account: str
    stand: tuple[int, int, int]
    shops: dict[str, dict]
    reach: dict[str, int]
    walled_in: list[str]
    diagonals: tuple[tuple[int, int], ...]
    journal: GmJournal
    bridge_log: Path
    gm_bridge_log: Path
    meta: dict = field(default_factory=dict)

    @property
    def healer_spot(self) -> tuple[int, int] | None:
        """Where a ghost should walk to be offered a resurrection (§3.2).

        `BaseHealer.OnMovement` offers a `ResurrectGump` to a ghost within two tiles, so
        a staged Healer really can bring the warrior back. anima2 spent four live days
        with `BACK ALIVE` at 0 because nothing was pointing at it.
        """
        healer = self.shops.get("healer")
        return None if healer is None else (healer["pos"][0], healer["pos"][1])


def stage_warrior(
    host: str = "127.0.0.1",
    port: int = 2594,
    *,
    bridge: str | None = None,
    data_dir: str | None = None,
    run_dir: str | Path,
    spot: tuple[int, int] = HUNTING_SPOT,
    bandages: int = WARRIOR_BANDAGES,
    gold: int = SEED_GOLD,
    suffix: str | None = None,
    account_prefix: str = "animawar",
) -> StagedWarrior:
    """§8.1, steps 1–10, with every return value checked.

    Returns with the unrestricted GM disconnected, the character standing armed-in-pack
    on its stand with exactly `gold` coins and nothing banked, four shops on the four
    rays the ground allows, and **no prey** — that is the watcher's job and it waits for
    the blade to be on.
    """
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    bridge = bridge or str(default_bridge_path())
    data_dir = data_dir or DEFAULT_DATA_DIR
    account = f"{account_prefix}{suffix or fresh_suffix()}"
    bridge_log = run_dir / "bridge.log"
    gm_bridge_log = run_dir / "gm_bridge.log"
    journal = GmJournal(run_dir / "gm_commands.jsonl")

    # 1. The stand. `find_warrior_stand` returns the nominal tile untouched when its four
    #    shop rays already clear `floor`, so the most-tested pocket this project has does
    #    not move; it returns None when nothing in range works, and staging a warrior in
    #    the middle of a lake is 1200 ticks of a character that cannot take one step.
    found = find_warrior_stand(0, spot[0], spot[1], want=VENDOR_GAP, floor=VENDOR_MIN_GAP)
    if found is None:
        raise StagingFailed(
            f"no walkable pocket near {spot} clears {VENDOR_MIN_GAP} tiles on all four "
            f"shop rays (uomap `find_warrior_stand`)")
    sx, sy = found

    # 2. The body. Same spawn arguments as `staging/shard.py`, for the same reasons.
    stderr: IO[Any] = open(bridge_log, "ab", buffering=0)
    ipc = ResilientIpcBody.spawn(
        host, port, account, account,
        bridge=bridge, pump_ms=PUMP_MS, response_timeout_s=RESPONSE_TIMEOUT_S,
        data_dir=data_dir, stderr=stderr)
    try:
        serial = ipc.ready["player"]["serial"]
        _check_bridge_data(bridge_log)
        # §3.5 step 1. Written the moment the bridge exists rather than at the end of
        # staging: a crash between here and the return would still leave an orphan, and
        # a `pids.json` that only lists successful stagings is a cleanup that works
        # everywhere except where it is needed.
        write_pids(run_dir, bridge_pid=_pid_of(ipc))
        login_throttle(GM_RELOGIN_COOLDOWN_S)

        gm_stderr: IO[Any] = open(gm_bridge_log, "ab", buffering=0)
        try:
            with GmControl.spawn(host, port, bridge=bridge, stderr=gm_stderr) as raw:
                # Staging is the UNRESTRICTED half: it may target the character, because
                # it happens before the model's first tick. It still records everything.
                gm = GuardedGm(raw, journal, player_serial=serial, phase="staging",
                               guard=False)
                staged = _stage_with_gm(gm, ipc, serial, sx=sx, sy=sy,
                                        bandages=bandages, gold=gold)
        finally:
            gm_stderr.close()

        # The GM is closed. Everything below is the world the agent will find.
        obs = None
        for _ in range(SETTLE_AFTER_GM):
            obs = ipc.observe()
        player = obs.player.pos
        gx, gy, gz = staged["stand"]

        meta = {
            "account": account,
            "player_serial": f"0x{serial:08X}",
            "requested_stand": [spot[0], spot[1]],
            "stand": [gx, gy, gz],
            "settled_pos": [player.x, player.y, player.z],
            "data_dir": data_dir,
            "bridge": bridge,
            "shard": f"{host}:{port}",
            "seed_gold": gold,
            "bandages": bandages,
            "character_name": CHARACTER_NAME,
            **{k: v for k, v in staged.items() if k != "stand"},
        }
        return StagedWarrior(
            ipc=ipc, serial=serial, account=account, stand=(gx, gy, gz),
            shops=staged["shops"], reach=staged["reach"],
            walled_in=staged["walled_in"], diagonals=tuple(
                tuple(d) for d in staged["diagonals"]),
            journal=journal, bridge_log=bridge_log, gm_bridge_log=gm_bridge_log,
            meta=meta)
    except BaseException:
        # A half-staged scene must not leave a character logged in: ServUO holds the
        # session and the next login for that account is refused.
        try:
            ipc.close()
        finally:
            stderr.close()
        raise


# --- the restart (PHASE2-IMPL §3.5) ----------------------------------------------------


def pids_path(run_dir: str | Path) -> Path:
    return Path(run_dir) / PIDS_NAME


def write_pids(run_dir: str | Path, *, bridge_pid: int | None = None,
               gm_pid: int | None = None) -> dict:
    """Merge what we know about this run's subprocesses into `pids.json` (§3.5).

    Merged rather than overwritten because the two bridges are spawned minutes apart
    and by different code paths, and a file that only ever holds the last one would
    leave the other orphaned exactly when a restart needs it gone.
    """
    path = pids_path(run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    current: dict[str, Any] = {}
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:  # pragma: no cover - a torn file is not a reason
            current = {}                                          # to fail to record
    current.setdefault("started_at", time.strftime("%Y-%m-%dT%H:%M:%S"))
    if bridge_pid:
        current["bridge_pid"] = int(bridge_pid)
    if gm_pid:
        current["gm_pid"] = int(gm_pid)
    path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    return current


def read_pids(run_dir: str | Path) -> dict:
    path = pids_path(run_dir)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:  # pragma: no cover - defensive
        return {}


def _pid_of(thing: Any) -> int | None:
    """The OS pid behind a body, a GM, or a raw `Popen`, whichever we were handed."""
    for getter in (lambda o: o.current_pid(),
                   lambda o: o._inner._proc.pid,  # noqa: SLF001 - IpcBody's own field
                   lambda o: o._proc.pid,         # noqa: SLF001
                   lambda o: o.body._proc.pid,    # noqa: SLF001 - GmControl -> IpcBody
                   lambda o: o.pid):
        try:
            pid = getter(thing)
        except Exception:  # noqa: BLE001 - each shape is tried, none is required
            continue
        if pid:
            return int(pid)
    return None


def reap(pid: int) -> None:
    """Clear `pid` if it is a zombie child of THIS process. Best effort, never raises.

    A dead process that nobody has waited on still answers `kill(pid, 0)`, so without
    this a bridge that obeyed `SIGTERM` would be reported as still alive and §8.2's
    `orphans` row would fail a restart that had in fact cleaned up. In production the
    orphan's parent is the process we killed, so init reaps it and this is a no-op —
    which is exactly why the case is easy to miss until something spawns the bridge
    from the same process that cleans it up.
    """
    try:
        os.waitpid(int(pid), os.WNOHANG)
    except (OSError, ChildProcessError):
        pass


def pid_alive(pid: int) -> bool:
    """`kill(pid, 0)`. `EPERM` counts as alive — somebody else owns it, but it is there."""
    reap(pid)
    try:
        os.kill(int(pid), 0)
    except OSError as exc:
        return exc.errno == errno.EPERM
    return True


def kill_orphans(run_dir: str | Path, *, grace_s: float = ORPHAN_TERM_GRACE_S,
                 poll_s: float = 0.1) -> dict:
    """§3.5 step 2: `SIGTERM`, two seconds, `SIGKILL`, and then CHECK.

    The check at the end is the part that matters. §8.2's `orphans` row asserts that no
    pre-restart bridge is alive, and it asserts it because a bridge still holding a
    socket is a second client for the same character — ServUO will hand the character
    to whichever logged in last (`PacketHandlers.cs:2489-2492`), and the loser keeps
    pumping observations at a body it no longer drives.

    Returns `{"pids": [...], "killed": [...], "alive": [...]}`. `alive` being non-empty
    is not raised here: `restart_check` is where a harness failure is declared, and it
    declares it with all eight rows in front of it rather than on the first one.
    """
    pids = [int(v) for k, v in (read_pids(run_dir) or {}).items()
            if k.endswith("_pid") and v]
    live = [pid for pid in pids if pid_alive(pid)]
    for pid in live:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:  # pragma: no cover - it died between the check and the signal
            pass
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline and any(pid_alive(p) for p in live):
        time.sleep(poll_s)
    for pid in [p for p in live if pid_alive(p)]:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:  # pragma: no cover
            pass
    time.sleep(poll_s)
    still = [pid for pid in live if pid_alive(pid)]
    return {"pids": pids, "killed": [p for p in live if p not in still], "alive": still}


def staged_from_meta(meta: dict) -> dict:
    """§3.5's "no new file is needed": `StagedWarrior`'s fields, out of `meta.json`.

    `stage_warrior` already writes every one of them (`:405-418`) because the run record
    needed them, so a restart reads the record instead of a second file that could
    disagree with it. The one thing this does NOT return is `ipc` — a body is a live
    connection and there is nothing to restore about the dead one.
    """
    stand = meta.get("stand") or [0, 0, 0]
    serial = meta.get("player_serial")
    return {
        "serial": int(str(serial), 16) if isinstance(serial, str) else int(serial or 0),
        "account": meta.get("account"),
        "stand": (int(stand[0]), int(stand[1]), int(stand[2])),
        "shops": dict(meta.get("shops") or {}),
        "reach": dict(meta.get("reach") or {}),
        "walled_in": list(meta.get("walled_in") or []),
        "diagonals": tuple(tuple(int(v) for v in d)
                           for d in (meta.get("diagonals") or ())),
        "data_dir": meta.get("data_dir"),
        "bridge": meta.get("bridge"),
    }


def restage_warrior(
    run_dir: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 2594,
    bridge: str | None = None,
    data_dir: str | None = None,
    seg: int = 1,
    meta: dict | None = None,
) -> tuple[StagedWarrior, dict]:
    """Log the same character back in — and stage NOTHING (§3.5).

    This is the half of §3.5 that is a refusal. A restart does not re-run `[WipeItems`
    (it would delete the day's own corpses and loot, and `looted_gold` would stop
    meaning anything), does not re-run `gm.stage` or `[Set Str` (the character would be
    healed and re-equipped mid-day by a GM), and above all does not re-run
    `enforce_gold_provenance` — the whole B1 claim is that the gold in the box was
    earned, and a GM deleting coins at tick 600 falsifies it from outside the character.

    So what happens here is only: kill the orphan bridge, wait out the shard's relogin
    cooldown, log in again, and check that the character that came back is the same one.

    Three facts make it work, all read out of ServUO's source rather than assumed
    (`Server/Network/PacketHandlers.cs:2474-2505`):

    1. "Account In Use" is only raised for a DIFFERENT character on the account
       (`check != m`). Ours has one character, so it can never fire.
    2. A live `NetState` on the same character is **disposed** and the new connection
       takes over — so even an orphan we failed to kill loses the character to us.
    3. The character comes back with the same serial, the same tile, the same pack and
       the same bank box. It is not a new character, and that is the entire reason B4
       is a benchmark about intention rather than about respawning.

    Returns `(scene, meta)` where `meta` is what §8.2 wants recorded — the orphan
    cleanup, the new bridge log, the relogin gap.
    """
    run_dir = Path(run_dir)
    meta = dict(meta or {})
    if not meta:
        meta_path = run_dir / "meta.json"
        if not meta_path.exists():
            raise StagingFailed(f"no meta.json in {run_dir} — nothing to restage from")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    staged = staged_from_meta(meta)
    if not staged["serial"]:
        raise StagingFailed(f"meta.json in {run_dir} has no player_serial")

    started = time.monotonic()
    orphans = kill_orphans(run_dir)

    bridge = bridge or staged["bridge"] or str(default_bridge_path())
    data_dir = data_dir or staged["data_dir"] or DEFAULT_DATA_DIR
    account = staged["account"]
    if not account:
        raise StagingFailed(f"meta.json in {run_dir} has no account to log back in as")

    # §12 R6. A NEW log file, and `_check_bridge_data` reads that one. Appending to
    # `bridge.log` would find the dead process's `map data loaded` on the first read.
    bridge_log = run_dir / RESTART_BRIDGE_LOG.format(n=seg)
    login_throttle(GM_RELOGIN_COOLDOWN_S)
    stderr: IO[Any] = open(bridge_log, "ab", buffering=0)
    ipc = ResilientIpcBody.spawn(
        host, port, account, account,
        bridge=bridge, pump_ms=PUMP_MS, response_timeout_s=RESPONSE_TIMEOUT_S,
        data_dir=data_dir, stderr=stderr)
    try:
        serial = ipc.ready["player"]["serial"]
        if int(serial) != int(staged["serial"]):
            # §3.5's last paragraph: a different serial is a different character, and a
            # day that keeps running on one produces a verdict that is a lie.
            raise StagingFailed(
                f"restart logged in as 0x{int(serial):08X} but the day was staged for "
                f"0x{staged['serial']:08X} — that is a different character")
        _check_bridge_data(bridge_log)
        write_pids(run_dir, bridge_pid=_pid_of(ipc))
    except BaseException:
        try:
            ipc.close()
        finally:
            stderr.close()
        raise

    scene = StagedWarrior(
        ipc=ipc, serial=int(serial), account=account, stand=staged["stand"],
        shops=staged["shops"], reach=staged["reach"], walled_in=staged["walled_in"],
        diagonals=staged["diagonals"],
        # The SAME `gm_commands.jsonl`: §3.5 says the restart's GM appends with
        # `phase: "restart"`, so the file answers "who moved the gold" across both
        # processes rather than one of them.
        journal=GmJournal(run_dir / "gm_commands.jsonl"),
        bridge_log=bridge_log, gm_bridge_log=run_dir / "gm_bridge.log",
        meta={**{k: v for k, v in meta.items()
                 if k in ("account", "player_serial", "stand", "shops", "reach",
                          "walled_in", "diagonals", "data_dir", "bridge", "shard",
                          "character_name")},
              "restarted": True})
    restart_meta = {
        "seg": seg,
        "orphan_bridges_killed": len(orphans["killed"]),
        "orphan_pids": orphans["pids"],
        "orphan_pids_alive": orphans["alive"],
        "restart_gap_s": round(time.monotonic() - started, 2),
        "restart_bridge_log": bridge_log.name,
        # §8.2's `bridge` row reads this rather than the file, so the evidence for the
        # check and the check itself travel together in `meta.json`. The tail only:
        # what the row asks is whether `map data loaded` appeared in the restart's OWN
        # log (§12 R6), and two thousand characters is far more than that needs.
        "restart_bridge_log_tail": bridge_log.read_text(errors="replace")[-2000:],
        "player_serial": f"0x{int(serial):08X}",
    }
    return scene, restart_meta


def _check_bridge_data(bridge_log: Path) -> None:
    """§10.3's fallback for the un-patched bridge — `staging/shard.py`'s, unchanged."""
    deadline = time.monotonic() + LOG_SETTLE_S
    text = ""
    while time.monotonic() < deadline:
        text = bridge_log.read_text(errors="replace")
        if MAP_LOADED in text:
            return
        time.sleep(0.1)
    raise StagingFailed(
        f"map data not loaded — WalkTo would queue routes and never advance them. "
        f"bridge.log tail: {text[-400:]!r}")


def _require(ok: bool, what: str) -> None:
    if not ok:
        raise StagingFailed(f"staging step failed: {what}")


def _stage_with_gm(gm: GuardedGm, ipc: Any, serial: int, *, sx: int, sy: int,
                   bandages: int, gold: int) -> dict:
    """§8.1 steps 4–9, in the original's order, with every return value checked."""
    gm.hide()

    # 4. WIPE, THEN STAGE. Prey is pinned and nothing removes it at exit, so pockets
    #    accumulate across runs: anima2's 2026-08-24 tapes opened `DEAD at first
    #    observation` twice, killed by the PREVIOUS run's ettins.
    for radius in WIPE_RADII:
        for command in WIPE_COMMANDS:
            _require(gm.command_area(command, sx - radius, sy - radius,
                                     sx + radius, sy + radius, WIPE_Z),
                     f"{command} r={radius}")

    # 5. Skills, kit, and the teleport that `stage`'s GM detour makes work for an
    #    account that has never been staged before.
    gx, gy, gz = gm.stage(serial, sx, sy, skills=WARRIOR_SKILLS,
                          items=warrior_kit(bandages))

    settled = None
    for _ in range(SETTLE_AFTER_STAGE):
        settled = ipc.observe()

    # 6. Str BEFORE Hits — see the module docstring.
    for command in STAT_COMMANDS:
        _require(gm.command_on(command, serial), command)
    _require(gm.command_on(f'[Set Name "{CHARACTER_NAME}"', serial), "[Set Name")

    # 7. Provenance: delete the ~1000 coins a fresh ServUO account arrives with, THEN
    #    seed. A carpenter once banked its arrival gold and the readout reported 940
    #    "earned" — an impressive headline that was false.
    enforce_gold_provenance(gm.gm, ipc, serial)
    gm.journal.record(gm.phase, "[Delete (gold provenance)", f"0x{serial:08X}", True)
    _require(gm.command_on(f"[AddToPack Gold {gold}", serial), f"[AddToPack Gold {gold}")

    # 8. The four shops, each at the last tile its ray can round-trip walk to. A flat 12
    #    was the layout for fifteen live days, and the pocket is a plateau ringed by
    #    cliffs: the banker stood 54 z above the warrior behind a `+10` step. Every one
    #    of those days ended `banked=0` with no vendor purchase ever made.
    reach = {role: walkable_run(0, gx, gy, dx, dy, VENDOR_GAP)
             for role, _add, (dx, dy) in SHOPS}
    walled_in = sorted(role for role, run in reach.items() if run < VENDOR_MIN_GAP)
    shops: dict[str, dict] = {}
    for role, add, (dx, dy) in SHOPS:
        run = reach[role]
        px, py = gx + dx * run, gy + dy * run
        npc = gm.stage_npc(add, px, py, gz, exclude={serial})
        shops[role] = {
            "npc": add,
            "requested": [px, py, gz],
            "reach": run,
            "serial": None if npc is None else f"0x{npc.serial:08X}",
            "serial_int": None if npc is None else npc.serial,
            "pos": [px, py, gz] if npc is None else [npc.pos.x, npc.pos.y, npc.pos.z],
        }

    # 9. NO PREY. See the module docstring; anima2 lost three live days to the reverse.

    # The diagonals a creature may be pinned on, decided here rather than in the watcher
    # so a walled pocket is a fact in `meta.json` rather than a surprise at tick 40.
    diagonals = [[dx * PREY_GAP, dy * PREY_GAP] for dx, dy in DIAGONALS
                 if walkable_run(0, gx, gy, dx, dy, PREY_GAP) >= PREY_GAP]
    if not diagonals:
        diagonals = [[PREY_GAP, PREY_GAP]]

    return {
        "stand": (gx, gy, gz),
        "shops": shops,
        "reach": reach,
        "walled_in": walled_in,
        "diagonals": diagonals,
        "settled_mobiles": 0 if settled is None else len(settled.mobiles),
        "gm_account": "hulryung",
    }


# --- the prey watcher (§8.2) -----------------------------------------------------------

def ready_to_fight(obs: Any, reflexes: Any) -> bool:
    """Is the character dressed enough to be given something to fight (§8.2)?

    `village.py:3179-3228`, translated to our two sources of truth. The bar is the
    **blade**, not the suit: `EquipWeapon` finishes first, an armed warrior can fight
    back, and waiting for six plate pieces would hand a layer the server may keep
    refusing a veto over the whole day.

    The second clause is the one anima2 paid for twice. Feeding a warrior that is
    *already losing* makes retreating futile by construction — it steps out of melee and
    two fresh full-HP creatures appear where it landed; after `Survive` was allowed to
    flee, the warrior died *faster* (t=461 → t=217) and never moved a tile. And the
    question is "is it healing", not "how full is it": `SurviveReflex` only enters the
    heal window below 0.40, so a warrior between the two — not healing, perfectly able to
    fight — was fed nothing and spent the rest of the day wandering (§1.2(b)).

    Unknown reads as NOT ready. A character we cannot see is one we must not feed to an
    Ettin, and the cost of being wrong is one cycle of delay.
    """
    if obs is None or obs.player.dead:
        return False
    me = obs.player.serial
    armed = any(i.container == me and i.layer == WEAPON_LAYER
                and i.graphic in SWORD_GRAPHICS for i in obs.items)
    if not armed:
        return False
    states = reflexes[1] if isinstance(reflexes, tuple) and len(reflexes) > 1 else {}
    return not (states.get("survive") or {}).get("healing", False)


def stage_pinned_prey(gm: GuardedGm, prey: str, x: int, y: int, z: int, *,
                      exclude: set[int] | None = None,
                      retries: int = PIN_RETRIES) -> str:
    """`village.py:3323-3364`, verbatim in behaviour: spawn, pin, and READ THE PIN BACK.

    Returns `"pinned"`, `"deleted"` (found, would not pin, removed) or `"lost"` (never
    found, so it cannot even be removed — a roamer is loose).

    Never infer staging from the fact that a command was sent. A missed lookup leaves an
    unpinned Ettin in the pocket with no line anywhere saying so, and from the brain's
    side that looks like a warrior standing still while its three nearest hostiles
    oscillate `d3,d3,d3 → d1,d3,d3` — one of them on its own tile. No retreat this
    fixture stages means anything against a creature that walks.

    Deleting what will not pin matters here and not in a one-shot staging: this runs
    every cycle for the life of the day, so a roaming leftover accumulates and outlives
    the fight that provoked it. A deleted spawn is simply replaced next cycle.

    `approach` is not a parameter: there is one pocket and the GM never leaves it, so the
    `[Go` per spawn `village.py` needs for a roster would be pure cost.
    """
    gm.command_at(f"[Add {prey}", x, y, z)
    mob = gm.find_mobile_near(x, y, retries=retries, exclude=exclude or set())
    if mob is None:
        return "lost"
    for _ in range(2):
        gm.command_on("[Set CantWalk true", mob.serial)
        if str(gm.get_property_value("CantWalk", mob.serial)).lower() in ("true", "1"):
            return "pinned"
    gm.command_on("[Delete", mob.serial)
    return "deleted"


class PreyWatcher(threading.Thread):
    """§8.2's second thread: keep `PREY_TARGET` live hostiles in the pocket, and nothing else.

    Three rules make this safe to run alongside a playing agent:

    * **It never observes the agent's body.** `SensedBody.observe()` is the single
      observe path and a second caller steals its journal deltas (C11, POC-IMPL §D6). So
      this reads `loop.snapshot()` — the last observation the body already took — and
      accepts that it is up to a tick stale, which for a spawn decision it can afford.
    * **It spawns at the STAND, not at the character.** Topping up beside a moving
      warrior turns the pair into a random walk: chase the creature two tiles away, get
      another one beside the new tile, repeat. anima2 measured its warrior seven tiles
      off its stand with 8 of 10 bank trips given up.
    * **It counts to `HOSTILE_SCAN_RANGE`, not to where it aimed.** `[Add` placement is
      approximate, so a creature that landed outside a tight radius would be invisible to
      the count and the spawner would add another — which is the `foes=d1,d1,d1` tape,
      four deaths, on the run right after a clean 630.

    It counts by **notoriety**, and that is a deliberate change from `village.py:3789-3792`,
    which counted `m.hits > 0`. Measured here on 2026-08-25 before the first B1 day: this
    bridge reports `hits=0/0` for *every* mobile the client has not asked a status bar
    for — the freshly pinned Ettin included — so anima2's clause counts nothing, and a
    spawner that always sees an empty pocket fills it every three seconds until the
    warrior is buried. The clause also has to tell a Banker from an Ettin, which anima2
    never needed it to: its shops stood at a flat `VENDOR_GAP 12` and ours stand at
    whatever the ground allows, which at this pocket is 3, 4, 5 and 6 — **all four inside
    the scan radius**. Notoriety answers both: the Ettin reads 4, the four shops read 1
    (`HOSTILE_NOTORIETY = {3,4,5,6}`). And "alive" needs no clause at all — a dead
    creature leaves `mobiles` and becomes a corpse ITEM.
    """

    def __init__(self, loop: Any, gm: GuardedGm, *, stand: tuple[int, int, int],
                 player_serial: int, diagonals: tuple[tuple[int, int], ...],
                 clock: Any = None, prey: str = PREY, target: int = PREY_TARGET,
                 cycle_s: float = PREY_CYCLE_S,
                 scan_range: int = HOSTILE_SCAN_RANGE) -> None:
        super().__init__(name="prey-watcher", daemon=True)
        self.loop = loop
        self.gm = gm
        self.stand = stand
        self.player_serial = player_serial
        self.diagonals = diagonals or ((PREY_GAP, PREY_GAP),)
        self.clock = clock
        self.prey = prey
        self.target = target
        self.cycle_s = cycle_s
        self.scan_range = scan_range
        self._stop = threading.Event()
        self.spawned = 0
        self.pinned = 0
        self.lost = 0
        self.deleted = 0
        self.cycles = 0
        self.skipped_not_ready = 0
        self.errors: list[str] = []

    def _over(self) -> bool:
        return self._stop.is_set() or (self.clock is not None and self.clock.over())

    def run(self) -> None:
        sx, sy, sz = self.stand
        while not self._over():
            # Sleep FIRST: nothing is dressed at tick 0, and the original's shape puts
            # the wait ahead of the work for the same reason.
            if self._stop.wait(self.cycle_s):
                break
            if self._over():
                break
            self.cycles += 1
            try:
                snapshot = self.loop.snapshot()
                obs = snapshot.obs
                if obs is None or obs.player.dead:
                    continue
                if not ready_to_fight(obs, snapshot.reflexes):
                    self.skipped_not_ready += 1
                    continue
                near = sum(1 for m in obs.mobiles
                           if m.serial != self.player_serial and is_hostile(m)
                           and max(abs(m.pos.x - sx), abs(m.pos.y - sy))
                           <= self.scan_range)
                known = {self.player_serial} | {m.serial for m in obs.mobiles}
                for k in range(max(0, self.target - near)):
                    if self._over():
                        break
                    dx, dy = self.diagonals[k % len(self.diagonals)]
                    outcome = stage_pinned_prey(self.gm, self.prey, sx + dx, sy + dy,
                                                obs.player.pos.z, exclude=known)
                    self.spawned += 1
                    if outcome == "pinned":
                        self.pinned += 1
                    elif outcome == "lost":
                        self.lost += 1
                    else:
                        self.deleted += 1
            except ForbiddenGmCommand:
                raise
            except Exception as exc:  # noqa: BLE001 — a spawner must not kill the day
                self.errors.append(f"{type(exc).__name__}: {exc}")

    def close(self) -> dict:
        """Stop the thread and return §8.3's prey block."""
        self._stop.set()
        self.join(timeout=self.cycle_s * 4)
        return self.meta()

    def meta(self) -> dict:
        return {
            "prey": self.prey,
            "prey_target": self.target,
            "prey_cycle_s": self.cycle_s,
            "prey_cycles": self.cycles,
            "prey_spawned": self.spawned,
            "prey_pinned": self.pinned,
            "prey_lost": self.lost,
            "prey_deleted": self.deleted,
            "prey_skipped_not_ready": self.skipped_not_ready,
            "prey_errors": self.errors[:10],
            "prey_alive": self.is_alive(),
        }


class WorldKeeper:
    """What `controller.day.run(attach=…)` gets: a GM session and the thread that uses it.

    Owns the second GM login and the 15-second relogin cooldown ServUO enforces on the
    account staging just used, so the caller does not have to know either. `close()`
    returns the meta block and leaves no session behind — a GM still logged in is a GM
    the next run cannot log in as.
    """

    def __init__(self, scene: StagedWarrior, *, host: str = "127.0.0.1", port: int = 2594,
                 bridge: str | None = None, run_dir: str | Path,
                 prey: str = PREY, target: int = PREY_TARGET,
                 cycle_s: float = PREY_CYCLE_S, phase: str = "day") -> None:
        self.scene = scene
        self.host, self.port = host, port
        self.bridge = bridge or str(default_bridge_path())
        self.run_dir = Path(run_dir)
        self.prey, self.target, self.cycle_s = prey, target, cycle_s
        #: PHASE2-IMPL §3.5. `"restart"` for the GM a restarted day opens, so that
        #: `gm_commands.jsonl` says which process issued each command. The guard is not
        #: a parameter and never will be: §3.5's decision is that the unrestricted GM
        #: **does not exist** on the restart path, and `GuardedGm` below is constructed
        #: with its default `guard=True` in both phases so that a future caller cannot
        #: quietly open a staging-grade GM in the middle of a day.
        self.phase = phase
        self.gm: GuardedGm | None = None
        self.watcher: PreyWatcher | None = None
        self._stderr: IO[Any] | None = None
        self.meta_extra: dict = {}

    def attach(self, loop: Any, controller: Any) -> "WorldKeeper":
        journal = self.scene.journal
        journal._tick = lambda: controller.clock.elapsed()  # noqa: SLF001 - its own field
        login_throttle(GM_RELOGIN_COOLDOWN_S)
        self._stderr = open(self.run_dir / "gm_day.log", "ab", buffering=0)
        try:
            raw = GmControl.spawn(self.host, self.port, bridge=self.bridge,
                                  stderr=self._stderr)
            self.gm = GuardedGm(raw, journal, player_serial=self.scene.serial,
                                phase=self.phase)
            self.gm.hide()
            # Stand in the pocket. `find_mobile_near` reads the GM's OWN observation
            # window, so a GM that logged in somewhere else cannot see what it just
            # spawned — the lookup misses, nothing is pinned, and the counter honestly
            # reports `lost` while a roamer is loose (`village.py:3341-3352`).
            self.gm.go(self.scene.stand[0], self.scene.stand[1])
            write_pids(self.run_dir, gm_pid=_pid_of(raw))
            self.watcher = PreyWatcher(
                loop, self.gm, stand=self.scene.stand, player_serial=self.scene.serial,
                diagonals=self.scene.diagonals, clock=controller.clock, prey=self.prey,
                target=self.target, cycle_s=self.cycle_s)
            self.watcher.start()
        except BaseException as exc:
            # A GM session that outlives the attempt to build one is a session the next
            # run cannot log in as. Record why the day has no prey rather than dying —
            # the day itself is still a real day, it is just an empty pocket, and
            # `prey_spawned = 0` in `meta.json` says so.
            self.meta_extra["prey_attach_error"] = f"{type(exc).__name__}: {exc}"
            self.close()
            raise
        return self

    def close(self) -> dict:
        meta = dict(self.meta_extra)
        if self.watcher is not None:
            meta.update(self.watcher.close())
        if self.gm is not None:
            try:
                self.gm.close()
            except Exception:  # noqa: BLE001 — a closed session is best effort
                pass
        if self._stderr is not None:
            self._stderr.close()
        meta["gm_commands"] = self.scene.journal.count
        return meta


# --- the second, independent verdict (§8.4) ---------------------------------------------

#: §8.4's second reading, corrected. **`Mobile.TotalGold` is the PACK, not pack + bank.**
#:
#: PHASE1-IMPL §8.4 says `Mobile.TotalGold` "sums pack and bank box
#: (`Server/Mobile.cs:2484,2541`)" and derives the box as `TotalGold - carried`. It does
#: not. `Mobile.UpdateTotals` skips any item whose `IsVirtualItem` is true
#: (`Server/Mobile.cs:6754-6758`), and `BankBox.IsVirtualItem` returns **true**
#: (`Server/Items/Containers.cs:22`) — a bank box weighs nothing and counts for nothing
#: on the mobile that wears it. Measured on B1 day 1: the character ended with 0 carried
#: and 1561 banked, and `[Get TotalGold` answered **0.0**. Day 1's cross-check therefore
#: fired check (k) against a spec error rather than against anything the run did.
#:
#: This is §1.3's shape a second time — a constant this project inherited by citation
#: rather than by reading the source — and the fix is the same: read the source. ServUO's
#: `[Get` resolves a dotted property chain (`Scripts/Commands/Properties.cs:63`), so the
#: box asks for itself: `Container.TotalGold` over the bank box's own contents.
BANK_GOLD_PROPERTY = "BankBox.TotalGold"
#: Read alongside it, and worth its own round trip: with the bank box excluded,
#: `Mobile.TotalGold` is exactly the carried gold — so the two readings cross-check BOTH
#: halves of the verdict instead of one, and a mechanism that has silently stopped
#: working shows up as both halves disagreeing rather than as a plausible number.
PACK_GOLD_PROPERTY = "TotalGold"


def read_gold(gm: Any, serial: int) -> dict:
    """`[Get BankBox.TotalGold` and `[Get TotalGold` — the box and the pack, from ServUO.

    Neither number passes through our observation layer, our report, or the model, which
    is the whole point of §8.4: the verdict is taken twice from two sources that share no
    code, and they have to agree.
    """
    banked = gm.get_property_value(BANK_GOLD_PROPERTY, serial)
    carried = gm.get_property_value(PACK_GOLD_PROPERTY, serial)
    return {
        "bank_gold": banked,
        "pack_gold": carried,
        "read": isinstance(banked, (int, float)),
        "serial": f"0x{serial:08X}",
    }


def confirm_total_gold(serial: int, *, host: str = "127.0.0.1", port: int = 2594,
                       bridge: str | None = None,
                       run_dir: str | Path | None = None) -> dict:
    """`read_gold` from a GM session of its own — the fallback when the day's has gone.

    B1 normally reuses the day's guarded GM (`scenarios/warrior_day.py::B1.confirm`),
    because opening a session costs `GM_RELOGIN_COOLDOWN_S` and a logged-out character
    cannot be targeted at all. This exists for the paths where there is no day GM to
    reuse.
    """
    bridge = bridge or str(default_bridge_path())
    login_throttle(GM_RELOGIN_COOLDOWN_S)
    log_path = Path(run_dir or ".") / "gm_verdict.log"
    stderr: IO[Any] = open(log_path, "ab", buffering=0)
    try:
        with GmControl.spawn(host, port, bridge=bridge, stderr=stderr) as gm:
            gm.hide()
            return read_gold(gm, serial)
    finally:
        stderr.close()

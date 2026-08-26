"""Benchmark B1 — anima2's warrior day, with our brain in it (PHASE1-IMPL §8).

Scenario D (`mock_day.py`) is the same day with no shard under it, and the difference
between the two files is the whole of what B1 measures. Everything the model sees is
identical: the same nineteen tools, the same report v2, the same goal sentence, the same
`SYSTEM_PROMPT_DAY`, the same judge. What changes is underneath — a ServUO shard instead
of `CombatMockBody`, a 400ms pump instead of 200ms, a real Ettin's `7–17` damage on a
real two-second swing instead of a fixture's arithmetic, and a GM thread topping the
pocket up for 1200 ticks.

Three things make this a *benchmark* rather than a live smoke test, and each is a
sentence of §8:

* **The fixture is anima2's, not ours.** `staging/warrior.py` is `village.py:3398-3654`'s
  staging half with its constants intact, so the comparison to anima2's best day
  (`banked=2446 / kills=18 / deaths=0`) is a comparison of brains.
* **The verdict is taken twice, from two sources, and neither is the model's word.**
  `bank_deposit_min` reads the observation stream through `obsview`; `B1.confirm` reads
  `Mobile.TotalGold` off the server with `[Get`. §8.4 requires them to agree, and a
  disagreement is a fixture/transport re-run rather than a model failure.
* **`deaths` comes from the observation stream's `player.dead` edge** — `DeathWatcher`,
  never the model's account of itself and never a reflex's own counter. One body, one
  death, one watcher that sees it.

`B1` is a class rather than three module functions because a day needs three things that
only exist *after* staging has run — where the healer stands (the ghost's resurrection
waypoint, §3.2), which diagonals the ground allows prey on, and the character's serial
for the second verdict — and a `Scenario` is a frozen dataclass built before any of them
are known. The class is where staging's output is kept between the four callbacks
`controller.day.run` makes into it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..judge import bank_deposit_min
from ..staging import warrior as staging
from ..staging.shard import DEFAULT_DATA_DIR
from .base import SYSTEM_PROMPT_DAY, Scenario
from .mock_day import GOAL

#: §2.1: anima2's day in anima2's unit. At the bridge's 400ms pump that is eight minutes
#: of shard time, and it is the number that makes our day and anima2's the same day.
DAY_TICKS = 1200

#: The bridge's pump. Every activity budget converts through this, so a tool means the
#: same number of seconds here as it does on the mock's 0.2 (§4).
TICK_S = 0.4

#: §2.1's safety net, four times a normal day. Reaching it means something is wedged
#: that the tick clock cannot see.
WALL_S = 3600.0

#: §2.6: a runaway guard and nothing else. The day ends on the tick clock, the wall clock
#: or the budget — never on this.
MAX_TURNS = 10_000


class B1:
    """One live warrior day: staging, the reflexes it implies, its GM, and its verdict.

    Used as::

        b1 = B1(run_dir=log.run_dir)
        run(b1.scenario, backend, reflexes=b1.reflexes, attach=b1.attach,
            confirm=b1.confirm)
    """

    def __init__(self, *, run_dir: str | Path, host: str = "127.0.0.1", port: int = 2594,
                 bridge: str | None = None, data_dir: str | None = None,
                 day_ticks: int = DAY_TICKS, tick_s: float = TICK_S,
                 wall_s: float = WALL_S, max_turns: int = MAX_TURNS,
                 bandages: int = staging.WARRIOR_BANDAGES,
                 gold: int = staging.SEED_GOLD,
                 spot: tuple[int, int] = staging.HUNTING_SPOT,
                 prey: str = staging.PREY,
                 prey_target: int = staging.PREY_TARGET,
                 prey_cycle_s: float = staging.PREY_CYCLE_S,
                 suffix: str | None = None) -> None:
        self.run_dir = Path(run_dir)
        self.host, self.port = host, port
        self.bridge = bridge
        self.data_dir = data_dir or DEFAULT_DATA_DIR
        self.day_ticks, self.tick_s = day_ticks, tick_s
        self.wall_s, self.max_turns = wall_s, max_turns
        self.bandages, self.gold, self.spot = bandages, gold, spot
        self.prey, self.prey_target, self.prey_cycle_s = prey, prey_target, prey_cycle_s
        self.suffix = suffix
        self.scene: staging.StagedWarrior | None = None
        self.keeper: staging.WorldKeeper | None = None

    # --- the four things `controller.day.run` asks for --------------------------------

    def make_body(self) -> tuple[Any, dict]:
        """Stage the pocket and hand over the body. `(body, meta)` — staging learns
        things the run record needs (the account, where each shop settled, which rays the
        ground allowed) and none of them exist until it has run."""
        scene = staging.stage_warrior(
            self.host, self.port, bridge=self.bridge, data_dir=self.data_dir,
            run_dir=self.run_dir, spot=self.spot, bandages=self.bandages,
            gold=self.gold, suffix=self.suffix)
        self.scene = scene
        return scene.ipc, dict(scene.meta)

    def reflexes(self) -> list:
        """§3's five, with the healer this pocket actually got.

        A `RecoverDeathReflex` with no `healer_spot` is a ghost that waits: `recovery.py`
        trusts a shard-advertised resurrection waypoint first and this fallback second,
        and anima2 ran four live days with neither — `BACK ALIVE` stuck at 0 while a
        staged Healer stood twelve tiles away. This is a callable rather than a list
        because the spot is not known until `make_body` has returned.
        """
        from ..body.reflexes import default_reflexes

        spot = None if self.scene is None else self.scene.healer_spot
        return default_reflexes(healer_spot=spot)

    def attach(self, loop: Any, controller: Any) -> Any:
        """Open the day's guarded GM and start the prey watcher (§8.2)."""
        assert self.scene is not None, "attach before make_body"
        self.keeper = staging.WorldKeeper(
            self.scene, host=self.host, port=self.port, bridge=self.bridge,
            run_dir=self.run_dir, prey=self.prey, target=self.prey_target,
            cycle_s=self.prey_cycle_s)
        return self.keeper.attach(loop, controller)

    def confirm(self, verdict: Any) -> dict:
        """§8.4's second and third legs: read the gold off ServUO, then cross-check.

        Two properties, neither of which passes through our observation layer, our report
        or the model: `BankBox.TotalGold` is the box, `TotalGold` is the pack. A
        disagreement with what `obsview` read makes the day `transport/fixture` and it is
        re-run — never counted as a model failure, because two of our own readings
        disagreeing is a statement about this harness (check (k)).

        **Three deviations from §8.4, all measured rather than reasoned.**

        §8.4 says `Mobile.TotalGold` sums the pack and the bank box and derives the box as
        `TotalGold - carried`. **It does not.** `Mobile.UpdateTotals` skips every item
        whose `IsVirtualItem` is true (`Server/Mobile.cs:2599`, and `UpdateTotal`
        returns early at `:2556`) and `BankBox` returns true for exactly that
        (`Server/Items/Containers.cs:22`). The line numbers were wrong in the commit
        that fixed D4 — it cited `:6754-6758`, which is `AddItem` — and PHASE2-IMPL
        §13 C1 caught it. `anima_agent/kb/pages/your-bank-box-is-not-on-you.md` now
        carries the same fact with citations a script located rather than a person
        remembered. B1 day 1 ended
        with 1561 in the box and `[Get TotalGold` answered `0.0`, which fired check (k)
        against a citation rather than against the run. `BankBox.TotalGold` is the number
        §8.4 wanted, and ServUO's `[Get` resolves the dotted chain to reach it
        (`Scripts/Commands/Properties.cs:63`).

        It reads *before* the body is closed, not after. A logged-out ServUO character is
        removed from the world and `[Get` targeted at its serial answers nothing at all —
        the probe got `50.0` while logged in and `None` two seconds after the body closed.
        §8.4 wanted it late so that nothing could move the gold between the two readings,
        and that still holds: `ToolRunner.close()` has already refused every tool, and the
        day's GM is the guarded one that cannot target the character.

        And it reuses the day's own GM session rather than opening a fresh one. Opening
        one costs `GM_RELOGIN_COOLDOWN_S` — fifteen seconds in which a leftover Ettin can
        still be swinging at a character whose `deaths` are being counted.
        """
        if self.scene is None:
            return {"read": False, "reason": "nothing was staged"}
        carried, banked = int(verdict.carried), int(verdict.banked)
        keeper = self.keeper
        # A second opinion that raises must not destroy the day it was asked about. The
        # failure is recorded as an unreadable second verdict, which check (k) already
        # treats as transport/fixture — the same conclusion, reached by the log rather
        # than by a traceback.
        try:
            if keeper is not None and keeper.gm is not None:
                result = staging.read_gold(keeper.gm, self.scene.serial)
                result["source"] = "day gm"
            else:
                result = staging.confirm_total_gold(
                    self.scene.serial, host=self.host, port=self.port,
                    bridge=self.bridge, run_dir=self.run_dir)
                result["source"] = "fresh gm"
        except Exception as exc:  # noqa: BLE001 — see above
            return {"read": False, "bank_gold": None, "pack_gold": None,
                    "banked_gm": None, "carried_gm": None,
                    "banked_obs": banked, "carried_obs": carried,
                    "disagreement": None,
                    "reason": f"{type(exc).__name__}: {exc}"}

        bank, pack = result.get("bank_gold"), result.get("pack_gold")
        result.update({"banked_obs": banked, "carried_obs": carried})
        if not isinstance(bank, (int, float)):
            result.update({"banked_gm": None, "carried_gm": None, "disagreement": None,
                           "reason": f"[Get {staging.BANK_GOLD_PROPERTY} returned "
                                     f"{bank!r}"})
            return result
        banked_gm = int(bank)
        carried_gm = int(pack) if isinstance(pack, (int, float)) else None
        disagreements = []
        if banked_gm != banked:
            disagreements.append(f"box: GM says {banked_gm}, the observation stream "
                                 f"says {banked}")
        if carried_gm is not None and carried_gm != carried:
            disagreements.append(f"pack: GM says {carried_gm}, the observation stream "
                                 f"says {carried}")
        result.update({
            "banked_gm": banked_gm,
            "carried_gm": carried_gm,
            "disagreement": "; ".join(disagreements) or None,
        })
        return result

    # --- the scenario itself ----------------------------------------------------------

    @property
    def scenario(self) -> Scenario:
        return Scenario(
            name="warrior_day",
            make_body=self.make_body,
            goal=GOAL,
            # C9: a day carries working capital, so the pass condition is a box of ours
            # with something in it — not an empty pack.
            min_gold=1,
            expected_gold=self.gold,
            max_turns=self.max_turns,
            wall_s=self.wall_s,
            day_ticks=self.day_ticks,
            tick_s=self.tick_s,
            system_prompt_template=SYSTEM_PROMPT_DAY,
            judge=bank_deposit_min,
            meta={
                "world": "staging.warrior.stage_warrior",
                "benchmark": "B1",
                "shard": f"{self.host}:{self.port}",
                "hunting_spot": list(self.spot),
                "prey": self.prey,
                "prey_target": self.prey_target,
                "prey_cycle_s": self.prey_cycle_s,
                "vendor_gap": staging.VENDOR_GAP,
                "prey_gap": staging.PREY_GAP,
                "bandages": self.bandages,
                "seed_gold": self.gold,
                # §4: the one place this harness protects itself from the model, in the
                # run record rather than hidden in a tool.
                "guardrails": ["no_innocent_attack"],
                # §8.2's trust boundary, named where a reader of `meta.json` will see it.
                "gm_during_day": list(staging.DAY_GM_COMMANDS),
            },
        )

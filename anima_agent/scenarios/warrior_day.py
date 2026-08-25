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
        """§8.4's second and third legs: `[Get TotalGold`, then the cross-check.

        `Mobile.TotalGold` is `GetTotal(TotalType.Gold)` (`Server/Mobile.cs:2484,2541`) —
        the pack and the bank box summed. The pack half is already known from the
        observation stream, so `TotalGold - carried` is the box, read off the server from
        a source the model cannot touch and our own report layer never rendered. When the
        two disagree the day is classified `transport/fixture` and re-run; it is not
        counted as a model failure, because two of our own readings disagreeing is a
        statement about this harness (check (k)).

        **Two deviations from §8.4, both measured on 2026-08-25 before the first day.**

        It reads *before* the body is closed, not after. A logged-out ServUO character is
        removed from the world, and `[Get TotalGold` targeted at its serial then answers
        nothing at all — the probe got `50.0` while logged in and `None` two seconds
        after the body closed. §8.4's reason for wanting it late was that nothing should
        be able to move the gold between the two readings, and that still holds here:
        `ToolRunner.close()` has already refused every tool, and the day's GM is the
        guarded one that cannot target the character.

        And it reuses the day's own GM session rather than opening a fresh one. Opening
        one costs `GM_RELOGIN_COOLDOWN_S` — fifteen seconds in which a leftover Ettin can
        still be swinging at a character whose `deaths` are being counted.
        """
        if self.scene is None:
            return {"read": False, "reason": "nothing was staged"}
        carried, banked = verdict.carried, verdict.banked
        keeper = self.keeper
        # A second opinion that raises must not destroy the day it was asked about. The
        # failure is recorded as an unreadable second verdict, which check (k) already
        # treats as transport/fixture — the same conclusion, reached by the log rather
        # than by a traceback.
        try:
            if keeper is not None and keeper.gm is not None:
                total = keeper.gm.get_property_value("TotalGold", self.scene.serial)
                result = {"total_gold": total, "read": isinstance(total, (int, float)),
                          "serial": f"0x{self.scene.serial:08X}", "source": "day gm"}
            else:
                result = staging.confirm_total_gold(
                    self.scene.serial, host=self.host, port=self.port,
                    bridge=self.bridge, run_dir=self.run_dir)
                result["source"] = "fresh gm"
        except Exception as exc:  # noqa: BLE001 — see above
            return {"read": False, "total_gold": None, "banked_gm": None,
                    "banked_obs": int(banked), "carried": int(carried),
                    "disagreement": None,
                    "reason": f"{type(exc).__name__}: {exc}"}
        total = result.get("total_gold")
        if not isinstance(total, (int, float)):
            result.update({"banked_gm": None, "carried": carried, "banked_obs": banked,
                           "disagreement": None,
                           "reason": "[Get TotalGold returned nothing readable"})
            return result
        banked_gm = int(total) - int(carried)
        result.update({
            "banked_gm": banked_gm,
            "banked_obs": int(banked),
            "carried": int(carried),
            "disagreement": None if banked_gm == int(banked) else
                            f"GM says {banked_gm}, the observation stream says {banked}",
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

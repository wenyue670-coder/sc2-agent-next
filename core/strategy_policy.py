"""Adaptive, bounded infantry production; unrelated strategies keep their config."""

from dataclasses import replace
from typing import Any

from flow.sustain_push import ARMY_TARGET, STRATEGY_ID
from game.state import GameState
from runtime.infantry_production import MAX_SUSTAIN_MARINES
from runtime.macro import MacroConfig
from runtime.recovery import response
from runtime.strategy_state import StrategyRuntimeState


def strategy_macro(
    config: MacroConfig,
    strategy_id: str | None,
    world: GameState | None = None,
    runtime: StrategyRuntimeState | None = None,
    *,
    forecast: dict[str, Any] | None = None,
    adaptive_production: bool = True,
    adaptive_composition: bool = True,
) -> MacroConfig:
    if strategy_id != STRATEGY_ID or config.race != "terran":
        return config
    producers, goal = 2, ARMY_TARGET
    adaptive = (
        adaptive_production and world is not None and runtime is not None and runtime.ir.params.get("adaptive", True)
    )
    supply_buffer = config.supply_buffer
    workers = config.worker_target
    campaign = None
    recovery = None
    if adaptive:
        assert world is not None and runtime is not None
        memory = runtime.variables.get("_battle", {})
        candidate = runtime.variables.get("_campaign")
        if candidate and runtime.status == "RUNNING" and candidate["since"] <= world.game_time < candidate["until"]:
            campaign = candidate
            if not candidate["danger"] and candidate["economy"] == "EXPAND" and candidate["bases"] >= 2:
                workers = max(workers, 32)
        recovery = response(runtime, world.game_time)
        if campaign and campaign.get("danger"):
            recovery = None
        if recovery == "P" and campaign:
            campaign = {**campaign, "pierce": campaign.get("counter") != "AIR"}
        required = int(memory.get("required", 8))
        order = runtime.variables.get("_command_posture", {})
        if (
            order.get("choice") == "MASS"
            and order["since"] <= world.game_time < order["until"]
            and runtime.active_step_id == "regroup"
        ):
            required = max(required, order["target"])
        player = world.players.get(0)
        existing = sum(b.owner == 0 and b.type_ref == "terran/barracks" for b in world.buildings)
        # Mineral float buys production capacity, not an unrelated factory/starport.
        extra = min(4, max(0, player.minerals - 250) // 350) if player and world.game_time >= 150 else 0
        producers = max(existing, 2 + extra)
        # A depot needs builder travel plus construction time. Reserve up to
        # two training cycles, counting ready producers, not planned capacity.
        ready = sum(
            b.owner == 0 and b.type_ref == "terran/barracks" and (b.progress is None or b.progress >= 1)
            for b in world.buildings
        )
        # A failed crossing can leave a bank of minerals while every barracks
        # is busy. Buy one extra production slot at a time and keep a reserve.
        if (
            player
            and player.minerals >= 600
            and world.game_time >= 150
            and (memory.get("failed_waves") or memory.get("outmatched_waves"))
            and 3 <= ready == existing < 6
            and all(
                b.production.get("queue") for b in world.buildings if b.owner == 0 and b.type_ref == "terran/barracks"
            )
        ):
            producers = max(producers, ready + 1)
        supply_buffer = max(config.supply_buffer, 4, min(12, 2 * ready))
        if forecast and player:
            if forecast.get("reserve_opening"):
                workers = 0
                forecast["adjustment"] = "暂缓追加工人，为首座补给站预留 100 矿"
            elif forecast.get("supply_eta") is not None and forecast.get("depot_eta") is None:
                target = min(16, int(forecast["demand"]))
                if target > supply_buffer and player.supply_cap - player.supply_used > supply_buffer:
                    supply_buffer = target
                    forecast["adjustment"] = f"提前准备补给，将人口预留提高到 {target}"
        goal = min(60, max(ARMY_TARGET, producers * 8, required + 8))
        halls = sum(
            b.owner == 0
            and b.type_ref in {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress"}
            and (b.progress is None or b.progress >= 1)
            for b in world.buildings
        )
        if player and halls >= 2 and world.game_time >= 150:
            # Count foundations once. A second income stream supports more lanes,
            # but never spend the entire reserve on additional producers.
            concurrency = 2 if player.minerals >= 850 and workers >= 26 else 1
            if existing - ready < concurrency and player.minerals >= 450:
                ceiling = 9 if player.minerals >= 1100 else 8 if player.minerals >= 700 else 6
                producers = max(producers, min(ceiling, existing + 1))
            elif existing > ready:
                producers = existing
            goal = min(MAX_SUSTAIN_MARINES, max(goal, ready * 10, 60))
            supply_buffer = max(supply_buffer, min(22, max(16, ready * 2 + 4)))
        if (
            campaign
            and campaign.get("prepare")
            and not campaign["danger"]
            and player
            and player.minerals >= 300
            and 2 <= existing == ready < 4
        ):
            producers = max(producers, ready + 1)
        # Recovery never spends a second budget. Reserve supply for a refill,
        # restore a damaged mineral line, or open a single extra production lane.
        if recovery:
            supply_buffer = max(supply_buffer, min(22, ready * 2 + 5))
            if recovery == "W":
                workers = max(workers, 32 if halls >= 2 else 20)
            if recovery == "M" and player and player.minerals >= 450 and 2 <= ready == existing < 6:
                producers = max(producers, existing + 1)
            if recovery == "R" and player and player.minerals < 400 and ready >= 2:
                producers = existing
        # Before a foundation is visible a walking SCV can already have the
        # next build order. Serialize capacity additions after the opening.
        if 3 <= existing < producers and any(
            u.owner == 0
            and u.type_ref == "terran/scv"
            and any(str(order.get("ability", "")).upper() == "TERRANBUILD_BARRACKS" for order in u.orders)
            for u in world.units
        ):
            producers = existing
    arsenal = (
        runtime.variables.get("_arsenal") if adaptive and runtime is not None and runtime.status == "RUNNING" else None
    )
    if arsenal and world and 0 <= world.game_time - arsenal["now"] < 1:
        workers = max(workers, 23 if halls < 2 else 40)
    else:
        arsenal = None
    return replace(
        config,
        arsenal=arsenal,
        army_target=goal,
        campaign=campaign,
        recovery_mode=recovery,
        worker_target=workers,
        support_army_target=0,
        production_building_target=producers,
        expansion_target=1,
        mineral_only=True,
        gas_miners=0,
        adaptive_training=bool(adaptive),
        infantry_anti_armor=bool(
            adaptive
            and adaptive_composition
            and runtime is not None
            and world is not None
            and (recovery == "P" or runtime.variables.get("_battle", {}).get("anti_armor_until", -1) >= world.game_time)
        ),
        supply_buffer=supply_buffer,
    )

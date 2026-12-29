"""Wave-local recovery. A fresh sighting, danger at home and explicit posture still win."""

from math import ceil
from typing import Any

from game import GameState, UnitInstance
from game.events import Intent

from .strategy_state import StrategyRuntimeState


def response(state: StrategyRuntimeState, now: float) -> str | None:
    b = state.variables.get("_battle", {})
    episode = b.get("setback", {})
    order = state.variables.get("_rebuild")
    if not order:
        return None
    if (
        state.status != "RUNNING"
        or state.active_step_id not in {"retreat", "regroup"}
        or order["episode"] != episode.get("id")
        or not order["since"] <= now < order["until"]
        or b.get("goal_kind") == "defend"
    ):
        state.variables.pop("_rebuild", None)
        return None
    return str(order["mode"])


def required_force(
    state: StrategyRuntimeState, world: GameState, required: int, minimum: int, unsafe: bool, *, shadow: bool = False
) -> int:
    """Reprice a failed attack as the enemy report ages. Never bypass strength checks."""
    battle = state.variables["_battle"]
    episode = battle.get("setback")
    now = world.game_time
    mode = state.variables.get("_rebuild", {}).get("local") if shadow else response(state, now)
    if not episode or state.active_step_id not in {"retreat", "regroup"} or unsafe:
        return required
    age = now - episode["start"]
    if age < 15:
        return required
    ready = sum(
        b.owner == 0 and b.type_ref == "terran/barracks" and (b.progress is None or b.progress >= 1)
        for b in world.buildings
    )
    # One extra production cycle as a buffer. Heavy losses during a crossing
    # require a larger screen than a probe that merely encountered defenders.
    wave = int(episode["total"])
    base = max(minimum, 12, min(32, wave + 2))
    if episode["heavy"]:
        base = max(base, min(36, ceil(wave * 1.15)))
    if episode["crossing"]:
        base = max(base, min(38, ceil(wave * 1.30)))
    if mode == "M":
        base = max(base, min(42, wave + 8))
    if mode == "P":
        base = max(base, min(36, wave + 4))
    floor = min(required, base)
    # Age only the excess above this floor. After prolonged isolation allow
    # a measured breakout when damaged production cannot reach the old peak.
    if age >= 80 and ready <= 2:
        floor = min(floor, max(minimum, 16, min(26, wave)))
    delay = {"R": 20, "M": 48, "P": 32, "W": 42}.get(mode or "", 34)
    steps = max(0, 1 + int((age - delay) // 8))
    if not steps:
        return required
    rate = max(2, min(6, ready + 1))
    return max(minimum, floor, required - steps * rate)


def priorities(orders: list[Intent], mode: str | None) -> list[Intent]:
    """Reorder automatic candidates only. The budget and ownership gates run afterwards."""
    if not mode:
        return orders

    def rank(i: Intent) -> int:
        if i.type_ref == "terran/supply_depot":
            return 0
        if i.kind == "use_ability":
            return 1
        if mode == "W" and i.type_ref == "terran/scv":
            return 1
        if mode == "P" and i.type_ref in {"terran/marauder", "terran/barracks_tech_lab", "terran/refinery"}:
            return 1
        if i.type_ref in {"terran/marine", "terran/marauder"}:
            return 2
        if mode == "M" and i.type_ref == "terran/barracks":
            return 3
        return 4

    return sorted(orders, key=rank)


def track_defense(
    state: StrategyRuntimeState, memory: dict[str, Any], world: GameState, own_power: float, local_enemy: float
) -> None:
    """Capture a depleted garrison even when no offensive wave is leaving attack."""
    if memory.get("goal_kind") != "defend" or state.active_step_id not in {"retreat", "regroup"}:
        memory.pop("_garrison", None)
        return
    troops = {u.unit_ref for u in world.units if u.owner == 0 and u.type_ref in {"terran/marine", "terran/marauder"}}
    group = memory.get("_garrison")
    if group is None or len(troops) > len(group["refs"]):
        memory["_garrison"] = {"refs": sorted(troops), "at": world.game_time}
        return
    total = len(group["refs"])
    missing = len(set(group["refs"]) - troops)
    if world.game_time - group["at"] > 60:
        memory.pop("_garrison", None)
        return
    if total < 12 or 100 * missing < 45 * total or 100 * len(troops) > 55 * total:
        return
    memory.pop("_garrison", None)
    memory["required"] = min(40, max(total + 4, memory.get("required", 0)))
    memory["loss_sequence"] = memory.get("loss_sequence", 0) + 1
    memory["setback"] = dict(
        id=memory["loss_sequence"],
        start=world.game_time,
        total=total,
        missing=missing,
        heavy=True,
        crossing=False,
        defense=True,
        initial=memory["required"],
        previous_enemy=round(local_enemy, 1),
        previous_power=round(own_power, 1),
    )
    memory["failed_waves"] = memory.get("failed_waves", 0) + 1
    memory["cooldown_until"] = world.game_time + 15


def track_wave(
    state: StrategyRuntimeState,
    memory: dict[str, Any],
    world: GameState,
    front: list[UnitInstance],
    own_power: float,
    local_enemy: float,
    adaptive_targeting: bool,
) -> bool:
    now = world.game_time
    previous = memory.get("phase")
    if previous == "attack" and state.active_step_id != "attack":
        memory.pop("approach_loss", None)
        memory.pop("setback", None)
        wave = set(memory.get("wave", ()))
        # Leaving the group is not a death: a player may have taken living units.
        alive = {u.unit_ref for u in world.units if u.owner == 0}
        lost_fraction = len(wave - alive) / max(1, len(wave))
        if wave:
            memory["previous_wave"] = dict(
                start=memory.get("initial_size", len(wave)),
                total=len(wave),
                missing=len(wave - alive),
                seconds=round(now - memory.get("attack_since", now)),
                exit=state.active_step_id,
            )
        heavy_loss = lost_fraction >= 0.45 or bool(front and sum(u.hp_ratio for u in front) / len(front) < 0.5)
        outmatched = memory.get("decision", {}).get("reason") == "local_force_disadvantage"
        if heavy_loss or outmatched:
            memory["failed_waves"] = memory.get("failed_waves", 0) + int(heavy_loss)
            memory["outmatched_waves"] = memory.get("outmatched_waves", 0) + int(outmatched)
            single = max(1.0, own_power / max(1, len(front)))
            memory["required"] = min(40, max(len(wave) + 4, ceil(memory.get("last_enemy_power", 0) * 1.3 / single)))
            # A large wave wiped out on approach needs a real reserve for the
            # next crossing. Count deaths, not player transfers or damage alone.
            if (
                adaptive_targeting
                and memory.get("goal_kind") == "attack"
                and memory.get("traversing")
                and len(wave) >= 16
                and lost_fraction >= 0.50
            ):
                memory["required"] = max(memory["required"], min(44, ceil(len(wave) * 1.75)))
                memory["approach_loss"] = len(wave - alive)
            if adaptive_targeting and len(wave) >= 4:
                memory["loss_sequence"] = memory.get("loss_sequence", 0) + 1
                memory["setback"] = dict(
                    id=memory["loss_sequence"],
                    start=now,
                    total=len(wave),
                    missing=len(wave - alive),
                    heavy=heavy_loss,
                    crossing=bool(memory.get("approach_loss")),
                    initial=memory["required"],
                    previous_enemy=round(memory.get("last_enemy_power", 0), 1),
                    previous_power=round(memory.get("decision", {}).get("own_power", 0), 1),
                )
            memory["failed_goal"] = memory.get("goal")
            memory["cooldown_until"] = now + 15
    entering_attack = state.active_step_id == "attack" and previous != "attack"
    if entering_attack:
        memory.pop("setback", None)
        state.variables.pop("_rebuild", None)
        memory.pop("_pursuit", None)
        memory.pop("_contact_focus", None)
        memory["wave"] = [u.unit_ref for u in front]
        memory["attack_since"] = now
        memory["initial_size"] = len(front)
        memory["traversing"] = True
    if adaptive_targeting:
        track_defense(state, memory, world, own_power, local_enemy)
    memory["phase"] = state.active_step_id
    memory["last_enemy_power"] = local_enemy
    return entering_attack

"""Pure SC2 observation -> RawGameState mapping (M8).

Serializing a frame for the API lives in ``view.state_payload`` (A2: the read-only view
layer owns the payload contract; the driver only adapts SC2 observations to game state).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from game.catalog import GameCatalog
from game.combat import CombatProfile
from game.coordinates import GridPos, Placement, Point2
from game.events import Intent
from game.state import BuildingInstance, MapLayer, PlayerState, RawGameState, UnitInstance

from .command_policy import CommandPolicy


def _point(value: Any) -> Point2:
    return Point2(float(value[0]), float(value[1]))


def _grid(value: Any) -> GridPos:
    return GridPos(int(value[0]), int(value[1]))


def _placement(value: Any) -> Placement:
    if value is None:
        raise ValueError("building placement is required")
    if isinstance(value, Placement):
        return value
    return Placement.explicit(_grid(value["tl"]), int(value["size"]))


def _layer(layer_id: str, data: Any, width: int, height: int) -> MapLayer:
    if isinstance(data, MapLayer):
        return data
    cells = tuple(tuple(int(v) for v in row) for row in data) if data else ()
    return MapLayer(layer_id=layer_id, width=width, height=height, cells=cells, default=0)


def unit_from_dict(data: Mapping[str, Any]) -> UnitInstance:
    return UnitInstance(
        unit_ref=str(data["unit_ref"]),
        type_ref=str(data["type_ref"]),
        owner=int(data.get("owner", 0)),
        pos=_point(data["pos"]),
        hp=float(data.get("hp", 0.0)),
        hp_max=float(data.get("hp_max", 1.0)),
        progress=float(data.get("progress", 1.0)),
        combat=CombatProfile(**data["combat"]) if data.get("combat") is not None else None,
    )


def building_from_dict(data: Mapping[str, Any]) -> BuildingInstance:
    return BuildingInstance(
        building_ref=str(data["building_ref"]),
        type_ref=str(data["type_ref"]),
        owner=int(data.get("owner", 0)),
        placement=_placement(data.get("placement")),
        hp=float(data.get("hp", 0.0)),
        hp_max=float(data.get("hp_max", 1.0)),
        progress=float(data.get("progress", 1.0)),
        combat=CombatProfile(**data["combat"]) if data.get("combat") is not None else None,
        assigned_harvesters=int(data.get("assigned_harvesters", -1)),
        ideal_harvesters=int(data.get("ideal_harvesters", -1)),
    )


def convert_observation(obs: Mapping[str, Any]) -> RawGameState:
    """Convert a plain-dict observation to RawGameState."""
    players = {
        int(pid): PlayerState(
            player_id=int(pid),
            race=str(p["race"]),
            minerals=int(p.get("minerals", 0)),
            vespene=int(p.get("vespene", 0)),
            supply_used=int(p.get("supply_used", 0)),
            supply_cap=int(p.get("supply_cap", 0)),
            collected_minerals=int(p.get("collected_minerals", 0)),
            collected_vespene=int(p.get("collected_vespene", 0)),
        )
        for pid, p in (obs.get("players") or {}).items()
    }
    width = int(obs.get("map_size", (0, 0))[0])
    height = int(obs.get("map_size", (0, 0))[1])
    layers = {
        layer_id: _layer(layer_id, data, width, height) for layer_id, data in (obs.get("map_layers") or {}).items()
    }
    return RawGameState(
        seq=int(obs.get("seq", 0)),
        game_time=float(obs.get("game_time", 0.0)),
        tick=int(obs.get("tick", 0)),
        players=players,
        units=tuple(unit_from_dict(u) for u in obs.get("units", ())),
        buildings=tuple(building_from_dict(b) for b in obs.get("buildings", ())),
        map_layers=layers,
    )


def _sc2_name_to_type_ref(catalog: GameCatalog) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for registry in (catalog.units, catalog.buildings, catalog.upgrades):
        for entry in registry:
            if entry.sc2_name:
                mapping[entry.sc2_name.upper()] = entry.id
    return mapping


def _type_ref_for_sc2(unit: Any, catalog: GameCatalog, mapping: dict[str, str]) -> str:
    name = getattr(getattr(unit, "type_id", None), "name", str(getattr(unit, "type_id", ""))).upper()
    return mapping.get(name, f"unknown/{name.lower()}")


def _placement_from_structure(structure: Any) -> Placement:
    raw_radius = getattr(structure, "footprint_radius", None)
    radius = float(raw_radius) if raw_radius is not None else float(getattr(structure, "radius", 1.0))
    size = max(1, int(round(radius * 2.0)))
    pos = structure.position
    tl = GridPos(int(round(pos.x - radius)), int(round(pos.y - radius)))
    return Placement.explicit(tl, size)


def _normalize_ability(ability: Any) -> str:
    """Normalize burnysc2 AbilityId reprs (e.g. ``AbilityId.HARVEST_GATHER``) to bare names."""
    text = str(ability)
    if text.startswith("AbilityId."):
        return text[len("AbilityId.") :]
    return text


def _normalize_upgrade(upgrade: Any, mapping: Mapping[str, str] | None = None) -> str:
    """Normalize a burnysc2 UpgradeId to this project's stable id.

    It used to stop at the bare SC2 name (WARPGATERESEARCH), so ``state.upgrades`` spoke a
    different language than everything else in the project and no consumer could ask "is
    protoss/warp_gate_research done?".  The catalog already records ``sc2_name`` for upgrades,
    so the same mapping used for units and structures applies here.  An unknown upgrade keeps
    its SC2 name rather than disappearing.
    """
    text = str(upgrade)
    if text.startswith("UpgradeId."):
        text = text[len("UpgradeId.") :]
    if mapping:
        return mapping.get(text.upper(), text)
    return text


def _order_payload(order: Any) -> dict[str, Any]:
    """One unit order with a machine-readable target.

    ``UnitOrder.target`` is either a world point or a unit tag.  ``target`` keeps the
    human-readable string for the cockpit, while ``target_point`` / ``target_tag`` carry
    the structured value so verification can compare an issued order against the Intent
    that asked for it (E2E semantic assertions) instead of parsing a repr.
    """
    target = getattr(order, "target", None)
    point: dict[str, float] | None = None
    tag: int | None = None
    if target is not None:
        x = getattr(target, "x", None)
        y = getattr(target, "y", None)
        if x is not None and y is not None:
            point = {"x": float(x), "y": float(y)}
        elif isinstance(target, int) and not isinstance(target, bool):
            tag = int(target)
    return {
        "ability": _normalize_ability(getattr(order.ability, "id", order.ability)),
        "target": str(target) if target is not None else None,
        "target_point": point,
        "target_tag": tag,
    }


def _orders_payload(unit: Any) -> tuple[dict[str, Any], ...]:
    return tuple(_order_payload(order) for order in getattr(unit, "orders", []))


def _combat_profile(unit: Any) -> CombatProfile | None:
    fields = ("ground_dps", "ground_range", "air_dps", "air_range")
    if not all(hasattr(unit, name) for name in fields):
        return None
    # Only allied weapon timers are observable. Enemy timing remains unknown.
    timer = getattr(unit, "weapon_cooldown", None) if getattr(unit, "is_mine", False) else None
    return CombatProfile(
        cooldown_loops=float(timer) if isinstance(timer, (int, float)) and timer >= 0 else None,
        ground_dps=float(unit.ground_dps),
        ground_range=float(unit.ground_range),
        air_dps=float(unit.air_dps),
        air_range=float(unit.air_range),
        shields=float(getattr(unit, "shield", 0)),
        flying=bool(getattr(unit, "is_flying", False)),
    )


def convert_bot_state(bot: Any, catalog: GameCatalog) -> RawGameState:
    """Convert a burnysc2 BotAI object into our RawGameState.

    This is the live driver bridge: call it inside ``on_step`` before pushing to
    RuntimeSink.
    """
    mapping = _sc2_name_to_type_ref(catalog)
    game_loop = int(bot.state.game_loop)
    race = getattr(bot, "race", None)
    race_str = "terran"
    if race is not None:
        race_str = str(getattr(race, "name", str(race))).lower()
        if "." in race_str:
            race_str = race_str.rsplit(".", 1)[-1]
    score = getattr(getattr(bot, "state", None), "score", None)
    players = {
        0: PlayerState(
            player_id=0,
            race=race_str,
            minerals=int(getattr(bot, "minerals", 0)),
            vespene=int(getattr(bot, "vespene", 0)),
            supply_used=int(getattr(bot, "supply_used", 0)),
            supply_cap=int(getattr(bot, "supply_cap", 0)),
            collected_minerals=int(getattr(score, "collected_minerals", 0) or 0),
            collected_vespene=int(getattr(score, "collected_vespene", 0) or 0),
        )
    }

    units: list[UnitInstance] = []
    for unit in getattr(bot, "units", []):
        units.append(
            UnitInstance(
                unit_ref=str(unit.tag),
                type_ref=_type_ref_for_sc2(unit, catalog, mapping),
                owner=0 if unit.is_mine else 1,
                pos=Point2(float(unit.position.x), float(unit.position.y)),
                hp=float(unit.health),
                hp_max=float(unit.health_max),
                progress=1.0,
                flags=frozenset(str(getattr(x, "name", x)) for x in getattr(unit, "buffs", ()) or ()),
                production={"energy": float(getattr(unit, "energy", 0) or 0)}
                if getattr(unit, "is_mine", False)
                else {},
                orders=_orders_payload(unit),
                combat=_combat_profile(unit),
            )
        )

    # Include visible enemy units so the planning/micro layers can reason about them.
    for unit in getattr(bot, "enemy_units", []):
        if getattr(unit, "is_snapshot", False) or not getattr(unit, "is_visible", True) or unit.health_max <= 0:
            continue
        units.append(
            UnitInstance(
                unit_ref=str(unit.tag),
                type_ref=_type_ref_for_sc2(unit, catalog, mapping),
                owner=1,
                pos=Point2(float(unit.position.x), float(unit.position.y)),
                hp=float(unit.health),
                hp_max=float(unit.health_max),
                progress=1.0,
                flags=frozenset(str(getattr(x, "name", x)) for x in getattr(unit, "buffs", ()) or ()),
                production={"energy": float(getattr(unit, "energy", 0) or 0)}
                if getattr(unit, "is_mine", False)
                else {},
                orders=_orders_payload(unit),
                combat=_combat_profile(unit),
            )
        )

    # Keep resource tags in the snapshot so planners can issue concrete gather/build orders.
    resources = [(u, "neutral/vespene_geyser") for u in getattr(bot, "vespene_geyser", [])]
    resources += [(u, "neutral/mineral_field") for u in getattr(bot, "mineral_field", [])]
    for unit, resource_type in resources:
        units.append(
            UnitInstance(
                unit_ref=str(unit.tag),
                type_ref=resource_type,
                owner=-1,
                pos=Point2(float(unit.position.x), float(unit.position.y)),
                hp=max(1.0, float(getattr(unit, "health", 1.0))),
                hp_max=max(1.0, float(getattr(unit, "health_max", 1.0))),
                progress=1.0,
            )
        )

    buildings: list[BuildingInstance] = []
    for structure in [*getattr(bot, "structures", []), *getattr(bot, "enemy_structures", [])]:
        if getattr(structure, "is_snapshot", False) or float(structure.health_max) <= 0:
            continue  # fog placeholders have no current health/readiness observation
        buildings.append(
            BuildingInstance(
                building_ref=str(structure.tag),
                type_ref=_type_ref_for_sc2(structure, catalog, mapping),
                owner=0 if structure.is_mine else 1,
                placement=_placement_from_structure(structure),
                hp=float(structure.health),
                hp_max=float(structure.health_max),
                progress=float(structure.build_progress),
                combat=_combat_profile(structure),
                production={
                    "energy": float(getattr(structure, "energy", 0) or 0) if structure.is_mine else 0.0,
                    "addon_ref": str(structure.add_on_tag) if getattr(structure, "add_on_tag", 0) else None,
                    "queue": [
                        _normalize_ability(getattr(order.ability, "id", order.ability))
                        for order in getattr(structure, "orders", [])
                    ],
                },
                assigned_harvesters=int(getattr(structure, "assigned_harvesters", -1) or -1),
                ideal_harvesters=int(getattr(structure, "ideal_harvesters", -1) or -1),
            )
        )

    map_layers: dict[str, MapLayer] = {}
    for layer_id, pixel_map in (("creep", bot.state.creep), ("visibility", bot.state.visibility)):
        map_layers[layer_id] = MapLayer(
            layer_id=layer_id,
            width=pixel_map.width,
            height=pixel_map.height,
            cells=tuple(tuple(int(v) for v in row) for row in pixel_map.data_numpy.tolist()),
            default=0,
        )

    from .effects import hazards

    return RawGameState(
        hazards=hazards(bot),
        seq=game_loop,
        game_time=float(bot.time),
        tick=game_loop,
        players=players,
        units=tuple(units),
        buildings=tuple(buildings),
        map_layers=map_layers,
        upgrades=tuple(_normalize_upgrade(u, mapping) for u in getattr(bot.state, "upgrades", ())),
    )


def resolve_command(policy: CommandPolicy, intent: Intent) -> dict[str, Any]:
    """Map an Intent to a driver command using CommandPolicy.

    Returns ``{"ability": ..., "target": ...}``.  Raises ValueError for actions
    whose policy status is not verified/software_sim.
    """
    # Intent.kind is semantic; map to action atom names via a small table.
    kind_to_action = {
        "move": "move_to",
        "attack": "attack_move_to",
        "hold_position": "hold_position",
        "patrol": "patrol",
        "stop": "stop",
        "focus_fire": "focus_fire",
        "follow": "follow",
        "load": "load",
        "unload": "unload",
        "use_ability": "use_ability",
        "cancel": "cancel",
        "train": "train",
        "build": "build",
        "research": "research",
        "morph": "morph",
    }
    action = kind_to_action.get(intent.kind)
    if action is None:
        raise ValueError(f"Intent kind {intent.kind!r} has no CommandPolicy action")
    entry = policy.get(action)
    if entry is None:
        raise ValueError(f"CommandPolicy has no entry for {action!r}")
    if entry.status == "pending":
        raise ValueError(f"CommandPolicy action {action!r} is still pending real-machine verification")
    return {"ability": entry.ability, "target": intent.target}

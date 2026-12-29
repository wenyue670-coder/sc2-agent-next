"""Deterministic macro planner with build-order support.

Candidate generation remains separate from automatic scheduling; explicit commands
use propose_macro without adaptive policy substitutions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from game.catalog import GameCatalog
from game.events import Intent
from game.state import GameState

from .combined_orders import compare_routes, specialize
from .macro_budget import select_auto_batch
from .macro_candidates import collect_macro_candidates, filter_observed_pending_supply
from .macro_utils import _build_near, _building_center, _can_afford, _is_idle, _mineral_cost
from .recovery import priorities

# Old private helper names stay importable from this module (T16 relocated them but must not
# break existing imports); see runtime.macro_utils for the implementations.
__all__ = [
    "MacroConfig",
    "_build_near",
    "_building_center",
    "_can_afford",
    "_is_idle",
    "_mineral_cost",
    "_race_types",
    "plan_macro",
    "propose_macro",
    "race_air_production_building_type",
    "race_army_type",
    "race_production_building_type",
    "race_supply_types",
    "race_town_hall_build_type",
]


@dataclass(frozen=True, slots=True)
class MacroConfig:
    enabled: bool = True
    race: str = "terran"
    worker_target: int = 16
    army_target: int = 8
    support_army_target: int = 0
    supply_buffer: int = 2
    min_workers_for_production: int = 12
    gas_miners: int = 2
    mineral_only: bool = False
    adaptive_training: bool = False
    recovery_mode: str | None = None
    infantry_anti_armor: bool = False
    expansion_target: int = 2
    expansion_min_workers: int = 18
    production_building_target: int = 1
    tech_start_time: float = 0.0
    expand_start_time: float = 0.0
    research_start_time: float = 0.0
    unavailable_unit_refs: frozenset[str] = frozenset()
    recent_addon_hosts: frozenset[str] = frozenset()
    campaign: dict[str, Any] | None = None
    arsenal: dict[str, Any] | None = None


def race_supply_types(race: str) -> tuple[str | None, str | None]:
    """Return (supply_build_type, supply_train_type) for a race."""
    types = _race_types(race)
    return types["supply_build_type"], types["supply_train_type"]  # type: ignore[return-value]


def _race_types(race: str) -> dict[str, object]:
    if race == "protoss":
        return {
            "worker_type": "protoss/probe",
            "army_type": "protoss/zealot",
            "support_army_type": "protoss/stalker",
            "town_hall_types": {"protoss/nexus"},
            "town_hall_build_type": "protoss/nexus",
            "army_producers": {"protoss/gateway"},
            "support_army_producers": {"protoss/gateway"},
            "production_building_type": "protoss/gateway",
            "tech_buildings": ["protoss/cybernetics_core", "protoss/robotics_facility", "protoss/stargate"],
            "research_upgrades": ["protoss/charge"],
            "supply_build_type": "protoss/pylon",
            "supply_train_type": None,
            "gas_building_type": "protoss/assimilator",
        }
    if race == "zerg":
        return {
            "worker_type": "zerg/drone",
            "army_type": "zerg/zergling",
            "support_army_type": "zerg/roach",
            "town_hall_types": {"zerg/hatchery", "zerg/lair", "zerg/hive"},
            "town_hall_build_type": "zerg/hatchery",
            "army_producers": {"zerg/hatchery", "zerg/lair", "zerg/hive"},
            "support_army_producers": {"zerg/hatchery", "zerg/lair", "zerg/hive"},
            "production_building_type": "zerg/spawning_pool",
            "tech_buildings": ["zerg/roach_warren", "zerg/hydralisk_den"],
            "research_upgrades": ["zerg/metabolic_boost"],
            "morph_sequence": [("zerg/lair", "zerg/hatchery"), ("zerg/hive", "zerg/lair")],
            "supply_build_type": None,
            "supply_train_type": "zerg/overlord",
            "gas_building_type": "zerg/extractor",
        }
    return {
        "worker_type": "terran/scv",
        "army_type": "terran/marine",
        "support_army_type": "terran/medivac",
        "town_hall_types": {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress"},
        "town_hall_build_type": "terran/command_center",
        "army_producers": {"terran/barracks"},
        "support_army_producers": {"terran/starport"},
        "production_building_type": "terran/barracks",
        "tech_buildings": ["terran/factory", "terran/starport"],
        "research_upgrades": ["terran/stimpack"],
        "supply_build_type": "terran/supply_depot",
        "supply_train_type": None,
        "gas_building_type": "terran/refinery",
    }


def race_army_type(race: str) -> str:
    """The race's basic army unit - what "造兵" means when the player names no unit.

    Playing a real match surfaced why this is needed: sitting on 5000 unspent minerals,
    saying 造兵 seven times got the same "which unit?" question back every time. The answer
    was already in this table; nothing was willing to look it up.
    """
    return str(_race_types(race)["army_type"])


def race_town_hall_build_type(race: str) -> str:
    value = _race_types(race)["town_hall_build_type"]
    assert isinstance(value, str)
    return value


def race_production_building_type(race: str) -> str:
    value = _race_types(race)["production_building_type"]
    assert isinstance(value, str)
    return value


def race_air_production_building_type(race: str) -> str:
    return {
        "terran": "terran/starport",
        "protoss": "protoss/stargate",
        "zerg": "zerg/spire",
    }.get(race, "terran/starport")


def propose_macro(state: GameState, catalog: GameCatalog, config: MacroConfig) -> list[Intent]:
    """Candidate view with race types resolved at call time."""
    if not config.enabled:
        return []
    if state.players.get(0) is None:
        return []
    return collect_macro_candidates(state, catalog, config, _race_types(config.race))


def plan_macro(state: GameState, catalog: GameCatalog, config: MacroConfig) -> list[Intent]:
    """Filter observed pending supply before applying the automatic spending budget."""
    if config.arsenal and config.arsenal.get("compared"):
        return compare_routes(state, catalog, config, plan_macro)
    types = _race_types(config.race)
    candidates = collect_macro_candidates(state, catalog, config, types, automatic=True) if config.enabled else []
    candidates = specialize(state, catalog, config, candidates)
    candidates = filter_observed_pending_supply(
        state, catalog, candidates, types, config.supply_buffer if config.adaptive_training else 0
    )
    supply_types = frozenset(
        str(value) for value in (types["supply_build_type"], types["supply_train_type"]) if isinstance(value, str)
    )
    return select_auto_batch(state, catalog, config, priorities(candidates, config.recovery_mode), supply_types)

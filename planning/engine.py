"""Deterministic planning/solver engine for the browser planning workbench.

The engine is intentionally rule-based and explainable: every suggestion carries
rationale, priority and confidence. It does not depend on an LLM for core
decisions; LLM text can be layered on top later without changing the solver.
"""

from __future__ import annotations

from typing import Any

from game import GameCatalog, GridPos
from tactical_map.regions import MapModel, Region

from .models import (
    MapAction,
    PlanningState,
    PlanProposal,
    ProductionAction,
)

_RACE_ARMY = {
    "terran": "terran/marine",
    "protoss": "protoss/stalker",
    "zerg": "zerg/roach",
}

_RACE_WORKER = {
    "terran": "terran/scv",
    "protoss": "protoss/probe",
    "zerg": "zerg/drone",
}

_RACE_SUPPLY = {
    "terran": "terran/supply_depot",
    "protoss": "protoss/pylon",
    "zerg": "zerg/overlord",
}

_WORKER_TARGET = 16
_ARMY_TARGET = 8
_SUPPLY_MARGIN = 2


def default_map_model() -> MapModel:
    """V1 fixture map with standard planning regions.

    Real map geometry will replace this in a later iteration; the engine only
    needs named regions to produce explainable map suggestions.
    """
    return MapModel(
        map_id="default_plan",
        width=256,
        height=256,
        regions=(
            Region("main_base", GridPos(20, 20), GridPos(45, 45), display_name_zh="主基地"),
            Region("natural", GridPos(50, 20), GridPos(75, 45), display_name_zh="二矿"),
            Region("enemy_natural", GridPos(180, 210), GridPos(205, 235), display_name_zh="敌方二矿"),
            Region("enemy_base", GridPos(210, 210), GridPos(235, 235), display_name_zh="敌方主基地"),
        ),
    )


def map_model_to_dict(model: MapModel) -> dict[str, Any]:
    return {
        "map_id": model.map_id,
        "width": model.width,
        "height": model.height,
        "regions": [
            {
                "region_id": r.region_id,
                "display_name_zh": r.display_name_zh,
                "tl": {"x": r.tl.x, "y": r.tl.y},
                "br": {"x": r.br.x, "y": r.br.y},
                "center": {"x": r.center.x, "y": r.center.y},
            }
            for r in model.regions
        ],
    }


class PlanningEngine:
    def __init__(self, catalog: GameCatalog):
        self.catalog = catalog
        self.map_model = default_map_model()

    def context(self) -> dict[str, Any]:
        return map_model_to_dict(self.map_model)

    def advise(
        self,
        state: PlanningState,
        focus: str = "auto",
        message: str = "",
    ) -> PlanProposal:
        race = state.race if state.race in _RACE_ARMY else "terran"
        worker_type = _RACE_WORKER[race]
        army_type = _RACE_ARMY[race]
        supply_type = _RACE_SUPPLY[race]

        worker_count = sum(1 for u in state.units if u.owner == 0 and self._is_worker(u.type_ref))
        army_count = sum(1 for u in state.units if u.owner == 0 and not self._is_worker(u.type_ref))
        enemy_count = sum(1 for u in state.units if u.owner not in (0, -1))
        supply_blocked = state.supply_cap > 0 and state.supply_used >= state.supply_cap - _SUPPLY_MARGIN

        rationale: list[str] = []
        map_actions: list[MapAction] = []
        production_actions: list[ProductionAction] = []
        tactic_ref: str | None = None
        confidence = 0.6

        # Production basics.
        if worker_count < _WORKER_TARGET:
            missing = _WORKER_TARGET - worker_count
            production_actions.append(
                ProductionAction(action="train", type_ref=worker_type, reason=f"农民不足，缺 {missing}", priority=90)
            )
            rationale.append(f"当前农民 {worker_count}，低于目标 {_WORKER_TARGET}，建议补农民。")
        else:
            rationale.append(f"农民数量 {worker_count} 已达标。")

        if supply_blocked:
            production_actions.append(
                ProductionAction(action="build", type_ref=supply_type, reason="人口即将卡住", priority=95)
            )
            rationale.append(f"人口 {state.supply_used}/{state.supply_cap} 即将卡人口，建议补 {supply_type}。")

        if army_count < _ARMY_TARGET:
            missing = _ARMY_TARGET - army_count
            production_actions.append(
                ProductionAction(action="train", type_ref=army_type, reason=f"战斗部队不足，缺 {missing}", priority=80)
            )
            rationale.append(f"战斗单位仅 {army_count}，低于目标 {_ARMY_TARGET}，建议补 {army_type}。")

        else:
            rationale.append(f"战斗单位 {army_count} 已达标。")

        can_command = race == "terran" and any(u.owner == 0 and u.type_ref == "terran/marine" for u in state.units)
        # Focus / user message.
        text = (message or "").lower()
        if focus == "auto":
            focus = {
                "防守": "defend",
                "守家": "defend",
                "先防守": "defend",
                "进攻": "attack",
                "前压": "attack",
                "开矿": "expand",
                "扩张": "expand",
            }.get(text.strip(), "auto")
        if focus == "defend":
            map_actions.append(MapAction(kind="defend", region_id="main_base", label_zh="防守主基地", priority=100))
            tactic_ref = "hold_ramp" if can_command else None
            rationale.append("玩家意图偏防守：建议在主场区域驻守，遇敌再反击。")
            confidence = 0.8
        elif focus == "attack":
            map_actions.append(
                MapAction(kind="attack", region_id="enemy_natural", label_zh="压制敌方二矿", priority=90)
            )
            tactic_ref = "bio_push" if can_command else None
            rationale.append("玩家意图偏进攻：建议向敌方二矿方向推进。")
            confidence = 0.8
        elif focus == "expand":
            map_actions.append(MapAction(kind="expand", region_id="natural", label_zh="开二矿", priority=85))
            production_actions.append(
                ProductionAction(
                    action="build",
                    type_ref=self._base_type(race),
                    reason="扩张二矿",
                    priority=70,
                )
            )
            rationale.append("玩家意图偏扩张：建议在二矿区域放下基地。")
            confidence = 0.75
        elif enemy_count > 0:
            map_actions.append(
                MapAction(kind="defend", region_id="main_base", label_zh="检测到敌人，先防守", priority=95)
            )
            tactic_ref = "hold_ramp" if can_command else None
            rationale.append(f"检测到 {enemy_count} 个敌方单位，建议先防守再反打。")
            confidence = 0.7
        else:
            map_actions.append(MapAction(kind="rally", region_id="main_base", label_zh="集结兵力", priority=60))
            rationale.append("局势平稳：先补经济/兵力，集结后再决定进攻。")

        if not tactic_ref and any(a.kind in {"attack", "defend"} for a in map_actions):
            rationale.append("本局没有兼容的可用部队。仅预览生产，暂不挂载战术。")
        # Alternatives.
        alternatives = ["暴兵后前压", "优先开二矿", "先防守反打"]

        return PlanProposal(
            summary_zh="".join(rationale[:2]),
            rationale_zh=rationale,
            map_actions=map_actions,
            production_actions=production_actions,
            tactic_ref=tactic_ref,
            confidence=confidence,
            alternatives=alternatives,
        )

    def resource_cost(self, type_ref: str) -> dict[str, int]:
        try:
            entry = self.catalog.resolve(type_ref)
        except KeyError:
            return {}
        return {
            "minerals": int(entry.costs.get("minerals", 0)),
            "vespene": int(entry.costs.get("vespene", 0)),
        }

    def _is_worker(self, type_ref: str) -> bool:
        try:
            entry = self.catalog.resolve(type_ref)
        except KeyError:
            return False
        return "worker" in entry.roles

    def _base_type(self, race: str) -> str:
        for entry in self.catalog.buildings:
            if entry.race == race and "town_hall" in entry.roles and entry.morphs_from is None:
                return entry.id
        return "terran/command_center"

"""Planning workbench contracts (pydantic, external API boundary)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class PlanningUnit(BaseModel):
    type_ref: str
    x: float = 0.0
    y: float = 0.0
    owner: int = 0


class PlanningBuilding(BaseModel):
    type_ref: str
    x: float = 0.0
    y: float = 0.0


class PlanningState(BaseModel):
    race: str = "terran"
    minerals: int = 0
    vespene: int = 0
    supply_used: int = 0
    supply_cap: int = 0
    units: list[PlanningUnit] = Field(default_factory=list)
    buildings: list[PlanningBuilding] = Field(default_factory=list)


class MapAction(BaseModel):
    kind: str
    region_id: str
    label_zh: str = ""
    priority: int = 0


class ProductionAction(BaseModel):
    action: str
    type_ref: str
    reason: str = ""
    priority: int = 0
    count: int = 1


class PlanProposal(BaseModel):
    summary_zh: str
    rationale_zh: list[str] = Field(default_factory=list)
    map_actions: list[MapAction] = Field(default_factory=list)
    production_actions: list[ProductionAction] = Field(default_factory=list)
    tactic_ref: str | None = None
    tactic_patch: dict[str, Any] | None = None
    confidence: float = 0.5
    alternatives: list[str] = Field(default_factory=list)


class PlanAdviseRequest(BaseModel):
    quick: bool = False
    mode: Literal["standard", "mission", "replan"] = "standard"
    plan_id: str = Field(default="", max_length=64)
    message: str = Field(default="", max_length=4000)
    focus: str = "auto"


class PlanContext(BaseModel):
    map: dict[str, Any]
    state: PlanningState

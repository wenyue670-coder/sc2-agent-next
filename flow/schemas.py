"""Pydantic schemas for FlowAssembly / Group / Strategy / Step (spec 001-005)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, model_validator

if TYPE_CHECKING:
    from .compiler import FlowCompiler


class CompositionEntry(BaseModel):
    min: int = 0
    target: int | None = None
    max: int | None = None

    @model_validator(mode="after")
    def _fill(self) -> CompositionEntry:
        if self.target is None:
            self.target = self.min
        if self.max is None:
            self.max = self.target
        if self.min > self.target or self.target > self.max:
            raise ValueError("composition must satisfy min <= target <= max")
        return self


class ReplenishSpec(BaseModel):
    enabled: bool = True
    check_every_seconds: float = 10.0


class SelectorSpec(BaseModel):
    source: str = "global"
    filters: dict[str, list[str]] = Field(default_factory=dict)


class AllocationSpec(BaseModel):
    pool_key: str = "default"
    share: int | None = None
    priority: Literal["user", "safety", "tactical", "strategy"] = "strategy"


class GroupSpec(BaseModel):
    group_id: str
    name: str = ""
    display_name_zh: str = ""
    composition: dict[str, CompositionEntry | int] = Field(default_factory=dict)
    assemble_at: dict[str, Any] = Field(default_factory=dict)
    refill_anchor: str = "group_center"
    replenish: ReplenishSpec = Field(default_factory=ReplenishSpec)
    selector: SelectorSpec = Field(default_factory=SelectorSpec)
    allocation: AllocationSpec = Field(default_factory=AllocationSpec)
    idle_timeout_seconds: float | None = None

    @model_validator(mode="before")
    @classmethod
    def _expand_composition(cls, data: Any) -> Any:
        if isinstance(data, dict):
            comp = data.get("composition", {})
            for key, value in list(comp.items()):
                if isinstance(value, int):
                    comp[key] = {"min": value, "target": value, "max": value}
        return data


class ParamSpec(BaseModel):
    type: str = "int"
    default: Any = None
    live_editable: bool = False


class VariableSpec(BaseModel):
    type: str = "any"
    default: Any = None


class SlotSpec(BaseModel):
    name: str
    display_name_zh: str = ""


class BranchSpec(BaseModel):
    branch_id: str
    when: dict[str, Any] | None = None
    do: list[dict[str, Any]] = Field(default_factory=list)


class StepSpec(BaseModel):
    step_id: str
    display_name_zh: str = ""
    locals: dict[str, Any] = Field(default_factory=dict)
    progress: dict[str, Any] | None = None
    branches: list[BranchSpec] = Field(default_factory=list)


class EdgeSpec(BaseModel):
    from_: str = Field(alias="from")
    to: str
    kind: str
    reason: str
    max_iterations: int | None = None

    model_config = {"populate_by_name": True}


class LoopLimits(BaseModel):
    max_step_transitions: int = 100


class StrategySpec(BaseModel):
    manifest_version: int = 1
    id: str
    version: int = 1
    race: list[str] = Field(default_factory=lambda: ["terran"])
    display_name_zh: str = ""
    description_zh: str = ""
    usage_zh: str = ""
    boundaries_zh: str = ""
    group_slots: list[SlotSpec] = Field(default_factory=list)
    params: dict[str, ParamSpec] = Field(default_factory=dict)
    variables: dict[str, VariableSpec] = Field(default_factory=dict)
    static_preconditions: list[str] = Field(default_factory=list)
    initial_step: str
    steps: list[StepSpec] = Field(default_factory=list)
    edges: list[EdgeSpec] = Field(default_factory=list)
    on_exit: Literal["keep_idle", "release"] = "keep_idle"
    loop_limits: LoopLimits = Field(default_factory=LoopLimits)
    tests: list[str] = Field(default_factory=list)


class ProductionInstanceSpec(BaseModel):
    instance_id: str
    module_ref: str
    version: int = 1
    params: dict[str, Any] = Field(default_factory=dict)


class StrategyInstanceSpec(BaseModel):
    instance_id: str
    strategy_ref: str
    version: int = 1
    bindings: dict[str, str | None] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)


class FlowAssembly(BaseModel):
    assembly_schema_version: int = 1
    id: str
    race: str = "terran"
    production_sequence: list[ProductionInstanceSpec] = Field(default_factory=list)
    groups: list[GroupSpec] = Field(default_factory=list)
    strategy_instances: list[StrategyInstanceSpec] = Field(default_factory=list)

    def validate_and_compile(self, compiler: FlowCompiler) -> Any:
        return compiler.compile_assembly(self)

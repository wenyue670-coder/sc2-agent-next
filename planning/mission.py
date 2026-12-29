"""Data shared by the read-only planner and the live, observation-driven executor."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Limit the model to production paths with an explicit, observable outcome.
UNITS = {
    "terran": {"scv": "工人", "marine": "枪兵", "marauder": "掠夺者", "medivac": "医疗运输机", "siege_tank": "坦克"},
    "protoss": {"probe": "探机", "zealot": "狂热者", "stalker": "追猎者", "immortal": "不朽者"},
    "zerg": {"drone": "工蜂", "roach": "蟑螂", "hydralisk": "刺蛇", "queen": "女王"},
}
BUILDINGS = {
    "terran": {"barracks": "兵营", "factory": "重工厂", "starport": "星港", "refinery": "精炼厂"},
    "protoss": {"gateway": "传送门", "cybernetics_core": "机械控制核心", "robotics_facility": "机械台"},
    "zerg": {"spawning_pool": "孵化池", "roach_warren": "蟑螂巢穴", "hydralisk_den": "刺蛇巢穴"},
}
SUPPLY = {"terran": "terran/supply_depot", "protoss": "protoss/pylon", "zerg": "zerg/overlord"}
BASE = {"terran": "terran/command_center", "protoss": "protoss/nexus", "zerg": "zerg/hatchery"}
PRODUCTION = {"train", "build", "supply", "expand"}
TACTICS = {"hold": "hold_ramp", "push": "bio_push"}
PARAMS = {
    "hold_ramp": {"hold_region": "ramp", "min_units": 8},
    "bio_push": {"target_region": "enemy_natural", "min_marines": 8, "min_medivacs": 1},
}
TIMEOUT = 240
MAX_AGE = 60


def choices(race: str, buildings: bool = False) -> dict[str, str]:
    return {race + "/" + ref: name for ref, name in (BUILDINGS if buildings else UNITS).get(race, {}).items()}


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    action: Literal[
        "train",
        "build",
        "supply",
        "expand",
        "hold",
        "push",
        "wait_units",
        "wait_minerals",
        "wait_supply",
        "wait_signal",
    ]
    type_ref: str | None = Field(default=None, max_length=52)
    count: int | None = Field(default=None, ge=1, le=5000)

    @model_validator(mode="after")
    def shape(self) -> Self:
        required = {"action"}
        if self.action in {"train", "build", "wait_units"}:
            required.add("type_ref")
            if not self.type_ref:
                raise ValueError("缺少类型")
        if self.action in {"train", "build", "wait_units", "wait_minerals", "wait_supply"}:
            required.add("count")
            limit = {"train": 24, "build": 4, "wait_units": 100, "wait_supply": 200, "wait_minerals": 5000}[self.action]
            if self.count is None or self.count > limit:
                raise ValueError("数量超出范围")
        if self.model_fields_set != required:
            raise ValueError("动作参数不匹配")
        return self

    def target(self, race: str) -> str:
        if self.action == "supply":
            return SUPPLY[race]
        if self.action == "expand":
            return BASE[race]
        return self.type_ref or ""

    def order(self, race: str) -> dict[str, object]:
        cmd = {"train": "train_unit", "build": "build_structure", "supply": "build_supply", "expand": "expand"}[
            self.action
        ]
        return {"command": cmd, "type_ref": self.target(race), "count": self.count or 1}

    def label(self, race: str) -> str:
        ref = self.target(race)
        name = choices(race, self.action == "build").get(ref, ref)
        return {
            "train": f"训练 {self.count} 个{name}，等待观察到新增单位",
            "build": f"建造 {self.count} 座{name}，等到完工",
            "supply": "补一次人口，等到补给单位或建筑完成",
            "expand": "新建一座基地，等到完工",
            "hold": "切换为守坡策略，至少需要 1 个可调配枪兵",
            "push": "切换为步兵前压，需 8 个可调配枪兵和 1 架医疗运输机，基地附近无可见敌军",
            "wait_units": f"等待可调配的{name}达到 {self.count} 个",
            "wait_minerals": f"等待矿量达到 {self.count}",
            "wait_supply": f"等待剩余人口达到 {self.count}",
            "wait_signal": "等待你点击「继续任务」",
        }[self.action]


class Mission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    summary: str = Field(min_length=1, max_length=180)
    steps: list[Step] = Field(min_length=1, max_length=8)

    def check(self, race: str) -> None:
        if race not in UNITS:
            raise ValueError("未知种族，无法规划。")
        for i, s in enumerate(self.steps):
            if s.type_ref and s.type_ref not in choices(race, s.action == "build"):
                raise ValueError("本局不支持指定单位或建筑。")
            if s.action in TACTICS and race != "terran":
                raise ValueError("守坡和步兵前压目前只支持人族。")
            if s.action == "push" and i != len(self.steps) - 1:
                raise ValueError("前压只可作为任务最后一步。")
        if self.steps[-1].action.startswith("wait_"):
            raise ValueError("请说明等待条件满足后要做什么。")
        if sum(s.action == "wait_signal" for s in self.steps) > 1:
            raise ValueError("每份任务最多设置一次手动继续。")

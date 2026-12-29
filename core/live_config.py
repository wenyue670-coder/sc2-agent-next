"""Trusted configuration for one game. Changing a flag never issues orders."""

from pydantic import BaseModel


class LivePipelineConfig(BaseModel):
    """一局对局的启动参数：地图/种族/对手/策略/运营开关，以及各调度间隔。"""

    map_name: str = "auto"
    game_seconds: int | None = None
    race: str = "terran"
    # Who we are playing against. Both were hardcoded in the driver, so "give me a normal
    # difficulty match" could not be asked for.
    opponent_race: str = "zerg"
    difficulty: str = "easy"
    strategy_instance_id: str = "main"
    group_id: str = "main_group"
    strategy_ref: str | None = None
    group_type_ref: str = "terran/scv"
    group_min: int = 1
    group_target: int = 4
    group_max: int = 4
    min_marines: int = 8
    min_medivacs: int = 1
    # Region IDs must match the live spatial model and the strategy defaults.
    target_region: str = "enemy_natural"
    hold_region: str = "ramp"
    projection_interval: float = 3.0
    projection_horizon: float = 30.0
    worker_target: int = 20
    macro_enabled: bool = False
    macro_interval: float = 2.0
    reengage_after_seconds: float = 5.0
    combined_arms: str = ""
    execution_receipts: bool = False
    directive_shadow: bool = False
    directive_confirm: bool = False

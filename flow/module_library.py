"""V1 built-in Strategy library (offline authored, compiled before runtime)."""

from __future__ import annotations

from .schemas import (
    BranchSpec,
    EdgeSpec,
    LoopLimits,
    ParamSpec,
    SlotSpec,
    StepSpec,
    StrategySpec,
)
from .sustain_push import SUSTAIN_PUSH

BIO_PUSH: StrategySpec = StrategySpec(
    id="bio_push",
    version=1,
    race=["terran"],
    display_name_zh="两船兵前压",
    description_zh="运输机数量达标后的正面推进",
    group_slots=[SlotSpec(name="main", display_name_zh="主战部队")],
    params={
        "target_region": ParamSpec(type="region", default="enemy_natural", live_editable=False),
        "min_marines": ParamSpec(type="int", default=12, live_editable=True),
        "min_medivacs": ParamSpec(type="int", default=2, live_editable=True),
        # "兵力不足撤退" needs a trigger: without it the declared failed/UNITS_LOST edges
        # were unreachable and a wiped group kept issuing no-op actions forever.
        "retreat_hp_ratio": ParamSpec(type="float", default=0.35, live_editable=True),
        # Event-driven retreat (ADR-0033/0035): losing an actual unit is a different signal from
        # chip damage, so casualties pull the army out earlier than the raw hp floor would.
        "retreat_casualty_hp_ratio": ParamSpec(type="float", default=0.6, live_editable=True),
    },
    variables={},
    initial_step="formup",
    steps=[
        StepSpec(
            step_id="formup",
            display_name_zh="集结等待",
            branches=[
                BranchSpec(
                    branch_id="b_empty",
                    when={"op": "==", "args": [{"op": "group_count", "args": ["main"]}, {"op": "const", "args": [0]}]},
                    do=[{"op": "exit_strategy", "args": ["failed", "GROUP_EMPTY"]}],
                ),
                BranchSpec(
                    branch_id="b_formed",
                    when={
                        "op": "and",
                        "args": [
                            {
                                "op": ">=",
                                "args": [
                                    {"op": "group_count", "args": ["main", "terran/marine"]},
                                    {"op": "param", "args": ["min_marines"]},
                                ],
                            },
                            {
                                "op": ">=",
                                "args": [
                                    {"op": "group_count", "args": ["main", "terran/medivac"]},
                                    {"op": "param", "args": ["min_medivacs"]},
                                ],
                            },
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["done", "FORMED"]}],
                ),
            ],
        ),
        StepSpec(
            step_id="advance",
            display_name_zh="向目标推进",
            branches=[
                BranchSpec(
                    branch_id="b_lost",
                    when={
                        "op": "<=",
                        "args": [
                            {"op": "group_hp_ratio", "args": ["main"]},
                            {"op": "param", "args": ["retreat_hp_ratio"]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["failed", "UNITS_LOST"]}],
                ),
                BranchSpec(
                    # Being shot at IS contact, even when fewer enemies are visible than the
                    # ambush threshold: walking on through incoming fire is how an army dies
                    # without ever entering its combat step (ADR-0033 under_attack is slot-scoped).
                    branch_id="b_shot_at",
                    when={"op": "under_attack", "args": ["main"]},
                    do=[{"op": "exit_step", "args": ["interrupted", "AMBUSHED"]}],
                ),
                BranchSpec(
                    branch_id="b_ambush",
                    when={
                        "op": ">",
                        "args": [
                            {
                                "op": "enemy_count_near",
                                "args": [{"op": "group_center", "args": ["main"]}, {"op": "const", "args": [15]}],
                            },
                            {"op": "const", "args": [8]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["interrupted", "AMBUSHED"]}],
                ),
                BranchSpec(
                    branch_id="b_default",
                    when=None,
                    do=[
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": "terran/marine",
                                "action": "move_to",
                                "params": {
                                    "target": {
                                        "op": "region_center",
                                        "args": [{"op": "param", "args": ["target_region"]}],
                                    }
                                },
                            },
                        }
                    ],
                ),
            ],
        ),
        StepSpec(
            step_id="combat",
            display_name_zh="接战",
            branches=[
                BranchSpec(
                    branch_id="b_clear",
                    when={
                        "op": "<=",
                        "args": [
                            {
                                "op": "enemy_count_near",
                                "args": [{"op": "group_center", "args": ["main"]}, {"op": "const", "args": [20]}],
                            },
                            {"op": "const", "args": [2]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["done", "ENEMY_CLEARED"]}],
                ),
                BranchSpec(
                    branch_id="b_casualties",
                    when={
                        "op": "and",
                        "args": [
                            {"op": "event_occurred", "args": ["unit_lost"]},
                            {
                                "op": "<=",
                                "args": [
                                    {"op": "group_hp_ratio", "args": ["main"]},
                                    {"op": "param", "args": ["retreat_casualty_hp_ratio"]},
                                ],
                            },
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["failed", "UNITS_LOST"]}],
                ),
                BranchSpec(
                    branch_id="b_lost",
                    when={
                        "op": "<=",
                        "args": [
                            {"op": "group_hp_ratio", "args": ["main"]},
                            {"op": "param", "args": ["retreat_hp_ratio"]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["failed", "UNITS_LOST"]}],
                ),
                BranchSpec(
                    branch_id="b_fight",
                    when=None,
                    do=[
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": "terran/marine",
                                "action": "attack_move_to",
                                "params": {
                                    "target": {
                                        "op": "region_center",
                                        "args": [{"op": "param", "args": ["target_region"]}],
                                    }
                                },
                            },
                        }
                    ],
                ),
            ],
        ),
        StepSpec(
            step_id="retreat",
            display_name_zh="撤退",
            branches=[
                BranchSpec(
                    branch_id="b_safe",
                    when={
                        "op": "<=",
                        "args": [
                            {
                                "op": "enemy_count_near",
                                "args": [{"op": "group_center", "args": ["main"]}, {"op": "const", "args": [20]}],
                            },
                            {"op": "const", "args": [0]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["done", "SAFE"]}],
                ),
                BranchSpec(
                    branch_id="b_default",
                    when=None,
                    do=[
                        # Consume the casualty event: a strategy-level event is accumulated for the
                        # strategy's lifetime, so without this the army would be permanently
                        # "just took losses" and could never advance again (ADR-0033).
                        {"op": "clear_event", "args": ["unit_lost"]},
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": "terran/marine",
                                "action": "move_to",
                                "params": {"target": {"op": "region_center", "args": ["main_base"]}},
                            },
                        },
                    ],
                ),
            ],
        ),
        StepSpec(
            step_id="hold",
            display_name_zh="驻守",
            branches=[
                BranchSpec(
                    branch_id="b_done",
                    when=None,
                    do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                )
            ],
        ),
    ],
    edges=[
        EdgeSpec(from_="formup", to="advance", kind="done", reason="FORMED"),
        EdgeSpec(from_="advance", to="combat", kind="interrupted", reason="AMBUSHED"),
        EdgeSpec(from_="combat", to="advance", kind="done", reason="ENEMY_CLEARED", max_iterations=20),
        # Bounded so a low-hp army that keeps re-engaging ends in a visible LOOP_LIMIT
        # failure instead of oscillating until the global transition cap.
        EdgeSpec(from_="combat", to="retreat", kind="failed", reason="UNITS_LOST", max_iterations=5),
        EdgeSpec(from_="advance", to="retreat", kind="failed", reason="UNITS_LOST", max_iterations=5),
        EdgeSpec(from_="retreat", to="hold", kind="done", reason="SAFE"),
    ],
    on_exit="release",
    loop_limits=LoopLimits(max_step_transitions=100),
    tests=["bio_push_ambush_v1"],
)

HOLD_RAMP: StrategySpec = StrategySpec(
    id="hold_ramp",
    version=1,
    race=["terran"],
    display_name_zh="守斜坡/守二矿",
    description_zh="在指定区域保持驻守，遇敌反击，兵力不足撤退。",
    group_slots=[SlotSpec(name="main", display_name_zh="防守部队")],
    params={
        "hold_region": ParamSpec(type="region", default="ramp", live_editable=False),
        "min_units": ParamSpec(type="int", default=8, live_editable=True),
        "retreat_hp_ratio": ParamSpec(type="float", default=0.35, live_editable=True),
        # Same event-driven retreat as bio_push (ADR-0033/0035): a real casualty pulls the
        # defenders out earlier than the raw hp floor would.
        "retreat_casualty_hp_ratio": ParamSpec(type="float", default=0.6, live_editable=True),
    },
    variables={},
    initial_step="hold",
    steps=[
        StepSpec(
            step_id="hold",
            display_name_zh="驻守",
            branches=[
                BranchSpec(
                    branch_id="b_empty",
                    when={"op": "==", "args": [{"op": "group_count", "args": ["main"]}, {"op": "const", "args": [0]}]},
                    do=[{"op": "exit_strategy", "args": ["failed", "GROUP_EMPTY"]}],
                ),
                BranchSpec(
                    branch_id="b_lost",
                    when={
                        "op": "<=",
                        "args": [
                            {"op": "group_hp_ratio", "args": ["main"]},
                            {"op": "param", "args": ["retreat_hp_ratio"]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["failed", "UNITS_LOST"]}],
                ),
                BranchSpec(
                    branch_id="b_attack",
                    when={
                        "op": ">",
                        "args": [
                            {
                                "op": "enemy_count_near",
                                "args": [{"op": "group_center", "args": ["main"]}, {"op": "const", "args": [12]}],
                            },
                            {"op": "const", "args": [0]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["interrupted", "AMBUSHED"]}],
                ),
                BranchSpec(
                    # Taking fire counts as contact even when the shooter is outside the 12-range
                    # sweep: a defender that only reacts to what it can see gets whittled down.
                    branch_id="b_shot_at",
                    when={"op": "under_attack", "args": ["main"]},
                    do=[{"op": "exit_step", "args": ["interrupted", "AMBUSHED"]}],
                ),
                BranchSpec(
                    branch_id="b_default",
                    when=None,
                    do=[
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": "terran/marine",
                                "action": "hold_position",
                                "params": {},
                            },
                        }
                    ],
                ),
            ],
        ),
        StepSpec(
            step_id="defend",
            display_name_zh="反击",
            branches=[
                BranchSpec(
                    branch_id="b_clear",
                    when={
                        "op": "<=",
                        "args": [
                            {
                                "op": "enemy_count_near",
                                "args": [{"op": "group_center", "args": ["main"]}, {"op": "const", "args": [20]}],
                            },
                            {"op": "const", "args": [0]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["done", "ENEMY_CLEARED"]}],
                ),
                BranchSpec(
                    branch_id="b_casualties",
                    when={
                        "op": "and",
                        "args": [
                            {"op": "event_occurred", "args": ["unit_lost"]},
                            {
                                "op": "<=",
                                "args": [
                                    {"op": "group_hp_ratio", "args": ["main"]},
                                    {"op": "param", "args": ["retreat_casualty_hp_ratio"]},
                                ],
                            },
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["failed", "UNITS_LOST"]}],
                ),
                BranchSpec(
                    branch_id="b_lost",
                    when={
                        "op": "<=",
                        "args": [
                            {"op": "group_hp_ratio", "args": ["main"]},
                            {"op": "param", "args": ["retreat_hp_ratio"]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["failed", "UNITS_LOST"]}],
                ),
                BranchSpec(
                    branch_id="b_default",
                    when=None,
                    do=[
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": "terran/marine",
                                "action": "attack_move_to",
                                # The region id comes from the hold_region PARAM; passing the
                                # literal string "hold_region" looked up a region that never
                                # exists, so the counter-attack never had a target.
                                "params": {
                                    "target": {
                                        "op": "region_center",
                                        "args": [{"op": "param", "args": ["hold_region"]}],
                                    }
                                },
                            },
                        }
                    ],
                ),
            ],
        ),
        StepSpec(
            step_id="retreat",
            display_name_zh="撤退",
            branches=[
                BranchSpec(
                    branch_id="b_safe",
                    when={
                        "op": "<=",
                        "args": [
                            {
                                "op": "enemy_count_near",
                                "args": [{"op": "group_center", "args": ["main"]}, {"op": "const", "args": [20]}],
                            },
                            {"op": "const", "args": [0]},
                        ],
                    },
                    do=[{"op": "exit_step", "args": ["done", "SAFE"]}],
                ),
                BranchSpec(
                    branch_id="b_default",
                    when=None,
                    do=[
                        {"op": "clear_event", "args": ["unit_lost"]},
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": "terran/marine",
                                "action": "move_to",
                                "params": {"target": {"op": "region_center", "args": ["main_base"]}},
                            },
                        },
                    ],
                ),
            ],
        ),
    ],
    edges=[
        EdgeSpec(from_="hold", to="defend", kind="interrupted", reason="AMBUSHED"),
        EdgeSpec(from_="defend", to="hold", kind="done", reason="ENEMY_CLEARED", max_iterations=50),
        EdgeSpec(from_="defend", to="retreat", kind="failed", reason="UNITS_LOST", max_iterations=5),
        EdgeSpec(from_="hold", to="retreat", kind="failed", reason="UNITS_LOST", max_iterations=5),
        EdgeSpec(from_="retreat", to="hold", kind="done", reason="SAFE"),
    ],
    on_exit="keep_idle",
    loop_limits=LoopLimits(max_step_transitions=100),
    tests=["hold_ramp_ambush_v1"],
)

WORKER_MOVE: StrategySpec = StrategySpec(
    id="worker_move",
    version=1,
    race=["terran"],
    display_name_zh="SCV 机动演示",
    description_zh="使用开局 SCV 移动一次后驻守，验证主链路真实指令且不刷屏。",
    group_slots=[SlotSpec(name="main", display_name_zh="机动单位")],
    params={},
    variables={},
    initial_step="move",
    steps=[
        StepSpec(
            step_id="move",
            display_name_zh="移动",
            branches=[
                BranchSpec(
                    branch_id="b_empty",
                    when={"op": "==", "args": [{"op": "group_count", "args": ["main"]}, {"op": "const", "args": [0]}]},
                    do=[{"op": "exit_strategy", "args": ["failed", "GROUP_EMPTY"]}],
                ),
                BranchSpec(
                    branch_id="b_default",
                    when=None,
                    do=[
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": "terran/scv",
                                "action": "move_to",
                                "params": {"target": {"op": "group_center", "args": ["main"]}},
                            },
                        },
                        {"op": "exit_step", "args": ["done", "MOVED"]},
                    ],
                ),
            ],
        ),
        StepSpec(
            step_id="hold",
            display_name_zh="驻守",
            branches=[
                BranchSpec(
                    branch_id="b_default",
                    when=None,
                    do=[
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": "terran/scv",
                                "action": "hold_position",
                                "params": {},
                            },
                        },
                        {"op": "exit_strategy", "args": ["done", "HOLD"]},
                    ],
                )
            ],
        ),
    ],
    edges=[EdgeSpec(from_="move", to="hold", kind="done", reason="MOVED")],
    on_exit="keep_idle",
    loop_limits=LoopLimits(max_step_transitions=100),
    tests=[],
)

WORKER_RUSH: StrategySpec = StrategySpec(
    id="worker_rush",
    version=1,
    race=["terran", "protoss", "zerg"],
    display_name_zh="工人冲锋",
    description_zh="开局直接让工人攻击敌方中心，支持三族（通过 unit_type 参数指定单位类型）。",
    group_slots=[SlotSpec(name="main", display_name_zh="冲锋单位")],
    params={
        "unit_type": ParamSpec(type="string", default="terran/scv", live_editable=False),
    },
    variables={},
    initial_step="attack",
    steps=[
        StepSpec(
            step_id="attack",
            display_name_zh="攻击",
            branches=[
                BranchSpec(
                    branch_id="b_empty",
                    when={"op": "==", "args": [{"op": "group_count", "args": ["main"]}, {"op": "const", "args": [0]}]},
                    do=[{"op": "exit_strategy", "args": ["failed", "GROUP_EMPTY"]}],
                ),
                BranchSpec(
                    branch_id="b_attack",
                    when={"op": "timer_elapsed", "args": ["attack"]},
                    do=[
                        {
                            "op": "group_action",
                            "kwargs": {
                                "slot": "main",
                                "type": {"op": "param", "args": ["unit_type"]},
                                "action": "attack_move_to",
                                # Visible hostiles first; with no vision on them (the normal
                                # case at game start) fall back to the enemy start location.
                                # Without the fallback the target atom has no data and the
                                # action produces no Intent at all.
                                "params": {
                                    "target": {
                                        "op": "coalesce",
                                        "args": [
                                            {"op": "enemy_center"},
                                            {"op": "region_center", "args": ["enemy_base"]},
                                        ],
                                    }
                                },
                            },
                        },
                        {"op": "start_timer", "args": ["attack", 5.0]},
                    ],
                ),
                BranchSpec(
                    branch_id="b_init",
                    when=None,
                    do=[{"op": "start_timer", "args": ["attack", 0.0]}],
                ),
            ],
        ),
    ],
    edges=[],
    on_exit="keep_idle",
    loop_limits=LoopLimits(max_step_transitions=100),
    tests=[],
)

BUILTIN_STRATEGIES: dict[str, StrategySpec] = {
    "sustain_push": SUSTAIN_PUSH,
    "bio_push": BIO_PUSH,
    "hold_ramp": HOLD_RAMP,
    "worker_move": WORKER_MOVE,
    "worker_rush": WORKER_RUSH,
}


def load_builtin_strategies() -> dict[str, StrategySpec]:
    """内置策略的副本。调用方不该直接改模块级字典。"""
    return dict(BUILTIN_STRATEGIES)

"""Small Terran infantry cycle, expressed in the existing Flow state machine."""

from typing import Any

from .schemas import BranchSpec, EdgeSpec, LoopLimits, ParamSpec, SlotSpec, StepSpec, StrategySpec

STRATEGY_ID = "sustain_push"
ARMY_TARGET = 24


def _op(name: str, *args: Any) -> dict[str, Any]:
    return {"op": name, "args": list(args)}


def _order(action: str, target: dict[str, Any], *, require_enemy: bool = False) -> dict[str, Any]:
    return {
        "op": "group_action",
        "kwargs": {
            "slot": "main",
            "type": "terran/marine",
            "action": action,
            "params": {}
            if action == "hold_position"
            else {"target": target, **({"require_enemy": True} if require_enemy else {})},
        },
    }


def _branch(name: str, when: dict[str, Any] | None, *actions: dict[str, Any]) -> BranchSpec:
    mixed = []
    for action in actions:
        mixed.append(action)
        if action.get("op") == "group_action":
            mixed.append({**action, "kwargs": {**action["kwargs"], "type": "terran/marauder"}})
    return BranchSpec(branch_id=name, when=when, do=mixed)


_count = _op("group_count", "main")
_home = _op("coalesce", _op("region_center", "ramp"), _op("region_center", "main_base"))
_enemy = _op("coalesce", _op("param", "_battle_target"), _op("region_center", "enemy_base"))
_assembled = _op("coalesce", _op("param", "_battle_rallied"), _op("arrived", "main", _home, 10))
_empty = _op("==", _count, 0)
_cancel = _branch("cancel", _op("user_cancel"), _op("exit_strategy", "done", "USER_CANCEL"))
_intercept = _branch(
    "intercept", _op("param", "_battle_intercept"), _order("attack_move_to", _op("param", "_battle_intercept"))
)
_lost = _op(
    "or",
    _op("param", "_battle_withdraw"),
    _op("<=", _count, 3),
    _op("and", _op("under_attack", "main"), _op("<", _op("group_hp_ratio", "main"), 0.5)),
)

SUSTAIN_PUSH = StrategySpec(
    id=STRATEGY_ID,
    race=["terran"],
    display_name_zh="持续步兵进攻",
    description_zh="保留采矿经济；依据已见战力推进或撤回，按战损扩大下一波并调整步兵组成。",
    usage_zh="开启自动运营：20 工人经济线，按积矿扩产；初始 8 人集结，重损后扩大波次，遇重甲地面兵混编掠夺者。",
    boundaries_zh="战力为武器与生命的近似评分；未模拟护甲、技能、升级、扩张和完整侦察。手动接管只交还该单位，其余继续；明确取消后不自动重启。",
    group_slots=[SlotSpec(name="main", display_name_zh="步兵作战组")],
    params={
        "min_marines": ParamSpec(type="int", default=8, live_editable=True),
        "adaptive": ParamSpec(type="bool", default=True),
    },
    initial_step="regroup",
    steps=[
        StepSpec(
            step_id="regroup",
            display_name_zh="保经济与补兵集结",
            branches=[
                _cancel,
                _intercept,
                _branch(
                    "ready",
                    _op(
                        "and",
                        _op(">=", _count, _op("param", "_battle_required")),
                        _op("param", "_battle_ready"),
                        _op(">=", _op("step_elapsed"), 8),
                        _assembled,
                    ),
                    _op("clear_event", "unit_lost"),
                    _op("exit_step", "done", "READY"),
                ),
                _branch("guard_home", _assembled, _order("hold_position", _home)),
                _branch("rally", None, _order("attack_move_to", _home)),
            ],
        ),
        StepSpec(
            step_id="attack",
            display_name_zh="编组进攻",
            branches=[
                _cancel,
                _branch("wiped", _empty, _op("exit_step", "done", "REBUILD")),
                _intercept,
                _branch("disadvantage", _lost, _order("move_to", _home), _op("exit_step", "done", "RETREAT")),
                # A bounded self-edge refreshes the executor's existing dedup scope. It also
                # reissues an order after an enemy at the old destination has been destroyed.
                _branch("refresh", _op(">=", _op("step_elapsed"), 5), _op("exit_step", "done", "REFRESH")),
                _branch(
                    "focus_contact",
                    _op("param", "_battle_focus_ref"),
                    _order("focus_fire", _op("param", "_battle_focus_ref"), require_enemy=True),
                ),
                _branch("push", None, _order("attack_move_to", _enemy)),
            ],
        ),
        StepSpec(
            step_id="retreat",
            display_name_zh="撤回再整备",
            branches=[
                _cancel,
                _branch("wiped", _empty, _op("exit_step", "done", "REBUILD")),
                _intercept,
                _branch(
                    "home",
                    _op(
                        "and",
                        _op("or", _assembled, _op("coalesce", _op("param", "_battle_reform"), False)),
                        _op(">=", _op("step_elapsed"), 3),
                    ),
                    _op("exit_step", "done", "HOME"),
                ),
                _branch("withdraw", None, _order("move_to", _home)),
            ],
        ),
    ],
    edges=[
        EdgeSpec(from_=a, to=b, kind="done", reason=r)
        for a, b, r in [
            ("regroup", "attack", "READY"),
            ("attack", "regroup", "REBUILD"),
            ("attack", "retreat", "RETREAT"),
            ("attack", "attack", "REFRESH"),
            ("retreat", "regroup", "REBUILD"),
            ("retreat", "regroup", "HOME"),
        ]
    ],
    on_exit="keep_idle",
    loop_limits=LoopLimits(max_step_transitions=1000),
)

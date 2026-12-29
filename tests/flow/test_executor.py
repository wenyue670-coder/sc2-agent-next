"""Flow step executor tests (spec-003)."""

from __future__ import annotations

from flow.atoms import EvaluationContext
from flow.compiler import compile_strategy
from flow.executor import FlowExecutor
from flow.module_library import load_builtin_strategies
from game import GameState, PlayerState, Point2, UnitInstance


def _state(marine_count: int, medivac_count: int) -> GameState:
    units = []
    for i in range(marine_count):
        units.append(
            UnitInstance(
                unit_ref=f"m{i}",
                type_ref="terran/marine",
                owner=0,
                pos=Point2(float(i), 0.0),
                hp=45,
                hp_max=45,
            )
        )
    for i in range(medivac_count):
        units.append(
            UnitInstance(
                unit_ref=f"v{i}",
                type_ref="terran/medivac",
                owner=0,
                pos=Point2(float(i), 5.0),
                hp=100,
                hp_max=100,
            )
        )
    return GameState(
        seq=1,
        game_time=10.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=0, vespene=0, supply_used=0, supply_cap=10)},
        units=tuple(units),
        buildings=(),
        map_layers={},
    )


def _context(
    state: GameState, marine_count: int, medivac_count: int, min_marines: int = 12, min_medivacs: int = 2
) -> EvaluationContext:
    refs = [f"m{i}" for i in range(marine_count)] + [f"v{i}" for i in range(medivac_count)]
    by_type = {
        "terran/marine": [f"m{i}" for i in range(marine_count)],
        "terran/medivac": [f"v{i}" for i in range(medivac_count)],
    }
    return EvaluationContext(
        game_state=state,
        groups={"main": refs},
        params={"min_marines": min_marines, "min_medivacs": min_medivacs, "target_region": "enemy_natural"},
        unit_refs_by_type=by_type,
        strategy_start_time=0.0,
        step_start_time=0.0,
    )


def test_formup_waits_when_not_formed() -> None:
    ir = compile_strategy(load_builtin_strategies()["bio_push"])
    state = _state(8, 1)
    result = FlowExecutor().evaluate(ir, "formup", _context(state, 8, 1))
    assert result.matched is False
    assert result.exit_event is None
    assert result.actions == []


def test_formup_exits_when_formed() -> None:
    ir = compile_strategy(load_builtin_strategies()["bio_push"])
    state = _state(12, 2)
    result = FlowExecutor().evaluate(ir, "formup", _context(state, 12, 2))
    assert result.exit_event is not None
    assert result.exit_event["type"] == "exit_step"
    assert result.exit_event["reason"] == "FORMED"


def test_formup_empty_group_exits_failed() -> None:
    ir = compile_strategy(load_builtin_strategies()["bio_push"])
    state = _state(0, 0)
    result = FlowExecutor().evaluate(ir, "formup", _context(state, 0, 0))
    assert result.exit_event is not None
    assert result.exit_event["type"] == "exit_strategy"
    assert result.exit_event["reason"] == "GROUP_EMPTY"


def test_advance_emits_move_action() -> None:
    ir = compile_strategy(load_builtin_strategies()["bio_push"])
    state = _state(12, 2)
    ctx = _context(state, 12, 2)
    ctx.enemy_unit_positions = []
    result = FlowExecutor().evaluate(ir, "advance", ctx)
    assert result.matched is True
    assert result.actions
    assert result.actions[0]["action"] == "move_to"

"""Atom data dependency contract tests (004 remediation, phase 3).

The contract makes "this atom needs that context field" a checked property instead of
tribal knowledge:

1. every atom in the catalog declares its dependencies (a new atom cannot slip in
   without them);
2. the declared table in docs/spec/003 and ATOM_DATA_DEPS agree;
3. every field marked "supplied" really is non-empty in a context built by the live
   pipeline - so deleting a wiring line in _build_context turns this file red;
4. no built-in strategy depends on a field the live path does not supply, which is how
   "branch written but can never fire" used to happen.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

from core.live_pipeline import LivePipeline, LivePipelineConfig
from flow.atoms import ATOM_DATA_DEPS, PREDICATE_OPS, EvaluationContext
from flow.compiler import predicate_ops_used
from flow.module_library import load_builtin_strategies
from game import Point2, RawGameState
from game.events import ApplyResult
from game.state import BuildingInstance, GridPos, Placement, PlayerState, UnitInstance
from runtime.executor import FlowRuntimeExecutor

SPEC = Path(__file__).resolve().parents[2] / "docs" / "spec" / "003-step-schema-and-atom-catalog.md"

# Fields the live path does not supply. Empty since ADR-0033 wired the event source: the
# entry exists so that a future unsupplied field must be declared here AND in spec-003 §4.5
# instead of silently answering false.
UNSUPPLIED_LIVE_FIELDS: frozenset[str] = frozenset()

MAIN_START = (30.0, 30.0)
ENEMY_START = (170.0, 170.0)


class FakePort:
    def __init__(self, geometry: dict[str, Any]) -> None:
        self.map_geometry = geometry
        self.submitted: list[Any] = []
        self.last_result: str | None = None
        # Driver event stream (ADR-0035): a zergling bit scv0, with attribution.
        self._driver_events = [
            {
                "kind": "unit_took_damage",
                "payload": {
                    "unit_ref": "scv0",
                    "owner": 0,
                    "type_ref": "terran/scv",
                    "amount": 5.0,
                    "attacker_type_ref": "zerg/zergling",
                },
            }
        ]

    def submit_intents(self, intents: Any) -> list[ApplyResult]:
        self.submitted.extend(intents)
        return [ApplyResult(intent_id=i.intent_id or "", ok=True) for i in intents]

    def consume_events(self) -> list[dict[str, Any]]:
        drained = list(self._driver_events)
        self._driver_events = []
        return drained


def _geometry() -> dict[str, Any]:
    """Real burnysc2 shape: start_locations = enemy starts only, own start separate."""
    return {
        "map_size": {"width": 200, "height": 200},
        "playable_area": {"tl": {"x": 8, "y": 8}, "br": {"x": 192, "y": 192}},
        "pathing": [[1] * 25 for _ in range(25)],
        "pathing_step": 8,
        "height": [[100.0] * 25 for _ in range(25)],
        "height_step": 8,
        "player_start_location": {"x": MAIN_START[0], "y": MAIN_START[1]},
        "start_locations": [{"x": ENEMY_START[0], "y": ENEMY_START[1]}],
        "mineral_fields": [{"x": 44.0, "y": 44.0}],
        "vespene_geysers": [{"x": 46.0, "y": 46.0}, {"x": 154.0, "y": 154.0}],
    }


def _raw(seq: int) -> RawGameState:
    """A frame that exercises every supplied dependency at once.

    That includes the event dependencies (ADR-0033): a hostile stands next to our workers
    (engaged) and our first worker loses hp every frame (took_damage), so the live context
    must really carry unit_events / events - a peaceful fixture would let an unplugged
    event source pass unnoticed.
    """
    units = tuple(
        UnitInstance(
            unit_ref=f"scv{i}",
            type_ref="terran/scv",
            owner=0,
            pos=Point2(MAIN_START[0] + i, MAIN_START[1]),
            hp=45 - (seq * 5 if i == 0 else 0),
            hp_max=45,
        )
        for i in range(4)
    ) + (
        UnitInstance(
            unit_ref="z1",
            type_ref="zerg/zergling",
            owner=1,
            pos=Point2(MAIN_START[0] + 3.0, MAIN_START[1]),
            hp=35,
            hp_max=35,
        ),
    )
    buildings = (
        BuildingInstance(
            building_ref="cc1",
            type_ref="terran/command_center",
            owner=0,
            placement=Placement.explicit(GridPos(28, 28), 5),
            hp=1500,
            hp_max=1500,
        ),
    )
    return RawGameState(
        seq=seq,
        game_time=float(seq),
        tick=seq,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=4, supply_cap=15)},
        units=units,
        buildings=buildings,
        map_layers={},
    )


def _live_context() -> EvaluationContext:
    """Capture the context the executor really builds during a live frame.

    Reconstructing a context by calling _build_context directly would let an unplugged
    argument in FlowRuntimeExecutor.step() pass unnoticed, so this spies on the real call
    instead.
    """
    pipeline = LivePipeline(
        config=LivePipelineConfig(
            race="terran",
            strategy_ref="worker_rush",
            group_type_ref="terran/scv",
            group_min=1,
            group_target=4,
            group_max=4,
        )
    )
    pipeline.port = cast(Any, FakePort(_geometry()))

    captured: list[EvaluationContext] = []
    original = FlowRuntimeExecutor._build_context

    def spy(self, state, game_state, tactical=None, unit_events=None, unit_damage_sources=None):  # type: ignore[no-untyped-def]
        ctx = original(self, state, game_state, tactical, unit_events, unit_damage_sources)
        captured.append(ctx)
        return ctx

    FlowRuntimeExecutor._build_context = spy  # type: ignore[method-assign,assignment]
    try:
        for seq in range(1, 4):
            pipeline.on_raw_state(_raw(seq))
    finally:
        FlowRuntimeExecutor._build_context = original  # type: ignore[method-assign]

    assert captured, "the executor never evaluated a strategy on the live frames"
    return captured[-1]


def _field_value(ctx: EvaluationContext, field: str) -> Any:
    if field.startswith("game_state."):
        return getattr(ctx.game_state, field.split(".", 1)[1])
    return getattr(ctx, field)


def _is_supplied(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        return len(value) > 0
    return True


def _spec_table() -> dict[str, frozenset[str]]:
    """Parse the authoritative dependency table out of spec-003 §4.5."""
    text = SPEC.read_text(encoding="utf-8")
    start = text.index("### 4.5 原子数据依赖表")
    section = text[start:]
    table: dict[str, frozenset[str]] = {}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 4 or cells[0] in {"原子", "---"} or set(cells[0]) == {"-"}:
            continue
        deps = frozenset(re.findall(r"`([^`]+)`", cells[1]))
        for op in (part.strip() for part in cells[0].split("/")):
            if op:
                table[op] = deps
    return table


def test_every_atom_declares_its_dependencies() -> None:
    assert set(ATOM_DATA_DEPS) == set(PREDICATE_OPS), (
        "atom catalog and dependency contract drifted: "
        f"missing={sorted(set(PREDICATE_OPS) - set(ATOM_DATA_DEPS))} "
        f"extra={sorted(set(ATOM_DATA_DEPS) - set(PREDICATE_OPS))}"
    )


def test_spec_table_matches_the_code_constant() -> None:
    table = _spec_table()
    assert set(table) == set(ATOM_DATA_DEPS), (
        f"spec-only={sorted(set(table) - set(ATOM_DATA_DEPS))} code-only={sorted(set(ATOM_DATA_DEPS) - set(table))}"
    )
    for op, deps in ATOM_DATA_DEPS.items():
        assert table[op] == deps, f"{op}: spec {sorted(table[op])} != code {sorted(deps)}"


def test_live_context_supplies_every_field_the_atoms_need() -> None:
    ctx = _live_context()
    required = {field for deps in ATOM_DATA_DEPS.values() for field in deps}
    missing = [
        field for field in sorted(required - UNSUPPLIED_LIVE_FIELDS) if not _is_supplied(_field_value(ctx, field))
    ]
    assert missing == [], f"live context does not supply {missing}; _build_context wiring is incomplete"


def test_documented_unsupplied_fields_stay_in_sync_with_the_spec() -> None:
    """Nothing is unsupplied any more; if that changes, both places must change."""
    assert not UNSUPPLIED_LIVE_FIELDS
    spec_text = SPEC.read_text(encoding="utf-8")
    assert "**未供给**" not in spec_text, "spec-003 §4.5 still marks a field as unsupplied"


def test_live_context_really_carries_game_events() -> None:
    """The event dependencies are not just present but populated (ADR-0033/0035)."""
    ctx = _live_context()
    assert ctx.unit_events, "no unit-level events reached the context"
    assert any("engaged" in names for names in ctx.unit_events.values())
    assert any("took_damage" in names for names in ctx.unit_events.values())
    # Strategy-lifetime accumulation.
    assert {"engaged", "took_damage"} <= ctx.events, sorted(ctx.events)
    # Attribution from the driver event stream.
    assert ctx.unit_damage_sources.get("scv0") == frozenset({"zerg/zergling"}), ctx.unit_damage_sources


def test_builtin_strategies_never_depend_on_unsupplied_fields() -> None:
    for name, strategy in load_builtin_strategies().items():
        for op in sorted(predicate_ops_used(strategy)):
            deps = ATOM_DATA_DEPS[op]
            blocked = deps & UNSUPPLIED_LIVE_FIELDS
            assert not blocked, (
                f"builtin strategy {name!r} uses {op!r}, which depends on unsupplied {sorted(blocked)}: "
                "the branch could never fire in a live game"
            )


def test_dependency_scan_covers_action_operands_not_only_conditions() -> None:
    """worker_rush's only spatial atoms live inside a group_action target."""
    ops = predicate_ops_used(load_builtin_strategies()["worker_rush"])
    assert {"coalesce", "enemy_center", "region_center"} <= ops

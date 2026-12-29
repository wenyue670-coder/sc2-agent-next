"""T22: disabled automation must not project the fixed macro production policy.

The projection still advances the observed world - income, structures under construction and
existing own production queues keep moving, because that happens inside ``simulate`` and is
independent of the policy modules.
"""

from __future__ import annotations

from core.live_pipeline import LivePipelineConfig
from core.projection import _spec, compute_projection
from mechanics import get_mechanics
from planner import simulate
from tests.support.repair_fixtures import CATALOG, building, state, unit


def test_disabled_macro_does_not_add_automatic_production_policies():
    assert _spec(LivePipelineConfig(macro_enabled=False)).modules == []


def test_enabled_macro_preserves_documented_subset():
    spec = _spec(LivePipelineConfig(macro_enabled=True, worker_target=20))
    assert spec.modules[0].params == {
        "keep_workers": 20,
        "keep_supply": 2,
        "keep_gas": 1,
    }


def _world_with_existing_orders():
    return state(
        minerals=200,
        gas=0,
        used=14,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("bar", "terran/barracks", queue=["terran/marine"]),
            building("depot", "terran/supply_depot", progress=0.2),
        ],
    )


def _run(enriched, *, macro_enabled, horizon=60.0):
    config = LivePipelineConfig(race="terran", macro_enabled=macro_enabled, projection_horizon=horizon)
    projection = simulate(enriched, _spec(config), get_mechanics(config.race), horizon, CATALOG)
    return config, projection, [event.kind for event in projection.events]


def test_disabled_macro_still_advances_income_construction_and_existing_queue():
    world = _world_with_existing_orders()
    initial_minerals = world.players[0].minerals
    config, projection, kinds = _run(world, macro_enabled=False)

    # No new automatic orders: only the observed world and its existing orders move.
    assert "train_started" not in kinds
    assert "build_started" not in kinds
    # The existing production queue and the in-progress structure still complete.
    assert "unit_trained" in kinds
    assert "building_completed" in kinds
    # Snapshot income keeps accruing instead of freezing the initial state.
    assert projection.states[-1].players[0].minerals > initial_minerals
    assert projection.horizon == config.projection_horizon


def test_disabled_projection_keeps_payload_keys_and_is_deterministic():
    world = _world_with_existing_orders()
    config = LivePipelineConfig(race="terran", macro_enabled=False, projection_horizon=30.0)
    payload = compute_projection(world, CATALOG, config)
    required_keys = {
        "minerals",
        "vespene",
        "supply_used",
        "supply_cap",
        "warnings",
        "model_limits",
        "planned_buildings",
    }
    # T23 adds assumptions as an intentional, compatible extension; every old key stays.
    assert set(payload) >= required_keys
    assert isinstance(payload["assumptions"], list)
    assert all(isinstance(item, str) for item in payload["assumptions"])
    assert payload["planned_buildings"] == []  # no automatic build policy starts anything
    assert len(payload["minerals"]) == len(payload["vespene"]) == len(payload["supply_used"])

    # Deterministic: same state + same empty spec -> same curve and events.
    once = simulate(world, _spec(config), get_mechanics("terran"), config.projection_horizon, CATALOG)
    twice = simulate(world, _spec(config), get_mechanics("terran"), config.projection_horizon, CATALOG)
    assert [s.game_time for s in once.states] == [s.game_time for s in twice.states]
    assert [(e.time, e.kind, tuple(sorted(e.payload))) for e in once.events] == [
        (e.time, e.kind, tuple(sorted(e.payload))) for e in twice.events
    ]


def test_enabled_macro_keeps_the_existing_subset_policies():
    world = state(
        minerals=500,
        gas=0,
        used=14,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[building("cc", "terran/command_center"), building("bar", "terran/barracks")],
    )
    _config, _projection, kinds = _run(world, macro_enabled=True, horizon=30.0)
    # keep_workers trains the SCV and keep_supply builds the depot: the documented subset.
    assert "train_started" in kinds
    assert "build_started" in kinds

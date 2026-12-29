from mechanics import get_mechanics
from planner import ProductionModule, ProductionSpec, simulate
from tests.support.repair_fixtures import CATALOG, building, state


def train_spec():
    return ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="p",
                module_ref="p",
                params={"train_while_affordable": "terran/marine", "limit": 1},
            )
        ]
    )


def test_enemy_producer_cannot_produce_our_marine():
    projection = simulate(
        state(buildings=[building("enemy", "terran/barracks", owner=1)]),
        train_spec(),
        get_mechanics("terran"),
        30,
        CATALOG,
    )
    assert not any(e.kind == "train_started" for e in projection.events)
    assert not any(u.owner == 0 for u in projection.states[-1].units)


def test_existing_enemy_queue_is_not_advanced_as_our_production():
    gs = state(buildings=[building("enemy", "terran/barracks", owner=1, queue=["terran/marine"])])
    projection = simulate(gs, None, get_mechanics("terran"), 30, CATALOG)
    assert not any(u.owner == 0 for u in projection.states[-1].units)
    assert not any(e.kind == "unit_trained" for e in projection.events)


def test_enemy_supply_completion_does_not_raise_our_cap():
    gs = state(
        cap=15,
        buildings=[building("enemy", "terran/supply_depot", owner=1, progress=0.99)],
    )
    projection = simulate(gs, None, get_mechanics("terran"), 5, CATALOG)
    assert projection.states[-1].players[0].supply_cap == 15


def test_own_producer_positive_control():
    projection = simulate(
        state(buildings=[building("own", "terran/barracks")]),
        train_spec(),
        get_mechanics("terran"),
        30,
        CATALOG,
    )
    assert any(u.owner == 0 and u.type_ref == "terran/marine" for u in projection.states[-1].units)

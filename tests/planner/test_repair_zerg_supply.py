from mechanics import get_mechanics
from planner import ProductionModule, ProductionSpec, simulate
from tests.support.repair_fixtures import CATALOG, building, state, unit


def scenario(used):
    units = [unit(f"d{i}", "zerg/drone") for i in range(13)]
    units += [unit("larva", "unknown/larva"), unit("overlord", "zerg/overlord")]
    return state(
        race="zerg",
        gas=0,
        used=used,
        cap=14,
        units=units,
        buildings=[building("h", "zerg/hatchery"), building("p", "zerg/spawning_pool")],
    )


def spec():
    return ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="z",
                module_ref="z",
                params={"train_while_affordable": "zerg/zergling", "limit": 2},
            )
        ]
    )


def test_one_pair_order_charges_one_supply():
    projection = simulate(scenario(13), spec(), get_mechanics("zerg"), 5, CATALOG)
    assert any(e.kind == "train_started" for e in projection.events)
    assert projection.states[-1].players[0].supply_used == 14
    assert all(s.players[0].supply_used <= 14 for s in projection.states)


def test_completion_still_yields_two_entities():
    projection = simulate(scenario(13), spec(), get_mechanics("zerg"), 40, CATALOG)
    assert len([u for u in projection.states[-1].units if u.type_ref == "zerg/zergling"]) == 2
    assert projection.states[-1].players[0].supply_used == 14


def test_full_or_already_over_cap_does_not_start_new_order():
    for used in (14, 16):
        projection = simulate(scenario(used), spec(), get_mechanics("zerg"), 5, CATALOG)
        assert not any(e.kind == "train_started" for e in projection.events)
        assert projection.states[-1].players[0].supply_used == used

from mechanics import TerranMechanics
from planner import ProductionModule, ProductionSpec, simulate
from tests.support.repair_fixtures import CATALOG, building, state, unit


def test_keep_workers_does_not_stack_orders_on_a_busy_town_hall():
    world = state(
        t=0,
        minerals=1000,
        used=12,
        cap=50,
        units=[unit(str(i), "terran/scv") for i in range(12)],
        buildings=[building("h", "terran/command_center")],
    )
    spec = ProductionSpec(
        modules=[ProductionModule(instance_id="workers", module_ref="live", params={"keep_workers": 20})]
    )
    projection = simulate(world, spec, TerranMechanics(), 10, CATALOG)
    starts = [e for e in projection.events if e.kind == "train_started" and e.payload.get("type_ref") == "terran/scv"]
    assert len(starts) == 1
    assert all(len(b.production.get("queue", ())) <= 1 for s in projection.states for b in s.buildings)

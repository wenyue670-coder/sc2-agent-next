from collections import Counter

from runtime.macro import MacroConfig, plan_macro
from tests.support.repair_fixtures import CATALOG, building, state, unit


def test_total_batch_cost_fits_budget_and_critical_supply_has_priority():
    gs = state(
        minerals=100,
        gas=0,
        used=13,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("b", "terran/barracks"),
            building("d", "terran/supply_depot"),
        ],
    )
    intents = plan_macro(gs, CATALOG, MacroConfig(enabled=True, race="terran"))

    def cost(key):
        return sum(int(CATALOG.resolve(i.type_ref).costs.get(key, 0)) for i in intents if i.type_ref)

    assert cost("minerals") <= 100
    assert cost("vespene") <= 0
    assert any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in intents)


def test_same_worker_is_not_assigned_multiple_builds_in_one_batch():
    gs = state(
        minerals=2000,
        gas=2000,
        used=13,
        cap=15,
        units=[unit(f"w{i}", "terran/scv") for i in range(12)],
        buildings=[
            building("cc", "terran/command_center"),
            building("b", "terran/barracks"),
            building("d", "terran/supply_depot"),
        ],
    )
    intents = plan_macro(gs, CATALOG, MacroConfig(enabled=True, race="terran"))
    counts = Counter(ref for i in intents for ref in i.unit_refs)
    assert all(n <= 1 for n in counts.values()), counts

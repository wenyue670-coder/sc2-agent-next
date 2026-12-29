import pytest

from runtime.orders import plan_training
from tests.support.repair_fixtures import CATALOG, building, state


@pytest.mark.parametrize(
    "sid,producer,minerals,gas,used,cap",
    [
        ("terran/marine", "terran/barracks", 50, 1000, 0, 10),
        ("terran/marine", "terran/barracks", 1000, 1000, 9, 10),
        ("terran/medivac", "terran/starport", 1000, 100, 0, 10),
    ],
)
def test_one_batch_only_selects_affordable_orders(sid, producer, minerals, gas, used, cap):
    gs = state(
        minerals=minerals,
        gas=gas,
        used=used,
        cap=cap,
        buildings=[building(f"p{i}", producer) for i in range(3)],
    )
    plan = plan_training(CATALOG, gs, sid, count=3)
    assert plan.kind == "train"
    assert plan.count == 3
    assert len(plan.producer_refs) == 1


def test_count_and_remainder_survive_the_budget_truncation():
    gs = state(
        minerals=50,
        gas=1000,
        used=0,
        cap=10,
        buildings=[building(f"p{i}", "terran/barracks") for i in range(3)],
    )
    plan = plan_training(CATALOG, gs, "terran/marine", count=3)
    assert plan.count == 3
    assert len(plan.producer_refs) == 1
    assert "另外2个已排队" in plan.message


def test_gas_budget_keeps_the_rest_of_the_batch_queued():
    gs = state(
        minerals=1000,
        gas=250,
        used=0,
        cap=10,
        buildings=[building(f"p{i}", "terran/starport") for i in range(3)],
    )
    plan = plan_training(CATALOG, gs, "terran/medivac", count=3)
    assert plan.count == 3
    assert len(plan.producer_refs) == 2
    assert "另外1个已排队" in plan.message


def test_supply_budget_limits_an_otherwise_affordable_batch():
    gs = state(
        minerals=1000,
        gas=1000,
        used=9,
        cap=10,
        buildings=[building(f"p{i}", "terran/barracks") for i in range(3)],
    )
    plan = plan_training(CATALOG, gs, "terran/marine", count=3)
    assert plan.count == 3
    assert len(plan.producer_refs) == 1


def test_zero_cost_dimension_is_not_divided():
    # Marine costs no gas: only the mineral dimension constrains this batch.
    gs = state(
        minerals=50,
        gas=0,
        used=0,
        cap=10,
        buildings=[building(f"p{i}", "terran/barracks") for i in range(3)],
    )
    plan = plan_training(CATALOG, gs, "terran/marine", count=3)
    assert plan.count == 3
    assert len(plan.producer_refs) == 1


def test_zergling_pair_supply_is_charged_per_order():
    # A zergling order is a pair but the catalog charges 1 supply per ORDER, not 2.
    gs = state(
        race="zerg",
        minerals=1000,
        gas=0,
        used=9,
        cap=10,
        buildings=[building(f"h{i}", "zerg/hatchery") for i in range(3)] + [building("s", "zerg/spawning_pool")],
    )
    plan = plan_training(CATALOG, gs, "zerg/zergling", count=3)
    assert plan.kind == "train"
    assert plan.count == 3
    assert len(plan.producer_refs) == 1

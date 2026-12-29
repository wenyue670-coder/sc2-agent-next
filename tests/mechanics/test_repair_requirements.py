import pytest

from game import GridPos, Placement
from mechanics import get_mechanics
from tests.support.repair_fixtures import CATALOG, building, state


@pytest.mark.parametrize("owner,progress,expected", [(0, 0.0, False), (1, 1.0, False), (0, 1.0, True)])
def test_tech_requires_own_ready_entity(owner, progress, expected):
    gateway = building("gate", "protoss/gateway")
    core = building("core", "protoss/cybernetics_core", owner=owner, progress=progress)
    ok, _ = get_mechanics("protoss").can_train(
        state(race="protoss", buildings=[gateway, core]),
        CATALOG,
        "protoss/stalker",
        gateway,
    )
    assert ok is expected


def test_completed_upgrade_satisfies_requirement():
    gs = state(
        race="protoss",
        buildings=[building("g", "protoss/gateway")],
        upgrades=["protoss/warp_gate_research"],
    )
    ok, errors = get_mechanics("protoss").can_build(
        gs, CATALOG, "protoss/warp_gate", Placement.explicit(GridPos(30, 30), 3)
    )
    assert ok, errors


def test_missing_upgrade_requirement_still_fails():
    gs = state(race="protoss", buildings=[building("g", "protoss/gateway")])
    ok, errors = get_mechanics("protoss").can_build(
        gs, CATALOG, "protoss/warp_gate", Placement.explicit(GridPos(30, 30), 3)
    )
    assert ok is False
    assert "missing requirement protoss/warp_gate_research" in errors


@pytest.mark.parametrize("owner,progress", [(1, 1.0), (0, 0.0)])
def test_explicit_producer_must_be_ours_and_ready(owner, progress):
    gateway = building("gate", "protoss/gateway", owner=owner, progress=progress)
    gs = state(
        race="protoss",
        buildings=[gateway, building("core", "protoss/cybernetics_core")],
    )
    ok, _ = get_mechanics("protoss").can_train(gs, CATALOG, "protoss/stalker", gateway)
    assert ok is False


def test_no_explicit_producer_keeps_previous_contract():
    gs = state(
        race="protoss",
        buildings=[building("gate", "protoss/gateway"), building("core", "protoss/cybernetics_core")],
    )
    ok, errors = get_mechanics("protoss").can_train(gs, CATALOG, "protoss/stalker", None)
    assert ok, errors

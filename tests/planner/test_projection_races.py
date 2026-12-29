"""Projection with race mechanics attached: zerg larva and the protoss warp-gate gap (ADR-0036)."""

from __future__ import annotations

from game import BuildingInstance, GameCatalog, GameState, GridPos, Placement, PlayerState, Point2, UnitInstance
from mechanics import get_mechanics
from mechanics.protoss import WARP_GATE_GAP, WARP_GATE_RESEARCH
from mechanics.zerg import LARVA_SPAWN_SECONDS
from planner import ProductionModule, ProductionSpec, simulate

CATALOG = GameCatalog.load_all()


def _building(ref: str, type_ref: str, x: int, size: int) -> BuildingInstance:
    return BuildingInstance(
        building_ref=ref,
        type_ref=type_ref,
        owner=0,
        placement=Placement.explicit(GridPos(x, 30), size),
        hp=1500.0,
        hp_max=1500.0,
    )


def _zerg_state(drones: int = 12, minerals: int = 1000, supply_cap: int = 40) -> GameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"drone-{i}",
            type_ref="zerg/drone",
            owner=0,
            pos=Point2(30.0, 30.0),
            hp=40.0,
            hp_max=40.0,
        )
        for i in range(drones)
    )
    return GameState(
        seq=0,
        game_time=0.0,
        tick=0,
        players={
            0: PlayerState(
                player_id=0, race="zerg", minerals=minerals, vespene=0, supply_used=drones, supply_cap=supply_cap
            )
        },
        units=units,
        buildings=(
            _building("hatch", "zerg/hatchery", 30, 5),
            _building("pool", "zerg/spawning_pool", 40, 3),
        ),
        map_layers={},
    )


def _protoss_state(upgrades: tuple[str, ...]) -> GameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"probe-{i}",
            type_ref="protoss/probe",
            owner=0,
            pos=Point2(30.0, 30.0),
            hp=40.0,
            hp_max=40.0,
        )
        for i in range(12)
    )
    return GameState(
        seq=0,
        game_time=0.0,
        tick=0,
        players={0: PlayerState(player_id=0, race="protoss", minerals=1000, vespene=0, supply_used=12, supply_cap=40)},
        units=units,
        buildings=(_building("nexus", "protoss/nexus", 30, 5), _building("gate", "protoss/gateway", 40, 3)),
        map_layers={},
        upgrades=upgrades,
    )


def test_zerg_cannot_train_before_a_larva_exists() -> None:
    mech = get_mechanics("zerg")
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m", module_ref="t", params={"train_while_affordable": "zerg/zergling", "limit": 4}
            )
        ]
    )
    projection = simulate(_zerg_state(), spec, mech, 60, CATALOG)
    started = [e.time for e in projection.events if e.kind == "train_started"]
    assert started, "with larva accumulating, zerglings must eventually start"
    assert min(started) >= LARVA_SPAWN_SECONDS, f"first order at {min(started)} predates the first larva"


def test_one_zergling_order_yields_two_zerglings() -> None:
    mech = get_mechanics("zerg")
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m", module_ref="t", params={"train_while_affordable": "zerg/zergling", "limit": 2}
            )
        ]
    )
    projection = simulate(_zerg_state(), spec, mech, 90, CATALOG)
    trained = [e for e in projection.events if e.kind == "unit_trained"]
    assert trained, "a zergling order should complete inside the horizon"
    assert trained[0].payload.get("count") == 2
    final = projection.states[-1]
    zerglings = [u for u in final.units if u.type_ref == "zerg/zergling"]
    assert len(zerglings) >= 2


def test_a_zerg_building_costs_a_drone() -> None:
    mech = get_mechanics("zerg")
    placement = Placement.explicit(GridPos(60, 30), 3)
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m",
                module_ref="t",
                params={"build_when": "zerg/extractor", "placement": placement},
            )
        ]
    )
    before = _zerg_state(drones=12)
    projection = simulate(before, spec, mech, 10, CATALOG)
    assert [e for e in projection.events if e.kind == "build_started"], "the extractor should start"
    drones_before = sum(1 for u in before.units if u.type_ref == "zerg/drone")
    drones_after = sum(1 for u in projection.states[-1].units if u.type_ref == "zerg/drone")
    assert drones_after == drones_before - 1


def test_terran_building_does_not_cost_a_worker() -> None:
    """The drone rule must not leak into other races."""
    mech = get_mechanics("terran")
    state = GameState(
        seq=0,
        game_time=0.0,
        tick=0,
        players={0: PlayerState(player_id=0, race="terran", minerals=1000, vespene=0, supply_used=12, supply_cap=40)},
        units=tuple(
            UnitInstance(
                unit_ref=f"scv-{i}", type_ref="terran/scv", owner=0, pos=Point2(30.0, 30.0), hp=45.0, hp_max=45.0
            )
            for i in range(12)
        ),
        buildings=(_building("cc", "terran/command_center", 30, 5),),
        map_layers={},
    )
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m",
                module_ref="t",
                params={"build_when": "terran/supply_depot", "placement": Placement.explicit(GridPos(60, 30), 2)},
            )
        ]
    )
    projection = simulate(state, spec, mech, 10, CATALOG)
    scvs = sum(1 for u in projection.states[-1].units if u.type_ref == "terran/scv")
    assert scvs == 12


def test_protoss_projection_no_longer_admits_a_warp_gate_gap() -> None:
    """All six gateway warp cooldowns are measured, so the projection has nothing to warn about.

    This assertion used to be the opposite way round. The warning did not get suppressed -
    the data behind it arrived, which is the only honest way for one to disappear.
    """
    mech = get_mechanics("protoss")
    for upgrades in ((), (WARP_GATE_RESEARCH,)):
        projection = simulate(_protoss_state(upgrades=upgrades), None, mech, 20, CATALOG)
        assert not [e for e in projection.events if e.kind == "model_gap"]
        assert not [w for w in projection.warnings(horizon=20) if "model gap" in w]


def test_the_projection_reports_the_gap_again_if_a_cooldown_goes_missing(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """End-to-end proof that the warning path still works, not just that it is quiet."""
    from mechanics import protoss

    trimmed = {k: v for k, v in protoss.WARP_IN_SECONDS.items() if k != "protoss/zealot"}
    monkeypatch.setattr(protoss, "WARP_IN_SECONDS", trimmed)
    mech = get_mechanics("protoss")
    researched = simulate(_protoss_state(upgrades=(WARP_GATE_RESEARCH,)), None, mech, 20, CATALOG)
    gaps = [e for e in researched.events if e.kind == "model_gap"]
    assert len(gaps) == 1, "the gap is reported once, not once per second"
    assert gaps[0].payload.get("gap") == WARP_GATE_GAP
    assert any(WARP_GATE_GAP in w for w in researched.warnings(horizon=20))


def test_build_started_reports_where_it_will_build() -> None:
    """The cockpit draws planned buildings from this payload.

    Saying a barracks is coming without saying where is the half of the answer a player
    cannot act on, and it is what kept the future-building overlay unbuildable.
    """
    mech = get_mechanics("zerg")
    placement = Placement.explicit(GridPos(60, 30), 3)
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m",
                module_ref="t",
                params={"build_when": "zerg/extractor", "placement": placement},
            )
        ]
    )
    projection = simulate(_zerg_state(drones=12), spec, mech, 10, CATALOG)
    started = [e for e in projection.events if e.kind == "build_started"]
    assert started
    site = started[0].payload.get("placement")
    assert site == {"x": 60, "y": 30, "size": 3}, site

"""Projection economy/production model (ADR-0036).

These lock the four defects 005 measured: no income at all, unit training ignoring build_time,
supply walking past the cap, and mechanics being a dead parameter.  The last one is the reason
for `test_projection_really_asks_mechanics`: if the projection ever goes back to inlining its
own rules, a mechanics that refuses everything would stop being able to stop it.
"""

from __future__ import annotations

from game import (
    BuildingInstance,
    CatalogEntry,
    GameCatalog,
    GameState,
    GridPos,
    Placement,
    PlayerState,
    Point2,
    UnitInstance,
)
from mechanics import get_mechanics
from mechanics.base import RaceMechanics
from planner import ProductionModule, ProductionSpec, simulate

CATALOG = GameCatalog.load_all()


def _workers(count: int) -> tuple[UnitInstance, ...]:
    return tuple(
        UnitInstance(
            unit_ref=f"scv-{i}",
            type_ref="terran/scv",
            owner=0,
            pos=Point2(40.0, 30.0),
            hp=45.0,
            hp_max=45.0,
        )
        for i in range(count)
    )


def _building(ref: str, type_ref: str, x: int = 40, size: int = 5, progress: float = 1.0) -> BuildingInstance:
    return BuildingInstance(
        building_ref=ref,
        type_ref=type_ref,
        owner=0,
        placement=Placement.explicit(GridPos(x, 30), size),
        hp=1000.0,
        hp_max=1000.0,
        progress=progress,
    )


def _state(
    *,
    workers: int = 12,
    minerals: int = 500,
    vespene: int = 0,
    supply_used: int | None = None,
    supply_cap: int = 30,
    buildings: tuple[BuildingInstance, ...] | None = None,
    race: str = "terran",
) -> GameState:
    if buildings is None:
        buildings = (_building("cc", "terran/command_center"), _building("bar", "terran/barracks", x=50, size=3))
    return GameState(
        seq=0,
        game_time=0.0,
        tick=0,
        players={
            0: PlayerState(
                player_id=0,
                race=race,
                minerals=minerals,
                vespene=vespene,
                supply_used=workers if supply_used is None else supply_used,
                supply_cap=supply_cap,
            )
        },
        units=_workers(workers),
        buildings=buildings,
        map_layers={},
    )


def test_workers_actually_earn_minerals() -> None:
    mech = get_mechanics("terran")
    projection = simulate(_state(workers=12), None, mech, 30, CATALOG)
    curve = projection.curve("minerals")
    assert curve[0][1] == 500
    assert curve[-1][1] > curve[0][1], "12 workers must earn something over 30 seconds"
    assert [v for _, v in curve] == sorted(v for _, v in curve), "idle economy must be monotonic"


def test_no_workers_means_no_income() -> None:
    mech = get_mechanics("terran")
    projection = simulate(_state(workers=0), None, mech, 30, CATALOG)
    values = [v for _, v in projection.curve("minerals")]
    assert set(values) == {500}


def test_minerals_need_somewhere_to_return_to() -> None:
    """No town hall, no mineral income: the approximation is documented in ADR-0036."""
    mech = get_mechanics("terran")
    only_barracks = (_building("bar", "terran/barracks", x=50, size=3),)
    projection = simulate(_state(workers=12, buildings=only_barracks), None, mech, 20, CATALOG)
    assert {v for _, v in projection.curve("minerals")} == {500}


def test_gas_income_requires_a_gas_building() -> None:
    mech = get_mechanics("terran")
    dry = simulate(_state(workers=12), None, mech, 60, CATALOG)
    assert {v for _, v in dry.curve("vespene")} == {0}
    wet_buildings = (
        _building("cc", "terran/command_center"),
        _building("ref", "terran/refinery", x=45, size=3),
    )
    wet = simulate(_state(workers=12, buildings=wet_buildings), None, mech, 60, CATALOG)
    assert wet.curve("vespene")[-1][1] > 0


def test_training_takes_the_catalog_build_time() -> None:
    mech = get_mechanics("terran")
    marine = CATALOG.resolve("terran/marine")
    assert marine.build_time == 18, "fixture assumption: this test is about honouring the value"
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m", module_ref="t", params={"train_while_affordable": "terran/marine", "limit": 3}
            )
        ]
    )
    projection = simulate(_state(workers=12, minerals=1000, supply_cap=60), spec, mech, 90, CATALOG)
    trained = [e.time for e in projection.events if e.kind == "unit_trained"]
    started = [e.time for e in projection.events if e.kind == "train_started"]
    assert len(trained) == 3, f"expected three marines, got {trained}"
    # Each marine takes build_time, and one barracks trains one at a time.
    for start, done in zip(started, trained, strict=True):
        assert abs((done - start) - marine.build_time) <= 1.0
    assert trained[1] - trained[0] >= marine.build_time - 1.0


def test_supply_cap_is_never_exceeded_and_blocks_training() -> None:
    mech = get_mechanics("terran")
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m", module_ref="t", params={"train_while_affordable": "terran/marine", "limit": 20}
            )
        ]
    )
    projection = simulate(_state(workers=12, minerals=2000, supply_used=12, supply_cap=15), spec, mech, 120, CATALOG)
    used = [v for _, v in projection.curve("supply_used")]
    caps = [v for _, v in projection.curve("supply_cap")]
    assert all(u <= c for u, c in zip(used, caps, strict=True)), f"supply overflowed: max {max(used)} vs cap {caps[0]}"
    assert max(used) == 15
    # Three marines fit into 15 supply on top of 12 workers, and then production must stop.
    assert len([e for e in projection.events if e.kind == "train_started"]) == 3


def test_a_finished_supply_depot_unblocks_training() -> None:
    mech = get_mechanics("terran")
    depot = CATALOG.resolve("terran/supply_depot")
    assert depot.supply_provided > 0
    buildings = (
        _building("cc", "terran/command_center"),
        _building("bar", "terran/barracks", x=50, size=3),
        _building("depot", "terran/supply_depot", x=60, size=2, progress=0.9),
    )
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m", module_ref="t", params={"train_while_affordable": "terran/marine", "limit": 20}
            )
        ]
    )
    projection = simulate(
        _state(workers=12, minerals=2000, supply_used=15, supply_cap=15, buildings=buildings), spec, mech, 60, CATALOG
    )
    completed = [e.time for e in projection.events if e.kind == "building_completed"]
    assert completed, "the depot should finish inside the horizon"
    started = [e.time for e in projection.events if e.kind == "train_started"]
    assert started, "training must resume once supply exists"
    assert min(started) >= completed[0], "training may only start after supply became available"


def test_trained_units_appear_at_the_town_hall() -> None:
    """Locks the role-name fix: the catalog says town_hall, the old lookup asked for base."""
    mech = get_mechanics("terran")
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m", module_ref="t", params={"train_while_affordable": "terran/marine", "limit": 1}
            )
        ]
    )
    projection = simulate(_state(workers=12, minerals=1000, supply_cap=60), spec, mech, 40, CATALOG)
    marines = [u for u in projection.states[-1].units if u.type_ref == "terran/marine"]
    assert marines, "a marine should exist by the end of the horizon"
    assert marines[0].pos != Point2(0.0, 0.0)


def test_live_queue_ability_names_are_resolved_not_dropped() -> None:
    """A live snapshot carries SC2 ability names; the catalog knows them as production_ability."""
    mech = get_mechanics("terran")
    marine = CATALOG.resolve("terran/marine")
    assert marine.production_ability, "fixture assumption: the catalog records the ability"
    barracks = BuildingInstance(
        building_ref="bar",
        type_ref="terran/barracks",
        owner=0,
        placement=Placement.explicit(GridPos(50, 30), 3),
        hp=1000.0,
        hp_max=1000.0,
        production={"queue": (marine.production_ability,)},
    )
    projection = simulate(
        _state(workers=12, buildings=(_building("cc", "terran/command_center"), barracks)), None, mech, 40, CATALOG
    )
    trained = [e.payload.get("type_ref") for e in projection.events if e.kind == "unit_trained"]
    assert trained == ["terran/marine"]
    assert not [e for e in projection.events if e.kind == "queue_entry_unknown"]


def test_unknown_queue_entries_are_reported_not_silently_stuck() -> None:
    mech = get_mechanics("terran")
    barracks = BuildingInstance(
        building_ref="bar",
        type_ref="terran/barracks",
        owner=0,
        placement=Placement.explicit(GridPos(50, 30), 3),
        hp=1000.0,
        hp_max=1000.0,
        production={"queue": ("NOT_A_REAL_THING",)},
    )
    projection = simulate(
        _state(workers=12, buildings=(_building("cc", "terran/command_center"), barracks)), None, mech, 10, CATALOG
    )
    unknown = [e.payload.get("entry") for e in projection.events if e.kind == "queue_entry_unknown"]
    assert unknown == ["NOT_A_REAL_THING"]


class _RefusingMechanics(RaceMechanics):
    """Says no to everything and earns nothing.

    If the projection stops routing its decisions through mechanics, this stops being able to
    stop it - which is exactly the regression ADR-0036 is guarding against.
    """

    race = "terran"

    def supply_provided(self, type_: CatalogEntry) -> int:
        return 0

    def can_build(self, state, catalog, type_id, placement=None):  # type: ignore[no-untyped-def]
        return False, ["refused by test"]

    def can_train(self, state, catalog, type_id, producer=None):  # type: ignore[no-untyped-def]
        return False, ["refused by test"]

    def build_time(self, type_: CatalogEntry) -> float:
        return 1.0

    def harvest_rates(self) -> tuple[float, float]:
        return 0.0, 0.0


def test_projection_really_asks_mechanics() -> None:
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="m",
                module_ref="t",
                params={"train_while_affordable": "terran/marine", "limit": 5, "keep_workers": 20},
            )
        ]
    )
    projection = simulate(_state(workers=12, minerals=5000, supply_cap=200), spec, _RefusingMechanics(), 30, CATALOG)
    assert not [e for e in projection.events if e.kind == "train_started"], "can_train must be able to veto"
    assert {v for _, v in projection.curve("minerals")} == {5000}, "harvest_rates must drive income"

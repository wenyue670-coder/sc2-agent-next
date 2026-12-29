"""Minimal macro planner tests."""

from __future__ import annotations

from game import BuildingInstance, GameState, GridPos, Placement, PlayerState, Point2, UnitInstance
from game.catalog import GameCatalog
from runtime.macro import MacroConfig, plan_macro

CATALOG = GameCatalog.load_all()


def _unit(ref: str, type_ref: str) -> UnitInstance:
    return UnitInstance(
        unit_ref=ref,
        type_ref=type_ref,
        owner=0,
        pos=Point2(0.0, 0.0),
        hp=45,
        hp_max=45,
    )


def _building(ref: str, type_ref: str) -> BuildingInstance:
    return BuildingInstance(
        building_ref=ref,
        type_ref=type_ref,
        owner=0,
        placement=Placement.explicit(GridPos(0, 0), 5),
        hp=500,
        hp_max=500,
        progress=1.0,
    )


def _state(
    units: tuple[UnitInstance, ...],
    buildings: tuple[BuildingInstance, ...],
    minerals: int,
    supply_used: int,
    supply_cap: int,
    vespene: int = 0,
    game_time: float = 0.0,
) -> GameState:
    return GameState(
        seq=1,
        game_time=game_time,
        tick=1,
        players={
            0: PlayerState(
                player_id=0,
                race="terran",
                minerals=minerals,
                vespene=vespene,
                supply_used=supply_used,
                supply_cap=supply_cap,
            )
        },
        units=units,
        buildings=buildings,
        map_layers={},
    )


def test_plan_trains_workers_when_below_target() -> None:
    state = _state(
        (_unit("w1", "terran/scv"),),
        (_building("cc", "terran/command_center"),),
        minerals=500,
        supply_used=1,
        supply_cap=10,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=2, army_target=0))
    assert any(i.kind == "train" and i.type_ref == "terran/scv" for i in intents)


def test_plan_trains_marines_when_below_target() -> None:
    state = _state(
        (),
        (_building("bar", "terran/barracks"),),
        minerals=500,
        supply_used=0,
        supply_cap=10,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=0, army_target=2))
    assert any(i.kind == "train" and i.type_ref == "terran/marine" for i in intents)


def test_plan_builds_supply_depot_when_low_supply() -> None:
    state = _state(
        (_unit("w1", "terran/scv"),),
        (_building("cc", "terran/command_center"),),
        minerals=200,
        supply_used=9,
        supply_cap=10,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=0, army_target=0, supply_buffer=2))
    assert any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in intents)


def test_plan_protoss_trains_probe_and_zealot() -> None:
    state = _state(
        (_unit("p1", "protoss/probe"),),
        (_building("nexus", "protoss/nexus"), _building("gw", "protoss/gateway")),
        minerals=500,
        supply_used=1,
        supply_cap=10,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(race="protoss", worker_target=2, army_target=2))
    assert any(i.kind == "train" and i.type_ref == "protoss/probe" for i in intents)
    assert any(i.kind == "train" and i.type_ref == "protoss/zealot" for i in intents)


def test_plan_skips_train_when_building_busy() -> None:
    busy = _building("cc", "terran/command_center")
    object.__setattr__(busy, "production", {"queue": ["TRAIN_SCV"]})
    state = _state(
        (_unit("w1", "terran/scv"),),
        (busy,),
        minerals=500,
        supply_used=1,
        supply_cap=10,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=2, army_target=0))
    assert not any(i.kind == "train" and i.type_ref == "terran/scv" for i in intents)


def test_plan_builds_production_building_when_missing() -> None:
    state = _state(
        tuple(_unit(f"w{i}", "terran/scv") for i in range(12)),
        (_building("cc", "terran/command_center"), _building("dep", "terran/supply_depot")),
        minerals=500,
        supply_used=12,
        supply_cap=20,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=12, army_target=0, min_workers_for_production=12))
    assert any(i.kind == "build" and i.type_ref == "terran/barracks" for i in intents)


def test_plan_trains_support_army() -> None:
    state = _state(
        (),
        (_building("sp", "terran/starport"),),
        minerals=500,
        vespene=100,
        supply_used=0,
        supply_cap=10,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=0, army_target=0, support_army_target=1))
    assert any(i.kind == "train" and i.type_ref == "terran/medivac" for i in intents)


def test_plan_expands_when_workers_enough() -> None:
    state = _state(
        tuple(_unit(f"w{i}", "terran/scv") for i in range(20)),
        (_building("cc", "terran/command_center"),),
        minerals=500,
        supply_used=20,
        supply_cap=30,
    )
    intents = plan_macro(
        state,
        CATALOG,
        MacroConfig(
            worker_target=20,
            army_target=0,
            expansion_target=2,
            expansion_min_workers=18,
            production_building_target=0,
        ),
    )
    assert any(i.kind == "build" and i.type_ref == "terran/command_center" for i in intents)


def test_plan_respects_expand_start_time() -> None:
    state = _state(
        tuple(_unit(f"w{i}", "terran/scv") for i in range(20)),
        (_building("cc", "terran/command_center"),),
        minerals=500,
        supply_used=20,
        supply_cap=30,
        game_time=10.0,
    )
    intents = plan_macro(
        state,
        CATALOG,
        MacroConfig(
            worker_target=20, army_target=0, expansion_target=2, expansion_min_workers=18, expand_start_time=60.0
        ),
    )
    assert not any(i.kind == "build" and i.type_ref == "terran/command_center" for i in intents)


def test_plan_builds_tech_after_production_building() -> None:
    state = _state(
        tuple(_unit(f"w{i}", "terran/scv") for i in range(12)),
        (_building("cc", "terran/command_center"), _building("bar", "terran/barracks")),
        minerals=500,
        vespene=100,
        supply_used=12,
        supply_cap=20,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=12, army_target=0, min_workers_for_production=12))
    assert any(i.kind == "build" and i.type_ref == "terran/factory" for i in intents)


def test_plan_zerg_morphs_to_lair_requires_gas() -> None:
    state = _state(
        (_unit("d1", "zerg/drone"),),
        (_building("hatch", "zerg/hatchery"), _building("pool", "zerg/spawning_pool")),
        minerals=500,
        supply_used=1,
        supply_cap=10,
        vespene=200,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(race="zerg", worker_target=0, army_target=0))
    assert any(i.kind == "morph" and i.type_ref == "zerg/lair" for i in intents)


def test_plan_researches_stimpack() -> None:
    state = _state(
        (),
        (_building("bar", "terran/barracks"),),
        minerals=500,
        vespene=200,
        supply_used=0,
        supply_cap=10,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=0, army_target=0))
    assert any(i.kind == "research" and i.type_ref == "terran/stimpack" for i in intents)


def test_plan_zerg_trains_overlord_when_low_supply() -> None:
    state = _state(
        (_unit("d1", "zerg/drone"),),
        (_building("hatch", "zerg/hatchery"),),
        minerals=200,
        supply_used=9,
        supply_cap=10,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(race="zerg", worker_target=0, army_target=0, supply_buffer=2))
    assert any(i.kind == "train" and i.type_ref == "zerg/overlord" for i in intents)


def _mining(ref: str, type_ref: str = "terran/scv") -> UnitInstance:
    """A worker that is actually mining, i.e. what every worker looks like in a real match."""
    return UnitInstance(
        unit_ref=ref,
        type_ref=type_ref,
        owner=0,
        pos=Point2(0.0, 0.0),
        hp=45,
        hp_max=45,
        orders=({"ability": "HARVEST_GATHER", "target": "m1"},),
    )


def test_supply_is_built_even_when_every_worker_is_mining() -> None:
    """The bug this exists for: in a real match no worker is ever idle.

    plan_macro gated the depot on an IDLE worker, so with auto-macro enabled the game
    hard-stalled at its starting supply while minerals piled up - observed live at 13/13
    supply with 1750 unspent minerals. Every fixture here used an order-less worker, which
    is why the suite stayed green.
    """
    state = _state(
        tuple(_mining(f"w{i}") for i in range(12)),
        (_building("cc", "terran/command_center"),),
        minerals=1750,
        supply_used=13,
        supply_cap=13,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(worker_target=0, army_target=0, supply_buffer=2))
    assert any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in intents), (
        "a supply-blocked base with money must order a depot, idle worker or not"
    )


def test_protoss_pylon_is_built_when_every_worker_is_mining() -> None:
    """Protoss goes through the same build branch, so it had the same stall."""
    state = _state(
        tuple(_mining(f"p{i}", "protoss/probe") for i in range(12)),
        (_building("nex", "protoss/nexus"),),
        minerals=800,
        supply_used=15,
        supply_cap=15,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(race="protoss", worker_target=0, army_target=0, supply_buffer=2))
    assert any(i.kind == "build" and i.type_ref == "protoss/pylon" for i in intents)


def test_zerg_overlord_needs_no_worker_at_all() -> None:
    """Zerg trains supply from the hatchery, so the worker gate never applied to it."""
    state = _state(
        tuple(_mining(f"d{i}", "zerg/drone") for i in range(12)),
        (_building("hat", "zerg/hatchery"),),
        minerals=400,
        supply_used=13,
        supply_cap=13,
    )
    intents = plan_macro(state, CATALOG, MacroConfig(race="zerg", worker_target=0, army_target=0, supply_buffer=2))
    assert any(i.kind == "train" and i.type_ref == "zerg/overlord" for i in intents)


def test_tech_buildings_also_tolerate_busy_workers() -> None:
    """Same gate, same stall: tech never started once the opening workers were mining."""
    state = _state(
        tuple(_mining(f"w{i}") for i in range(12)),
        (_building("cc", "terran/command_center"), _building("bar", "terran/barracks")),
        minerals=1200,
        vespene=200,
        supply_used=5,
        supply_cap=30,
        game_time=600.0,
    )
    intents = plan_macro(
        state,
        CATALOG,
        MacroConfig(worker_target=0, army_target=0, production_building_target=1, tech_start_time=0.0),
    )
    assert any(i.kind == "build" and i.type_ref not in {"terran/supply_depot"} for i in intents), (
        "with a barracks up and money spare, some tech building should be ordered"
    )


def test_each_race_has_a_default_army_unit() -> None:
    """What 造兵 means when the player names no unit."""
    from runtime.macro import race_army_type

    assert race_army_type("terran") == "terran/marine"
    assert race_army_type("protoss") == "protoss/zealot"
    assert race_army_type("zerg") == "zerg/zergling"


def test_the_default_army_unit_is_actually_producible() -> None:
    """A default that no building can make would turn 造兵 into a silent no-op."""
    from game.catalog import GameCatalog
    from runtime.macro import race_army_type

    catalog = GameCatalog.load_all()
    for race in ("terran", "protoss", "zerg"):
        entry = catalog.units.get(race_army_type(race))
        assert entry is not None, race
        assert entry.produced_by, f"{entry.id} has no producer"


def _gas_state(minerals: int, workers: int, *, gas_building: str | None = None, geyser: bool = True) -> GameState:
    """A terran frame with a geyser nearby, the real condition the macro never handled."""
    units = tuple(_mining(f"w{i}") for i in range(workers))
    if geyser:
        units = units + (UnitInstance("g0", "neutral/vespene_geyser", -1, Point2(8.0, 8.0), 200.0, 200.0),)
    buildings: tuple[BuildingInstance, ...] = (_building("cc", "terran/command_center"),)
    if gas_building:
        buildings = buildings + (_building(gas_building, gas_building),)
    return _state(units, buildings, minerals=minerals, supply_used=workers, supply_cap=60)


def test_macro_builds_a_refinery_when_it_has_workers_and_a_geyser() -> None:
    """Without this, vespene is zero forever and every gas unit is untrainable."""
    state = _gas_state(minerals=400, workers=14)
    intents = plan_macro(state, CATALOG, MacroConfig(race="terran", worker_target=20, army_target=8))
    assert any(i.kind == "build" and i.type_ref == "terran/refinery" for i in intents), [
        (i.kind, i.type_ref) for i in intents
    ]


def test_macro_never_builds_two_refineries() -> None:
    state = _gas_state(minerals=800, workers=16, gas_building="terran/refinery")
    intents = plan_macro(state, CATALOG, MacroConfig(race="terran", worker_target=20, army_target=8))
    assert not any(i.kind == "build" and i.type_ref == "terran/refinery" for i in intents)


def test_macro_sends_idle_workers_to_a_finished_refinery() -> None:
    """Building the refinery is only half of it; someone has to mine the gas."""
    state = _gas_state(minerals=800, workers=16, gas_building="terran/refinery")
    intents = plan_macro(state, CATALOG, MacroConfig(race="terran", worker_target=20, army_target=8))
    gas_orders = [
        i for i in intents if i.kind == "use_ability" and i.params.get("ability") == "HARVEST_GATHER" and i.target
    ]
    assert gas_orders, "a finished refinery with idle workers must get miners"


def test_protoss_and_zerg_get_their_gas_too() -> None:
    for race, worker_type, gas_type in (
        ("protoss", "protoss/probe", "protoss/assimilator"),
        ("zerg", "zerg/drone", "zerg/extractor"),
    ):
        units = tuple(_mining(f"{race[0]}{i}", worker_type) for i in range(14))
        units = units + (UnitInstance("g0", "neutral/vespene_geyser", -1, Point2(8.0, 8.0), 200.0, 200.0),)
        hall = {"protoss": "protoss/nexus", "zerg": "zerg/hatchery"}[race]
        state = _state(units, (_building("h", hall),), minerals=400, supply_used=14, supply_cap=60)
        intents = plan_macro(state, CATALOG, MacroConfig(race=race, worker_target=20, army_target=8))
        assert any(i.type_ref == gas_type for i in intents), f"{race} never orders {gas_type}"

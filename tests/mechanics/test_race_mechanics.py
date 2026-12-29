"""Race-specific mechanics: zerg larva economy and the protoss warp-gate data gap (ADR-0036)."""

from __future__ import annotations

from game import BuildingInstance, GameCatalog, GameState, GridPos, Placement, PlayerState, Point2, UnitInstance
from mechanics import ProtossMechanics, TerranMechanics, ZergMechanics, get_mechanics
from mechanics.protoss import WARP_GATE_GAP, WARP_GATE_RESEARCH
from mechanics.zerg import LARVA_PER_HATCHERY, LARVA_SPAWN_SECONDS

CATALOG = GameCatalog.load_all()


def _zerg_state(hatcheries: int = 1, drones: int = 6, upgrades: tuple[str, ...] = ()) -> GameState:
    buildings = tuple(
        BuildingInstance(
            building_ref=f"hatch-{i}",
            type_ref="zerg/hatchery",
            owner=0,
            placement=Placement.explicit(GridPos(30 + 10 * i, 30), 5),
            hp=1500.0,
            hp_max=1500.0,
        )
        for i in range(hatcheries)
    )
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
        players={0: PlayerState(player_id=0, race="zerg", minerals=500, vespene=0, supply_used=drones, supply_cap=30)},
        units=units,
        buildings=buildings,
        map_layers={},
        upgrades=upgrades,
    )


def test_get_mechanics_gives_each_race_its_own_class() -> None:
    assert isinstance(get_mechanics("terran"), TerranMechanics)
    assert isinstance(get_mechanics("zerg"), ZergMechanics)
    assert isinstance(get_mechanics("protoss"), ProtossMechanics)


def test_larva_accumulates_on_a_cadence_and_is_capped_per_hatchery() -> None:
    mech = ZergMechanics()
    state = _zerg_state(hatcheries=1)
    resources: dict[str, float] = {}
    # Nothing yet: a fresh projection starts with no larva (documented conservative bias).
    mech.advance_production_resources(state, CATALOG, resources, 1.0)
    assert resources.get("larva", 0.0) == 0.0
    for _ in range(int(LARVA_SPAWN_SECONDS)):
        mech.advance_production_resources(state, CATALOG, resources, 1.0)
    assert resources["larva"] >= 1.0
    # Run far past the cap: it must stop at three per hatchery.
    for _ in range(200):
        mech.advance_production_resources(state, CATALOG, resources, 1.0)
    assert resources["larva"] == float(LARVA_PER_HATCHERY)


def test_more_hatcheries_make_larva_faster_and_raise_the_cap() -> None:
    mech = ZergMechanics()
    single: dict[str, float] = {}
    triple: dict[str, float] = {}
    for _ in range(30):
        mech.advance_production_resources(_zerg_state(hatcheries=1), CATALOG, single, 1.0)
        mech.advance_production_resources(_zerg_state(hatcheries=3), CATALOG, triple, 1.0)
    assert triple["larva"] > single["larva"]
    assert triple["larva"] <= float(3 * LARVA_PER_HATCHERY)


def test_no_hatchery_means_no_larva() -> None:
    mech = ZergMechanics()
    resources: dict[str, float] = {}
    for _ in range(50):
        mech.advance_production_resources(_zerg_state(hatcheries=0), CATALOG, resources, 1.0)
    assert resources.get("larva", 0.0) == 0.0


def test_larva_units_are_blocked_without_larva_and_others_are_not() -> None:
    mech = ZergMechanics()
    state = _zerg_state()
    zergling = CATALOG.resolve("zerg/zergling")
    queen = CATALOG.resolve("zerg/queen")
    assert zergling.production_ability and zergling.production_ability.startswith("LARVATRAIN")
    assert queen.production_ability and not queen.production_ability.startswith("LARVATRAIN")
    empty: dict[str, float] = {}
    assert mech.train_blockers(state, CATALOG, zergling, empty) == ["no larva available"]
    assert mech.train_blockers(state, CATALOG, queen, empty) == []
    stocked = {"larva": 2.0}
    assert mech.train_blockers(state, CATALOG, zergling, stocked) == []


def test_training_spends_exactly_one_larva() -> None:
    mech = ZergMechanics()
    resources = {"larva": 2.0}
    mech.consume_for_train(CATALOG.resolve("zerg/zergling"), resources)
    assert resources["larva"] == 1.0
    mech.consume_for_train(CATALOG.resolve("zerg/queen"), resources)
    assert resources["larva"] == 1.0, "a queen does not come from a larva"


def test_one_larva_becomes_two_zerglings() -> None:
    mech = ZergMechanics()
    zergling = CATALOG.resolve("zerg/zergling")
    # The catalog prices the pair: 50 minerals / 1 supply for one order.
    assert zergling.costs.get("minerals") == 50
    assert zergling.supply_cost == 1
    assert mech.units_per_train(zergling) == 2
    assert mech.units_per_train(CATALOG.resolve("zerg/drone")) == 1


def test_only_zerg_spends_a_worker_to_build() -> None:
    assert ZergMechanics().build_consumes_worker() is True
    assert TerranMechanics().build_consumes_worker() is False
    assert ProtossMechanics().build_consumes_worker() is False


def test_protoss_no_longer_reports_a_warp_gate_gap_now_that_all_six_are_measured() -> None:
    """Every gateway unit has a measured warp cooldown, so there is nothing left to warn about.

    This used to assert the opposite. The gap did not stop being real - it stopped being
    unknown, which is the only honest reason for a warning to disappear.
    """
    mech = ProtossMechanics()
    assert mech.model_gaps(_zerg_state(), CATALOG) == []
    assert mech.model_gaps(_zerg_state(upgrades=(WARP_GATE_RESEARCH,)), CATALOG) == []


def test_the_warp_gate_gap_returns_the_moment_a_unit_is_unmeasured(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The warning is derived from the catalog, not switched off.

    Adding a seventh gateway unit, or dropping a row from the table, must bring it back -
    otherwise a future unit would silently inherit "we know everything".
    """
    from mechanics import protoss

    trimmed = {k: v for k, v in protoss.WARP_IN_SECONDS.items() if k != "protoss/sentry"}
    monkeypatch.setattr(protoss, "WARP_IN_SECONDS", trimmed)
    mech = ProtossMechanics()
    assert mech.model_gaps(_zerg_state(upgrades=(WARP_GATE_RESEARCH,)), CATALOG) == [WARP_GATE_GAP]


def test_other_races_report_no_model_gaps() -> None:
    state = _zerg_state(upgrades=(WARP_GATE_RESEARCH,))
    assert TerranMechanics().model_gaps(state, CATALOG) == []
    assert ZergMechanics().model_gaps(state, CATALOG) == []


def test_the_warp_gate_upgrade_id_is_the_one_the_driver_reports() -> None:
    """The gap detection is only real if driver-reported upgrades use stable ids.

    `_normalize_upgrade` used to return the bare SC2 name, so this check could never match.
    """
    from driver.sc2_mapping import _normalize_upgrade, _sc2_name_to_type_ref

    mapping = _sc2_name_to_type_ref(CATALOG)
    assert _normalize_upgrade("UpgradeId.WARPGATERESEARCH", mapping) == WARP_GATE_RESEARCH
    # An upgrade the catalog does not know keeps its SC2 name instead of vanishing.
    assert _normalize_upgrade("UpgradeId.NOT_IN_CATALOG", mapping) == "NOT_IN_CATALOG"

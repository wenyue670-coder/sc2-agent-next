"""Derived map layers must reach the cockpit, not just be computed (005 U9).

Two separate contract breaks made the 能量场 toggle a dead control: LayerComputer asked for a
capability name the catalog does not use, and the snapshot published to the API was built from
the RAW state, so derived layers never left the pipeline.
"""

from __future__ import annotations

from typing import Any, cast

from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import (
    BuildingInstance,
    GameCatalog,
    GridPos,
    MapLayer,
    Placement,
    PlayerState,
    Point2,
    RawGameState,
    UnitInstance,
)
from game.events import ApplyResult
from mechanics import LayerComputer
from mechanics.base import DEFAULT_POWER_RADIUS


class _FakePort:
    def __init__(self) -> None:
        self.map_geometry: dict[str, Any] | None = None
        self.last_apply_errors: list[dict[str, Any]] = []
        self.submitted: list[Any] = []
        self.last_result: str | None = None

    def consume_events(self) -> list[Any]:
        """No driver event buffer in the fake: the pipeline must tolerate empty frames."""
        return []

    def submit_intents(self, intents: Any) -> list[ApplyResult]:
        self.submitted.extend(intents)
        return [ApplyResult(intent_id=i.intent_id or "", ok=True) for i in intents]


def _blank_layer(layer_id: str, size: int = 32) -> MapLayer:
    return MapLayer(
        layer_id=layer_id,
        width=size,
        height=size,
        cells=tuple(tuple(0 for _ in range(size)) for _ in range(size)),
        default=0,
    )


def _pylon(x: int = 16, y: int = 16) -> BuildingInstance:
    return BuildingInstance(
        building_ref="pylon-1",
        type_ref="protoss/pylon",
        owner=0,
        placement=Placement.explicit(GridPos(x, y), 2),
        hp=200.0,
        hp_max=200.0,
    )


def test_layer_computer_marks_power_around_a_pylon() -> None:
    catalog = GameCatalog.load_all()
    pylon = catalog.resolve("protoss/pylon")
    # The capability name is the contract between catalog and LayerComputer.
    assert "provide_power" in pylon.capabilities
    layers = LayerComputer(catalog).compute([_pylon()], {"creep": _blank_layer("creep")})
    power = layers["power"]
    assert any(any(row) for row in power.cells), "a pylon must power something"
    assert power.cells[16][16] == 1


def test_no_pylon_means_no_power() -> None:
    catalog = GameCatalog.load_all()
    layers = LayerComputer(catalog).compute([], {"creep": _blank_layer("creep")})
    assert not any(any(row) for row in layers["power"].cells)


def test_the_published_snapshot_carries_the_power_layer() -> None:
    pipeline = LivePipeline(config=LivePipelineConfig(race="protoss", group_type_ref="protoss/probe"))
    pipeline.port = cast(Any, _FakePort())
    raw = RawGameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="protoss", minerals=50, vespene=0, supply_used=1, supply_cap=15)},
        units=(
            UnitInstance(
                unit_ref="p1", type_ref="protoss/probe", owner=0, pos=Point2(16.0, 16.0), hp=40.0, hp_max=40.0
            ),
        ),
        buildings=(_pylon(),),
        map_layers={"creep": _blank_layer("creep")},
    )
    pipeline.on_raw_state(raw)
    payload = pipeline.state_provider()
    assert payload is not None
    layer = payload["map_layers"].get("power")
    assert layer is not None, "the cockpit cannot draw a layer that never leaves the pipeline"
    assert any(any(row) for row in layer["cells"])


def test_power_radius_comes_from_the_catalog() -> None:
    """A wrong field size must be one data edit away, not a magic number in a loop."""
    catalog = GameCatalog.load_all()
    computer = LayerComputer(catalog)
    pylon = catalog.resolve("protoss/pylon")
    declared = [p for p in pylon.layers_provided if p.layer_id == "power"]
    assert declared and declared[0].radius is not None, "the pylon must declare its power radius"
    assert computer.power_radius(pylon) == declared[0].radius
    # An entry that provides power without declaring a radius falls back to the named default.
    assert computer.power_radius(catalog.resolve("protoss/nexus")) == DEFAULT_POWER_RADIUS


def test_the_power_field_is_a_circle_not_a_square() -> None:
    catalog = GameCatalog.load_all()
    layers = LayerComputer(catalog).compute([_pylon(16, 16)], {"creep": _blank_layer("creep")})
    cells = layers["power"].cells
    radius = LayerComputer(catalog).power_radius(catalog.resolve("protoss/pylon"))
    # The pylon footprint is 2x2 at (16,16), so its centre sits at 17,17.
    assert cells[17][17] == 1
    # Straight out along an axis, just inside the radius, is powered...
    assert cells[17][17 + int(radius) - 1] == 1
    # ...while the diagonal corner of the bounding square is NOT (that was the old bug).
    corner = int(radius)
    assert cells[min(31, 17 + corner)][min(31, 17 + corner)] == 0


def test_an_empty_derived_layer_is_not_shipped() -> None:
    """28k zeros once a second to draw nothing is worse than no data at all."""
    pipeline = LivePipeline(config=LivePipelineConfig(race="terran", group_type_ref="terran/scv"))
    pipeline.port = cast(Any, _FakePort())
    raw = RawGameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=1, supply_cap=15)},
        units=(
            UnitInstance(unit_ref="s1", type_ref="terran/scv", owner=0, pos=Point2(16.0, 16.0), hp=45.0, hp_max=45.0),
        ),
        buildings=(),
        map_layers={"creep": _blank_layer("creep")},
    )
    pipeline.on_raw_state(raw)
    payload = pipeline.state_provider()
    assert payload is not None
    assert "power" not in payload["map_layers"]
    assert "addon_attachment" not in payload["map_layers"]
    # The raw layers still travel.
    assert "creep" in payload["map_layers"]


def test_terran_addon_points_reach_the_cockpit() -> None:
    pipeline = LivePipeline(config=LivePipelineConfig(race="terran", group_type_ref="terran/scv"))
    pipeline.port = cast(Any, _FakePort())
    reactor = BuildingInstance(
        building_ref="reactor-1",
        type_ref="terran/barracks_reactor",
        owner=0,
        placement=Placement.explicit(GridPos(10, 10), 2),
        hp=100.0,
        hp_max=100.0,
    )
    raw = RawGameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=1, supply_cap=15)},
        units=(),
        buildings=(reactor,),
        map_layers={"creep": _blank_layer("creep")},
    )
    pipeline.on_raw_state(raw)
    payload = pipeline.state_provider()
    assert payload is not None
    layer = payload["map_layers"].get("addon_attachment")
    assert layer is not None, "a computed layer with data must not stay inside the pipeline"
    assert any(any(row) for row in layer["cells"])

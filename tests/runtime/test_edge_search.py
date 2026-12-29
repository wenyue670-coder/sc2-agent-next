"""A reported structure can be close to the wave without its centre tile in sight."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import GridPos, Placement
from tests.runtime.test_adaptive_battle import soldier
from tests.runtime.test_cleanup import site, wave
from tests.runtime.test_field_ops import FOG, FRONT, dispatch


def edge():
    s, g, w = wave(36)
    mine = replace(site("gas"), type_ref="zerg/extractor", placement=Placement.explicit(GridPos(139, 154), 3))
    v = replace(
        FOG,
        cells=tuple(tuple(2 if (x - 140) ** 2 + (y - 140) ** 2 <= 100 else 1 for x in range(200)) for y in range(200)),
    )
    w = replace(w, buildings=(mine,), map_layers={"visibility": v})
    b = s.variables["_battle"]
    b["sites"] = {"gas": {"point": list(mine.placement.center), "at": 590, "type": mine.type_ref, "hp": 500}}
    return s, g, w


def test_partial_footprint_sends_a_small_point_probe_then_uses_fresh_vision():
    s, g, w = edge()
    orders = dispatch(s, g, w, 590, tactical=SimpleNamespace())
    assert len(orders) == 1
    order = orders[0]
    assert order.reason == "field_edge_probe" and order.kind == "attack" and len(order.unit_refs) == 4
    assert order.target == w.buildings[0].placement.center and order.target != FRONT
    assert not dispatch(s, g, w, 592, tactical=SimpleNamespace())
    w = replace(w, map_layers={"visibility": replace(FOG, default=2)})
    orders = dispatch(s, g, w, 594, tactical=SimpleNamespace())
    assert any(i.kind == "focus_fire" and i.target == "gas" and i.params["require_enemy"] for i in orders)


@pytest.mark.parametrize("why", ["danger", "fog", "defense", "visited", "departed", "early"])
def test_no_probe_into_an_unsafe_or_duplicate_target(why):
    s, g, w = edge()
    if why == "danger":
        w = replace(w, units=(*w.units, soldier("foe", x=140, y=150, owner=1)))
    if why == "fog":
        w = replace(w, map_layers={"visibility": FOG})
    if why == "defense":
        s.variables["_battle"]["decision"]["reason"] = "defend_home"
    if why == "visited":
        s.variables["_field"] = {"visits": [{"at": 589, "point": list(w.buildings[0].placement.center)}]}
    if why == "departed":
        w = replace(w, buildings=())
    assert not dispatch(s, g, w, 250 if why == "early" else 590, tactical=SimpleNamespace())

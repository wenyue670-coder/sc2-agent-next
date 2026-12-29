"""只读视图层的组装逻辑：纯函数，独立可测。"""

from __future__ import annotations

from types import SimpleNamespace

from view.state_payload import assemble_state_payload


def _layer(width: int, cells: list[list[int]]) -> SimpleNamespace:
    return SimpleNamespace(width=width, height=len(cells), cells=cells)


def test_result_key_always_exists() -> None:
    """契约把 result 列为必需：没有裁决时是 None，键也必须存在。"""
    payload = assemble_state_payload({"running": True}, {"strategies": []}, {"own": []}, None)
    assert payload["result"] is None
    payload = assemble_state_payload({"running": True}, {"strategies": []}, {"own": []}, "Victory")
    assert payload["result"] == "Victory"


def test_all_zero_derived_layers_are_skipped() -> None:
    """全零网格不传输：每秒为什么都不画的开关送 28000 个零，比开关没数据更糟。"""
    derived = {"power": _layer(2, [[0, 0], [0, 0]]), "addon_attachment": _layer(2, [[1, 0], [0, 0]])}
    payload = assemble_state_payload({"map_layers": {}}, {}, {}, None, derived)
    assert "power" not in payload["map_layers"]
    assert "addon_attachment" in payload["map_layers"]
    assert payload["map_layers"]["addon_attachment"]["cells"] == [[1, 0], [0, 0]]


def test_clusters_and_flow_always_land() -> None:
    payload = assemble_state_payload({}, {"strategies": ["s1"]}, {"own": [{"x": 1.0, "y": 2.0}]}, None)
    assert payload["flow"] == {"strategies": ["s1"]}
    assert payload["clusters"] == {"own": [{"x": 1.0, "y": 2.0}]}


def test_input_is_copied_not_mutated() -> None:
    """视图层只读：绝不改写调用方传入的原始负载。"""
    raw = {"running": True, "map_layers": {}}
    assemble_state_payload(raw, {}, {}, None, {"power": _layer(1, [[0]])})
    assert raw == {"running": True, "map_layers": {}}

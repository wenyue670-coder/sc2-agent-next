"""history 的 payload 必须随对局时长收敛（实测过的问题）。

26,400 点/序列（约 20 分钟 @22fps）序列化出来是 1.73 MB JSON，而前端每秒轮询一次并全量
重绘——payload 和 CPU 都随时间线性增长。抽稀后点数封顶，首尾点必须保留（曲线形状不变）。
"""

from __future__ import annotations

import json

from core.serialization import history_payload


def _curve(points: int) -> list[tuple[float, int]]:
    return [(float(i), i) for i in range(points)]


def test_short_history_is_returned_unchanged() -> None:
    payload = history_payload({"minerals": _curve(10), "vespene": []}, max_points=600)
    assert payload["minerals"] == _curve(10)
    assert payload["vespene"] == []


def test_long_history_is_downsampled_to_the_cap() -> None:
    payload = history_payload({"minerals": _curve(26400)}, max_points=600)
    assert len(payload["minerals"]) == 600
    assert payload["minerals"][0] == (0.0, 0), "首点必须保留"
    assert payload["minerals"][-1] == (26399.0, 26399), "末点必须保留"


def test_downsampled_payload_stays_small() -> None:
    payload = history_payload({key: _curve(26400) for key in ("minerals", "vespene", "supply_used", "supply_cap")})
    size = len(json.dumps(payload))
    assert size < 200_000, f"抽稀后仍然有 {size} 字节"


def test_payload_is_a_copy() -> None:
    source = {"minerals": _curve(5)}
    payload = history_payload(source)
    payload["minerals"].append((99.0, 99))
    assert source["minerals"] == _curve(5)


def test_provider_uses_the_same_cap() -> None:
    from core.live_pipeline import LivePipeline, LivePipelineConfig

    pipeline = LivePipeline(config=LivePipelineConfig(race="zerg"))
    pipeline.history = {key: _curve(5000) for key in ("minerals", "vespene", "supply_used", "supply_cap")}
    snapshot = pipeline.history_provider()
    assert all(len(values) <= 600 for values in snapshot.values()), {k: len(v) for k, v in snapshot.items()}

"""数量被截断时必须说出来（12 项里的 #3）。

解析器此前在 agent 层就把数量砍到 8，执行层再砍一次也不吭声——玩家说"造二十个"，
回复是"好的，训练8个"，没有任何解释。
"""

from __future__ import annotations

from core.live_pipeline import LivePipeline, LivePipelineConfig
from core.macro_queue import MACRO_COUNT_CAP
from tests.offline.test_review_006 import _barracks_state, offline


def test_a_truncated_quantity_is_said_out_loud() -> None:
    pipeline, _ = offline(_barracks_state())
    result = pipeline.runtime_handler(
        {"op": "macro_command", "command": "train_unit", "type_ref": "terran/marine", "count": 20}
    )
    assert result["ok"] is True, result
    assert "最多" in result["message"], result["message"]
    assert result["intents"] + result["queued_extra"] == MACRO_COUNT_CAP, result


def test_a_normal_quantity_carries_no_notice() -> None:
    pipeline, _ = offline(_barracks_state())
    result = pipeline.runtime_handler(
        {"op": "macro_command", "command": "train_unit", "type_ref": "terran/marine", "count": 2}
    )
    assert result["ok"] is True, result
    assert "最多" not in result["message"], result["message"]


def test_build_production_also_says_when_it_truncates() -> None:
    pipeline = LivePipeline(config=LivePipelineConfig(race="terran", group_type_ref="terran/scv"))
    pipeline._last_enriched = _barracks_state()
    from tests.support.fake_port import RecordingPort

    pipeline.port = RecordingPort()  # type: ignore[assignment]
    result = pipeline.runtime_handler({"op": "macro_command", "command": "build_production", "count": 20})
    assert result["ok"] is True, result
    assert "最多" in result["message"], result["message"]

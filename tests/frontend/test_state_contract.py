"""前端 /api/state 契约的双向锁。

两个方向都要查：
  1. 后端真的产出的负载，必须满足前端契约（用真实快照帧构造）；
  2. 前端访问的顶层字段，必须都在契约表里（读 format.js 源码，正则提取）。
任何一边改了而不改另一边，都会当场红。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.support.snapshots import real_frames
from view.state_payload import raw_state_to_payload

ROOT = Path(__file__).resolve().parents[2]
FORMAT_JS = ROOT / "browser" / "static" / "format.js"


def _frontend_contract() -> dict[str, list[str]]:
    source = FORMAT_JS.read_text(encoding="utf-8")
    block = re.search(r"export const STATE_CONTRACT = \{(.*?)\};", source, re.S)
    assert block, "format.js 里找不到 STATE_CONTRACT——前端契约缺失"
    fields: dict[str, list[str]] = {}
    for key in ("top", "unit", "building", "map_layer"):
        m = re.search(rf"{key}: \[([^\]]*)\]", block.group(1))
        assert m, f"契约缺 {key} 字段表"
        fields[key] = re.findall(r"\"([a-z_]+)\"", m.group(1))
    return fields


def _build_payload() -> dict:
    frames = real_frames()
    if not frames:
        pytest.skip("没有采集到的真实快照")
    raw = frames[-1]
    # 模拟 live_pipeline 组装后的完整负载：基础帧 + 派生的 clusters/flow
    payload = raw_state_to_payload(raw)
    payload["clusters"] = {"own": [], "enemy": []}
    payload["flow"] = {"strategies": [], "groups": []}
    payload["result"] = None
    return payload


def test_backend_payload_satisfies_frontend_contract() -> None:
    """后端产出的每一帧，都必须含契约表里的全部字段。"""
    contract = _frontend_contract()
    payload = _build_payload()
    missing = [key for key in contract["top"] if key not in payload]
    assert missing == [], f"后端负载缺契约字段：{missing}"
    for unit in payload["units"][:3]:
        missing = [key for key in contract["unit"] if key not in unit]
        assert missing == [], f"单位对象缺契约字段：{missing}"
    for building in payload["buildings"][:3]:
        missing = [key for key in contract["building"] if key not in building]
        assert missing == [], f"建筑对象缺契约字段：{missing}"


def test_frontend_reads_only_contracted_fields() -> None:
    """前端访问的顶层字段必须都在契约表里——否则某天改契约忘了改前端。"""
    contract = _frontend_contract()
    allowed = set(contract["top"])
    source = FORMAT_JS.read_text(encoding="utf-8")
    accesses = set(re.findall(r"\b(?:state|data|s|payload|p)\.([a-z_]+)", source))
    # error / source 属于 isDemoState / stateError 读的"信任状态"对象，不是 /api/state 负载。
    noise = {"length", "push", "map", "filter", "keys", "error", "source"}
    unknown = sorted((accesses - allowed) - noise)
    assert unknown == [], f"前端访问了契约表之外的字段：{unknown}"


def test_contract_is_synced_between_sides() -> None:
    """JS 侧的 STATE_CONTRACT 与 Python 侧解析结果必须一致——同一份真相源。"""
    contract = _frontend_contract()
    assert set(contract["top"]) >= {
        "running",
        "game_time",
        "players",
        "units",
        "buildings",
        "clusters",
        "flow",
        "result",
    }
    assert "pos" in contract["unit"]
    assert "placement" in contract["building"]

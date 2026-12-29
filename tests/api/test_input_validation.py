"""输入白名单（006 P0-5 的第二道 / P1-5）。

instance_id / group_id 由玩家或 LLM 指定，又会被渲染进驾驶舱，所以后端也按
^[A-Za-z0-9_-]{1,64}$ 白名单校验；非法值在到达执行层之前就 422。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from api import app

CLIENT = TestClient(app, base_url="http://127.0.0.1:8000")
HOSTILE_ID = '<img src=x onerror="alert(1)">'


def test_flow_patch_rejects_hostile_instance_id() -> None:
    res = CLIENT.post("/api/flow/patch", json={"op": "attach_strategy", "instance_id": HOSTILE_ID})
    assert res.status_code == 422, res.text


def test_flow_patch_rejects_hostile_group_id() -> None:
    res = CLIENT.post("/api/flow/patch", json={"op": "release_group", "group_id": "../etc/passwd"})
    assert res.status_code == 422, res.text


def test_flow_patch_rejects_hostile_order_entry() -> None:
    res = CLIENT.post("/api/flow/patch", json={"op": "set_production_order", "order": ["ok_id", HOSTILE_ID]})
    assert res.status_code == 422, res.text


def test_flow_patch_accepts_a_normal_patch() -> None:
    """合法补丁要照常到达执行层（测试里没有编辑器，所以是"未配置"而不是 422）。"""
    res = CLIENT.post("/api/flow/patch", json={"op": "set_param", "instance_id": "main", "path": "x", "value": 1})
    assert res.status_code == 200, res.text
    assert "未配置" in res.json()["error"]


def test_tactics_apply_rejects_hostile_instance_id() -> None:
    res = CLIENT.post(
        "/api/tactics/apply",
        json={"strategy": {"id": "s", "initial_step": "a", "steps": []}, "instance_id": HOSTILE_ID},
    )
    assert res.status_code == 422, res.text


def test_tactics_apply_accepts_normal_ids() -> None:
    res = CLIENT.post(
        "/api/tactics/apply",
        json={
            "strategy": {"id": "s", "initial_step": "a", "steps": []},
            "instance_id": "custom-1",
            "group_id": "main_group",
        },
    )
    assert res.status_code == 200, res.text

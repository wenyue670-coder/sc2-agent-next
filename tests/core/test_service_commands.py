"""service 命令分派的直接断言（以前只能靠进程与队列间接验证）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from core.service_commands import handle_command


class _FakePipeline:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.patch_result = SimpleNamespace(ok=True, errors=[])

    def runtime_handler(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("runtime_handler", payload))
        return {"ok": True}

    def submit_direct_command(self, refs: list[str], action: str, target: Any) -> dict[str, Any]:
        self.calls.append(("direct", {"refs": refs, "action": action, "x": target.x, "y": target.y}))
        return {"ok": True}

    def set_macro_enabled(self, enabled: bool) -> dict[str, Any]:
        self.calls.append(("macro_enabled", {"enabled": enabled}))
        return {"ok": True}

    def macro_status(self) -> dict[str, Any]:
        self.calls.append(("macro_status", {}))
        return {"enabled": True}

    def apply_patch(self, payload: dict[str, Any]) -> Any:
        self.calls.append(("apply_patch", payload))
        return self.patch_result

    def register_strategy(self, spec: Any) -> dict[str, Any]:
        self.calls.append(("register", {}))
        return {"ok": True}

    def apply_strategy(self, spec: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("apply_strategy", kwargs))
        return {"ok": True}

    def list_custom_strategies(self) -> list[dict[str, Any]]:
        self.calls.append(("list", {}))
        return []


def test_each_kind_dispatches_to_the_right_pipeline_method() -> None:
    p = _FakePipeline()
    assert handle_command(p, "runtime_command", {"op": "expand"}) == {"ok": True}
    assert p.calls[0][0] == "runtime_handler"
    handle_command(p, "direct_command", {"unit_refs": ["u1"], "action": "attack", "target": {"x": 3, "y": 4}})
    assert p.calls[1][1]["action"] == "attack" and p.calls[1][1]["x"] == 3.0
    handle_command(p, "macro_enabled", {"enabled": True})
    assert p.calls[2][1]["enabled"] is True
    handle_command(p, "macro_status", {})
    assert p.calls[3][0] == "macro_status"


def test_flow_patch_normalizes_the_editor_result() -> None:
    p = _FakePipeline()
    assert handle_command(p, "flow_patch", {"op": "set_param"}) == {"ok": True, "errors": []}
    p.patch_result = SimpleNamespace(ok=False, errors=["x"])
    assert handle_command(p, "flow_patch", {}) == {"ok": False, "errors": ["x"]}


def test_unknown_kind_is_a_clear_failure() -> None:
    assert handle_command(_FakePipeline(), "不存在", {}) == {"ok": False, "error": "unknown command kind '不存在'"}


def test_invalid_strategy_payload_says_what_is_wrong() -> None:
    """校验失败必须说清哪里不对：否则玩家只会看到"操作失败"四个字。"""
    result = handle_command(_FakePipeline(), "register_strategy", {"strategy": {}})
    assert result["ok"] is False
    assert "策略数据无效" in result["error"]


def test_list_custom_strategies_wraps_the_list() -> None:
    p = _FakePipeline()
    assert handle_command(p, "list_custom_strategies", {}) == {"ok": True, "strategies": []}

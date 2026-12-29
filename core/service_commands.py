"""父进程命令到管线调用的分派表。

从 core/game_service.py 抽出来：这段是纯分派（给定管线与命令，返回结果），
不需要进程、队列或游戏就能测。放在独立模块里，分派逻辑的每一个分支都能直接被断言。
"""

from __future__ import annotations

from typing import Any


def handle_command(pipeline: Any, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Execute one parent command against the live pipeline.

    Pure dispatch so it can be tested without a process or a game.
    """
    if kind == "directive_commit":
        from core.review_dispatch import accept_review

        return accept_review(pipeline, payload)
    if kind == "runtime_command":
        return pipeline.runtime_handler(payload)
    if kind == "direct_command":
        from game import Point2

        target = payload.get("target") or {}
        return pipeline.submit_direct_command(
            list(payload.get("unit_refs") or []),
            str(payload.get("action", "move")),
            Point2(float(target.get("x", 0.0)), float(target.get("y", 0.0))),
        )
    if kind == "macro_enabled":
        return pipeline.set_macro_enabled(bool(payload.get("enabled")))
    if kind == "macro_status":
        return pipeline.macro_status()
    if kind == "flow_patch":
        result = pipeline.apply_patch(payload)
        return {"ok": bool(getattr(result, "ok", False)), "errors": list(getattr(result, "errors", []) or [])}
    if kind in ("apply_strategy", "register_strategy"):
        from flow.schemas import StrategySpec

        try:
            spec = StrategySpec.model_validate(payload.get("strategy") or {})
        except Exception as exc:
            # 校验失败必须说清哪里不对：否则玩家只会看到"操作失败"四个字。
            return {"ok": False, "error": f"策略数据无效：{exc}"}
        if kind == "register_strategy":
            return pipeline.register_strategy(spec)
        return pipeline.apply_strategy(
            spec,
            instance_id=payload.get("instance_id"),
            group_id=payload.get("group_id"),
            params=payload.get("params"),
        )
    if kind == "list_custom_strategies":
        return {"ok": True, "strategies": pipeline.list_custom_strategies()}
    return {"ok": False, "error": f"unknown command kind {kind!r}"}

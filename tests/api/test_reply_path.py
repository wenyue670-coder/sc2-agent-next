"""回复路径的纯函数测试：玩家永远不该读到内部标识符。"""

from __future__ import annotations

from api.app import _runtime_reply


def test_success_message_passes_through() -> None:
    assert _runtime_reply({"message": "好的，训练1个机枪兵"}) == "好的，训练1个机枪兵"


def test_failure_is_prefixed_not_swallowed() -> None:
    assert _runtime_reply({"ok": False, "error": "对局没在运行"}) == "没做成：对局没在运行"


def test_ok_without_message_still_says_something() -> None:
    """这是事故现场：曾经这里什么都不说，前端退回显示 "runtime_op"。"""
    assert _runtime_reply({"ok": True}) == "好的，已执行。"


def test_message_wins_over_error() -> None:
    assert _runtime_reply({"ok": False, "error": "x", "message": "已排队"}) == "已排队"

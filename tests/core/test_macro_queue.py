"""MacroQueue 的数量守恒（006 P0-3）。

队列里"真正剩余还能执行几次"必须等于玩家要的数量：一条 count=n 或 n 条 count=1 都算 n。
把这条不变式钉在队列自己身上，LivePipeline 那边只留端到端断言。
"""

from __future__ import annotations

from typing import Any

from core.macro_queue import MACRO_COUNT_CAP, MacroQueue


def _payload(
    count: int | None = None, command: str = "train_unit", type_ref: str | None = "terran/marine"
) -> dict[str, Any]:
    payload: dict[str, Any] = {"op": "macro_command", "command": command, "type_ref": type_ref}
    if count is not None:
        payload["count"] = count
    return payload


def test_repeated_identical_requests_merge_into_one_entry_with_the_summed_count() -> None:
    queue = MacroQueue()
    for _ in range(2):
        queue.enqueue(_payload(1))
    assert len(queue) == 1
    assert queue.total() == 2


def test_payload_without_count_counts_as_one() -> None:
    queue = MacroQueue()
    queue.enqueue(_payload())
    assert queue.total() == 1
    assert queue.entries()[0]["count"] == 1


def test_different_commands_do_not_merge() -> None:
    queue = MacroQueue()
    queue.enqueue(_payload(1))
    queue.enqueue(_payload(1, command="build_production", type_ref=None))
    queue.enqueue(_payload(1, type_ref="terran/scv"))
    assert len(queue) == 3
    assert queue.total() == 3


def test_a_failed_command_keeps_its_full_count() -> None:
    """执行失败什么都没花掉，剩下的必须是原数量，而不是被单帧上限截断。"""
    queue = MacroQueue()
    queue.enqueue(_payload(MACRO_COUNT_CAP + 3))
    queue.drain(lambda payload: {"ok": False})
    assert queue.total() == MACRO_COUNT_CAP + 3


def test_accumulated_count_above_the_cap_is_spent_over_several_drains() -> None:
    queue = MacroQueue()
    for _ in range(2):
        queue.enqueue(_payload(MACRO_COUNT_CAP))
    spent: list[int] = []

    def run(payload: dict[str, Any]) -> dict[str, Any]:
        spent.append(int(payload["count"]))
        return {"ok": True}

    assert queue.total() == 2 * MACRO_COUNT_CAP
    queue.drain(run)
    assert spent == [MACRO_COUNT_CAP]
    assert queue.total() == MACRO_COUNT_CAP
    queue.drain(run)
    assert spent == [MACRO_COUNT_CAP, MACRO_COUNT_CAP]
    assert len(queue) == 0


def test_a_successful_command_leaves_the_queue_empty() -> None:
    queue = MacroQueue()
    queue.enqueue(_payload(1))
    queue.drain(lambda payload: {"ok": True})
    assert len(queue) == 0
    assert not queue


def test_entries_are_copies() -> None:
    """调用方改不动队列内部状态。"""
    queue = MacroQueue()
    queue.enqueue(_payload(2))
    queue.entries()[0]["count"] = 99
    assert queue.total() == 2

"""子进程回收（006 P1-6）：terminate() 只是请求，join 超时必须补刀。

本机受限令牌下 multiprocessing 队列用不了，所以这里用假 process 对象断言调用顺序，
真机验收留给正常令牌环境（tests/core/test_game_service.py 会 skip）。
"""

from __future__ import annotations

from typing import Any

from core.game_service import LiveGameService


class FakeProcess:
    """Records the lifecycle calls stop_game is expected to make."""

    def __init__(self, alive_after_terminate: bool = False, alive_after_kill: bool = False) -> None:
        self._alive = True
        self._alive_after_terminate = alive_after_terminate
        self._alive_after_kill = alive_after_kill
        self.terminated = False
        self.killed = False
        self.closed = False
        self.joins: list[float | None] = []

    def is_alive(self) -> bool:
        return self._alive

    def terminate(self) -> None:
        self.terminated = True
        self._alive = self._alive_after_terminate

    def kill(self) -> None:
        self.killed = True
        self._alive = self._alive_after_kill

    def join(self, timeout: float | None = None) -> None:
        self.joins.append(timeout)

    def close(self) -> None:
        self.closed = True


def _service(process: Any) -> LiveGameService:
    service = LiveGameService()
    service._process = process
    return service


def test_stop_game_reaps_a_child_that_exits_on_terminate() -> None:
    process = FakeProcess()
    service = _service(process)
    assert service.stop_game() is True
    assert process.terminated and not process.killed
    assert process.closed, "句柄必须 close()，否则重复 start/stop 会留僵尸"
    assert service._process is None


def test_stop_game_kills_a_child_that_ignores_terminate() -> None:
    process = FakeProcess(alive_after_terminate=True, alive_after_kill=False)
    service = _service(process)
    assert service.stop_game() is True
    assert process.terminated and process.killed, "join 超时后必须补 kill()"
    assert process.closed
    assert service._process is None


def test_stop_game_is_a_no_op_when_nothing_runs() -> None:
    process = FakeProcess()
    process._alive = False
    service = _service(process)
    assert service.stop_game() is False
    assert not process.terminated

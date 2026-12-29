"""发布契约（006 P1-1）：API 线程能读到的字段必须在发布锁内写。

这里测运行时行为：history 的 append 必须在持 _lock 时发生。赋值语句本身是否在锁内属于
源码结构问题，交给 tests/architecture/test_publish_lock.py 的 AST 闸。
"""

from __future__ import annotations

import threading
from typing import Any, cast

from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2, RawGameState
from game.state import PlayerState, UnitInstance


class FakePort:
    """The minimum LivePipeline needs: record intents, expose the fields it reads."""

    def __init__(self) -> None:
        self.map_geometry: dict[str, Any] | None = None
        self.last_apply_errors: list[dict[str, Any]] = []
        self.last_result: str | None = None
        self.submitted: list[Any] = []

    def consume_events(self) -> list[Any]:
        """No driver event buffer in the fake: the pipeline must tolerate empty frames."""
        return []

    def submit_intents(self, intents: Any) -> list[Any]:
        self.submitted.extend(intents)
        return []


class RecordingLock:
    """A real lock that also remembers whether it is currently held."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.held = False

    def __enter__(self) -> RecordingLock:
        self._lock.acquire()
        self.held = True
        return self

    def __exit__(self, *exc: object) -> None:
        self.held = False
        self._lock.release()


class SpyList(list):
    """A list that refuses to grow unless the publish lock is held."""

    def __init__(self, lock: RecordingLock) -> None:
        super().__init__()
        self._lock = lock

    def append(self, item: Any) -> None:
        assert self._lock.held, "history 写入时没有持有发布锁（006 P1-1）"
        super().append(item)


def _raw(seq: int = 1) -> RawGameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"w{i}",
            type_ref="zerg/drone",
            owner=0,
            pos=Point2(30.0 + i, 30.0),
            hp=40.0,
            hp_max=40.0,
        )
        for i in range(3)
    )
    return RawGameState(
        seq=seq,
        game_time=float(seq),
        tick=seq,
        players={0: PlayerState(player_id=0, race="zerg", minerals=50, vespene=0, supply_used=3, supply_cap=14)},
        units=units,
        buildings=(),
        map_layers={},
    )


def _pipeline() -> LivePipeline:
    pipeline = LivePipeline(config=LivePipelineConfig(race="zerg", group_type_ref="zerg/drone"))
    pipeline.port = cast(Any, FakePort())
    return pipeline


def test_history_is_appended_under_the_publish_lock() -> None:
    lock = RecordingLock()
    pipeline = _pipeline()
    pipeline._lock = cast(Any, lock)
    pipeline.history = {key: SpyList(lock) for key in ("minerals", "vespene", "supply_used", "supply_cap")}

    pipeline.on_raw_state(_raw())

    assert pipeline.history["minerals"], "这一帧应当写进了 history"
    assert pipeline.latest_projection is not None, "这一帧应当发布了投影"


def test_history_provider_returns_independent_copies() -> None:
    pipeline = _pipeline()
    pipeline.history["minerals"].append((1.0, 50))
    snapshot = pipeline.history_provider()
    snapshot["minerals"].append((2.0, 60))
    assert pipeline.history["minerals"] == [(1.0, 50)], "provider 必须返回拷贝，而不是内部列表"

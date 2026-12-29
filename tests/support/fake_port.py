"""离线回放用的假端口：记录意图，不碰 SC2。

今晚查出来的缺陷几乎都在"意图构造"这一段——能力 id 选错、落点重叠、数量被吞、
前置没补。这些都不需要游戏在跑就能验证，而每验证一次真机要花 8~10 分钟。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ENEMY_START = {"x": 142.5, "y": 33.5}


@dataclass
class RecordingPort:
    """实现 GamePort 协议的最小假端口：收下意图并记下来。"""

    submitted: list[Any] = field(default_factory=list)
    map_geometry: dict[str, Any] | None = field(default_factory=lambda: {"start_locations": [dict(ENEMY_START)]})
    last_result: str | None = None
    apply_errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def last_apply_errors(self) -> list[dict[str, Any]]:
        """GamePort name for the same list; tests historically assert on ``apply_errors``."""
        return self.apply_errors

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def events(self, cursor: int) -> list[Any]:
        return []

    def read(self) -> Any:
        return None

    def consume_events(self) -> list[Any]:
        """No driver event buffer in the fake: the pipeline must tolerate empty frames."""
        return []

    def submit_intents(self, intents: Any) -> list[Any]:
        self.submitted.extend(list(intents))
        return []

    # --- 便于断言的读取器 ---------------------------------------------------------

    def of_kind(self, kind: str) -> list[Any]:
        return [i for i in self.submitted if getattr(i, "kind", None) == kind]

    def type_refs(self, kind: str) -> list[str]:
        return [str(getattr(i, "type_ref", "")) for i in self.of_kind(kind)]

    def targets(self, kind: str) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for intent in self.of_kind(kind):
            target = getattr(intent, "target", None)
            if target is not None:
                out.append((round(float(target.x), 2), round(float(target.y), 2)))
        return out

    def clear(self) -> None:
        self.submitted.clear()

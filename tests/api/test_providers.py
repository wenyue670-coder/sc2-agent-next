"""依赖容器（A6：服务定位器 → 显式注入）。

此前依赖是模块级全局 + `set_*` 函数：同一进程里的两个 app 共享状态（测试互相污染、
A 启动对局后 B 的 session 会变成 running），依赖关系也只能靠 grep 看出来。现在：

- `LiveProviders` 持有 run.py 注入的外部回调；
- `AppDeps` 组合它 + 每个 app 自己的 router/planning/ASR/session；
- `create_app(LiveProviders(...))` 拿到完全隔离的实例；
- 模块级 `app` 只为 `uvicorn api.app:app` 存在。
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from api.app import create_app
from api.providers import DEFAULT, LiveProviders

BASE_URL = "http://127.0.0.1:8000"


def _state(seq: int) -> dict[str, object]:
    return {"seq": seq, "running": True}


def _client(**providers: Any) -> TestClient:
    return TestClient(create_app(LiveProviders(**providers)), base_url=BASE_URL)


class _FakeGameService:
    """Enough of LiveGameService for /api/game/start: it only starts and reports."""

    def __init__(self) -> None:
        self.running = False

    def start_game(self, **kwargs: Any) -> bool:
        self.running = True
        return True

    def status(self) -> dict[str, Any]:
        return {"running": self.running}

    def stop_game(self) -> bool:
        self.running = False
        return True


def test_two_apps_with_different_providers_are_isolated() -> None:
    first = _client(live_state_provider=lambda: _state(1))
    second = _client(live_state_provider=lambda: _state(2))
    assert first.get("/api/state").json()["seq"] == 1
    assert second.get("/api/state").json()["seq"] == 2


def test_two_apps_do_not_share_session_state() -> None:
    """The verifier's probe: starting a game in app A must not move app B's session."""
    first = _client(live_game_service=_FakeGameService())
    second = _client()
    started = first.post("/api/game/start", json={"map_name": "auto", "game_seconds": 60})
    assert started.json()["ok"] is True
    assert started.json()["session"] == "running"
    assert second.get("/api/game/status").json()["session"] == "stopped"
    assert first.get("/api/game/status").json()["session"] == "running"


def test_create_app_without_arguments_uses_the_module_container() -> None:
    """uvicorn api.app:app 走默认容器（providers 引用仍是 DEFAULT）。"""
    client = TestClient(create_app(), base_url=BASE_URL)
    previous = DEFAULT.live_state_provider
    DEFAULT.live_state_provider = lambda: _state(99)
    try:
        assert client.get("/api/state").json()["seq"] == 99
    finally:
        DEFAULT.live_state_provider = previous


def test_the_app_has_no_module_level_state_or_setters() -> None:
    """守卫的守卫：set_* 服务定位器与 5 个模块级全局都不该回来。"""
    import pathlib
    import re

    source = pathlib.Path(__file__).resolve().parents[2] / "api" / "app.py"
    text = source.read_text(encoding="utf-8")
    leftovers = re.findall(r"^_[a-z_]*provider[a-z_]*\s*[:=]", text, flags=re.MULTILINE)
    assert leftovers == [], f"还有模块级 provider 全局：{leftovers}"
    assert not re.findall(r"^def set_", text, flags=re.MULTILINE), "set_* 服务定位器回来了"
    for name in ("_context", "_asr_client", "_last_tactic_strategy", "_plan_history", "_session_controller"):
        assert not re.search(rf"\\b{name}\\b", text), f"模块级全局 {name} 回来了"

"""跨站状态变更闸（006 P0-4）。

无请求体的 POST 是"简单请求"：浏览器不发预检，所以任何页面的 form 或 fetch(no-cors)
都能打中 /api/game/stop 与 /api/plan/rollback。这里断言伪造 Origin、非 JSON body、
非 loopback Host 一律 403，而同源调用照常通过。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from api import app

BASE_URL = "http://127.0.0.1:8000"
CLIENT = TestClient(app, base_url=BASE_URL)
SAME_ORIGIN = {"Origin": BASE_URL}
CROSS_ORIGIN = {"Origin": "http://evil.example"}
STATE_CHANGES = ("/api/game/stop", "/api/plan/rollback", "/api/shutdown")


def test_cross_origin_state_change_is_rejected() -> None:
    for path in STATE_CHANGES:
        res = CLIENT.post(path, json={}, headers=CROSS_ORIGIN)
        assert res.status_code == 403, (path, res.status_code, res.text)
        assert res.json()["ok"] is False


def test_bodyless_post_is_rejected() -> None:
    """没有 JSON body 就没有预检，这类请求必须挡住。"""
    res = CLIENT.post("/api/plan/rollback", headers=SAME_ORIGIN)
    assert res.status_code == 403
    assert "JSON" in res.json()["error"]


def test_form_encoded_post_is_rejected() -> None:
    res = CLIENT.post(
        "/api/game/stop",
        content="a=1",
        headers={**SAME_ORIGIN, "Content-Type": "application/x-www-form-urlencoded"},
    )
    assert res.status_code == 403


def test_null_origin_is_rejected() -> None:
    """沙箱 iframe 会发 Origin: null——同样不是本机驾驶舱。"""
    res = CLIENT.post("/api/plan/rollback", json={}, headers={"Origin": "null"})
    assert res.status_code == 403


def test_non_loopback_host_is_rejected() -> None:
    """没有 Origin 时退回 Host 白名单，顺带挡住 DNS rebinding。"""
    client = TestClient(app, base_url="http://evil.example")
    res = client.post("/api/plan/rollback", json={})
    assert res.status_code == 403
    assert "host" in res.json()["error"]


def test_same_origin_json_post_passes_the_guard() -> None:
    res = CLIENT.post("/api/plan/rollback", json={}, headers=SAME_ORIGIN)
    assert res.status_code == 200


def test_localhost_origin_passes_the_guard() -> None:
    client = TestClient(app, base_url="http://localhost:8000")
    res = client.post("/api/plan/rollback", json={}, headers={"Origin": "http://localhost:8000"})
    assert res.status_code == 200


def test_security_headers_are_present() -> None:
    """CSP 让注入的脚本即使进了 DOM 也执行不了（006 P0-5 的第二道）。"""
    res = CLIENT.get("/api/health")
    csp = res.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert res.headers.get("x-content-type-options") == "nosniff"


def test_read_only_requests_are_not_blocked() -> None:
    """闸只拦状态变更：跨站页面能读到什么不是这次要解决的问题。"""
    assert CLIENT.get("/api/health", headers=CROSS_ORIGIN).status_code == 200
    assert CLIENT.get("/", headers=CROSS_ORIGIN).status_code == 200

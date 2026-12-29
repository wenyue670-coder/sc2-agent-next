"""Exercise both entry points and native stream isolation without launching SC2."""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.app import create_app
from browser.command_runtime.stream import HEADER, Camera, Mailbox, install_routes


def test_command_center_and_classic_cockpit() -> None:
    client = TestClient(create_app())
    for url in ["/", "/setup", "/hud", "/static/command/index.html"]:
        response = client.get(url)
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
    for asset in ["app.js", "terrain.js", "base.css", "live.css", "decision-time.js", "native.js"]:
        assert client.get("/static/command/" + asset).status_code == 200
    assert client.get("/static/command/sample.json").status_code == 404


def test_native_view_uses_current_session_and_complete_frames() -> None:
    box = Mailbox()
    service = SimpleNamespace(session_id="first", running=True)
    app = FastAPI()
    install_routes(app, service, box)
    client = TestClient(app)
    frame = "/api/native/frame"
    headers = {"X-SC2-Session": "first"}
    plane = SimpleNamespace(data=b"abcdef", bits_per_pixel=24, size=SimpleNamespace(x=2, y=1))
    obs = SimpleNamespace(render_data=SimpleNamespace(map=plane, minimap=plane), game_loop=40)
    assert client.get(frame, headers=headers).status_code == 204
    box.publish(b"first", 1, obs)
    assert client.get(frame).status_code == 204
    response = client.get(frame, headers=headers)
    assert response.content == HEADER.pack(1, 40, 2, 1, 2, 1) + plane.data * 2
    assert response.headers["cache-control"] == "no-store"
    assert client.get(frame + "?since=1", headers=headers).status_code == 204
    assert box.read("first", camera=Camera(x=2, y=0)) is None
    assert box.read("first", camera=Camera(x=1, y=0)) is True
    assert box.publish(b"first", 2, obs) == (1, 0)
    assert box.publish(b"first", 3, obs) is None
    plane.data = b"bad"
    box.publish(b"first", 4, obs)
    assert box.read("first", since=3) is None
    service.session_id = "second"
    assert client.get(frame, headers=headers).status_code == 204
    assert client.get(frame, headers={"X-SC2-Session": "second"}).status_code == 204

"""Explicit retreat has a physical effect; ordinary strategy detach does not."""

from dataclasses import replace
from types import SimpleNamespace

from api.app import CommandRequest, create_app
from api.providers import LiveProviders
from game import Point2
from tests.core.test_audit_pending import feed, pipeline
from tests.support.repair_fixtures import building, state, unit


def test_retreat_command_sends_home_move_and_respects_existing_user_lease():
    world = state(t=1, units=[unit("army"), unit("manual")], buildings=[building("h", "terran/command_center")])
    p, port = pipeline(world)
    p.pool.user_takeover("manual")
    result = p.runtime_handler({"op": "macro_command", "command": "retreat"})
    assert result["ok"]
    assert port.submitted[-1].kind == "move"
    assert port.submitted[-1].unit_refs == ("army",)
    assert port.submitted[-1].target == Point2(12.5, 12.5)
    assert "army" in p.pool.user_leased


def test_missing_home_location_is_reported_instead_of_false_success():
    p, port = pipeline(state(t=1, units=[unit("army")]))
    result = p.runtime_handler({"op": "macro_command", "command": "retreat"})
    assert not result["ok"] and result["error"]
    assert not port.submitted


def test_retreat_from_detached_group_returns_idle_units_to_free_pool():
    world = state(t=1, units=[unit("army")], buildings=[building("h", "terran/command_center")])
    p, _ = pipeline(world)
    p.groups.create_group("g", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, list(world.units))
    assert p.runtime_handler({"op": "macro_command", "command": "retreat", "group_id": "g"})["ok"]
    assert "army" in p.pool.user_leased
    assert "army" not in p._takeover.origins()
    moving = replace(world, units=(unit("army", orders=({"ability": "MOVE"},)),))
    feed(p, moving, 20)
    assert "army" in p.pool.user_leased
    feed(p, world, 21)
    feed(p, world, 30)
    assert "army" in p.pool.free and "army" not in p.pool.user_leased


def test_retreat_route_requests_physical_move_but_plain_detach_does_not():
    commands, patches = [], []

    def apply(patch):
        patches.append(patch)
        return SimpleNamespace(ok=True, errors=[])

    def runtime(payload):
        commands.append(payload)
        return {"ok": True, "message": "已发送回城指令"}

    app = create_app(LiveProviders(flow_editor=SimpleNamespace(apply_patch=apply), runtime_command_handler=runtime))
    command = next(route.endpoint for route in app.routes if getattr(route, "path", None) == "/api/command")
    result = command(CommandRequest(message="撤退"))
    assert result["ok"] and result["reply"] == "已发送回城指令"
    assert commands == [{"op": "macro_command", "command": "retreat", "group_id": "main_group"}]
    assert patches[0]["op"] == "detach_strategy"
    commands.clear()
    patch_route = next(route.endpoint for route in app.routes if getattr(route, "path", None) == "/api/flow/patch")
    from api.schemas import FlowPatchRequest

    patch_route(FlowPatchRequest(op="detach_strategy", instance_id="main"))
    assert not commands

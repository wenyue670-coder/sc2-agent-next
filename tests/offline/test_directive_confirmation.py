"""Human approval over both pipeline and service boundaries. Only recorded states."""

from __future__ import annotations

import time
from contextlib import contextmanager
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from api import create_app
from core.directive_coordinator import translate
from core.live_pipeline import LivePipelineConfig
from core.service_commands import handle_command
from game.events import GameEvent, Intent
from planning.decision_context import ContextError
from planning.directive_conditions import validate_open
from tests.offline.test_semantic_preview import observe, post, setup
from tests.support.repair_fixtures import raw, state, unit


@contextmanager
def cockpit(*answers, enabled=True, intercept=None, opening=True):
    p, model, deps = setup(*answers, opening=opening)
    sent = []
    if enabled:
        p.config.directive_confirm = True

        def submit(packet):
            sent.append(packet)
            if intercept:
                intercept(p, packet)
            return handle_command(p, "directive_commit", deepcopy(packet))

        deps.directive_commit_handler = submit
    with TestClient(create_app(deps, llm_client=model), base_url="http://127.0.0.1:8000") as client:
        yield client, p, sent


def route(c, p, text="甲我来", turn=1, **kw):
    row = post(c, p, text, url="route", turn=turn, **kw).json()
    end = time.monotonic() + 6
    while row.get("phase") in ("waiting", "provisional", "partial"):
        assert time.monotonic() < end
        time.sleep(0.005)
        row = c.post(
            "/api/directives/poll",
            json={"ticket": row["ticket"], "turn": turn},
            headers={"X-SC2-Session": p.control.session_id, "X-SC2-Request": "poll"},
        ).json()
    assert row.get("phase") == "final", row
    return row


def confirm(c, p, row, *, key="commit", sid=None, **change):
    payload = {"draft_id": row["draft_id"], "turn": row["source_turn"], "selected": row["selected"], **change}
    return c.post(
        "/api/directives/confirm",
        json=payload,
        headers={"X-SC2-Session": sid or p.control.session_id, "X-SC2-Request": key},
    )


def test_opt_in_and_preview_only():
    cfg = LivePipelineConfig()
    assert not (cfg.directive_confirm or cfg.directive_shadow or cfg.execution_receipts)
    with cockpit(enabled=False) as (c, p, sent):
        row = route(c, p)
        assert not row.get("can_confirm")
        assert not any(e.path == "/api/directives/confirm" for e in c.app.routes)
        assert not handle_command(p, "directive_commit", {"draft": row})["ok"]
        assert not sent and not p.port.submitted and p.directive_permit is None


def test_only_reviewed_reference_can_commit_and_never_twice():
    with cockpit() as (c, p, sent):
        row = route(c, p)
        assert row["can_confirm"] and not row["memory_write"] and not row["can_dispatch"]
        before = p.control.directives.store.version
        assert confirm(c, p, row, sid="other").status_code == 409
        assert confirm(c, p, row, key="").status_code == 409
        assert confirm(c, p, row, key="fake", operations=[["take", "乙"]]).status_code == 422
        assert confirm(c, p, row, key="selection", selected=["u"]).status_code == 409
        assert confirm(c, p, row, key="draft", draft_id="0" * 32).status_code == 409
        assert not sent
        row["operations"] = [["take", "乙"]]
        result = confirm(c, p, row)
        assert result.status_code == 200, result.text
        assert result.json()["memory_write"] and not result.json()["orders_submitted"]
        assert result.json()["assignments"]["human"] == ["甲"]
        assert p.control.directives.store.version == before + 1
        assert confirm(c, p, row).json() == result.json()
        assert confirm(c, p, row, key="again").status_code == 409
        assert not handle_command(p, "directive_commit", sent[0])["ok"]
        assert p.state_provider()["directive_shadow"]["human"] == ["甲"]
        assert len(sent) == 1 and not p.port.submitted


def test_local_preview_failure_does_not_blame_model_or_log_player_text(monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError("sensitive detail")

    with cockpit() as (c, p, sent):
        monkeypatch.setattr("api.directives.interpret", broken)
        result = route(c, p)
        assert result["status"] == "clarify" and not result.get("draft_id")
        assert "模型暂时不可用" not in str(result)
        assert "sensitive detail" not in str(result) + caplog.text
        assert "Directive preview failed (direct): RuntimeError" in caplog.text
        assert not sent and not p.port.submitted


def test_old_turn_and_discard_are_not_executable():
    with cockpit() as (c, p, sent):
        first = route(c, p)
        second = route(c, p, text="乙我来", turn=2)
        assert confirm(c, p, first, key="old").status_code == 409
        c.post(
            "/api/directives/discard",
            json={"turn": 2},
            headers={"X-SC2-Session": p.control.session_id, "X-SC2-Request": "cancel"},
        ).raise_for_status()
        assert confirm(c, p, second).status_code == 409
        assert not sent and not p.port.submitted


@pytest.mark.parametrize("problem", ["game", "expired", "revision", "clock", "receipt", "disabled"])
def test_recheck_in_game_process(problem):
    def changed(p, packet):
        if problem == "game":
            p.control.session_id = "other"
        if problem == "clock":
            observe(p, 51)
        if problem == "revision":
            p.control.revision += 1
        if problem == "receipt":
            p.control.receipts.fault = "lost"
        if problem == "disabled":
            p.config.directive_confirm = False
        if problem == "expired":
            from dataclasses import replace

            packet["draft"] = replace(packet["draft"], created=time.monotonic() - 40)

    with cockpit(intercept=changed) as (c, p, sent):
        resp = confirm(c, p, route(c, p))
        assert resp.status_code == 409, resp.text
        assert len(sent) == 1 and not p.port.submitted
        assert not p.control.directives.store.human and p.directive_permit is None


def test_opening_and_selected_takeover_roundtrip():
    with cockpit([["open", "经"]], opening=False) as (c, p, sent):
        row = route(c, p, "这盘我想攀科技树的，先把挣钱那摊子铺开。")
        assert confirm(c, p, row).json()["ok"]
        assert p.control.directives.store.goal.plan == {"运营": "采"}
        assert p.state_provider()["directive_shadow"]["opening"]["text"] == row["original"]
        assert not p.port.submitted
    with cockpit([["take", "选中"]], [["give", "选中"]]) as (c, p, sent):
        res = confirm(c, p, route(c, p, "刚框的这个我来操作。", selected=["u"]))
        assert res.json()["ok"], res.text
        assert p.control.directives.store.personal == {"u"}
        assert p.directive_permit is not None
        res = confirm(c, p, route(c, p, "刚才选中的兵还给你。", turn=2, selected=["u"]), key="give")
        assert res.json()["ok"] and not p.control.directives.store.personal
        assert not p.port.submitted


def test_selected_takeover_survives_missing_frames_until_explicit_handback():
    with cockpit([["take", "选中"]], [["give", "选中"]]) as (c, p, sent):
        row = route(c, p, "刚框的这个我来操作。", selected=["u"])
        assert confirm(c, p, row).json()["ok"]
        store = p.control.directives.store
        gate = p.directive_permit
        move = Intent(kind="move", unit_refs=("u", "v"))

        def permitted():
            allowed = gate.filter(p, p._last_enriched, [move], observed=True)
            return [i.unit_refs for i in allowed]

        assert permitted() == [("v",)]
        for t in (2, 3):
            p.on_raw_state(raw(state(t=t, units=[unit("v"), unit("enemy", owner=1)])))
            assert store.personal == {"u"}
            assert not store.view().get("individual")
            if t == 2:
                version = store.version
            else:
                assert store.version == version
        observe(p, 4)
        assert permitted() == [("v",)]
        assert store.view()["individual"] == ["u"]
        assert store.version > version
        assert len(sent) == 1
        row = route(c, p, "刚才选中的兵还给你。", turn=2, selected=["u"])
        assert confirm(c, p, row, key="give").json()["ok"]
        assert permitted() == [("u", "v")]


def test_takeover_filters_the_first_returning_frame_before_publication(monkeypatch):
    with cockpit([["take", "选中"]]) as (c, p, sent):
        row = route(c, p, "刚框的这个我来操作。", selected=["u"])
        assert confirm(c, p, row).json()["ok"]
        p.on_raw_state(raw(state(t=2, units=[unit("v")])))
        p.port.clear()
        orders = [Intent(kind="attack"), Intent(kind="move", unit_refs=("u", "v"))]
        monkeypatch.setattr("core.live_pipeline.coordinate", lambda *_: orders)
        observe(p, 3)
        assert [(i.kind, i.unit_refs) for i in p.port.submitted] == [("move", ("v",))]
        assert p.state_provider()["directive_shadow"]["individual"] == ["u"]


def test_only_confirmed_friendly_death_retires_a_missing_claim(monkeypatch):
    with cockpit([["take", "选中"]]) as (c, p, sent):
        row = route(c, p, "刚框的这个我来操作。", selected=["u"])
        assert confirm(c, p, row).json()["ok"]
        store = p.control.directives.store
        events = []
        monkeypatch.setattr(type(p.port), "consume_events", lambda self: list(events))
        for t, owner, at in [(2, 1, 2), (3, 0, 1), (4, 0, 4)]:
            events[:] = [GameEvent(t, 0, at, "unit_died", {"owner": owner, "unit_ref": "u"})]
            p.on_raw_state(raw(state(t=t, units=[unit("v")])))
            assert store.personal == ({"u"} if t < 4 else set())
        assert not p.control.directives.fault


def test_absent_claim_does_not_cross_sessions():
    with cockpit([["take", "选中"]]) as (c, p, sent):
        row = route(c, p, "刚框的这个我来操作。", selected=["u"])
        assert confirm(c, p, row).json()["ok"]
        p.on_raw_state(raw(state(t=2, units=[unit("v")])))
        assert p.control.directives.store.personal == {"u"}
        p.control.session_id = "next-match"
        observe(p, 3)
        assert not p.control.directives.store.personal
        assert not p.control.directives.store.view().get("individual")


def test_unverifiable_side_task_is_not_promoted():
    text = "发展经济，有空就去侦察。"
    op = ["open", "经侦", "机|侦|有空就"]
    assert validate_open(op, text)["terms"] == [{"flag": "机", "goal": "侦", "word": "有空就"}]

    def apply(item):
        translate(dict(status="review", draft_id="x", phase="final", issues=[], operations=[item], original=text), 1)

    with pytest.raises(ContextError):
        apply(op)
    with pytest.raises(ContextError):
        apply(op[:2])
    with pytest.raises(ContextError):
        validate_open(["open", "经侦", "机|压|有空就"], text)


def _fixture_port(config, sink):
    from tests.core.test_game_service import FakePort

    return FakePort(sink, frames=100, delay=0.08)


def test_confirmation_survives_resident_queue_and_publishes_on_next_frame():
    """Drive the same parent/child handoff as --service with a fixed fake data source."""
    from types import SimpleNamespace

    from api import LiveProviders
    from core.game_service import LiveGameService
    from tests.core.test_game_service import _require_process_queues
    from tests.offline.test_semantic_preview import Model

    _require_process_queues()
    service = LiveGameService(
        base_config=LivePipelineConfig(
            race="terran", execution_receipts=True, directive_shadow=True, directive_confirm=True
        ).model_dump(),
        port_factory=_fixture_port,
        command_timeout=8,
    )
    deps = LiveProviders(
        live_state_provider=service.state_payload,
        live_game_service=service,
        directive_commit_handler=lambda packet: service.call("directive_commit", packet),
    )
    assert service.start_game(map_name="fixture")
    try:
        limit = time.monotonic() + 30
        while not service.state_payload():
            assert time.monotonic() < limit and not service.status()["finished"], service.status()
            time.sleep(0.03)
        p = SimpleNamespace(control=SimpleNamespace(session_id=service.session_id))
        with TestClient(
            create_app(deps, llm_client=Model([["open", "经"]])), base_url="http://127.0.0.1:8000"
        ) as client:
            row = route(client, p, "这盘我想攀科技树的，先把挣钱那摊子铺开。")
            assert row["can_confirm"], row
            result = confirm(client, p, row)
            assert result.status_code == 200, result.text
            assert result.json()["memory_write"] and not result.json()["orders_submitted"]
            while True:
                snapshot = service.state_payload()["directive_shadow"]
                if snapshot.get("version") == result.json()["version"]:
                    break
                assert time.monotonic() < limit and not service.status()["finished"], snapshot
                time.sleep(0.03)
            assert snapshot["session_id"] == service.session_id
            assert snapshot["opening"]["text"] == row["original"]
            assert snapshot["live"] == {"运营": "采"}
    finally:
        service.stop_game()


def test_check_consumes_the_preview_without_approving_it():
    with cockpit() as (c, p, sent):
        row = route(c, p)
        checked = c.post(
            "/api/directives/check",
            json={"turn": 2, "draft_id": row["draft_id"], "selected": []},
            headers={"X-SC2-Session": p.control.session_id, "X-SC2-Request": "check"},
        ).json()
        assert checked["status"] == "checked" and not checked.get("can_confirm")
        assert not checked["draft_id"] and not checked["memory_write"]
        assert confirm(c, p, row).status_code == 409
        assert not sent and not p.port.submitted

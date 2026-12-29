"""P2 never writes, even when a model is certain, a player says yes or a reply arrives late."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from agent.directive_parser import BASE_SYSTEM, SYSTEM, interpret
from api import LiveProviders, create_app
from api.directives import PreviewBook, PreviewInput
from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2
from planning.decision_context import ContextError
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import raw, state, unit


class Model:
    def __init__(self, *args):
        self.answers = list(args)
        self.calls = []

    def complete_directive(self, prompt, system):
        self.calls.append((json.loads(prompt)[0], system))
        r = self.answers.pop(0)
        if isinstance(r, Exception):
            raise r
        if callable(r):
            r = r()
        return r if isinstance(r, str) else json.dumps([[1, *r]], ensure_ascii=False)


def observe(p, t=1):
    p.on_raw_state(raw(state(t=t, units=[unit("u"), unit("v"), unit("enemy", owner=1)])))


def commit(p, cmd, **fields):
    s = p.control.directives.store
    assert p.record_directive(
        dict(
            session_id=s.session_id,
            basis=s.version,
            confirmed=True,
            event_id=f"p{s.version}",
            payload=dict(cmd=cmd, **fields),
        )
    )["ok"]


def setup(*answers, opening=True):
    p = LivePipeline(LivePipelineConfig(directive_shadow=True, execution_receipts=True), port=RecordingPort())
    if opening:
        commit(p, "save", name="磐石", plan={"甲": "探", "乙": "工", "主": "家"})
        commit(p, "save", name="雷鸣", plan={"甲": "压", "乙": "家", "主": "探"})
        commit(p, "run", name="磐石")
    observe(p)
    p.port.clear()
    model = Model(*answers)
    providers = LiveProviders(
        live_state_provider=p.state_provider, runtime_command_handler=p.runtime_handler, flow_editor=p
    )
    return p, model, providers


def post(c, p, message, turn=1, *, key=None, url="preview", **extra):
    return c.post(
        "/api/directives/" + url,
        json=dict(message=message, turn=turn, **extra),
        headers={"X-SC2-Session": p.control.session_id, "X-SC2-Request": key or f"k{turn}"},
    )


def test_opening_goal_is_only_previewed_and_confirmation_cannot_write():
    p, m, deps = setup([["open", "经侦", "没看清别上"]], [["confirm"]], opening=False)
    s = p.control.directives.store
    before = s.snapshot(full=True)
    with TestClient(create_app(deps, llm_client=m), base_url="http://127.0.0.1:8000") as c:
        r = post(c, p, "先稳经济，视野别断，没看清别上。").json()
        assert r["status"] == "review" and r["constraints"] == ["没看清别上"] and r["draft_id"]
        a = post(c, p, "好，按这个来", 2, url="revise", draft_id=r["draft_id"]).json()
        assert a["status"] == "acknowledged" and a["acknowledges"] == r["draft_id"]
        assert not a["can_dispatch"] and not a["memory_write"] and not a["draft_id"]
        assert a["constraints"] == r["constraints"] and not a["selected"]
        assert not any(route.path == "/api/directives/apply" for route in c.app.routes)
    assert m.calls[0][1] == SYSTEM and SYSTEM.startswith(BASE_SYSTEM)
    assert s.snapshot(full=True) == before and not p.port.submitted and s.opening is None


def test_implicit_acknowledgement_without_current_draft_never_selects_last_plan():
    p, m, d = setup([["run", "雷鸣"]], [["abort"]], [["confirm"]])
    with TestClient(create_app(d, llm_client=m), base_url="http://127.0.0.1:8000") as c:
        first = post(c, p, "切雷鸣").json()["draft_id"]
        assert post(c, p, "算了别切", 2, draft_id=first, url="revise").json()["status"] == "withdrawn"
        assert post(c, p, "就这个", 3, draft_id=first, url="revise").status_code == 409
        assert post(c, p, "行", 4).json()["status"] == "clarify"
    assert len(m.calls) == 3 and not p.port.submitted and p.control.directives.store.goal.name == "磐石"


def test_same_key_cached_but_conflicts_and_stale_turn_blocked():
    p, m, d = setup([["take", "甲"]])
    with TestClient(create_app(d, llm_client=m), base_url="http://127.0.0.1:8000") as c:
        r = post(c, p, "接管甲").json()
        assert post(c, p, "接管甲").json()["draft_id"] == r["draft_id"]
        assert post(c, p, "改成乙").status_code == 409
        assert post(c, p, "接管甲", key="another").status_code == 409
        commit(p, "take", team="乙")
        assert post(c, p, "接管甲").status_code == 409
    assert len(m.calls) == 1 and p.control.directives.store.human == {"乙"}


@pytest.mark.parametrize("patch", [{}, {"X-SC2-Session": "invalid", "X-SC2-Request": "r"}, {"X-SC2-Request": "r"}])
def test_session_request_both_required(patch):
    p, m, d = setup()
    headers = patch or {"X-SC2-Session": p.control.session_id}
    with TestClient(create_app(d, llm_client=m), base_url="http://127.0.0.1:8000") as c:
        r = c.post("/api/directives/preview", json={"message": "别换", "turn": 1}, headers=headers)
        assert r.status_code == 409 and not m.calls


@pytest.mark.parametrize(
    "malformed",
    [
        "",
        "[[1]]",
        '[[true,["abort"]]]',
        "ok",
        "[[1,{}]]",
        '[ [1,["edit","甲","攻"]] ]',
        '[[1,["apply","雷鸣"]]]',
        '[[1,["run","雷鸣"],["abort"]]]',
        '[ [1, ["take","甲"]], [1, ["take","乙"]] ]',
        TimeoutError("secret"),
    ],
)
def test_fail_closed_on_malformed_or_timeout(malformed):
    p, m, d = setup(malformed)
    r = PreviewBook(d, m).preview(p.control.session_id, "k", PreviewInput(message="切雷鸣", turn=1))
    assert r["status"] == "clarify" and not r["draft_id"] and "secret" not in str(r)
    assert p.control.directives.store.goal.name == "磐石" and not p.port.submitted


@pytest.mark.parametrize(
    ("text", "op"),
    [
        ("只让我带框起来的两个", ["take", "甲"]),
        ("接管他们", ["take", "选中"]),
        ("等我通知才切雷鸣", ["run", "雷鸣"]),
        ("这波让甲守家", ["edit", "甲", "家"]),
        ("甲回防20秒", ["temp", "甲", "家", "30秒"]),
        ("切雷鸣，后悔了还是别切了", ["run", "雷鸣"]),
        ("立刻切到飞鹰", ["run", "飞鹰"]),
        ("甲回来", ["give", "甲"]),
        ("先用雷鸣", ["later", "雷鸣", "明天"]),
        ("继续", ["confirm"]),
    ],
)
def test_context_and_authority_checks_downgrade_bad_candidates(text, op):
    r = interpret(dict(say=text, current="磐石", plans=["磐石", "雷鸣"], roles={"甲": "工"}), [op])
    assert r["status"] == "clarify" and not r["can_dispatch"]


def test_selected_units_exact_subset_is_local_and_cannot_widen_scope():
    p, m, d = setup([["take", "选中"]], [["take", "甲"]])
    with TestClient(create_app(d, llm_client=m), base_url="http://127.0.0.1:8000") as c:
        r = post(c, p, "这些我来", selected=["u"]).json()
        assert r["status"] == "review" and r["selected"] == ["u"] and r["scope"] == ["选中"]
        assert post(c, p, "这些我来", 2, selected=["u"]).json()["status"] == "clarify"
        for j, bad in enumerate([["enemy"], ["u", "u"], ["missing"]], 3):
            assert post(c, p, "接管", j, selected=bad).status_code == 409
    assert len(m.calls) == 2 and m.calls[0][0]["selected"] == 1
    assert '"u"' not in json.dumps(m.calls[0][0]) and p.control.session_id not in json.dumps(m.calls[0][0])
    assert not p.pool.user_leased and not p.port.submitted


def test_late_model_cannot_replace_newer_withdrawal():
    entered = Event()
    release = Event()

    def late():
        entered.set()
        assert release.wait(5)
        return [["run", "雷鸣"]]

    p, m, d = setup(late, [["abort"]])
    book = PreviewBook(d, m)
    sid = p.control.session_id
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut = pool.submit(book.preview, sid, "1", PreviewInput(turn=1, message="切雷鸣"))
        assert entered.wait(3)
        try:
            assert book.preview(sid, "2", PreviewInput(turn=2, message="撤回"))["status"] == "withdrawn"
        finally:
            release.set()
        with pytest.raises(ContextError):
            fut.result(timeout=4)
    assert book.latest.result["status"] == "withdrawn" and p.control.directives.store.goal.name == "磐石"


@pytest.mark.parametrize(
    "event", ["wall", "game", "reverse", "session", "ownership", "end", "fake", "revision", "alarm"]
)
def test_observation_changes_before_reply(event):
    p, m, deps = setup()
    commit(p, "bind", team="甲", refs=["u"])
    clock = [5.0]
    book = PreviewBook(deps, m, clock=lambda: clock[0])

    def during():
        if event == "wall":
            clock[0] += 35
        if event == "game":
            observe(p, 50)
        if event == "reverse":
            observe(p, 0)
        if event == "session":
            p.control.session_id = "swap"
            observe(p, 2)
        if event == "ownership":
            p.submit_direct_command(["u"], "move", Point2(30, 30))
        if event == "end":
            p.port.last_result = "Victory"
            observe(p, 2)
        if event == "fake":
            p.latest_state["source"] = "fake"
        if event == "revision":
            p.latest_state["control_revision"] += 1
        if event == "alarm":
            s = p.control.directives.store
            p.record_directive(
                dict(
                    confirmed=True,
                    source="observation",
                    session_id=s.session_id,
                    event_id="alarm",
                    basis=s.version,
                    payload={"cmd": "start"},
                )
            )
        return [["run", "雷鸣"]]

    m.answers.append(during)
    with pytest.raises(ContextError):
        book.preview(p.control.session_id, "1", PreviewInput(turn=1, message="换雷鸣"))
    assert book.latest.result is None


def test_changing_frames_alone_does_not_invalidate_future_choice():
    def advance():
        observe(p, 2)
        return [["later", "雷鸣", "等二矿建好"]]

    p, m, d = setup(advance, [["defer", "雷鸣", "等我再说"]])
    book = PreviewBook(d, m)
    sid = p.control.session_id
    chosen = book.preview(sid, "1", PreviewInput(turn=1, message="定雷鸣，等二矿建好再切"))
    unsure = book.preview(sid, "2", PreviewInput(turn=2, message="等我再说，雷鸣还没确定"))
    assert chosen["status"] == "scheduled_preview" and not chosen["draft_id"]
    assert unsure["status"] == "deferred" and not unsure["draft_id"]
    assert not p.port.submitted and p.control.directives.store.goal.name == "磐石"


def test_legacy_task_and_speech_history_untouched_even_if_user_injects_fields():
    p, m, deps = setup([["temp", "甲", "矿", "20秒"]])
    with TestClient(create_app(deps, llm_client=m), base_url="http://127.0.0.1:8000") as c:
        before = p.control.directives.store.snapshot(full=True)
        assert post(c, p, "切换", confirmed=True).status_code == 422
        result = post(c, p, "甲守二矿20秒", turn=2).json()
        assert result["constraints"] == ["20秒"] and result["preserve"] == ["乙", "主"]
        assert p.control.directives.store.snapshot(full=True) == before
        assert not p.port.submitted and not p.control.plans and not p.pool.user_leased


def test_plan_preview_compares_the_real_saved_assignments_and_preserves_hand_control():
    p, m, d = setup([["run", "雷鸣"]], [["confirm"]])
    commit(p, "take", team="甲")
    snapshot = p.control.directives.store.snapshot(full=True)
    sid = p.control.session_id
    book = PreviewBook(d, m)
    r = book.preview(sid, "a", PreviewInput(turn=1, message="改雷鸣"))
    assert "甲　玩家接管继续有效" in r["effects"] and "乙　保护工人 → 守主矿" in r["effects"]
    assert "甲　侦察 → 主动施压" in r["effects"] and "catalog" not in m.calls[0][0]
    reply = book.preview(sid, "b", PreviewInput(turn=2, message="确认", draft_id=r["draft_id"]))
    assert reply["effects"] == r["effects"] and p.control.directives.store.snapshot(full=True) == snapshot


def test_followup_response_cannot_extend_a_temporary_task_by_echoing_its_deadline():
    p, m, d = setup([["temp", "甲", "矿", "20秒"]], [["temp", "甲", "矿", "20秒"]])
    book = PreviewBook(d, m)
    sid = p.control.session_id
    first = book.preview(sid, "a", PreviewInput(turn=1, message="甲去守二矿20秒"))
    assert first["status"] == "review" and "侦察" in first["effects"][0]
    follow = book.preview(sid, "b", PreviewInput(turn=2, message="行", draft_id=first["draft_id"]))
    assert follow["status"] == "clarify" and follow["draft_id"] is None and not p.control.directives.store.insertions


def test_keyed_replay_keeps_original_deadline_and_is_rejected_after_expiry():
    p, m, d = setup([["run", "雷鸣"]])
    now = [1.0]
    book = PreviewBook(d, m, clock=lambda: now[0])
    sid = p.control.session_id
    msg = PreviewInput(turn=1, message="以后用雷鸣")
    first = book.preview(sid, "req", msg)
    now[0] += 20
    second = book.preview(sid, "req", msg)
    assert second["remaining_ms"] == first["remaining_ms"] - 20000
    now[0] += 15
    with pytest.raises(ContextError):
        book.preview(sid, "req", msg)
    assert len(m.calls) == 1


def test_absent_model_never_falls_through_to_command_parser():
    p, _, d = setup()
    snap = p.control.directives.store.snapshot(full=True)
    r = PreviewBook(d, None).preview(p.control.session_id, "r", PreviewInput(turn=1, message="马上攻击"))
    assert r["status"] == "clarify" and not p.port.submitted and p.control.directives.store.snapshot(full=True) == snap


def test_local_check_has_no_model_call_and_no_new_expiry_or_authorized_payload():
    p, m, d = setup([["temp", "甲", "矿", "20秒"]])
    s = p.control.directives.store
    before = s.snapshot(full=True)
    with TestClient(create_app(d, llm_client=m), base_url="http://127.0.0.1:8000") as client:
        draft = post(client, p, "甲守二矿20秒").json()
        headers = {"X-SC2-Session": s.session_id, "X-SC2-Request": "check"}
        payload = dict(draft_id=draft["draft_id"], turn=2, selected=[])
        path = "/api/directives/check"
        assert client.post(path, json={**payload, "message": "另换雷鸣"}, headers=headers).status_code == 422
        assert client.post(path, json={**payload, "selected": ["u"]}, headers=headers).status_code == 409
        assert client.post(path, json={**payload, "draft_id": "stranger"}, headers=headers).status_code == 409
        observe(p, 3)
        result = client.post(path, json=payload, headers=headers).json()
        assert result["status"] == "checked" and result["checked_id"] == draft["draft_id"]
        assert result["draft_id"] is None and not result["memory_write"] and not result["can_dispatch"]
        assert result["remaining_ms"] <= draft["remaining_ms"]
        for key in ("source_seq", "expires_at", "summary", "constraints", "operations", "scope", "effects", "original"):
            assert result[key] == draft[key]
        assert client.post(path, json=payload, headers=headers).json()["status"] == "checked"
        assert post(client, p, "再确认", 3, draft_id=draft["draft_id"]).status_code == 409
    after = s.snapshot(full=True)
    assert all(before[k] == after[k] for k in ("opening", "version", "human", "tasks", "long", "debrief"))
    assert len(m.calls) == 1 and not p.port.submitted and not s.insertions


def test_confirmation_cannot_outlive_the_original_draft_during_inference():
    now = [1.0]

    def late():
        now[0] += 4
        return [["confirm"]]

    p, m, d = setup([["run", "雷鸣"]], late)
    book = PreviewBook(d, m, clock=lambda: now[0])
    sid = p.control.session_id
    first = book.preview(sid, "a", PreviewInput(turn=1, message="切雷鸣"))
    now[0] += 32
    with pytest.raises(ContextError):
        book.preview(sid, "b", PreviewInput(turn=2, message="好", draft_id=first["draft_id"]))
    assert p.control.directives.store.goal.name == "磐石"

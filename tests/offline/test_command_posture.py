"""Real endpoints, stale revisions, evidence validation and observed changes to the unit pipeline."""

import pytest
from fastapi.testclient import TestClient

from agent.mission_planner import propose
from api import LiveProviders, create_app
from planning.command import parse
from runtime.command_posture import current
from tests.core.test_sustain_cycle import feed, pipeline, rally
from tests.runtime.test_adaptive_battle import decide, runtime, soldier
from tests.runtime.test_field_ops import dispatch, prepared
from tests.runtime.test_reinforcement_rendezvous import call, tick
from tools.llm_match import GOALS


class Model:
    def __init__(self, text):
        self.text = text
        self.queries = []

    def complete(self, text):
        self.queries.append(text)
        if isinstance(self.text, Exception):
            raise self.text
        return self.text


def scene(text="MASS FOG"):
    p, port = pipeline(adaptive=True)
    feed(p, port, 1, 0)
    feed(p, port, 125, 4, pos=rally(p))
    model = Model(text)
    c = TestClient(
        create_app(
            LiveProviders(
                live_state_provider=p.state_provider, runtime_command_handler=p.runtime_handler, flow_editor=p
            ),
            llm_client=model,
        ),
        base_url="http://127.0.0.1:8000",
    )
    c.headers["X-SC2-Session"] = p.control.session_id
    port.clear()
    return c, p, port, model


def ask(c):
    return c.post("/api/posture/preview", json={}).json()


def apply(c, preview):
    return c.post("/api/posture/apply", json={"ticket": preview["ticket"]}).json()


def test_change_wave_once_and_witness_actual_attack():
    c, p, port, model = scene()
    d = ask(c)
    assert d["choice"] == "MASS" and d["status"] == "preview"
    assert not port.submitted and p.control.session_id not in model.queries[0]
    assert "战斗单位共4" in model.queries[0] and "MASS" in model.queries[0]
    assert c.post("/api/posture/apply", json={"ticket": d["ticket"], "choice": "LINK"}).status_code == 422
    assert apply(c, d)["status"] == "armed" and not apply(c, d)["ok"]
    assert not ask(c)["ok"] and len(model.queries) == 1
    s, _ = feed(p, port, 152, 8, pos=rally(p))
    assert s.active_step_id == "regroup"
    assert p.latest_state["command_board"]["active"]["effect"]["before"] == 8
    feed(p, port, 185, 16, pos=rally(p))
    _, actions = feed(p, port, 186, 16, pos=rally(p))
    assert len(next(i.unit_refs for i in actions if i.kind == "attack")) == 16
    assert not s.variables.get("_command_posture")


@pytest.mark.parametrize(
    "reply", ["", None, "MASS", "MASS LOSS", "LINK FOG", "MASS FOG\nSCOUT FORCE", "MASS FOG; attack", TimeoutError()]
)
def test_bad_reply_preserves_local_play(reply):
    c, p, port, _ = scene(reply)
    assert not ask(c)["ok"] and not port.submitted
    assert feed(p, port, 152, 8, pos=rally(p))[0].active_step_id == "attack"


def test_keep_is_a_read_only_decision():
    c, p, port, _ = scene("KEEP FORCE")
    d = ask(c)
    assert d["status"] == "keep" and "ticket" not in d
    assert p.control.revision == 0 and not port.submitted
    assert parse("mass\tforce", p.latest_state) == ("MASS", "FORCE")


@pytest.mark.parametrize("cause", ["session", "time", "stage", "revision", "replacement"])
def test_old_decision_cannot_be_applied(cause):
    c, p, port, _ = scene()
    d = ask(c)
    if cause == "session":
        c.headers["X-SC2-Session"] = "stale"
    elif cause == "time":
        feed(p, port, 164, 5, pos=rally(p))
    elif cause == "stage":
        feed(p, port, 152, 8, pos=rally(p))
    elif cause == "revision":
        p.control.revision += 1
    else:
        ask(c)
    assert not apply(c, d)["ok"]
    assert not p.executor.strategies["main"].variables.get("_command_posture")


@pytest.mark.parametrize("cause", ["cancel", "expiry", "pause", "inbound", "manual"])
def test_local_guard_recovers(cause):
    c, p, port, _ = scene()
    d = apply(c, ask(c))
    s = p.executor.strategies["main"]
    if cause == "cancel":
        ticket = {"ticket": d["order"]["id"]}
        assert c.post("/api/posture/cancel", json=ticket).json()["ok"]
        assert not c.post("/api/posture/cancel", json=ticket).json()["ok"]
    elif cause == "expiry":
        feed(p, port, 225, 5, pos=rally(p))
    elif cause == "pause":
        s.status = "PAUSED"
    elif cause == "inbound":
        p.control.forecast["inbound"] = 1
    else:
        p.control.revision += 1
    p.control.check_posture()
    assert not s.variables.get("_command_posture")


def test_home_threat_interrupts_gather_order():
    s = runtime()
    s.variables["_command_posture"] = dict(choice="MASS", phase="regroup", since=0, until=100, target=16)
    d = decide(s, 5, [soldier(str(i)) for i in range(8)], [soldier("e", owner=1, x=24, dps=100)])
    assert d["_battle_required"] == 3 and not current(s, 5)


def support(choice, n, age):
    s, g, w = prepared(n + 4)
    extras = list(g.pool.free_units())[:4]
    g.refill_from_pool("g", free_units=extras)
    s.variables["_battle"]["attack_since"] = 150 - age
    s.variables["_command_posture"] = dict(choice=choice, phase="attack", since=145, until=190)
    return s, g, w


@pytest.mark.parametrize(
    ("choice", "n", "age", "reason"),
    [("LINK", 4, 16, "earlier_relief"), ("COLUMN", 4, 35, "wait_for_column"), ("SCOUT", 1, 16, "early_scout")],
)
def test_observed_divergence_in_real_reserve_selection(choice, n, age, reason):
    s, g, w = support(choice, n, age)
    orders = dispatch(s, g, w)
    assert s.variables["_command_posture"]["effect"]["reason"] == reason
    batch = call(s, g, tick(s, g, w, 150))
    if choice == "LINK":
        assert sum(len(i.unit_refs) for i in batch) >= 3
    elif choice == "COLUMN":
        assert not batch
    else:
        assert len(orders) == 1 and orders[0].reason == "field_scout"


def test_scout_cannot_take_player_or_claimed_recruit():
    s, g, w = support("SCOUT", 1, 16)
    g.pool.user_takeover(next(iter(g.pool.free)))
    assert not dispatch(s, g, w)
    assert not s.variables["_command_posture"].get("effect")


@pytest.mark.parametrize("reply", ["queue", "later", "each", "clarify", "queue\nattack"])
def test_minimal_timing_decision(reply):
    model = Model(reply)
    context = "游戏 80 秒。人口 13/15，农民 11。\n已完工兵营 1 座。\n历史 玩家命令"
    if reply in {"queue", "later", "each"}:
        plan, source = propose(GOALS["adjust"], "terran", context, model)
        assert source == "model" and [s.count for s in plan.steps if s.action == "train"] == [2, 2]
    else:
        with pytest.raises(ValueError):
            propose(GOALS["adjust"], "terran", context, model)
    assert "人口 13/15" in model.queries[0] and "历史" not in model.queries[0]


def test_prior_excludes_wrong_map_aborts_and_duplicates(tmp_path, monkeypatch):
    import json

    from core.live_pipeline import LivePipelineConfig
    from planning.openings import opening_history

    config = LivePipelineConfig(map_name="AcropolisLE", difficulty="hard")
    monkeypatch.setenv("SC2_OPENING_HISTORY", str(tmp_path))
    assert opening_history(config) == {}

    def save(i, at=20, **opts):
        dest = tmp_path / str(i)
        dest.mkdir()
        start = dict(
            kind="start", map="AcropolisLE", realtime=True, difficulty="hard", case="adjust", strategy="sustain_push"
        )
        start.update(opts)
        rows = [
            start,
            dict(at=10, kind="field", phase="attack", front=8),
            dict(at=at, kind="field", phase="retreat"),
            dict(kind="end", result="Victory", at=150, faults=0),
        ]
        (dest / "match.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")

    save(0)
    save(1)
    save(2, difficulty="easy")
    save(3, map="elsewhere")
    save(4, opponent="terran")
    save(5, realtime=False)
    save(6, strategy="other")
    assert opening_history(config) == {}
    save(7, at=90, secret="do not send me")
    assert opening_history(config) == {"size": 8, "games": 2, "retreats": 1}
    assert opening_history(LivePipelineConfig()) == {}


def test_history_choice_uses_real_evidence_and_expires_with_first_wave():
    c, p, port, model = scene("MASS HISTORY")
    p.control.openings = {"size": 8, "games": 4, "retreats": 4}
    feed(p, port, 126, 4, pos=rally(p))
    d = ask(c)
    assert "4局在60秒内撤退" in model.queries[0]
    assert d["choice"] == "MASS" and d["evidence"] == "HISTORY"
    assert apply(c, d)["ok"]
    feed(p, port, 163, 16, pos=rally(p))
    feed(p, port, 164, 16, pos=rally(p))
    assert parse("KEEP HISTORY", p.latest_state) is None


def test_phase_change_during_model_wait_cannot_arm():
    c, p, port, model = scene()

    def choose(text):
        feed(p, port, 140, 10, pos=rally(p))
        return "MASS FOG"

    model.complete = choose
    d = ask(c)
    assert d["status"] == "stale" and "ticket" not in d
    assert p.control.revision == 0


def test_early_support_requires_the_original_safety_checks():
    s, g, w = support("LINK", 4, 16)
    s.variables["_battle"]["decision"]["local_enemy_power"] = 40
    dispatch(s, g, w)
    assert not call(s, g, tick(s, g, w, 150))
    assert not s.variables["_command_posture"].get("effect")


def test_do_not_credit_model_for_waiting_when_local_flow_would_hold():
    from game import Point2

    c, p, port, _ = scene()
    assert apply(c, ask(c))["ok"]
    s, _ = feed(p, port, 150, 8, pos=Point2(100, 100))
    assert s.active_step_id == "regroup" and "effect" not in s.variables["_command_posture"]
    feed(p, port, 151, 8, pos=rally(p))
    assert s.variables["_command_posture"]["effect"]["at"] == 151


def test_stable_repeat_keeps_original_expiry_and_detects_new_army():
    c, p, port, model = scene()
    first = ask(c)
    model.text = "KEEP FORCE"
    second = ask(c)
    assert second["cached"] and second["choice"] == first["choice"] and second["at"] == first["at"]
    assert len(model.queries) == 1 and second["ticket"] != first["ticket"]
    assert not apply(c, first)["ok"]
    feed(p, port, 126, 5, pos=rally(p))
    third = ask(c)
    assert not third["cached"] and third["choice"] == "KEEP" and len(model.queries) == 2
    assert not apply(c, second)["ok"]


@pytest.mark.parametrize("after", [True, False])
def test_prepare_on_retreat_only_changes_subsequent_regroup(after):
    from game import Point2

    c, p, port, model = scene("MASS LOSS")
    feed(p, port, 135, 8, pos=rally(p))
    feed(p, port, 136, 8, pos=rally(p))
    s, actions = feed(p, port, 142, 3, pos=Point2(130, 130))
    assert s.active_step_id == "retreat" and any(a.kind == "move" for a in actions)
    feed(p, port, 143, 3, pos=Point2(127, 127))
    preview = ask(c)
    assert "上波8人出发" in model.queries[-1] and "已损失5人" in model.queries[-1]
    assert preview.get("choice") == "MASS", preview
    if not after:
        assert apply(c, preview)["ok"]
        feed(p, port, 146, 3, pos=Point2(120, 120))
        assert s.active_step_id == "retreat"
        assert "effect" not in s.variables["_command_posture"]
    feed(p, port, 154, 3, pos=rally(p))
    feed(p, port, 155, 3, pos=rally(p))
    assert s.active_step_id == "regroup"
    if after:
        assert apply(c, preview)["ok"]
    feed(p, port, 165, 12, pos=rally(p))
    assert s.active_step_id == "regroup"
    assert s.variables["_command_posture"]["effect"]["after"] == 20
    feed(p, port, 175, 20, pos=rally(p))
    assert s.active_step_id == "attack" and "_command_posture" not in s.variables

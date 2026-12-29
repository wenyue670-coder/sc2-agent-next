"""Contradictory home, retreat, route and cohesion inputs in the same game tick."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import Point2
from game.events import Intent
from runtime.flank import stalled
from runtime.march_orders import finalize
from runtime.operation import arbitrate, begin, column_anchor, rally_point, recall, resume_objective
from tests.offline.test_contact_plans import attackers, line
from tests.offline.test_depth_defense import scene
from tests.runtime.test_adaptive_battle import decide, runtime, soldier
from tests.support.repair_fixtures import building, state
from tools.command_trace import CommandTrace

HOME = Point2(12.5, 12.5)
START = Point2(55, 11)
WAY = Point2(55, 22)


def decision(op, t=100, *, damage=False, exposed=False, phase="attack", alarm=False, enemy=130, attackers=0, hp=45):
    front = [replace(u, hp=hp) for u in line(14, x=55)]
    op.update(now=t, alarm="urgent" if alarm else "none")
    info = {} if alarm else dict(leg=list(WAY), maneuver="flank", turn=True, destination=[70, 70])
    withdraw, point = arbitrate(
        op,
        {},
        state(t=t, units=front),
        phase,
        front,
        START,
        HOME if alarm else WAY,
        HOME,
        alarm,
        info,
        dict(attackers=attackers),
        exposed,
        100,
        enemy,
        damage,
    )
    return withdraw, point, info


def test_time_budget_is_shared_across_frames_and_ends_on_risk():
    op = {}
    for t in (100, 101.5, 103):
        withdraw, point, info = decision(op, t)
        assert not withdraw and point == WAY and info["command"]["reason"] == "safe_turn"
    withdraw, point, info = decision(op, 103.3)
    assert withdraw and point == HOME and info["command"]["mode"] == "withdraw"
    assert not {"leg", "turn", "maneuver", "destination"} & info.keys()
    decision(op, 104, enemy=0)
    assert not decision(op, 105)[0]


@pytest.mark.parametrize(
    "changes", [dict(damage=True), dict(exposed=True), dict(enemy=200), dict(attackers=5), dict(hp=12)]
)
def test_turn_cannot_override_a_hard_stop(changes):
    withdraw, point, info = decision({}, **changes)
    assert withdraw and point == HOME and info["command"]["mode"] == "withdraw"


def test_recall_does_not_turn_remote_withdrawal_into_an_attack():
    assert decision({}, alarm=True, phase="retreat")[0]
    assert decision({}, alarm=True, damage=True)[0]
    got = decision({}, alarm=True, enemy=20)
    assert not got[0] and got[2]["command"]["mode"] == "defend"


def test_home_alarm_requires_evidence_and_releases_after_a_short_hold():
    hall = building("oc", "terran/orbital_command")
    op = dict(now=100)

    def check(t, x, alarm=True, alive=True):
        w = state(t=t, units=attackers(2, x=x) if x else [], buildings=[hall] if alive else [])
        return recall(op, w, alarm, False, HOME, HOME, "attack")[0]

    assert not check(100, 35)
    assert check(102, 35)
    assert check(104, None, False)
    assert not check(108, None)  # old sighting alone
    assert check(109, 15)
    assert not check(110, None, False, False)


def test_live_control_revision_and_time_reset_invalidate_route():
    s = runtime()
    m = {}
    for rev, t in [(1, 12), (2, 13), (2, 9)]:
        s.variables["_arsenal"] = dict(now=t, revision=rev)
        op = begin(s, m, t, True)
        assert op and not m.get("maneuver")
        m["maneuver"] = dict(route={"goal": [65, 65]})
    assert not begin(s, m, 12, True) and not m.get("maneuver")


def test_regroup_point_uses_a_real_unit_and_a_bounded_wait():
    a = line(5, x=10)
    b = [replace(u, unit_ref="b" + u.unit_ref) for u in line(6, x=55)]
    op = {"now": 50}
    q = rally_point(op, a + b, True)
    assert q in [u.pos for u in b]
    op["now"] = 53
    assert rally_point(op, a + b, True) == q
    op["now"] = 55
    assert rally_point(op, a + b, True) is None
    op["now"] = 71
    assert rally_point(op, a + b, True) == q
    assert not rally_point(op, a + b, False)
    assert not rally_point(op, b, True)


def test_only_restore_the_destination_of_a_short_interruption():
    op = {"now": 70}
    memory = dict(goal_kind="attack", goal=list(WAY), decision=dict(destination=[74, 75]))

    def step(alarm, danger=0):
        return resume_objective(op, memory, alarm, True, HOME, HOME, 0, 100, lambda _: danger)

    assert step(True) == HOME
    op["now"] = 74
    assert step(False) == Point2(74, 75) and step(False) == HOME
    step(True)
    assert step(False, 80) == HOME
    step(True)
    op["now"] = 91
    assert step(False) == HOME


def test_battle_parameters_keep_strategic_goal_while_column_reforms():
    s = runtime()
    s.active_step_id = "attack"
    s.variables["_arsenal"] = dict(revision=1, now=100)
    front = line(12, x=50)
    front[:5] = [replace(u, pos=Point2(80, 12)) for u in front[:5]]
    params = decide(s, 100, front)
    b = s.variables["_battle"]
    assert b["decision"]["command"]["mode"] == "assemble"
    assert list(params["_battle_target"]) != b["goal"] == [150, 150]
    s.variables["_arsenal"]["now"] = 101
    assert decide(s, 101, line(12, x=50))["_battle_target"] == Point2(150, 150)


def test_same_frame_retreat_discards_leg_but_not_the_cancellation_record():
    s = runtime()
    s.active_step_id = "attack"
    s.variables["_arsenal"] = dict(revision=1, now=100)
    enemies = [soldier(f"e{j}", x=56, y=11, owner=1, dps=50) for j in range(16)]
    d = decide(s, 100, line(10, x=53), enemies)
    assert d["_battle_withdraw"] and d["_battle_intercept"] is None
    assert s.variables["_battle"]["decision"]["command"]["mode"] == "withdraw"


def test_duplicate_requires_native_echo_and_idle_repair_respects_player_safety():
    p, w, s = scene(10)
    op = dict(now=100, revision=4)
    b = s.variables["_battle"]
    b.update(operation=op, reserve_refs=["1"])
    b["decision"]["command"] = {"mode": "flank"}
    p.pool.user_leased.add("0")
    s.variables["_field"] = {"diverted": ["2"]}
    s.variables["_micro"] = {"escapes": {"3": 101}}
    flow = Intent(kind="attack", unit_refs=("4", "5"), target=Point2(70, 12), reason="flow")
    dodge = Intent(kind="move", unit_refs=("6",), target=HOME, reason="contact_dodge")
    issued = finalize(p, w, s, [flow, dodge])
    assert flow in issued and dodge in issued
    assert {r for i in issued if i.reason == "contact_attack" for r in i.unit_refs} == {"7", "8", "9"}
    order = ({"ability": "ATTACK", "target_point": {"x": 70, "y": 12}},)
    w = replace(w, units=tuple(replace(u, orders=order) if u.unit_ref == "4" else u for u in w.units))
    out = finalize(p, w, s, [flow, dodge])
    assert dodge in out and next(i for i in out if i.reason == "flow").unit_refs == ("5",)
    p.control.revision += 1
    assert finalize(p, w, s, [flow]) == [flow]


def test_read_only_trace_counts_only_geometric_reversals():
    trace = CommandTrace()
    trace.positions = {"u": [20, 20]}
    rows = []
    m = SimpleNamespace(
        now=2, pipeline=SimpleNamespace(pool=SimpleNamespace(user_leased=set())), log=lambda kind, **kw: rows.append(kw)
    )
    for x in [50, 50, 5]:
        trace.record(m, Intent(kind="attack", target=Point2(x, 20), unit_refs=("u",), reason="flow"))
        m.now += 1
    assert rows[1]["duplicate"] == 1 and rows[2]["reverse"] == 1
    m.now += 5
    trace.record(m, Intent(kind="attack", target=Point2(50, 20), unit_refs=("u",), reason="flow"))
    assert rows[-1]["reverse"] == 0


def test_raid_holds_through_a_break_in_sight_but_never_a_destroyed_base():
    hall = building("oc", "terran/orbital_command")
    op = {"now": 100}

    def check(t, enemies, living=True):
        w = state(t=t, units=attackers(enemies), buildings=[hall] if living else [])
        return recall(op, w, bool(enemies), False, HOME, HOME, "attack")[0]

    assert check(100, 4)
    assert check(108, 0) and op["alarm"] == "hold"
    assert not check(113, 0)
    assert check(115, 1)
    assert check(122, 0)
    assert not check(123, 0, False)
    assert not check(124, 0)


def test_stall_extension_needs_observed_approach_and_is_bounded():
    route = dict(kind="flank", legs=[list(WAY)], progress=100)
    assert not stalled(route, 107, START, True)
    assert not stalled(route, 108.1, Point2(55, 13), True)
    assert not stalled(route, 109, Point2(55, 14), True)
    assert stalled(route, 114, Point2(55, 16), True)
    for kind in ["flank", "switch"]:
        idle = dict(kind=kind, legs=[list(WAY)], progress=100)
        assert not stalled(idle, 107, START, True)
        assert stalled(idle, 109, START, True)


def test_perimeter_handoff_does_not_flap_on_the_boundary():
    op = {"now": 100, "alarm": "urgent"}

    def step(gap):
        info = {}
        retreat, _ = arbitrate(
            op,
            {},
            state(t=100),
            "retreat",
            line(10),
            Point2(HOME.x + gap, HOME.y),
            HOME,
            HOME,
            True,
            info,
            {},
            False,
            100,
            140,
            True,
        )
        return retreat

    assert step(42)
    assert not step(30)
    for gap in [31.5, 30.9, 35.0, 32.0]:
        assert not step(gap)
    assert step(40)


def test_split_wave_uses_local_force_and_waits_for_the_trailing_four():
    front = line(11, x=60)
    front[:4] = [replace(u, pos=Point2(12, 10)) for u in front[:4]]
    op = {"now": 5}
    assert column_anchor(front) in [u.pos for u in front[4:]]
    assert rally_point(op, front, True) == column_anchor(front)
    assert column_anchor(line(11, x=60)) is None

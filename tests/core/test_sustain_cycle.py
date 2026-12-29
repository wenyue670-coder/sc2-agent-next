"""Full pipeline witnesses for economy -> attack -> retreat -> reinforce."""

from dataclasses import replace

from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import building, raw, state, unit


def pipeline(strategy="sustain_push", *, macro=True, adaptive=False):
    p = LivePipeline(LivePipelineConfig(strategy_ref=strategy, macro_enabled=macro, macro_interval=0.1))
    port = RecordingPort(
        map_geometry={
            "map_size": {"width": 200, "height": 200},
            "player_start_location": {"x": 20.0, "y": 20.0},
            "start_locations": [{"x": 160.0, "y": 160.0}],
            "pathing": [[1] * 25 for _ in range(25)],
            "pathing_step": 8,
        }
    )
    p.port = port
    if strategy == "sustain_push" and not adaptive:
        # Preserve the original fixed-cycle witnesses as the A/B control policy.
        result = p.apply_patch(
            {
                "op": "attach_strategy",
                "instance_id": "main",
                "strategy_ref": strategy,
                "bindings": {"main": p.config.group_id},
                "params": {"min_marines": 8, "adaptive": False},
            }
        )
        assert result.ok, result.errors
    return p, port


def rally(p):
    assert p._tactical is not None
    return p._tactical.region_center("ramp")


HOME = Point2(20, 20)


def feed(p, port, t, count, *, pos=HOME, hp=45, start=0, minerals=1000):
    workers = [
        replace(unit(f"w{i}", "terran/scv", orders=({"ability": "HARVEST_GATHER"},)), pos=Point2(20, 20))
        for i in range(12)
    ]
    marines = [replace(unit(f"m{i}", hp=hp), pos=pos) for i in range(start, start + count)]
    port.clear()
    gs = state(
        t=t,
        minerals=minerals,
        gas=0,
        used=12 + count,
        cap=70,
        units=workers + marines,
        buildings=[
            building("cc", "terran/command_center"),
            building("dep", "terran/supply_depot"),
            building("bar", "terran/barracks"),
            building("bar2", "terran/barracks"),
        ],
    )
    p.on_raw_state(raw(gs))
    assert p.executor is not None and p.pool is not None
    return p.executor.strategies["main"], list(port.submitted)


def test_old_rush_leases_marines_but_never_orders_them():
    p, port = pipeline("worker_rush", macro=False)
    feed(p, port, 1, 8)
    _, intents = feed(p, port, 2, 8)
    assert p.pool is not None
    assert any(r.startswith("m") for r in p.pool.flow_leased[p.config.group_id])
    attacks = [i for i in intents if i.kind == "attack"]
    assert attacks and all(r.startswith("w") for i in attacks for r in i.unit_refs)


def test_empty_opening_waits_and_economy_continues():
    p, port = pipeline()
    s, intents = feed(p, port, 1, 0)
    assert s.status == "RUNNING" and s.active_step_id == "regroup"
    assert p.pool is not None and all(f"w{i}" in p.pool.free for i in range(12))
    assert {i.type_ref for i in intents if i.kind == "train"} >= {"terran/scv", "terran/marine"}
    assert not any(i.type_ref in {"terran/refinery", "terran/factory", "terran/starport"} for i in intents)


def test_new_recruits_attack_retreat_replenish_and_attack_again():
    p, port = pipeline()
    feed(p, port, 1, 0)
    s, _ = feed(p, port, 10, 8, pos=rally(p))
    assert s.active_step_id == "attack"
    _, intents = feed(p, port, 11, 8, pos=rally(p))
    attack = next(i for i in intents if i.kind == "attack")
    assert set(attack.unit_refs) == {f"m{i}" for i in range(8)}
    assert attack.target.distance(Point2(160, 160)) <= 1.0
    # Recruits wait for the next wave instead of trickling into a losing fight.
    _, intents = feed(p, port, 12, 9, pos=rally(p))
    assert p.pool is not None and "m8" in p.pool.free
    assert not any("m8" in i.unit_refs for i in intents)
    s, intents = feed(p, port, 20, 3, pos=Point2(140, 140), hp=20)
    assert s.active_step_id == "retreat" and s.status == "RUNNING"
    retreat = next(i for i in intents if i.kind == "move")
    assert retreat.target.distance(Point2(20, 20)) < Point2(140, 140).distance(Point2(20, 20))
    s, _ = feed(p, port, 24, 3, pos=retreat.target)
    assert s.active_step_id == "regroup"
    _, intents = feed(p, port, 25, 3, pos=retreat.target)
    assert any(i.kind == "train" and i.type_ref == "terran/marine" for i in intents)
    s, _ = feed(p, port, 33, 8, pos=retreat.target)
    assert s.active_step_id == "attack"
    _, intents = feed(p, port, 34, 8, pos=retreat.target)
    assert any(i.kind == "attack" and i.target.distance(Point2(160, 160)) <= 1.0 for i in intents)
    assert all(not r.startswith("w") for i in intents if i.kind in {"attack", "move"} for r in i.unit_refs)


def test_wipeout_recovers_without_resurrecting_cancelled_strategy():
    p, port = pipeline()
    feed(p, port, 1, 8)
    feed(p, port, 10, 8, pos=rally(p))
    s, _ = feed(p, port, 11, 0)
    assert s.status == "RUNNING" and s.active_step_id == "regroup"
    s, _ = feed(p, port, 20, 8, start=100, pos=rally(p))
    assert s.active_step_id == "attack"
    _, intents = feed(p, port, 21, 8, start=100, pos=rally(p))
    assert any(i.kind == "attack" and "m100" in i.unit_refs for i in intents)
    assert p.executor is not None
    p.executor.signal_event("user_cancel", "main")
    s, _ = feed(p, port, 22, 8, start=100, pos=rally(p))
    assert s.status == "DONE"
    s, intents = feed(p, port, 35, 8, start=100, pos=rally(p))
    assert s.status == "DONE" and not any(i.kind in {"attack", "move"} for i in intents)


def test_production_goal_exceeds_first_wave_and_macro_off_stays_off():
    p, port = pipeline()
    _, intents = feed(p, port, 1, 12)
    assert any(i.kind == "train" and i.type_ref == "terran/marine" for i in intents)
    assert p.pool is not None and len(p.pool.flow_leased[p.config.group_id]) == 12
    p.config.macro_enabled = False
    _, intents = feed(p, port, 2, 12)
    assert not any(i.kind in {"build", "train", "research"} for i in intents)


def test_tight_budget_preserves_economy_and_batch_limits():
    p, port = pipeline()
    _, intents = feed(p, port, 1, 0, minerals=50)
    assert [(i.kind, i.type_ref) for i in intents] == [("train", "terran/scv")]


def test_idle_worker_mines_but_builder_and_player_worker_are_not_redirected():
    p, port = pipeline()
    workers = [
        unit("idle", "terran/scv"),
        unit("builder", "terran/scv", orders=({"ability": "TERRANBUILD_BARRACKS"},)),
        unit("player", "terran/scv", orders=({"ability": "MOVE", "target_point": {"x": 90, "y": 90}},)),
    ]
    patch = replace(unit("mineral", "neutral/mineral_field", owner=-1), pos=Point2(12, 12))
    gs = state(t=1, minerals=0, units=[*workers, patch], buildings=[building("cc", "terran/command_center")])
    p.on_raw_state(raw(gs))
    gather = [i for i in port.submitted if i.reason == "macro_minerals"]
    assert len(gather) == 1 and gather[0].unit_refs == ("idle",) and gather[0].target == "mineral"
    assert p.pool is not None and "player" in p.pool.user_leased
    # No observed local mineral -> no guessed resource target.
    port.clear()
    p.on_raw_state(raw(replace(gs, seq=2, tick=2, game_time=2, units=tuple(workers))))
    assert not any(i.reason == "macro_minerals" for i in port.submitted)


def test_supply_builder_is_not_also_sent_to_mine_in_same_batch():
    p, port = pipeline()
    patch = replace(unit("mineral", "neutral/mineral_field", owner=-1), pos=Point2(12, 12))
    gs = state(
        t=1,
        used=15,
        cap=15,
        minerals=100,
        units=[unit("idle", "terran/scv"), patch],
        buildings=[building("cc", "terran/command_center")],
    )
    p.on_raw_state(raw(gs))
    selected = [i for i in port.submitted if "idle" in i.unit_refs]
    assert len(selected) == 1 and selected[0].type_ref == "terran/supply_depot"


def test_old_rush_failure_has_no_automatic_followup():
    p, port = pipeline("worker_rush", macro=False)
    feed(p, port, 1, 0)
    p.on_raw_state(raw(state(t=2, units=[])))
    assert p.executor is not None
    assert p.executor.strategies["main"].status == "FAILED"
    s, intents = feed(p, port, 10, 8, pos=rally(p))
    assert s.status == "FAILED" and not any(i.kind == "attack" for i in intents)


def test_switching_a_failed_rush_releases_workers_and_uses_the_new_army_goal():
    p, port = pipeline("worker_rush")
    feed(p, port, 1, 12)
    result = p.apply_patch(
        {
            "op": "attach_strategy",
            "instance_id": "main",
            "strategy_ref": "sustain_push",
            "bindings": {"main": p.config.group_id},
            "params": {"min_marines": 8},
        }
    )
    assert result.ok, result.errors
    s, _ = feed(p, port, 2, 12)
    assert s.status == "RUNNING" and p.pool is not None
    assert all(f"w{i}" in p.pool.free for i in range(12))
    assert len(p.pool.flow_leased[p.config.group_id]) == 12
    s, _ = feed(p, port, 11, 12, pos=rally(p))
    assert s.active_step_id == "attack"


def test_own_hold_ack_keeps_ownership_but_player_move_hands_off_only_that_unit():
    p, port = pipeline()
    feed(p, port, 1, 0)
    feed(p, port, 2, 1, pos=rally(p))
    hold = next(i for i in port.submitted if i.kind == "hold_position")
    assert hold.target is None, "HOLD has no point target in SC2"
    gs = state(t=3, units=[replace(unit("m0", orders=({"ability": "HOLDPOSITION", "target_tag": 0},)), pos=rally(p))])
    p.on_raw_state(raw(gs))
    assert p.executor is not None and p.pool is not None
    assert p.executor.strategies["main"].status == "RUNNING" and not p.pool.user_leased
    manual = replace(gs.units[0], orders=({"ability": "MOVE", "target_point": {"x": 90, "y": 90}},))
    p.on_raw_state(raw(replace(gs, seq=4, tick=4, game_time=4, units=(manual,))))
    assert p.executor.strategies["main"].status == "RUNNING" and "m0" in p.pool.user_leased
    assert "unit_taken_over" in p.executor.strategies["main"].observed_events
    assert "user_cancel" not in p.executor.strategies["main"].observed_events


def test_recruits_already_queued_at_production_target_are_not_stranded():
    p, port = pipeline()
    feed(p, port, 1, 25)
    feed(p, port, 10, 25, pos=rally(p))
    _, intents = feed(p, port, 11, 25, pos=rally(p))
    attack = next(i for i in intents if i.kind == "attack")
    assert len(attack.unit_refs) == 25
    assert not any(i.kind == "train" and i.type_ref == "terran/marine" for i in intents)


def test_rear_recruits_do_not_hide_losses_and_join_the_next_complete_wave():
    p, port = pipeline(macro=False)

    def send(t, refs, point):
        port.clear()
        p.on_raw_state(raw(state(t=t, units=[replace(unit(f"m{i}"), pos=point) for i in refs])))
        assert p.executor is not None and p.pool is not None
        return p.executor.strategies["main"]

    send(1, range(8), HOME)
    send(10, range(8), rally(p))
    send(11, range(8), rally(p))
    refs = [0, 1, 2, *range(8, 16)]
    s = send(12, refs, Point2(140, 140))
    assert s.active_step_id == "retreat"
    assert p.pool is not None and len(p.pool.group_units(p.config.group_id)) == 3
    assert all(f"m{i}" in p.pool.free for i in range(8, 16))
    assert {r for i in port.submitted if i.kind == "move" for r in i.unit_refs} == {"m0", "m1", "m2"}
    s = send(16, refs, rally(p))
    assert s.active_step_id == "regroup"
    send(17, refs, rally(p))
    s = send(25, refs, rally(p))
    assert s.active_step_id == "attack"
    send(26, refs, rally(p))
    assert {r for i in port.submitted if i.kind == "attack" for r in i.unit_refs} == {f"m{i}" for i in refs}

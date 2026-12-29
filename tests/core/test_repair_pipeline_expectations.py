"""T32G: real pipeline paths retain their own submitted order fingerprints."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import building, raw, state, unit


class ProbePort(RecordingPort):
    @property
    def last_apply_errors(self) -> list[dict]:
        return self.apply_errors

    @last_apply_errors.setter
    def last_apply_errors(self, errors: list[dict]) -> None:
        self.apply_errors = errors


def _scene():
    return state(
        used=15,
        cap=15,
        units=(unit("w", "terran/scv"), unit("alt", "terran/scv")),
        buildings=(building("cc", "terran/command_center"),),
    )


def _pipeline(*, auto=False):
    pipeline = LivePipeline(
        LivePipelineConfig(
            strategy_ref=None,
            macro_enabled=auto,
            macro_interval=0.1,
            worker_target=2,
            min_marines=0,
            min_medivacs=0,
        )
    )
    port = ProbePort(map_geometry=None)
    pipeline.port = port
    return pipeline, port


def _feed(pipeline, scene, seq, time):
    pipeline.on_raw_state(raw(replace(scene, seq=seq, tick=seq, game_time=time)))


@pytest.mark.parametrize("source", ["automatic", "explicit_supply", "implicit_training"])
def test_real_submission_path_never_leases_its_own_builder_in_an_empty_assembly(source):
    pipeline, port = _pipeline(auto=source == "automatic")
    scene = _scene()
    _feed(pipeline, scene, 0, 0.0)
    if source == "explicit_supply":
        assert pipeline.build_supply_now()["ok"] is True
    elif source == "implicit_training":
        assert pipeline.train_unit_now("terran/scv", count=3)["ok"] is True
    builds = [
        intent for intent in port.submitted if intent.kind == "build" and intent.type_ref == "terran/supply_depot"
    ]
    assert len(builds) == 1, "fixture must really submit the intended provider"
    intent = builds[0]
    assert isinstance(intent.target, Point2)
    builder = intent.unit_refs[0]
    pipeline.config.macro_enabled = False
    order = {
        "ability": "TERRANBUILD_SUPPLYDEPOT",
        "target_point": {"x": intent.target.x + 2.0, "y": intent.target.y - 4.0},
        "target_tag": None,
    }
    pending = replace(building("pending", "terran/supply_depot"), progress=0.25)
    own_build = replace(
        scene,
        units=tuple(
            replace(worker, orders=(order,)) if worker.unit_ref == builder else worker for worker in scene.units
        ),
        buildings=(*scene.buildings, pending),
    )
    for seq, time in ((1, 0.2), (2, 0.4), (3, 12.0)):
        _feed(pipeline, own_build, seq, time)
        assert pipeline.pool is not None and builder in pipeline.pool.free
        assert builder not in pipeline.pool.user_leased
        assert builder not in pipeline._takeover.free_taken_at()
    # A native player command is deliberately NOT registered as our intent.
    player_order = {"ability": "MOVE", "target_point": {"x": 90.0, "y": 90.0}}
    player_scene = replace(
        own_build,
        units=tuple(
            replace(worker, orders=(player_order,)) if worker.unit_ref == builder else worker for worker in scene.units
        ),
    )
    _feed(pipeline, player_scene, 4, 12.2)
    assert builder in pipeline.pool.user_leased
    assert pipeline._takeover.free_taken_at()[builder] == 12.2


def test_real_macro_gas_build_matches_the_observed_geyser_tag():
    scene = state(
        used=10,
        cap=50,
        units=tuple(unit(f"w{index}", "terran/scv") for index in range(12))
        + (unit("4323540993", "neutral/vespene_geyser", owner=-1),),
        buildings=(building("cc", "terran/command_center"),),
    )
    pipeline, port = _pipeline(auto=True)
    pipeline.config.worker_target = 12
    _feed(pipeline, scene, 0, 0.0)
    gas = [intent for intent in port.submitted if intent.kind == "build" and intent.type_ref == "terran/refinery"]
    assert len(gas) == 1 and gas[0].target == "4323540993"
    builder = gas[0].unit_refs[0]
    pipeline.config.macro_enabled = False
    order = {"ability": "TERRANBUILD_REFINERY", "target_tag": 4323540993, "target_point": None}
    observed = replace(
        scene,
        units=tuple(
            replace(worker, orders=(order,)) if worker.unit_ref == builder else worker for worker in scene.units
        ),
    )
    for seq, time in ((1, 0.2), (2, 0.4), (3, 20.0)):
        _feed(pipeline, observed, seq, time)
        assert pipeline.pool is not None and builder in pipeline.pool.free and builder not in pipeline.pool.user_leased


def test_direct_player_move_keeps_a_user_lease_while_the_order_runs():
    pipeline, _port = _pipeline()
    scene = _scene()
    _feed(pipeline, scene, 0, 0.0)
    assert pipeline.submit_direct_command(["w"], "move", Point2(30.0, 30.0))["ok"] is True
    ours = {"ability": "MOVE", "target_point": {"x": 30.0, "y": 30.0}}
    moving = replace(scene, units=(replace(scene.units[0], orders=(ours,)), scene.units[1]))
    for seq, time in ((1, 0.2), (2, 0.4), (3, 40.0)):
        _feed(pipeline, moving, seq, time)
        assert pipeline.pool is not None and "w" not in pipeline.pool.free
        assert "w" in pipeline.pool.user_leased
    different = {"ability": "MOVE", "target_point": {"x": 34.0, "y": 30.0}}
    _feed(pipeline, replace(moving, units=(replace(scene.units[0], orders=(different,)), scene.units[1])), 4, 40.2)
    assert "w" in pipeline.pool.user_leased


@pytest.mark.parametrize("owner", [None, 1, -1])
def test_dead_or_non_owned_ref_loses_expectations_before_a_later_reappearance(owner):
    pipeline, _port = _pipeline()
    scene = _scene()
    _feed(pipeline, scene, 0, 0.0)
    assert pipeline.submit_direct_command(["w"], "move", Point2(30.0, 30.0))["ok"] is True
    ours = {"ability": "MOVE", "target_point": {"x": 30.0, "y": 30.0}}
    moving = replace(scene, units=(replace(scene.units[0], orders=(ours,)), scene.units[1]))
    _feed(pipeline, moving, 1, 0.2)
    absent_units = (scene.units[1],) if owner is None else (replace(scene.units[0], owner=owner), scene.units[1])
    _feed(pipeline, replace(scene, units=absent_units), 2, 0.4)
    _feed(pipeline, moving, 3, 0.6)
    assert pipeline.pool is not None and "w" in pipeline.pool.user_leased

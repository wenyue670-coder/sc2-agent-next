"""T32G1: preserve targetless actions; reject non-structure build fingerprints."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.live_pipeline import LivePipeline, LivePipelineConfig
from flow.ir import FlowIR
from game import Point2
from game.events import Intent
from runtime.action_intent import action_to_intent
from runtime.user_takeover import UserTakeoverDetector
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import CATALOG, building, raw, state, unit

ACTIONS: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("hold_position", "HOLDPOSITION", {}),
    ("stop", "STOP", {}),
    ("use_ability", "EFFECT_STIM_MARINE", {"ability": "EFFECT_STIM_MARINE"}),
)


class ProbePort(RecordingPort):
    @property
    def last_apply_errors(self) -> list[dict]:
        return self.apply_errors

    @last_apply_errors.setter
    def last_apply_errors(self, errors: list[dict]) -> None:
        self.apply_errors = errors


def _action(name, params):
    return {"type": "group_action", "slot": "main", "type_ref": "terran/marine", "action": name, "params": params}


@pytest.mark.parametrize("name,ability,params", ACTIONS)
@pytest.mark.parametrize("catalog_supplied", [False, True])
@pytest.mark.parametrize("structured", [False, True])
def test_real_targetless_action_retains_its_ability_fingerprint(name, ability, params, catalog_supplied, structured):
    intent = action_to_intent(_action(name, params), ["u"])
    assert intent is not None and intent.target is None
    observed = {"ability": ability} if structured else ability
    detector = UserTakeoverDetector()
    assert detector.check_unit("u", [observed], 0.0) is True, "unregistered action remains a takeover"
    if catalog_supplied:
        detector.register_intent(intent, catalog=CATALOG)
    else:
        detector.register_intent(intent)
    assert detector.check_unit("u", [observed], 1.0) is False, "our legitimate targetless action must be explained"
    assert detector.check_unit("other", [observed], 1.0) is True
    assert detector.check_unit("u", [{"ability": "PATROL", "target_point": {"x": 90.0, "y": 90.0}}], 1.0) is True
    detector.clear()
    assert detector.check_unit("u", [observed], 2.0) is True


@pytest.mark.parametrize("name,ability,params", ACTIONS)
def test_pipeline_submission_of_targetless_group_action_does_not_surrender_the_group(name, ability, params):
    pipeline = LivePipeline(LivePipelineConfig(strategy_ref=None, macro_enabled=False))
    port = ProbePort(map_geometry=None)
    pipeline.port = port
    scene = state(units=(unit("u", "terran/marine"),), buildings=(building("cc", "terran/command_center"),))
    pipeline.on_raw_state(raw(scene))
    assert pipeline.pool is not None and pipeline.groups is not None
    pipeline.groups.create_group("g", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, list(scene.units))
    # Real IR and group objects exercise the existing action-submission path.
    # This deliberately does not claim execution of a running strategy or a SC2 order.
    pipeline._ir = FlowIR(group_slots=[{"name": "main", "bound_group_id": "g"}])
    pipeline._submit_actions([_action(name, params)], scene)
    assert len(port.submitted) == 1
    sent = port.submitted[0]
    assert sent.kind == name and sent.target is None and sent.unit_refs == ("u",)
    ours = replace(scene, units=(replace(scene.units[0], orders=({"ability": ability},)),))
    for seq, time in ((1, 0.2), (2, 0.4), (3, 12.0)):
        pipeline.on_raw_state(raw(replace(ours, seq=seq, tick=seq, game_time=time)))
        assert "u" in pipeline.pool.flow_leased.get("g", {})
        assert "u" not in pipeline.pool.user_leased
    native_move = {"ability": "MOVE", "target_point": {"x": 90.0, "y": 90.0}}
    moved = replace(ours, seq=4, tick=4, game_time=12.2, units=(replace(scene.units[0], orders=(native_move,)),))
    pipeline.on_raw_state(raw(moved))
    assert "u" in pipeline.pool.user_leased, "a different native command must still take over"


@pytest.mark.parametrize("type_ref", ["terran/marine", "terran/scv", "protoss/probe", "zerg/drone"])
def test_non_structure_catalog_entry_cannot_become_a_build_expectation(type_ref):
    entry = CATALOG.resolve(type_ref)
    assert entry.kind != "structure" and entry.production_ability
    detector = UserTakeoverDetector()
    detector.register_intent(
        Intent(kind="build", type_ref=type_ref, target=Point2(10.0, 10.0), unit_refs=("u",)), catalog=CATALOG
    )
    observed = {"ability": entry.production_ability, "target_point": {"x": 10.0, "y": 10.0}}
    assert detector.check_unit("u", [observed], 1.0) is True, "invalid build must not mask any order"


@pytest.mark.parametrize("target", [None, "unresolved-place"])
def test_restoring_optional_non_build_target_does_not_relax_build_target_rules(target):
    detector = UserTakeoverDetector()
    detector.register_intent(
        Intent(kind="build", type_ref="terran/supply_depot", target=target, unit_refs=("u",)), catalog=CATALOG
    )
    order = {"ability": "TERRANBUILD_SUPPLYDEPOT", "target": target}
    assert detector.check_unit("u", [order], 1.0) is True


def test_valid_structure_with_point_target_keeps_its_new_G_fingerprint():
    detector = UserTakeoverDetector()
    detector.register_intent(
        Intent(kind="build", type_ref="terran/supply_depot", target=Point2(10.0, 10.0), unit_refs=("u",)),
        catalog=CATALOG,
    )
    observed = {"ability": "TERRANBUILD_SUPPLYDEPOT", "target_point": {"x": 12.0, "y": 6.0}}
    assert detector.check_unit("u", [observed], 1.0) is False


def test_unknown_targetless_action_cannot_create_a_wildcard():
    detector = UserTakeoverDetector()
    detector.register_intent(Intent(kind="unknown", unit_refs=("u",)), catalog=CATALOG)
    assert detector.check_unit("u", [{"ability": "STOP"}], 1.0) is True

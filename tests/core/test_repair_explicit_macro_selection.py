import inspect

import core.commands as commands_module
import core.live_pipeline as live_pipeline_module
from core.live_pipeline import LivePipeline, LivePipelineConfig
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import building, raw, state, unit


def _pipeline(race: str = "terran", macro_enabled: bool = False) -> tuple[LivePipeline, RecordingPort]:
    pipeline = LivePipeline(LivePipelineConfig(race=race, macro_enabled=macro_enabled))
    port = RecordingPort(map_geometry=None)
    pipeline.port = port
    return pipeline, port


def _feed(pipeline: LivePipeline, gs) -> None:
    pipeline.on_raw_state(raw(gs))


def _barracks_scenario() -> tuple[LivePipeline, RecordingPort]:
    pipeline, port = _pipeline()
    gs = state(
        t=1,
        minerals=150,
        gas=0,
        used=14,
        cap=15,
        units=[unit(f"w{i}", "terran/scv") for i in range(12)],
        buildings=[
            building("cc", "terran/command_center"),
            building("d", "terran/supply_depot"),
        ],
    )
    _feed(pipeline, gs)
    port.clear()
    return pipeline, port


def test_explicit_barracks_request_keeps_its_budget_before_auto_supply():
    pipeline, port = _barracks_scenario()
    result = pipeline.build_production_now()
    assert result["ok"]
    assert len(port.submitted) == 1
    assert port.submitted[0].kind == "build" and port.submitted[0].type_ref == "terran/barracks"


def test_explicit_supply_request_only_submits_supply_candidates():
    pipeline, port = _pipeline()
    gs = state(
        t=1,
        minerals=200,
        gas=0,
        used=14,
        cap=15,
        units=[unit(f"w{i}", "terran/scv") for i in range(12)],
        buildings=[building("cc", "terran/command_center")],
    )
    _feed(pipeline, gs)
    port.clear()
    result = pipeline.build_supply_now()
    assert result["ok"], result
    assert port.submitted, result
    assert {intent.type_ref for intent in port.submitted} == {"terran/supply_depot"}, [
        (intent.kind, intent.type_ref) for intent in port.submitted
    ]


def test_explicit_research_request_only_submits_the_upgrade():
    pipeline, port = _pipeline()
    gs = state(
        t=1,
        minerals=500,
        gas=500,
        used=10,
        cap=20,
        units=[unit(f"w{i}", "terran/scv") for i in range(12)],
        buildings=[
            building("cc", "terran/command_center"),
            building("bar", "terran/barracks"),
        ],
    )
    _feed(pipeline, gs)
    port.clear()
    result = pipeline.research_now()
    assert result["ok"], result
    assert port.submitted, result
    assert all(intent.kind == "research" and intent.type_ref == "terran/stimpack" for intent in port.submitted), [
        (intent.kind, intent.type_ref) for intent in port.submitted
    ]


def test_explicit_commands_use_the_candidate_view_not_plan_macro():
    """T17: explicit command selection must not go through the auto macro entry point.

    A future auto-budget step inside ``plan_macro`` must not be able to eat an explicit
    player request before the command filters its target kind/type.
    """
    source = inspect.getsource(commands_module)
    assert "propose_macro" in source
    assert "plan_macro" not in source


def test_explicit_request_still_submits_when_auto_planner_is_stubbed(monkeypatch):
    """If the command path depended on ``plan_macro``, stubbing it would swallow the order."""
    monkeypatch.setattr(commands_module, "plan_macro", lambda *args, **kwargs: [], raising=False)
    pipeline, port = _barracks_scenario()
    result = pipeline.build_production_now()
    assert result["ok"]
    assert len(port.submitted) == 1
    assert port.submitted[0].type_ref == "terran/barracks"


def test_auto_macro_path_still_uses_plan_macro(monkeypatch):
    """Automatic operation keeps calling the public planner entry point."""
    pipeline, _port = _pipeline(macro_enabled=True)
    calls: list[str] = []

    def fake_plan(*args, **kwargs):
        calls.append("plan")
        return []

    monkeypatch.setattr(live_pipeline_module, "plan_macro", fake_plan)
    gs = state(
        t=1,
        minerals=1000,
        gas=0,
        used=5,
        cap=20,
        units=[unit(f"w{i}", "terran/scv") for i in range(12)],
        buildings=[building("cc", "terran/command_center")],
    )
    pipeline._maybe_run_macro(gs)
    assert calls == ["plan"]

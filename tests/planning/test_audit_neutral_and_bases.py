from game import GameCatalog
from planning import PlanningEngine, PlanningState, PlanningUnit


def test_neutral_resource_alone_does_not_trigger_enemy_defence():
    engine = PlanningEngine(GameCatalog.load_all())
    proposal = engine.advise(PlanningState(units=[PlanningUnit(type_ref="neutral/mineral_field", owner=-1)]))
    assert all(action.kind != "defend" for action in proposal.map_actions)
    assert not any("敌方单位" in line for line in proposal.rationale_zh)
    proposal = engine.advise(PlanningState(units=[PlanningUnit(type_ref="zerg/zergling", owner=1)]))
    assert any(action.kind == "defend" for action in proposal.map_actions)


def test_expansion_uses_each_races_initial_town_hall():
    engine = PlanningEngine(GameCatalog.load_all())
    for race, expected in (
        ("terran", "terran/command_center"),
        ("protoss", "protoss/nexus"),
        ("zerg", "zerg/hatchery"),
    ):
        proposal = engine.advise(PlanningState(race=race), focus="expand")
        assert any(
            action.type_ref == expected and action.reason == "扩张二矿" for action in proposal.production_actions
        )

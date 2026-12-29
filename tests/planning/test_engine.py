"""Planning engine deterministic solver tests."""

from __future__ import annotations

from game import GameCatalog
from planning import PlanningEngine, PlanningState, PlanningUnit


def _engine() -> PlanningEngine:
    return PlanningEngine(GameCatalog.load_all())


def _state(race: str = "terran", workers: int = 6, army: int = 0, supply_cap: int = 20) -> PlanningState:
    units = [
        PlanningUnit(type_ref=f"{race}/scv" if race == "terran" else f"{race}/probe", owner=0) for _ in range(workers)
    ]
    units += [PlanningUnit(type_ref="terran/marine", owner=0) for _ in range(army)]
    return PlanningState(
        race=race,
        minerals=500,
        vespene=100,
        supply_used=workers + army,
        supply_cap=supply_cap,
        units=units,
    )


def test_context_contains_regions() -> None:
    engine = _engine()
    ctx = engine.context()
    assert ctx["map_id"] == "default_plan"
    assert any(r["region_id"] == "main_base" for r in ctx["regions"])


def test_advise_suggests_workers_and_army_when_low() -> None:
    engine = _engine()
    proposal = engine.advise(_state(workers=4, army=0))
    actions = {a.type_ref: a for a in proposal.production_actions}
    assert "terran/scv" in actions
    assert "terran/marine" in actions
    assert proposal.rationale_zh


def test_advise_attack_focus() -> None:
    engine = _engine()
    proposal = engine.advise(_state(workers=20, army=12), focus="attack")
    assert any(a.kind == "attack" and a.region_id == "enemy_natural" for a in proposal.map_actions)
    assert proposal.tactic_ref == "bio_push"
    assert proposal.confidence >= 0.7


def test_advise_defend_focus() -> None:
    engine = _engine()
    proposal = engine.advise(_state(workers=20, army=12), focus="defend")
    assert any(a.kind == "defend" and a.region_id == "main_base" for a in proposal.map_actions)
    assert proposal.tactic_ref == "hold_ramp"


def test_resource_cost_lookup() -> None:
    engine = _engine()
    cost = engine.resource_cost("terran/marine")
    assert cost["minerals"] > 0
    assert engine.resource_cost("unknown/type") == {}


def test_advise_deterministic() -> None:
    engine = _engine()
    a = engine.advise(_state(workers=8, army=2), message="先防守")
    b = engine.advise(_state(workers=8, army=2), message="先防守")
    assert a.model_dump() == b.model_dump()

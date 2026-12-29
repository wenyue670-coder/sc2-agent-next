"""Tactics generator tests."""

from __future__ import annotations

from tactics import edit_strategy, generate_strategy, validate_strategy


def test_generate_terran_template_compiles() -> None:
    spec = generate_strategy("枪兵打带跑", race="terran")
    assert spec.race == ["terran"]
    assert validate_strategy(spec) == []
    assert spec.id.startswith("custom_terran_")


def test_generate_protoss_template_uses_stalker() -> None:
    spec = generate_strategy("追猎拉扯", race="protoss")
    assert validate_strategy(spec) == []
    kite = next(s for s in spec.steps if s.step_id == "kite")
    actions = [a for b in kite.branches for a in b.do if a.get("op") == "group_action"]
    assert actions
    assert actions[0]["kwargs"]["type"] == "protoss/stalker"


def test_generate_zerg_template_uses_roach() -> None:
    spec = generate_strategy("蟑螂拉扯", race="zerg")
    assert validate_strategy(spec) == []
    kite = next(s for s in spec.steps if s.step_id == "kite")
    actions = [a for b in kite.branches for a in b.do if a.get("op") == "group_action"]
    assert actions[0]["kwargs"]["type"] == "zerg/roach"


def test_edit_simple_param_fallback() -> None:
    spec = generate_strategy("追猎拉扯", race="protoss")
    edited = edit_strategy("把 min_units 改成 8", spec)
    assert edited.id == spec.id
    assert edited.params["min_units"].default == 8
    assert validate_strategy(edited) == []


def test_validate_rejects_invalid_strategy() -> None:
    errors = validate_strategy({"id": "bad", "initial_step": "missing", "steps": []})
    assert errors

"""Skill library tests."""

from __future__ import annotations

from agent import DEFAULT_SKILLS, SkillLibrary


def test_default_skill_library_contains_core_skills() -> None:
    ids = {s.id for s in DEFAULT_SKILLS}
    assert {"bio_push", "hold_ramp", "retreat", "tactics_generate", "tactics_edit", "set_param"} <= ids


def test_skill_library_match_builds_flow_patch() -> None:
    library = SkillLibrary()
    result = library.match("前压", "前压")
    assert result is not None
    assert result["action"] == "flow_patch"
    assert result["patch"]["strategy_ref"] == "bio_push"


def test_skill_library_match_tactics_generate() -> None:
    library = SkillLibrary()
    result = library.match("写一个虫族战术：小狗包夹", "写一个虫族战术：小狗包夹")
    assert result is not None
    assert result["action"] == "tactics_generate"
    assert result["race"] == "zerg"
    assert "小狗包夹" in result["description"]


def test_skill_library_describe_is_usable_for_llm_prompt() -> None:
    library = SkillLibrary()
    text = library.describe()
    assert "bio_push" in text
    assert "hold_ramp" in text
    assert "tactics_generate" in text

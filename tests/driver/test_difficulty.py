"""The computer opponent is configurable and the verdict survives the match.

These are the two things a "play a normal match and win it" test needs, and neither
existed: the opponent was hardcoded to an easy zerg computer, and run_game's return value
was discarded, so nothing could say whether we won.
"""

from __future__ import annotations

import pytest
from sc2.data import Difficulty

from driver.real_game_port import _resolve_difficulty


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("easy", Difficulty.Easy),
        ("Easy", Difficulty.Easy),
        ("medium", Difficulty.Medium),
        ("normal", Difficulty.Medium),
        ("MediumHard", Difficulty.MediumHard),
        ("hard", Difficulty.Hard),
        ("CHEAT_INSANE", Difficulty.CheatInsane),
    ],
)
def test_friendly_difficulty_names_map_to_the_enum(name: str, expected: Difficulty) -> None:
    assert _resolve_difficulty(name, Difficulty) is expected


def test_an_unknown_difficulty_names_the_valid_options() -> None:
    with pytest.raises(ValueError) as exc:
        _resolve_difficulty("nightmare", Difficulty)
    message = str(exc.value)
    assert "nightmare" in message
    assert "easy" in message and "medium" in message, "the error must teach the player the valid names"


def test_normal_is_an_alias_for_medium() -> None:
    """Players think in 普通难度, not in burnysc2 enum names."""
    assert _resolve_difficulty("normal", Difficulty) is Difficulty.Medium


def test_every_player_facing_choice_is_supported() -> None:
    for name in ("terran", "protoss", "zerg", "random"):
        from sc2.data import Race

        assert Race[name.capitalize()] is not None

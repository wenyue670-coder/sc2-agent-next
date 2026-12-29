"""Startup settings: explicit CLI arguments over saved setup-page values (ADR-0037).

The regression these guard against is U3: /setup saved strategy_ref / macro_enabled /
game_seconds and run.py silently dropped all three, while honouring race from the same
form. Making them apply is only safe if a form default can never impose a time limit.
"""

from __future__ import annotations

from core.user_config import UserConfig, resolve_startup_settings


def test_default_config_is_plain_normal_play() -> None:
    """A player who never touched /setup must get no strategy, no macro, no time limit."""
    settings = resolve_startup_settings(UserConfig())
    assert settings.strategy_ref is None
    assert settings.macro_enabled is False
    assert settings.game_seconds is None
    assert settings.race == "terran"


def test_saved_strategy_applies_when_cli_is_silent() -> None:
    saved = UserConfig(strategy_ref="worker_rush")
    assert resolve_startup_settings(saved).strategy_ref == "worker_rush"


def test_cli_strategy_beats_saved() -> None:
    saved = UserConfig(strategy_ref="worker_rush")
    assert resolve_startup_settings(saved, strategy_ref="bio_push").strategy_ref == "bio_push"


def test_empty_saved_strategy_means_no_auto_execution() -> None:
    """The form's first option is "", which must not become a strategy id."""
    assert resolve_startup_settings(UserConfig(strategy_ref="")).strategy_ref is None


def test_saved_macro_applies_and_no_macro_forces_it_off() -> None:
    saved = UserConfig(macro_enabled=True)
    assert resolve_startup_settings(saved).macro_enabled is True
    assert resolve_startup_settings(saved, no_macro=True).macro_enabled is False
    assert resolve_startup_settings(saved, macro=True, no_macro=True).macro_enabled is False


def test_macro_flag_turns_it_on_over_saved_off() -> None:
    assert resolve_startup_settings(UserConfig(macro_enabled=False), macro=True).macro_enabled is True


def test_saved_game_seconds_applies_only_when_positive() -> None:
    assert resolve_startup_settings(UserConfig(game_seconds=180)).game_seconds == 180
    assert resolve_startup_settings(UserConfig(game_seconds=0)).game_seconds is None
    assert resolve_startup_settings(UserConfig(game_seconds=-1)).game_seconds is None


def test_zero_is_the_default_so_saving_the_form_cannot_impose_a_time_limit() -> None:
    """The form used to persist 120 by default; that must never cut a normal game short."""
    assert UserConfig().game_seconds == 0
    assert resolve_startup_settings(UserConfig()).game_seconds is None


def test_cli_game_seconds_beats_saved() -> None:
    saved = UserConfig(game_seconds=180)
    assert resolve_startup_settings(saved, game_seconds=15).game_seconds == 15


def test_race_and_group_type_fall_back_to_saved_then_yield_to_cli() -> None:
    saved = UserConfig(race="zerg", group_type_ref="zerg/drone")
    fallback = resolve_startup_settings(saved)
    assert (fallback.race, fallback.group_type_ref) == ("zerg", "zerg/drone")
    override = resolve_startup_settings(saved, race="protoss", group_type_ref="protoss/probe")
    assert (override.race, override.group_type_ref) == ("protoss", "protoss/probe")


def test_macro_interval_falls_back_to_saved() -> None:
    assert resolve_startup_settings(UserConfig(macro_interval=5.0)).macro_interval == 5.0
    assert resolve_startup_settings(UserConfig(macro_interval=5.0), macro_interval=1.5).macro_interval == 1.5


def test_overlay_is_true_if_either_side_asks_for_it() -> None:
    assert resolve_startup_settings(UserConfig(overlay=True)).overlay is True
    assert resolve_startup_settings(UserConfig(overlay=False), overlay=True).overlay is True
    assert resolve_startup_settings(UserConfig(overlay=False)).overlay is False

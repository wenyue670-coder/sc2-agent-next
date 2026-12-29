"""T29: the benchmark gate must prove samples/environment comparable before comparing."""

from __future__ import annotations

import copy
import json

import pytest

from tools.benchmark import compare_documents, compare_paths


def _game(
    index: int = 0,
    *,
    race: str = "terran",
    strategy: str = "worker_rush",
    result: str | None = "Victory",
    errors: int = 0,
    crash: str | None = None,
    seconds: float = 420.0,
) -> dict:
    return {
        "index": index,
        "race": race,
        "strategy_ref": strategy,
        "result": result,
        "game_seconds": seconds,
        "frames": 100,
        "intents": 5,
        "apply_errors": errors,
        "strategy_exit": None,
        "supply_blocked_frames": 0,
        "crash": crash,
    }


def _doc(
    *,
    games: list[dict] | None = None,
    mode: str = "live",
    winrate: float | None = 0.5,
    errors: int = 0,
    crashes: int = 0,
    map_name: str = "AcropolisLE",
    difficulty: str = "easy",
    game_seconds: int = 420,
    macro_enabled: bool = False,
) -> dict:
    if games is None:
        total = 10
        wins = round((winrate or 0.0) * total)
        games = [
            _game(
                index,
                result="Victory" if index < wins else "Defeat",
                errors=errors if index == 0 else 0,
                crash="RuntimeError: controlled" if index < crashes else None,
            )
            for index in range(total)
        ]
    meta = {
        "mode": mode,
        "map": map_name,
        "difficulty": difficulty,
        "game_seconds": game_seconds,
        "macro_enabled": macro_enabled,
        "games": len(games),
    }
    # T29A requires internal consistency: derive the summary from the same per-game samples
    # rather than asserting arbitrary winrate/error/crash values on top of them.
    results = [game["result"] for game in games if game.get("result")]
    wins = sum(1 for result in results if str(result).lower() == "victory")
    summary = {
        "winrate": round(wins / len(results), 3) if results else None,
        "avg_game_seconds": 400.0,
        "crashes": sum(1 for game in games if game.get("crash")),
        "apply_errors_total": sum(int(game.get("apply_errors") or 0) for game in games),
        "ci95_winrate": None,
    }
    return {"meta": meta, "games": games, "summary": summary}


def _offline_doc() -> dict:
    game = {
        "index": 0,
        "result": None,
        "game_seconds": 120.0,
        "wall_seconds": 1.0,
        "frames": 11,
        "intents": 0,
        "apply_errors": 0,
        "strategy_exit": None,
        "supply_blocked_frames": 0,
        "crash": None,
        "payloads": 11,
    }
    return {
        "meta": {"mode": "offline", "fixture": "x.json", "race": "terran", "strategy_ref": "worker_rush", "games": 1},
        "games": [game],
        "summary": {
            "winrate": None,
            "avg_game_seconds": 120.0,
            "crashes": 0,
            "apply_errors_total": 0,
            "ci95_winrate": None,
        },
    }


def _incomparable(baseline: dict, candidate: dict) -> str:
    ok, failures = compare_documents(baseline, candidate)
    assert ok is False
    text = " ".join(failures)
    assert "not comparable" in text
    return text


def test_empty_games_samples_are_not_comparable() -> None:
    text = _incomparable(_doc(games=[], winrate=1.0, errors=0), _doc())
    assert "games" in text or "sample" in text


def test_missing_error_metric_is_not_treated_as_zero() -> None:
    baseline = _doc(errors=0)
    del baseline["summary"]["apply_errors_total"]
    text = _incomparable(baseline, _doc(errors=5))
    assert "apply_errors_total" in text and "missing" in text


def test_missing_winrate_metric_is_not_treated_as_zero() -> None:
    baseline = _doc()
    del baseline["summary"]["winrate"]
    text = _incomparable(baseline, _doc(winrate=0.2))
    assert "winrate" in text and "missing" in text


def test_missing_mode_is_not_comparable() -> None:
    baseline = _doc()
    del baseline["meta"]["mode"]
    text = _incomparable(baseline, _doc())
    assert "mode" in text


@pytest.mark.parametrize(
    "key,value",
    [("map", "OtherLE"), ("difficulty", "hard"), ("game_seconds", 300), ("macro_enabled", True)],
)
def test_environment_changes_are_not_comparable(key: str, value: object) -> None:
    candidate = _doc()
    candidate["meta"][key] = value
    text = _incomparable(_doc(), candidate)
    assert key in text


def test_same_total_games_but_different_strata_are_not_comparable() -> None:
    baseline = _doc(games=[_game(0, race="terran"), _game(1, race="protoss")])
    candidate = _doc(games=[_game(0, race="terran"), _game(1, race="terran")])
    text = _incomparable(baseline, candidate)
    assert "stratified" in text


def test_meta_matrix_is_not_trusted_over_per_game_samples() -> None:
    # Merged/per-game documents can carry a stale meta.matrix; the gate must derive strata
    # from per-game race/strategy_ref fields instead of trusting the declared matrix.
    declared = [{"race": "terran", "strategy_ref": "worker_rush", "games": 1}]
    baseline = _doc(games=[_game(0, race="terran")])
    candidate = _doc(games=[_game(0, race="protoss")])
    baseline["meta"]["matrix"] = declared
    candidate["meta"]["matrix"] = declared
    text = _incomparable(baseline, candidate)
    assert "stratified" in text


def test_offline_document_is_not_compared_to_live_winrate() -> None:
    text = _incomparable(_offline_doc(), _doc())
    assert "mode" in text or "offline" in text


def test_two_offline_documents_compare_without_winrate() -> None:
    ok, failures = compare_documents(_offline_doc(), _offline_doc())
    assert ok is True
    assert failures == []


def test_valid_comparable_run_passes() -> None:
    ok, failures = compare_documents(_doc(), _doc())
    assert ok is True
    assert failures == []


def test_winrate_regression_still_fails_on_comparable_samples() -> None:
    ok, failures = compare_documents(_doc(winrate=0.8), _doc(winrate=0.2))
    assert ok is False
    assert any("winrate" in failure for failure in failures)
    assert all(not failure.startswith("not comparable") for failure in failures)


def test_zero_baseline_error_increase_still_fails() -> None:
    ok, failures = compare_documents(_doc(errors=0), _doc(errors=1))
    assert ok is False
    assert any("apply_errors" in failure for failure in failures)


def test_per_game_average_errors_is_reported(capsys) -> None:
    compare_documents(_doc(errors=0), _doc(errors=0))
    output = capsys.readouterr().out
    assert "avg apply_errors/game" in output


def test_unknown_results_are_preserved_not_reinterpreted() -> None:
    baseline = _doc(games=[_game(0, result="unknown")])
    candidate = _doc(games=[_game(0, result=None)])
    before = copy.deepcopy((baseline, candidate))
    compare_documents(baseline, candidate)
    assert (baseline, candidate) == before
    assert baseline["games"][0]["result"] == "unknown"
    assert candidate["games"][0]["result"] is None


def test_cli_distinguishes_not_comparable_from_regression(work_dir, capsys) -> None:
    baseline = work_dir / "baseline.json"
    incomparable = work_dir / "incomparable.json"
    regression = work_dir / "regression.json"
    baseline.write_text(json.dumps(_doc()), encoding="utf-8")
    changed_env = _doc()
    changed_env["meta"]["map"] = "OtherLE"
    incomparable.write_text(json.dumps(changed_env), encoding="utf-8")
    regression.write_text(json.dumps(_doc(winrate=0.0)), encoding="utf-8")

    assert compare_paths(baseline, incomparable) == 1
    assert "compare: not comparable" in capsys.readouterr().out
    assert compare_paths(baseline, regression) == 1
    assert "compare: regression(s) detected" in capsys.readouterr().out

"""T29A: malformed or internally inconsistent benchmark data must fail closed."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tools.benchmark import compare_documents, compare_paths, run_offline

ROOT = Path(__file__).resolve().parents[2]


def _doc(*, wins: int = 1, n: int = 2, errors: int = 0, crashes: int = 0) -> dict:
    games = [
        {
            "index": i,
            "race": "terran",
            "strategy_ref": "worker_rush",
            "result": "Victory" if i < wins else "Defeat",
            "game_seconds": 400.0,
            "frames": 100,
            "intents": 5,
            "apply_errors": errors if i == 0 else 0,
            "crash": "RuntimeError: controlled" if i < crashes else None,
        }
        for i in range(n)
    ]
    return {
        "meta": {
            "mode": "live",
            "map": "AcropolisLE",
            "difficulty": "easy",
            "game_seconds": 420,
            "macro_enabled": False,
            "games": n,
        },
        "games": games,
        "summary": {
            "winrate": round(wins / n, 3),
            "apply_errors_total": errors,
            "crashes": crashes,
        },
    }


def _assert_incomparable(baseline: dict, candidate: dict) -> None:
    ok, failures = compare_documents(baseline, candidate)
    assert ok is False
    assert failures and all(failure.startswith("not comparable:") for failure in failures)


def test_unknown_equal_modes_return_incomparable_instead_of_keyerror() -> None:
    baseline, candidate = _doc(), _doc()
    baseline["meta"]["mode"] = candidate["meta"]["mode"] = "unsupported"
    _assert_incomparable(baseline, candidate)


@pytest.mark.parametrize(
    "metric,value",
    [
        ("winrate", float("nan")),
        ("winrate", float("inf")),
        ("winrate", float("-inf")),
        ("winrate", -0.1),
        ("winrate", 1.1),
        ("winrate", True),
        ("apply_errors_total", -1),
        ("apply_errors_total", True),
        ("crashes", -1),
        ("crashes", True),
    ],
)
def test_invalid_summary_metric_domains_are_rejected(metric: str, value: object) -> None:
    candidate = _doc()
    candidate["summary"][metric] = value
    _assert_incomparable(_doc(), candidate)


@pytest.mark.parametrize(
    "metric,value",
    [
        ("apply_errors", None),
        ("apply_errors", True),
        ("apply_errors", -1),
        ("apply_errors", 0.5),
        ("game_seconds", None),
        ("game_seconds", float("nan")),
        ("game_seconds", -1),
        ("game_seconds", True),
        ("race", None),
        ("race", ""),
        ("strategy_ref", None),
        ("strategy_ref", " "),
        ("result", {}),
        ("crash", 0),
    ],
)
def test_invalid_per_game_values_are_rejected_even_on_both_sides(metric: str, value: object) -> None:
    baseline, candidate = _doc(), _doc()
    baseline["games"][0][metric] = value
    candidate["games"][0][metric] = value
    _assert_incomparable(baseline, candidate)


@pytest.mark.parametrize(
    "key,value",
    [("map", None), ("difficulty", ""), ("game_seconds", 0), ("macro_enabled", 0), ("games", True)],
)
def test_matching_invalid_live_environment_is_not_validated_by_equality(key: str, value: object) -> None:
    baseline, candidate = _doc(), _doc()
    baseline["meta"][key] = candidate["meta"][key] = value
    _assert_incomparable(baseline, candidate)


@pytest.mark.parametrize("inconsistency", ["errors", "crashes", "winrate", "null-winrate"])
def test_summary_must_agree_with_its_own_per_game_samples(inconsistency: str) -> None:
    candidate = _doc()
    if inconsistency == "errors":
        candidate["games"][0]["apply_errors"] = 100
    elif inconsistency == "crashes":
        candidate["games"][0]["crash"] = "RuntimeError: boom"
    elif inconsistency == "winrate":
        candidate["summary"]["winrate"] = 1.0
    else:
        candidate["summary"]["winrate"] = None
    _assert_incomparable(_doc(), candidate)


@pytest.mark.parametrize("invalid_case", ["unknown-mode", "nan-winrate"])
def test_cli_reports_invalid_data_without_traceback(tmp_path: Path, capsys, invalid_case: str) -> None:
    baseline, candidate = _doc(), _doc()
    if invalid_case == "unknown-mode":
        baseline["meta"]["mode"] = candidate["meta"]["mode"] = "unsupported"
    else:
        candidate["summary"]["winrate"] = float("nan")
    before, after = tmp_path / "before.json", tmp_path / "after.json"
    before.write_text(json.dumps(baseline), encoding="utf-8")
    after.write_text(json.dumps(candidate), encoding="utf-8")
    assert compare_paths(before, after) == 1
    output = capsys.readouterr()
    assert "compare: not comparable" in output.out
    assert "compare: OK" not in output.out
    assert "Traceback" not in output.out + output.err


@pytest.mark.parametrize(
    "before,after,expected", [(0, 0, True), (0, 1, False), (0, 999, False), (10, 12, True), (10, 13, False)]
)
def test_zero_and_nonzero_error_rules_still_apply_to_consistent_data(before, after, expected) -> None:
    ok, failures = compare_documents(_doc(errors=before), _doc(errors=after))
    assert ok is expected
    assert all(not failure.startswith("not comparable:") for failure in failures)


def test_a_consistent_winrate_drop_is_a_regression_not_bad_data() -> None:
    ok, failures = compare_documents(_doc(wins=8, n=10), _doc(wins=2, n=10))
    assert ok is False
    assert any("winrate" in failure for failure in failures)
    assert all(not failure.startswith("not comparable:") for failure in failures)


def test_a_consistent_crash_is_a_regression_not_bad_data() -> None:
    ok, failures = compare_documents(_doc(), _doc(crashes=1))
    assert ok is False
    assert any("crashes" in failure for failure in failures)
    assert all(not failure.startswith("not comparable:") for failure in failures)


def test_no_results_still_allow_non_winrate_comparison_without_mutation() -> None:
    baseline, candidate = _doc(), _doc()
    for document in (baseline, candidate):
        for game in document["games"]:
            game["result"] = None
        document["summary"]["winrate"] = None
    snapshot = copy.deepcopy((baseline, candidate))
    assert compare_documents(baseline, candidate) == (True, [])
    assert (baseline, candidate) == snapshot


def test_unknown_result_strings_are_preserved_with_existing_summary_semantics() -> None:
    baseline, candidate = _doc(), _doc()
    for document in (baseline, candidate):
        for game in document["games"]:
            game["result"] = "unknown"
        # Preserve the existing producer's summary convention; this card does not
        # redefine which result strings enter the winrate denominator.
        document["summary"]["winrate"] = 0.0
    snapshot = copy.deepcopy((baseline, candidate))
    assert compare_documents(baseline, candidate) == (True, [])
    assert (baseline, candidate) == snapshot


def test_actual_offline_producer_still_emits_comparable_data() -> None:
    document = run_offline(frames_path=ROOT / "tests/fixtures/real_snapshots/terran_macro.json", frames=3)
    assert compare_documents(document, copy.deepcopy(document)) == (True, [])

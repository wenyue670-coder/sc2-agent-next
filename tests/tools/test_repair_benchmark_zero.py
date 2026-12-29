import pytest

from tools.benchmark import compare_documents


@pytest.mark.parametrize(
    "before,after,expected",
    [(0, 0, True), (0, 1, False), (0, 999, False), (10, 12, True), (10, 13, False)],
)
def test_error_regression_zero_baseline(before, after, expected):
    # T29 upgraded the input schema: a valid live document needs real per-game samples and
    # environment metadata. The zero-baseline rule itself is deliberately unchanged.
    def doc(n):
        game = {
            "index": 0,
            "race": "terran",
            "strategy_ref": "worker_rush",
            "result": "Defeat",
            "game_seconds": 420.0,
            "frames": 100,
            "intents": 5,
            "apply_errors": n,
            "strategy_exit": None,
            "supply_blocked_frames": 0,
            "crash": None,
        }
        return {
            "meta": {
                "mode": "live",
                "map": "map",
                "difficulty": "easy",
                "game_seconds": 420,
                "macro_enabled": False,
                "games": 1,
            },
            "games": [game],
            "summary": {
                "winrate": 0.0,
                "avg_game_seconds": 420.0,
                "crashes": 0,
                "apply_errors_total": n,
                "ci95_winrate": None,
            },
        }

    ok, failures = compare_documents(doc(before), doc(after))
    assert ok is expected
    if not expected:
        assert any("apply_errors" in x for x in failures)

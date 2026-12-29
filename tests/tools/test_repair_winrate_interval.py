import pytest

from tools.benchmark import _summary


@pytest.mark.parametrize("wins,expected", [(0, [0.0, 0.161]), (10, [0.299, 0.701]), (20, [0.839, 1.0])])
def test_boundary_and_middle_intervals(wins, expected):
    games = [{"result": "Victory" if i < wins else "Defeat"} for i in range(20)]
    assert _summary(games)["ci95_winrate"] == pytest.approx(expected, abs=0.001)


def test_no_result_or_single_result_is_not_a_fake_interval():
    assert _summary([])["ci95_winrate"] is None
    assert _summary([{"result": None}])["winrate"] is None
    assert _summary([{"result": "Defeat"}])["ci95_winrate"] is None

"""E1: the benchmark harness runs headlessly on captured frames and compares results.

Offline mode must not need SC2: it replays RawGameState frames through LivePipeline with no
GamePort (so no intents are submitted) and proves the frame pipeline survives.  Compare mode
is the merge gate, so it must exit non-zero on regressions instead of printing a table.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.benchmark import (
    compare_documents,
    compare_paths,
    load_offline_frames,
    main,
    merge_directory,
    merge_documents,
    parse_matrix,
    raw_state_from_payload,
    run_offline,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "real_snapshots" / "terran_macro.json"


def test_raw_state_adapter_reads_the_captured_frame_shape() -> None:
    payloads = json.loads(FIXTURE.read_text(encoding="utf-8"))
    raw = raw_state_from_payload(payloads[0])
    assert raw.seq == payloads[0]["seq"]
    assert raw.game_time == payloads[0]["game_time"]
    assert raw.tick == payloads[0]["tick"]
    assert raw.players
    assert all(isinstance(unit.owner, int) for unit in raw.units)
    assert raw.buildings
    assert raw.upgrades == tuple(payloads[0].get("upgrades") or ())


def test_offline_benchmark_replays_frames_without_a_game_port(work_dir: Path) -> None:
    out = work_dir / "bench-offline.json"
    document = run_offline(frames_path=FIXTURE, frames=3, out=out)
    assert document["meta"]["mode"] == "offline"
    assert document["meta"]["frames_requested"] == 3
    game = document["games"][0]
    assert game["frames"] == 3
    assert game["payloads"] == 3
    assert game["intents"] == 0, "offline has no port, so nothing is submitted"
    assert game["crash"] is None
    assert game["wall_seconds"] < 30, "the offline mode must stay cheap enough for CI"
    assert out.is_file()
    on_disk = json.loads(out.read_text(encoding="utf-8"))
    assert on_disk["summary"]["apply_errors_total"] == 0


def test_load_offline_frames_respects_the_limit() -> None:
    frames = load_offline_frames(FIXTURE, 2)
    assert len(frames) == 2


def test_cli_offline_mode_writes_json(work_dir: Path) -> None:
    out = work_dir / "cli.json"
    assert main(["--offline", "--frames", "2", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["games"][0]["frames"] == 2


def test_live_mode_requires_game_seconds() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--games", "2"])
    assert exc.value.code == 2


def test_live_mode_rejects_games_plus_matrix() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--games", "2", "--matrix", "terran:worker_rush:2", "--game-seconds", "60"])
    assert exc.value.code == 2


def test_matrix_parser_rejects_bad_entries() -> None:
    assert parse_matrix("terran:worker_rush:2,protoss:worker_rush:1") == [
        ("terran", "worker_rush", 2),
        ("protoss", "worker_rush", 1),
    ]
    with pytest.raises(ValueError):
        parse_matrix("terran:worker_rush")


def _live_game(index: int, *, result: str, errors: int = 0, crash: str | None = None) -> dict:
    return {
        "index": index,
        "race": "terran",
        "strategy_ref": "worker_rush",
        "result": result,
        "game_seconds": 400.0,
        "frames": 100,
        "intents": 5,
        "apply_errors": errors,
        "strategy_exit": None,
        "supply_blocked_frames": 0,
        "crash": crash,
    }


def _doc(winrate: float | None, errors: int, crashes: int = 0, map_name: str = "AcropolisLE") -> dict:
    # T29/T29A: a gate document needs real per-game samples, and its summary must agree
    # with them.  Ten games express the old 0.5/0.6/0.3 win rates exactly (5/6/3 wins).
    total = 10
    wins = round((winrate or 0.0) * total)
    games = [
        _live_game(
            index,
            result="Victory" if index < wins else "Defeat",
            errors=errors if index == 0 else 0,
            crash="RuntimeError: controlled" if index < crashes else None,
        )
        for index in range(total)
    ]
    return {
        "meta": {
            "mode": "live",
            "map": map_name,
            "difficulty": "easy",
            "game_seconds": 420,
            "macro_enabled": False,
            "games": len(games),
        },
        "games": games,
        "summary": {
            "winrate": round(wins / total, 3),
            "avg_game_seconds": 400.0,
            "crashes": crashes,
            "apply_errors_total": errors,
            "ci95_winrate": None,
        },
    }


def test_compare_accepts_equal_or_better_runs() -> None:
    ok, failures = compare_documents(_doc(0.5, 4), _doc(0.6, 3))
    assert ok is True
    assert failures == []


def test_compare_rejects_a_winrate_drop() -> None:
    ok, failures = compare_documents(_doc(0.6, 2), _doc(0.3, 2))
    assert ok is False
    assert any("winrate" in failure for failure in failures)


def test_compare_rejects_more_apply_errors_and_crashes() -> None:
    ok, failures = compare_documents(_doc(0.6, 10), _doc(0.6, 20, crashes=1))
    assert ok is False
    assert any("apply_errors" in failure for failure in failures)
    assert any("crashes" in failure for failure in failures)


def test_compare_paths_exits_non_zero_on_regression(work_dir: Path) -> None:
    baseline = work_dir / "baseline.json"
    candidate = work_dir / "candidate.json"
    baseline.write_text(json.dumps(_doc(0.6, 2)), encoding="utf-8")
    candidate.write_text(json.dumps(_doc(0.3, 2)), encoding="utf-8")
    assert compare_paths(baseline, candidate) == 1
    assert compare_paths(baseline, baseline) == 0


def _game_doc(index: int, result: str, errors: int = 0) -> dict:
    return {
        "meta": {"mode": "live", "map": "AcropolisLE", "difficulty": "easy", "games": 1},
        "games": [
            {
                "index": 0,
                "result": result,
                "game_seconds": 420.0,
                "frames": 100,
                "intents": 5,
                "apply_errors": errors,
                "crash": None,
            }
        ],
        "summary": {"winrate": None, "crashes": 0, "apply_errors_total": errors},
    }


def test_merge_documents_renumbers_and_summarizes(work_dir: Path) -> None:
    first = work_dir / "game-1.json"
    second = work_dir / "game-2.json"
    first.write_text(json.dumps(_game_doc(1, "Victory", errors=1)), encoding="utf-8")
    second.write_text(json.dumps(_game_doc(2, "Defeat", errors=2)), encoding="utf-8")
    out = work_dir / "merged.json"
    merged = merge_documents([second, first], out=out)  # order-independent: sorted by path
    assert [game["index"] for game in merged["games"]] == [0, 1]
    assert merged["meta"]["games"] == 2
    assert merged["meta"]["merged_from"] == ["game-1.json", "game-2.json"]
    assert merged["summary"]["apply_errors_total"] == 3
    assert merged["summary"]["crashes"] == 0
    assert out.is_file()


def test_merge_directory_glob_and_missing(work_dir: Path) -> None:
    (work_dir / "20261019-game-1.json").write_text(json.dumps(_game_doc(1, "Victory")), encoding="utf-8")
    (work_dir / "ignored.json").write_text("{}", encoding="utf-8")
    out = work_dir / "final.json"
    merged = merge_directory(work_dir, "20261019-game-*.json", out=out)
    assert merged["meta"]["games"] == 1
    with pytest.raises(FileNotFoundError):
        merge_directory(work_dir, "nope-*.json", out=out)


def test_merge_cli_writes_output(work_dir: Path) -> None:
    (work_dir / "game-1.json").write_text(json.dumps(_game_doc(1, "Victory")), encoding="utf-8")
    out = work_dir / "cli-merged.json"
    assert main(["--merge-dir", str(work_dir), "--merge-glob", "game-*.json", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["meta"]["games"] == 1

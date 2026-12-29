"""Headless benchmark harness (E1): a benchmark without the cockpit.

Three modes:

* ``--offline`` replays captured RawGameState frames through LivePipeline with no port.
  Offline means no intents are submitted (there is no GamePort), so the asserts are "did the
  frame pipeline run and produce flow/events payloads", not "did orders go out".
* live mode (``--games`` or ``--matrix``) starts real SC2 games headlessly and records the
  per-game metrics below.  ``--game-seconds`` is mandatory here: config.json defaults to 0
  (unlimited) and a real match can run for 6+ minutes.
* ``--compare baseline candidate`` prints metric deltas and exits 1 when a threshold is
  exceeded, so a benchmark can gate a merge.

The JSON schema is deliberately stable; ``docs/STATUS.md`` and the E2 milestone consume it.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game.coordinates import GridPos, Placement, Point2  # noqa: E402
from game.state import BuildingInstance, PlayerState, RawGameState, UnitInstance  # noqa: E402

DEFAULT_MATRIX = "terran:worker_rush:7,protoss:worker_rush:7,zerg:worker_rush:6"
DEFAULT_FRAMES = 11
DEFAULT_GAME_SECONDS = 420
DEFAULT_MAP = "AcropolisLE"
DEFAULT_DIFFICULTY = "easy"


# ---------------------------------------------------------------------------
# Frame adapter (offline): captured JSON -> RawGameState
# ---------------------------------------------------------------------------


def _point(data: Any) -> Point2:
    if isinstance(data, dict):
        return Point2(float(data.get("x", 0.0)), float(data.get("y", 0.0)))
    if isinstance(data, (tuple, list)) and len(data) >= 2:
        return Point2(float(data[0]), float(data[1]))
    return Point2(0.0, 0.0)


def _unit_from(data: dict[str, Any]) -> UnitInstance:
    return UnitInstance(
        unit_ref=str(data["unit_ref"]),
        type_ref=str(data["type_ref"]),
        owner=int(data.get("owner", 0)),
        pos=_point(data.get("pos")),
        hp=float(data.get("hp", 1.0)),
        hp_max=float(data.get("hp_max", 1.0)) or 1.0,
        progress=float(data.get("progress", 1.0)),
        production=dict(data.get("production") or {}),
        flags=frozenset(str(flag) for flag in (data.get("flags") or ())),
        orders=tuple(data.get("orders") or ()),
    )


def _building_from(data: dict[str, Any]) -> BuildingInstance:
    placement = data.get("placement") or {}
    tl = placement.get("tl") or {"x": 0, "y": 0}
    return BuildingInstance(
        building_ref=str(data["building_ref"]),
        type_ref=str(data["type_ref"]),
        owner=int(data.get("owner", 0)),
        placement=Placement.explicit(GridPos(int(tl["x"]), int(tl["y"])), int(placement.get("size", 1) or 1)),
        hp=float(data.get("hp", 1.0)),
        hp_max=float(data.get("hp_max", 1.0)) or 1.0,
        progress=float(data.get("progress", 1.0)),
        production=dict(data.get("production") or {}),
    )


def raw_state_from_payload(payload: dict[str, Any]) -> RawGameState:
    """Adapter the verification flagged as missing: the fixture is raw JSON, the pipeline
    consumes RawGameState (the existing tests/support loader returns GameState)."""
    players: dict[int, PlayerState] = {}
    for pid, player in (payload.get("players") or {}).items():
        players[int(pid)] = PlayerState(
            player_id=int(pid),
            race=str(player.get("race", "terran")),
            minerals=int(player.get("minerals", 0)),
            vespene=int(player.get("vespene", 0)),
            supply_used=int(player.get("supply_used", 0)),
            supply_cap=int(player.get("supply_cap", 0)),
        )
    return RawGameState(
        seq=int(payload.get("seq", 0)),
        game_time=float(payload.get("game_time", 0.0)),
        tick=int(payload.get("tick", 0)),
        players=players,
        units=tuple(_unit_from(unit) for unit in payload.get("units") or ()),
        buildings=tuple(_building_from(building) for building in payload.get("buildings") or ()),
        map_layers={},
        upgrades=tuple(payload.get("upgrades") or ()),
    )


def load_offline_frames(path: Path, limit: int) -> list[RawGameState]:
    payloads = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payloads, list):
        raise ValueError(f"{path} must contain a JSON array of raw frames")
    return [raw_state_from_payload(payload) for payload in payloads[:limit]]


# ---------------------------------------------------------------------------
# Metrics helpers
# ---------------------------------------------------------------------------


def _git_head() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() or "unknown"


def _meta(mode: str, **extra: Any) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "timestamp": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "mode": mode,
        "git_head": _git_head(),
    }
    meta.update(extra)
    return meta


def _wilson_interval(wins: int, n: int, *, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for ``wins`` successes out of ``n``, clamped to [0, 1].

    The normal approximation collapsed at the boundaries (0/20 -> [0, 0], 20/20 -> [1, 1]),
    which falsely implies certainty; the Wilson interval stays honest there.
    """
    p = wins / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return max(0.0, min(1.0, center - half)), max(0.0, min(1.0, center + half))


def _summary(games: list[dict[str, Any]]) -> dict[str, Any]:
    results = [game["result"] for game in games if game.get("result")]
    wins = sum(1 for result in results if str(result).lower() == "victory")
    game_seconds = [float(game["game_seconds"]) for game in games if game.get("game_seconds")]
    winrate = (wins / len(results)) if results else None
    ci95: list[float] | None = None
    if winrate is not None and len(results) >= 2:
        ci95 = [round(bound, 3) for bound in _wilson_interval(wins, len(results))]
    return {
        "winrate": round(winrate, 3) if winrate is not None else None,
        "avg_game_seconds": round(sum(game_seconds) / len(game_seconds), 1) if game_seconds else None,
        "crashes": sum(1 for game in games if game.get("crash")),
        "apply_errors_total": sum(int(game.get("apply_errors") or 0) for game in games),
        "ci95_winrate": ci95,
    }


def _write(out: Path, document: dict[str, Any]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Offline mode
# ---------------------------------------------------------------------------


def run_offline(
    *,
    frames_path: Path,
    frames: int = DEFAULT_FRAMES,
    out: Path | None = None,
    race: str = "terran",
    strategy_ref: str = "worker_rush",
) -> dict[str, Any]:
    from core.live_pipeline import LivePipeline, LivePipelineConfig

    raw_frames = load_offline_frames(frames_path, frames)
    pipeline = LivePipeline(
        LivePipelineConfig(
            race=race,
            strategy_ref=strategy_ref,
            group_type_ref={
                "terran": "terran/scv",
                "protoss": "protoss/probe",
                "zerg": "zerg/drone",
            }.get(race, "terran/scv"),
            macro_enabled=False,
        )
    )
    frames_processed = 0
    payloads = 0
    supply_blocked_frames = 0
    crash: str | None = None
    started = time.monotonic()
    for raw in raw_frames:
        try:
            payload = pipeline.on_raw_state(raw)
        except Exception as exc:  # noqa: BLE001 - the benchmark records, it does not repair
            crash = f"{type(exc).__name__}: {exc}"
            break
        frames_processed += 1
        if isinstance(payload, dict):
            payloads += 1
        player = raw.players.get(0)
        if player is not None and player.supply_cap > 0 and player.supply_used >= player.supply_cap:
            supply_blocked_frames += 1
    wall_seconds = round(time.monotonic() - started, 3)
    game_seconds = raw_frames[frames_processed - 1].game_time if frames_processed else 0.0
    game = {
        "index": 0,
        "result": None,
        "game_seconds": game_seconds,
        "wall_seconds": wall_seconds,
        "frames": frames_processed,
        "intents": 0,  # no GamePort offline: intents are not submitted by design
        "apply_errors": 0,
        "strategy_exit": None,
        "supply_blocked_frames": supply_blocked_frames,
        "crash": crash,
        "payloads": payloads,
    }
    document = {
        "meta": _meta(
            "offline",
            frames_requested=frames,
            frames_available=len(raw_frames),
            fixture=str(frames_path),
            race=race,
            strategy_ref=strategy_ref,
            games=1,
        ),
        "games": [game],
        "summary": _summary([game]),
    }
    if out is not None:
        _write(out, document)
    print(
        f"offline: {frames_processed}/{frames} frames, payloads={payloads}, "
        f"crash={crash or 'none'}, wall={wall_seconds:.2f}s"
    )
    return document


# ---------------------------------------------------------------------------
# Live mode (real SC2; needs a normal token and a display-capable host)
# ---------------------------------------------------------------------------


def parse_matrix(text: str) -> list[tuple[str, str, int]]:
    entries: list[tuple[str, str, int]] = []
    for item in text.split(","):
        parts = item.strip().split(":")
        if len(parts) != 3:
            raise ValueError(f"matrix entry must be race:strategy:games, got {item!r}")
        race, strategy_ref, games = parts
        entries.append((race, strategy_ref, int(games)))
    return entries


def run_live(
    *,
    entries: list[tuple[str, str, int]],
    map_name: str,
    difficulty: str,
    game_seconds: int,
    macro_enabled: bool,
    out: Path | None = None,
) -> dict[str, Any]:
    from core.live_pipeline import LivePipeline, LivePipelineConfig
    from driver import RealSc2GamePort

    games: list[dict[str, Any]] = []
    group_type_ref = {"terran": "terran/scv", "protoss": "protoss/probe", "zerg": "zerg/drone"}
    index = 0
    for race, strategy_ref, count in entries:
        for _ in range(count):
            pipeline = LivePipeline(
                LivePipelineConfig(
                    game_seconds=game_seconds,
                    map_name=map_name,
                    race=race,
                    opponent_race="zerg",
                    difficulty=difficulty,
                    strategy_ref=strategy_ref,
                    group_type_ref=group_type_ref.get(race, "terran/scv"),
                    macro_enabled=macro_enabled,
                )
            )
            frames = {"count": 0}
            intents = {"count": 0}
            supply_blocked = {"count": 0}

            def _sink(
                raw: Any, frames: dict = frames, supply_blocked: dict = supply_blocked, pipeline: Any = pipeline
            ) -> None:
                frames["count"] += 1
                player = raw.players.get(0)
                if player is not None and player.supply_cap > 0 and player.supply_used >= player.supply_cap:
                    supply_blocked["count"] += 1
                pipeline.on_raw_state(raw)

            def _on_intents(submitted: list[Any], intents: dict = intents) -> None:
                intents["count"] += len(submitted)

            pipeline.on_intents_submitted = _on_intents
            started = time.monotonic()
            crash: str | None = None
            port = None
            try:
                port = RealSc2GamePort(
                    map_name=map_name,
                    sink=_sink,
                    game_time_limit=game_seconds,
                    race=race,
                    opponent_race="zerg",
                    difficulty=difficulty,
                    realtime=False,
                )
                pipeline.port = port
                port.start()
            except Exception as exc:  # noqa: BLE001 - one crashed match must not kill the batch
                crash = f"{type(exc).__name__}: {exc}"
            wall_seconds = round(time.monotonic() - started, 3)
            strategy = next(iter(pipeline.executor.strategies.values()), None) if pipeline.executor else None
            games.append(
                {
                    "index": index,
                    "race": race,
                    "strategy_ref": strategy_ref,
                    "result": getattr(port, "last_result", None),
                    "game_seconds": float(pipeline._last_enriched.game_time) if pipeline._last_enriched else 0.0,
                    "wall_seconds": wall_seconds,
                    "frames": frames["count"],
                    "intents": intents["count"],
                    "apply_errors": len(port.last_apply_errors) if port is not None else 0,
                    "strategy_exit": strategy.last_exit if strategy is not None else None,
                    "supply_blocked_frames": supply_blocked["count"],
                    "crash": crash,
                }
            )
            index += 1
            print(f"game {index - 1}: race={race} strategy={strategy_ref} result={games[-1]['result']} crash={crash}")
    document = {
        "meta": _meta(
            "live",
            map=map_name,
            difficulty=difficulty,
            game_seconds=game_seconds,
            macro_enabled=macro_enabled,
            games=len(games),
            matrix=[{"race": r, "strategy_ref": s, "games": g} for r, s, g in entries],
        ),
        "games": games,
        "summary": _summary(games),
    }
    if out is not None:
        _write(out, document)
    return document


# ---------------------------------------------------------------------------
# Compare mode
# ---------------------------------------------------------------------------


_LIVE_ENVIRONMENT_KEYS = ("map", "difficulty", "game_seconds", "macro_enabled")
_REQUIRED_SUMMARY_METRICS = ("winrate", "apply_errors_total", "crashes")
_GAME_METRICS = {
    "live": ("race", "strategy_ref", "result", "game_seconds", "apply_errors", "crash"),
    "offline": ("result", "game_seconds", "apply_errors", "crash"),
}
_VALID_MODES = frozenset({"live", "offline"})


def _meta_of(document: dict[str, Any]) -> dict[str, Any]:
    meta = document.get("meta")
    return meta if isinstance(meta, dict) else {}


def _mode_of(document: dict[str, Any]) -> str:
    mode = _meta_of(document).get("mode")
    return mode if isinstance(mode, str) else ""


def _strata_counts(games: list[dict[str, Any]]) -> tuple[tuple[str, str, int], ...]:
    """Per-game (race, strategy_ref) sample counts, independent of the total game count."""
    counts: Counter[tuple[str, str]] = Counter()
    for game in games:
        counts[(str(game.get("race")), str(game.get("strategy_ref")))] += 1
    return tuple(sorted((race, strategy, count) for (race, strategy), count in counts.items()))


def _is_finite_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _is_non_negative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_non_empty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _summary_winrate(document: dict[str, Any]) -> float | None:
    summary = document.get("summary")
    return summary.get("winrate") if isinstance(summary, dict) else None


def _document_shape_problems(document: object, label: str) -> list[str]:
    """Validate the nesting before any mode-specific indexing happens."""
    if not isinstance(document, dict):
        return [f"not comparable: {label} document must be a JSON object"]
    problems: list[str] = []
    if not isinstance(document.get("meta"), dict):
        problems.append(f"not comparable: {label} meta must be an object")
    if not isinstance(document.get("summary"), dict):
        problems.append(f"not comparable: {label} summary must be an object")
    games = document.get("games")
    if not isinstance(games, list):
        problems.append(f"not comparable: {label} games must be a list")
    elif not games:
        problems.append(f"not comparable: {label} has no games samples")
    else:
        for index, game in enumerate(games):
            if not isinstance(game, dict):
                problems.append(f"not comparable: {label} game[{index}] must be an object")
    return problems


def _live_environment_problems(baseline: dict[str, Any], candidate: dict[str, Any]) -> list[str]:
    """Live environment facts must be individually valid and identical on both sides."""
    problems: list[str] = []
    validators: dict[str, Callable[[object], bool]] = {
        "map": _is_non_empty_str,
        "difficulty": _is_non_empty_str,
        "game_seconds": lambda value: _is_finite_number(value) and float(value) > 0,
        "macro_enabled": lambda value: isinstance(value, bool),
    }
    for key, valid in validators.items():
        seen: dict[str, object] = {}
        for label, document in (("baseline", baseline), ("candidate", candidate)):
            meta = document["meta"]
            if key not in meta:
                problems.append(f"not comparable: {label} meta.{key} is missing")
                continue
            value = meta[key]
            seen[label] = value
            if not valid(value):
                problems.append(f"not comparable: {label} meta.{key} is invalid ({value!r})")
        if len(seen) == 2 and seen["baseline"] != seen["candidate"]:
            problems.append(f"not comparable: {key} differs ({seen['baseline']!r} vs {seen['candidate']!r})")
    for label, document in (("baseline", baseline), ("candidate", candidate)):
        meta = document["meta"]
        if "games" not in meta:
            continue
        declared = meta["games"]
        sample_count = len(document["games"])
        if not isinstance(declared, int) or isinstance(declared, bool) or declared <= 0 or declared != sample_count:
            problems.append(
                f"not comparable: {label} meta.games must be a positive int equal to the sample count "
                f"({sample_count}), got {declared!r}"
            )
    return problems


def _game_value_problems(mode: str, document: dict[str, Any], label: str) -> list[str]:
    """Validate each per-game value the gate consumes, not just key presence."""
    problems: list[str] = []
    required = _GAME_METRICS[mode]
    for index, game in enumerate(document["games"]):
        missing = [metric for metric in required if metric not in game]
        if missing:
            problems.append(f"not comparable: {label} game[{index}] missing metric(s) {missing}")
            continue
        errors = game["apply_errors"]
        if not _is_non_negative_int(errors):
            problems.append(
                f"not comparable: {label} game[{index}] apply_errors must be a non-negative int, got {errors!r}"
            )
        seconds = game["game_seconds"]
        if not _is_finite_number(seconds) or float(seconds) < 0:
            problems.append(
                f"not comparable: {label} game[{index}] game_seconds must be finite and >= 0, got {seconds!r}"
            )
        for key in ("result", "crash"):
            value = game[key]
            if value is not None and not _is_non_empty_str(value):
                problems.append(
                    f"not comparable: {label} game[{index}] {key} must be null or a non-empty string, got {value!r}"
                )
        if mode == "live":
            for key in ("race", "strategy_ref"):
                value = game[key]
                if not _is_non_empty_str(value):
                    problems.append(
                        f"not comparable: {label} game[{index}] {key} must be a non-empty string, got {value!r}"
                    )
    return problems


def _summary_value_problems(document: dict[str, Any], label: str) -> list[str]:
    """Domain-check the summary metrics before comparing them (NaN/inf/bool are invalid)."""
    summary = document["summary"]
    missing = [metric for metric in _REQUIRED_SUMMARY_METRICS if metric not in summary]
    if missing:
        return [f"not comparable: {label} summary missing metric(s) {missing}"]
    problems: list[str] = []
    for metric in ("apply_errors_total", "crashes"):
        value = summary[metric]
        if not _is_non_negative_int(value):
            problems.append(f"not comparable: {label} summary.{metric} must be a non-negative int, got {value!r}")
    winrate = summary["winrate"]
    if winrate is not None and (not _is_finite_number(winrate) or not 0.0 <= float(winrate) <= 1.0):
        problems.append(
            f"not comparable: {label} summary.winrate must be null or a finite number in [0, 1], got {winrate!r}"
        )
    return problems


def _summary_consistency_problems(document: dict[str, Any], label: str) -> list[str]:
    """Every document must agree with the existing ``_summary`` producer on three metrics."""
    problems: list[str] = []
    declared = document["summary"]
    computed = _summary(document["games"])
    for metric in ("apply_errors_total", "crashes"):
        if declared[metric] != computed[metric]:
            problems.append(
                f"not comparable: {label} summary.{metric}={declared[metric]!r} disagrees with "
                f"its per-game samples ({computed[metric]!r})"
            )
    declared_winrate = declared["winrate"]
    computed_winrate = computed["winrate"]
    if computed_winrate is None:
        if declared_winrate is not None:
            problems.append(f"not comparable: {label} summary.winrate is set but the samples have no decided results")
    elif declared_winrate is None:
        problems.append(f"not comparable: {label} summary.winrate is null but the samples contain decided results")
    elif abs(float(declared_winrate) - float(computed_winrate)) > 0.0005:
        problems.append(
            f"not comparable: {label} summary.winrate={declared_winrate!r} disagrees with "
            f"its per-game samples ({computed_winrate!r})"
        )
    return problems


def _comparability_failures(baseline: object, candidate: object) -> list[str]:
    """Reasons the two documents are not comparable; empty means the numeric gate is valid.

    Everything is validated in layers: shape, mode, environment, per-game values, summary
    value domains, then summary-vs-samples consistency.  Only after all of that may the
    stratified sample counts and the numeric regression rules run.  Missing metrics are never
    read as zero, and a malformed document must fail closed instead of raising.
    """
    problems: list[str] = []
    for label, document in (("baseline", baseline), ("candidate", candidate)):
        problems.extend(_document_shape_problems(document, label))
    if problems:
        return problems

    assert isinstance(baseline, dict) and isinstance(candidate, dict)
    base_mode = _mode_of(baseline)
    cand_mode = _mode_of(candidate)
    for label, mode in (("baseline", base_mode), ("candidate", cand_mode)):
        if mode not in _VALID_MODES:
            problems.append(f"not comparable: {label} meta.mode is missing or unknown ({mode!r})")
    if problems:
        return problems
    if base_mode != cand_mode:
        return [
            f"not comparable: mode differs ({base_mode!r} vs {cand_mode!r}); "
            "offline win/loss is not comparable with live"
        ]

    mode = base_mode
    documents = (("baseline", baseline), ("candidate", candidate))
    if mode == "live":
        problems.extend(_live_environment_problems(baseline, candidate))
    for label, document in documents:
        problems.extend(_game_value_problems(mode, document, label))
    for label, document in documents:
        problems.extend(_summary_value_problems(document, label))
    if not problems:
        for label, document in documents:
            problems.extend(_summary_consistency_problems(document, label))

    if mode == "live" and not problems:
        base_strata = _strata_counts(baseline["games"])
        cand_strata = _strata_counts(candidate["games"])
        if base_strata != cand_strata:
            problems.append(
                f"not comparable: stratified samples differ (baseline={base_strata}, candidate={cand_strata})"
            )
        base_winrate = _summary_winrate(baseline)
        cand_winrate = _summary_winrate(candidate)
        if (base_winrate is None) != (cand_winrate is None):
            problems.append("not comparable: winrate is missing on one side (no decided games vs decided games)")

    return problems


def compare_documents(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    max_winrate_drop: float = 0.10,
    max_apply_error_increase: float = 0.20,
    max_crashes: int = 0,
) -> tuple[bool, list[str]]:
    """Compare two benchmark documents as a regression gate.

    Comparability is checked first: valid samples, identical environment (map/difficulty/
    time limit/macro flag) and identical per-stratum sample counts.  Only then are the
    existing winrate/apply-errors/crashes rules evaluated.  A missing metric is never read
    as zero, and reasons are prefixed ``not comparable:`` so callers can tell an invalid
    comparison from a real regression.
    """
    incomparable = _comparability_failures(baseline, candidate)
    if incomparable:
        return False, incomparable

    base_summary = baseline["summary"]
    cand_summary = candidate["summary"]
    failures: list[str] = []

    base_winrate = base_summary.get("winrate")
    cand_winrate = cand_summary.get("winrate")
    if base_winrate is not None and cand_winrate is not None:
        drop = float(base_winrate) - float(cand_winrate)
        if drop > max_winrate_drop:
            failures.append(f"winrate dropped {drop:.3f} > {max_winrate_drop:.3f}")
        print(f"winrate: {float(base_winrate):.3f} -> {float(cand_winrate):.3f} (delta {-drop:+.3f})")
    else:
        print("winrate: unavailable on both sides (no decided games); not compared")

    base_errors = int(base_summary["apply_errors_total"])
    cand_errors = int(cand_summary["apply_errors_total"])
    if cand_errors > base_errors:
        if base_errors == 0:
            # Zero is not a denominator: any new execution error is a regression, and a
            # percentage would fake a number (0% / infinite) for a real increase.
            failures.append(
                f"apply_errors increased {base_errors:.0f} -> {cand_errors:.0f} "
                "(baseline has 0 execution errors; any increase is a regression)"
            )
        else:
            increase = (cand_errors - base_errors) / base_errors
            if increase > max_apply_error_increase:
                failures.append(
                    f"apply_errors increased {base_errors:.0f} -> {cand_errors:.0f} "
                    f"(+{increase:.0%} > {max_apply_error_increase:.0%})"
                )
    base_games = len(baseline["games"])
    cand_games = len(candidate["games"])
    print(f"apply_errors: {base_errors:.0f} -> {cand_errors:.0f}")
    print(f"avg apply_errors/game: {base_errors / base_games:.2f} -> {cand_errors / cand_games:.2f}")

    base_crashes = int(base_summary["crashes"])
    cand_crashes = int(cand_summary["crashes"])
    if cand_crashes > max_crashes:
        failures.append(f"crashes {base_crashes} -> {cand_crashes} > {max_crashes}")
    print(f"crashes: {base_crashes} -> {cand_crashes}")

    return (not failures), failures


def compare_paths(
    baseline_path: Path,
    candidate_path: Path,
    *,
    max_winrate_drop: float = 0.10,
    max_apply_error_increase: float = 0.20,
    max_crashes: int = 0,
) -> int:
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    ok, failures = compare_documents(
        baseline,
        candidate,
        max_winrate_drop=max_winrate_drop,
        max_apply_error_increase=max_apply_error_increase,
        max_crashes=max_crashes,
    )
    for failure in failures:
        print(f"FAIL: {failure}")
    incomparable = any(failure.startswith("not comparable:") for failure in failures)
    if ok:
        print("compare: OK")
    elif incomparable:
        print("compare: not comparable")
    else:
        print("compare: regression(s) detected")
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# Merge per-game documents (E2 runs each game with a fresh external SC2)
# ---------------------------------------------------------------------------


def merge_documents(paths: list[Path], *, out: Path | None = None) -> dict[str, Any]:
    """Merge one-game benchmark JSONs into the standard multi-game document.

    Games are ordered by the per-game ``meta.timestamp`` when present, so a merge across
    multiple restart batches (e.g. an overnight pause) keeps chronological order instead of
    sorting file names lexicographically (game-10 before game-3).
    """
    if not paths:
        raise ValueError("no per-game documents to merge")
    loaded: list[tuple[str, str, dict[str, Any]]] = []
    for path in paths:
        document = json.loads(path.read_text(encoding="utf-8"))
        meta = document.get("meta") or {}
        timestamp = str(meta.get("timestamp") or "")
        loaded.append((timestamp or f"~{path.name}", path.name, document))
    games: list[dict[str, Any]] = []
    first_meta: dict[str, Any] = {}
    sources: list[str] = []
    for _timestamp, name, document in sorted(loaded, key=lambda item: (item[0], item[1])):
        if not first_meta:
            first_meta = dict(document.get("meta") or {})
        sources.append(name)
        for game in document.get("games") or ():
            merged_game = dict(game)
            merged_game["index"] = len(games)
            games.append(merged_game)
    meta = dict(first_meta)
    meta["games"] = len(games)
    meta["merged_from"] = sources
    meta["merged_at"] = datetime.now(UTC).replace(microsecond=0).isoformat()
    merged = {"meta": meta, "games": games, "summary": _summary(games)}
    if out is not None:
        _write(out, merged)
    return merged


def merge_directory(directory: Path, pattern: str, *, out: Path) -> dict[str, Any]:
    paths = sorted(directory.glob(pattern))
    if not paths:
        raise FileNotFoundError(f"no files matching {pattern!r} under {directory}")
    return merge_documents(paths, out=out)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--offline", action="store_true", help="replay captured frames with no GamePort")
    parser.add_argument("--frames", type=int, default=DEFAULT_FRAMES, help="offline frames to replay")
    parser.add_argument("--fixture", default=str(ROOT / "tests/fixtures/real_snapshots/terran_macro.json"))
    parser.add_argument("--games", type=int, default=None, help="live: games for one race/strategy")
    parser.add_argument("--matrix", default=None, help=f"live: race:strategy:games,... (default {DEFAULT_MATRIX})")
    parser.add_argument("--race", default="terran")
    parser.add_argument("--strategy-ref", default="worker_rush")
    parser.add_argument("--map", dest="map_name", default=DEFAULT_MAP)
    parser.add_argument("--difficulty", default=DEFAULT_DIFFICULTY)
    parser.add_argument("--game-seconds", type=int, default=None, help="live: required, e.g. 420")
    parser.add_argument("--macro", action="store_true", help="live: enable automatic macro")
    parser.add_argument("--out", default=None)
    parser.add_argument("--merge-dir", default=None, help="merge per-game JSONs from this directory")
    parser.add_argument("--merge-glob", default="*.json", help="glob for --merge-dir (e.g. 20261019-game-*.json)")
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE", "CANDIDATE"))
    parser.add_argument("--max-winrate-drop", type=float, default=0.10)
    parser.add_argument("--max-apply-error-increase", type=float, default=0.20)
    parser.add_argument("--max-crashes", type=int, default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.merge_dir:
        if not args.out:
            parser.error("--merge-dir requires --out")
        merged = merge_directory(Path(args.merge_dir), args.merge_glob, out=Path(args.out))
        print(
            f"merged {merged['meta']['games']} games -> {args.out}; summary={json.dumps(merged['summary'], ensure_ascii=False)}"
        )
        return 0

    if args.compare:
        return compare_paths(
            Path(args.compare[0]),
            Path(args.compare[1]),
            max_winrate_drop=args.max_winrate_drop,
            max_apply_error_increase=args.max_apply_error_increase,
            max_crashes=args.max_crashes,
        )

    if args.offline:
        out = Path(args.out) if args.out else ROOT / "artifacts" / "bench-offline.json"
        run_offline(
            frames_path=Path(args.fixture), frames=args.frames, out=out, race=args.race, strategy_ref=args.strategy_ref
        )
        return 0

    if args.games is not None and args.matrix is not None:
        parser.error("--games and --matrix are mutually exclusive")
    if args.game_seconds is None:
        parser.error("live mode requires --game-seconds (config.json defaults to 0 = unlimited)")
    if args.matrix is not None:
        entries = parse_matrix(args.matrix)
    elif args.games is not None:
        entries = [(args.race, args.strategy_ref, args.games)]
    else:
        entries = parse_matrix(DEFAULT_MATRIX)
    out = Path(args.out) if args.out else ROOT / "artifacts" / f"bench-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    document = run_live(
        entries=entries,
        map_name=args.map_name,
        difficulty=args.difficulty,
        game_seconds=args.game_seconds,
        macro_enabled=args.macro,
        out=out,
    )
    print(f"wrote {out}; summary={json.dumps(document['summary'], ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

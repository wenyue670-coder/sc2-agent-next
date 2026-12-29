"""Opt-in prior from completed real-time infantry matches. Never pass log text to a model."""

import json
import os
from hashlib import sha256
from pathlib import Path
from typing import Any


def opening_history(config: Any) -> dict[str, int]:
    directory = os.environ.get("SC2_OPENING_HISTORY")
    if not directory or config.map_name == "auto" or config.race != "terran" or config.opponent_race != "zerg":
        return {}
    try:
        root = Path(directory)
        if not root.is_dir():
            return {}
        logs = sorted(root.glob("*/match.jsonl"))[:64]
    except (OSError, ValueError):
        return {}
    samples: list[bool] = []
    seen = set()
    for log in logs:
        try:
            if not log.is_file() or log.stat().st_size > 2_000_000:
                continue
            raw = log.read_bytes()
            digest = sha256(raw).digest()
            if digest in seen:
                continue
            seen.add(digest)
            rows = [json.loads(line) for line in raw.decode("utf-8").splitlines()]
            if not rows or not all(isinstance(row, dict) for row in rows):
                continue
            start, end = rows[0], rows[-1]
            # Older llm_match logs predate race fields. That harness always
            # launched Terran versus Zerg on AcropolisLE.
            if (
                start.get("kind") != "start"
                or end.get("kind") != "end"
                or end.get("faults") != 0
                or end.get("result") not in {"Victory", "Defeat", "Tie"}
                or start.get("realtime") is not True
                or start.get("map") != config.map_name
                or start.get("difficulty") != config.difficulty
                or start.get("strategy") != "sustain_push"
                or start.get("case") not in {"adjust", "reinforce", "local", "command"}
                or start.get("race", "terran") != config.race
                or start.get("opponent", "zerg") != config.opponent_race
                or (("race" not in start or "opponent" not in start) and config.map_name != "AcropolisLE")
            ):
                continue
            first = next(row for row in rows if row.get("kind") == "field" and row.get("phase") == "attack")
            if first["front"] != config.min_marines:
                continue
            t = first["at"]
            withdrew = any(
                row.get("kind") == "field" and row.get("phase") == "retreat" and 0 < row["at"] - t <= 60 for row in rows
            )
            if withdrew or end["at"] - t >= 60:
                samples.append(withdrew)
        except (AttributeError, ValueError, TypeError, KeyError, OSError, StopIteration, RecursionError):
            continue
    if len(samples) < 2:
        return {}
    return dict(size=config.min_marines, games=len(samples), retreats=sum(samples))

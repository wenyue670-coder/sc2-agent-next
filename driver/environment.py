"""SC2 安装路径探测与环境自检。

从 real_game_port.py 抽出来：这些函数不需要 bot、不需要游戏会话，
只需要文件系统与 burnysc2 是否可导入。探测逻辑与真机驱动分开后，
run.py / tools/check_env.py 这类"起游戏之前"的调用方不再需要导入整个驱动。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

DEFAULT_SC2_PATHS = [
    Path(r"C:\Program Files (x86)\StarCraft II"),
    Path(r"C:\Program Files\StarCraft II"),
]


def find_sc2_path(sc2_path: str | Path | None = None) -> Path:
    """按 显式参数 -> SC2PATH 环境变量 -> 常见安装目录 的顺序找 SC2。"""
    if sc2_path is not None:
        return Path(sc2_path)
    env = os.environ.get("SC2PATH")
    if env:
        candidate = Path(env)
        if candidate.exists():
            return candidate
    for path in DEFAULT_SC2_PATHS:
        if path.exists():
            return path
    return DEFAULT_SC2_PATHS[0]


def resolve_auto_map(sc2_path: Path) -> str | None:
    """在游戏 Maps 目录里找一张可用的 .SC2Map。"""
    maps_dir = sc2_path / "Maps"
    if not maps_dir.is_dir():
        return None
    candidates = sorted(maps_dir.rglob("*.SC2Map"))
    return str(candidates[0]) if candidates else None


def probe_environment(sc2_path: str | Path | None = None) -> dict[str, Any]:
    """返回 SC2 / burnysc2 可用性的诊断报告。"""
    path = find_sc2_path(sc2_path)
    report: dict[str, Any] = {
        "sc2_path": str(path),
        "sc2_exists": path.exists(),
        "burnysc2_installed": False,
        "import_error": None,
    }
    try:
        import sc2  # noqa: F401

        report["burnysc2_installed"] = True
    except Exception as exc:  # pragma: no cover - depends on host
        report["import_error"] = str(exc)
    return report

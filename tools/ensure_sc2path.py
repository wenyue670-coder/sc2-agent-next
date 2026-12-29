"""Resolve or prompt for the StarCraft II install path.

Priority:
1. SC2PATH environment variable
2. saved .sc2path file in project root
3. standard install locations
4. interactive prompt (saves result to .sc2path)

Only the final path is printed to stdout; prompts go to stderr so batch
captures cleanly.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / ".sc2path"
USER_CONFIG = ROOT / "config.json"

DEFAULT_PATHS = [
    Path(r"C:\Program Files (x86)\StarCraft II"),
    Path(r"C:\Program Files\StarCraft II"),
]


def _looks_like_sc2(path: Path) -> bool:
    return (path / "SC2.exe").exists() or (path / "Maps").is_dir()


def find_existing() -> str | None:
    env = os.environ.get("SC2PATH")
    if env and Path(env).exists():
        return str(Path(env))

    if CONFIG.exists():
        saved = CONFIG.read_text(encoding="utf-8").strip().strip('"').lstrip("\ufeff")
        if saved and Path(saved).exists():
            return saved

    if USER_CONFIG.exists():
        try:
            data = json.loads(USER_CONFIG.read_text(encoding="utf-8"))
            saved = str(data.get("sc2_path", "")).strip()
            if saved and Path(saved).exists():
                return saved
        except Exception:
            pass

    for p in DEFAULT_PATHS:
        if p.exists():
            return str(p)

    return None


def main() -> int:
    found = find_existing()
    if found is not None:
        print(found)
        return 0

    print("未找到星际争霸 II，请输入安装目录，例如：D:\\Games\\StarCraft II", file=sys.stderr)
    try:
        line = input().strip().strip('"').lstrip("\ufeff")
    except EOFError:
        print("未输入路径，已取消。", file=sys.stderr)
        return 1

    if not line:
        print("路径为空，已取消。", file=sys.stderr)
        return 1

    path = Path(line)
    if not path.exists():
        print(f"路径不存在: {path}", file=sys.stderr)
        return 1
    if not _looks_like_sc2(path):
        print(f"该目录看起来不像星际争霸 II: {path}", file=sys.stderr)
        return 1

    CONFIG.write_text(str(path), encoding="utf-8")
    print(str(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

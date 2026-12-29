"""Map registry: scan a StarCraft II Maps directory by mode/folder.

Kept in ``game`` so the API/browser can consume the installed map collection
without importing the driver (preserving the dependency red line).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def prettify_map_name(stem: str) -> str:
    """AcropolisLE -> Acropolis LE。

    玩家在下拉框里看到的应该是地图名，不是文件名。此前直接把 "mode/文件名" 塞进选项，
    界面上就是 Root/AcropolisLE —— Root 还是"没有子目录"时的兜底值，对玩家毫无意义。
    """
    return _CAMEL_BOUNDARY.sub(" ", stem).strip()


@dataclass(frozen=True, slots=True)
class MapEntry:
    path: str
    name: str
    mode: str
    display_name: str


def scan_maps_dir(maps_dir: str | Path) -> list[MapEntry]:
    """Return all .SC2Map files under a Maps directory, sorted by mode/name."""
    root = Path(maps_dir)
    if not root.is_dir():
        return []
    entries: list[MapEntry] = []
    for file in sorted(root.rglob("*.SC2Map")):
        rel = file.relative_to(root)
        mode = rel.parts[0] if len(rel.parts) > 1 else "Root"
        entries.append(
            MapEntry(
                path=str(file),
                name=file.stem,
                mode=mode,
                # Root 是"直接放在 Maps 根目录"的兜底分组名，不该出现在玩家眼前。
                display_name=(
                    prettify_map_name(file.stem) if mode == "Root" else f"{mode} / {prettify_map_name(file.stem)}"
                ),
            )
        )
    return entries


def group_maps(entries: list[MapEntry]) -> dict[str, list[dict[str, Any]]]:
    """Group map entries by mode folder, preserving sorted order."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        grouped.setdefault(entry.mode, []).append(
            {
                "path": entry.path,
                "name": entry.name,
                "mode": entry.mode,
                "display_name": entry.display_name,
            }
        )
    return grouped

"""M1-6: SC2 coordinate conversion lives only in driver / browser thin adapters.

Core modules speak bottom-left-origin Point2 / GridPos / tl+br+size exclusively.
Any future grid<->SC2 world conversion function must live in driver or browser and
is caught here if it leaks into a core module.
"""

from __future__ import annotations

import ast
import pathlib

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
CORE_MODULES = (
    "game",
    "mechanics",
    "tactical_map",
    "constraint",
    "planner",
    "flow",
    "runtime",
    "agent",
    "api",
)

# Names reserved for the driver/browser SC2 mapping boundary (ADR-0027 §3).
CONVERSION_NAMES = frozenset(
    {
        "tlbr_to_center",
        "center_to_tlbr",
        "sc2_to_world",
        "world_to_sc2",
        "grid_to_sc2",
        "sc2_to_grid",
        "grid_to_world",
        "world_to_grid",
    }
)


def test_no_sc2_conversion_identifiers_in_core_modules() -> None:
    hits: list[str] = []
    for module in CORE_MODULES:
        package_dir = REPO_ROOT / module
        if not package_dir.is_dir():
            continue
        for path in package_dir.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name in CONVERSION_NAMES:
                    hits.append(f"{path}:{node.lineno}: def {node.name}")
    assert hits == [], "SC2 coordinate conversion leaked into core modules:\n" + "\n".join(hits)

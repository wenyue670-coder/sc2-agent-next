"""Map registry tests."""

from __future__ import annotations

from pathlib import Path

from game.map_registry import group_maps, prettify_map_name, scan_maps_dir


def test_scan_and_group_maps(work_dir: Path) -> None:
    # work_dir 而不是 pytest 的 tmp_path：见 tests/conftest.py（受限令牌下 tmp_path 建不出来）。
    (work_dir / "LadderMap").mkdir()
    (work_dir / "Melee").mkdir()
    (work_dir / "LadderMap" / "Acropolis.SC2Map").write_bytes(b"")
    (work_dir / "Melee" / "Backwater.SC2Map").write_bytes(b"")
    entries = scan_maps_dir(work_dir)
    assert len(entries) == 2
    grouped = group_maps(entries)
    assert set(grouped) == {"LadderMap", "Melee"}
    assert grouped["LadderMap"][0]["name"] == "Acropolis"
    assert grouped["LadderMap"][0]["display_name"] == "LadderMap / Acropolis"


def test_display_name_is_readable_not_a_file_name() -> None:
    """玩家看到的是地图名：Acropolis LE，而不是 Root/AcropolisLE。"""
    assert prettify_map_name("AcropolisLE") == "Acropolis LE"
    assert prettify_map_name("DiscoBloodbathLE") == "Disco Bloodbath LE"
    assert prettify_map_name("WintersGateLE") == "Winters Gate LE"
    assert prettify_map_name("Base97579") == "Base97579"


def test_scan_missing_dir_returns_empty() -> None:
    assert scan_maps_dir(Path("definitely_missing_maps")) == []

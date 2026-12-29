"""Driver SC2 mapping tests (M8)."""

from __future__ import annotations

import pytest

from driver import CommandPolicy, convert_observation, resolve_command
from game.events import Intent
from game.state import RawGameState


def _obs() -> dict:
    return {
        "seq": 3,
        "game_time": 1.25,
        "tick": 28,
        "map_size": (10, 10),
        "players": {"0": {"race": "terran", "minerals": 100, "vespene": 0, "supply_used": 1, "supply_cap": 10}},
        "units": [
            {"unit_ref": "u1", "type_ref": "terran/marine", "owner": 0, "pos": (1.0, 2.0), "hp": 45, "hp_max": 45}
        ],
        "buildings": [
            {
                "building_ref": "b1",
                "type_ref": "terran/command_center",
                "owner": 0,
                "placement": {"tl": (40, 30), "size": 5},
                "hp": 100,
                "hp_max": 100,
            }
        ],
        "map_layers": {"creep": [[0] * 10 for _ in range(10)]},
    }


def test_convert_observation_to_raw_state() -> None:
    raw = convert_observation(_obs())
    assert isinstance(raw, RawGameState)
    assert raw.seq == 3
    assert raw.game_time == 1.25
    assert len(raw.units) == 1
    assert len(raw.buildings) == 1
    assert raw.players[0].minerals == 100
    assert raw.map_layers["creep"].width == 10


def test_resolve_command_move_to() -> None:
    policy = CommandPolicy.load()
    intent = Intent(kind="move", type_ref="terran/marine", target="enemy_natural")
    cmd = resolve_command(policy, intent)
    assert cmd["ability"] == "MOVE"


def test_resolve_command_software_sim_allowed() -> None:
    policy = CommandPolicy.load()
    intent = Intent(kind="load", type_ref="terran/marine")
    cmd = resolve_command(policy, intent)
    assert cmd["ability"] == "LOAD_MEDIVAC"


def test_resolve_command_cancel() -> None:
    policy = CommandPolicy.load()
    intent = Intent(kind="cancel", unit_refs=("1",))
    cmd = resolve_command(policy, intent)
    assert cmd["ability"] == "CANCEL"


def test_resolve_command_unknown_rejected() -> None:
    policy = CommandPolicy.load()
    intent = Intent(kind="unknown_micro", type_ref="terran/marine")
    with pytest.raises(ValueError):
        resolve_command(policy, intent)

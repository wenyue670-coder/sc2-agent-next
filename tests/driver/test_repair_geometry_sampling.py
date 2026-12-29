"""Non-uniform native geometry inputs; invokes the real capture method offline."""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest
from numpy.typing import NDArray


def capture(pathing, heights):
    from driver.real_game_port import _make_driver_bot

    rows, cols = pathing.shape
    info = SimpleNamespace(
        pathing_grid=SimpleNamespace(data_numpy=pathing),
        playable_area=SimpleNamespace(x=4, y=6, width=cols - 8, height=rows - 12),
        start_locations=[SimpleNamespace(x=60.5, y=70.5)],
    )
    if heights is not None:
        info.terrain_height = None if isinstance(heights, str) else SimpleNamespace(data_numpy=heights)
    output: list[dict[str, object]] = []
    fake = SimpleNamespace(
        geometry_callback=output.append,
        game_info=info,
        start_location=SimpleNamespace(x=20.5, y=30.5),
        mineral_field=[SimpleNamespace(position=SimpleNamespace(x=10.5, y=11.5))],
        vespene_geyser=[SimpleNamespace(position=SimpleNamespace(x=12.5, y=13.5))],
    )
    bot = _make_driver_bot(None, None, None, None)
    type(bot)._capture_map_geometry(fake)
    assert len(output) == 1
    return output[0]


def arrays(rows, cols):
    y, x = np.indices((rows, cols))
    pathing = (((3 * y + 5 * x + 11 * (y // 7)) % 13) < 5).astype(np.uint8) * 255
    heights = 1000 * y + x
    return pathing, heights


@pytest.mark.parametrize("shape", [(64, 80), (184, 176), (129, 131), (259, 263), (255, 257)])
def test_samples_are_world_indices_once_with_correct_shape_and_normalization(shape):
    pathing, heights = arrays(*shape)
    before_pathing, before_heights = pathing.copy(), heights.copy()
    actual = capture(pathing, heights)
    step = math.ceil(max(shape) / 128)
    expected_pathing = (pathing[::step, ::step] != 0).astype(int).tolist()
    expected_heights = heights[::step, ::step].astype(float).tolist()
    assert actual["pathing_step"] == actual["height_step"] == step
    assert actual["pathing"] == expected_pathing
    assert actual["height"] == expected_heights
    assert len(actual["pathing"]) == math.ceil(shape[0] / step)
    assert all(len(row) == math.ceil(shape[1] / step) for row in actual["pathing"])
    assert {value for row in actual["pathing"] for value in row} <= {0, 1}
    np.testing.assert_array_equal(pathing, before_pathing)
    np.testing.assert_array_equal(heights, before_heights)


@pytest.mark.parametrize("size,step", [(184, 2), (263, 3)])
def test_asymmetric_landmarks_distinguish_world_index_from_squared_stride(size, step):
    pathing = np.zeros((size, size - 8), dtype=np.uint8)
    pathing[step, 2 * step] = 255
    heights = np.arange(size * (size - 8)).reshape((size, size - 8))
    actual = capture(pathing, heights)
    assert actual["pathing_step"] == step
    assert actual["pathing"][1][2] == 1
    assert actual["height"][1][2] == float(heights[step, 2 * step])
    assert actual["height"][1][2] != float(heights[step * step, 2 * step * step])


def test_odd_tail_samples_are_not_repeated_clamped_last_pixels():
    pathing, heights = arrays(129, 131)
    actual = capture(pathing, heights)
    assert actual["height"][-1][-1] == float(heights[128, 130])
    assert actual["height"][-2][-2] == float(heights[126, 128])
    assert actual["height"][-1][-1] != actual["height"][-2][-2]


@pytest.mark.parametrize("rows,cols,step", [(184, 176, 2), (259, 263, 3)])
def test_height_coordinates_independently_of_uniform_pathing(rows, cols, step):
    pathing = np.ones((rows, cols), dtype=np.uint8)
    _, heights = arrays(rows, cols)
    actual = capture(pathing, heights)
    assert actual["height"][1][2] == float(heights[step, 2 * step])
    assert actual["height"][1][2] != float(heights[step * step, 2 * step * step])


def test_local_walkable_origin_remains_walkable_in_the_published_grid():
    pathing: NDArray[np.uint8] = np.zeros((184, 176), dtype=np.uint8)
    pathing[120:162, 12:56] = 1
    actual = capture(pathing, None)
    x, y = 34.5, 141.5
    step = actual["pathing_step"]
    assert pathing[math.floor(y), math.floor(x)] == 1
    assert actual["pathing"][math.floor(y / step)][math.floor(x / step)] == 1


@pytest.mark.parametrize("heights", [None, "none"])
def test_absent_or_none_height_map_still_publishes_empty_height(heights):
    pathing, _ = arrays(184, 176)
    actual = capture(pathing, heights)
    assert actual["height"] == []
    assert actual["pathing_step"] == actual["height_step"] == 2


def test_geometry_metadata_keeps_original_world_coordinates():
    pathing, heights = arrays(184, 176)
    actual = capture(pathing, heights)
    assert actual["map_size"] == {"width": 176, "height": 184}
    assert actual["playable_area"] == {"tl": {"x": 4, "y": 6}, "br": {"x": 172, "y": 178}}
    assert actual["player_start_location"] == {"x": 20.5, "y": 30.5}
    assert actual["start_locations"] == [{"x": 60.5, "y": 70.5}]
    assert actual["mineral_fields"] == [{"x": 10.5, "y": 11.5}]
    assert actual["vespene_geysers"] == [{"x": 12.5, "y": 13.5}]


def test_missing_geometry_callback_does_not_access_game_state():
    from driver.real_game_port import _make_driver_bot

    bot = _make_driver_bot(None, None, None, None)
    type(bot)._capture_map_geometry(SimpleNamespace(geometry_callback=None))

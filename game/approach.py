"""Estimate closing time for continuously visible units, never extrapolate through fog."""

from collections.abc import Iterable
from math import hypot

from game.state import UnitInstance

Centre = tuple[float, float]
Tracks = dict[str, tuple[float, float, Centre, float | None]]


def approaching(
    tracks: Tracks, now: float, units: Iterable[UnitInstance], bases: list[Centre], radius: int
) -> dict[str, float]:
    visible: Tracks = {}
    estimates = {}
    for unit in units:
        if unit.owner <= 0 or not bases:
            continue
        distance, base = min((hypot(unit.pos.x - x, unit.pos.y - y), (x, y)) for x, y in bases)
        if not radius < distance <= 50:
            continue
        ref = unit.unit_ref
        old = tracks.get(ref)
        if old is None or old[2] != base or not 0 <= now - old[0] <= 4:
            visible[ref] = (now, distance, base, None)
            continue
        elapsed = now - old[0]
        speed = old[3]
        if elapsed >= 2:
            speed = (old[1] - distance) / elapsed
            visible[ref] = (now, distance, base, speed)
        else:
            visible[ref] = old
        if speed is not None and speed >= 1.5 and distance <= old[1] + 0.5:
            estimates[ref] = (distance - radius) / speed
    tracks.clear()
    tracks.update(visible)
    return estimates

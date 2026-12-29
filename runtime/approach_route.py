"""Bounded least-exposure search over the sampled connected ground component."""

from heapq import heappop, heappush
from math import hypot
from typing import Any

from game import Point2

from .fire_zones import Zone, exposure


def path(tactical: Any, origin: Point2, target: Point2, zones: list[Zone]) -> list[Point2]:
    cells = getattr(tactical, "reachable_search_cells", ())
    if not cells or len(cells) > 65536:
        return []
    step = min((p.x for p in cells if p.x > 0), default=1.0)
    xs = sorted({p.x for p in cells})
    if len(xs) > 1:
        step = min(b - a for a, b in zip(xs, xs[1:], strict=False))
    if not 0.5 <= step <= 4:
        return []
    points = {(round(p.x / step), round(p.y / step)): p for p in cells}
    start = min(points, key=lambda k: points[k].distance(origin))
    end = min(points, key=lambda k: points[k].distance(target))
    if points[start].distance(origin) > 6 or points[end].distance(target) > 8 or start == end:
        return []
    risk = {}
    cost = {start: 0.0}
    prev = {}
    q = [(0.0, 0.0, start)]
    direct = origin.distance(target)
    while q and len(cost) <= 12000:
        _, paid, u = heappop(q)
        if paid > cost[u]:
            continue
        if u == end:
            break
        x, y = u
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            v = (x + dx, y + dy)
            if v not in points or dx * dy and ((x + dx, y) not in points or (x, y + dy) not in points):
                continue
            if v not in risk:
                risk[v] = min(30.0, 1.65 * exposure(points[v], zones))
            new = paid + step * hypot(dx, dy) * (1 + risk[v])
            if new >= cost.get(v, float("inf")):
                continue
            cost[v] = new
            prev[v] = u
            heappush(q, (new + points[v].distance(target), new, v))
    else:
        return []
    chain = [end]
    while chain[-1] != start:
        chain.append(prev[chain[-1]])
    chain.reverse()
    if len(chain) * step > direct * 2.4 + 34:
        return []
    # A shortcut may not cross a blocked grid cell or introduce exposure.
    result = []
    i = 0
    while i < len(chain) - 1:
        j = i + 1
        for k in range(i + 2, min(len(chain), i + 1 + int(14 / step))):
            x, y = chain[i]
            dx, dy = chain[k][0] - x, chain[k][1] - y
            samples = 3 * max(abs(dx), abs(dy))
            line = [(round(x + dx * n / samples), round(y + dy * n / samples)) for n in range(samples + 1)]
            if any(v not in points for v in line):
                break
            if any(
                (a[0], b[1]) not in points or (b[0], a[1]) not in points for a, b in zip(line, line[1:], strict=False)
            ):
                break
            ceiling = max(risk.get(v, 0.0) for v in chain[i + 1 : k + 1])
            if any(exposure(points[v], zones) * 1.65 > ceiling + 0.1 for v in line[1:] if v != chain[i]):
                break
            j = k
        result.append(points[chain[j]])
        i = j
    return result

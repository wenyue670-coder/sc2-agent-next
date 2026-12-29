"""Coordinate types for sc2_agent_next.

Authoritative docs:
- ADR-0002 §6: project-wide coordinate convention.
- ADR-0027: placement / footprint / coordinate semantics.

Rules encoded here:
- ``Point2`` is floating-point world space; used for unit positions, distances and
  movement targets. Positions are never rounded for distance calculations.
- ``GridPos`` is integer grid space; used for buildings, regions and reservations.
- The origin is the bottom-left corner, x grows right, y grows up.
- Building placement is always expressed as ``tl + br + size`` (tl is the min corner,
  ``br = tl + size - 1``); a bare center point is never a Placement.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

PLACEMENT_KIND_EXPLICIT: Final = "explicit"
PLACEMENT_KIND_REGION: Final = "region"
PLACEMENT_KIND_RESERVATION: Final = "reservation"
PLACEMENT_KIND_POLICY: Final = "policy"

PLACEMENT_KINDS: Final = frozenset(
    {
        PLACEMENT_KIND_EXPLICIT,
        PLACEMENT_KIND_REGION,
        PLACEMENT_KIND_RESERVATION,
        PLACEMENT_KIND_POLICY,
    }
)


@dataclass(frozen=True, slots=True)
class Point2:
    """Floating-point world position, bottom-left origin."""

    x: float
    y: float

    def __post_init__(self) -> None:
        # Positions are not rounded: ADR-0027 §1.
        object.__setattr__(self, "x", float(self.x))
        object.__setattr__(self, "y", float(self.y))

    def distance(self, other: Point2) -> float:
        return math.hypot(self.x - other.x, self.y - other.y)

    def __iter__(self) -> Iterator[float]:  # pragma: no cover - convenience unpacking x, y = point
        yield self.x
        yield self.y


@dataclass(frozen=True, slots=True)
class GridPos:
    """Integer grid position, bottom-left origin (buildings / regions)."""

    x: int
    y: int

    def __post_init__(self) -> None:
        if not isinstance(self.x, int) or not isinstance(self.y, int):
            raise TypeError("GridPos coordinates must be integers")
        object.__setattr__(self, "x", int(self.x))
        object.__setattr__(self, "y", int(self.y))


@dataclass(frozen=True, slots=True)
class Placement:
    """Building placement: ``tl + br + size`` double-corner representation.

    ``explicit`` placements always carry all three geometry fields. ``region`` /
    ``reservation`` / ``policy`` placeholders carry a ``ref`` and are resolved to an
    explicit Placement by ``tactical_map`` (region/reservation) or the construction
    scheduler (policy) before any build is issued — ADR-0027 §2.
    """

    kind: str
    tl: GridPos | None = None
    br: GridPos | None = None
    size: int | None = None
    ref: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in PLACEMENT_KINDS:
            raise ValueError(f"unknown placement kind: {self.kind!r}")
        if self.kind == PLACEMENT_KIND_EXPLICIT:
            if self.tl is None or self.size is None:
                raise ValueError("explicit placement requires tl and size")
            expected_br = GridPos(self.tl.x + self.size - 1, self.tl.y + self.size - 1)
            if self.br is not None and self.br != expected_br:
                raise ValueError(
                    f"br must equal tl + size - 1: tl={self.tl} size={self.size} br={self.br} expected={expected_br}"
                )
            object.__setattr__(self, "br", expected_br)
        elif self.tl is not None and self.size is not None:
            # A non-explicit placeholder may already carry resolved geometry; keep the
            # same invariant if it does.
            expected_br = GridPos(self.tl.x + self.size - 1, self.tl.y + self.size - 1)
            if self.br is not None and self.br != expected_br:
                raise ValueError(
                    f"br must equal tl + size - 1: tl={self.tl} size={self.size} br={self.br} expected={expected_br}"
                )
            object.__setattr__(self, "br", expected_br)

    @classmethod
    def explicit(cls, tl: GridPos, size: int) -> Placement:
        """Create a resolved explicit placement; ``br`` is derived, never guessed."""
        if size < 1:
            raise ValueError("size must be >= 1")
        return cls(
            kind=PLACEMENT_KIND_EXPLICIT,
            tl=tl,
            br=GridPos(tl.x + size - 1, tl.y + size - 1),
            size=size,
        )

    @classmethod
    def region(cls, ref: str) -> Placement:
        return cls(kind=PLACEMENT_KIND_REGION, ref=ref)

    @classmethod
    def reservation(cls, ref: str) -> Placement:
        return cls(kind=PLACEMENT_KIND_RESERVATION, ref=ref)

    @classmethod
    def policy(cls, ref: str) -> Placement:
        return cls(kind=PLACEMENT_KIND_POLICY, ref=ref)

    @property
    def resolved(self) -> bool:
        return self.tl is not None and self.br is not None and self.size is not None

    @property
    def center(self) -> Point2 | None:
        """Geometric center of the footprint in project world coordinates.

        This is not the SC2 even/odd conversion (that stays in driver); it is the
        plain center of the continuous rectangle [tl, br+1) and is used by
        mechanics/tactical_map for layer and distance math.
        """
        if not self.resolved or self.tl is None or self.br is None:
            return None
        return Point2(
            (self.tl.x + self.br.x + 1) / 2.0,
            (self.tl.y + self.br.y + 1) / 2.0,
        )

    def contains(self, pos: GridPos) -> bool:
        if not self.resolved or self.tl is None or self.br is None:
            raise ValueError("cannot query an unresolved placement")
        return self.tl.x <= pos.x <= self.br.x and self.tl.y <= pos.y <= self.br.y

    def overlaps(self, other: Placement) -> bool:
        """Closed-interval footprint overlap: ADR-0027 §2."""
        if not self.resolved or not other.resolved:
            raise ValueError("cannot check overlap of unresolved placements")
        assert self.tl is not None and self.br is not None
        assert other.tl is not None and other.br is not None
        return not (
            self.br.x < other.tl.x or other.br.x < self.tl.x or self.br.y < other.tl.y or other.br.y < self.tl.y
        )

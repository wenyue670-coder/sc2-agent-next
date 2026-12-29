"""Observed weapon data; absence means unknown, rather than zero firepower."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class CombatProfile:
    ground_dps: float
    ground_range: float
    air_dps: float
    air_range: float
    shields: float = 0.0
    flying: bool = False
    cooldown_loops: float | None = None

    def __post_init__(self) -> None:
        if self.cooldown_loops is not None and (not isfinite(self.cooldown_loops) or self.cooldown_loops < 0):
            raise ValueError("invalid weapon cooldown")
        for value in (self.ground_dps, self.ground_range, self.air_dps, self.air_range, self.shields):
            if not isfinite(value) or value < 0:
                raise ValueError("combat observations must be finite and non-negative")
